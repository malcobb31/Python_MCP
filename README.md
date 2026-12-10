# macOS accessibility agent

This project provides an MCP server for observing and acting on one macOS app window, a live
Gemini harness, and an eight-scenario benchmark. The server sends keyboard and scroll events to an
app process and never activates or raises that app. Actions are followed by a fresh observation
and an accessibility-tree diff.

## Setup

Use macOS with Python 3.13. Give the terminal or IDE that runs Python Accessibility permission in
System Settings. The focus monitor reads the WindowServer window list; macOS may also require
Screen Recording permission for complete front-app measurements. Set `GEMINI_API_KEY` in the shell
that runs the harness.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export GEMINI_API_KEY='your-key'
```

## Try one task

Start the target app and open its document or window. Run one command; the terminal prints each
MCP tool call and its returned change while the model works:

```sh
python harness.py "In TextEdit, read the document title and report it." --timeout 120
```

The MCP server can also be attached to another MCP host:

```json
{
  "mcpServers": {
    "mac-ax": {
      "command": "/absolute/path/to/Python_MCP/.venv/bin/python",
      "args": ["/absolute/path/to/Python_MCP/server.py"]
    }
  }
}
```

The available tools are `windows(app)`, `observe(app, title?)`, `press`, `set_text`, `focus`,
`type_text`, `press_key`, `scroll`, and `save`. `observe` returns one window's accessibility tree.
IDs are snapshot-scoped. If a pre-action read differs from the model's last tree, the server sends
no action and returns a fresh tree. `delivered-unverified` means the model must inspect again.

## Reproduce the benchmark

The reset scripts use synthetic fixtures in a fresh temporary directory. They may briefly open
Finder, TextEdit, Safari, or Notes while preparing the fixture, then restore the app that was
frontmost before setup. Focus and cursor measurements start after reset. Task 8 uses a synthetic
keyboard driver that types into a dedicated Notes note while the model acts on TextEdit; it is not
a live human participant.

Run each of the eight scenarios three times with a 120-second prompt-to-end deadline:

```sh
python bench.py --task all --n 3 --timeout 120
```

That schedules 24 measured runs. To run one scenario, use `--task 1` through `--task 8`. Set
`--data-dir` to a dedicated disposable directory to preserve fixtures. A new timestamped folder
under `benchmark_results/` stores each run's JSON so existing artifacts are preserved. The report
includes independently verified passes, timeouts, false completion claims, front-app changes,
cursor movement, and prompt-to-end p50/p95. At N=3, nearest-rank p95 is the slowest run.

## Design and results

See [DESIGN.md](DESIGN.md) for what the model sees, verification rules, and the ruled-out approach.
See [RESULTS.md](RESULTS.md) for the current run status and the limits of the older partial results.
