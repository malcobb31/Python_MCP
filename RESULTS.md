# Benchmark results

## This revision

An attempted run on 2026-12-10 used `sudo su -` and ran as root. All eight scenarios failed
during fixture setup (TextEdit, Finder, or Safari reported “Application isn’t running”); therefore
there were **0 measured runs**. This is an environment/setup failure, not an agent task failure.
Passes, timeouts, false-done rate, focus rate, and latency are unavailable for the current
implementation. The attempt used `gemini-3-flash-preview` with a 120-second timeout, but no model
calls were made. `bench.py` now refuses to start when run as root. Run it from the logged-in user's
terminal, with `GEMINI_API_KEY` set there.

| Scenario | Runs | Passes | Timeouts | False done | Front-app changes | Prompt-to-end p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1. Read value | 0 | — | — | — | — | — |
| 2. Rename item | 0 | — | — | — | — | — |
| 3. Create and save | 0 | — | — | — | — | — |
| 4. Move selected items | 0 | — | — | — | — | — |
| 5. Edit and save a copy | 0 | — | — | — | — | — |
| 6. Cancel an interrupted close | 0 | — | — | — | — | — |
| 7. Transfer information across apps | 0 | — | — | — | — | — |
| 8. Work in background during other-app input | 0 | — | — | — | — | — |

## Earlier prototype artifacts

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
observed again, then saved successfully. Tasks 2 and 4–8 have no earlier artifacts.

The complete command for a reproducible current run is in [README.md](README.md). It writes one
JSON file per scenario into a new timestamped directory.
