import re
import time

from ApplicationServices import AXUIElementCreateApplication

from agent.log import debug
from agent.observe import (
    AXUnavailable,
    AXFailure,
    ElementGone,
    NoWindow,
    _window_candidates,
    observe_window,
    read_attr,
    render,
    same_ax_element,
)
from agent.precheck import precheck, Rejected, row_identity
from agent.diff import diff_nodes, diff_changes, has_weak_pairs
from agent.verdict import verdict_title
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
                n.rows,
                _parent_index(n),
            )
            for n in snap.nodes
        ),
    )


_NODE_FIELDS = ("depth", "role", "title", "desc", "enabled", "focused", "selected", "identifier", "rows")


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


_OVERLAY_ROLES = {"AXPopover", "AXSheet"}


def _open_overlay_elsewhere(snap, node):
    """An open popover or sheet that does not contain the target, else None. All open ones must contain it.

    Editing a TextEdit document while its rename popover was open froze TextEdit, so everything
    outside an open popover or sheet is off limits until it is finished or dismissed.
    """
    by_id = {item.id: item for item in snap.nodes}
    inside = set()
    current = node
    while current is not None:
        inside.add(current.id)
        current = by_id.get(current.parent)
    overlays = [item for item in snap.nodes if item.role in _OVERLAY_ROLES]
    return next((item for item in overlays if item.id not in inside), None)


def _wait_for_reaction(pid, ready, title, timeout=3.0, pause=0.15):
    """Observe until the window differs from `ready`, or the timeout. Returns the last snapshot.

    TextEdit shows its rename popover about two seconds after the Duplicate shortcut. Two equal trees
    right after the key only prove that nothing has happened YET. Raises NoWindow on a title change.
    """
    deadline = time.monotonic() + timeout
    while True:
        snap = observe_window(pid, title=title)
        if first_mismatch(ready, snap) is not None or time.monotonic() >= deadline:
            return snap
        time.sleep(pause)


def _app_windows(pid):
    """Every AXWindow element the app lists now, or None when that cannot be read."""
    try:
        listed = _window_candidates(AXUIElementCreateApplication(pid))
        return [window for window, _source in listed if read_attr(window, "AXRole") == "AXWindow"]
    except (ElementGone, AXUnavailable, AXFailure):
        return None


def _opened_window_titles(before, after):
    """Titles of windows listed in `after` but not in `before`. Unknown lists give no titles.

    Untitled helper windows are skipped: TextEdit's rename popover is listed as one.
    """
    titles = []
    for index, window in enumerate(after or ()):
        if before is None or any(same_ax_element(window, seen) for seen in [*before, *after[:index]]):
            continue
        try:
            title = read_attr(window, "AXTitle")
        except (ElementGone, AXUnavailable, AXFailure):
            continue
        if title:
            titles.append(str(title))
    return titles


def _observe_same_window(pid, live):
    """Observe exactly `live`'s window under whatever title it has now. Raises NoWindow if it is gone."""
    window = live.handles[live.nodes[0].id]
    current = observe_window(pid, title=read_attr(window, "AXTitle"))
    if not same_ax_element(current.handles[current.nodes[0].id], window):
        raise NoWindow("the observed window is no longer listed")
    return current


def full_value(snap, node):
    """The whole text value of a node; node.value is shortened for display. None when it has no text."""
    try:
        value = read_attr(snap.handles[node.id], "AXValue")
    except (ElementGone, AXUnavailable, AXFailure):
        return None
    return value if isinstance(value, str) else None


def _is_insertion(old, new, text):
    """True when `new` is `old` with `text` typed at one place, replacing at most one selected part."""
    if old is None or new is None or not text or old == new:
        return False
    for start in range(min(len(old), len(new)) + 1):
        if start and old[start - 1] != new[start - 1]:
            return False
        rest = new[start + len(text):]
        if new.startswith(text, start) and len(rest) <= len(old) - start and old.endswith(rest):
            return True
    return False


def _target_holds(live, live_id, after, field, expected_new, typed, old_text, timeout=2.0, pause=0.1):
    """Did the very same native element reach the wanted state? Another element that looks alike is no proof."""
    same = [n for n in after.nodes if same_ax_element(live.handles.get(live_id), after.handles.get(n.id))]
    if len(same) != 1:
        return False
    if field != "value":
        return getattr(same[0], field) == expected_new
    deadline = time.monotonic() + timeout
    while True:  # typed keys can still be arriving when the window first looks settled
        text = full_value(after, same[0])
        if (text == expected_new) if typed is None else _is_insertion(old_text, text, typed):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(pause)


def _same_window_retitled(pid, live):
    """(snapshot, settled) when the app's current window is exactly `live`'s under a new title.

    Saving or renaming a document changes its title, so it can no longer be found by the old one.
    """
    try:
        current = _observe_same_window(pid, live)
        if (current.process_token != live.process_token or current.window_identity != live.window_identity
                or not (live.window_identity or "").startswith("CGWindow:")):
            return None, False
        return settle(pid, current, window_title=current.window_title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure):
        return None, False


def _wait_until_quiet(pid, quiet=2.5, timeout=8.0, pause=0.2, title=None):
    """Wait until the app's current window, or the one titled `title`, has not changed for `quiet` seconds, or the timeout.

    A duplicated TextEdit document shows its window first and its rename popover later. Editing it in
    between interrupts the duplication, so a newly opened window is not reported until it is quiet.
    """
    deadline = time.monotonic() + timeout
    previous, since = None, time.monotonic()
    while time.monotonic() < deadline:
        try:
            current = observe_window(pid, title=title)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            current = None
        if current is None or previous is None or first_mismatch(previous, current) is not None:
            since = time.monotonic()
        elif time.monotonic() - since >= quiet:
            return
        previous = current
        time.sleep(pause)


def _text_digests(snap, node):
    """Digests of this node's own long texts. They are stored by walk index, which can shift."""
    index = int(node.id.rsplit(":", 1)[1])
    return {name: digest for (at, name), digest in snap.text_digests.items() if at == index}


def _prepared_target(live, live_id, ready):
    """The target's node in `ready`, if it and its window are unchanged since `live`, else None."""
    if ready.process_token != live.process_token or ready.window_identity != live.window_identity:
        return None
    old = next(n for n in live.nodes if n.id == live_id)
    matches = [n for n in ready.nodes if same_ax_element(ready.handles.get(n.id), live.handles.get(live_id))]
    if (len(matches) == 1 and matches[0].role == old.role and matches[0].enabled == old.enabled
            and _signature_value(matches[0]) == _signature_value(old)
            and _text_digests(ready, matches[0]) == _text_digests(live, old)):
        return matches[0]
    return None


def _list_scrolled(before, after):
    """True when a list shows another part of its rows, so a row missing from the diff may still exist."""
    def ranges(snap):
        return [(n.depth, n.role, n.desc, n.rows and n.rows[:3]) for n in snap.nodes
                if n.role in ("AXOutline", "AXTable")]
    return ranges(before) != ranges(after)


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
            list_scrolled=_list_scrolled(before, current),
        )
    return result


def fresh_target(pid, node_id, before, require_focused=False):
    """Read the window again and find the target in it.

    Returns (live snapshot, the target's id in it, None) when the window is exactly as the model last saw it,
    else (None, None, the rejection). Nothing is sent to the app here.
    """
    def rejected(message, snapshot=None):
        return None, None, _rejected(message, snapshot)

    try:
        precheck(node_id, before)
    except Rejected as e:
        return rejected(str(e))

    try:
        state = window_state(pid)
        if state != "present":
            return rejected(
                f"REJECTED: the target window is not safely present ({state}). "
                "Nothing was done. Observe the app again."
            )
        live = observe_window(pid, title=before.window_title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as e:
        return rejected(
            f"REJECTED: the observed window could not be rechecked ({e}). Nothing was done. "
            "Observe the app again."
        )

    missing = _identity_problems(before, live)
    if missing:
        return rejected(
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
        return rejected(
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
        return rejected(
            f"REJECTED: the target could not be matched safely after a fresh read ({e}). "
            "Nothing was done. Observe again.\n\n" + render(live),
            live,
        )

    node = next(n for n in live.nodes if n.id == live_id)
    overlay = _open_overlay_elsewhere(live, node)
    if overlay is not None:
        return rejected(
            f"REJECTED: {overlay.id} ({overlay.role}) is open and {live_id} is outside it. Nothing was done. "
            "Finish it first: confirm(id) its text field or press one of its buttons, then dismiss(id) "
            "the popover if it stays open.\n\n" + render(live),
            live,
        )
    if require_focused and node.focused is not True:
        return rejected(
            f"REJECTED: {live_id} is not confirmed focused. Nothing was done. "
            "Use focus(id), then inspect its result before typing.\n\n" + render(live),
            live,
        )
    return live, live_id, None


def run_action(pid, node_id, before, act, expected_field=None, expected_new=None, expect_title=None,
               require_focused=False, prepare=None, post_check=None, typed=None):
    """Fresh-check the exact window before acting, then report its observed tree diff.

    A newer tree is actionable only when its full observed signature matches the model's last
    snapshot. IDs are remapped by walk position only after that exact comparison; weak targets are
    still rejected by precheck. A changed or unavailable window stops before sending the action.

    prepare(live) runs after those checks and returns None or a reason to refuse; the target is checked
    again afterwards. typed is text sent as key events: verified only if the target's value gained exactly it.
    post_check(live) runs after the action and returns evidence that it worked, or None.
    """
    live, live_id, rejection = fresh_target(pid, node_id, before, require_focused)
    if rejection is not None:
        return rejection
    node = next(n for n in live.nodes if n.id == live_id)
    ready = None
    if prepare is not None:
        try:
            problem = prepare(live)
            ready = observe_window(pid, title=live.window_title)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure) as e:
            return _rejected(f"REJECTED: the window became unavailable while preparing ({e}). "
                             "The action was not sent. Observe the app again.")
        if problem is None:
            target = _prepared_target(live, live_id, ready)
            if target is None:
                problem = "the window or the target changed while preparing"
            elif _open_overlay_elsewhere(ready, target) is not None:
                problem = "a popover or sheet opened while preparing"
        if problem:
            return _rejected(f"REJECTED: {problem}. The action was not sent. Observe again.")
    old_text = full_value(live, node) if typed is not None else None
    windows_before = _app_windows(pid) if ready is not None else None
    try:
        delivered = act(live.handles[live_id])
    except Exception as e:
        return _action_error(pid, str(e), live)

    try:
        if ready is None:
            first = observe_window(pid, title=live.window_title)
        else:
            try:
                first = _wait_for_reaction(pid, ready, live.window_title)
            except NoWindow:
                _wait_until_quiet(pid)
                raise
        after, settled = settle(pid, first, window_title=live.window_title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as e:
        after, settled = _same_window_retitled(pid, live)
        if after is None and expect_title is None:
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
        if after is None:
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
    opened = _opened_window_titles(windows_before, _app_windows(pid)) if ready is not None else []
    if opened:
        # The acted-on window is still there, so nothing else would mention the new one. A duplicated
        # document must also finish opening before it is edited.
        _wait_until_quiet(pid, title=opened[0])
        return {
            "verdict": "delivered-unverified",
            "delivered": bool(delivered),
            "settled": False,
            "message": f"The action opened another window: {', '.join(map(repr, opened))}. "
                       f"Observe the window you need by its title. {live.window_title!r} is still open too.",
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

    evidence = post_check(live) if post_check is not None and delivered else None

    if expect_title is not None and delivered and not evidence:
        deadline = time.monotonic() + 4.0
        while not title and time.monotonic() < deadline:
            time.sleep(0.25)
            try:
                after = _observe_same_window(pid, live)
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
    elif expected_field is None:
        # Something changed, but nothing ties it to the intended effect (a toolbar button swapping is
        # not proof that rename mode started). Say so instead of claiming "verified".
        action_verdict = "delivered-unverified"
    else:
        proven = _target_holds(live, live_id, after, expected_field, expected_new, typed, old_text)
        action_verdict = "verified" if proven else "delivered-unverified"
        if action_verdict == "verified" and expected_field == "selected":
            # Two files of the same size, date and kind look alike in the diff. Require the very same
            # native element, with the same path and descendant text, to be the one that is selected.
            wanted = row_identity(live, node)
            owners = [n for n in after.nodes
                      if getattr(n, expected_field) == expected_new and n.role == node.role
                      and row_identity(after, n) == wanted
                      and same_ax_element(live.handles.get(live_id), after.handles.get(n.id))]
            if len(owners) != 1:
                action_verdict = "delivered-unverified"

    if evidence:
        action_verdict = "verified"

    result = {
        "verdict": action_verdict,
        "evidence": evidence,
        "delivered": bool(delivered),
        "settled": settled,
        "added": [(n.role, n.desc or n.title) for n in added],
        "removed": [(n.role, n.desc or n.title) for n in removed],
        "changes": [(f[-1], field, old, new) for f, field, old, new in changes],
        "title_change": title,
        "weak_pairing_by_order": has_weak_pairs(live, after),
        "list_scrolled": _list_scrolled(live, after),
        "snapshot": after,
    }
    if node.focused is True and not any(n.focused is True for n in after.nodes):
        result["focus_warning"] = "No focused accessibility element was visible after the action."
    return result