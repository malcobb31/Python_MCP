# Debug macOS Finder Accessibility Snapshot Instability in Python MCP Agent

I am building a Python MCP server that allows an AI model to interact with macOS applications using the macOS Accessibility API.

Project: `/Users/khushant/Documents/Python_MCP`

Environment:
- macOS
- Python 3.13
- MacBook Pro, 8 GB RAM
- MCP server using FastMCP
- Accessibility permission is granted.
- Model: `meta/muse-ember-1.1:free`
- Benchmark: Finder file rename task.

## 1. Expected benchmark behavior

Rename `draft-to-rename.txt` to `approved-report.txt` inside a synthetic Finder benchmark folder containing decoy files.

Expected interaction sequence:

1. Observe Finder's accessibility tree.
2. Find the `AXRow` containing `draft-to-rename.txt`.
3. Call `select(element_id)` on that row.
4. Re-observe Finder.
5. Press Return on the focused Finder list outline to enter inline rename mode.
6. Re-observe and locate the active, focused filename `AXTextField`.
7. Use Command+A to select the existing filename.
8. Use `type_text()` to enter `approved-report.txt`.
9. Press Return to commit.
10. Re-observe Finder and verify the new filename.
11. Run the independent filesystem verifier.

Important: Do not use `AXPress` on an `AXRow`. A dedicated `select()` operation was introduced because Finder previously rejected AXPress on rows.

## 2. Latest benchmark execution

Command:

```bash
python -u bench.py --task 2 --n 1 --timeout 240 --model "meta/muse-ember-1.1:free"
```

The run started successfully:

```text
ACCESSIBILITY PERMISSION: trusted
MODEL_USED: meta/muse-ember-1.1:free
```

However, the first Finder observation repeatedly generated snapshots that were considered unstable.

Relevant logs:

```text
window_fallback:
AXWindows unavailable/empty; using AXMainWindow instead

attr_unreadable:
AX failure (-25200) while reading AXValue

attr_unreadable:
AX failure (-25200) while reading AXDescription

snapshot_partial:
15 attribute read(s) failed

snapshot 1 built
nodes: 270

snapshot 2 built
nodes: 271

snapshot 3 built
nodes: 271
```

This continued across multiple snapshots.

Eventually, the MCP tool returned:

```text
The accessibility tree is still changing.
No action-ready snapshot was issued.
Call observe(app, title) again.
```

The model tried observing Finder again, but the same issue continued.

**The model never reached the `select()` operation.**

## 3. Final benchmark result

```text
INDEPENDENT VERIFIER:
{
  'ok': False,
  'correct_ignoring_timeout': False,
  'false_done': False,
  'timed_out': False,
  'elapsed': 17.37,
  'why': "renamed=False
          target_content_intact=True
          decoys_intact=True
          exact_file_set=False
          missing_paths=['approved-report.txt']
          unexpected_paths=['draft-to-rename.txt']"
}
```

The original file still exists, its contents are intact, and the decoy files are intact. No rename occurred.

A separate provider error also occurred:

```text
openai.RateLimitError:
Error code: 429 - Provider returned error
```

This happened after repeated observation attempts. Treat this as a separate model-provider quota/rate-limit issue, not as the cause of Finder snapshot instability.

## 4. Investigation required

Inspect the actual implementation, particularly:

- `agent/pipeline.py`
- `agent/observe.py`
- `agent/precheck.py`
- `agent/act.py`
- `server.py`

Focus on the `settle()` method and tree-signature comparison.

### A. Snapshot instability

- Why does the snapshot node count change from 270 to 271?
- Which exact node or field changes between consecutive snapshots?
- Is the tree genuinely changing, or is the signature comparison detecting irrelevant/transient changes?
- Are AXUIElement references, descriptions, values, selected states, or other unstable attributes causing false differences?
- Is snapshot comparison correctly normalizing unreadable attributes?

### B. Accessibility read failures

- Investigate repeated `-25200` errors while reading `AXValue` and `AXDescription`.
- Determine whether these are transient read failures, unsupported attributes, or an observation implementation problem.
- Check whether partially unreadable attributes cause the entire snapshot to be considered unstable.

### C. Window identity

- Investigate why `AXWindows` is unavailable or empty and why the implementation falls back to `AXMainWindow`.
- Confirm that the fallback still identifies the correct Finder window.
- Ensure window identity validation is not causing unnecessary instability.

### D. Settle logic

- Inspect how consecutive snapshots are compared.
- Determine whether settle can incorrectly reject a practically stable Finder accessibility tree.
- Check whether failed attribute reads are handled consistently between snapshots.
- Ensure a snapshot is never marked action-ready using stale or ambiguous element identities.

## 5. Safety and architecture requirements

Do NOT solve this by:

- Removing tree stability checks.
- Ignoring all Accessibility API errors.
- Increasing retries indefinitely.
- Allowing stale element IDs.
- Disabling process/window identity checks.
- Weakening element uniqueness validation.
- Allowing actions on ambiguous rows.
- Treating an accepted action as proof it succeeded.

The MCP server must remain fail-closed.

Every action must still validate the element against the latest valid snapshot, verify process/window identity, and verify the result after the action.

The Finder rename must only be reported successful after the independent filesystem verifier confirms it.

## 6. Expected deliverables

1. Identify the root cause from the code, not just speculate from logs.
2. Explain exactly why Finder snapshots are repeatedly considered unstable.
3. Identify the specific functions and lines requiring modification.
4. Propose a minimal, targeted fix.
5. Preserve existing functionality and safety checks.
6. Provide complete updated files, not partial snippets or diffs.
7. Ensure compatibility with Python 3.13 and macOS.
8. Include targeted diagnostic logging to identify future snapshot instability.

If logs are insufficient to establish the root cause, add targeted diagnostics first rather than guessing.

## 7. Success criteria

After changes, rerun:

```bash
python -u bench.py --task 2 --n 1 --timeout 240 --model "meta/muse-ember-1.1:free"
```

Expected behavior:

- Finder observation produces a stable, action-ready snapshot.
- The model identifies the correct AXRow.
- `select()` succeeds and selection is verified.
- Return activates inline rename mode.
- The focused editing field is identified.
- The filename is changed and committed.
- Final Finder observation confirms the new name.
- Independent verifier returns `ok=True`.

**Priority: Fix snapshot instability first. Do not change the rename interaction until the observation pipeline reliably produces a valid action-ready Finder snapshot.**
