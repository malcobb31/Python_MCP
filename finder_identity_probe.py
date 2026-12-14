"""Observe the open Finder rename fixture once through the benchmark's MCP transport."""

import asyncio
from collections import Counter, deque
import json
from pathlib import Path
import sys
import tempfile


async def observe_once(errlog, *, server_cwd=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    project = Path(__file__).resolve().parent
    server = StdioServerParameters(command=sys.executable, args=[str(project / "server.py")],
                                   cwd=str(server_cwd or project))
    async with asyncio.timeout(35):
        async with stdio_client(server, errlog=errlog) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                return await session.call_tool("observe", {"app": "Finder", "title": "rename-folder"})


def summarize_log(stream, include_tail):
    counts = Counter()
    samples = {}
    tail = deque(maxlen=8)
    stream.seek(0)
    for line in stream:
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict) or not isinstance(row.get("event"), str):
            if line.strip():
                tail.append(line.strip()[:500])
            continue
        event = row["event"]
        counts[event] += 1
        if event in ("window_identity_evidence", "window_candidates", "ax_windows", "window_fallback",
                     "window_identity_unavailable", "settle_failed", "settle_mismatch"):
            fields = {k: v for k, v in row.items()
                      if k not in ("event", "ts", "t", "run", "level", "snapshot", "version")}
            if event not in samples:
                samples[event] = [fields, fields]
            samples[event][1] = fields
    evidence = {event: [first] if first == last else [first, last]
                for event, (first, last) in samples.items()}
    result = {"event_counts": dict(counts), "evidence": evidence}
    if include_tail and tail:
        result["stderr_tail"] = list(tail)
    return result


def main(*, server_cwd=None):
    report = {"action_ready": False, "target_seen_in_tree": False}
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errlog:
        try:
            reply = asyncio.run(observe_once(errlog, server_cwd=server_cwd))
            body = "\n".join(part.text for part in reply.content if part.type == "text")
            header = next(iter(body.splitlines()), "")
            ready = not reply.isError and header.startswith("[snapshot s")
            report.update(action_ready=ready, snapshot_header=header[:500] if ready else None,
                          outcome="Finder issued an action-ready snapshot." if ready else
                          (header[:500] or "The MCP server returned no observation text."))
            report["target_seen_in_tree"] = ready and '"draft-to-rename.txt"' in body
        except TimeoutError:
            report["outcome"] = "The single observe call exceeded the 35-second deadline."
        except Exception as exc:
            report["outcome"] = f"MCP probe failed: {exc!r}"[:1000]
        report.update(summarize_log(errlog, include_tail=not report["action_ready"]))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
