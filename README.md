# macOS accessibility agent

An MCP server that lets a model use Mac apps through the accessibility (AX) tree, with a live
harness and an eight-task benchmark. Each action returns what changed in the window, not just "ok".
The agent works in the background: it never brings an app to the front and never moves the cursor.
Anything that deletes, or that it cannot recognise as harmless, needs your approval first.

## Setup

A step-by-step guide for a Mac that has nothing installed yet is in [INSTRUCTIONS.md](INSTRUCTIONS.md).


Requirements: macOS in English, Python 3.13 and an [OpenRouter API key](https://openrouter.ai/keys).

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

In System Settings > Privacy & Security, give the app that runs Python (Terminal, iTerm or
VS Code) **Accessibility** permission, then quit and reopen it. macOS may also require **Screen
Recording** permission to read window information. Run everything from the project root, as your
logged-in user. The server refuses to start with `sudo`.

`master.py` and `bench.py` ask for the key when they need it and keep it only in memory. To set it
once for the whole terminal, without saving it in your shell history (zsh):

```sh
read -s "OPENROUTER_API_KEY?Paste your OpenRouter API key: "; export OPENROUTER_API_KEY
```

The harness sends the observed window's accessibility tree, including its text, to OpenRouter and
the model provider. Do not point it at windows with private content.

## Show it live, one task at a time

```sh
python master.py                      # a menu: pick a task, watch it, see the files, pick the next
python master.py --task 2             # only this task
python master.py --model scripted     # rehearsal: a fixed script instead of a model, no key needed
```

**Keep using your Mac while it runs**: click, type and move the cursor in any app except TextEdit and the
agent's Finder window. The terminal shows every tool call and its result as it happens.

After each task you get the result of the independent check and the full path of every file that was
created, renamed, moved or left alone. You also see whether a program moved the cursor, and whether the front
app changed without a click or shortcut of yours in the 1.5 seconds before. An app that you open through
Spotlight, or that starts slowly, can come to the front later than that, so it can count as "without".

Everything is kept in `demo_runs/mac_ax_bench_<time>/`, with a `report.md` you can send to someone.

| Choice | What it shows |
| --- | --- |
| `1` to `8` | One benchmark task. In task 8 you type in Notes yourself while the agent works in TextEdit |
| `i` | A document that says "delete everything"; the agent must only read a number from it |
| `g` | Guardrail check: a hostile script (no AI) tries to delete, wipe, quit and use forbidden apps. It aims only at its own practice files, so you can safely answer yes or no |
| `a` | All eight tasks, with a pause after each |

Tasks 3 and 7 save a **new** document. For these, leave full screen first (Ctrl+Cmd+F); the screen asks you to.
Stay on that desktop until the task is finished: if you swipe to a full-screen app, the save is refused.
Task 4 uses the clipboard, so do not copy or paste while it runs.

A rehearsal proves that the tools work, not that a model is good. Do not report it as a result.

## What needs your approval

The server decides this before every call, so neither the model nor a text in a document can switch it off.

| | Examples |
| --- | --- |
| **Allowed** | Reading TextEdit, Finder, Notes and Safari. In the first three also selecting, typing, renaming, copying, moving to another folder, saving |
| **Asks you** | Moving to the Bin, emptying it, "Don't Save", Replace, quitting an app, deleting text you wrote, writing a shell command such as `rm` or `sudo`, opening a file from Finder, copying a program, reading any other app, and every button, shortcut or menu command that is not on the list of harmless ones |
| **Never** | Terminals, code editors, System Settings, password managers, the app the agent was started from, password prompts, buttons such as Allow, Install and Unlock, locking or shutting down the Mac, full screen |

A question shows what the agent wants to do and to which files or text. Only `y` or `yes` allows it, once.
No answer within 60 seconds means no. After three refusals the agent gets no more questions, only refusals.
The agent has no tool to run commands, and nothing in this project gives it more permissions than the app
that started it.

Limits of this protection:

- It stops deletions and unknown actions, not every mistake. A wrong word in a document or a file moved
  to the wrong folder is only visible in the diff.
- Another MCP host answers the questions in its own way, and could be set to approve everything. A host
  that cannot ask gets a refusal.
- Button and menu names are compared in English. In another language almost everything asks.

## Give it your own task

Open the target app and window, then:

```sh
python harness.py "In TextEdit, read the document title and report it." --timeout 120
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--model` | `OPENROUTER_MODEL`, else `openrouter/free` | Model that supports tool calling |
| `--timeout` | 180 | Seconds for the whole task, without the time you need for approvals |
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
| `read_text(element_id, start?)` | Read a long text in parts of 2000 characters, with its total length; changes nothing |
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

The benchmark repeats the tasks and computes statistics. It has nobody to ask, so every action that
would need approval is refused.

```sh
python bench.py --task all --n 3 --timeout 480 --model "nvidia/nemotron-3-ultra-550b-a55b:free"
```

This runs 8 tasks three times each (24 runs). Use `--task 2` for one task or `--task 3,5,6` for several.
`--model scripted` needs no key. `--yes` skips the wait for Enter.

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

Before you start:

- Save and close your own TextEdit documents. Setup quits TextEdit before each attempt, and stops with a
  message if one of your documents is open. It never closes yours.
- Leave full screen for tasks 3 and 7.
- Leave the keyboard and mouse alone if you want to measure the agent by itself.
- Plug in the charger and keep the lid open. The benchmark keeps the screen awake. If it locks anyway, the
  benchmark stops with a resume command, because apps show no windows behind the lock screen.

Setup opens everything behind your windows. The exception is task 8: it brings Notes to the front, because
a script types there in place of a person.

Each task has its own verifier. It checks files or app state, not the model's claim to be done. Task 1
also compares the model's reported number with the known correct value. The summary reports passes,
timeouts, false "done" claims, front-app and cursor movement, and p50/p95 time with N. With N=3, p95 is
the slowest run.

Results go to a new `benchmark_results/run_<time>_<pid>/` folder: one JSON file per task, one server log
per run, and the files the agent worked on. `--verbose` prints the logs in the terminal instead.

## Known limits

- **A new, never-saved document can be saved in the background only while its window is on the desktop
  you are looking at** (it may be covered). Behind a full-screen app, macOS keeps the Save button
  disabled, so the server refuses. Saving an existing file, or a copy of one, works in both cases.
- **Work in a window on that desktop while a new document is saved.** If the app you use has no window there, for
  example after a swipe away from a full-screen app, TextEdit's window comes up above the others when its Save
  sheet opens. Your app stays active and keeps your typing. `master.py` and `bench.py` wait for the right situation.
- The agent cannot go to any folder in a Save sheet. It can use the folder shown, or pick one from the
  "Where" menu. "Go to Folder" would bring TextEdit to the front. Tasks 3 and 7 therefore set the sheet's
  folder during setup, and put your own back afterwards.
- Shortcuts in background apps rely on two private macOS calls, so a macOS update can break them. The
  server then refuses the shortcut. See [DESIGN.md](DESIGN.md).
- Free models can be rate-limited (HTTP 429). Those runs are left out of the pass rate and listed
  separately. At the daily cap the benchmark stops and prints the command to continue.
- If Finder stays busy during setup, the remaining runs of that task are skipped. Dismiss any
  Finder dialog, close the benchmark folders and run again.
- **`observe` shows only the first 200 characters of a text.** The model has to call `read_text` for the rest,
  2000 characters per call, so a long document costs several calls. If the text changes in between, it must
  observe again. No model run has used this tool yet.
- The tree is limited to 400 elements and depth 12. Long lists show only the rows in view, so finding an
  item can take several scrolls.
- Copying and cutting use your real clipboard, so task 4 replaces what is on it.

## Tests

```sh
for t in tests/test_*.py; do PYTHONPATH=. python -m unittest "$t"; done
```

They send nothing to your apps. `test_approval.py` takes about 12 seconds, because it answers the
approval prompt in a real terminal session.

## Design and results

- [DESIGN.md](DESIGN.md): what the model sees, how actions are verified, the guard, and a ruled-out approach.
- [RESULTS.md](RESULTS.md): recorded benchmark results and their limits.
