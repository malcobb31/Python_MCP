import sys
import time

from AppKit import NSWorkspace
from ApplicationServices import AXIsProcessTrusted

from agent.log import info, error
from agent.observe import observe_window, render, NoWindow, ElementGone, AXUnavailable


def find_pid(name):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == name:
            return app.processIdentifier()
    return None


def main():
    if not AXIsProcessTrusted():
        raise SystemExit("No Accessibility permission for this terminal.")

    name = sys.argv[1]
    pid = find_pid(name)
    if pid is None:
        raise SystemExit(f"App not running: {name}")

    started = time.monotonic()
    try:
        snap = observe_window(pid)
    except NoWindow as e:
        error("no_window", str(e), app=name, pid=pid)
        raise SystemExit(str(e))
    except (ElementGone, AXUnavailable) as e:
        error("observe_failed", str(e), app=name, pid=pid)
        raise SystemExit(str(e))

    print(render(snap))
    info("observe", f"snapshot s{snap.version} of {name}",
         pid=pid, nodes=len(snap.nodes), truncated=snap.truncated,
         elapsed_ms=round((time.monotonic() - started) * 1000, 1))


if __name__ == "__main__":
    main()