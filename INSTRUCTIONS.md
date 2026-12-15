# Running this project on your own Mac

This guide goes from an empty Mac to a live demo and the full benchmark. Every command is meant to be run in
**Terminal** (or the terminal inside VS Code). Each part is short; part 4 can be done without any account or key.

| Part | What you get | Time | Needs a key |
| --- | --- | --- | --- |
| 1-3 | Python, the code and the permissions | 10-15 min | no |
| 4 | A first task with a fixed script instead of an AI | 2 min | no |
| 5-6 | Tasks run by an AI model, live, while you keep using the Mac | 5 min | yes (free) |
| 7 | The full benchmark: 8 tasks, 3 runs each | 1-2 hours | yes (free) |

## What this does to your Mac, in short

- It uses **TextEdit, Finder, Safari and Notes**, behind your windows. It never brings them to the front, except
  Notes during benchmark task 8, and never moves your cursor.
- It works only on **files it creates itself**, in folders inside the project (`demo_runs/` and
  `benchmark_results/`). It never opens your own documents, and stops instead of closing a TextEdit document
  of yours.
- Task 4 uses your **clipboard**, and task 8 creates a note in Notes and deletes it again afterwards.
- Anything that deletes or that the program cannot recognise as harmless asks you in the terminal first. No answer
  means no. There is no tool that runs shell commands, and the program refuses to run with `sudo`.

## 0. Requirements

- **macOS with English as the system language.** Button and menu names are compared in English.
  Tested on macOS 26 on an Intel MacBook Pro (2019). Apple Silicon Macs and older macOS versions are untested.
- **Python 3.13.** The `python3` that comes with macOS is too old.
- **An administrator password**, only to give permissions in System Settings.
- **A free OpenRouter account**, only for parts 5-7.
- About 300 MB of disk space.

## 1. Install Python 3.13

Check what you have:

```sh
python3.13 --version
```

If it prints `Python 3.13.x`, go to part 2. Otherwise, install it in **one** of these two ways:

- **Installer (simplest):** download the macOS installer for Python 3.13 from
  <https://www.python.org/downloads/macos/>, open it and click through. Afterwards, close and reopen Terminal.
- **Homebrew:** if you already use Homebrew, run `brew install python@3.13`.

Run `python3.13 --version` again to confirm.

## 2. Get the code and install its libraries

```sh
cd ~/Documents
git clone https://github.com/malcobb31/Python_MCP.git
cd Python_MCP
```

If `git` is missing, macOS offers to install the Command Line Tools: accept, wait, and run the command again.
Or download the repository as a ZIP from GitHub (green **Code** button > **Download ZIP**), unzip it into
`~/Documents`, and `cd` into the unzipped folder.

Now create a private Python environment for the project and install the libraries into it:

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

After `source .venv/bin/activate` your prompt starts with `(.venv)`. **Every new terminal window needs these two
lines again before running anything:**

```sh
cd ~/Documents/Python_MCP
source .venv/bin/activate
```

Check the installation; both commands must finish without errors:

```sh
python -c "import agent.observe, agent.precheck, server, master, bench; print('imports OK')"
for t in tests/test_*.py; do PYTHONPATH=. python -m unittest "$t"; done
```

The tests send nothing to your apps. One of them takes about 12 seconds.

## 3. Give the permissions

macOS only lets a program read and control other apps' windows with your permission. Permissions belong to
the **app you run Python from**: Terminal, iTerm or VS Code. Do this once.

1. Open **System Settings > Privacy & Security > Accessibility**.
2. Click **+**, enter your password, choose your terminal app (for example
   `Applications > Utilities > Terminal`, or `Applications > Visual Studio Code`) and turn its switch **on**.
3. Do the same under **System Settings > Privacy & Security > Screen & System Audio Recording**. The program
   reads window titles and positions from macOS; without this permission some titles can be missing.
4. **Quit your terminal app completely (Cmd+Q) and open it again.** Permissions apply only after a restart.

On the first run (part 4), macOS also asks once per app: *"Terminal wants access to control TextEdit"*, then
Finder, Safari and Notes. Click **Allow** each time. These come from the setup steps that open the practice
files. If you clicked **Don't Allow** by mistake, turn it on under **System Settings > Privacy & Security >
Automation**.

## 4. First run, without an AI or a key

```sh
python master.py --task 2 --model scripted
```

`--model scripted` means a **fixed script** plays the agent instead of an AI. It checks that the tools and
permissions work; it says nothing about how good an AI is.

You should see, in this order:

1. `ACCESSIBILITY PERMISSION: trusted`. If it says *not granted*, redo part 3 and restart the terminal.
2. A Finder window opening **behind** your current window, with practice files.
3. A live list of tool calls (`observe`, `select`, `set_text`, ...) with their verdict and what changed.
4. A box ending in `RESULT PASS`, the full path of every file involved, and two lines about your front app and
   cursor. Move your mouse and click in other windows while it runs: the result says it was you.

Without arguments, `python master.py --model scripted` shows a menu with every task. The extra choices `i` (a
document that says "delete everything") and `g` (a hostile script against the real server; you answer its
questions) need no key either.

## 5. Get an OpenRouter key (free)

The AI runs on OpenRouter's servers. Free models need an account but no payment.

1. Sign up at <https://openrouter.ai>.
2. Open <https://openrouter.ai/keys>, click **Create Key**, give it any name and copy the key
   (it starts with `sk-or-`).

**Keep the key out of every file.** Never paste it into the code, a `.env` file or a command that is saved in
your shell history. Use one of these two ways:

- **Let the program ask (simplest).** `master.py` and `bench.py` ask for the key on screen when they need it.
  Nothing appears while you paste; press Enter. The key stays in that one run's memory and is never printed or
  saved.
- **Once per terminal window**, so you are asked only once. This reads the key without showing it and without
  saving it in your history (zsh, the default shell on macOS):

  ```sh
  read -s "OPENROUTER_API_KEY?Paste your OpenRouter API key: "; export OPENROUTER_API_KEY
  ```

  It is gone when you close the terminal window.

**What is sent to OpenRouter:** the task and the contents of the window the agent observes, including its text.
The practice files contain only made-up text. Do not point the agent at windows with private content.

Free models have a **daily request limit**. One task uses roughly 5 to 45 requests; task 4 uses the most.

## 6. Watch an AI do tasks while you use the Mac

```sh
python master.py
```

This uses the model `nvidia/nemotron-3-ultra-550b-a55b:free`, the one in the results. Pick a task from the menu,
watch it, and keep using your Mac in any app **except TextEdit and the agent's Finder window**. After each task
you get the independent check's result, the full paths of the files, and whether your front app or cursor was
changed by a program. Press **Ctrl+C** to stop a task at once; it cleans up after itself.

The menu comes back after each task; press `q` to quit. To run **one task and then stop**, give its number with
`--task`, and start the next one when you are ready:

```sh
python master.py --task 1
python master.py --task 2
```

| What you want | Command |
| --- | --- |
| One task with the AI | `python master.py --task 3` |
| One task without the AI, no key needed | `python master.py --task 3 --model scripted` |
| The "delete everything" document | `python master.py --task i` |
| The guardrail check (always a fixed script, no key needed) | `python master.py --task g` |
| One task as a single benchmark run | `python bench.py --task 3 --n 1 --timeout 480 --model "nvidia/nemotron-3-ultra-550b-a55b:free"` |

Before you start:

- **Close your own TextEdit documents.** Setup restarts TextEdit for the tasks that use it, and refuses to start while one of
  your documents is open.
- **Tasks 3 and 7 save a new document.** macOS allows that in the background only while the document's window
  is on the desktop you are looking at, so leave full screen (Ctrl+Cmd+F) and stay on that desktop until the
  task is finished. The program waits and tells you when this is needed.
- **Task 4 uses the clipboard.** Do not copy or paste while it runs.
- **Task 8:** you type in Notes yourself while the agent edits a document in TextEdit. Afterwards you are asked
  whether to delete that note.

Everything is kept in `demo_runs/mac_ax_bench_<date_time>/`, including a `report.md` with every result.

To give the agent a task of your own, open the app and window first, then for example:

```sh
python harness.py "In TextEdit, read the document title and report it." --model "nvidia/nemotron-3-ultra-550b-a55b:free"
```

## 7. Run the benchmark

The benchmark runs every task several times from the same start, checks each result itself, and prints the
statistics (passes, timeouts, false "done", front-app and cursor changes, p50 and p95 times with N).

```sh
python bench.py --task all --n 3 --timeout 480 --model "nvidia/nemotron-3-ultra-550b-a55b:free"
```

This is the command behind the 24 of 24 in [RESULTS.md](RESULTS.md). It takes 1 to 2 hours. Before starting:

- Plug in the charger and keep the lid open. The benchmark keeps the screen awake.
- Leave full screen, close your TextEdit documents, and **do not use the keyboard or mouse** if you want to
  measure the agent alone.
- It shows a checklist and waits for Enter. `--yes` skips that.
- If the daily free limit is reached, it stops and prints the exact command to continue later. Runs cut off by
  the limit are reported separately, not counted as failures.

Shorter variants: `--task 2` for one task, `--task 3,5,6` for several, `--n 1` for one run each,
`--model scripted` without a key.

Results go to `benchmark_results/run_<date_time>_<number>/`: one JSON file per task, one server log per run,
and the files the agent worked on, so you can check every result yourself.

## 8. Clean up afterwards

```sh
deactivate
rm -rf ~/Documents/Python_MCP
```

The first line leaves the Python environment; the second deletes the project with everything it created. Then
remove your terminal app under **System Settings > Privacy & Security > Accessibility**, **Screen & System Audio
Recording** and **Automation** if you no longer want it to have those permissions. Practice notes from task 8 are
in Notes' **Recently Deleted** folder until macOS empties it. TextEdit's settings that a task changes are put back
at the end of that task.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `ACCESSIBILITY PERMISSION: not granted` | Part 3, then quit the terminal app with Cmd+Q and reopen it. |
| `command not found: python3.13` | Part 1, then open a new terminal window. |
| `ModuleNotFoundError` | The environment is not active: run `source .venv/bin/activate` in the project folder. |
| `Not authorized to send Apple events to ...` | **System Settings > Privacy & Security > Automation**: allow your terminal app to control that app. |
| `TextEdit has your own document(s) open: ...` | Save and close those documents in TextEdit, then run the task again. Nothing was closed. |
| `ACTION NEEDED: leave full screen in ...` | Press Ctrl+Cmd+F in that app and stay on the normal desktop. |
| `REJECTED: ... Save button disabled ...` | You were in a full-screen app or on another desktop while a new document was saved. Run the task again on the normal desktop. |
| `Error code: 429` or "daily cap" | The free model's limit was reached. Wait (the daily limit resets the next day) or use `--model scripted`. |
| `Finder is not ready` | Close any open Finder dialog and the benchmark's Finder windows, then run again. |
| `REFUSED: never run the agent as root` | Do not use `sudo`. Run as your normal user. |
| A task stays on `delivered-unverified` or `REJECTED` | That is the agent being careful: it sent an action but could not confirm the effect, or the window changed since it last looked. It looks again by itself. |

## Further reading

- [README.md](README.md): every option, the full list of tools, what needs approval.
- [DESIGN.md](DESIGN.md): what the AI sees, how each action is checked, and an approach that was ruled out.
- [RESULTS.md](RESULTS.md): all recorded results, including the failures.
