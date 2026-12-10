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

    # If there is exactly one plausible normal-level WindowServer window
    # for this PID, it is the only possible match. If there are multiple
    # candidates, keep failing closed rather than guessing.
    if len(candidates) == 1:
        return candidates[0]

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
