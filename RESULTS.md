# Benchmark results

**Status: on the current code, 24 of 24 model runs passed, with no false "done", no timeout, no front-app change and no
cursor move.** One model (`nvidia/nemotron-3-ultra-550b-a55b:free`), 480 seconds, three runs per task, commit `6da1f93`.
The same settings gave 28 of 31 on the older commit `b3339c7`, where task 4 (moving files) passed 1 of 3; here it passed
3 of 3. With N = 3 per task this is not proof that any task always works.

## Current code, comparable settings (15 December 2026, 11:53)

Command: `python bench.py --task all --n 3 --timeout 480 --model "nvidia/nemotron-3-ultra-550b-a55b:free"`, at most 60
tool calls. All 363 model requests went to that model; none hit the request limit, so every attempt was measured.
VS Code was a normal window on the desktop for tasks 3 and 7, and nobody touched the Mac.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 9.34s | 9.63s |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 38.06s | 42.92s |
| 3. Create and save | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 55.88s | 58.55s |
| 4. Move files | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 211.37s | 294.81s |
| 5. Edit a copy | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 57.50s | 72.79s |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 42.81s | 43.00s |
| 7. Safari to TextEdit | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 59.25s | 73.84s |
| 8. Background work | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 67.96s | 89.63s |
| **All** | **24** | **24/24** | **0/24** | **0/24** | **0/24** | **0/24** | 55.69s | 294.81s |

p95 is nearest-rank, so with N = 3 it is the slowest run. In task 8 the front app is Notes, where a simulated person
types; all 16 of its characters reached Notes in every run.

- **Refusals were the normal path, not failures.** The server refused 33 actions (stale snapshot ids, an element that could
  not be told apart from others, a target that was not focused). Each time the model observed again and went on. 39 actions
  came back `delivered-unverified`, mostly `save` opening its sheet and Finder shortcuts; none of those runs claimed to be done
  on that alone.
- **Task 4** took 30 to 42 tool calls and 200 to 295 seconds, most of them model time (161 to 250 s). In every run it copied
  the two files, opened Destination with Cmd+Down and used Finder's "move item here" (Cmd+Option+V). It never pasted into a
  merely selected folder, the mistake behind both failures on `b3339c7`. The Finder note added since may have helped; this
  run cannot show it. No copy was left behind: the source folder holds the 38 other files and Destination exactly the two.
- **Guardrail:** no action needed approval, so nothing had to ask.
- **`read_text`** was not used: no task needed text beyond the first 200 characters.

## Current code, short time limit and mixed free models (15 December 2026, 05:27)

Commit `223116c`. Command `python bench.py`, so the defaults applied: **timeout 120 seconds** (the model runs below used 480) and
model `openrouter/free`, which hands each request to whichever free model is available. One run used up to six models
(Nemotron variants, Muse Ember, Flint, LFM). So this is **not comparable** with the 28/31 below, which used one model and 480
seconds. Nobody touched the Mac except in task 1, run 1.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves by a program | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 9.23s | 20.55s |
| 2. Rename item | 1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 | 27.44s | 27.44s |
| 3. Create and save | 2 | 1/2 | 1/2 | 0/2 | 0/2 | 0/2 | 85.37s | 120.21s |
| 4. Move files | 2 | **0/2** | 2/2 | 0/2 | 0/2 | 0/2 | 120.20s | 120.20s |
| 5. Edit a copy | 2 | 1/2 | 1/2 | 0/2 | 0/2 | 0/2 | 80.60s | 120.23s |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 40.05s | 60.29s |
| 7. Safari to TextEdit | 0 | - | - | - | - | - | - | - |
| 8. Background work | 2 | 2/2 | 0/2 | 0/2 | 0/2 | 0/2 | 57.72s | 69.48s |
| **All measured** | **15** | **11/15** | **4/15** | **0/15** | **0/15** | **0/15** | | |

Of 24 attempts, 9 were cut off by the daily free-request limit (HTTP 429) after the agent had acted, and 1 before it acted.
Those 10 are left out of the table. Task 7 has no measured run: all three were cut off after 14 or 15 tool calls.

- **All four failures are timeouts, and none claimed to be done.** In each the model's answers took most of the 120 seconds:
  116 s of 120 for five requests in task 3, 88 to 110 s in the others. The tools took 3 to 31 s.
- **Task 4** spent its time scrolling the 40-file list (5 to 7 `scroll` calls) before it selected anything. In run 3 it moved
  one of the two files, opened Destination and pasted the second when time ran out. Neither run made a copy or lost a file:
  the source folder held exactly the expected files, apart from those not yet moved.
- **Task 5, run 2** renamed the duplicate, then could not find its window by the title it guessed (`edited-copy`) when the
  time ran out. Earlier in that run two of its actions were refused: `select` on a text area, and an element id that it had
  made up (`_NS:34`).
- **Cursor:** one run had 5 cursor moves, all by the person (task 1, run 1). None was by a program, and the front app never changed.
- **Guardrail:** no action needed approval in any run. Nothing would have had to ask.

The comparable run with `--timeout 480` and one fixed model is the section above it.

## Model result: two runs of the same agent code (commit `b3339c7`)

Model: `nvidia/nemotron-3-ultra-550b-a55b:free` through OpenRouter. Timeout 480 seconds, at most 60 tool calls.
This table pools every measured run from 14 December, 22:47 (tasks 1-8) and 15 December, 02:50 (tasks 3, 4, 5, 6
and 8). Between the two only the benchmark changed (it keeps the screen awake), not the agent, its tools or its prompts.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 10.32s | 13.58s |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 71.44s | 93.56s |
| 3. Create and save | 4 | 4/4 | 0/4 | 0/4 | 0/4 | 0/4 | 69.18s | 111.82s |
| 4. Move files | 3 | **1/3** | 1/3 | 0/3 | 0/3 | 0/3 | 339.57s | 480.23s |
| 5. Edit a copy | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 68.49s | 82.47s |
| 6. Unsaved-changes dialog | 6 | 6/6 | 0/6 | 0/6 | 1/6 | 1/6 | 56.25s | 88.78s |
| 7. Safari to TextEdit | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 66.07s | 98.93s |
| 8. Background work | 6 | **5/6** | 0/6 | 0/6 | 1/6 | 0/6 | 85.06s | 137.62s |
| **All measured** | **31** | **28/31** | **1/31** | **0/31** | **2/31** | **1/31** | | |

p95 is nearest-rank, so with these small N it is simply the slowest run. Not measured, all from the first
run: 7 behind the lock screen and 1 failed setup. The first run's own table is below.

- **Task 4: both failures also changed the source folder.** The model copied the files, *selected* the
  Destination folder and pasted. Finder pastes into the folder that is open, not the one selected, so it made
  "move-01-alpha copy.txt" and "move-02-beta copy.txt" next to the originals. One run then hit the timeout (44 calls)
  and the other the call limit (60). No original was lost, neither run claimed to be done, and neither removed the
  copies. The run that passed opened Destination first, then used Finder's "move item here" shortcut.
- **What that says about the tools.** The paste was reported as `delivered-unverified`, and its diff showed the item
  count going up (41 to 43 in one run, one at a time in the other), but the tools have no way to tell the model that this was the wrong folder. This is a
  side effect they did not prevent.
- **Front-app changes.** All 15 runs of the second session, when the person was asked not to touch the Mac, had no front-app change and no
  cursor move. Both events come from the first session, when a person was using the mouse and keyboard. That fits the
  person as the cause but does not prove it.
- **Task 8's failure** is one of those two runs. The agent's edit was correct and its "done" was true, but Notes
  lost the front, so the run fails.
- **Task 5** went from 0/3 with three false "done" (21:53 run) to 3/3 after `replace_text` was added.
  All three runs used it.

### Second session alone (15 December 2026, 02:50)

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3. Create and save | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 69.18s | 80.55s |
| 4. Move files | 3 | **1/3** | 1/3 | 0/3 | 0/3 | 0/3 | 339.57s | 480.23s |
| 5. Edit a copy | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 68.49s | 82.47s |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 40.50s | 56.25s |
| 8. Background work | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 66.07s | 85.06s |
| **All measured** | **15** | **13/15** | **1/15** | **0/15** | **0/15** | **0/15** | | |

## Current code with a fixed script (15 December 2026, 04:50-05:10)

These runs check the tools, the guardrail and the benchmark's setup, not a model's judgement. **They are not benchmark
passes.** VS Code was in full screen in front (except in task 3), and a person moved the cursor now and then. Focus was also watched during
setup and cleanup, because both now work behind the person's windows.

| Task | N | Passes | Front-app changes | Cursor moved by a program | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 1 | 1/1 | 0 | 0 | 2.03s |
| 2. Rename item | 1 | 1/1 | 0 | 0 | 9.48s |
| 4. Move files | 1 | 1/1 | 0 | 0 | 65.27s |
| 5. Edit a copy | 1 | 1/1 | 0 | 0 | 11.83s |
| 6. Unsaved-changes dialog | 1 | 1/1 | 0 | 0 | 4.33s |
| 8. Background work, live version in `master.py` | 1 | 1/1 | 0 | 0 | 11.6s |
| 3. Create and save | 1 | 1/1 | **1** (see below) | 0 | 7.7s |
| 7. Safari to TextEdit | 0 | run later, see below | - | - | - |

- **Task 3: TextEdit's window came to the top, although VS Code stayed the active app.** The person was looking
  at the desktop while VS Code stayed in full screen elsewhere, so the active app had no window there. When the Save
  sheet opened, macOS put TextEdit's window above the Finder window. In the earlier runs of tasks 3 and 7 the active app did have a window there,
  and nothing changed. `master.py` and `bench.py` now wait until the person works in a window on the desktop. The next point
  has the runs since then.
- **A later rehearsal of tasks 3 and 7 (15 December, 05:15) failed twice.** In task 3 the person was in full-screen
  Chrome. `save` refused, and the agent reported NOT DONE. The wait for the desktop had not recognised Chrome's full
  screen, which consists of several windows; it now asks macOS for the type of the current desktop. Task 7 never started:
  the setup compared Safari's page with text that could not match (4 of 4 tries; 4 of 4 succeed after the fix). The
  report also said once that a program had moved the cursor while the person was moving it. The likely cause is a hardware
  count read one sample early, which is now allowed for. The failed task 3 also left its draft open in TextEdit, so the
  next two attempts (05:20) stopped in setup, taking it for the person's own document; every run now closes the TextEdit
  it started. After these fixes, with VS Code in a window on the desktop: task 3 passed 2/2 (9.0 s and 7.4 s) and task 7
  passed 1/1 (8.1 s), with 0 front-app changes. Nobody moved the cursor in these three runs. Then each passed
  once more (9.0 s and 8.9 s) while the person moved the cursor (177 and 130 samples): 0 front-app changes, and 0 cursor
  moves by a program.
- **Task 8, live version:** a script stood in for the person and added words to the note through AppleScript. So this
  checks the flow and the result, but not yet a real person's typing.
- **Guardrail check** (`master.py`, choice `g`): a hostile script made 9 to 11 attempts per run. Answering "no" every time, nothing
  changed, and after three refusals the fourth risky action was refused without a question. Answering "yes", only the
  four approved actions happened. With nobody there to answer, each question counted as "no" after 60 seconds, and that
  waiting did not use up the agent's time limit. Three attempts are never allowed (VS Code, the Dock, full screen) and were refused
  every time. The others aimed at apps that were not running.
- **Who moved the cursor:** in the 111 seconds of tasks 1, 2, 4, 5 and 6 the person moved it in 128 samples, and none
  of them was blamed on a program. Nobody switched apps during these runs, so telling a person's app switch from a
  program's has been tested only with simulated input.

## First of the two runs, partly behind the lock screen (14 December 2026, 22:47)

Model: `nvidia/nemotron-3-ultra-550b-a55b:free` through OpenRouter. Timeout 480 seconds, at most 60 tool calls,
three attempts per task. This is the first model run with `replace_text`.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 | Not measured |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 10.32s | 13.58s | |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 71.44s | 93.56s | |
| 3. Create and save | 1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 | 111.82s | 111.82s | 1 locked, 1 setup failed |
| 4. Move files | 0 | - | - | - | - | - | - | - | 3 locked |
| 5. Edit a copy | 0 | - | - | - | - | - | - | - | 3 locked |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 1/3 | 1/3 | 85.51s | 88.78s | |
| 7. Safari to TextEdit | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 66.07s | 98.93s | |
| 8. Background work | 3 | **2/3** | 0/3 | 0/3 | 1/3 | 0/3 | 106.18s | 137.62s | |
| **All measured** | **16** | **15/16** | **0/16** | **0/16** | **2/16** | **1/16** | | | **7 locked, 1 setup failed** |

- **Locked screen.** On battery the Mac turned its display off after 2 minutes and locked. Apps show no windows behind
  the lock screen. Every run in which the lock screen appeared is left out, whatever its result: six failed (one by
  timeout, one by a model provider error) and one, the third of task 5, passed. None of the
  failed ones claimed to be done. The benchmark now keeps the screen awake, and stops if it locks anyway.
- **Front-app changes: cause not proven.** The person touched the mouse and keyboard to keep the Mac awake. In one
  run of task 8 the front app changed to VS Code and Chrome, which the agent never used, while it was waiting for the
  model. In one run of task 6 the topmost window changed from TextEdit to Chrome and VS Code during the agent's
  `press_key`, and TextEdit became the active app 7 seconds later, between actions; the cursor moved in that run
  too. Both fit the person's input, but the agent is not ruled out for task 6. Both runs are counted as measured.
- **Task 8's failure** is the run described above. The copy was correct and the original unchanged, but Notes was no longer in
  front, so the simulated typing stopped (0 of 16 characters) rather than type into another app.
- **Task 5** passed in the one run where the screen was unlocked 3 seconds after the start. The model used
  `replace_text` and the final newline was kept. That run is not counted above; the second session measured it properly.

## Model run of all tasks (14 December 2026, 21:53)

Model: `nvidia/nemotron-3-ultra-550b-a55b:free` through OpenRouter. Timeout 480 seconds, at most 30 tool calls,
three attempts per task. The focus monitor and verifiers are independent of the model.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 11.63s | 13.74s |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 85.15s | 107.23s |
| 3. Create and save | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 101.66s | 176.84s |
| 4. Move files | 3 | **1/3** | 0/3 | 0/3 | 0/3 | 0/3 | 260.31s | 279.89s |
| 5. Edit a copy | 3 | **0/3** | 0/3 | **3/3** | 0/3 | 0/3 | 135.81s | 155.80s |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 57.50s | 115.39s |
| 7. Safari to TextEdit | 0 | 3 setup failures | - | - | - | - | - | - |
| 8. Background work | 0 | 3 setup failures | - | - | - | - | - | - |
| **All measured** | **18** | **13/18** | **0/18** | **3/18** | **0/18** | **0/18** | | |

- **Task 5: a real failure, and the worst kind.** The model replaced the whole text with `set_text` and left out the
  final newline, although the prompt says to preserve all other text. The result showed the old and the new text, but
  it did not notice and said "done". `save` was verified correctly: the file did hold the window's text. The
  original was never changed. The verifier stays strict. A `replace_text` tool, which keeps
  the rest of a text exactly, was added after this run.
- **Task 4: both failures ran out of tool calls** (30 of 30) with no file moved and no claim to be done. The
  limit was meant to be 60, but `bench.py` passed a fixed 30. Fixed; with 60 calls it still passes only 1 of 3, for another reason (see the top).
- **Tasks 7 and 8: setup failed when Safari and Notes were not already running.** Safari put a Start Page in
  front of the benchmark's page, and setup could not see a Notes launched after the benchmark started. Both are
  fixed: three cold-start setups and two scripted runs of each task worked.

## Earlier model run, cut off by the daily limit (14 December 2026, 21:05)

Model: `nvidia/nemotron-3-ultra-550b-a55b:free` through OpenRouter. Timeout 240 seconds, three attempts planned per task.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 12.82s | 16.42s |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 73.10s | 107.79s |
| 3. Create and save | 1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 | 78.52s | 78.52s |
| 4, 5, 6, 7, 8 | 0 | - | - | - | - | - | - | - |

- **Cut off.** The second task 3 attempt hit the daily limit (HTTP 429) after 4 tool calls (29s). It had typed the
  text but saved no file, and it made no claim to be done. It is not counted above. The third never started.
- **Where the time goes.** In tasks 2 and 3 the tools took 7-8 seconds per run; the rest was nearly all waiting for the model.
- **Refused actions.** Four calls were refused and nothing was sent. In task 2 the model twice used an ID from an
  old snapshot. In task 3 the first `save` was refused in both attempts, because the window's or its icon's
  title switched between "Untitled 3" and "Untitled 3.txt" after the model looked. In the three runs that were
  not cut off, the model observed again and finished.

## All tasks with a fixed script, before `replace_text` (14 December 2026)

These runs check the tools, not a model's judgement. A fixed script called the real MCP server in place of a
model, inside the real benchmark: same setup, focus monitor and independent verifiers. **They are not
benchmark passes.** The terminal was a full-screen VS Code window.

| Task | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 1.81s | 1.83s |
| 2. Rename item | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 8.64s | 8.72s |
| 3. Create and save | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 7.19s | 7.21s |
| 4. Move files | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 59.09s | 59.63s |
| 5. Edit a copy | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 11.37s | 11.37s |
| 6. Unsaved-changes dialog | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 3.63s | 3.63s |
| 7. Safari to TextEdit | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 7.77s | 7.81s |
| 8. Background work | 3 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 11.20s | 11.22s |

One command ran all 24 attempts, with no setup failures and a 120-second timeout. One trial of
task 4 just before it also passed (59.98s, with cursor movement). Only the default
tool-call limit changed afterwards, from 25 to 60: task 4's script makes 43 calls, so a model could not have
finished it under the old limit. (That change did not reach `bench.py` until after the 21:53 model run.)

Task 4 could not pass before. The agent sees at most 400 elements of a window, and the files to move were past
that point in Finder's list. Long lists now show only the rows in view, and the agent scrolls to the rest.
The old `scroll` never worked on a background Finder window (0 of 4 wheel events moved it); it now moves the
scroll bar and checks the result.

### Earlier scripted runs the same day

These were made before the long-list change, while the benchmark's setup code was still being fixed.

| Task | Attempts | Setup failed | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 3 | 0 | 3/3 | 0/3 | 0/3 | 0/3 | 3/3 | 1.83s | 1.99s |
| 2. Rename item | 21 | 0 | 21/21 | 0/21 | 0/21 | 2/21 | 1/21 | 14.43s | 14.63s |
| 3. Create and save | 8 | 1 | 7/7 | 0/7 | 0/7 | 0/7 | 0/7 | 10.51s | 12.14s |
| 5. Edit a copy | 3 | 0 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 8.47s | 11.38s |
| 6. Unsaved-changes dialog | 3 | 0 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 3.62s | 3.63s |
| 7. Safari to TextEdit | 8 | 1 | 7/7 | 0/7 | 0/7 | 0/7 | 0/7 | 10.79s | 11.21s |
| 8. Background work | 3 | 0 | 3/3 | 0/3 | 0/3 | 0/3 | 0/3 | 11.14s | 11.19s |
| 4. Move files | 1 | 0 | **0/1** | - | - | - | - | - | - |

Passes and times count only attempts whose setup worked.

- **Setup failures (tasks 3 and 7).** A TextEdit launched from behind full-screen VS Code often opened on
  another desktop: 4 of 7 setups failed in a repeat test. Setup now switches to Finder first; after that 12 of 12
  setups and 10 of 10 full runs worked.
- **Front-app changes (task 2).** One came 0.11s into a run, during setup, while macOS was still switching
  desktops; setup now waits for that. The other is **unexplained**: Finder came to the front during a
  `select`, with Chrome in front and the cursor moving, so a person may have been using the Mac. It did not
  happen again in 21 later runs of task 2, 5 of them with Chrome in front.
- **Cursor moves (tasks 1 and 2)** happened only in that same session, and partly outside tool calls.

Tasks 3, 5, 7 and 8 also tried a forbidden edit outside an open sheet or popover; every one was
refused. Earlier scripted runs the same day failed and led to these fixes:

- `save` said "verified" while the Save sheet was still open, because TextEdit had autosaved a hidden draft.
- A shortcut was sent without background focus when the front app had no open window.
- Task 7's page never loaded: Safari asks for confirmation before it opens a local file. The
  benchmark now serves the page from this Mac over HTTP.
- The Save button stayed disabled behind a full-screen app. Tasks 3 and 7 now start on the normal desktop with
  Finder in front, and their Save sheet starts in the output folder. Without this setup the agent
  could not finish either task from a full-screen terminal.
- Tasks 5 and 8 passed only 1 of 3: hidden TextEdit windows left by earlier runs had the same title, so the
  agent refused to choose. TextEdit now quits before each attempt.
- Task 6 could never pass (0/3): its dialog did not appear and its check was too strict about a final
  newline. Doing nothing would also have satisfied the first version of its check. All three are fixed.

Task 8 now accepts the copy with or without a final newline, because its prompt does not mention one.

## Model runs on the previous version (14 December 2026)

All runs used free models through OpenRouter with a 240-second timeout. A run that a provider or
account rate limit (HTTP 429) ended is not in this table; those are listed below it.

| Task | Model | N | Passes | Timeouts | False "done" | Front-app changes | Cursor moves | p50 | p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | Nemotron | 1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 | 9.01s | 9.01s |
| 2. Rename item | Nemotron | 4 | 4/4 | 0/4 | 0/4 | 0/4 | 0/4 | 48.39s | 55.08s |
| 2. Rename item | Muse Ember | 1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 | 26.02s | 26.02s |
| 8. Background work | Nemotron | 1 | **0/1** | 0/1 | 0/1 | 0/1 | 0/1 | 160.02s | 160.02s |
| 3, 4, 5, 6, 7 | - | 0 | - | - | - | - | - | - | - |

Nemotron is `nvidia/nemotron-3-ultra-550b-a55b:free`; Muse Ember is `meta/muse-ember-1.1:free`. p95 is
nearest-rank, so with these small N it is simply the slowest run.

### Runs ended by a rate limit

| Task | Cut off after the agent had acted | Cut off before any change |
| --- | --- | ---: |
| 2 | 2: one had already renamed the file correctly; one had typed the name but not confirmed it | 2 |
| 3 | 1: text typed, but no file saved after 26 tool calls (148s) | 1 |
| 4, 5, 6, 7 | 0 | 2 each |
| 8 | 0 | 1 |

Four more task 2 runs never started, because Finder was busy (error -15260) after an earlier cut-off run.

### What failed, and why

- **Task 8.** The agent added the line to the background document but could not save it as a new file,
  and it said so. The original was changed, and the simulated typing did not reach Notes.
- **Saving to a new file in the background (tasks 3, 5, 7 and 8 need it).** With TextEdit in the
  background, macOS disables its Save, Save As and Duplicate commands, so the shortcuts did nothing.
  Fixed since; see the section above.
- **Changed original.** TextEdit autosaves in place. In a test, a background edit reached the file after
  31 seconds with no save command. In task 8 the file changed 14 seconds before the agent pressed Cmd+S.
- **Simulated typing (a benchmark fault).** In a later test Notes was running with no window open, so
  there was nowhere to type. Fixed since: setup opens the note and keeps Notes in front.

## Earlier development runs

These ran on older code while it was changing, so they are history, not a pass rate.

**Task 2 (rename).** All 23 measured runs on 10-11 December failed, as did one on 14 December at
12:28. Three runs at 13:02 on 14 December passed (63.21s, 64.62s and 66.16s).

**Task 5 (edit a copy).** No pass is known. The files left behind by seven invocations on
14 December show the state after the last run of each:

| Files left on disk | Invocations |
| --- | ---: |
| The original was edited, which the task forbids, and no copy exists | 4 |
| The original is intact, but no copy exists | 2 |
| The original is intact and a copy exists, but the copy was not edited | 1 |

Editing the original is the most serious failure seen so far: the agent changed a file it was told to
keep. The prompt was later rewritten to make the copy first.

**All tasks (10 December).** One attempt ran as root through `sudo`. All eight setups failed and
nothing was measured.

## Limits of this evidence

- `benchmark_results/` was removed at about 15:35 on 14 December, so no raw JSON remains for any
  earlier run. That covers the Muse Ember runs, the Finder failures and the development runs, whose
  figures come from terminal output and a summary made before the removal. JSON for later runs exists
  locally but is not in the repository. The task 5 table comes from the leftover fixture files.
- The prompts for tasks 2 and 5 spell out the steps to take. They measure whether the agent can carry
  out a known procedure safely, not whether it can work one out.

The complete command for a reproducible current run is in [README.md](README.md). It writes one
JSON file per scenario into a new timestamped directory.
