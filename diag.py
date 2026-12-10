import sys
from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCreateApplication, AXUIElementCopyAttributeValue,
    kAXWindowsAttribute, kAXMainWindowAttribute, kAXFocusedWindowAttribute,
    kAXChildrenAttribute, kAXRoleAttribute, kAXTitleAttribute,
)
from Quartz import CGWindowListCopyWindowInfo, kCGWindowListOptionAll, kCGNullWindowID

name = sys.argv[1]
app = next(a for a in NSWorkspace.sharedWorkspace().runningApplications()
           if a.localizedName() == name)
pid = app.processIdentifier()
print(f"pid={pid} hidden={app.isHidden()} active={app.isActive()}")

ax = AXUIElementCreateApplication(pid)
for attr in (kAXWindowsAttribute, kAXMainWindowAttribute, kAXFocusedWindowAttribute):
    err, val = AXUIElementCopyAttributeValue(ax, attr, None)
    print(f"{attr:20} err={err} value={val}")

err, kids = AXUIElementCopyAttributeValue(ax, kAXChildrenAttribute, None)
print(f"AXChildren err={err}:")
for k in kids or []:
    _, role = AXUIElementCopyAttributeValue(k, kAXRoleAttribute, None)
    _, title = AXUIElementCopyAttributeValue(k, kAXTitleAttribute, None)
    print("   ", role, repr(title))

print("window server:")
for w in CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID):
    if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0:
        b = w.get("kCGWindowBounds", {})
        if b.get("Height", 0) > 100:
            print("   id", w.get("kCGWindowNumber"),
                  "onscreen", w.get("kCGWindowIsOnscreen"),
                  "name", repr(w.get("kCGWindowName")))