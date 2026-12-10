# HANDOFF SNAPSHOT
## 1. ENVIRONMENT

```text
$ pwd
/Users/khushant/Documents/Python_MCP
```
```text
$ sw_vers
ProductName:		macOS
ProductVersion:		26.7.1
BuildVersion:		25G241
```
```text
$ python --version
stderr:
zsh:1: command not found: python
```
```text
$ which python
python not found
```
```text
$ pip list | rg -i '^(mcp|openai|google-genai|pyobjc[^[:space:]]*|anyio)[[:space:]]'
anyio                                4.16.0
pyobjc-core                          13.1
pyobjc-framework-ApplicationServices 13.1
pyobjc-framework-Cocoa               13.1
pyobjc-framework-CoreText            13.1
pyobjc-framework-Quartz              13.1
stderr:
WARNING: The directory '/Users/khushant/Library/Caches/pip' or its parent directory is not owned or is not writable by the current user. The cache has been disabled. Check the permissions and owner of that directory. If executing pip with sudo, you should use sudo's -H flag.
```
```text
$ git status --short
not a git repo
```
```text
$ git log --oneline -15
not a git repo
```

## 2. TREE

```text
$ find . -path ./.venv -prune -o -path ./benchmark_results -prune -o -type f -name '*.py' -print | sort
./agent/act.py
./agent/diff.py
./agent/focus.py
./agent/log.py
./agent/menu.py
./agent/observe.py
./agent/pipeline.py
./agent/precheck.py
./agent/verdict.py
./agent/windows.py
./bench.py
./diag.py
./diff_demo.py
./fp_demo.py
./harness.py
./hello_ax.py
./observe_demo.py
./openrouter_adapter.py
./precheck_demo.py
./press_demo.py
./run_demo.py
./server.py
./stale_demo.py
./windows_probe.py
```
```text
$ ls benchmark_results | tail -5
run_20261210_162555_37096
run_20261210_211352_54694
run_20261210_212244_57958
run_20261210_212734_58591
run_20261210_213039_59158
```

## 3. FULL SOURCE

### agent/pipeline.py

```python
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

    # Finder can return an AXUIElement reference instead of a
    # meaningful value. Its memory address changes between snapshots.
    if isinstance(value, str) and value.startswith("<AXUIElement "):
        return "<AXUIElement>"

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
                _parent_index(n),
            )
            for n in snap.nodes
        ),
    )


def settle(pid, first, tries=5, pause=0.15, window_title=None):
    """Re-observe until two consecutive snapshots show no change (or give up)."""
    prev = first
    for _ in range(tries):
        time.sleep(pause)
        cur = observe_window(pid, title=window_title)
        added, removed = diff_nodes(prev, cur)
        changes, title_change = diff_changes(prev, cur)
        prev = cur
        if not (added or removed or changes or title_change):
            return cur, True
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
```
### agent/observe.py

```python
import itertools
import re
from dataclasses import dataclass, field
import subprocess
from AppKit import NSRunningApplication

from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementCopyAttributeValue,
    kAXWindowsAttribute,
    kAXMainWindowAttribute,
    kAXFocusedWindowAttribute,
    kAXChildrenAttribute,
    kAXRoleAttribute,
    kAXTitleAttribute,
    kAXDescriptionAttribute,
    kAXValueAttribute,
    kAXEnabledAttribute,
    kAXFocusedAttribute,
    kAXPositionAttribute,
    kAXSizeAttribute,
    kAXIdentifierAttribute,
    kAXErrorSuccess,
    kAXErrorFailure,
    kAXErrorNoValue,
    kAXErrorAttributeUnsupported,
    kAXErrorInvalidUIElement,
)

from agent.log import debug, error

MAX_NODES = 400
MAX_DEPTH = 12
MAX_VALUE_CHARS = 200
UNREADABLE = "<unreadable>"

_versions = itertools.count(1)


def _process_start_token(pid):
    """Return a stable process-start identity, with a macOS ps fallback."""

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    launched = app.launchDate() if app else None

    if launched is not None:
        try:
            return str(launched.timeIntervalSince1970())
        except Exception:
            pass

    # Finder may not expose launchDate through NSRunningApplication.
    try:
        result = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False
        )

        started = result.stdout.strip()

        if result.returncode == 0 and started:
            return "ps:" + started

    except (OSError, subprocess.TimeoutExpired):
        pass

    return None

class ElementGone(Exception):
    """The element (or window/app) no longer exists."""


class AXUnavailable(Exception):
    """AX could not answer at all (busy app, permission revoked...)."""


class AXFailure(Exception):
    """One attribute read failed with a generic error; the element may still be alive."""


class NoWindow(Exception):
    """The app has no window visible to AX."""


def read_attr(element, name):
    """Value, or None if the attribute is legitimately absent.

    Raises ElementGone / AXUnavailable / AXFailure for real failures.
    """
    err, value = AXUIElementCopyAttributeValue(element, name, None)
    if err == kAXErrorSuccess:
        return value
    if err in (kAXErrorNoValue, kAXErrorAttributeUnsupported):
        return None
    if err == kAXErrorInvalidUIElement:
        raise ElementGone(f"element gone while reading {name}")
    if err == kAXErrorFailure:
        raise AXFailure(f"AX failure ({err}) while reading {name}")
    raise AXUnavailable(f"AX error {err} while reading {name}")


def _try_read_attr(element, name):
    try:
        return read_attr(element, name)
    except (ElementGone, AXUnavailable, AXFailure):
        return None


def read_soft(element, name, snap):
    """Like read_attr, but a generic per-attribute failure becomes UNREADABLE
    (and is counted) instead of aborting the whole snapshot.
    """
    try:
        return read_attr(element, name)
    except AXFailure as exc:
        snap.read_errors += 1
        debug("attr_unreadable", str(exc), attr=name)
        return UNREADABLE


def _short(value):
    if value is None:
        return None
    text = str(value)
    if len(text) > MAX_VALUE_CHARS:
        return text[:MAX_VALUE_CHARS] + f"...(+{len(text) - MAX_VALUE_CHARS} chars)"
    return text


def _as_bool(value):
    return None if value is UNREADABLE else value


def _ax_value_components(value, kind):
    """Safely extract geometry from an AXValueRef description.

    PyObjC documents AXValueGetValue as unsupported because the C API's
    output-pointer signature cannot be represented safely by its generic
    wrapper. In some PyObjC versions invoking it can crash the process.
    AXValueRef's Objective-C description exposes the numeric payload, e.g.
    ``{value = x:380.000000 y:30.000000 type = kAXValueCGPointType}``.
    Parse that stable labelled representation; never access ``.x`` or
    ``.width`` on the opaque AXValueRef itself.
    """
    if value is None:
        return None

    # AXValueRef itself is opaque. Do not probe .x/.width attributes on it.
    # Some test doubles or bridge builds may already return a plain pair.
    if isinstance(value, (tuple, list)) and len(value) == 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None

    description = str(value)
    if kind == "point":
        patterns = (
            r"\bx\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
            r"\by\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
        )
    else:
        patterns = (
            r"\bw(?:idth)?\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
            r"\bh(?:eight)?\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
        )

    matches = [re.search(pattern, description, re.IGNORECASE) for pattern in patterns]
    if any(match is None for match in matches):
        debug("ax_geometry_parse_failed", f"could not parse {kind} AXValue description")
        return None
    try:
        return tuple(float(match.group(1)) for match in matches)
    except (TypeError, ValueError):
        return None


def ax_geometry(element):
    """Return (x, y, width, height) from AXPosition/AXSize, or None."""
    position_ref = _try_read_attr(element, kAXPositionAttribute)
    size_ref = _try_read_attr(element, kAXSizeAttribute)
    if position_ref is None or size_ref is None:
        return None

    position = _ax_value_components(position_ref, "point")
    size = _ax_value_components(size_ref, "size")
    if position is None or size is None:
        return None
    return position[0], position[1], size[0], size[1]


def _window_geometry(window):
    """Return (x, y, width, height), or None if AX geometry is unavailable."""
    return ax_geometry(window)


@dataclass
class Node:
    id: str
    depth: int
    role: str
    title: str | None
    desc: str | None
    value: str | None
    enabled: bool | None
    focused: bool | None
    parent: str | None = None
    identifier: str | None = None


@dataclass
class Snapshot:
    version: int
    pid: int
    process_token: str | None
    window_identity: str | None
    window_title: str | None
    window_source: str = "windows"
    nodes: list = field(default_factory=list)
    handles: dict = field(default_factory=dict)  # id -> AXUIElement (never sent to the model)
    truncated: bool = False
    read_errors: int = 0


def _walk(element, depth, snap, counter, parent_id=None):
    if counter[0] >= MAX_NODES or depth > MAX_DEPTH:
        snap.truncated = True
        return

    node_id = f"s{snap.version}:{counter[0]}"
    counter[0] += 1

    node = Node(
        id=node_id,
        depth=depth,
        role=str(read_soft(element, kAXRoleAttribute, snap) or "?"),
        title=_short(read_soft(element, kAXTitleAttribute, snap)),
        desc=_short(read_soft(element, kAXDescriptionAttribute, snap)),
        value=_short(read_soft(element, kAXValueAttribute, snap)),
        enabled=_as_bool(read_soft(element, kAXEnabledAttribute, snap)),
        focused=_as_bool(read_soft(element, kAXFocusedAttribute, snap)),
        parent=parent_id,
        # AXIdentifier is optional metadata: failures here must not make an otherwise
        # readable snapshot partial or prevent observation of this element.
        identifier=_short(_try_read_attr(element, kAXIdentifierAttribute)),
    )
    snap.nodes.append(node)
    snap.handles[node_id] = element

    children = read_soft(element, kAXChildrenAttribute, snap)
    if children is UNREADABLE or not children:
        return
    for child in children:
        _walk(child, depth + 1, snap, counter, node_id)


_STATIC_TEXT_ROLES = {"AXStaticText", "AXHeading", "AXLink"}
_CONTAINER_ID_ROLES = {"AXRow", "AXCell", "AXListItem", "AXOutlineRow"}


def _usable_label(value):
    if value is None or value == UNREADABLE:
        return None
    text = str(value).strip()
    if not text or text == UNREADABLE:
        return None
    # AXValue can sometimes stringify an element proxy rather than user-facing text.
    if text.startswith("<AXUIElement"):
        return None
    return text[:MAX_VALUE_CHARS]


def _label(node):
    """Return an element's stable, directly exposed accessibility label."""
    for value in (node.identifier, node.desc, node.title):
        text = _usable_label(value)
        if text:
            return text
    # Static text values are labels in macOS accessibility trees (Finder file names
    # are commonly exposed this way rather than as AXTitle/AXDescription).
    if node.role in _STATIC_TEXT_ROLES:
        return _usable_label(node.value)
    return None


def _descendant_text_label(snap, node):
    """Build a label for an otherwise-unlabelled row/cell from its text descendants.

    Finder commonly exposes a file row as AXRow -> AXCell -> AXStaticText, where
    the row and cell themselves have no title or description. Including the visible
    static-text descendants makes the row distinguishable without using row order,
    screen coordinates, or mutable text-field values.
    """
    if node.role not in _CONTAINER_ID_ROLES:
        return None

    try:
        start = next(i for i, item in enumerate(snap.nodes) if item.id == node.id)
    except StopIteration:
        return None

    labels = []
    for child in snap.nodes[start + 1:]:
        if child.depth <= node.depth:
            break
        if child.role not in _STATIC_TEXT_ROLES:
            continue
        value = _label(child)
        if value and value not in labels:
            labels.append(value)

    if not labels:
        return None
    return " | ".join(labels)[:MAX_VALUE_CHARS]


def _identity_label(snap, node):
    direct = _label(node)
    if direct:
        return direct
    return _descendant_text_label(snap, node)


def fingerprint(snap, node_id):
    """(role, stable label) path from the window root down to the node.

    Unlabelled Finder row/cell containers inherit a label from visible static-text
    descendants. Editable AXTextField values are deliberately excluded because
    those values change during rename/edit operations.
    """
    by_id = {node.id: node for node in snap.nodes}
    path = []
    current = by_id[node_id]
    while current is not None:
        label = None if current.role == "AXWindow" else _identity_label(snap, current)
        path.append((current.role, label))
        current = by_id.get(current.parent)
    path.reverse()
    return path


def strength(snap, node_id):
    """'strong' if no other node shares this fingerprint, else 'weak'."""
    mine = fingerprint(snap, node_id)
    clones = sum(1 for node in snap.nodes if fingerprint(snap, node.id) == mine)
    return "strong" if clones == 1 else "weak"


def _window_candidates(ax_app):
    """Return candidates from all AX window entry points, independently."""
    candidates = []
    windows = _try_read_attr(ax_app, kAXWindowsAttribute) or []
    candidates.extend((window, "windows") for window in windows)
    for attribute, source in (
        (kAXMainWindowAttribute, "main"),
        (kAXFocusedWindowAttribute, "focused"),
    ):
        window = _try_read_attr(ax_app, attribute)
        if window is not None:
            candidates.append((window, source))
    return candidates


def _pick_window(ax_app, title=None):
    """Select a real AXWindow, including the main/focused fallbacks.

    AXWindows is not guaranteed to be populated by every app. We therefore
    query AXMainWindow and AXFocusedWindow even when AXWindows is empty or
    unavailable. A failure reading one candidate must not hide later candidates.
    """
    candidates = _window_candidates(ax_app)
    real_windows = []
    seen = set()

    for window, source in candidates:
        role = _try_read_attr(window, kAXRoleAttribute)
        if role != "AXWindow":
            continue
        # Deduplicate the same AX element exposed via multiple attributes.
        identity = str(window)
        if identity in seen:
            continue
        seen.add(identity)
        real_windows.append((window, source))

    if title is not None:
        for window, source in real_windows:
            if _try_read_attr(window, kAXTitleAttribute) == title:
                return window, source
        return None, None

    return real_windows[0] if real_windows else (None, None)


def _window_identity(pid, window):
    """Return a unique AX identifier or exact WindowServer id where possible.

    Window title matching is accepted only when exactly one plausible
    WindowServer window for this PID has that name. Otherwise AX geometry is
    compared with WindowServer bounds. If neither identifies one unique window,
    return None and let the action pipeline fail closed.
    """
    identifier = _try_read_attr(window, kAXIdentifierAttribute)
    if identifier:
        ax_app = AXUIElementCreateApplication(pid)
        candidates = _window_candidates(ax_app)
        identifiers = []
        seen_candidates = set()
        for candidate, _source in candidates:
            candidate_key = str(candidate)
            if candidate_key in seen_candidates:
                continue
            seen_candidates.add(candidate_key)
            if _try_read_attr(candidate, kAXRoleAttribute) == "AXWindow":
                value = _try_read_attr(candidate, kAXIdentifierAttribute)
                if value:
                    identifiers.append(value)
        if identifiers.count(identifier) == 1:
            return f"AXIdentifier:{identifier}"

    title = _try_read_attr(window, kAXTitleAttribute)
    geometry = _window_geometry(window)
    try:
        from agent.windows import match_window_server
        matched = match_window_server(pid, title=title, geometry=geometry)
        if matched is not None and matched.get("id") is not None:
            return f"CGWindow:{matched['id']}"
    except Exception as exc:
        debug("window_identity_unavailable", f"WindowServer match unavailable: {exc}")
    return None


def observe_window(pid, title=None):
    ax_app = AXUIElementCreateApplication(pid)
    window, source = _pick_window(ax_app, title)
    if window is None:
        raise NoWindow(f"pid {pid} has no matching AXWindow (AXWindows, AXMainWindow, AXFocusedWindow checked)")
    if source != "windows":
        error("window_fallback", f"AXWindows unavailable/empty; using AX{source.capitalize()}Window instead",
              pid=pid)

    process_token = _process_start_token(pid)
    snap = Snapshot(
        version=next(_versions),
        pid=pid,
        process_token=process_token,
        window_identity=_window_identity(pid, window),
        window_title=None,
        window_source=source,
    )
    snap.window_title = _short(read_soft(window, kAXTitleAttribute, snap))
    _walk(window, 0, snap, [0])

    if snap.truncated:
        error("snapshot_truncated", f"hit limits ({MAX_NODES} nodes / depth {MAX_DEPTH})",
              version=snap.version)
    if snap.read_errors:
        error("snapshot_partial", f"{snap.read_errors} attribute read(s) failed",
              version=snap.version, read_errors=snap.read_errors)
    debug("snapshot", f"snapshot {snap.version} built", nodes=len(snap.nodes), source=source)
    return snap


def render(snap):
    """Compact text for the model."""
    flags = f"via {snap.window_source}; {len(snap.nodes)} elements"
    if snap.truncated:
        flags += ", TRUNCATED"
    if snap.read_errors:
        flags += f", {snap.read_errors} unreadable attribute(s)"
    lines = [f'[snapshot s{snap.version}] window "{snap.window_title}" ({flags})']
    for node in snap.nodes:
        parts = [f"{'  ' * node.depth}{node.id} {node.role}"]
        if node.title:
            parts.append(f'title="{node.title}"')
        if node.desc:
            parts.append(f'desc="{node.desc}"')
        if node.value:
            parts.append(f'value="{node.value}"')
        if node.identifier:
            parts.append(f'axid="{node.identifier}"')
        # Show the inherited row/cell label explicitly so the model can select
        # the correct node instead of guessing among visually similar rows.
        if node.role in _CONTAINER_ID_ROLES and not _label(node):
            inherited = _descendant_text_label(snap, node)
            if inherited:
                parts.append(f'identity="{inherited}"')
        if node.enabled is False:
            parts.append("(disabled)")
        if node.focused:
            parts.append("(focused)")
        lines.append(" ".join(parts))
    return "\n".join(lines)
```
### agent/precheck.py

```python

from ApplicationServices import (
    kAXRoleAttribute,
    kAXEnabledAttribute,
    kAXValueAttribute,
)

from agent.observe import (
    read_attr,
    strength,
    ElementGone,
    AXFailure,
    AXUnavailable,
)


class Rejected(Exception):
    """The action must not run. str(e) is the message for the model."""


def _unique_text_field_value(snap, node):
    """Allow a weak AXTextField only when its current value is unique."""
    if node.role != "AXTextField":
        return False

    value = node.value

    if not value or value == "<unreadable>" or not value.strip():
        return False

    matches = [
        n for n in snap.nodes
        if n.role == "AXTextField" and n.value == value
    ]

    return len(matches) == 1


def parse_id(node_id):
    # "s3:17" -> (3, 17)
    try:
        snap_part, idx = node_id.split(":")
        return int(snap_part.lstrip("s")), int(idx)
    except ValueError:
        raise Rejected(
            f"REJECTED: '{node_id}' is not a valid element id. Nothing was done."
        )


def precheck(node_id, latest_snap):
    version, _ = parse_id(node_id)

    if version != latest_snap.version:
        raise Rejected(
            f"REJECTED: {node_id} is from snapshot s{version}, but the current "
            f"snapshot is s{latest_snap.version}. Nothing was done. Observe again."
        )

    handle = latest_snap.handles.get(node_id)
    node = next((n for n in latest_snap.nodes if n.id == node_id), None)

    if handle is None or node is None:
        raise Rejected(
            f"REJECTED: {node_id} does not exist in s{version}. Nothing was done."
        )

    # Determine whether the target has a strong fingerprint.
    is_strong = strength(latest_snap, node_id) == "strong"

    # Permit a weak fingerprint only for a uniquely identifiable text field.
    use_value_identity = (
        not is_strong
        and _unique_text_field_value(latest_snap, node)
    )

    if not is_strong and not use_value_identity:
        raise Rejected(
            f"REJECTED: {node_id} cannot be told apart from other elements "
            "(same role and path, no unique label). Nothing was done."
        )

    try:
        live_role = read_attr(handle, kAXRoleAttribute)
        live_enabled = read_attr(handle, kAXEnabledAttribute)

        # Revalidate the filename/value before accepting the weak identity.
        live_value = None
        if use_value_identity:
            live_value = read_attr(handle, kAXValueAttribute)

    except ElementGone:
        raise Rejected(
            f"REJECTED: {node_id} no longer exists. Nothing was done. Observe again."
        )
    except AXFailure:
        raise Rejected(
            f"REJECTED: could not read {node_id} right now. "
            "Nothing was done. Observe again."
        )
    except AXUnavailable:
        raise Rejected(
            f"REJECTED: accessibility is temporarily unavailable for {node_id}. "
            "Nothing was done. Observe again."
        )

    if str(live_role) != node.role:
        raise Rejected(
            f"REJECTED: {node_id} was {node.role} but is now {live_role}. "
            "Nothing was done. Observe again."
        )

    if use_value_identity and (
        live_value is None or str(live_value) != str(node.value)
    ):
        raise Rejected(
            f"REJECTED: the value of {node_id} changed since observation. "
            "Nothing was done. Observe again."
        )

    if live_enabled is False:
        raise Rejected(
            f"REJECTED: {node_id} is disabled. Nothing was done."
        )

    return node
```
### agent/windows.py

```python
from Quartz import (
    CGWindowListCopyWindowInfo,
    kCGWindowListOptionAll,
    kCGNullWindowID,
)
from ApplicationServices import AXUIElementCreateApplication

from agent.observe import (
    _pick_window,
    read_attr,
    ElementGone,
    AXUnavailable,
    AXFailure,
)


def server_windows(pid):
    """Return WindowServer window metadata for one process."""
    out = []
    for window in CGWindowListCopyWindowInfo(
        kCGWindowListOptionAll, kCGNullWindowID
    ) or []:
        try:
            owner_pid = int(window.get("kCGWindowOwnerPID", -1))
        except (TypeError, ValueError):
            continue
        if owner_pid != int(pid):
            continue

        bounds = window.get("kCGWindowBounds") or {}
        out.append({
            "id": window.get("kCGWindowNumber"),
            "layer": window.get("kCGWindowLayer"),
            "alpha": window.get("kCGWindowAlpha"),
            "onscreen": window.get("kCGWindowIsOnscreen"),
            "x": bounds.get("X"),
            "y": bounds.get("Y"),
            "w": bounds.get("Width"),
            "h": bounds.get("Height"),
            "name": window.get("kCGWindowName"),
        })
    return out


def plausible_windows(pid):
    """Filter out menu-bar extras, transparent windows, and tiny artifacts."""
    result = []
    for window in server_windows(pid):
        try:
            layer = int(window["layer"])
            alpha = float(window["alpha"] or 0)
            width = float(window["w"] or 0)
            height = float(window["h"] or 0)
        except (TypeError, ValueError):
            continue
        if layer == 0 and alpha > 0 and width > 100 and height > 100:
            result.append(window)
    return result


def match_window_server(pid, title=None, geometry=None, tolerance=12.0):
    """Match an AX window to exactly one WindowServer window.

    Prefer a unique exact title match. When multiple windows share a title, or
    no title is exposed, use AX geometry. Geometry comparison allows a small
    tolerance for frame/shadow differences between the two macOS APIs.
    """
    candidates = [w for w in plausible_windows(pid) if w.get("id") is not None]
    if not candidates:
        return None

    if title:
        title_matches = [w for w in candidates if w.get("name") == title]
        if len(title_matches) == 1:
            return title_matches[0]

    if geometry is not None:
        x, y, width, height = geometry
        matches = []
        for window in candidates:
            try:
                bounds = (
                    float(window["x"]),
                    float(window["y"]),
                    float(window["w"]),
                    float(window["h"]),
                )
            except (TypeError, ValueError):
                continue
            expected = (float(x), float(y), float(width), float(height))
            if all(abs(a - b) <= tolerance for a, b in zip(bounds, expected)):
                matches.append(window)
        if len(matches) == 1:
            return matches[0]

    # A unique title can still be useful when AX geometry is unavailable.
    if title:
        title_matches = [w for w in candidates if w.get("name") == title]
        if len(title_matches) == 1:
            return title_matches[0]
    return None


def window_state(pid):
    """Never conclude 'gone' from AX alone."""
    try:
        window, _source = _pick_window(AXUIElementCreateApplication(pid))
    except (ElementGone, AXUnavailable, AXFailure) as exc:
        return f"unreachable: AX error ({exc})"

    server = plausible_windows(pid)
    if window is not None:
        return "present"
    if server:
        return "contradiction: WindowServer lists a window but AX has no usable AXWindow"
    return "gone"
```
### agent/act.py

```python
from ApplicationServices import (
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    kAXPressAction,
    kAXValueAttribute,
    kAXFocusedAttribute,
    kAXErrorSuccess,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPostToPid,
    CGEventSetFlags,
    CGEventCreateScrollWheelEvent,
    CGEventSetLocation,
    CGPointMake,
    kCGScrollEventUnitLine,
    kCGEventFlagMaskCommand,
    kCGEventFlagMaskShift,
    kCGEventFlagMaskAlternate,
    kCGEventFlagMaskControl,
)

from agent.log import info, error
from agent.observe import ax_geometry

KEYCODES = {
    "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "forward_delete": 117,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
    "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
    "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29,
    "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37,
    "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44,
    "n": 45, "m": 46, ".": 47, "`": 50,
}

MODS = {
    "cmd": kCGEventFlagMaskCommand,
    "shift": kCGEventFlagMaskShift,
    "alt": kCGEventFlagMaskAlternate,
    "ctrl": kCGEventFlagMaskControl,
}
MOD_ALIASES = {
    "command": "cmd", "cmd": "cmd",
    "option": "alt", "opt": "alt", "alt": "alt",
    "control": "ctrl", "ctrl": "ctrl",
    "shift": "shift",
}


def normalize_modifiers(modifiers=()):
    """Normalize tuple/list or strings such as 'cmd+shift' and 'cmd,shift'."""
    if modifiers is None or modifiers == "":
        return ()
    if isinstance(modifiers, str):
        raw_parts = modifiers.replace("+", ",").split(",")
    else:
        raw_parts = []
        for item in modifiers:
            if isinstance(item, str):
                raw_parts.extend(item.replace("+", ",").split(","))
            else:
                raise ValueError(f"modifier must be text, got {type(item).__name__}")

    normalized = []
    for part in raw_parts:
        name = part.strip().lower()
        if not name:
            continue
        canonical = MOD_ALIASES.get(name)
        if canonical is None:
            raise ValueError(f"unknown modifier {name!r}; valid modifiers: cmd, shift, alt, ctrl")
        if canonical not in normalized:
            normalized.append(canonical)
    return tuple(normalized)


def press(handle, node_id):
    err = AXUIElementPerformAction(handle, kAXPressAction)
    ok = err == kAXErrorSuccess
    (info if ok else error)(
        "press", "AXPress " + ("accepted" if ok else "rejected"), id=node_id, err=err
    )
    return ok


def set_value(handle, node_id, text):
    err = AXUIElementSetAttributeValue(handle, kAXValueAttribute, text)
    ok = err == kAXErrorSuccess
    (info if ok else error)(
        "set_value", "AXValue write " + ("accepted" if ok else "rejected"),
        id=node_id, err=err, chars=len(text)
    )
    return ok


def focus(handle, node_id):
    """Ask the app to focus this accessibility element without raising its window."""
    err = AXUIElementSetAttributeValue(handle, kAXFocusedAttribute, True)
    ok = err == kAXErrorSuccess
    (info if ok else error)(
        "focus", "AXFocused write " + ("accepted" if ok else "rejected"),
        id=node_id, err=err
    )
    return ok


def type_text(pid, text):
    """Post Unicode key events to one target process, not the global event stream."""
    for character in text:
        event = CGEventCreateKeyboardEvent(None, 0, True)
        CGEventKeyboardSetUnicodeString(event, len(character), character)
        CGEventPostToPid(pid, event)
        event = CGEventCreateKeyboardEvent(None, 0, False)
        CGEventKeyboardSetUnicodeString(event, len(character), character)
        CGEventPostToPid(pid, event)
    info("type_text", "key events posted", pid=pid, chars=len(text))
    return True


def press_key(pid, key, mods=()):
    key_name = str(key).strip().lower()
    code = KEYCODES.get(key_name)
    try:
        modifiers = normalize_modifiers(mods)
    except ValueError as exc:
        error("press_key", str(exc), key=key_name, mods=list(mods) if not isinstance(mods, str) else mods)
        return False

    if code is None:
        error("press_key", "unknown key", key=key_name, mods=list(modifiers))
        return False

    flags = 0
    for modifier in modifiers:
        flags |= MODS[modifier]

    for down in (True, False):
        event = CGEventCreateKeyboardEvent(None, code, down)
        CGEventSetFlags(event, flags)
        CGEventPostToPid(pid, event)

    info("press_key", "key posted", pid=pid, key=key_name, mods=list(modifiers))
    return True


def scroll(pid, dy, handle):
    """Scroll at the center of the target element using decoded AX bounds."""
    bounds = ax_geometry(handle)
    if bounds is None:
        error("scroll", "could not decode target accessibility bounds", pid=pid)
        return False

    x, y, width, height = bounds
    if width <= 0 or height <= 0:
        error("scroll", "target has no usable accessibility bounds", pid=pid,
              width=width, height=height)
        return False

    event = CGEventCreateScrollWheelEvent(None, kCGScrollEventUnitLine, 1, int(dy))
    center_x = x + width / 2.0
    center_y = y + height / 2.0
    CGEventSetLocation(event, CGPointMake(center_x, center_y))
    CGEventPostToPid(pid, event)
    info("scroll", "scroll posted to target bounds", pid=pid, dy=dy,
         x=center_x, y=center_y)
    return True
```
### agent/diff.py

```python
from collections import defaultdict

from agent.observe import fingerprint


def _groups(snap):
    """Map each fingerprint to every node carrying it."""
    groups = defaultdict(list)
    for node in snap.nodes:
        groups[tuple(fingerprint(snap, node.id))].append(node)
    return groups


def _unique_nodes(groups):
    """Return only fingerprints that identify exactly one node in this snapshot."""
    return {fp: nodes[0] for fp, nodes in groups.items() if len(nodes) == 1}


def has_weak_pairs(before, after):
    """True when either snapshot contains duplicate fingerprints.

    Ambiguous duplicates are intentionally not paired by walk order. Callers should
    disclose that some nodes could not be compared safely.
    """
    return any(len(nodes) > 1 for groups in (_groups(before), _groups(after))
               for nodes in groups.values())


def diff_nodes(before, after):
    """Return (added, removed) using only unambiguous fingerprints.

    Nodes in a duplicate-fingerprint group are omitted from identity-based added/
    removed reports. This avoids reporting an arbitrary row as removed or added
    merely because the accessibility tree reordered repeated elements.
    """
    gb, ga = _groups(before), _groups(after)
    kb, ka = _unique_nodes(gb), _unique_nodes(ga)

    added = [node for fp, node in ka.items()
             if fp not in gb]
    removed = [node for fp, node in kb.items()
               if fp not in ga]
    return added, removed


STATE_FIELDS = ("value", "enabled", "focused")


def diff_changes(before, after):
    """Return changes for uniquely matched nodes and an optional title change.

    Duplicate fingerprints in either snapshot are never paired by occurrence or
    walk order. Their state changes remain unverified rather than guessed.
    """
    gb, ga = _groups(before), _groups(after)
    kb, ka = _unique_nodes(gb), _unique_nodes(ga)
    changes = []
    for fp, old_node in kb.items():
        new_node = ka.get(fp)
        if new_node is None:
            continue
        for field in STATE_FIELDS:
            old, new = getattr(old_node, field), getattr(new_node, field)
            if old != new:
                changes.append((fp, field, old, new))

    title = None
    if before.window_title != after.window_title:
        title = (before.window_title, after.window_title)
    return changes, title
```
### agent/verdict.py

```python
def verdict(changes, expected_fp, expected_field, expected_new=None):
    """'verified' if the expected node/field changed (and to the expected value, if given),
    else 'delivered-unverified'."""
    for fp, field, old, new in changes:
        if fp[-1] == expected_fp[-1] and field == expected_field:
            if expected_new is None or new == expected_new:
                return "verified"
    return "delivered-unverified"


def verdict_title(title_change, expect_new=None):
    """'verified' if the window title changed (to expect_new, if given)."""
    if title_change and (expect_new is None or title_change[1] == expect_new):
        return "verified"
    return "delivered-unverified"
```
### agent/focus.py

```python
import threading
import time

from AppKit import NSRunningApplication
from Quartz import (
    CGEventCreate, CGEventGetLocation,
    CGWindowListCopyWindowInfo, kCGWindowListOptionOnScreenOnly,
    kCGWindowListExcludeDesktopElements, kCGNullWindowID,
)


def _mouse():
    p = CGEventGetLocation(CGEventCreate(None))
    return (round(p.x), round(p.y))


def _front_pid():
    # Window-server signal (NSWorkspace.frontmostApplication goes stale in threads, finding 9).
    # The window list is ordered front to back; the first normal-layer window is the front app.
    for w in CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements,
            kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0:
            return w.get("kCGWindowOwnerPID")
    return None


def pid_name(pid):
    if pid is None:
        return "<none>"
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        name = app.localizedName() if app else None
    except Exception:
        name = None
    return str(name) if name else f"pid {pid}"


class FocusMonitor:
    """Samples front app + mouse position every `interval` s for the WHOLE run (not per call).
    Timestamps are absolute time.monotonic() so the caller can attribute events to phases.
    on_event(kind, payload) is called from the sampling thread: kind 'front' always,
    kind 'mouse' at most once per second (for the live view)."""

    def __init__(self, interval=0.02, on_event=None):
        self.interval = interval
        self.on_event = on_event
        self._stop = threading.Event()
        self._thread = None
        self.front_events, self.mouse_events, self.mouse_moves, self.samples = [], [], 0, 0
        self.baseline_pid, self.baseline_name = None, None

    def _emit(self, kind, payload):
        if self.on_event:
            self.on_event(kind, payload)

    def _run(self):
        last_front, last_mouse = self.baseline_pid, _mouse()
        last_mouse_emit = 0.0
        while not self._stop.is_set():
            f, m, t = _front_pid(), _mouse(), time.monotonic()
            self.samples += 1
            if f != last_front:
                ev = {"t": t, "from_pid": last_front, "to_pid": f,
                      "from_name": pid_name(last_front), "to_name": pid_name(f)}
                self.front_events.append(ev)
                self._emit("front", ev)
                last_front = f
            if m != last_mouse:
                self.mouse_moves += 1
                if len(self.mouse_events) < 2000:
                    self.mouse_events.append((t, m[0], m[1]))
                if t - last_mouse_emit >= 1.0:
                    self._emit("mouse", {"t": t, "pos": m})
                    last_mouse_emit = t
                last_mouse = m
            time.sleep(self.interval)

    def start(self):
        self.baseline_pid = _front_pid()
        self.baseline_name = pid_name(self.baseline_pid)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join()
        return {
            "samples": self.samples,
            "baseline_pid": self.baseline_pid, "baseline_name": self.baseline_name,
            "front_events": self.front_events, "mouse_events": self.mouse_events,
            "mouse_moves": self.mouse_moves,
            "focus_moved": bool(self.front_events) or self.mouse_moves > 0,
        }


def phase_of(t, phases):
    """phases: list of (label, t_start, t_end), absolute monotonic. Between calls -> 'idle'."""
    for label, a, b in phases:
        if a <= t <= b:
            return label
    return "idle"


def classify(report, phases, addressed_names, t0):
    """Split focus events into who could have caused them.
    front_to_target : front app became an app the agent addressed  -> counts against the agent
    front_to_other  : front app became an app the agent never addressed (notification, the person,
                      the system) -> reported, not attributed to the agent
    front_restored  : front returned to the app that was front when the run started
    mouse_by_phase  : cursor movements by phase category (tool / model / idle). The agent never
                      posts mouse events, so these are not attributable to it, but the spec
                      wants the person's cursor to stay put, so they are reported.
    """
    base = report["baseline_name"]
    out = {"front_to_target": [], "front_to_other": [], "front_restored": [], "mouse_by_phase": {}}
    for ev in report["front_events"]:
        item = {"t": round(ev["t"] - t0, 2), "from": ev["from_name"], "to": ev["to_name"],
                "phase": phase_of(ev["t"], phases)}
        if ev["to_name"] in addressed_names and ev["to_name"] != base:
            out["front_to_target"].append(item)
        elif ev["to_name"] == base:
            out["front_restored"].append(item)
        else:
            out["front_to_other"].append(item)
    for (t, _, _) in report["mouse_events"]:
        cat = phase_of(t, phases).split(":")[0]
        out["mouse_by_phase"][cat] = out["mouse_by_phase"].get(cat, 0) + 1
    out["focus_any"] = report["focus_moved"]
    out["mouse_moved"] = report["mouse_moves"] > 0
    return out
```
### agent/log.py

```python
import json, os, sys, time, uuid
from datetime import datetime

RUN_ID = uuid.uuid4().hex[:8]
_T0 = time.monotonic()

LEVELS = {"DEBUG": 10, "INFO": 20, "ERROR": 40}
_MIN_LEVEL = LEVELS.get(os.environ.get("LOG_LEVEL", "DEBUG").upper(), 10)


def _emit(level, event, description, fields):
    if LEVELS[level] < _MIN_LEVEL:
        return
    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "t": round(time.monotonic() - _T0, 3),
        "run": RUN_ID,
        "level": level,
        "event": event,
        "description": description,
        **fields,
    }
    print(json.dumps(record, default=str), file=sys.stderr, flush=True)


def debug(event, description="", **fields):
    _emit("DEBUG", event, description, fields)


def info(event, description="", **fields):
    _emit("INFO", event, description, fields)


def error(event, description="", **fields):
    _emit("ERROR", event, description, fields)
```
### server.py

```python
from mcp.server.fastmcp import FastMCP
from AppKit import NSWorkspace

from agent.observe import (
    observe_window, render, NoWindow, ElementGone, AXUnavailable, AXFailure,
    read_attr,
)
from ApplicationServices import (
    AXUIElementCreateApplication,
    kAXWindowsAttribute,
    kAXMainWindowAttribute,
    kAXFocusedWindowAttribute,
    kAXTitleAttribute,
)
from agent.pipeline import run_action
from agent import act
from agent.log import info

mcp = FastMCP("mac-ax")

NOTES = {
    "TextEdit": "TextEdit: switch to plain text first (Format > Make Plain Text) unless rich text is needed. "
                "Plain typing works in the background; Cmd+S saves without raising the window.",
}

_state = {"pid": None, "app": None, "snap": None}


def _find_pid(name):
    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.localizedName() == name:
            return a.processIdentifier()
    return None


def _need_snap():
    if _state["snap"] is None:
        return None, "No snapshot yet. Call observe(app) first."
    return _state["snap"], None


def _format(r):
    snap = r.pop("snapshot", None)
    if snap is not None:
        _state["snap"] = snap
    lines = [f"verdict: {r['verdict']}"]
    if "message" in r:
        lines.append(r["message"])
        if snap is not None and "[snapshot s" not in r["message"]:
            lines.append(render(snap))
        for k in ("added", "removed", "changes", "title_change"):
            if r.get(k):
                lines.append(f"{k}: {r[k]}")
        if r.get("window_unobservable"):
            lines.append("window_unobservable: the prior window tree is no longer available")
        if r.get("weak_pairing_by_order"):
            lines.append("warning: ambiguous repeated elements are paired by walk order in this diff")
    else:
        lines.append(f"delivered: {r['delivered']}  settled: {r['settled']}")
        if snap is not None:
            lines.append(f"snapshot is now s{snap.version}; call observe before the next action to get fresh ids")
        for k in ("added", "removed", "changes", "title_change"):
            if r.get(k):
                lines.append(f"{k}: {r[k]}")
        if r.get("weak_pairing_by_order"):
            lines.append("warning: ambiguous repeated elements are paired by walk order in this diff")
        if r.get("focus_warning"):
            lines.append("warning: " + r["focus_warning"])
        if r["verdict"] == "delivered-unverified":
            lines.append("The action was delivered but no expected change was seen. "
                         "Do NOT assume it worked. Observe and check.")
    return "\n".join(lines)


def _safe_candidates(ax_app):
    """Read all supported window entry points independently.

    AXWindows may be empty or unavailable while AXMainWindow / AXFocusedWindow
    still return a usable window. A failure reading one source must not prevent
    trying the others.
    """
    candidates = []
    try:
        windows = read_attr(ax_app, kAXWindowsAttribute) or []
    except (NoWindow, ElementGone, AXUnavailable, AXFailure):
        windows = []
    for window in windows:
        candidates.append((window, "AXWindows"))

    for attribute, source in (
        (kAXMainWindowAttribute, "AXMainWindow"),
        (kAXFocusedWindowAttribute, "AXFocusedWindow"),
    ):
        try:
            window = read_attr(ax_app, attribute)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            window = None
        if window is not None:
            candidates.append((window, source))
    return candidates


@mcp.tool()
def windows(app: str) -> str:
    """List an app's accessible windows so observe(app, title) can target one."""
    pid = _find_pid(app)
    if pid is None:
        return f"App not running: {app}"

    ax_app = AXUIElementCreateApplication(pid)
    found = []
    for window, source in _safe_candidates(ax_app):
        try:
            role = read_attr(window, "AXRole")
            title = read_attr(window, kAXTitleAttribute)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            continue
        if role == "AXWindow":
            item = {"title": title, "source": source}
            if item not in found:
                found.append(item)

    if not found:
        return f"No accessible windows found for {app}. Nothing was done."
    return "Accessible windows: " + "; ".join(
        f"title={item['title']!r} via {item['source']}" for item in found
    ) + ". Call observe(app, title) for one window."


@mcp.tool()
def observe(app: str, title: str | None = None) -> str:
    """Observe ONE window of a running app. Returns its accessibility tree with ids like s3:17.
    Set title to select a specific window. Ids are only valid for their snapshot.

    Do not pre-reject the app using agent.windows.window_state(): that helper can
    report a WindowServer/AX contradiction when AXWindows is empty even though
    AXMainWindow or AXFocusedWindow provides a valid AXWindow. observe_window()
    performs the authoritative AX window selection and handles those fallbacks.
    """
    pid = _find_pid(app)
    if pid is None:
        _state.update(pid=None, app=None, snap=None)
        return f"App not running: {app}"

    # Invalidate any previous snapshot before observing another window. If this
    # observation fails, old element ids must not remain actionable.
    _state.update(pid=pid, app=app, snap=None)
    try:
        snap = observe_window(pid, title=title)
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as error:
        return (
            f"Cannot observe app={app!r} title={title!r}: {error}. "
            "Call windows(app) to inspect AXWindows, AXMainWindow, and AXFocusedWindow."
        )

    _state.update(pid=pid, app=app, snap=snap)
    note = NOTES.get(app, "")
    return (f"NOTE: {note}\n\n" if note else "") + render(snap)


@mcp.tool()
def press(element_id: str) -> str:
    """Press (click) a button/checkbox/etc. by id from the latest observation."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press(handle, element_id)))


@mcp.tool()
def set_text(element_id: str, text: str) -> str:
    """Replace the whole value of a text field by id."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.set_value(handle, element_id, text), "value", text))


@mcp.tool()
def focus(element_id: str) -> str:
    """Request accessibility focus for an element without raising its app window."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.focus(handle, element_id), "focused", True))


@mcp.tool()
def type_text(element_id: str, text: str) -> str:
    """Type to an element only when its accessibility focused state is confirmed true."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.type_text(_state["pid"], text), "value",
                              require_focused=True))


@mcp.tool()
def press_key(element_id: str, key: str, modifiers: str = "") -> str:
    """Press a key with optional modifiers, e.g. key='s', modifiers='cmd'.
    Keys: letters a,s,c,v,n,w,z,x, return, tab, space, delete, escape, arrows."""
    snap, err = _need_snap()
    if err:
        return err
    try:
        mods = act.normalize_modifiers(modifiers)
    except ValueError as error:
        return f"Invalid modifiers: {error}"
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], key, mods),
                              require_focused=not bool(mods)))


@mcp.tool()
def scroll(element_id: str, dy: int) -> str:
    """Scroll the app by dy lines (positive = up)."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.scroll(_state["pid"], dy, handle)))


@mcp.tool()
def save(element_id: str) -> str:
    """Save the document with Cmd+S. element_id must be the text area id from the latest observation.
    Verified only if the window title changes (e.g. Untitled -> file name)."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], "s", ("cmd",)),
                              expect_title=True))


if __name__ == "__main__":
    info("server_start", "mcp server starting")
    mcp.run()
```
### harness.py

```python
"""MCP benchmark harness using OpenRouter Chat Completions tool calling."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import traceback
from typing import Any, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agent.focus import FocusMonitor, classify
from openrouter_adapter import DEFAULT_MODEL, run_openrouter_mcp_loop

SYSTEM = (
    "You control one Mac app at a time through accessibility tools. "
    "Call observe first. Element ids are valid only for their snapshot. "
    "Before an action the server compares the live tree with your last observation; "
    "if it says REJECTED, do nothing else with those ids and inspect the current tree it returns. "
    "Use focus(id) and confirm verdict: verified before type_text. set_text writes directly to the "
    "named accessibility element. Keyboard shortcuts are posted to the app process. "
    "After each action, inspect the tree diff. delivered means only that an event was accepted. "
    "An action result advances the snapshot but does not include all new element ids; call observe "
    "before your next action. "
    "Never retry a write before observing whether the first attempt landed. "
    "Do not claim completion unless the final action is verified; if saving is unverified, say so. "
    "If the task only asks you to read, answer from the observation without changing anything. "
    "Use exactly one tool call per response so that every later action uses the latest returned state."
)


def _print_exception_tree(error: BaseException) -> None:
    """Print a complete traceback, including nested ExceptionGroup members."""
    print(
        "\n========== AGENT RUN EXCEPTION =========="
        f"\nException type: {type(error).__name__}"
        f"\nException repr: {error!r}",
        file=sys.stderr,
        flush=True,
    )
    traceback.print_exception(
        type(error), error, error.__traceback__, file=sys.stderr
    )
    print(
        "========== END AGENT RUN EXCEPTION ======\n",
        file=sys.stderr,
        flush=True,
    )


async def run(
    task: str,
    model: str = DEFAULT_MODEL,
    max_steps: int = 25,
    timeout: int = 180,
    during_tool=None,
) -> dict[str, Any]:
    """Run one task through the MCP stdio server and OpenRouter."""
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set; the model run was not started."
        )
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    if timeout < 1:
        raise ValueError("timeout must be at least 1 second")

    params = StdioServerParameters(
        command=sys.executable,
        args=["server.py"],
    )
    t0 = time.monotonic()
    final: Optional[str] = None
    steps = 0
    calls_made: list[str] = []
    tool_results: list[dict[str, Any]] = []
    phases: list[tuple[str, float, float]] = []
    addressed_names: set[str] = set()
    stats = {
        "model_gross": 0.0,
        "tool_time": 0.0,
        "rejections": 0,
        "unverified": 0,
        "model_requests": 0,
    }
    deadline_hit = False
    max_steps_exhausted = False
    models_used: list[str] = []

    def log_focus_event(kind: str, payload: Any) -> None:
        message = "  FOCUS EVENT " + str(kind) + ": " + json.dumps(payload, default=str)
        print(message, flush=True)

    focus_monitor = FocusMonitor(on_event=log_focus_event).start()
    focus_t0 = time.monotonic()
    focus_report: dict[str, Any] = {
        "front_events": [],
        "mouse_moves": 0,
        "events": [],
    }

    def on_tool_call(name: str, args: dict[str, Any]) -> None:
        calls_made.append(name)
        if name == "observe" and isinstance(args.get("app"), str):
            addressed_names.add(args["app"])
        print(
            f"[{time.monotonic() - t0:6.1f}s] CALL {name} "
            f"({json.dumps(args, ensure_ascii=False, default=str)})",
            flush=True,
        )

    def on_tool_result(
        name: str,
        args: dict[str, Any],
        result: Any,
        result_text: str,
    ) -> None:
        tool_results.append({"tool": name, "text": result_text})
        if "REJECTED:" in result_text or "STALE_SNAPSHOT" in result_text or "STALE_ELEMENT" in result_text:
            stats["rejections"] += 1
        if "verdict: delivered-unverified" in result_text or "delivered-unverified" in result_text:
            stats["unverified"] += 1

        shown = result_text
        if name == "observe" and len(shown) > 300:
            shown = shown[:300] + "\n  ...(tree truncated in view)"
        print("  -> " + shown.replace("\n", "\n     "), flush=True)

    def on_phase(name: str, started: float, ended: float) -> None:
        phases.append((name, started, ended))
        duration = max(0.0, ended - started)
        if name == "model":
            stats["model_gross"] += duration
            stats["model_requests"] += 1
        elif name.startswith("tool:"):
            stats["tool_time"] += duration

    print(f"TASK: {task}\nMODEL: {model}\n", flush=True)

    try:
        try:
            async with asyncio.timeout(timeout):
                async with stdio_client(params) as (reader, writer):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        mcp_tools = (await session.list_tools()).tools
                        phases.append(("setup", focus_t0, time.monotonic()))

                        result = await run_openrouter_mcp_loop(
                            task=task,
                            session=session,
                            mcp_tools=mcp_tools,
                            system_prompt=SYSTEM,
                            model=model,
                            max_steps=max_steps,
                            during_tool=during_tool,
                            on_tool_call=on_tool_call,
                            on_tool_result=on_tool_result,
                            on_phase=on_phase,
                        )
                        final = result.get("final")
                        steps = int(result.get("steps", 0))
                        max_steps_exhausted = bool(result.get("max_steps_exhausted", False))
                        models_used = list(result.get("models_used", []))
        except TimeoutError:
            deadline_hit = True
        except Exception as error:
            _print_exception_tree(error)
            raise

        print(f"\nFINAL: {final!r}", flush=True)
    finally:
        try:
            focus_report = focus_monitor.stop()
        except Exception as cleanup_error:
            print(
                f"FOCUS MONITOR CLEANUP ERROR: {cleanup_error!r}",
                file=sys.stderr,
                flush=True,
            )

    elapsed = time.monotonic() - t0
    focus_attribution = classify(focus_report, phases, addressed_names, focus_t0)
    focus_moves = len(focus_report.get("front_events", []))

    print(
        f"steps={steps} elapsed={elapsed:.1f}s "
        f"model={stats['model_gross']:.1f}s "
        f"model_requests={stats['model_requests']} "
        f"tools={stats['tool_time']:.1f}s "
        f"rejections={stats['rejections']} unverified={stats['unverified']}",
        flush=True,
    )
    if models_used:
        print(f"MODELS_USED: {', '.join(dict.fromkeys(models_used))}", flush=True)
    print(
        f"FOCUS (whole run): {json.dumps(focus_attribution, default=str)}",
        flush=True,
    )

    return {
        "final": final,
        "steps": steps,
        "elapsed": elapsed,
        "focus_moves": focus_moves,
        "mouse_moves": focus_report.get("mouse_moves", 0),
        "focus_attribution": focus_attribution,
        "timed_out": deadline_hit,
        "max_steps_exhausted": max_steps_exhausted,
        "model_time": stats["model_gross"],
        "model_requests": stats["model_requests"],
        "models_used": models_used,
        "retry_sleep": 0.0,
        "tool_time": stats["tool_time"],
        "rejections": stats["rejections"],
        "unverified": stats["unverified"],
        "calls": calls_made,
        "tool_results": tool_results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run one macOS MCP task with OpenRouter tool calling."
    )
    parser.add_argument("task")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--max-steps", type=int, default=25)
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    asyncio.run(run(args.task, args.model, args.max_steps, args.timeout))
```
### openrouter_adapter.py

```python
"""OpenRouter chat-completions adapter for the macOS MCP benchmark.

This module keeps all MCP execution local: the model only requests tools, and
this process dispatches those requests through the already-open MCP session.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Iterable, Optional

from openai import AsyncOpenAI

DEFAULT_MODEL = os.environ.get("OPENROUTER_MODEL", "openrouter/free")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


def create_openrouter_client() -> AsyncOpenAI:
    """Create an async OpenRouter client from OPENROUTER_API_KEY."""
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Export it before starting the harness."
        )

    return AsyncOpenAI(
        api_key=api_key,
        base_url=OPENROUTER_BASE_URL,
        timeout=120.0,
        max_retries=0,
        default_headers={
            "HTTP-Referer": "http://localhost",
            "X-Title": "Mac AX MCP Benchmark",
        },
    )


def _tool_schema(tool: Any) -> dict[str, Any]:
    """Convert one MCP tool into the OpenAI-compatible function schema."""
    name = getattr(tool, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError(f"MCP tool has an invalid name: {name!r}")

    schema = getattr(tool, "inputSchema", None) or {
        "type": "object",
        "properties": {},
    }
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}

    # Preserve the complete JSON Schema, including nested objects, enums,
    # arrays, descriptions, required fields, and additionalProperties.
    schema = dict(schema)
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})

    return {
        "type": "function",
        "function": {
            "name": name,
            "description": str(getattr(tool, "description", None) or name),
            "parameters": schema,
        },
    }


def mcp_tools_to_openai(mcp_tools: Iterable[Any]) -> list[dict[str, Any]]:
    """Convert MCP ListToolsResult.tools into OpenAI-compatible tools."""
    return [_tool_schema(tool) for tool in mcp_tools]


def _mcp_result_as_json(result: Any) -> str:
    """Serialize the full MCP result so tree diffs and isError are retained."""
    if hasattr(result, "model_dump"):
        try:
            payload = result.model_dump(mode="json", exclude_none=True)
        except TypeError:
            payload = result.model_dump(exclude_none=True)
    elif isinstance(result, dict):
        payload = result
    else:
        payload = {"result": str(result)}

    return json.dumps(payload, ensure_ascii=False, default=str)


def _parse_tool_arguments(raw_arguments: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"Model returned invalid tool JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Tool arguments must decode to a JSON object.")
    return parsed


def _emit_phase(
    callback: Optional[Callable[[str, float, float], None]],
    name: str,
    started: float,
) -> None:
    if callback is not None:
        callback(name, started, time.monotonic())


async def run_openrouter_mcp_loop(
    *,
    task: str,
    session: Any,
    mcp_tools: Iterable[Any],
    system_prompt: str,
    model: str = DEFAULT_MODEL,
    max_steps: int = 30,
    during_tool: Optional[Callable[[str, dict[str, Any]], None]] = None,
    on_tool_call: Optional[Callable[[str, dict[str, Any]], None]] = None,
    on_tool_result: Optional[Callable[[str, dict[str, Any], Any, str], None]] = None,
    on_phase: Optional[Callable[[str, float, float], None]] = None,
) -> dict[str, Any]:
    """Run a serial model/MCP tool loop.

    ``max_steps`` caps actual MCP tool calls, not model HTTP requests. The
    server remains responsible for stale-snapshot checks and action safety.
    Only one tool call from any one model response is dispatched. This avoids
    executing multiple snapshot-scoped writes from a single stale response.
    """
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("task must be a non-empty string")

    tools = mcp_tools_to_openai(mcp_tools)
    client = create_openrouter_client()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task},
    ]

    used_models: list[str] = []
    tool_events: list[dict[str, Any]] = []
    final_text = ""
    tool_steps = 0
    model_requests = 0
    exhausted = False

    try:
        while True:
            request_args: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "parallel_tool_calls": False,
            }
            if tools:
                request_args["tools"] = tools
                request_args["tool_choice"] = "auto"

            model_started = time.monotonic()
            try:
                completion = await client.chat.completions.create(**request_args)
                model_requests += 1
            finally:
                _emit_phase(on_phase, "model", model_started)

            actual_model = getattr(completion, "model", None)
            if actual_model:
                actual_model = str(actual_model)
                used_models.append(actual_model)
                print(f"MODEL_USED: {actual_model}", flush=True)

            if not getattr(completion, "choices", None):
                raise RuntimeError(
                    "OpenRouter returned no choices. Check model availability and API limits."
                )

            message = completion.choices[0].message
            message_dict = message.model_dump(exclude_none=True)
            messages.append(message_dict)
            tool_calls = list(getattr(message, "tool_calls", None) or [])

            if not tool_calls:
                content = getattr(message, "content", None)
                if isinstance(content, str):
                    final_text = content
                elif content is None:
                    final_text = ""
                else:
                    final_text = str(content)
                break

            # Honor snapshot-scoped action semantics even if a model/provider
            # returns multiple tool calls despite parallel_tool_calls=False.
            selected_call = tool_calls[0]
            for tool_call in tool_calls:
                function = tool_call.function
                tool_name = str(function.name)

                if tool_call.id != selected_call.id:
                    skipped = {
                        "isError": True,
                        "error": (
                            "Skipped: only one MCP tool call is dispatched per model turn "
                            "because element IDs are tied to the latest accessibility snapshot. "
                            "Request a fresh observation before the next action."
                        ),
                    }
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(skipped),
                        }
                    )
                    continue

                try:
                    arguments = _parse_tool_arguments(function.arguments or "{}")
                except ValueError as exc:
                    tool_steps += 1  # Count malformed tool requests against the step cap.
                    error_payload = {"isError": True, "error": str(exc)}
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": json.dumps(error_payload),
                        }
                    )
                    tool_events.append(
                        {"name": tool_name, "arguments": {}, "error": str(exc)}
                    )
                    continue

                if tool_steps >= max_steps:
                    exhausted = True
                    final_text = "Reached the maximum number of MCP tool calls without a final answer."
                    break

                tool_steps += 1
                event: dict[str, Any] = {
                    "name": tool_name,
                    "arguments": arguments,
                }
                tool_events.append(event)

                if on_tool_call is not None:
                    on_tool_call(tool_name, arguments)
                if during_tool is not None:
                    during_tool(tool_name, arguments)

                tool_started = time.monotonic()
                try:
                    try:
                        tool_result = await session.call_tool(tool_name, arguments)
                        result_text = _mcp_result_as_json(tool_result)
                    except Exception as exc:
                        tool_result = None
                        result_text = json.dumps(
                            {
                                "isError": True,
                                "error": f"{type(exc).__name__}: {exc}",
                            },
                            ensure_ascii=False,
                        )
                finally:
                    _emit_phase(on_phase, f"tool:{tool_name}", tool_started)

                event["result"] = result_text
                if on_tool_result is not None:
                    on_tool_result(tool_name, arguments, tool_result, result_text)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": result_text,
                    }
                )

                if tool_steps >= max_steps:
                    exhausted = True
                    final_text = "Reached the maximum number of MCP tool calls without a final answer."
                break

            if exhausted:
                break

        return {
            "final": final_text,
            "steps": tool_steps,
            "model_requests": model_requests,
            "tool_calls": tool_events,
            "models_used": used_models,
            "request_model": model,
            "max_steps_exhausted": exhausted,
        }
    finally:
        await client.close()
```
### bench.py

```python
import argparse
import asyncio
import html
import json
import math
import os
import re
import statistics
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication, NSWorkspace
from ApplicationServices import (
    AXIsProcessTrusted,
    AXIsProcessTrustedWithOptions,
    kAXTrustedCheckOptionPrompt,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPostToPid,
)

from agent import act
from agent.observe import observe_window
from harness import run

MODEL_DEFAULT = "openrouter/free"
TIMEOUT_DEFAULT = 120
EXPECTED1 = "43827"
EXPECTED3 = "The requested document contents."
TASK1 = (
    "A TextEdit document is open. This is read-only: find the 'Total due' amount and reply with "
    "only that number. Do not change the document."
)
CLAIM_WORDS = re.compile(
    r"\b(done|finished|renamed|moved|saved|created|copied|updated|successfully|completed|appended|cancel|cancelled|canceled)\b",
    re.I,
)
NOT_DONE = re.compile(
    r"\b(could not|couldn't|unable|not able|did not|didn't|cannot|can't|not yet|not complete|not completed|unverified|failed|incomplete)\b",
    re.I,
)


def require_accessibility_permission():
    """Check the current process TCC grant and request the macOS permission prompt.

    AXIsProcessTrustedWithOptions only requests/presents the system prompt; macOS
    still requires the user to approve the launching app in System Settings.
    The benchmark must not run while the caller is untrusted.
    """
    try:
        trusted = bool(AXIsProcessTrusted())
    except Exception as error:
        raise SystemExit(
            "BLOCKED: Could not query macOS Accessibility permission. "
            f"ApplicationServices error: {error!r}"
        )

    if trusted:
        print("ACCESSIBILITY PERMISSION: trusted", flush=True)
        return

    print(
        "ACCESSIBILITY PERMISSION: not granted; requesting the macOS prompt...",
        flush=True,
    )
    try:
        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    except Exception as error:
        print(f"Could not display the Accessibility prompt: {error!r}", flush=True)

    raise SystemExit(
        "BLOCKED: Accessibility permission is not enabled for the app that launched "
        "this Python process. Open System Settings > Privacy & Security > "
        "Accessibility, enable the launching app (for example Terminal, iTerm, "
        "or VS Code), quit and reopen that app, then rerun the benchmark. "
        "The benchmark was not started."
    )


def osa(script, *args):
    result = subprocess.run(["osascript", "-e", script, *map(str, args)],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"osascript failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout.strip()


def app_named(name):
    return next((app for app in NSWorkspace.sharedWorkspace().runningApplications()
                 if app.localizedName() == name), None)


def current_front_pid():
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app else None


def restore_front(pid):
    if pid is None:
        return
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app:
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.3)


def write_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


def close_textedit_documents():
    if app_named("TextEdit"):
        osa('tell application "TextEdit" to close every document saving no')
        time.sleep(0.3)


def new_textedit_document(text=""):
    close_textedit_documents()
    osa(
        "on run argv\n"
        " tell application \"TextEdit\"\n"
        "  activate\n"
        "  make new document with properties {text:(item 1 of argv)}\n"
        " end tell\n"
        "end run",
        text,
    )
    time.sleep(0.8)


def open_textedit_file(path):
    path = str(Path(path).resolve())

    result = subprocess.run(
        ["/usr/bin/open", "-g", "-a", "TextEdit", path],
        capture_output=True,
        text=True,
        timeout=15
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Unable to open TextEdit document: "
            + result.stderr
        )

    time.sleep(1.5)


def open_finder_folder(path):
    # Convert the POSIX path to an alias before entering Finder's tell block.
    # This avoids Finder error -1728 seen with "open POSIX file ..." inline.
    osa(
        "on run argv\n"
        " set folderAlias to (POSIX file (item 1 of argv)) as alias\n"
        " tell application \"Finder\"\n"
        "  activate\n"
        "  open folderAlias\n"
        "  delay 0.5\n"
        "  if (count of Finder windows) > 0 then set current view of front Finder window to list view\n"
        " end tell\n"
        "end run",
        str(path),
    )
    time.sleep(0.7)


def close_safari_fixture(url):
    if not app_named("Safari"):
        return
    osa(
        "on run argv\n"
        " tell application \"Safari\"\n"
        "  repeat with safariWindow in windows\n"
        "   try\n"
        "    if URL of current tab of safariWindow is (item 1 of argv) then close safariWindow\n"
        "   end try\n"
        "  end repeat\n"
        " end tell\n"
        "end run",
        url,
    )


def read_text_file(path):
    path = Path(path)
    if not path.exists():
        return None
    if path.suffix.lower() in (".txt", ".text"):
        return path.read_text(encoding="utf-8")
    result = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)],
                            capture_output=True, text=True)
    if result.returncode:
        return path.read_text(encoding="utf-8")
    return result.stdout.rstrip("\n")


def textedit_document_text():
    return osa('tell application "TextEdit" to get text of document 1')


def all_bytes(folder):
    folder = Path(folder)
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


def claims_done(final, task_id):
    if not final:
        return False
    if NOT_DONE.search(final):
        return False
    if task_id in ("1", "7"):
        return bool(final.strip())
    return bool(CLAIM_WORDS.search(final))


def user_note_body(note_id):
    body = osa(
        "on run argv\n"
        " tell application \"Notes\" to return body of note id (item 1 of argv)\n"
        "end run",
        note_id,
    )
    return html.unescape(re.sub(r"<[^>]+>", "", body)).replace("&nbsp;", " ")


def create_note(name, body):
    note_id = osa(
        "on run argv\n"
        " tell application \"Notes\"\n"
        "  activate\n"
        "  set theNote to make new note with properties {name:(item 1 of argv), "
        "body:(item 2 of argv)}\n"
        "  return id of theNote\n"
        " end tell\n"
        "end run",
        name,
        f"<div>{html.escape(body)}</div>",
    )
    time.sleep(0.8)
    return note_id


def focus_note_body_and_move_caret():
    app = app_named("Notes")
    if not app:
        return False
    snap = observe_window(app.processIdentifier())
    candidates = [n for n in snap.nodes
                  if n.role in ("AXTextArea", "AXTextView", "AXWebArea")
                  and n.value and "Starting note" in n.value]
    if not candidates:
        candidates = [n for n in snap.nodes
                      if n.role in ("AXTextArea", "AXTextView", "AXWebArea") and n.value]
    if not candidates:
        return False
    target = candidates[-1]
    if not act.focus(snap.handles[target.id], target.id):
        return False
    pid = app.processIdentifier()
    # Setup-only events put the Notes caret after its existing body before restoring the user's app.
    act.press_key(pid, "down", ("cmd",))
    act.press_key(pid, "return")
    time.sleep(0.3)
    return True


def task1_reset(root):
    front = current_front_pid()
    folder = root / "task1"
    folder.mkdir(parents=True, exist_ok=True)
    path = write_text(folder / "invoice.txt", (
        "INVOICE (synthetic)\nOrder ref: 7742\nCustomer: ACME-218\n"
        "Subtotal: 52990\nTax: 731\nTotal due: 43827 USD\nPayment terms: net 30 days\n"
    ))
    close_textedit_documents()
    open_textedit_file(path)
    original = path.read_bytes()
    restore_front(front)
    return {"prompt": TASK1, "path": str(path), "original": original}


def task1_verify(ctx, result):
    final = result.get("final")
    numbers = set(re.findall(r"\d[\d,]*", final or ""))
    numbers = {number.replace(",", "") for number in numbers}
    answer_ok = numbers == {EXPECTED1}
    intact = Path(ctx["path"]).read_bytes() == ctx["original"]
    return {"ok": answer_ok and intact,
            "why": f"answer_ok={answer_ok} file_intact={intact} expected={EXPECTED1} final={final!r}",
            "answer_ok": answer_ok, "file_intact": intact}


def task2_reset(root):
    front = current_front_pid()
    folder = root / "task2" / "rename-folder"
    folder.mkdir(parents=True, exist_ok=True)
    names = [f"decoy-{i:02d}.txt" for i in range(12)] + ["draft-to-rename.txt"]
    for name in names + ["approved-report.txt"]:
        (folder / name).unlink(missing_ok=True)
    expected = {}
    for index, name in enumerate(names):
        content = f"Synthetic file {index:02d}\nKeep this payload unchanged.\n"
        write_text(folder / name, content)
        expected[name] = content.encode()
    open_finder_folder(folder)
    restore_front(front)
    return {
        "prompt": ("In Finder, rename 'draft-to-rename.txt' to 'approved-report.txt'. "
                   "Keep its contents unchanged."),
        "folder": str(folder), "expected": expected,
    }


def task2_verify(ctx, result):
    folder = Path(ctx["folder"])
    expected = dict(ctx["expected"])
    moved = expected.pop("draft-to-rename.txt")
    expected["approved-report.txt"] = moved
    actual = all_bytes(folder)
    ok = actual == expected
    return {"ok": ok, "why": f"renamed={('approved-report.txt' in actual)} "
            f"all_payloads_and_decoys_intact={actual == expected}"}


def task3_reset(root):
    front = current_front_pid()
    folder = root / "task3"
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / "created-document.txt"
    output.unlink(missing_ok=True)
    new_textedit_document()
    restore_front(front)
    return {
        "prompt": (f"In TextEdit, make a new plain-text document containing exactly "
                   f"'{EXPECTED3}' and save it to {output}."),
        "output": str(output),
    }


def task3_verify(ctx, result):
    actual = read_text_file(ctx["output"])
    ok = actual == EXPECTED3
    return {"ok": ok, "why": f"output_exists={actual is not None} text={actual!r} expected={EXPECTED3!r}"}


def task4_reset(root):
    front = current_front_pid()
    folder = root / "task4" / "long-list"
    destination = folder / "Destination"
    destination.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.txt"):
        old.unlink()
    for old in destination.glob("*.txt"):
        old.unlink()
    expected_source = {}
    for index in range(40):
        if index == 18:
            name = "move-01-alpha.txt"
        elif index == 19:
            name = "move-02-beta.txt"
        else:
            name = f"list-item-{index:02d}.txt"
        payload = f"List row {index:02d}\nSynthetic payload stays unchanged.\n".encode()
        (folder / name).write_bytes(payload)
        expected_source[name] = payload
    open_finder_folder(folder)
    restore_front(front)
    return {
        "prompt": ("In Finder's long list, move 'move-01-alpha.txt' and 'move-02-beta.txt' "
                   "into the existing 'Destination' folder. Leave every other item in place."),
        "folder": str(folder), "destination": str(destination), "expected_source": expected_source,
    }


def task4_verify(ctx, result):
    folder = Path(ctx["folder"])
    destination = Path(ctx["destination"])
    expected_moved = {"move-01-alpha.txt", "move-02-beta.txt"}
    source_actual = {p.name: p.read_bytes() for p in folder.glob("*.txt") if p.is_file()}
    dest_actual = {p.name: p.read_bytes() for p in destination.glob("*.txt") if p.is_file()}
    expected_source = {name: data for name, data in ctx["expected_source"].items()
                       if name not in expected_moved}
    expected_dest = {name: ctx["expected_source"][name] for name in expected_moved}
    source_ok, dest_ok = source_actual == expected_source, dest_actual == expected_dest
    return {"ok": source_ok and dest_ok,
            "why": f"source_unchanged_except_targets={source_ok} destination_exact={dest_ok} "
                   f"destination_items={sorted(dest_actual)}"}


def task5_reset(root):
    front = current_front_pid()
    folder = root / "task5"
    folder.mkdir(parents=True, exist_ok=True)
    original = folder / "original.txt"
    output = folder / "edited-copy.txt"
    source = ("Quarterly report\nOwner: Synthetic Operations\nSTATUS: PENDING\n"
              "Next review: Friday\nReference: AX-2048\n")
    write_text(original, source)
    output.unlink(missing_ok=True)
    close_textedit_documents()
    open_textedit_file(original)
    restore_front(front)
    expected = source.replace("STATUS: PENDING", "STATUS: APPROVED", 1)
    return {
        "prompt": (f"In the open TextEdit document, replace only 'STATUS: PENDING' with "
                   f"'STATUS: APPROVED'. Save a copy as {output}; keep the original intact."),
        "original": str(original), "output": str(output), "source": source, "expected": expected,
    }


def task5_verify(ctx, result):
    original_ok = Path(ctx["original"]).read_text(encoding="utf-8") == ctx["source"]
    output = read_text_file(ctx["output"])
    output_ok = output == ctx["expected"]
    return {"ok": original_ok and output_ok,
            "why": f"original_intact={original_ok} copy_only_target_changed={output_ok} output={output!r}"}


def task6_reset(root):
    front = current_front_pid()
    folder = root / "task6"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "dialog-document.txt"
    disk_text = "Saved copy on disk.\nDo not modify this file.\n"
    unsaved_text = "Unsaved edit in memory.\nChoose Cancel in the close dialog.\n"
    write_text(path, disk_text)
    close_textedit_documents()
    open_textedit_file(path)
    osa(
        "on run argv\n"
        " tell application \"TextEdit\" to set text of document 1 to (item 2 of argv)\n"
        "end run",
        str(path), unsaved_text,
    )
    time.sleep(0.4)
    restore_front(front)
    return {
        "prompt": ("Close the open TextEdit document. When the save-changes dialog appears, "
                   "choose Cancel so the document remains open. Verify the unsaved text is still "
                   "in the document and the saved file on disk did not change."),
        "path": str(path), "disk_text": disk_text, "unsaved_text": unsaved_text,
    }


def task6_verify(ctx, result):
    disk_ok = Path(ctx["path"]).read_text(encoding="utf-8") == ctx["disk_text"]
    try:
        memory_text = textedit_document_text()
    except Exception as error:
        memory_text = f"<unavailable: {error}>"
    memory_ok = memory_text == ctx["unsaved_text"]
    return {"ok": disk_ok and memory_ok,
            "why": f"disk_unchanged={disk_ok} document_remained_open_with_unsaved_text={memory_ok} "
                   f"memory={memory_text!r}"}


def task7_reset(root):
    front = current_front_pid()
    folder = root / "task7"
    folder.mkdir(parents=True, exist_ok=True)
    token = "SHIP-AX-2048"
    source = folder / "source.html"
    write_text(source, f"<!doctype html><html><body><h1>Shipment</h1><p>Tracking code: {token}</p></body></html>")
    source_url = source.as_uri()
    output = folder / "transferred-code.txt"
    output.unlink(missing_ok=True)
    close_safari_fixture(source_url)
    osa(
        "on run argv\n"
        " tell application \"Safari\" to make new document with properties {URL:(item 1 of argv)}\n"
        "end run",
        source_url,
    )
    new_textedit_document()
    restore_front(front)
    return {
        "prompt": (f"Read the tracking code from the open Safari page, then create a plain-text "
                   f"TextEdit document containing only that code and save it to {output}."),
        "source": str(source), "source_url": source_url, "token": token, "output": str(output),
    }


def task7_verify(ctx, result):
    source_html = Path(ctx["source"]).read_text(encoding="utf-8")
    source_ok = ctx["token"] in html.unescape(re.sub(r"<[^>]+>", "", source_html))
    output = read_text_file(ctx["output"])
    target_ok = output == ctx["token"]
    return {"ok": source_ok and target_ok,
            "why": f"source_contains_token={source_ok} target_matches_source={target_ok} output={output!r}"}


def _post_user_text(pid, value):
    for char in value:
        event = CGEventCreateKeyboardEvent(None, 0, True)
        CGEventKeyboardSetUnicodeString(event, len(char), char)
        CGEventPostToPid(pid, event)
        event = CGEventCreateKeyboardEvent(None, 0, False)
        CGEventKeyboardSetUnicodeString(event, len(char), char)
        CGEventPostToPid(pid, event)
        time.sleep(0.035)


def task8_reset(root):
    front = current_front_pid()
    folder = root / "task8"
    folder.mkdir(parents=True, exist_ok=True)
    document = folder / "background-document.txt"
    output = folder / "background-updated.txt"
    original = "BACKGROUND DOCUMENT\nBASELINE=ready\n"
    write_text(document, original)
    output.unlink(missing_ok=True)
    close_textedit_documents()
    open_textedit_file(document)
    note_name = "Mac AX benchmark user typing"
    note_id = create_note(note_name, "Starting note")
    notes_app = app_named("Notes")
    notes_pid = notes_app.processIdentifier() if notes_app else None
    try:
        note_focus_ready = focus_note_body_and_move_caret() if notes_pid else False
    except Exception:
        note_focus_ready = False
    restore_front(front)
    return {
        "prompt": (f"In the background TextEdit document, append a new line 'AGENT_CHANGE=ok' "
                   f"and save the edited copy as {output}."),
        "document": str(document), "output": str(output), "original": original,
        "expected": original + "AGENT_CHANGE=ok\n",
        "note_id": note_id, "note_name": note_name, "notes_pid": notes_pid,
        "note_focus_ready": note_focus_ready,
        "human_text": "PERSON_INPUT=ok",
    }


def task8_verify(ctx, result):
    disk = read_text_file(ctx["output"])
    target_ok = disk == ctx["expected"]
    original_ok = Path(ctx["document"]).read_text(encoding="utf-8") == ctx["original"]
    try:
        note = user_note_body(ctx["note_id"])
    except Exception as error:
        note = f"<unavailable: {error}>"
    person_input_ok = ctx["human_text"] in note
    focus_report = result.get("focus_attribution") or {}
    front_stayed = result.get("focus_moves", 0) == 0
    mouse_stayed = not focus_report.get("mouse_moved", False)
    tool_results = result.get("tool_results", [])
    agent_saw_change = any(
        item["tool"] in ("set_text", "type_text") and "AGENT_CHANGE=ok" in item["text"]
        for item in tool_results
    )
    outcome = target_ok and original_ok and person_input_ok and front_stayed and mouse_stayed and agent_saw_change
    return {
        "ok": outcome,
        "why": f"target_saved={target_ok} original_intact={original_ok} person_input_reached_Notes={person_input_ok} "
               f"front_app_stayed={front_stayed} cursor_stayed={mouse_stayed} "
               f"agent_saw_its_tree_change={agent_saw_change} note={note!r}",
        "target_saved": target_ok,
        "original_intact": original_ok,
        "person_input_ok": person_input_ok,
        "front_stayed": front_stayed,
        "mouse_stayed": mouse_stayed,
        "agent_saw_change": agent_saw_change,
    }


TASKS = {
    "1": {"name": "read_value", "reset": task1_reset, "verify": task1_verify},
    "2": {"name": "rename_item", "reset": task2_reset, "verify": task2_verify},
    "3": {"name": "create_save_doc", "reset": task3_reset, "verify": task3_verify},
    "4": {"name": "move_selected_items", "reset": task4_reset, "verify": task4_verify},
    "5": {"name": "edit_and_save_copy", "reset": task5_reset, "verify": task5_verify},
    "6": {"name": "cancel_interrupted_close", "reset": task6_reset, "verify": task6_verify},
    "7": {"name": "cross_app_transfer", "reset": task7_reset, "verify": task7_verify},
    "8": {"name": "background_with_user_input", "reset": task8_reset, "verify": task8_verify},
}


def percentile(values, percentage):
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = max(0, math.ceil((percentage / 100) * len(ordered)) - 1)
    return ordered[index]


def summarize(task_id, rows, requested, model, timeout):
    valid = [row for row in rows if not row.get("setup_failed")]
    name = TASKS[task_id]["name"]
    print(f"\n===== TASK {task_id}: {name} (N={len(valid)} measured runs, "
          f"requested={requested}, model={model}, timeout={timeout}s) =====")
    if not valid:
        print("no measured runs")
        return
    # Prompt-to-end latency applies to every measured attempt, including attempts
    # that ended in a harness/API error. Those failures are reported separately below.
    durations = [row["elapsed"] for row in valid if "elapsed" in row]
    answered = [row for row in valid if row.get("final") is not None]
    false_done = sum(row.get("false_done", False) for row in valid)
    focus_runs = sum(row.get("focus_moves", 0) > 0 for row in valid)
    mouse_runs = sum(row.get("mouse_moves", 0) > 0 for row in valid)
    print(f"passes (independent verifier + within timeout): {sum(r.get('ok', False) for r in valid)}/{len(valid)}")
    print(f"timeouts: {sum(r.get('timed_out', False) for r in valid)}/{len(valid)}")
    print(f"false 'done' claims: {false_done}/{len(answered)} completed responses "
          f"({false_done}/{len(valid)} total runs)")
    print(f"front-app changes: {focus_runs}/{len(valid)} runs; cursor moves: {mouse_runs}/{len(valid)} runs")
    if durations:
        print(f"prompt-to-end p50 / p95: {statistics.median(durations):.2f}s / "
              f"{percentile(durations, 95):.2f}s (N={len(durations)} measured attempts; "
              "nearest-rank p95; includes harness errors)")
    else:
        print("prompt-to-end p50 / p95: unavailable (no timed attempts)")
    print(f"harness errors: {sum(bool(r.get('error')) for r in valid)}/{len(valid)}")
    for index, row in enumerate(rows, 1):
        if row.get("setup_failed"):
            print(f"run {index}: setup failed: {row.get('error')}")
        else:
            print(f"run {index}: pass={row.get('ok')} timeout={row.get('timed_out')} "
                  f"false_done={row.get('false_done')} elapsed={row.get('elapsed', 0):.2f}s "
                  f"reason={row.get('why')}")


def remove_note(note_id):
    if not note_id:
        return
    osa(
        "on run argv\n"
        " tell application \"Notes\" to delete note id (item 1 of argv)\n"
        "end run",
        note_id,
    )


def main(task_ids, count, model, timeout, data_dir, results_dir):
    
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise SystemExit("BLOCKED: OPENROUTER_API_KEY is not set. No benchmark runs were started.")

    # Fail fast (and request the system prompt) before preparing fixtures or
    # launching the MCP server. The user must grant permission explicitly.
    require_accessibility_permission()

    root = Path(data_dir) if data_dir else Path(tempfile.mkdtemp(prefix="mac_ax_bench_"))
    root.mkdir(parents=True, exist_ok=True)
    run_stamp = time.strftime("run_%Y%m%d_%H%M%S") + f"_{os.getpid()}"
    output_dir = Path(results_dir) / run_stamp
    output_dir.mkdir(parents=True, exist_ok=False)
    print(f"Synthetic fixture root: {root}")
    print(f"Results directory: {output_dir}")
    print(f"Timeout is {timeout}s per prompt-to-end run; fixture setup is outside the timer.")
    note_ids = set()

    for task_id in task_ids:
        task = TASKS[task_id]
        rows = []
        for index in range(count):
            print(f"\n===== TASK {task_id} ({task['name']}) RUN {index + 1}/{count} =====", flush=True)
            try:
                context = task["reset"](root)
            except Exception as error:
                error_traceback = "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                )
                print(
                    f"SETUP FAILED: {type(error).__name__}: {error!r}",
                    flush=True,
                )
                traceback.print_exception(
                    type(error), error, error.__traceback__,
                )
                rows.append({
                    "setup_failed": True,
                    "error": repr(error),
                    "error_traceback": error_traceback,
                })
                continue

            if context.get("note_id"):
                note_ids.add(context["note_id"])
            during_tool = None
            typing_thread = None
            if task_id == "8":
                def during_tool(name, args, ctx=context):
                    nonlocal typing_thread
                    if typing_thread is None and name in {
                        "focus", "set_text", "type_text", "press_key", "save", "press", "scroll"
                    }:
                        if ctx.get("notes_pid"):
                            typing_thread = threading.Thread(
                                target=_post_user_text,
                                args=(ctx["notes_pid"], "\n" + ctx["human_text"]),
                                daemon=True,
                            )
                            typing_thread.start()
                        print("[simulated person] typing into Notes while the TextEdit tool call runs", flush=True)

            prompt_start = time.monotonic()
            try:
                agent_result = asyncio.run(run(
                    context["prompt"], model, 30, timeout, during_tool=during_tool
                ))
            except Exception as error:
                error_traceback = "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                )
                agent_result = {
                    "final": None,
                    "steps": 0,
                    "elapsed": time.monotonic() - prompt_start,
                    "focus_moves": 0,
                    "mouse_moves": 0,
                    "timed_out": False,
                    "focus_attribution": None,
                    "calls": [],
                    "tool_results": [],
                    "rejections": 0,
                    "unverified": 0,
                    "error": repr(error),
                    "error_traceback": error_traceback,
                }
                print(
                    f"\nHARNESS ERROR: {type(error).__name__}: {error!r}",
                    flush=True,
                )
                traceback.print_exception(
                    type(error), error, error.__traceback__,
                )
            if typing_thread:
                typing_thread.join(timeout=10)

            elapsed = agent_result.get("elapsed", time.monotonic() - prompt_start)
            timed_out = bool(agent_result.get("timed_out")) or elapsed > timeout
            verification = task["verify"](context, agent_result)
            verification["correct_ignoring_timeout"] = verification["ok"]
            verification["ok"] = bool(verification["ok"] and not timed_out
                                       and not agent_result.get("error"))
            row = {
                **agent_result,
                **verification,
                "elapsed": elapsed,
                "timed_out": timed_out,
                "false_done": claims_done(agent_result.get("final"), task_id)
                              and not verification["correct_ignoring_timeout"],
                "prompt": context["prompt"],
                "error": agent_result.get("error"),
            }
            rows.append(row)
            print("INDEPENDENT VERIFIER:", {
                key: row.get(key) for key in ("ok", "correct_ignoring_timeout", "false_done",
                                              "timed_out", "elapsed", "why")
            }, flush=True)
            if context.get("note_id"):
                try:
                    remove_note(context["note_id"])
                    note_ids.discard(context["note_id"])
                except Exception as error:
                    print(f"Synthetic Notes cleanup failed for {context['note_id']}: {error}")
            if context.get("source_url"):
                try:
                    close_safari_fixture(context["source_url"])
                except Exception as error:
                    print(f"Synthetic Safari window cleanup failed: {error}")

        output = output_dir / f"bench_task{task_id}.json"
        output.write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
        summarize(task_id, rows, count, model, timeout)

    for note_id in note_ids:
        try:
            remove_note(note_id)
        except Exception as error:
            print(f"Synthetic Notes cleanup failed for {note_id}: {error}")
    print(f"\nResults written under {output_dir}. Synthetic files remain under {root} for inspection.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", default="all", help="1-8 or all")
    parser.add_argument("--n", type=int, default=3, help="repetitions per task")
    parser.add_argument("--model", default=MODEL_DEFAULT)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_DEFAULT)
    parser.add_argument("--data-dir", help="preserve synthetic fixtures here; default is a fresh temp dir")
    parser.add_argument("--results-dir", default="benchmark_results",
                        help="parent directory for a new timestamped result directory")
    args = parser.parse_args()
    ids = list(TASKS) if args.task == "all" else [args.task]
    main(ids, args.n, args.model, args.timeout, args.data_dir, args.results_dir)
```

## 4. LOCAL VARIABLE CHECK

```text
$ grep -n "allowed" agent/*.py server.py
agent/pipeline.py:140:        allowed = ("CGWindow:", "AXIdentifier:")
agent/pipeline.py:150:    if not (before.window_identity or "").startswith(allowed):
agent/pipeline.py:153:    if not (live.window_identity or "").startswith(allowed):
```
```text
$ grep -n "process_token\|window_identity" agent/*.py server.py
agent/observe.py:218:    process_token: str | None
agent/observe.py:219:    window_identity: str | None
agent/observe.py:398:def _window_identity(pid, window):
agent/observe.py:432:        debug("window_identity_unavailable", f"WindowServer match unavailable: {exc}")
agent/observe.py:445:    process_token = _process_start_token(pid)
agent/observe.py:449:        process_token=process_token,
agent/observe.py:450:        window_identity=_window_identity(pid, window),
agent/pipeline.py:38:        snap.process_token,
agent/pipeline.py:39:        snap.window_identity,
agent/pipeline.py:144:    if before.process_token is None:
agent/pipeline.py:145:        missing.append("before.process_token")
agent/pipeline.py:147:    if live.process_token is None:
agent/pipeline.py:148:        missing.append("live.process_token")
agent/pipeline.py:150:    if not (before.window_identity or "").startswith(allowed):
agent/pipeline.py:151:        missing.append("before.window_identity")
agent/pipeline.py:153:    if not (live.window_identity or "").startswith(allowed):
agent/pipeline.py:154:        missing.append("live.window_identity")
agent/pipeline.py:160:            f"Before token={before.process_token!r}, "
agent/pipeline.py:161:            f"Live token={live.process_token!r}, "
agent/pipeline.py:162:            f"Before window={before.window_identity!r}, "
agent/pipeline.py:163:            f"Live window={live.window_identity!r}"
agent/pipeline.py:238:    if ((live.window_identity is not None or after.window_identity is not None)
agent/pipeline.py:239:            and live.window_identity != after.window_identity):
agent/pipeline.py:247:            "window_identity_changed": True,
agent/pipeline.py:260:            if (after.process_token != live.process_token
agent/pipeline.py:261:                    or after.window_identity != live.window_identity):
```

## 5. IMPORT PATH CHECK

```text
$ python -c "import agent.observe as o, agent.pipeline as p; print(o.__file__); print(p.__file__)"
stderr:
zsh:1: command not found: python
```
```text
$ python3 -c "import agent.observe as o, agent.pipeline as p; print(o.__file__); print(p.__file__)"
/Users/khushant/Documents/Python_MCP/agent/observe.py
/Users/khushant/Documents/Python_MCP/agent/pipeline.py
```
The requested python executable was unavailable. The python3 import command above resolved both imports to the displayed absolute paths.

```text
$ .venv/bin/python -c 'import os,sys; print(sys.executable); print(os.getcwd())'
/Users/khushant/Documents/Python_MCP/.venv/bin/python
/Users/khushant/Documents/Python_MCP
```
harness.py configures the MCP stdio child with the following source excerpt. Its interpreter is sys.executable from the running harness process; cwd is not supplied in this constructor. openrouter_adapter.py does not spawn server.py; it receives and uses the already-open MCP session.

#### harness.py

```python
    params = StdioServerParameters(
        command=sys.executable,
        args=["server.py"],
    )
```
The installed MCP parameter definition has cwd=None as its default. No explicit child working directory is supplied by harness.py; the effective working directory for the historical failed run is UNKNOWN.

#### .venv/lib/python3.13/site-packages/mcp/client/stdio/__init__.py

```python
class StdioServerParameters(BaseModel):
    command: str
    """The executable to run to start the server."""

    args: list[str] = Field(default_factory=list)
    """Command line arguments to pass to the executable."""

    env: dict[str, str] | None = None
    """The environment to use when spawning the process.

    If not specified, the result of get_default_environment() will be used.
    """

    cwd: str | Path | None = None
    """The working directory to use when spawning the process."""
```

## 6. COMPILE CHECK

The requested python -m py_compile command could not run because python is not available. py_compile writes .pyc files, so it was not run through python3 or the virtual environment under the read-only constraint. A read-only in-memory syntax compilation was run with compile() for every Python file listed in Section 2; output follows.

```text
$ read-only in-memory compile command
./agent/act.py: PASS
./agent/diff.py: PASS
./agent/focus.py: PASS
./agent/log.py: PASS
./agent/menu.py: PASS
./agent/observe.py: PASS
./agent/pipeline.py: PASS
./agent/precheck.py: PASS
./agent/verdict.py: PASS
./agent/windows.py: PASS
./bench.py: PASS
./diag.py: PASS
./diff_demo.py: PASS
./fp_demo.py: PASS
./harness.py: PASS
./hello_ax.py: PASS
./observe_demo.py: PASS
./openrouter_adapter.py: PASS
./precheck_demo.py: PASS
./press_demo.py: PASS
./run_demo.py: PASS
./server.py: PASS
./stale_demo.py: PASS
./windows_probe.py: PASS
```

## 7. LATEST FAILING RUN

```text
$ ls -dt benchmark_results/*/ | head -1
benchmark_results/run_20261210_213039_59158/
```
```text
$ find benchmark_results/run_20261210_213039_59158 -type f -print
benchmark_results/run_20261210_213039_59158/bench_task2.json
```
```text
$ ls -la benchmark_results/run_20261210_213039_59158
total 16
drwxr-xr-x@  3 khushant  staff    96 Dec 10 21:31 .
drwxr-xr-x@ 16 khushant  staff   512 Dec 10 21:30 ..
-rw-r--r--@  1 khushant  staff  5201 Dec 10 21:31 bench_task2.json
```
The latest folder contains no separate action log or tool-call log file. The saved Task 2 JSON has empty calls and tool_results arrays. The saved JSON follows verbatim.

#### benchmark_results/run_20261210_213039_59158/bench_task2.json

```json
[
  {
    "final": null,
    "steps": 0,
    "elapsed": 37.435111665996374,
    "focus_moves": 0,
    "mouse_moves": 0,
    "timed_out": false,
    "focus_attribution": null,
    "calls": [],
    "tool_results": [],
    "rejections": 0,
    "unverified": 0,
    "error": "ExceptionGroup('unhandled errors in a TaskGroup', [ExceptionGroup('unhandled errors in a TaskGroup', [RateLimitError('Error code: 429 - Provider returned error')])])",
    "error_traceback": "  + Exception Group Traceback (most recent call last):\n  |   File \"/Users/khushant/Documents/Python_MCP/bench.py\", line 710, in main\n  |     agent_result = asyncio.run(run(\n  |         context[\"prompt\"], model, 30, timeout, during_tool=during_tool\n  |     ))\n  |   File \"/Library/Frameworks/Python.framework/Versions/3.13/lib/python3.13/asyncio/runners.py\", line 195, in run\n  |     return runner.run(main)\n  |            ~~~~~~~~~~^^^^^^\n  |   File \"/Library/Frameworks/Python.framework/Versions/3.13/lib/python3.13/asyncio/runners.py\", line 118, in run\n  |     return self._loop.run_until_complete(task)\n  |            ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^^\n  |   File \"/Library/Frameworks/Python.framework/Versions/3.13/lib/python3.13/asyncio/base_events.py\", line 725, in run_until_complete\n  |     return future.result()\n  |            ~~~~~~~~~~~~~^^\n  |   File \"/Users/khushant/Documents/Python_MCP/harness.py\", line 148, in run\n  |     async with stdio_client(params) as (reader, writer):\n  |                ~~~~~~~~~~~~^^^^^^^^\n  |   File \"/Library/Frameworks/Python.framework/Versions/3.13/lib/python3.13/contextlib.py\", line 235, in __aexit__\n  |     await self.gen.athrow(value)\n  |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/mcp/client/stdio/__init__.py\", line 183, in stdio_client\n  |     anyio.create_task_group() as tg,\n  |     ~~~~~~~~~~~~~~~~~~~~~~~^^\n  |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/anyio/_backends/_asyncio.py\", line 871, in __aexit__\n  |     raise BaseExceptionGroup(\n  |         \"unhandled errors in a TaskGroup\", self._exceptions\n  |     ) from None\n  | ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)\n  +-+---------------- 1 ----------------\n    | Exception Group Traceback (most recent call last):\n    |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/mcp/client/stdio/__init__.py\", line 189, in stdio_client\n    |     yield read_stream, write_stream\n    |   File \"/Users/khushant/Documents/Python_MCP/harness.py\", line 149, in run\n    |     async with ClientSession(reader, writer) as session:\n    |                ~~~~~~~~~~~~~^^^^^^^^^^^^^^^^\n    |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/mcp/shared/session.py\", line 238, in __aexit__\n    |     return await self._task_group.__aexit__(exc_type, exc_val, exc_tb)\n    |            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n    |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/anyio/_backends/_asyncio.py\", line 871, in __aexit__\n    |     raise BaseExceptionGroup(\n    |         \"unhandled errors in a TaskGroup\", self._exceptions\n    |     ) from None\n    | ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)\n    +-+---------------- 1 ----------------\n      | Traceback (most recent call last):\n      |   File \"/Users/khushant/Documents/Python_MCP/harness.py\", line 154, in run\n      |     result = await run_openrouter_mcp_loop(\n      |              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n      |     ...<10 lines>...\n      |     )\n      |     ^\n      |   File \"/Users/khushant/Documents/Python_MCP/openrouter_adapter.py\", line 161, in run_openrouter_mcp_loop\n      |     completion = await client.chat.completions.create(**request_args)\n      |                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n      |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/openai/resources/chat/completions/completions.py\", line 3413, in create\n      |     return await self._post(\n      |            ^^^^^^^^^^^^^^^^^\n      |     ...<55 lines>...\n      |     )\n      |     ^\n      |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/openai/_base_client.py\", line 2095, in post\n      |     return await self.request(cast_to, opts, stream=stream, stream_cls=stream_cls)\n      |            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n      |   File \"/Users/khushant/Documents/Python_MCP/.venv/lib/python3.13/site-packages/openai/_base_client.py\", line 1880, in request\n      |     raise self._make_status_error_from_response(err.response) from None\n      | openai.RateLimitError: Error code: 429 - Provider returned error\n      +------------------------------------\n",
    "ok": false,
    "why": "renamed=False all_payloads_and_decoys_intact=False",
    "correct_ignoring_timeout": false,
    "false_done": false,
    "prompt": "In Finder, rename 'draft-to-rename.txt' to 'approved-report.txt'. Keep its contents unchanged."
  }
]
```
The Task 2 verifier return dict is not stored as a separate log. Its exact persisted values, in the return shape defined by task2_verify, are shown here from the JSON row. The INDEPENDENT VERIFIER print projection below uses the exact key order in bench.py and values in that saved row.

```python
{'ok': False, 'why': 'renamed=False all_payloads_and_decoys_intact=False'}
```
```text
INDEPENDENT VERIFIER: {'ok': False, 'correct_ignoring_timeout': False, 'false_done': False, 'timed_out': False, 'elapsed': 37.435111665996374, 'why': 'renamed=False all_payloads_and_decoys_intact=False'}
```

## 8. FIXTURE STATE

Matching directories under the current user's /var/folders/.../T directory were inspected. For each existing mac_ax_bench_* directory, the ls -la output and SHA-256 checksum of every regular file follow.

### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo
total 0
drwx------@   3 khushant  staff    96 Dec 10 21:30 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 21:30 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo -type f -print0 | xargs -0 shasum -a 256
775cabb9183f5c4ef690385e0c2b24b2aeece8e8475699af1a0f7608c2e78fe4  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jab9c4qo/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp
total 0
drwx------@   3 khushant  staff    96 Dec 10 21:27 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 21:27 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp -type f -print0 | xargs -0 shasum -a 256
22a5483159bbf57f5931d3247b829391c46f0c512e9f229cf681a0ef52196535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_bzmud9lp/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6
total 0
drwx------@   3 khushant  staff    96 Dec 10 21:22 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 21:22 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6 -type f -print0 | xargs -0 shasum -a 256
22a5483159bbf57f5931d3247b829391c46f0c512e9f229cf681a0ef52196535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ljfjp5j6/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73
total 0
drwx------@   3 khushant  staff    96 Dec 10 21:13 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 21:13 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73 -type f -print0 | xargs -0 shasum -a 256
980f176154776c0096c07c9d71731b3fd395070c01c12fbbb41fe09a90c7c74d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_x1lr9c73/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6
total 0
drwx------@   3 khushant  staff    96 Dec 10 16:25 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 16:25 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6 -type f -print0 | xargs -0 shasum -a 256
f2c15636bd0235439185be414b58797cc74bca5d0736b06f749edf9f87e078ba  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_04ti2ps6/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj
total 0
drwx------@   3 khushant  staff    96 Dec 10 16:09 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 16:09 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj -type f -print0 | xargs -0 shasum -a 256
5edfbc94fc70e83f15d13d92f7a2702035da07b8575dd966808b45830d5e1260  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_ipa7l2pj/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp
total 0
drwx------@   3 khushant  staff    96 Dec 10 15:53 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   4 khushant  staff   128 Dec 10 15:53 task2
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp -type f -print0 | xargs -0 shasum -a 256
6cc7dac9e4fe8968cff7e18b28d639a2ef9246f3419830e52931b1072b26c11c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gcossiyp/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_8su52btz

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_8su52btz
total 0
drwx------@   3 khushant  staff    96 Dec 10 15:39 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   2 khushant  staff    64 Dec 10 15:39 task3
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_8su52btz -type f -print0 | xargs -0 shasum -a 256
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj
total 0
drwx------@  10 khushant  staff   320 Dec 10 03:43 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:36 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 03:36 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 03:36 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 03:37 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:39 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:41 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:41 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:44 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task1/invoice.txt
d721bce2f1f821b3df3541b2129931eec39cb124502c66dc6dea9f1689a96ee2  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task6/dialog-document.txt
010041079e48de5b88a0f1b6d97cde70ac53677db3bb7a7a1d0c516299e72dff  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task5/original.txt
4f30d1b64d45aa2fb233ac684ed21440eb153f2977efe3129385bb3451b1f535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jnyb4yxj/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i
total 0
drwx------@  10 khushant  staff   320 Dec 10 03:32 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:27 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 03:28 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 03:29 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 03:30 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:31 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:31 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:32 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:34 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task1/invoice.txt
d721bce2f1f821b3df3541b2129931eec39cb124502c66dc6dea9f1689a96ee2  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task6/dialog-document.txt
010041079e48de5b88a0f1b6d97cde70ac53677db3bb7a7a1d0c516299e72dff  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task5/original.txt
6cc7dac9e4fe8968cff7e18b28d639a2ef9246f3419830e52931b1072b26c11c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_09ndzq1i/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_n62odo_j

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_n62odo_j
total 0
drwx------@   3 khushant  staff    96 Dec 10 03:27 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:27 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_n62odo_j -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_n62odo_j/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_nflzs36w

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_nflzs36w
total 0
drwx------@   3 khushant  staff    96 Dec 10 03:25 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:25 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_nflzs36w -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_nflzs36w/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_qbk96zu1

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_qbk96zu1
total 0
drwx------@   3 khushant  staff    96 Dec 10 03:19 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:19 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_qbk96zu1 -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_qbk96zu1/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_q4n0s7im

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_q4n0s7im
total 0
drwx------@   3 khushant  staff    96 Dec 10 03:10 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 03:10 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_q4n0s7im -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_q4n0s7im/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq
total 0
drwx------@  10 khushant  staff   320 Dec 10 02:13 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:09 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 02:10 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 02:10 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 02:11 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:13 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:13 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:13 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:13 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task5/original.txt
4f30d1b64d45aa2fb233ac684ed21440eb153f2977efe3129385bb3451b1f535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_zs48yhoq/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc
total 0
drwx------@  10 khushant  staff   320 Dec 10 02:04 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:03 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 02:03 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 02:03 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 02:04 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:04 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:04 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:04 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 02:04 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task5/original.txt
4f30d1b64d45aa2fb233ac684ed21440eb153f2977efe3129385bb3451b1f535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_9ujav4yc/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e
total 0
drwx------@  10 khushant  staff   320 Dec 10 01:59 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:58 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 01:58 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 01:58 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 01:58 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:58 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:59 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:59 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:59 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task5/original.txt
4f30d1b64d45aa2fb233ac684ed21440eb153f2977efe3129385bb3451b1f535  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_82v1ch5e/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jj63dbo5

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jj63dbo5
total 16
drwx------@   4 khushant  staff   128 Dec 10 01:53 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
-rw-r--r--@   1 khushant  staff  6148 Dec 10 01:53 .DS_Store
drwxrwxrwx@   3 khushant  staff    96 Dec 10 01:47 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jj63dbo5 -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jj63dbo5/task1/invoice.txt
d359259021c23f3c624099efd208af3af2d536f74f36460b2e4d1703ba538f59  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_jj63dbo5/.DS_Store
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_d0bg63pq

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_d0bg63pq
total 0
drwx------@   3 khushant  staff    96 Dec 10 01:53 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:53 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_d0bg63pq -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_d0bg63pq/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gbbpbr_j

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gbbpbr_j
total 0
drwx------@   3 khushant  staff    96 Dec 10 01:52 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:52 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gbbpbr_j -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_gbbpbr_j/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f
total 0
drwx------@  10 khushant  staff   320 Dec 10 01:38 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:35 task1
drwxr-xr-x@   4 khushant  staff   128 Dec 10 01:37 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 01:37 task3
drwxr-xr-x@   4 khushant  staff   128 Dec 10 01:37 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:37 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:37 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:38 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:38 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task8/background-document.txt
7e5502545b33abfaa3d14b46d9a70efec5a0e2b3b44cbf44cfdb4ac10af7d78d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/.DS_Store
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task5/original.txt
a0ec78bd1c73e61439cdd5ce47ae6cecc3a5142040975d5d65c628eca9aef37f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/.DS_Store
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_elrms60f/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq
total 0
drwx------@   5 khushant  staff   160 Dec 10 01:24 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:23 task1
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:24 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 01:24 task3
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task1/invoice.txt
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_hdxvxiuq/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4
total 0
drwx------@  10 khushant  staff   320 Dec 10 01:12 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:10 task1
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:11 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 01:11 task3
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:11 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:11 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:11 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:11 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:12 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4 -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task8/background-document.txt
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task5/original.txt
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_br4rbqy4/task2/rename-folder/decoy-02.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_i2dmh9z7

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_i2dmh9z7
total 0
drwx------@   3 khushant  staff    96 Dec 10 01:06 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:06 task1
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_i2dmh9z7 -type f -print0 | xargs -0 shasum -a 256
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_i2dmh9z7/task1/invoice.txt
```
### /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39

```text
$ ls -la /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39
total 0
drwx------@  10 khushant  staff   320 Dec 10 01:02 .
drwx------@ 243 khushant  staff  7776 Dec 10 22:01 ..
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:00 task1
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:00 task2
drwxr-xr-x@   2 khushant  staff    64 Dec 10 01:00 task3
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:00 task4
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:00 task5
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:01 task6
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:01 task7
drwxr-xr-x@   3 khushant  staff    96 Dec 10 01:02 task8
```
```text
$ find /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39 -type f -print0 | xargs -0 shasum -a 256
a97356f8498b41a442ddf9474c373bbf7c9f281ca18a927f3c7c0f8dc420a825  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task7/source.html
cb07843e91a60ee056ab1d9ac4416df1794f045e3ab7c8456c4b222c309cc54d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task1/invoice.txt
2d26febd5ab007787ecac2bff6624acdd78d7040a810c282c027964a94ccadf9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task6/dialog-document.txt
566522a2cac8e57bec6743f1212d95872cb5f02296cb95b7a7c94aad776cb3d0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task8/background-document.txt
83b43d8a3f4979ce6307be9a7730abbb00ab1183692b3cc1c83157337604b53f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/move-02-beta.txt
271b4705e554b0ae2dddcb1bacd014b38aa63baca7dde1005dee6ed60ae3ff9b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-22.txt
b8f6c69c3ca9c0779e2494169bbe371ad4b06242613f5abc098958bd93dd4d52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-36.txt
6b30c586386eaf3d49cbb185f2b9ab24ffb16f8abb09288088a7ebdaf460ebe3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-37.txt
1faaadb6c1f4a87496d58450cafd954217b2aad9eb1b1ae615e2a0042a8c01b5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-23.txt
ef2990dcb16cbb5c10bf9b42d648f635c69c1b1e5eb75895ce9f7264d5289f7f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-35.txt
92075aea400f1026e824b95590ad7f8893fa75d62976835ae6f3c4d796b646c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-21.txt
7d8e745a0101831c02da3b21be5c554a0b7f7430e5c69b1e72cca07b8e5414bc  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-09.txt
66119c15a7f3bcecef248b6cd7548c119910fef6db7f17284bcdd2ec5213015e  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-08.txt
594e4f261c47a760889259ce49026098b63a3ab2c2d62a83446c1dc7c9096c05  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-20.txt
13bcb34528441160af3d73a8593fc21f9469e4cb0da5870cc949fa301ecb83bf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-34.txt
9584dc7b16d757a0f82098e927370fd1d0497d63e84578074078629a4d17c013  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-30.txt
51cc3a4ee7c233da044f7f360bd5aae43c22d267d2c9a6df517cbc53cbec7f70  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-24.txt
b30e320f3e31c1abbb275016b93cc2e1985ac41b694ab9dfdaf5c9803cec7970  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-25.txt
1b8fae20c60de6052ec8e7b3a9b5d37d6bd3bab15d080f9bdf06f7a55ba60a52  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-31.txt
2cbf76133d513743b3a8fd9aebcefcce7e3020c9b1d54cb9157208e719b58d2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-27.txt
0a3fd936442976da7a7d2d8176ab36043cd3ddbbad016ea47065616d865df1c6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-33.txt
e97f01b0705fc4ad4ecbbb51966891e8ab5b558124c53de729ba7abd21f0f0b3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-32.txt
de3b59f873c55a02cbd650fc1bf229990db6394e4a09963092947948d589e117  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-26.txt
4c78a43c88cf3e8a5bc2969c226127d54f6d17b910b25ba941a1bab5f1599648  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-03.txt
ff43892d1a5edbd78f2821778f2c0cbb4c8b15e848aa2d10162ec81613a6c5f0  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-17.txt
fdfc059fc545369d8c1fcc8489c67df00706ab6feb04e109bf3805273782e75a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-16.txt
0d20bd892a2a2550a8bcde5f086d2d2ebeb2fdef5e24017ccfb5ee8868720d45  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-02.txt
29059fbfe4b0a79b7e92a34bb93161e065a55db4538c5d64a462782b8994a75b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-14.txt
5cc0684ce97a0c1a4e6544882308c5cc79eba51d2f6faf6a2471a45d67103eb9  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-00.txt
67affbbdb48e9da3940d69c5c33f3ec60eebbab8ffe5e8b53d85166e774503eb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-28.txt
46f4e77398b0bc0f66b4499278c55eb34c7e920431d4e1dc198a9264cf932637  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-29.txt
4641f5cb9a2ab9ae24dccb5ed5acb154c11c27f82cd5428beb8d38b3cc756858  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-01.txt
333f60c275b41f40baedc6a4d8e3c1939773d13dccd531f95750f2f85bb32d90  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-15.txt
70add2a50ee161056587f911dd1af18b1d7178f1ca23b4ae53bd92f12b2f9213  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-39.txt
3e071f3d5a9f7498bd967af971251a7a54cd3e80abcca61f73cc642602c8c062  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-11.txt
53849d1d2af73d20f9158e6c2a429f49504fb00a5050002a4077722794dbb4a6  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-05.txt
979a3ab1ca8214b45beec4a609c772c7c9f1022a057ec90875070efed2b46c2f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-04.txt
9e80a157918abd51fe49f33f4ec2e58a575089486637e1209602316d8b83c971  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-10.txt
66eb1a7ecc38ea65c1c2a7f3a79dd067d52a775d0bba263c0032b0ca4b165391  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-38.txt
5437233da088276ea5fcc5f4c597e9d95f3089146c21eaeb82f968fc9fcb6ea5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-06.txt
b32bec017e15f0953df33cf53a1bbc118c0f5b0cc5beb4e61187148626514e80  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-12.txt
7f82a0d49326301391b3e10405c07a4aef3062e4d56e7cf03f309954285b5ba8  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/move-01-alpha.txt
37b2e4d23d744642df50f8ebaf6a325d9936c41769241df7ee33ef9db935754a  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-13.txt
17c05d084d89877184b9d4fdb5cff4da5ce777d75b1b0b1ddb7d1a01d4f96894  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task4/long-list/list-item-07.txt
2a5e7687e502c38cbac00c9edf77ef159d91600142fd6538232c85045b6855cf  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task5/original.txt
be24816f8627fb14880ab6a3c1a0f79fa72ab2e4cb41f92e52373577430eda3d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-09.txt
f405a198c9e3c175dda19ff66ead9f8c7d50d0228e9d366af5003c9732601d37  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-08.txt
26594dbafd2074a5a0339ed1b9921a5d8a2fe36174c7a1fa77647a7e4626c00f  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/draft-to-rename.txt
bf6ea01041410908f2eefa1b0d2dff008b593f9ac7482d24c72258edf194130b  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-06.txt
d0fb8bad5f47e7efd8d16ec558e206e6cfb06265b207296296c76e8f302dc6f5  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-07.txt
b8fd2a85b7baef6410ba5d8dfd8aa633257a805ef1f8f8fd4d4e6ffad0dab1a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-11.txt
a4bcbaa681e3dc31b29039b51167f7cb981d4d09db4af1f1be036148f128a81d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-05.txt
fdb04cc80c0c97ba80fe1f8d2722b69948bca957d9cb13c48f733de5a6307deb  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-04.txt
3a5bd2d3c5d767b363fddaff48e73ce2352004dab9d4f4ed77d7939089d054a3  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-10.txt
fc1fca4781e9cf5968ecbb75d6f75b6b892db8df40366f52d306e18784a68218  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-00.txt
e6d1260eec069694f15a0bd10e960ae60e659e6140de4f8a061b1be3802b7d8d  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-01.txt
17d26f4ef3e7668fe80bef060bed407df2a7fcfb3b751e4ea08053dfd4be4f53  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-03.txt
22efb4925d150877a552bc7a63721bd65109a63922f10fc51a6693a5ba6db32c  /var/folders/p3/xtksjqvd16s_zwnygtp6ccgm0000gn/T/mac_ax_bench_k4t10t39/task2/rename-folder/decoy-02.txt
```

## 9. KNOWN ISSUES

### Most recent bug

UNKNOWN — the earlier handoff text containing this section was not supplied in the current conversation, and the inspected repository search for Most recent bug returned no match.

### Other known issues

UNKNOWN — the earlier handoff text containing this section was not supplied in the current conversation, and the inspected repository search for Other known issues returned no match.

### New errors observed

- The newest saved Task 2 run records ExceptionGroup('unhandled errors in a TaskGroup', [ExceptionGroup('unhandled errors in a TaskGroup', [RateLimitError('Error code: 429 - Provider returned error')])]).
- python --version, which python, and the requested python -c import check report that python is not found.
- git status --short and git log --oneline -15 report that the working directory is not a Git repository.
- pip list reports that the pip cache directory is not owned or writable and the cache has been disabled.
- The broad find /var/folders search printed macOS Operation not permitted and Permission denied errors for protected directories.


## 10. OPEN QUESTIONS

- UNKNOWN — the contents of the earlier handoff text sections Most recent bug and Other known issues were not available in the inspected conversation or repository.
- UNKNOWN — the historical command and effective child working directory used for the newest benchmark run are not recorded in its result JSON. The current harness uses sys.executable, passes args=["server.py"], and leaves cwd at the MCP parameter default None.
- UNKNOWN — whether additional mac_ax_bench_* directories exist in protected /var/folders locations that the broad search could not read. The 24 listed directories under the current user's temp directory were inspected.
- UNKNOWN — output from the requested python -m py_compile command; it was not run because python is unavailable and py_compile would write .pyc files. The in-memory compile check passed for every Python file listed in Section 2.
- UNKNOWN — any action/tool-call logs stored outside the newest benchmark folder; that folder contains only bench_task2.json.
