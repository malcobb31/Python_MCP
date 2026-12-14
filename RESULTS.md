# Benchmark results

**Status: incomplete.** Only task 2 has measured runs on the current revision, and there are only
two. The full benchmark (eight tasks, several runs each) still has to be run.

## Current revision (2026-12-14)

Model `meta/muse-ember-1.1:free` through OpenRouter, 240-second timeout, two invocations:

| Task 2: rename a file | Run at 15:26 | Run at 15:29 |
| --- | ---: | ---: |
| Runs requested | 1 | 5 |
| Setup failures (not measured) | 0 | 4 |
| Measured runs (N) | 1 | 1 |
| Passes | 1/1 | 0/1 |
| Timeouts | 0/1 | 0/1 |
| False "done" claims | 0/1 | 0/1 (no answer given) |
| Runs with front-app changes | 0/1 | 0/1 |
| Runs with cursor movement | 0/1 | 0/1 |
| Prompt-to-end time | 26.02s | 25.29s (ended by error) |

Over both, that is 1 pass in 2 measured runs. With N=1 per invocation, p50 and p95 are just that one
time and say nothing about the spread.

Tasks 1 and 3-8 have **no measured runs** on this revision. The setup code for tasks 2, 4 and 5
changed after these runs and has not been exercised live.

### What failed

- **Provider rate limit (15:29, run 1).** The model had typed the new filename but got HTTP 429
  before it could press Return. The file was not renamed and no other file changed. It is counted as
  a failed run.
- **Finder busy (15:29, runs 2-5).** Setup failed with Finder error -15260, so the agent never
  started. The likely cause, not reproduced, is that run 1 left Finder's rename box open and the next
  setup changed the files under it. Setup now closes old benchmark windows first and stops the task
  if Finder stays busy.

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

- The raw JSON for the runs above is no longer available: the `benchmark_results/` folder was removed
  on 14 December. The task 2 figures come from terminal output and a summary made from the JSON
  before that. The task 5 table comes from the leftover fixture files.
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
observed again, then saved successfully. No raw files remain for
any other task.

The complete command for a reproducible current run is in [README.md](README.md). It writes one
JSON file per scenario into a new timestamped directory.
