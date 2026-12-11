import time

from agent.observe import (
    AXUnavailable,
    AXFailure,
    ElementGone,
    NoWindow,
    fingerprint,
    observe_window,
    render,
)
from agent.precheck import precheck, Rejected
from agent.diff import diff_nodes, diff_changes, has_weak_pairs
from agent.verdict import verdict, verdict_title
from agent.windows import window_state


def _parent_index(node):
    if node.parent is None:
        return None
    return int(node.parent.rsplit(":", 1)[1])


def _signature_value(node):
    value = node.value
    # Finder may expose an AXUIElement object as AXValue. Its pointer address
    # changes between reads even when the represented UI state does not.
    if isinstance(value, str) and value.startswith("<AXUIElement "):
        return "<AXUIElement>"
    return value


def _tree_signature(snap):
    """Describe observed UI state without process-local IDs or AX handles."""
    return (
        snap.pid,
        snap.process_token,
        snap.window_identity,
        snap.window_title,
        snap.truncated,
        tuple(
            (
                node.depth,
                node.role,
                node.title,
                node.desc,
                _signature_value(node),
                node.enabled,
                node.focused,
                node.selected,
                node.identifier,
                _parent_index(node),
            )
            for node in snap.nodes
        ),
    )


def settle(pid, first, tries=5, pause=0.15, window_title=None):
    """Re-observe until two consecutive full tree signatures match (or give up).

    Use the same complete snapshot identity used by run_action(). Semantic diffs
    intentionally omit ambiguous duplicate fingerprints, so they are not strong
    enough to prove that walk order, parentage, or the full accessibility tree
    stayed unchanged. _tree_signature() also canonicalizes Finder's transient
    AXUIElement pointer values.
    """
    prev = first
    prev_signature = _tree_signature(prev)

    for _ in range(tries):
        time.sleep(pause)
        cur = observe_window(pid, title=window_title)
        cur_signature = _tree_signature(cur)

        if cur_signature == prev_signature:
            return cur, True

        prev = cur
        prev_signature = cur_signature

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

    allowed = ("CGWindow:", "AXIdentifier:")
    missing = []

    if before.process_token is None:
        missing.append("before.process_token")
    if live.process_token is None:
        missing.append("live.process_token")
    if not (before.window_identity or "").startswith(allowed):
        missing.append("before.window_identity")
    if not (live.window_identity or "").startswith(allowed):
        missing.append("live.window_identity")

    if missing:
        return _rejected(
            "REJECTED: identity check failed. Nothing was done. "
            f"Missing or invalid: {', '.join(missing)}. "
            f"Before token={before.process_token!r}, "
            f"Live token={live.process_token!r}, "
            f"Before window={before.window_identity!r}, "
            f"Live window={live.window_identity!r}"
        )

    if _tree_signature(before) != _tree_signature(live):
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
    elif expected_field == "selected":
        try:
            original_index = int(node_id.rsplit(":", 1)[1])
            after_id = f"s{after.version}:{original_index}"
            after_node = precheck(after_id, after)
            selection_verified = after_node.selected is True
        except (ValueError, Rejected):
            selection_verified = False
        action_verdict = "verified" if selection_verified else "delivered-unverified"
    elif expected_field is None:
        action_verdict = "verified" if (added or removed or changes or title) else "delivered-unverified"
    else:
        action_verdict = verdict(changes, fp, expected_field, expected_new)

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
