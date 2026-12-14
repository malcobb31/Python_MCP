# Benchmark results

**Status: incomplete.** In the latest model run (Nemotron), tasks 1, 2, 6 and 7 passed 3/3 and task 8 2/3. The laptop
locked itself during tasks 3, 4 and 5, so those need another run. No false "done" in this run.

## Latest model run, partly behind the lock screen (14 December 2026, 22:47)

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
  `replace_text` and the final newline was kept. One run, not counted above, is not enough to call it fixed.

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
  the rest of a text exactly, was added after this run; no model has used it yet.
- **Task 4: both failures ran out of tool calls** (30 of 30) with no file moved and no claim to be done. The
  limit was meant to be 60, but `bench.py` passed a fixed 30. Fixed; whether the model then passes is untested.
- **Tasks 7 and 8: setup failed when Safari and Notes were not already running.** Safari put a Start Page in
  front of the benchmark's page, and setup could not see a Notes launched after the benchmark started. Both are
  fixed: three cold-start setups and two scripted runs of each task worked. They still need a model run.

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

## Current code, without a model (14 December 2026)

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

## Prototype runs (tasks 1 and 3)

The repository contains older, pre-hardening runs for tasks 1 and 3 only. The JSON rows report
10/10 independently checked outcomes for each task, 0/10 recorded timeouts, and 0 false-done
claims. Their raw prompt-to-end timings give:

| Older task | N | Passes | Recorded timeouts | False done | Runs with any old focus/mouse event | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. Read value | 10 | 10/10 | 0/10 | 0/10 | 0/10 | 16.29s | 48.40s |
| 3. Create and save | 10 | 10/10 | 0/10 | 0/10 | 1/10 | 33.29s | 52.60s |

These values are derived from [bench_task1.json](bench_task1.json) and
[bench_task3.json](bench_task3.json). Those files do not record the model or timeout used, and the
old `focus_moves` field combined front-app changes with pointer movement. They are not comparable
to, or a substitute for, runs of this revision. In one task-3 run the agent reported Save as
unverified even though the independent file check passed; another run was rejected as stale,
observed again, then saved successfully.

The complete command for a reproducible current run is in [README.md](README.md). It writes one
JSON file per scenario into a new timestamped directory.
