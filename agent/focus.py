import threading
import time

from AppKit import NSRunningApplication
from Quartz import (
    CGEventCreate, CGEventGetLocation,
    CGWindowListCopyWindowInfo, kCGWindowListOptionOnScreenOnly,
    kCGWindowListExcludeDesktopElements, kCGNullWindowID,
)


def _mouse():
    p = CGEventGetLocation(CGEventCreate(None))
    return (round(p.x), round(p.y))


def _front_pid():
    # Window-server signal (NSWorkspace.frontmostApplication goes stale in threads, finding 9).
    # The window list is ordered front to back; the first normal-layer window is the front app.
    for w in CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements,
            kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0:
            return w.get("kCGWindowOwnerPID")
    return None


def pid_name(pid):
    if pid is None:
        return "<none>"
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        name = app.localizedName() if app else None
    except Exception:
        name = None
    return str(name) if name else f"pid {pid}"


class FocusMonitor:
    """Samples front app + mouse position every `interval` s for the WHOLE run (not per call).
    Timestamps are absolute time.monotonic() so the caller can attribute events to phases.
    on_event(kind, payload) is called from the sampling thread: kind 'front' always,
    kind 'mouse' at most once per second (for the live view)."""

    def __init__(self, interval=0.02, on_event=None):
        self.interval = interval
        self.on_event = on_event
        self._stop = threading.Event()
        self._thread = None
        self.front_events, self.mouse_events, self.mouse_moves, self.samples = [], [], 0, 0
        self.baseline_pid, self.baseline_name = None, None

    def _emit(self, kind, payload):
        if self.on_event:
            self.on_event(kind, payload)

    def _run(self):
        last_front, last_mouse = self.baseline_pid, _mouse()
        last_mouse_emit = 0.0
        while not self._stop.is_set():
            f, m, t = _front_pid(), _mouse(), time.monotonic()
            self.samples += 1
            if f != last_front:
                ev = {"t": t, "from_pid": last_front, "to_pid": f,
                      "from_name": pid_name(last_front), "to_name": pid_name(f)}
                self.front_events.append(ev)
                self._emit("front", ev)
                last_front = f
            if m != last_mouse:
                self.mouse_moves += 1
                if len(self.mouse_events) < 2000:
                    self.mouse_events.append((t, m[0], m[1]))
                if t - last_mouse_emit >= 1.0:
                    self._emit("mouse", {"t": t, "pos": m})
                    last_mouse_emit = t
                last_mouse = m
            time.sleep(self.interval)

    def start(self):
        self.baseline_pid = _front_pid()
        self.baseline_name = pid_name(self.baseline_pid)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join()
        return {
            "samples": self.samples,
            "baseline_pid": self.baseline_pid, "baseline_name": self.baseline_name,
            "front_events": self.front_events, "mouse_events": self.mouse_events,
            "mouse_moves": self.mouse_moves,
            "focus_moved": bool(self.front_events) or self.mouse_moves > 0,
        }


def phase_of(t, phases):
    """phases: list of (label, t_start, t_end), absolute monotonic. Between calls -> 'idle'."""
    for label, a, b in phases:
        if a <= t <= b:
            return label
    return "idle"


def classify(report, phases, addressed_names, t0):
    """Split focus events into who could have caused them.
    front_to_target : front app became an app the agent addressed  -> counts against the agent
    front_to_other  : front app became an app the agent never addressed (notification, the person,
                      the system) -> reported, not attributed to the agent
    front_restored  : front returned to the app that was front when the run started
    mouse_by_phase  : cursor movements by phase category (tool / model / idle). The agent never
                      posts mouse events, so these are not attributable to it, but the spec
                      wants the person's cursor to stay put, so they are reported.
    """
    base = report["baseline_name"]
    out = {"front_to_target": [], "front_to_other": [], "front_restored": [], "mouse_by_phase": {}}
    for ev in report["front_events"]:
        item = {"t": round(ev["t"] - t0, 2), "from": ev["from_name"], "to": ev["to_name"],
                "phase": phase_of(ev["t"], phases)}
        if ev["to_name"] in addressed_names and ev["to_name"] != base:
            out["front_to_target"].append(item)
        elif ev["to_name"] == base:
            out["front_restored"].append(item)
        else:
            out["front_to_other"].append(item)
    for (t, _, _) in report["mouse_events"]:
        cat = phase_of(t, phases).split(":")[0]
        out["mouse_by_phase"][cat] = out["mouse_by_phase"].get(cat, 0) + 1
    out["focus_any"] = report["focus_moved"]
    out["mouse_moved"] = report["mouse_moves"] > 0
    return out