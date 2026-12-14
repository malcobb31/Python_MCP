"""Find the menu command behind a keyboard shortcut, to know whether the shortcut can work."""

import time

from ApplicationServices import AXUIElementCreateApplication, kAXChildrenAttribute, kAXEnabledAttribute

from agent.observe import read_attr, ElementGone, AXFailure, AXUnavailable
from agent.log import debug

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

# AXMenuItemCmdModifiers: Command is implied unless bit 8 is set.
_SHIFT, _OPTION, _CONTROL, _NO_COMMAND = 1, 2, 4, 8
# Menu bar > File > menu > item is depth 3; an item in a submenu is two levels deeper.
_MAX_MENU_DEPTH = 5
_READ_ERRORS = (ElementGone, AXFailure, AXUnavailable)


def _modifier_mask(mods):
    return ((_SHIFT if "shift" in mods else 0) | (_OPTION if "alt" in mods else 0)
            | (_CONTROL if "ctrl" in mods else 0) | (0 if "cmd" in mods else _NO_COMMAND))


def _has_key(item, key):
    """Letters are stored as a character; Delete, Return, arrows and other named keys only as a key code."""
    if len(key) == 1:
        return str(read_attr(item, "AXMenuItemCmdChar") or "").lower() == key
    code = read_attr(item, "AXMenuItemCmdVirtualKey")
    return code is not None and key in KEYCODES and int(code) == KEYCODES[key]


def shortcut_items(pid, key, mods):
    """Every menu item bound to this shortcut.

    [] means the whole menu was read and no item has it. None means part of the menu could not be read
    and none was found, so it is unknown whether the shortcut is a menu command.
    """
    found, problems = [], []

    def scan(element, depth):
        try:
            children = read_attr(element, kAXChildrenAttribute) or []
        except _READ_ERRORS as exc:
            problems.append(str(exc))
            return
        for child in children:
            try:
                if read_attr(child, "AXRole") == "AXMenuItem":
                    if _has_key(child, key) and \
                            int(read_attr(child, "AXMenuItemCmdModifiers") or 0) == _modifier_mask(mods):
                        found.append(child)
            except _READ_ERRORS as exc:
                problems.append(str(exc))
            if depth < _MAX_MENU_DEPTH:
                scan(child, depth + 1)

    try:
        bar = read_attr(AXUIElementCreateApplication(pid), "AXMenuBar")
    except _READ_ERRORS as exc:
        bar = None
        problems.append(str(exc))
    if bar is not None:
        scan(bar, 0)
    if problems:
        debug("menu_lookup", "part of the menu could not be read", pid=pid, key=key, mods=list(mods),
              errors=len(problems), first=problems[0])
    if found:
        return found
    return None if problems or bar is None else []


def command_titles(items):
    """The titles of these menu commands without a final ellipsis, or None when one cannot be read."""
    titles = []
    for item in items:
        try:
            title = str(read_attr(item, "AXTitle") or "").rstrip("….").strip()
        except _READ_ERRORS:
            title = ""
        if not title:
            return None
        titles.append(title)
    return titles


def wait_until_enabled(items, timeout=3.0, pause=0.1):
    """True as soon as one of the menu items is enabled; False if none is within the timeout."""
    deadline = time.monotonic() + timeout
    while True:
        for item in items:
            try:
                if read_attr(item, kAXEnabledAttribute):
                    return True
            except _READ_ERRORS:
                continue
        if time.monotonic() >= deadline:
            return False
        time.sleep(pause)


def opens_dialog(items):
    """False only when a menu command was found and none of its titles ends in an ellipsis ("Save…")."""
    if not items:
        return True
    try:
        return any(str(read_attr(item, "AXTitle") or "").endswith(("…", "...")) for item in items)
    except _READ_ERRORS:
        return True
