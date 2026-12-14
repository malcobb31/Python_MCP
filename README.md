# macOS accessibility agent

An MCP server that lets a model use Mac apps through the accessibility (AX) tree, with a live
harness and an eight-task benchmark. Each action returns what changed in the window, not just "ok".
The server posts input to the target app's process and never activates or raises that app.

## Setup

Requirements: macOS, Python 3.13 and an [OpenRouter API key](https://openrouter.ai/keys).

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Set the key without saving it in your shell history (zsh):

```sh
read -s "OPENROUTER_API_KEY?Paste your OpenRouter API key: "; export OPENROUTER_API_KEY
```

In System Settings > Privacy & Security, give the app that runs Python (Terminal, iTerm or
VS Code) **Accessibility** permission, then quit and reopen it. macOS may also require **Screen
Recording** permission to read window information. Run everything from the project root, as your
logged-in user (not with `sudo`).

The harness sends the observed window's accessibility tree, including its text, to OpenRouter and
the model provider. Do not point it at windows with private content.

## Run one task

Open the target app and window, then:

```sh
python harness.py "In TextEdit, read the document title and report it." --timeout 120
```

The terminal shows each tool call and its result as the model works. Options:

| Option | Default | Meaning |
| --- | --- | --- |
| `--model` | `OPENROUTER_MODEL`, else `openrouter/free` | Model that supports tool calling |
| `--timeout` | 180 | Seconds for the whole task |
| `--max-steps` | 60 | Tool-call limit for the model loop (task 4 needs about 40) |

## Use the server from another MCP host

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

| Tool | Purpose |
| --- | --- |
| `windows(app)` | List an app's windows |
| `observe(app, title?)` | Read one window's tree and issue element IDs |
| `select(element_id)` | Select a row in a Finder list |
| `press(element_id)` | Press a button, checkbox or similar |
| `set_text(element_id, text)` | Replace a text field's whole value |
| `replace_text(element_id, old, new)` | Change one part of a text and keep the rest exactly |
| `focus(element_id)` | Give an element accessibility focus |
| `type_text(element_id, text)` | Type into a focused element |
| `press_key(element_id, key, modifiers?)` | Send a key, e.g. `key="s"`, `modifiers="cmd+shift"` |
| `scroll(element_id, dy)` | Scroll a list or text by lines (positive is up); a long list shows only the rows in view |
| `confirm(element_id)` | Commit a text field, e.g. the name in TextEdit's rename popover |
| `dismiss(element_id)` | Close an open popover |
| `save(element_id)` | Save with Cmd+S and compare the file on disk with the window's text |

Element IDs belong to one snapshot. If the window changed since the model last looked, the server
sends nothing, says `REJECTED` and returns the current tree. It also refuses any action outside an open
popover or sheet, and any shortcut whose menu command is disabled. A `delivered-unverified` result means
the input was sent but its effect was not confirmed, so observe again before going on.

## Run the benchmark

The benchmark creates synthetic files in a temporary folder and drives Finder, TextEdit, Safari
and Notes. Close your own TextEdit documents first: **setup closes all of them without saving and
quits TextEdit before each attempt.**
Leave the keyboard and mouse alone while it runs, because your input counts as focus or cursor
movement. Plug in the charger and keep the lid open: the benchmark keeps the screen awake, and it stops with a resume
command if the screen locks anyway, because apps show no windows behind the lock screen.

```sh
python bench.py --task all --n 3 --timeout 480 --model "openrouter/free"
```

This runs 8 tasks three times each (24 runs). Task 4 spends about 60 seconds in tool calls alone. Use `--task 2` for one task or
`--task 3,5,6` for several. The screen tells you what to do before it starts and when it has finished;
`--yes` skips the wait for Enter.

| Task | Name |
| --- | --- |
| 1 | Read a value |
| 2 | Rename a file in Finder |
| 3 | Create and save a document |
| 4 | Move selected files |
| 5 | Edit and save a copy |
| 6 | Cancel a close dialog |
| 7 | Copy information from Safari to TextEdit |
| 8 | Work in the background while text is typed into Notes |

Each task has its own verifier. It checks files or app state, not the model's claim to be done. Task 1
also compares the model's reported number with the known correct value.
The summary reports passes, timeouts, false "done" claims, front-app and cursor movement, and
p50/p95 time with N. With N=3, p95 is the slowest run.

**You will see windows move between runs.** That is the benchmark's setup and cleanup: they open fresh
documents, may bring apps to the front, and then put back the app that was in front before. The agent itself must
not change the front app. The screen prints `SETUP`, `AGENT WORKING` and `AGENT FINISHED`, and focus is
measured for the whole time the agent works. Start the benchmark from a terminal, not from one of the apps
it drives. Task 8 uses a script to type into Notes, not a live person. Tasks 3 and 7 start with a Finder
window in front and with TextEdit's Save sheet already set to the output folder; your own last-used
folder is put back afterwards.

Results go to a new `benchmark_results/run_<time>_<pid>/` folder: one JSON file per task and one
server log per run. `--verbose` prints the logs in the terminal instead. `--data-dir` chooses where
the synthetic files are kept.

## Known limits

- **A new, never-saved document can be saved in the background only while its window is on the desktop
  you are looking at** (it may be covered). Behind a full-screen app, macOS keeps the Save button
  disabled, so the server refuses. Saving an existing file, or a copy of one, works in both cases.
- The agent cannot go to any folder in a Save sheet. It can use the folder shown, or pick one from the
  "Where" menu. "Go to Folder" would bring TextEdit to the front.
- Shortcuts in background apps rely on two private macOS calls, so a macOS update can break them. The
  server then refuses the shortcut. See [DESIGN.md](DESIGN.md).
- Free models can be rate-limited (HTTP 429). Those runs are left out of the pass rate and listed
  separately. At the daily cap the benchmark stops and prints the command to continue.
- If Finder stays busy during setup, the remaining runs of that task are skipped. Dismiss any
  Finder dialog, close the benchmark folders and run again.
- The tree is limited to 400 elements and depth 12, and long values are shortened. Long lists show only
  the rows in view, so finding an item can take several scrolls.
- Copying and cutting use your real clipboard, so task 4 replaces what is on it.

## Tests

```sh
PYTHONPATH=. python -m unittest tests/test_snapshot_stability.py tests/test_background_actions.py tests/test_benchmark.py tests/test_long_lists.py
```

## Design and results

- [DESIGN.md](DESIGN.md): what the model sees, how actions are verified, and a ruled-out approach.
- [RESULTS.md](RESULTS.md): recorded benchmark results and their limits.
