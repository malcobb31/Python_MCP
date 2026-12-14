import time

from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    kAXPressAction,
    kAXValueAttribute,
    kAXFocusedAttribute,
    kAXSelectedAttribute,
    kAXErrorSuccess,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPostToPid,
    CGEventSetFlags,
    kCGEventFlagMaskCommand,
    kCGEventFlagMaskShift,
    kCGEventFlagMaskAlternate,
    kCGEventFlagMaskControl,
)

from agent.log import info, error
from agent.menu import shortcut_items, wait_until_enabled
from agent.observe import (
    AXFailure, AXUnavailable, ElementGone, ax_geometry, read_attr, same_ax_element,
)
from agent.synthetic_focus import focus_window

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


def perform(handle, node_id, action):
    """Perform a named accessibility action, such as AXConfirm or AXCancel."""
    err = AXUIElementPerformAction(handle, action)
    ok = err == kAXErrorSuccess
    (info if ok else error)(
        "perform", f"{action} " + ("accepted" if ok else "rejected"), id=node_id, err=err
    )
    return ok


def select_row(handle, node_id):
    """Select an AXRow through AXSelected and verify the live attribute."""
    try:
        current = read_attr(handle, kAXSelectedAttribute)
        if current is True or current == 1:
            info("select_row", "AXSelected already true", id=node_id)
            return True

        err = AXUIElementSetAttributeValue(handle, kAXSelectedAttribute, True)
        if err != kAXErrorSuccess:
            error(
                "select_row",
                "AXSelected write rejected",
                id=node_id,
                err=err,
            )
            return False

        selected = read_attr(handle, kAXSelectedAttribute)
        ok = selected is True or selected == 1
        (info if ok else error)(
            "select_row",
            "AXSelected " + ("verified" if ok else "not confirmed"),
            id=node_id,
            selected=selected,
        )
        return ok
    except Exception as exc:
        error("select_row", "AXSelected verification failed", id=node_id, error=str(exc))
        return False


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


def _has_keyboard_focus(pid, window, timeout=2.0, pause=0.1):
    """True once the app itself reports `window`, or a sheet inside it, as its focused window.

    A shortcut goes to the app's focused window, which may be another document of the same app.
    """
    app = AXUIElementCreateApplication(pid)
    deadline = time.monotonic() + timeout
    while True:
        try:
            focused = read_attr(app, "AXFocusedWindow") or read_attr(app, "AXMainWindow")
            for _ in range(4):  # an open sheet is the focused window; its parent is the document window
                if focused is None:
                    break
                if same_ax_element(focused, window):
                    return True
                focused = read_attr(focused, "AXParent")
        except (ElementGone, AXFailure, AXUnavailable):
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(pause)


def prepare_shortcut(pid, window, window_identity, key, mods):
    """Make a background window able to receive a shortcut. Returns None, or why it must not be sent."""
    problem = focus_window(pid, window, window_identity)
    if problem:
        return problem
    items = shortcut_items(pid, str(key).strip().lower(), mods)
    if items is None:
        return "the app's menu could not be read, so it is unknown whether this shortcut can work"
    if not items:
        # Not a menu command: give the focus records time to take effect.
        time.sleep(1.2)
    elif not wait_until_enabled(items):
        return "the app's menu command for this shortcut is disabled, so the shortcut would do nothing"
    if not _has_keyboard_focus(pid, window):
        return "another window of this app has the keyboard focus, so the shortcut would go to that window"
    return None


LINE_POINTS = 20.0


def _scroll_area(handle):
    """The nearest AXScrollArea at or above this element, or None."""
    current = handle
    for _ in range(12):
        if current is None:
            return None
        if read_attr(current, "AXRole") == "AXScrollArea":
            return current
        current = read_attr(current, "AXParent")
    return None


class Scroll:
    """One scroll of the list or text around an element, made by setting its scroll bar's value.

    Scroll-wheel events sent to a background Finder window did nothing (0 of 4). The scroll bar works
    there, and its value afterwards shows whether the view really moved.
    """

    def __init__(self, dy):
        self.dy = dy
        self.bar = self.start = self.goal = None

    def prepare(self, handle):
        """Work out the new position. Returns None, or why nothing can be scrolled."""
        try:
            area = _scroll_area(handle)
            self.bar = None if area is None else read_attr(area, "AXVerticalScrollBar")
            if self.bar is None:
                return "this element is not inside anything with a vertical scroll bar"
            self.start = float(read_attr(self.bar, "AXValue"))
            view = ax_geometry(area)
            heights = [size[3] for child in read_attr(area, "AXChildren") or ()
                       if read_attr(child, "AXRole") != "AXScrollBar" and (size := ax_geometry(child))]
        except (AXFailure, AXUnavailable, TypeError, ValueError) as exc:
            return f"the scroll position could not be read ({exc})"
        hidden = max(heights, default=0) - view[3] if view else 0
        if hidden <= 0:
            return "everything is already in view"
        self.goal = min(1.0, max(0.0, self.start - self.dy * LINE_POINTS / hidden))
        if abs(self.goal - self.start) < 0.001:
            return "it is already at the " + ("top" if self.dy > 0 else "bottom")
        return None

    def deliver(self, _handle):
        err = AXUIElementSetAttributeValue(self.bar, kAXValueAttribute, self.goal)
        info("scroll", "scroll bar value set", start=self.start, goal=self.goal, err=int(err))
        return err == kAXErrorSuccess

    def evidence(self, _live):
        """Evidence that the view moved the right way, or None."""
        try:
            now = float(read_attr(self.bar, "AXValue"))
        except (ElementGone, AXFailure, AXUnavailable, TypeError, ValueError):
            return None
        moved = now - self.start
        if abs(moved) < 0.001 or (moved > 0) != (self.goal > self.start):
            return None
        return f"the scroll position moved from {self.start:.0%} to {now:.0%}"
