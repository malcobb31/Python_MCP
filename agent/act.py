from ApplicationServices import (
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
from agent.observe import ax_geometry, read_attr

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
