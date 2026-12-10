import sys
import time

from ApplicationServices import (
    AXIsProcessTrusted,
    AXUIElementCreateApplication,
    AXUIElementCopyAttributeValue,
    kAXWindowsAttribute,
    kAXTitleAttribute,
    kAXErrorSuccess,
)
from AppKit import NSWorkspace

from agent.log import debug, info, error


def get_attr(element, attr):
    """Return (error_code, value). Never hide the error."""
    err, value = AXUIElementCopyAttributeValue(element, attr, None)
    if err != kAXErrorSuccess:
        error("ax_error", f"AX call failed for {attr}", attr=attr, code=err)
        return err, None
    return err, value


def find_app(name):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == name:
            return app
    return None


def main():
    if not AXIsProcessTrusted():
        raise SystemExit("No Accessibility permission for this terminal.")

    started = time.monotonic()

    if len(sys.argv) > 1:
        app = find_app(sys.argv[1])
        if app is None:
            error("app_not_found", f"App not running: {sys.argv[1]}")
            raise SystemExit(f"App not running: {sys.argv[1]}")
    else:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()

    pid = app.processIdentifier()
    print("Target:", app.localizedName(), "pid", pid)

    ax_app = AXUIElementCreateApplication(pid)
    err, windows = get_attr(ax_app, kAXWindowsAttribute)
    if err != kAXErrorSuccess:
        raise SystemExit(
            f"Could not read windows (AX error {err}), which is not the same as zero windows"
        )

    print("Window count:", len(windows))
    for w in windows:
        _, title = get_attr(w, kAXTitleAttribute)
        print(" -", repr(title))

    info(
        "observe",
        f"read {len(windows)} window(s) from {app.localizedName()}",
        app=app.localizedName(),
        pid=pid,
        windows=len(windows),
        elapsed_ms=round((time.monotonic() - started) * 1000, 1),
    )


if __name__ == "__main__":
    main()