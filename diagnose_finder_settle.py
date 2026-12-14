"""
Read-only Finder accessibility snapshot probe.

This script does not activate Finder, move the pointer, or send actions.
It samples the selected Finder window repeatedly and compares:
  1. the semantic diff currently used by pipeline.settle(),
  2. raw tree shape (walk order, role, depth, parent),
  3. stable identity fingerprints,
  4. the full pipeline tree signature.

Run from the project root with the normal venv and Accessibility permission.
"""

import argparse
import json
import time
from collections import Counter

from AppKit import NSWorkspace

from agent.diff import diff_changes, diff_nodes
from agent.observe import fingerprint, observe_window


def _parent_index(node):
    if node.parent is None:
        return None
    try:
        return int(node.parent.rsplit(":", 1)[1])
    except (TypeError, ValueError, IndexError):
        return None


def _normalise(value):
    if isinstance(value, str) and value.startswith("<AXUIElement "):
        return "<AXUIElement>"
    return value


def _node_fields(node):
    return {
        "depth": node.depth,
        "role": node.role,
        "parent_index": _parent_index(node),
        "title": _normalise(getattr(node, "title", None)),
        "desc": _normalise(getattr(node, "desc", None)),
        "value": _normalise(getattr(node, "value", None)),
        "enabled": getattr(node, "enabled", None),
        "focused": getattr(node, "focused", None),
        "selected": getattr(node, "selected", None),
        "identifier": _normalise(getattr(node, "identifier", None)),
    }


def _diagnostic_tree_signature(snap):
    """Build a diagnostic strict signature without importing pipeline internals.

    This is intentionally independent of the local pipeline's private helpers.
    It matches the fields used by the repository version of _tree_signature while
    tolerating optional Node/Snapshot fields in locally modified implementations.
    """
    nodes = tuple(
        (
            node.depth,
            node.role,
            getattr(node, "title", None),
            getattr(node, "desc", None),
            _normalise(getattr(node, "value", None)),
            getattr(node, "enabled", None),
            getattr(node, "focused", None),
            getattr(node, "selected", None),
            getattr(node, "identifier", None),
            _parent_index(node),
        )
        for node in snap.nodes
    )
    return (
        getattr(snap, "pid", None),
        getattr(snap, "process_token", None),
        getattr(snap, "window_identity", None),
        getattr(snap, "window_title", None),
        getattr(snap, "truncated", None),
        nodes,
    )


def _short(value, limit=140):
    text = repr(value)
    if len(text) > limit:
        return text[:limit] + "...(truncated)"
    return text


def _shape(snap):
    return tuple(
        (node.depth, node.role, _parent_index(node))
        for node in snap.nodes
    )


def _fingerprints(snap):
    return tuple(tuple(fingerprint(snap, node.id)) for node in snap.nodes)


def _duplicate_fingerprints(snap):
    counts = Counter(_fingerprints(snap))
    duplicates = [(fp, count) for fp, count in counts.items() if count > 1]
    return {
        "duplicate_groups": len(duplicates),
        "nodes_in_duplicate_groups": sum(count for _fp, count in duplicates),
        "examples": [
            {"count": count, "fingerprint": fp}
            for fp, count in duplicates[:5]
        ],
    }


def _walk_index_differences(before, after, limit=20):
    differences = []
    shared = min(len(before.nodes), len(after.nodes))

    for index in range(shared):
        old = _node_fields(before.nodes[index])
        new = _node_fields(after.nodes[index])
        changed = {
            field: {"before": old[field], "after": new[field]}
            for field in old
            if old[field] != new[field]
        }
        if changed:
            differences.append({
                "walk_index": index,
                "before_id": before.nodes[index].id,
                "after_id": after.nodes[index].id,
                "before_role": before.nodes[index].role,
                "after_role": after.nodes[index].role,
                "fields": changed,
            })
            if len(differences) >= limit:
                break

    return differences


def _diff_summary(before, after):
    added, removed = diff_nodes(before, after)
    changes, title_change = diff_changes(before, after)

    semantic_stable = not (added or removed or changes or title_change)
    shape_before = _shape(before)
    shape_after = _shape(after)
    fingerprints_before = _fingerprints(before)
    fingerprints_after = _fingerprints(after)

    shape_equal = shape_before == shape_after
    fingerprints_equal = fingerprints_before == fingerprints_after
    strict_equal = _diagnostic_tree_signature(before) == _diagnostic_tree_signature(after)

    return {
        "from_version": before.version,
        "to_version": after.version,
        "node_count": {
            "before": len(before.nodes),
            "after": len(after.nodes),
            "delta": len(after.nodes) - len(before.nodes),
        },
        "read_errors": {
            "before": before.read_errors,
            "after": after.read_errors,
        },
        "truncated": {
            "before": before.truncated,
            "after": after.truncated,
        },
        "semantic_settle_would_call_stable": semantic_stable,
        "strict_pipeline_signature_equal": strict_equal,
        "walk_shape_equal": shape_equal,
        "identity_fingerprints_equal": fingerprints_equal,
        "added_unique_nodes": [
            {
                "role": node.role,
                "depth": node.depth,
                "title": node.title,
                "desc": node.desc,
                "value": node.value,
            }
            for node in added[:10]
        ],
        "removed_unique_nodes": [
            {
                "role": node.role,
                "depth": node.depth,
                "title": node.title,
                "desc": node.desc,
                "value": node.value,
            }
            for node in removed[:10]
        ],
        "semantic_state_changes": [
            {
                "fingerprint": fp,
                "field": field,
                "before": old,
                "after": new,
            }
            for fp, field, old, new in changes[:20]
        ],
        "window_title_change": title_change,
        "duplicate_fingerprints_before": _duplicate_fingerprints(before),
        "duplicate_fingerprints_after": _duplicate_fingerprints(after),
        "first_walk_index_field_differences": _walk_index_differences(before, after),
        "first_shape_difference": next(
            (
                {
                    "walk_index": index,
                    "before": shape_before[index],
                    "after": shape_after[index],
                }
                for index in range(min(len(shape_before), len(shape_after)))
                if shape_before[index] != shape_after[index]
            ),
            None if len(shape_before) == len(shape_after) else {
                "walk_index": min(len(shape_before), len(shape_after)),
                "before": "<end>" if len(shape_before) <= len(shape_after) else shape_before[min(len(shape_before), len(shape_after))],
                "after": "<end>" if len(shape_after) <= len(shape_before) else shape_after[min(len(shape_before), len(shape_after))],
            },
        ),
    }


def _find_app_pid(app_name):
    matches = [
        app for app in NSWorkspace.sharedWorkspace().runningApplications()
        if app.localizedName() == app_name
    ]
    if not matches:
        raise SystemExit(
            f"App is not running: {app_name}. Open the app and its benchmark window first."
        )
    return matches[0].processIdentifier()


def main():
    parser = argparse.ArgumentParser(
        description="Read-only diagnostic probe for macOS Accessibility snapshot stability."
    )
    parser.add_argument("--app", default="Finder")
    parser.add_argument(
        "--title",
        default="rename-folder",
        help="exact AX window title; default is the Task 2 fixture title 'rename-folder'",
    )
    parser.add_argument("--samples", type=int, default=8)
    parser.add_argument("--pause", type=float, default=0.25)
    args = parser.parse_args()

    if args.samples < 2:
        raise SystemExit("--samples must be at least 2")
    if args.pause < 0:
        raise SystemExit("--pause cannot be negative")

    pid = _find_app_pid(args.app)
    print(json.dumps({
        "probe": "finder_snapshot_stability",
        "app": args.app,
        "pid": pid,
        "title": args.title,
        "samples": args.samples,
        "pause_seconds": args.pause,
        "actions_sent": False,
        "front_app_changed_by_probe": False,
        "pointer_moved_by_probe": False,
    }, indent=2), flush=True)

    try:
        previous = observe_window(pid, title=args.title or None)
    except Exception as error:
        raise SystemExit(
            f"Initial observe failed for app={args.app!r}, title={args.title!r}: {error!r}"
        )

    print("\nSAMPLE 1")
    print(json.dumps({
        "version": previous.version,
        "window_title": previous.window_title,
        "window_source": previous.window_source,
        "window_identity": previous.window_identity,
        "process_token_present": previous.process_token is not None,
        "nodes": len(previous.nodes),
        "read_errors": previous.read_errors,
        "truncated": previous.truncated,
        "duplicate_fingerprints": _duplicate_fingerprints(previous),
    }, default=str, indent=2), flush=True)

    stable_pairs = 0
    for sample_number in range(2, args.samples + 1):
        time.sleep(args.pause)
        try:
            current = observe_window(pid, title=args.title or None)
        except Exception as error:
            print(json.dumps({
                "sample": sample_number,
                "observe_error": repr(error),
            }, indent=2), flush=True)
            continue

        summary = _diff_summary(previous, current)
        print(f"\nSAMPLE {sample_number} COMPARISON")
        print(json.dumps(summary, default=str, indent=2), flush=True)

        if summary["semantic_settle_would_call_stable"]:
            stable_pairs += 1
        previous = current

    print("\nFINAL")
    print(json.dumps({
        "consecutive_semantically_stable_pairs": stable_pairs,
        "pairs_sampled": args.samples - 1,
        "note": (
            "Walk-index comparisons are diagnostic only. They are not used to authorize "
            "actions or to match element identities."
        ),
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
