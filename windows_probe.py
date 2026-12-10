from Quartz import CGWindowListCopyWindowInfo, kCGWindowListOptionAll, kCGNullWindowID

PID = 38654  # TextEdit

from AppKit import NSRunningApplication
app = NSRunningApplication.runningApplicationWithProcessIdentifier_(PID)
print("hidden:", app.isHidden(), "| active:", app.isActive())
for w in CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID):
    if w.get("kCGWindowOwnerPID") == PID:
        print(
            "id", w.get("kCGWindowNumber"),
            "| layer", w.get("kCGWindowLayer"),
            "| onscreen", w.get("kCGWindowIsOnscreen"),
            "| bounds", dict(w.get("kCGWindowBounds", {})),
        )