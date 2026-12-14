# Benchmark results

**Status: incomplete.** No model has run the current code yet. With a model, tasks 1 and 2 passed and task 8
failed, all on the version before the background fixes; tasks 3-7 have no completed model run. The full
benchmark (eight tasks, several runs each, one model) still has to be run.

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
finished it under the old limit.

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
