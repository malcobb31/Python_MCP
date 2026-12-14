#!/usr/bin/env python3
"""READ-ONLY probe. Changes nothing in any app.

Question: after Return puts a Finder list row into inline-rename mode, the target row's filename
AXTextField disappears from the observed window tree (267 -> 266 nodes). Where is the editor?
HYPOTHESIS (from the last diag): it is a separate ~126x23 WindowServer window that AXWindows/AXMainWindow
do not expose, so the one-window observer never sees it.

Run from ~/Documents/Python_MCP with the venv active, RIGHT AFTER a benchmark run, before touching Finder
(Finder is probably still in rename mode):

    python probe_finder_editor.py Finder 2>&1 | grep -v '^{"ts"'

It prints: the app's focused element and focused window, the app's top-level AX children, every small
WindowServer window for the app, and what AX returns when hit-testing the middle of each small window.
Afterwards press Escape in Finder to cancel the rename.
"""
import sys

from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCreateApplication,
    AXUIElementCopyAttributeValue,
    AXUIElementCopyElementAtPosition,
    AXUIElementIsAttributeSettable,
)
from Quartz import CGWindowListCopyWindowInfo, kCGWindowListOptionAll, kCGNullWindowID


def pid_of(name):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == name:
            return app.processIdentifier()
    return None


def attr(el, name):
    err, value = AXUIElementCopyAttributeValue(el, name, None)
    return value if err == 0 else None


def describe(el):
    err, settable = AXUIElementIsAttributeSettable(el, "AXValue", None)
    return {
        "role": attr(el, "AXRole"),
        "subrole": attr(el, "AXSubrole"),
        "title": attr(el, "AXTitle"),
        "desc": attr(el, "AXDescription"),
        "value": str(attr(el, "AXValue"))[:80],
        "selectedText": attr(el, "AXSelectedText"),
        "focused": attr(el, "AXFocused"),
        "value_settable": bool(settable) if err == 0 else None,
        "pos": str(attr(el, "AXPosition")),
        "size": str(attr(el, "AXSize")),
    }


def chain(el, limit=8):
    out, cur = [], el
    for _ in range(limit):
        cur = attr(cur, "AXParent")
        if cur is None:
            break
        out.append(f"{attr(cur, 'AXRole')}({attr(cur, 'AXTitle') or attr(cur, 'AXDescription') or ''})")
    return " <- ".join(out) or "(no parent)"


def show(label, el):
    if el is None:
        print(f"  {label}: None")
        return
    print(f"  {label}: {describe(el)}")
    print(f"     ancestors: {chain(el)}")


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Finder"
    pid = pid_of(name)
    if pid is None:
        sys.exit(f"{name} is not running")
    app = AXUIElementCreateApplication(pid)
    print(f"APP={name} PID={pid}")

    print("\n== focused element / windows as AX reports them ==")
    show("AXFocusedUIElement", attr(app, "AXFocusedUIElement"))
    show("AXFocusedWindow", attr(app, "AXFocusedWindow"))
    show("AXMainWindow", attr(app, "AXMainWindow"))

    print("\n== top-level AX children of the application ==")
    for child in attr(app, "AXChildren") or []:
        print(f"  {attr(child, 'AXRole')} title={attr(child, 'AXTitle')!r} desc={attr(child, 'AXDescription')!r}")

    print("\n== small WindowServer windows for this pid (the observer ignores anything <=100 px) ==")
    small = []
    for w in CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID) or []:
        if int(w.get("kCGWindowOwnerPID", -1)) != pid:
            continue
        b = w.get("kCGWindowBounds") or {}
        width, height = float(b.get("Width", 0)), float(b.get("Height", 0))
        if width <= 300 or height <= 60:
            small.append((w.get("kCGWindowNumber"), w.get("kCGWindowLayer"), b))
            print(f"  id={w.get('kCGWindowNumber')} layer={w.get('kCGWindowLayer')} "
                  f"bounds=({b.get('X')},{b.get('Y')},{width},{height})")

    print("\n== AX hit-test at the centre of each small layer-0 window ==")
    for wid, layer, b in small:
        if layer != 0:
            continue
        x = float(b["X"]) + float(b["Width"]) / 2
        y = float(b["Y"]) + float(b["Height"]) / 2
        err, hit = AXUIElementCopyElementAtPosition(app, x, y, None)
        print(f"  window {wid} at ({x:.0f},{y:.0f}): err={err}")
        if err == 0:
            show("hit element", hit)


if __name__ == "__main__":
    main()
