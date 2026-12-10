from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    kAXChildrenAttribute,
    kAXTitleAttribute,
    kAXPressAction,
    kAXErrorSuccess,
)

from agent.observe import read_attr, ElementGone, AXFailure, AXUnavailable
from agent.log import info, error


def _norm(value):
    return (value or "").replace("…", "").replace("...", "").strip()


def find_menu_item(pid, path):
    current = read_attr(AXUIElementCreateApplication(pid), "AXMenuBar")
    for index, wanted in enumerate(path):
        last = index == len(path) - 1
        match = None
        for child in read_attr(current, kAXChildrenAttribute) or []:
            title = _norm(read_attr(child, kAXTitleAttribute))
            if title == wanted or (last and title.startswith(wanted)):
                match = child
                break
        if match is None:
            return None
        current = match
        if not last:
            children = read_attr(current, kAXChildrenAttribute) or []
            if not children:
                return None
            current = children[0]
    return current


def menu_press(pid, path):
    try:
        item = find_menu_item(pid, path)
    except (ElementGone, AXFailure, AXUnavailable) as exc:
        error("menu_press", f"menu lookup failed: {exc}", path=list(path))
        return False

    if item is None:
        error("menu_press", "menu item not found", path=list(path))
        return False

    try:
        if read_attr(item, "AXEnabled") is False:
            error("menu_press", "menu item is disabled; not pressing", path=list(path))
            return False
        result = AXUIElementPerformAction(item, kAXPressAction)
    except (ElementGone, AXFailure, AXUnavailable) as exc:
        error("menu_press", f"menu item became unavailable: {exc}", path=list(path))
        return False

    ok = result == kAXErrorSuccess
    (info if ok else error)(
        "menu_press", "AXPress on menu item " + ("accepted" if ok else "rejected"),
        path=list(path), err=result
    )
    return ok
