import ctypes

import objc
from Quartz import (
    CGWindowListCopyWindowInfo,
    kCGWindowListOptionAll,
    kCGNullWindowID,
)
from ApplicationServices import AXUIElementCreateApplication, AXUIElementRef

from agent.focus import APP_SERVICES
from agent.observe import (
    _pick_window,
    NoWindow,
    read_attr,
    ElementGone,
    AXUnavailable,
    AXFailure,
)


def server_windows(pid, *, evidence=None):
    """Return WindowServer window metadata for one process."""
    out = []
    try:
        info = CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID)
    except Exception as exc:
        if evidence is not None:
            evidence.update(lookup="error", outcome="lookup_error", error_type=type(exc).__name__)
        raise
    if evidence is not None:
        evidence["lookup"] = "null" if info is None else ("nonempty" if info else "empty")
    for window in info or ():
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
    if evidence is not None:
        evidence["pid_window_count"] = len(out)
    return out


def exact_window_id(pid, window):
    """(WindowServer id, None) for exactly this AX window, or (None, problem).

    TextEdit leaves invisible windows with identical bounds behind, and an open sheet adds more, so
    matching by bounds is often ambiguous. The PRIVATE _AXUIElementGetWindow maps the element itself.
    """
    if not isinstance(window, AXUIElementRef):
        return None, "not an accessibility element"
    try:
        get_window = ctypes.CDLL(APP_SERVICES)._AXUIElementGetWindow
    except (OSError, AttributeError) as exc:
        return None, f"the private window id API is unavailable: {exc}"
    get_window.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    get_window.restype = ctypes.c_int32
    number = ctypes.c_uint32()
    status = get_window(objc.pyobjc_id(window), ctypes.byref(number))
    if status != 0 or number.value == 0:
        return None, f"the window has no WindowServer id (status {status})"
    if not any(item["id"] == number.value for item in server_windows(pid)):
        return None, "the window id does not belong to the target app"
    return number.value, None


def on_visible_desktop(pid, window):
    """True when the window is on the desktop the person is looking at. It may be covered by others.

    A window behind a full-screen app, or on another desktop, is not.
    """
    number, _problem = exact_window_id(pid, window)
    return number is not None and any(
        item["id"] == number and item["onscreen"] for item in server_windows(pid))


def _record_window(evidence, group, window, title, reason):
    """Bound detail independently for filtered artifacts and plausible windows."""
    if evidence is None:
        return
    counts = evidence.setdefault("reason_counts", {})
    counts[reason] = counts.get(reason, 0) + 1
    details = evidence.setdefault(group, [])
    if len(details) >= (5 if group == "excluded" else 8):
        return
    name = window.get("name")
    title_match = "not_compared"
    if not name:
        title_match = "missing"
    elif title:
        title_match = "exact" if name == title else "different"
    details.append({
        "id": window.get("id"), "layer": window.get("layer"), "alpha": window.get("alpha"),
        "bounds": [window.get(k) for k in ("x", "y", "w", "h")],
        "title_match": title_match, "reason": reason,
    })


def plausible_windows(pid, *, evidence=None, title=None):
    """Filter out menu-bar extras, transparent windows, and tiny artifacts."""
    result = []
    for window in server_windows(pid, evidence=evidence):
        try:
            layer = int(window["layer"])
            alpha = float(window["alpha"] or 0)
            width = float(window["w"] or 0)
            height = float(window["h"] or 0)
        except (TypeError, ValueError):
            _record_window(evidence, "excluded", window, title, "invalid_layer_alpha_or_size")
            continue
        if layer != 0:
            reason = "nonzero_layer"
        elif not (alpha > 0):
            reason = "nonpositive_alpha"
        elif not (width > 100 and height > 100):
            reason = "invalid_or_small_size"
        else:
            result.append(window)
            continue
        _record_window(evidence, "excluded", window, title, reason)
    return result


def match_window_server(pid, title=None, geometry=None, tolerance=12.0, *,
                        require_unique_title=False, evidence=None):
    """Require one possible window, with positive title or bounds evidence."""
    if evidence is not None:
        evidence.update(excluded=[], candidates=[], reason_counts={})
    candidates = plausible_windows(pid, evidence=evidence, title=title)
    if evidence is not None:
        evidence["plausible_count"] = len(candidates)
    if require_unique_title and title and sum(w.get("name") == title for w in candidates) > 1:
        if evidence is not None:
            evidence["outcome"] = "duplicate_title"
            for window in candidates:
                _record_window(evidence, "candidates", window, title, "stopped_at_duplicate_title")
        raise NoWindow(f"multiple WindowServer windows match requested title {title!r}")
    possible = []
    for window in candidates:
        if window.get("id") is None:
            _record_window(evidence, "candidates", window, title, "missing_window_id")
            continue
        matched = False
        reason = "no_comparable_metadata"
        name = window.get("name")
        if title and name:
            if name != title:
                _record_window(evidence, "candidates", window, title, "title_mismatch")
                continue
            matched = True
            reason = "matching_title"
        if geometry is not None:
            try:
                bounds = tuple(float(window.get(k)) for k in ("x", "y", "w", "h"))
            except (TypeError, ValueError):
                bounds = None
            if bounds is not None:
                if not all(abs(a - b) <= tolerance for a, b in zip(bounds, geometry, strict=True)):
                    _record_window(evidence, "candidates", window, title, "bounds_mismatch")
                    continue
                reason = "matching_title_and_bounds" if matched else "matching_bounds"
                matched = True
        # An unnamed window with missing bounds cannot prove identity. It
        # also cannot be ruled out when another possible candidate exists.
        _record_window(evidence, "candidates", window, title, reason)
        possible.append((window, matched))
    if evidence is not None:
        evidence["possible_count"] = len(possible)
    if len(possible) == 1:
        window, matched = possible[0]
        if matched:
            if evidence is not None:
                evidence.update(outcome="matched", selected_id=window["id"])
            return window
    if evidence is not None:
        if not candidates:
            evidence["outcome"] = "no_plausible_windows"
        elif not possible:
            evidence["outcome"] = "no_compatible_window"
        elif len(possible) > 1:
            evidence["outcome"] = "ambiguous_windows"
        else:
            evidence["outcome"] = "insufficient_evidence"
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
