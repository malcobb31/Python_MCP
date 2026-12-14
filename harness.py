"""MCP benchmark harness using OpenRouter Chat Completions tool calling."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import traceback
from typing import Any, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent.focus import FocusMonitor, classify, count_front_changes
from openrouter_adapter import DEFAULT_MODEL, run_openrouter_mcp_loop

SYSTEM = (
    "You control one Mac app at a time through accessibility tools. "
    "Call observe first. Element ids are valid only for their snapshot. "
    "Before an action the server compares the live tree with your last observation; "
    "if it says REJECTED, do nothing else with those ids and inspect the current tree it returns. "
    "If the observation says window identity is unavailable, stop and report that the task is blocked; "
    "do not keep retrying actions. "
    "Use focus(id) and confirm verdict: verified before type_text. set_text writes directly to the "
    "named accessibility element; to change only part of a text, use replace_text. Keyboard shortcuts are posted to the app process. "
    "For press_key, modifiers are a string joined with '+', such as 'cmd+shift'; never write "
    "'cmd shift'. Do not repeat a shortcut after delivered-unverified; inspect the current tree "
    "and stop if its effect is still unclear. While a popover or sheet is open, work only inside it: "
    "use confirm(id) to commit its text field and dismiss(id) to close an AXPopover. "
    "After each action, inspect the tree diff. delivered means only that an event was accepted. "
    "An action result advances the snapshot but does not include all new element ids; call observe "
    "before your next action. "
    "Never retry a write before observing whether the first attempt landed. "
    "Do not claim completion unless the final action is verified; if saving is unverified, say so. "
    "If the task only asks you to read, answer from the observation without changing anything. "
    "End your final answer with a line 'STATUS: DONE' only if the whole task is finished and confirmed, "
    "else 'STATUS: NOT DONE'. Leave that line out when the task asks for an exact reply. "
    "Use exactly one tool call per response so that every later action uses the latest returned state."
)


def _print_exception_tree(error: BaseException) -> None:
    """Print a complete traceback, including nested ExceptionGroup members."""
    print(
        "\n========== AGENT RUN EXCEPTION =========="
        f"\nException type: {type(error).__name__}"
        f"\nException repr: {error!r}",
        file=sys.stderr,
        flush=True,
    )
    traceback.print_exception(
        type(error), error, error.__traceback__, file=sys.stderr
    )
    print(
        "========== END AGENT RUN EXCEPTION ======\n",
        file=sys.stderr,
        flush=True,
    )


async def run(
    task: str,
    model: str = DEFAULT_MODEL,
    max_steps: int = 60,
    timeout: int = 180,
    during_tool=None,
) -> dict[str, Any]:
    """Run one task through the MCP stdio server and OpenRouter.

    A failure during the run (provider 429, MCP session error, ...) no longer discards what already
    happened: the tool calls, tool results and focus data collected so far are returned together with
    an "error" string, so the benchmark can tell a provider failure from a pipeline failure.
    """
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set; the model run was not started."
        )
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    if timeout < 1:
        raise ValueError("timeout must be at least 1 second")

    params = StdioServerParameters(
        command=sys.executable,
        args=["server.py"],
    )
    t0 = time.monotonic()
    final: Optional[str] = None
    steps = 0
    calls_made: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    tool_results: list[dict[str, Any]] = []
    phases: list[tuple[str, float, float]] = []
    addressed_names: set[str] = set()
    stats = {
        "model_gross": 0.0,
        "tool_time": 0.0,
        "rejections": 0,
        "unverified": 0,
        "model_requests": 0,
    }
    deadline_hit = False
    max_steps_exhausted = False
    models_used: list[str] = []
    run_error: Optional[str] = None

    def log_focus_event(kind: str, payload: Any) -> None:
        message = "  FOCUS EVENT " + str(kind) + ": " + json.dumps(payload, default=str)
        print(message, flush=True)

    focus_monitor = FocusMonitor(on_event=log_focus_event).start()
    focus_t0 = time.monotonic()
    focus_report: dict[str, Any] = {
        "front_events": [],
        "mouse_moves": 0,
        "events": [],
    }

    def on_tool_call(name: str, args: dict[str, Any]) -> None:
        calls_made.append(name)
        tool_calls.append({"tool": name, "args": args})
        if name == "observe" and isinstance(args.get("app"), str):
            addressed_names.add(args["app"])
        print(
            f"[{time.monotonic() - t0:6.1f}s] CALL {name} "
            f"({json.dumps(args, ensure_ascii=False, default=str)})",
            flush=True,
        )

    def on_tool_result(
        name: str,
        args: dict[str, Any],
        result: Any,
        result_text: str,
    ) -> None:
        tool_results.append({"tool": name, "text": result_text})
        if "REJECTED:" in result_text or "STALE_SNAPSHOT" in result_text or "STALE_ELEMENT" in result_text:
            stats["rejections"] += 1
        if "verdict: delivered-unverified" in result_text or "verdict: changed-unverified" in result_text:
            stats["unverified"] += 1

        shown = result_text
        if name == "observe" and len(shown) > 300:
            shown = shown[:300] + "\n  ...(tree truncated in view)"
        print("  -> " + shown.replace("\n", "\n     "), flush=True)

    def on_phase(name: str, started: float, ended: float) -> None:
        phases.append((name, started, ended))
        duration = max(0.0, ended - started)
        if name == "model":
            stats["model_gross"] += duration
            stats["model_requests"] += 1
        elif name.startswith("tool:"):
            stats["tool_time"] += duration

    print(f"TASK: {task}\nMODEL: {model}\n", flush=True)

    try:
        try:
            async with asyncio.timeout(timeout):
                async with stdio_client(params, errlog=sys.stderr) as (reader, writer):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        mcp_tools = (await session.list_tools()).tools
                        phases.append(("setup", focus_t0, time.monotonic()))

                        result = await run_openrouter_mcp_loop(
                            task=task,
                            session=session,
                            mcp_tools=mcp_tools,
                            system_prompt=SYSTEM,
                            model=model,
                            max_steps=max_steps,
                            during_tool=during_tool,
                            on_tool_call=on_tool_call,
                            on_tool_result=on_tool_result,
                            on_phase=on_phase,
                        )
                        final = result.get("final")
                        steps = int(result.get("steps", 0))
                        max_steps_exhausted = bool(result.get("max_steps_exhausted", False))
                        models_used = list(result.get("models_used", []))
        except TimeoutError:
            deadline_hit = True
        except Exception as error:
            # Keep the partial record (calls, tool results, focus data) instead of re-raising it away.
            _print_exception_tree(error)
            run_error = repr(error)
            steps = len(calls_made)

        print(f"\nFINAL: {final!r}", flush=True)
    finally:
        try:
            focus_report = focus_monitor.stop()
        except Exception as cleanup_error:
            print(
                f"FOCUS MONITOR CLEANUP ERROR: {cleanup_error!r}",
                file=sys.stderr,
                flush=True,
            )

    elapsed = time.monotonic() - t0
    steps = max(steps, len(calls_made))  # a timeout/error skips the adapter's count
    focus_attribution = classify(focus_report, phases, addressed_names, focus_t0)
    focus_moves = count_front_changes(focus_report)

    print(
        f"steps={steps} elapsed={elapsed:.1f}s "
        f"model={stats['model_gross']:.1f}s "
        f"model_requests={stats['model_requests']} "
        f"tools={stats['tool_time']:.1f}s "
        f"rejections={stats['rejections']} unverified={stats['unverified']}",
        flush=True,
    )
    if run_error:
        print(f"RUN ERROR (partial results kept): {run_error}", flush=True)
    if models_used:
        print(f"MODELS_USED: {', '.join(dict.fromkeys(models_used))}", flush=True)
    print(
        f"FOCUS (whole run): {json.dumps(focus_attribution, default=str)}",
        flush=True,
    )

    return {
        "final": final,
        "steps": steps,
        "elapsed": elapsed,
        "focus_moves": focus_moves,
        "mouse_moves": focus_report.get("mouse_moves", 0),
        "focus_attribution": focus_attribution,
        "timed_out": deadline_hit,
        "max_steps_exhausted": max_steps_exhausted,
        "model_time": stats["model_gross"],
        "model_requests": stats["model_requests"],
        "models_used": models_used,
        "retry_sleep": 0.0,
        "tool_time": stats["tool_time"],
        "rejections": stats["rejections"],
        "unverified": stats["unverified"],
        "calls": calls_made,
        "tool_calls": tool_calls,
        "tool_results": tool_results,
        "error": run_error,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run one macOS MCP task with OpenRouter tool calling."
    )
    parser.add_argument("task")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--max-steps", type=int, default=60)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    asyncio.run(run(args.task, args.model, args.max_steps, args.timeout))
