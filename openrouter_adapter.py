"""OpenRouter chat-completions adapter for the macOS MCP benchmark.

This module keeps all MCP execution local: the model only requests tools, and
this process dispatches those requests through the already-open MCP session.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Iterable, Optional

from openai import AsyncOpenAI

DEFAULT_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def create_openrouter_client() -> AsyncOpenAI:
    """Create an async OpenRouter client from OPENROUTER_API_KEY."""
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Export it before starting the harness."
        )

    return AsyncOpenAI(
        api_key=api_key,
        base_url=OPENROUTER_BASE_URL,
        timeout=120.0,
        max_retries=2,
        default_headers={
            "HTTP-Referer": "http://localhost",
            "X-Title": "Mac AX MCP Benchmark",
        },
    )


def _tool_schema(tool: Any) -> dict[str, Any]:
    """Convert one MCP tool into the OpenAI-compatible function schema."""
    name = getattr(tool, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError(f"MCP tool has an invalid name: {name!r}")

    schema = getattr(tool, "inputSchema", None) or {
        "type": "object",
        "properties": {},
    }
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}

    # Preserve the complete JSON Schema, including nested objects, enums,
    # arrays, descriptions, required fields, and additionalProperties.
    schema = dict(schema)
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": str(getattr(tool, "description", None) or name),
            "parameters": schema,
        },
    }


def mcp_tools_to_openai(mcp_tools: Iterable[Any]) -> list[dict[str, Any]]:
    """Convert MCP ListToolsResult.tools into OpenAI-compatible tools."""
    return [_tool_schema(tool) for tool in mcp_tools]


def _mcp_result_as_json(result: Any) -> str:
    """Serialize the full MCP result so tree diffs and isError are retained."""
    if hasattr(result, "model_dump"):
        try:
            payload = result.model_dump(mode="json", exclude_none=True)
        except TypeError:
            payload = result.model_dump(exclude_none=True)
    elif isinstance(result, dict):
        payload = result
    else:
        payload = {"result": str(result)}

    return json.dumps(payload, ensure_ascii=False, default=str)


def _parse_tool_arguments(raw_arguments: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"Model returned invalid tool JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Tool arguments must decode to a JSON object.")
    return parsed


def _emit_phase(
    callback: Optional[Callable[[str, float, float], None]],
    name: str,
    started: float,
) -> None:
    if callback is not None:
        callback(name, started, time.monotonic())


async def run_openrouter_mcp_loop(
    *,
    task: str,
    session: Any,
    mcp_tools: Iterable[Any],
    system_prompt: str,
    model: str = DEFAULT_MODEL,
    max_steps: int = 30,
    during_tool: Optional[Callable[[str, dict[str, Any]], None]] = None,
    on_tool_call: Optional[Callable[[str, dict[str, Any]], None]] = None,
    on_tool_result: Optional[Callable[[str, dict[str, Any], Any, str], None]] = None,
    on_phase: Optional[Callable[[str, float, float], None]] = None,
) -> dict[str, Any]:
    """Run a serial model/MCP tool loop.

    ``max_steps`` caps actual MCP tool calls, not model HTTP requests. The
    server remains responsible for stale-snapshot checks and action safety.
    Only one tool call from any one model response is dispatched. This avoids
    executing multiple snapshot-scoped writes from a single stale response.
    """
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be a non-empty string")

    tools = mcp_tools_to_openai(mcp_tools)
    client = create_openrouter_client()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task},
    ]

    used_models: list[str] = []
    tool_events: list[dict[str, Any]] = []
    final_text = ""
    tool_steps = 0
    model_requests = 0
    exhausted = False

    try:
        while True:
            request_args: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "parallel_tool_calls": False,
            }
            if tools:
                request_args["tools"] = tools
                request_args["tool_choice"] = "auto"

            model_started = time.monotonic()
            try:
                completion = await client.chat.completions.create(**request_args)
                model_requests += 1
            finally:
                _emit_phase(on_phase, "model", model_started)

            actual_model = getattr(completion, "model", None)
            if actual_model:
                actual_model = str(actual_model)
                used_models.append(actual_model)
                print(f"MODEL_USED: {actual_model}", flush=True)

            if not getattr(completion, "choices", None):
                raise RuntimeError(
                    "OpenRouter returned no choices. Check model availability and API limits."
                )

            message = completion.choices[0].message
            message_dict = message.model_dump(exclude_none=True)
            messages.append(message_dict)
            tool_calls = list(getattr(message, "tool_calls", None) or [])

            if not tool_calls:
                content = getattr(message, "content", None)
                if isinstance(content, str):
                    final_text = content
                elif content is None:
                    final_text = ""
                else:
                    final_text = str(content)
                break

            # Honor snapshot-scoped action semantics even if a model/provider
            # returns multiple tool calls despite parallel_tool_calls=False.
            selected_call = tool_calls[0]
            for tool_call in tool_calls:
                function = tool_call.function
                tool_name = str(function.name)

                if tool_call.id != selected_call.id:
                    skipped = {
                        "isError": True,
                        "error": (
                            "Skipped: only one MCP tool call is dispatched per model turn "
                            "because element IDs are tied to the latest accessibility snapshot. "
                            "Request a fresh observation before the next action."
                        ),
                    }
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(skipped),
                        }
                    )
                    continue

                try:
                    arguments = _parse_tool_arguments(function.arguments or "{}")
                except ValueError as exc:
                    tool_steps += 1  # Count malformed tool requests against the step cap.
                    error_payload = {"isError": True, "error": str(exc)}
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(error_payload),
                        }
                    )
                    tool_events.append(
                        {"name": tool_name, "arguments": {}, "error": str(exc)}
                    )
                    continue

                if tool_steps >= max_steps:
                    exhausted = True
                    final_text = "Reached the maximum number of MCP tool calls without a final answer."
                    break

                tool_steps += 1
                event: dict[str, Any] = {
                    "name": tool_name,
                    "arguments": arguments,
                }
                tool_events.append(event)

                if on_tool_call is not None:
                    on_tool_call(tool_name, arguments)
                if during_tool is not None:
                    during_tool(tool_name, arguments)

                tool_started = time.monotonic()
                try:
                    try:
                        tool_result = await session.call_tool(tool_name, arguments)
                        result_text = _mcp_result_as_json(tool_result)
                    except Exception as exc:
                        tool_result = None
                        result_text = json.dumps(
                            {
                                "isError": True,
                                "error": f"{type(exc).__name__}: {exc}",
                            },
                            ensure_ascii=False,
                        )
                finally:
                    _emit_phase(on_phase, f"tool:{tool_name}", tool_started)

                event["result"] = result_text
                if on_tool_result is not None:
                    on_tool_result(tool_name, arguments, tool_result, result_text)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": result_text,
                    }
                )

                if tool_steps >= max_steps:
                    exhausted = True
                    final_text = "Reached the maximum number of MCP tool calls without a final answer."
                break

            if exhausted:
                break

        return {
            "final": final_text,
            "steps": tool_steps,
            "model_requests": model_requests,
            "tool_calls": tool_events,
            "models_used": used_models,
            "request_model": model,
            "max_steps_exhausted": exhausted,
        }
    finally:
        await client.close()
