#!/usr/bin/env python3
"""Applies four related changes to a checkout of the macOS-AX MCP project.

Run from the project root (venv active):

    python apply_outside_editor_patch.py

What it changes, and why (each file is patched ALL-OR-NOTHING, with a <file>.bak written first; if any
snippet is not found exactly, that file is left untouched and the script says which snippet failed):

  agent/observe.py   Finder's inline-rename editor is a focused AXTextField whose AXParent chain ends at the
                     AXApplication (no AXWindow above it). The one-window walk never saw it. Now, when the app's
                     AXFocusedUIElement is a text-entry role with NO AXWindow ancestor, it is appended to the
                     snapshot as an extra root node, marked "(outside window ...)". Everything else is unchanged.
  agent/pipeline.py  (a) the Finder status bar's free-space figure ("611.14 GB available") drifted between
                     observe and act and caused "state changed" rejections; only that figure is normalised.
                     (b) when two tree signatures differ, the first differences are written to the log.
                     (c) an action with no declared expectation no longer returns "verified" merely because
                     SOMETHING changed; it returns "changed-unverified".
  server.py          prints a message for the new verdict.
  harness.py         counts the new verdict in the 'unverified' tally.
  bench.py           Task 2 prompt: drive the out-of-window editor with set_text + Return instead of Cmd+A + typing.
"""
import argparse
import shutil
import sys
from pathlib import Path

PATCHES = {}

# ------------------------------------------------------------------ agent/observe.py
PATCHES["agent/observe.py"] = [
    ("Node.outside_window field",
     r'''    identifier: str | None = None
    selected: bool | None = None
    value_element: object | None = field(default=None, repr=False, compare=False)
''',
     r'''    identifier: str | None = None
    selected: bool | None = None
    outside_window: bool = False
    value_element: object | None = field(default=None, repr=False, compare=False)
'''),

    ("_outside_window_editor helper",
     r'''def observe_window(pid, title=None):
    ax_app = AXUIElementCreateApplication(pid)
''',
     r'''_EDITOR_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
_ANCESTOR_HOPS = 12


def _outside_window_editor(ax_app):
    """The app's focused text-entry element, but only when it lives outside every AXWindow.

    Finder's inline rename editor is exposed that way: its AXParent chain ends at the AXApplication,
    AXFocusedWindow is None while it is active, and it is not a child of the observed window. It is the
    element that receives the keystrokes, so the observer must be able to see it. Anything with an
    AXWindow ancestor is left alone (it is already in the tree, or it belongs to another window).
    """
    focused = _try_read_attr(ax_app, "AXFocusedUIElement")
    if focused is None:
        return None
    if _try_read_attr(focused, kAXRoleAttribute) not in _EDITOR_ROLES:
        return None
    current = focused
    for _ in range(_ANCESTOR_HOPS):
        parent = _try_read_attr(current, "AXParent")
        if parent is None:
            return focused
        if _try_read_attr(parent, kAXRoleAttribute) == "AXWindow":
            return None
        current = parent
    return None  # chain too deep to be sure: stay conservative and leave it out


def observe_window(pid, title=None):
    ax_app = AXUIElementCreateApplication(pid)
'''),

    ("append the editor after the window walk",
     r'''    _walk(window, 0, snap, [0])
    debug("window_identity_evidence", "Window identity resolution", snapshot=snap.version,
          identity=identity, root_identifier=snap.nodes[0].identifier, **evidence)
''',
     r'''    counter = [0]
    _walk(window, 0, snap, counter)
    window_node_count = len(snap.nodes)
    editor = _outside_window_editor(ax_app)
    if editor is not None and counter[0] < MAX_NODES:
        _walk(editor, 0, snap, counter)
        if len(snap.nodes) > window_node_count:
            snap.nodes[window_node_count].outside_window = True
    debug("window_identity_evidence", "Window identity resolution", snapshot=snap.version,
          identity=identity, root_identifier=snap.nodes[0].identifier,
          outside_window_editor=len(snap.nodes) > window_node_count, **evidence)
'''),

    ("render marker",
     r'''        if node.selected is True:
            parts.append("(selected)")
        lines.append(" ".join(parts))
''',
     r'''        if node.selected is True:
            parts.append("(selected)")
        if node.outside_window:
            parts.append("(outside window: the app's focused text editor)")
        lines.append(" ".join(parts))
'''),
]

# ------------------------------------------------------------------ agent/pipeline.py
PATCHES["agent/pipeline.py"] = [
    ("imports",
     r'''import time

from agent.observe import (
    AXUnavailable,
''',
     r'''import re
import time

from agent.log import debug
from agent.observe import (
    AXUnavailable,
'''),

    ("free-space normalisation + signature diff helper",
     r'''def _signature_value(node):
    value = node.value

    # Finder can return an AXUIElement reference instead of a
    # meaningful value. Its memory address changes between snapshots.
    if isinstance(value, str) and value.startswith("<AXUIElement "):
        return "<AXUIElement>"

    return value
''',
     r'''# Finder's status bar shows live free disk space ("611.14 GB available"). It drifts while the agent waits
# for the model, which made run_action reject a perfectly good target as "state changed". Only that figure
# is normalised; the selection count in the same string ("1 of 13 selected") still counts.
_FREE_SPACE = re.compile(r"[\d.,]+\s*(?:[KMGT]?B|bytes)\s+available", re.IGNORECASE)


def _signature_value(node):
    value = node.value

    # Finder can return an AXUIElement reference instead of a
    # meaningful value. Its memory address changes between snapshots.
    if isinstance(value, str) and value.startswith("<AXUIElement "):
        return "<AXUIElement>"

    if node.identifier == "statusBarText" and isinstance(value, str):
        return _FREE_SPACE.sub("<free space> available", value)

    return value


def _signature_differences(before, live, limit=6):
    """First differing header fields / node tuples between two snapshots. For logs only."""
    sig_before, sig_live = _tree_signature(before), _tree_signature(live)
    out = []
    names = ("pid", "process_token", "window_identity", "window_title", "truncated")
    for name, a, b in zip(names, sig_before[:5], sig_live[:5]):
        if a != b:
            out.append({"field": name, "before": a, "live": b})
    nodes_before, nodes_live = sig_before[5], sig_live[5]
    if len(nodes_before) != len(nodes_live):
        out.append({"field": "node_count", "before": len(nodes_before), "live": len(nodes_live)})
    for index, (a, b) in enumerate(zip(nodes_before, nodes_live)):
        if a != b and len(out) < limit:
            out.append({"node_index": index, "before": a, "live": b})
    return out[:limit]
'''),

    ("log why a signature mismatch happened",
     r'''    if _tree_signature(before) != _tree_signature(live):
        return _rejected(
''',
     r'''    if _tree_signature(before) != _tree_signature(live):
        debug("signature_mismatch", "tree signature differs between observe and act",
              differences=_signature_differences(before, live))
        return _rejected(
'''),

    ("an unspecific change is not 'verified'",
     r'''    elif expected_field is None:
        action_verdict = "verified" if (added or removed or changes or title) else "delivered-unverified"
''',
     r'''    elif expected_field is None:
        # Something changed, but nothing ties it to the intended effect (a toolbar button swapping is
        # not proof that rename mode started). Say so instead of claiming "verified".
        action_verdict = "changed-unverified" if (added or removed or changes or title) else "delivered-unverified"
'''),
]

# ------------------------------------------------------------------ server.py
PATCHES["server.py"] = [
    ("message for the new verdict",
     r'''        if r["verdict"] == "delivered-unverified":
            lines.append("The expected result could not be verified. Observe and check.")
''',
     r'''        if r["verdict"] == "delivered-unverified":
            lines.append("The expected result could not be verified. Observe and check.")
        elif r["verdict"] == "changed-unverified":
            lines.append("The window changed, but nothing here confirms the intended effect. "
                         "Read the diff, then observe and check before relying on it.")
'''),
]

# ------------------------------------------------------------------ harness.py
PATCHES["harness.py"] = [
    ("count the new verdict",
     r'''        if "verdict: delivered-unverified" in result_text or "delivered-unverified" in result_text:
''',
     r'''        if "verdict: delivered-unverified" in result_text or "verdict: changed-unverified" in result_text:
'''),
]

# ------------------------------------------------------------------ bench.py
PATCHES["bench.py"] = [
    ("task 2 prompt: drive the editor with set_text + Return",
     r'''            "Re-observe and locate the active, focused filename AXTextField. "
            "Do not use set_text on the ordinary non-editing filename field. "
            "Use Command+A to select the entire filename, then use type_text "
            "to enter 'approved-report.txt'. "
            "Press Return on the focused editing field to commit the rename. "
''',
     r'''            "Re-observe. The inline editor appears as an extra AXTextField marked '(outside window ...)' "
            "whose value is the current filename. "
            "Call set_text on that editor with the full new name 'approved-report.txt'. "
            "Re-observe, then press_key Return on the editor to commit the rename. "
'''),
    ("task 2 prompt: last sentence",
     r'''            "or a delivered-unverified action."
''',
     r'''            "or any unverified action; confirm by observing the tree."
'''),
]


def apply(root: Path) -> int:
    failures = 0
    for rel, edits in PATCHES.items():
        path = root / rel
        if not path.exists():
            print(f"SKIP   {rel}: file not found")
            failures += 1
            continue
        text = path.read_text(encoding="utf-8")
        new_text, problems = text, []
        for name, old, new in edits:
            count = new_text.count(old)
            if count != 1:
                problems.append(f"'{name}' matched {count} time(s), expected exactly 1")
                continue
            new_text = new_text.replace(old, new, 1)
        if problems:
            print(f"UNTOUCHED {rel}:")
            for p in problems:
                print(f"   - {p}")
            failures += 1
            continue
        if new_text == text:
            print(f"NOCHANGE {rel}")
            continue
        shutil.copy2(path, str(path) + ".bak")
        path.write_text(new_text, encoding="utf-8")
        print(f"PATCHED {rel}  ({len(edits)} edit(s); backup {rel}.bak)")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".", help="project root (default: current directory)")
    args = parser.parse_args()
    sys.exit(1 if apply(Path(args.root)) else 0)
