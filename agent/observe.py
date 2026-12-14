import hashlib
import itertools
import re
from dataclasses import dataclass, field
import subprocess
from AppKit import NSRunningApplication
from CoreFoundation import CFEqual

from ApplicationServices import (
    AXUIElementRef,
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


def read_attr(element, name, *, statuses=None):
    """Value, or None if the attribute is legitimately absent.

    Raises ElementGone / AXUnavailable / AXFailure for real failures.
    """
    err, value = AXUIElementCopyAttributeValue(element, name, None)
    if statuses is not None:
        statuses[str(name)] = int(err)
    if err == kAXErrorSuccess:
        return value
    if err in (kAXErrorNoValue, kAXErrorAttributeUnsupported):
        return None
    if err == kAXErrorInvalidUIElement:
        raise ElementGone(f"element gone while reading {name}")
    if err == kAXErrorFailure:
        raise AXFailure(f"AX failure ({err}) while reading {name}")
    raise AXUnavailable(f"AX error {err} while reading {name}")


def _try_read_attr(element, name, *, statuses=None):
    try:
        return read_attr(element, name, statuses=statuses)
    except (ElementGone, AXUnavailable, AXFailure):
        return None


def same_ax_element(left, right):
    """Compare native AX identity without comparing wrapper addresses."""
    if left is None or right is None:
        return False
    try:
        return left is right or bool(CFEqual(left, right))
    except Exception:
        return False


def read_soft(element, name, snap, index=-1):
    """Like read_attr, but a generic per-attribute failure becomes UNREADABLE
    (and is counted) instead of aborting the whole snapshot.
    """
    try:
        return read_attr(element, name)
    except AXFailure as exc:
        snap.read_errors += 1
        snap.unreadable_fields.setdefault(index, set()).add(str(name))
        debug("attr_unreadable", str(exc), attr=name, snapshot=snap.version, node_index=index)
        return UNREADABLE


def _digest(text):
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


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


def ax_geometry(element, *, evidence=None):
    """Return (x, y, width, height) from AXPosition/AXSize, or None."""
    statuses = {} if evidence is not None else None
    position_ref = _try_read_attr(element, kAXPositionAttribute, statuses=statuses)
    size_ref = _try_read_attr(element, kAXSizeAttribute, statuses=statuses)
    if evidence is not None:
        evidence.update(statuses=statuses, position=_short(position_ref), size=_short(size_ref))
    if position_ref is None or size_ref is None:
        return None

    position = _ax_value_components(position_ref, "point")
    size = _ax_value_components(size_ref, "size")
    if position is None or size is None:
        return None
    return position[0], position[1], size[0], size[1]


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
    outside_window: bool = False
    # For a list showing only part of its rows: (first, last, total, selected rows out of view), from 1.
    rows: tuple | None = None
    value_element: object | None = field(default=None, repr=False, compare=False)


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
    unreadable_fields: dict[int, set[str]] = field(default_factory=dict)
    # Keep logs and model output bounded without equating fields that share a prefix.
    text_digests: dict[tuple[int, str], str] = field(default_factory=dict, repr=False)


_LIST_ROLES = {"AXOutline", "AXTable"}


def _rows_in_view(element, role, children):
    """(children without the rows scrolled out of view, Node.rows), or (children, None) when not a partial list.

    A long list would use up the whole node limit, and rows past it would never be shown. Anything
    unexpected leaves the list complete, so no row is ever dropped without being counted in Node.rows.
    """
    if role not in _LIST_ROLES:
        return children, None
    rows = _try_read_attr(element, "AXRows")
    visible = _try_read_attr(element, "AXVisibleRows")
    if not rows or not visible or len(visible) >= len(rows):
        return children, None
    first = next((i for i, row in enumerate(rows) if same_ax_element(row, visible[0])), None)
    if first is None:
        return children, None
    last = first + len(visible) - 1
    if last >= len(rows) or not all(same_ax_element(a, b) for a, b in zip(rows[first:], visible)):
        return children, None
    kept, seen = [], 0
    for child in children:
        if seen < len(rows) and same_ax_element(child, rows[seen]):
            if first <= seen <= last:
                kept.append(child)
            seen += 1
        else:
            kept.append(child)
    if seen != len(rows):
        return children, None
    selected = _try_read_attr(element, "AXSelectedRows") or ()
    hidden_selected = sum(1 for row in selected if not any(same_ax_element(row, shown) for shown in visible))
    return kept, (first + 1, last + 1, len(rows), hidden_selected)


def _walk(element, depth, snap, counter, parent_id=None):
    if counter[0] >= MAX_NODES or depth > MAX_DEPTH:
        snap.truncated = True
        return

    index = counter[0]
    node_id = f"s{snap.version}:{index}"
    counter[0] += 1

    def read(name):
        value = read_soft(element, name, snap, index)
        if isinstance(value, str) and len(value) > MAX_VALUE_CHARS:
            snap.text_digests[index, str(name)] = _digest(value)
        return value

    role = str(read(kAXRoleAttribute) or "?")
    raw_value = read(kAXValueAttribute)
    value_element = raw_value if isinstance(raw_value, AXUIElementRef) else None
    if value_element is not None:
        # Correlate wrapper-string churn in the original comparator without
        # putting an address or live handle in the model-visible tree.
        previous_format = _short(value_element).encode("utf-8", errors="surrogatepass")
        debug("ax_value_reference", "AXValue refers to another element", snapshot=snap.version,
              node_index=index, role=role, display_digest=hashlib.sha256(previous_format).hexdigest()[:16])
    node = Node(
        id=node_id,
        depth=depth,
        role=role,
        title=_short(read(kAXTitleAttribute)),
        desc=_short(read(kAXDescriptionAttribute)),
        value="<AXUIElement>" if value_element is not None else _short(raw_value),
        value_element=value_element,
        enabled=_as_bool(read(kAXEnabledAttribute)),
        focused=_as_bool(read(kAXFocusedAttribute)),
        parent=parent_id,
        identifier=_short(read(kAXIdentifierAttribute)),
        selected=_as_bool(read(kAXSelectedAttribute)),
    )
    snap.nodes.append(node)
    snap.handles[node_id] = element

    children = read(kAXChildrenAttribute)
    if children is UNREADABLE or not children:
        return
    children, node.rows = _rows_in_view(element, role, children)
    for child in children:
        _walk(child, depth + 1, snap, counter, node_id)


def is_observed_text(snap, node, text):
    """True when `text` is exactly the value this node had in the snapshot, also past the shortened part."""
    index = int(node.id.rsplit(":", 1)[1])
    digest = snap.text_digests.get((index, str(kAXValueAttribute)))
    return _short(text) == node.value and (_digest(text) if len(text) > MAX_VALUE_CHARS else None) == digest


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


def _window_candidates(ax_app, evidence=None):
    """Return candidates from all AX window entry points, independently."""
    candidates = []
    status, value = AXUIElementCopyAttributeValue(ax_app, kAXWindowsAttribute, None)
    windows = value if status == kAXErrorSuccess and value is not None else ()
    debug("ax_windows", "Read AXWindows", status=int(status),
          count=len(windows) if status == kAXErrorSuccess else None, returned_null=value is None)
    statuses = {} if evidence is None else evidence.setdefault("source_statuses", {})
    statuses[str(kAXWindowsAttribute)] = int(status)
    if evidence is not None:
        evidence["enumerated_count"] = len(windows)
    candidates.extend((window, "windows") for window in windows)
    for attribute, source in (
        (kAXMainWindowAttribute, "main"),
        (kAXFocusedWindowAttribute, "focused"),
    ):
        window = _try_read_attr(ax_app, attribute, statuses=statuses)
        if window is not None:
            candidates.append((window, source))
    return candidates


def _pick_window(ax_app, title=None, candidates=None, *, evidence=None):
    """Select the requested AXWindow and retain the evidence from these exact reads."""
    if candidates is None:
        candidates = _window_candidates(ax_app, evidence)
    real_windows = []
    details = []
    if evidence is not None:
        evidence["candidates"] = details
        evidence["candidate_count"] = len(candidates)
    for index, (window, source) in enumerate(candidates):
        statuses = {}
        role = _try_read_attr(window, kAXRoleAttribute, statuses=statuses)
        detail = {"source": source, "index": index, "role": _short(role),
                  "bridge_type": type(window).__name__, "statuses": statuses}
        if evidence is not None and len(details) < 12:
            details.append(detail)
        if role != "AXWindow":
            detail["result"] = "role_unavailable_or_not_window"
            continue
        duplicate = next((previous for seen, _, previous in real_windows
                          if same_ax_element(window, seen)), None)
        if duplicate is not None:
            detail.update(result="duplicate", duplicate_of=duplicate["index"])
            continue
        detail["result"] = "distinct_window"
        real_windows.append((window, source, detail))

    if title is not None:
        matches = []
        for window, source, detail in real_windows:
            candidate_title = _try_read_attr(window, kAXTitleAttribute, statuses=detail["statuses"])
            detail["title_match"] = candidate_title == title
            if detail["title_match"]:
                matches.append((window, source, detail))
        if len(matches) > 1:
            raise NoWindow(f"multiple distinct AX windows match title {title!r}")
        real_windows = matches
    if not real_windows:
        return None, None
    window, source, detail = real_windows[0]
    if evidence is not None:
        evidence.update(source=source, selected_index=detail["index"])
    return window, source


def _window_identity(pid, window, candidates=None, *, selected_source=None,
                     require_unique_title=False, evidence=None):
    """Resolve the identity and record which corroboration checks actually ran."""
    if evidence is None:
        evidence = {}
    statuses = evidence.setdefault("selected_statuses", {})
    title = _try_read_attr(window, kAXTitleAttribute, statuses=statuses)
    ax_bounds = {}
    geometry = ax_geometry(window, evidence=ax_bounds)
    ax_bounds["decoded"] = geometry
    quartz = {}
    evidence.update(ax_geometry=ax_bounds, selected_title=_short(title), quartz=quartz)
    try:
        from agent.windows import exact_window_id, match_window_server
        matched = match_window_server(pid, title=title, geometry=geometry,
                                      require_unique_title=require_unique_title, evidence=quartz)
        # The element's own id beats a match by title and bounds, which can be ambiguous.
        exact, problem = exact_window_id(pid, window)
        if exact is not None:
            evidence["outcome"] = "exact_window_id"
            return f"CGWindow:{exact}"
        evidence["exact_window_id_problem"] = problem
        if matched is not None and matched.get("id") is not None:
            evidence["outcome"] = "cg_verified"
            return f"CGWindow:{matched['id']}"
    except NoWindow:
        evidence["outcome"] = "ambiguous_window"
        raise
    except Exception as exc:
        quartz["exception"] = f"{type(exc).__name__}: {exc}"[:240]
        debug("window_identity_unavailable", f"WindowServer match unavailable: {exc}")

    if candidates is None:
        candidates = _window_candidates(AXUIElementCreateApplication(pid), evidence)
    enumerated = [w for w, source in candidates if source == "windows"]
    evidence["enumerated_count"] = len(enumerated)
    if not enumerated:
        # Some apps expose their window through AXMainWindow and
        # AXFocusedWindow but leave AXWindows empty. In that case, accept the
        # identifier only when the selected AXMainWindow is the same native
        # element as every focused-window reference. The app-designated main
        # window and its matching focused-window reference corroborate this
        # target across AX entry points.
        main_windows = [w for w, source in candidates if source == "main"]
        focused_windows = [w for w, source in candidates if source == "focused"]
        main_focus_match = (
            selected_source == "main"
            and any(same_ax_element(w, window) for w in main_windows)
            and bool(focused_windows)
            and all(same_ax_element(w, window) for w in focused_windows)
        )
        if not main_focus_match:
            evidence["outcome"] = "fallback_not_corroborated"
            return None
        try:
            identifier = read_attr(window, kAXIdentifierAttribute, statuses=statuses)
            if identifier:
                evidence["outcome"] = "ax_identifier_verified_by_main_focus"
                return f"AXIdentifier:{identifier}"
            evidence["outcome"] = "ax_identifier_missing"
        except (ElementGone, AXFailure, AXUnavailable) as exc:
            evidence.update(outcome="ax_identifier_read_error", failure=str(exc))
        return None
    # A main/focused fallback cannot certify that its own AXIdentifier is unique.
    for index, (candidate, source) in enumerate(candidates):
        if not any(same_ax_element(candidate, w) for w in enumerated):
            evidence.update(outcome="fallback_not_enumerated", uncovered_index=index,
                            uncovered_source=source)
            return None
    try:
        identifier = read_attr(window, kAXIdentifierAttribute, statuses=statuses)
        if not identifier:
            evidence["outcome"] = "ax_identifier_missing"
            return None
        matches = [w for w in enumerated if read_attr(w, kAXIdentifierAttribute) == identifier]
        evidence["identifier_match_count"] = len(matches)
        if matches and all(same_ax_element(w, window) for w in matches):
            evidence["outcome"] = "ax_identifier_verified"
            return f"AXIdentifier:{identifier}"
        evidence["outcome"] = "ax_identifier_not_unique_or_not_selected"
    except (ElementGone, AXFailure, AXUnavailable) as exc:
        evidence.update(outcome="ax_identifier_read_error", failure=str(exc))
    return None


_EDITOR_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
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
    evidence = {"pid": pid, "requested_title": title}
    candidates = _window_candidates(ax_app, evidence)
    try:
        window, source = _pick_window(ax_app, title, candidates, evidence=evidence)
    except NoWindow:
        debug("window_candidates", "Requested window is ambiguous", **evidence)
        raise
    if window is None:
        debug("window_candidates", "No candidate matched the requested window", **evidence)
        raise NoWindow(f"pid {pid} has no matching AXWindow (AXWindows, AXMainWindow, AXFocusedWindow checked)")
    process_token = _process_start_token(pid)
    try:
        identity = _window_identity(
            pid,
            window,
            candidates,
            selected_source=source,
            require_unique_title=title is not None,
            evidence=evidence,
        )
    except NoWindow:
        debug("window_identity_evidence", "Window identity is ambiguous", **evidence)
        raise
    snap = Snapshot(
        version=next(_versions),
        pid=pid,
        process_token=process_token,
        window_identity=identity,
        window_title=None,
        window_source=source,
    )
    title_value = read_soft(window, kAXTitleAttribute, snap)
    snap.window_title = str(title_value) if title_value is not None else None
    if source != "windows":
        debug("window_fallback", "Selected a fallback AXWindow", pid=pid, source=source,
              requested_title=title, observed_title=snap.window_title, identity=snap.window_identity)
    counter = [0]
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
    if snap.window_identity is None:
        flags += ", window identity unavailable (actions blocked)"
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
        if node.rows:
            first, last, total, hidden_selected = node.rows
            parts.append(f"(rows {first}-{last} of {total} in view; use scroll to see the others)")
            if hidden_selected:
                parts.append(f"(WARNING: {hidden_selected} selected row(s) out of view)")
        if node.outside_window:
            parts.append("(outside window: the app's focused text editor)")
        lines.append(" ".join(parts))
    return "\n".join(lines)
