import re
import time

from agent.log import debug
from agent.observe import (
    AXUnavailable,
    AXFailure,
    ElementGone,
    NoWindow,
    fingerprint,
    observe_window,
    render,
    same_ax_element,
)
from agent.precheck import precheck, Rejected, row_identity
from agent.diff import diff_nodes, diff_changes, has_weak_pairs
from agent.verdict import verdict, verdict_title
from agent.windows import window_state

# A window identity is only trusted when it is a unique AX identifier or an exact
# WindowServer id. Defined at module level so run_action() can never read it unbound.
_ID_PREFIXES = ("CGWindow:", "AXIdentifier:")


def _parent_index(node):
    if node.parent is None:
        return None
    return int(node.parent.rsplit(":", 1)[1])


# Finder's status bar shows live free disk space ("611.14 GB available"). It drifts while the agent waits
# for the model, which made run_action reject a perfectly good target as "state changed". Only that figure
# is normalised; the selection count in the same string ("1 of 13 selected") still counts.
_FREE_SPACE = re.compile(r"[\d.,]+\s*(?:[KMGT]?B|bytes)\s+available", re.IGNORECASE)


def _signature_value(node):
    value = node.value

    # Finder can return an AXUIElement reference instead of a
    # meaningful value. Its memory address changes between snapshots.
    if node.value_element is not None and isinstance(value, str) and value.startswith("<AXUIElement"):
        return "<AXUIElement>"

    if node.identifier == "statusBarText" and isinstance(value, str):
        return _FREE_SPACE.sub("<free space> available", value)

    return value


def _tree_signature(snap):
    """Describe observed state without process-local IDs or AX handles."""
    return (
        snap.pid,
        snap.process_token,
        snap.window_identity,
        snap.window_title,
        snap.truncated,
        # read_errors is diagnostic telemetry, not observed UI state.
        tuple(
            (
                n.depth,
                n.role,
                n.title,
                n.desc,
                _signature_value(n),
                n.enabled,
                n.focused,
                n.selected,
                n.identifier,
                _parent_index(n),
            )
            for n in snap.nodes
        ),
    )


_NODE_FIELDS = ("depth", "role", "title", "desc", "enabled", "focused", "selected", "identifier")


def _node_brief(node):
    return {"id": node.id, "role": node.role, "title": node.title, "desc": node.desc,
            "value": node.value, "selected": node.selected, "focused": node.focused}


def first_mismatch(before, after):
    """None when the two snapshots show the same, completely read window; else a log-ready dict.

    Duplicate rows are NOT paired here: the full ordered tree must be equal, native AX element
    identity (CFEqual) must be equal, and soft read failures must repeat identically. A children
    read that failed means part of the tree was never seen, so completeness is not proven.
    """
    for name in ("pid", "process_token", "window_identity", "window_title", "truncated"):
        a, b = getattr(before, name), getattr(after, name)
        if a != b:
            return {"field": name, "before": a, "after": b}
    for side, snap in (("before", before), ("after", after)):
        if snap.process_token is None or not (snap.window_identity or "").startswith(_ID_PREFIXES):
            return {"field": "identity_missing", "side": side,
                    "process_token": snap.process_token, "window_identity": snap.window_identity}
    if len(before.nodes) != len(after.nodes):
        return {"field": "node_count", "before": len(before.nodes), "after": len(after.nodes)}
    for old, new in zip(before.nodes, after.nodes):
        for name in _NODE_FIELDS:
            if getattr(old, name) != getattr(new, name):
                return {"field": name, "before": getattr(old, name), "after": getattr(new, name),
                        "before_node": _node_brief(old), "after_node": _node_brief(new)}
        if _parent_index(old) != _parent_index(new):
            return {"field": "parent", "before_node": _node_brief(old), "after_node": _node_brief(new)}
        if old.value_element is not None or new.value_element is not None:
            if not same_ax_element(old.value_element, new.value_element):
                return {"field": "value_element", "before_node": _node_brief(old),
                        "after_node": _node_brief(new)}
        elif _signature_value(old) != _signature_value(new):
            return {"field": "value", "before": old.value, "after": new.value,
                    "before_node": _node_brief(old), "after_node": _node_brief(new)}
        if not same_ax_element(before.handles.get(old.id), after.handles.get(new.id)):
            return {"field": "handle", "before_node": _node_brief(old), "after_node": _node_brief(new)}
    if before.text_digests != after.text_digests:
        return {"field": "text_digest"}
    if before.unreadable_fields != after.unreadable_fields:
        return {"field": "unreadable_fields", "before": {k: sorted(v) for k, v in before.unreadable_fields.items()},
                "after": {k: sorted(v) for k, v in after.unreadable_fields.items()}}
    for index, names in after.unreadable_fields.items():
        if any(str(n).endswith("Children") for n in names):
            return {"field": "children_unreadable", "node_index": index}
    return None


def settle(pid, first, tries=5, pause=0.15, window_title=None):
    """Re-observe until two consecutive snapshots are identical and completely read (or give up)."""
    prev = first
    for _ in range(tries):
        time.sleep(pause)
        cur = observe_window(pid, title=window_title)
        mismatch = first_mismatch(prev, cur)
        if mismatch is None:
            return cur, True
        debug("settle_mismatch", "consecutive snapshots differ", **mismatch)
        prev = cur
    return prev, False


def _file_backed_evidence(added):
    """A labelled document proxy icon can indicate that TextEdit now has a file backing.

    HYPOTHESIS: observed in previous TextEdit runs; not verified for other apps.
    """
    return [n for n in added if n.role == "AXImage" and (n.desc or n.title)]


def _rejected(message, snapshot=None):
    result = {"verdict": "rejected-stale", "delivered": False, "message": message}
    if snapshot is not None:
        result["snapshot"] = snapshot
    return result


def _identity_problems(before, live):
    """Names of the identity fields that are missing or invalid (empty list = all good)."""
    missing = []
    if before.process_token is None:
        missing.append("before.process_token")
    if live.process_token is None:
        missing.append("live.process_token")
    if not (before.window_identity or "").startswith(_ID_PREFIXES):
        missing.append("before.window_identity")
    if not (live.window_identity or "").startswith(_ID_PREFIXES):
        missing.append("live.window_identity")
    return missing


def _action_error(pid, error, before):
    try:
        current = observe_window(pid)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure):
        current = None
    result = {
        "verdict": "delivered-unverified",
        "delivered": None,
        "settled": False,
        "message": f"Action result is unknown ({error}). Do not retry. Observe the app and check first.",
        "snapshot": current,
    }
    if current is not None:
        added, removed = diff_nodes(before, current)
        changes, title = diff_changes(before, current)
        result.update(
            added=[(n.role, n.desc or n.title) for n in added],
            removed=[(n.role, n.desc or n.title) for n in removed],
            changes=[(fp[-1], field, old, new) for fp, field, old, new in changes],
            title_change=title,
            weak_pairing_by_order=has_weak_pairs(before, current),
        )
    return result


def run_action(pid, node_id, before, act, expected_field=None, expected_new=None, expect_title=None,
               require_focused=False):
    """Fresh-check the exact window before acting, then report its observed tree diff.

    A newer tree is actionable only when its full observed signature matches the model's last
    snapshot. IDs are remapped by walk position only after that exact comparison; weak targets are
    still rejected by precheck. A changed or unavailable window stops before sending the action.
    """
    try:
        precheck(node_id, before)
    except Rejected as e:
        return _rejected(str(e))

    try:
        state = window_state(pid)
        if state != "present":
            return _rejected(
                f"REJECTED: the target window is not safely present ({state}). "
                "Nothing was done. Observe the app again."
            )
        live = observe_window(pid, title=before.window_title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as e:
        return _rejected(
            f"REJECTED: the observed window could not be rechecked ({e}). Nothing was done. "
            "Observe the app again."
        )

    missing = _identity_problems(before, live)
    if missing:
        return _rejected(
            "REJECTED: identity check failed. Nothing was done. "
            f"Missing or invalid: {', '.join(missing)}. "
            f"Before token={before.process_token!r}, "
            f"Live token={live.process_token!r}, "
            f"Before window={before.window_identity!r}, "
            f"Live window={live.window_identity!r}"
        )

    mismatch = first_mismatch(before, live)
    if mismatch is not None:
        debug("signature_mismatch", "tree differs between observe and act", **mismatch)
        return _rejected(
            "REJECTED: the window or its accessibility state changed since the last observation. "
            "Nothing was done. The current tree follows; choose a current id after checking it.\n\n"
            + render(live),
            live,
        )

    try:
        old_index = int(node_id.rsplit(":", 1)[1])
        live_id = f"s{live.version}:{old_index}"
        precheck(live_id, live)
    except (ValueError, Rejected) as e:
        return _rejected(
            f"REJECTED: the target could not be matched safely after a fresh read ({e}). "
            "Nothing was done. Observe again.\n\n" + render(live),
            live,
        )

    node = next(n for n in live.nodes if n.id == live_id)
    if require_focused and node.focused is not True:
        return _rejected(
            f"REJECTED: {live_id} is not confirmed focused. Nothing was done. "
            "Use focus(id), then inspect its result before typing.\n\n" + render(live),
            live,
        )
    fp = fingerprint(live, live_id)
    try:
        delivered = act(live.handles[live_id])
    except Exception as e:
        return _action_error(pid, str(e), live)

    try:
        first = observe_window(pid, title=live.window_title)
        after, settled = settle(pid, first, window_title=live.window_title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as e:
        if expect_title is None:
            # A command such as Cmd+N or a Finder navigation can replace the
            # selected window. Fetch the currently available window and return
            # its snapshot so the server invalidates old ids and the model can
            # continue from the new state. This remains unverified because the
            # new window cannot safely be paired with the old one.
            try:
                current = observe_window(pid)
            except (NoWindow, ElementGone, AXUnavailable, AXFailure):
                current = None
            result = {
                "verdict": "delivered-unverified",
                "delivered": bool(delivered),
                "settled": False,
                "message": f"The prior window is no longer observable ({e}). "
                           "The current window, if present, is shown below. Inspect it before acting.",
                "added": [],
                "removed": [(n.role, n.desc or n.title) for n in live.nodes],
                "changes": [],
                "title_change": (live.window_title, current.window_title if current else None),
                "window_unobservable": current is None,
                "snapshot": current,
            }
            return result
        try:
            after = observe_window(pid)
            settled = False
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            return {
                "verdict": "delivered-unverified",
                "delivered": bool(delivered),
                "settled": False,
                "message": f"The action was sent, but its window disappeared or became unavailable ({e}). "
                           "Do not retry. Observe the app before continuing.",
            }
    added, removed = diff_nodes(live, after)
    if ((live.window_identity is not None or after.window_identity is not None)
            and live.window_identity != after.window_identity):
        return {
            "verdict": "delivered-unverified",
            "delivered": bool(delivered),
            "settled": False,
            "message": "The app now exposes a different window identity. The action result cannot be "
                       "paired safely with the prior window. Inspect the current window before continuing.",
            "snapshot": after,
            "window_identity_changed": True,
        }
    changes, title = diff_changes(live, after)

    if expect_title is not None and delivered:
        deadline = time.monotonic() + 4.0
        while not title and not (expect_title is True and _file_backed_evidence(added)) \
                and time.monotonic() < deadline:
            time.sleep(0.25)
            try:
                after = observe_window(pid)
            except (NoWindow, ElementGone, AXUnavailable, AXFailure):
                break
            if (after.process_token != live.process_token
                    or after.window_identity != live.window_identity):
                return {
                    "verdict": "delivered-unverified",
                    "delivered": bool(delivered),
                    "settled": False,
                    "message": "The process or window identity changed while waiting for the save "
                               "result. Inspect the current window before continuing.",
                    "snapshot": after,
                }
            added, removed = diff_nodes(live, after)
            changes, title = diff_changes(live, after)

    if not delivered:
        action_verdict = "delivered-unverified"
    elif expect_title is not None:
        action_verdict = verdict_title(title, None if expect_title is True else expect_title)
        if action_verdict != "verified" and expect_title is True and _file_backed_evidence(added):
            action_verdict = "verified"
    elif expected_field is None:
        # Something changed, but nothing ties it to the intended effect (a toolbar button swapping is
        # not proof that rename mode started). Say so instead of claiming "verified".
        action_verdict = "delivered-unverified"
    else:
        action_verdict = verdict(changes, fp, expected_field, expected_new)
        if action_verdict == "verified" and expected_field == "selected":
            # The shared fingerprint only says "some identical-looking row changed". Require the very
            # same native element, with the same path and descendant text, to be the one that changed.
            wanted = row_identity(live, node)
            owners = [n for n in after.nodes
                      if getattr(n, expected_field) == expected_new and n.role == node.role
                      and row_identity(after, n) == wanted
                      and same_ax_element(live.handles.get(live_id), after.handles.get(n.id))]
            if len(owners) != 1:
                action_verdict = "delivered-unverified"

    result = {
        "verdict": action_verdict,
        "delivered": bool(delivered),
        "settled": settled,
        "added": [(n.role, n.desc or n.title) for n in added],
        "removed": [(n.role, n.desc or n.title) for n in removed],
        "changes": [(f[-1], field, old, new) for f, field, old, new in changes],
        "title_change": title,
        "weak_pairing_by_order": has_weak_pairs(live, after),
        "snapshot": after,
    }
    if node.focused is True and not any(n.focused is True for n in after.nodes):
        result["focus_warning"] = "No focused accessibility element was visible after the action."
    return result