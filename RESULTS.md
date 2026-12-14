# Benchmark results

**Status: incomplete.** Tasks 1 and 2 pass on the current version, task 8 fails, and tasks 3-7 have no
completed run. The full benchmark (eight tasks, several runs each, one model) still has to be run.

## Current version (14 December 2026)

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
  background, macOS disables its Save, Save As and Duplicate commands, so the shortcuts do nothing. In a
  separate test, a synthetic "app activated" event sent only to TextEdit enabled them without changing
  the front app. This is not in the agent, and no complete background save has been shown.
- **Changed original.** TextEdit autosaves in place. In a test, a background edit reached the file after
  31 seconds with no save command. In task 8 the file changed 14 seconds before the agent pressed Cmd+S.
- **Simulated typing (a benchmark fault).** In a later test Notes was running with no window open, so
  there was nowhere to type. The setup has to open the note first.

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
