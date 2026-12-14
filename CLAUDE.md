# PROJECT MASTER CONTEXT: macOS computer-use agent (take-home)

## Goal
MCP server that lets a model use Mac apps through the accessibility (AX) tree, plus a harness
and a benchmark. Core principle: an agent that says "done" only when it is done, and never takes
the user's focus, beats a fast one that is sometimes wrong.

Requirements: (1) tools to observe ONE window and click/type/press keys/scroll, each action
returns a tree DIFF, not "ok"; (2) harness: one command, live view of each tool call and diff;
(3) background operation: user's cursor and front app never change; (4) safe failure: if window
closes / element vanishes / state changed since last look, stop and re-observe, never guess.
Benchmark: 8 tasks (3 easy, 3 medium, 2 hard), several runs each, same start state and timeout,
outcomes checked independently of the agent. Report passes, timeouts, false-"done" rate, focus-move
rate, p50/p95 with N stated. Deliverables: code + run instructions, short design note (what the
model sees, how it knows an action worked, ONE ruled-out approach), results including failures.

## About the user
Student learning this from scratch with a mentor. Backend engineer (Java, Postgres, ETL), fine in
Python, new to macOS APIs. MacBook Pro 2019 Intel, macOS 26.x, VS Code, Python 3.13, venv `.venv`.
Project root ~/Documents/Python_MCP. Run scripts from the project root.

## How you (the editor assistant) behave
- Consistency keeper, not an author of future milestones. Do only what is asked. Do not build
  ahead of the current milestone.
- Before editing a file, read it fully. After editing, show the FULL file, not a fragment.
- Never leave duplicate definitions, code after a top-level `return`, or unused imports.
- After every change run: `python -c "import agent.observe, agent.precheck"` and report the output.
- Quote code verbatim when reporting. If unsure or something errors, say so; never guess.
- Mark anything unverified as a HYPOTHESIS. Do not state it as fact.
- Do not delete user scripts (demo/probe files) without asking.

## Layout
- `agent/` = library modules (`__init__.py` empty, `log.py`, `observe.py`, `precheck.py`, `act.py`).
- Project root = runnable scripts (`observe_demo.py`, `stale_demo.py`, `press_demo.py`,
  `fp_demo.py`, `precheck_demo.py`, `diag.py`, `windows_probe.py`, `hello_ax.py`).
- Imports must be `from agent.x import ...` and file names must match exactly.
- Top-level code in modules: imports and definitions only. No stray calls or example prints.

## Hard rules (never break)
1. NEVER use activate, `open -a`, or AppleScript that raises a window inside the agent. They steal
   focus. (Setup/reset scripts may; focus measurement covers only the agent's actions.)
2. NEVER print to stdout in server code. stdout is the MCP protocol channel. Logs go to STDERR as
   JSON lines (fields: ts, t, run, level, event, description, extras). Use `time.monotonic()` for
   durations. `LOG_LEVEL` env var filters.
3. The model sees ONLY ID strings, never AXUIElement handles. Handles live in `Snapshot.handles`.
4. IDs are `s<version>:<index>`. The version is a process-lifetime counter; the index is just the
   walk-order seat number and shifts when the tree changes. An index is NOT an identity.
5. Delivered != done. An accepted action (AX success code) proves nothing. Every action needs an
   observable post-condition (re-observe + diff, window title change, file on disk).
6. Never retry a write without first checking whether the first attempt landed.
7. Never trust the agent's own "done". Independent verifiers check files and real app state.
8. A pid identifies one process lifetime. A pid change means everything known is stale.
9. AX is a view, not ground truth. Never act on an AX answer that another source contradicts.
   "AXWindows empty" does NOT mean "no window" (observed: AXWindows empty while a window was open;
   AXMainWindow/AXFocusedWindow still worked). Conclude "window gone" only when AXWindows,
   AXMainWindow and AXFocusedWindow are ALL empty. Cause of the quirk is unknown.
10. Window-server (Quartz) entries with onscreen=None and name=None are not evidence of a real
    window. Which fields separate real from ghost is an open experiment.
11. Identity attributes (role, path, labels) are compared; state attributes (value, focused,
    enabled) are reported in diffs but never used as identity. Window title is excluded from
    fingerprints (it changes on Save).

## AX error handling (first-class)
NoValue / AttributeUnsupported -> attribute absent (None). InvalidUIElement -> raise ElementGone.
Generic Failure (-25200) on one attribute -> "<unreadable>", counted in `read_errors`.
Anything else -> raise AXUnavailable. `"<unreadable>"` never counts as a label.

## Design as built
- `observe_window(pid)` -> `Snapshot` (version, pid, window_title, nodes, handles, truncated,
  read_errors, window_source). Limits: 400 nodes, depth 12, 200 chars per value.
- `Node` has: id, depth, role, title, desc, value, enabled, focused, parent.
- `fingerprint(snap, id)` = list of (role, label) from window root to node; window level has no label.
- `strength(snap, id)` = "strong" if no other node in the snapshot shares the fingerprint, else "weak".
- `precheck(id, latest_snap)`: reject if version != latest, handle/node missing, element gone,
  role changed, weak (ambiguous), or disabled. Rejection text starts with `REJECTED:` and says
  "Nothing was done." plus what to do next.
- Only the LATEST snapshot (plus the previous one for diffing) is kept in memory.
- Planned action pipeline: VALIDATE -> PRE-CHECK -> ACT -> OBSERVE -> DIFF, with verdict
  `verified` | `delivered-unverified` | `rejected-stale`.
- Diff matches nodes by fingerprint + occurrence number (not by ID). It must report added/removed
  nodes (e.g. save sheet closed) and window title changes, not just value changes. Diffs involving
  weak siblings must say the pairing is by order only.

## Known facts (observed on this machine)
- A live AXUIElement handle returns CURRENT data even from an old snapshot, with no error
  (reproduced twice). Only the version in the ID detects staleness.
- 47-vs-48 node-count variation between snapshots of the same window is unexplained (hypothesis:
  child groups under the zoom button appear/disappear). Confirm by diffing two saved renders.
- Anonymous toolbar buttons (3 in TextEdit) share one fingerprint, so they are "weak" and refused.
- "Edited" is an AXMenuButton (title="Edited", desc="document actions"), disabled in a fresh doc.
  Whether it signals Save is untested.
- Snapshot of TextEdit takes about 100-125 ms for ~48 nodes.

## Roadmap
M0 env/hello DONE. M1 observation DONE. M2 action pipeline and tree diffs implemented. M3 freshness,
process/window checks, and safe rejection implemented. M4 process-targeted input and continuous
front-app/mouse sampling implemented. M5 MCP server implemented with the official `mcp` SDK. M6
live harness implemented. M7 all eight benchmark scenarios, resets, independent verifiers, and
statistics implemented. M8 README, design note, and results report written. The current revision has
passes for tasks 1 and 2 only; task 8 fails and tasks 3-7 have no completed run. A full eight-task benchmark run is still needed (see `RESULTS.md`).

## Current state (UPDATE THIS after each milestone)
- Implemented: observation, role/label fingerprints, strong/weak target checks, snapshot-scoped
  ids, pre-action full-tree comparison, process launch token, matched WindowServer identity,
  post-action tree diffs, focus/type/key/click/scroll/save tools, and MCP `windows`/`observe` tools.
- Focus: the harness samples front-app and mouse changes throughout each run and prints events live.
  Task 8 uses a synthetic Notes text driver during a TextEdit action; it does not simulate a live
  human participant.
- Benchmark: tasks 1-8 have deterministic fixture/reset and independent-verifier code. The
  harness calls models through OpenRouter (`openrouter_adapter.py`); `bench.py` exits before opening
  apps when `OPENROUTER_API_KEY` is missing. Existing root JSON artifacts cover only earlier task 1 and task 3 prototypes; see `RESULTS.md`.
- Logs: by default `bench.py` writes each run's server stderr and harness tracebacks to
  `server_task<T>_run<N>.log` in that run's results directory. With `--verbose` they go to the
  terminal's stderr instead and no log file is written.
- Finder reset (tasks 2 and 4): old benchmark windows are closed before fixtures are touched, with
  Escape sent to Finder if it refuses; if it stays busy, the remaining attempts of that task are
  skipped. Tested with stubs only, not yet against a live stuck Finder.
- Task 5: setup opens TextEdit in the background again and restores the front app, as in the other
  tasks. Its Cmd+Shift+S step cannot work until the agent handles background menus (see task 8).
- `bench.py` shows on-screen instructions (key, checklist, FINISHED/STOPPED) and stops at the daily
  free-request cap with a resume command. Runs ended by a 429 are left out of pass rates, but those
  where the agent had already acted are counted as `cut_off_after_acting` with their verifier result.
- Task 8 live run (2026-12-14 16:07) failed. Probes on 2026-12-14 found why:
  - With TextEdit in the background its Save, Save As and Duplicate menu items are disabled, so their
    shortcuts do nothing. Posting an NSEvent type 13 (AppKitDefined), subtype 1, to the TextEdit pid
    enabled them, and Cmd+Shift+S then opened the Duplicate popover; the front app did not change.
    Subtype 2 disabled them again. Not yet in the agent. A complete background save is UNPROVEN.
  - TextEdit autosaves in place: a background edit reached the original file after 31 s with no save.
    The task 8 original changed on disk 14 s BEFORE the agent's Cmd+S, so autosave explains it.
  - TextEdit deadlocked in a probe that duplicated, renamed, then set AXValue (main thread stuck in
    NSDocument _checkAutosaving...). HYPOTHESIS: the edit ran before the rename had finished.
  - The simulated typing needs an open Notes window; Notes was running with none. Fix not yet tested.
- Open questions: WindowServer-to-AX bounds matching is a conservative hypothesis and needs runs
  with Accessibility and WindowServer permissions on the target Mac. Live task 2
  runs recorded no front-app or cursor changes; the other tasks are unvalidated on this revision. The EVALUATION.md grading criteria were not provided.

## Definition of done for any change
Imports clean, demo script for that step runs, no duplicate definitions, rules above intact,
current-state section updated.
