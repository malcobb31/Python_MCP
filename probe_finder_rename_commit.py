#!/usr/bin/env python3
"""EXPERIMENT (writes): renames the synthetic file /tmp/renametest/a.txt to renamed.txt through Finder's
inline editor, using only the same primitives the MCP server has, and verifies on disk.

Setup, from ~/Documents/Python_MCP with the venv active:

    rm -rf /tmp/renametest && mkdir -p /tmp/renametest && touch /tmp/renametest/a.txt /tmp/renametest/b.txt
    open /tmp/renametest
    sleep 12; python probe_finder_rename_commit.py

Within the 12 seconds: click a.txt in the Finder window, press Return so the name becomes editable, then
do not touch anything. The script does the rest. (If you change your mind, press Escape in Finder.)

Steps it takes and reports:
  1. read the app's AXFocusedUIElement; abort unless it is an AXTextField whose value is 'a.txt'
  2. AXValue write 'renamed.txt'  -> print AX error code and read the value back
  3. post Return to the Finder process only (CGEventPostToPid)
  4. wait, then check the directory on disk (the only evidence that counts)
Also prints whether the front app changed while it ran.
"""
import os
import sys
import time

from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementCopyAttributeValue,
    AXUIElementSetAttributeValue,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventPostToPid,
    CGWindowListCopyWindowInfo,
    kCGWindowListOptionOnScreenOnly,
    kCGWindowListExcludeDesktopElements,
    kCGNullWindowID,
)

FOLDER = "/tmp/renametest"
OLD, NEW = "a.txt", "renamed.txt"


def pid_of(name):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == name:
            return app.processIdentifier()
    return None


def attr(el, name):
    err, value = AXUIElementCopyAttributeValue(el, name, None)
    return value if err == 0 else None


def front_pid():
    for w in CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0:
            return w.get("kCGWindowOwnerPID")
    return None


def main():
    pid = pid_of("Finder")
    app = AXUIElementCreateApplication(pid)
    front_before = front_pid()

    editor = attr(app, "AXFocusedUIElement")
    role, value = (attr(editor, "AXRole"), attr(editor, "AXValue")) if editor is not None else (None, None)
    print(f"focused element: role={role} value={value!r}")
    if role != "AXTextField" or str(value) != OLD:
        sys.exit(f"ABORT: Finder is not in inline-rename mode on {OLD!r}. Nothing was changed.")

    err = AXUIElementSetAttributeValue(editor, "AXValue", NEW)
    print(f"AXValue write -> err={err}")
    time.sleep(0.3)
    print(f"AXValue readback -> {attr(editor, 'AXValue')!r}")
    print(f"on disk right after the write (before Return): {sorted(os.listdir(FOLDER))}")

    for down in (True, False):
        CGEventPostToPid(pid, CGEventCreateKeyboardEvent(None, 36, down))
        time.sleep(0.03)
    print("Return posted to Finder only")
    time.sleep(1.5)

    listing = sorted(os.listdir(FOLDER))
    print(f"on disk after Return: {listing}")
    print(f"RESULT: renamed on disk = {NEW in listing and OLD not in listing}; b.txt untouched = {'b.txt' in listing}")
    print(f"front app changed during the experiment: {front_pid() != front_before}")
    print(f"editor still active (focused element): {attr(app, 'AXFocusedUIElement') is not None and attr(attr(app, 'AXFocusedUIElement'), 'AXRole')}")


if __name__ == "__main__":
    main()
