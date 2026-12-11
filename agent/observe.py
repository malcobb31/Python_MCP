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
    kAXSelectedAttribute,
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


def read_soft(element, name, snap, node_id=None):
    """Like read_attr, but a generic per-attribute failure becomes UNREADABLE
    (and is counted) instead of aborting the whole snapshot.

    node_id is diagnostic context only; it never affects element identity or action
    authorization.
    """
    try:
        return read_attr(element, name)
    except AXFailure as exc:
        snap.read_errors += 1
        debug("attr_unreadable", str(exc), attr=name, node_id=node_id)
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
    selected: bool | None = None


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
        role=str(read_soft(element, kAXRoleAttribute, snap, node_id) or "?"),
        title=_short(read_soft(element, kAXTitleAttribute, snap, node_id)),
        desc=_short(read_soft(element, kAXDescriptionAttribute, snap, node_id)),
        value=_short(read_soft(element, kAXValueAttribute, snap, node_id)),
        enabled=_as_bool(read_soft(element, kAXEnabledAttribute, snap, node_id)),
        focused=_as_bool(read_soft(element, kAXFocusedAttribute, snap, node_id)),
        parent=parent_id,
        # AXIdentifier is optional metadata: failures here must not make an otherwise
        # readable snapshot partial or prevent observation of this element.
        identifier=_short(_try_read_attr(element, kAXIdentifierAttribute)),
        selected=_as_bool(read_soft(element, kAXSelectedAttribute, snap, node_id)),
    )
    snap.nodes.append(node)
    snap.handles[node_id] = element

    children = read_soft(element, kAXChildrenAttribute, snap, node_id)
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
        if node.selected is True:
            parts.append("(selected)")
        lines.append(" ".join(parts))
    return "\n".join(lines)
