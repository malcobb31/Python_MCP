import ctypes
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


APP_SERVICES = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"


class ProcessSerialNumber(ctypes.Structure):
    _fields_ = [("high", ctypes.c_uint32), ("low", ctypes.c_uint32)]


def front_process_pid():
    """Pid of the app that is really active, or None. It receives the person's typing.

    NSWorkspace.frontmostApplication goes stale in threads (finding 9), and the topmost window is not
    enough: when the active app has no open window, the topmost window belongs to a background app.
    """
    services = ctypes.CDLL(APP_SERVICES)
    process, pid = ProcessSerialNumber(), ctypes.c_int32()
    if services.GetFrontProcess(ctypes.byref(process)) != 0:
        return None
    if services.GetProcessPID(ctypes.byref(process), ctypes.byref(pid)) != 0:
        return None
    return pid.value


def top_window_pid():
    """Pid that owns the topmost normal window, or None. The window list is ordered front to back."""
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
    Two signals are watched: the active app, and the app that owns the topmost window. Each event's
    'signal' field says which one changed ('active app' or 'topmost window').
    Timestamps are absolute time.monotonic() so the caller can attribute events to phases.
    on_event(kind, payload) is called from the sampling thread: kind 'front' always,
    kind 'mouse' at most once per second (for the live view)."""

    def __init__(self, interval=0.02, on_event=None):
        self.interval = interval
        self.on_event = on_event
        self._stop = threading.Event()
        self._thread = None
        self.front_events, self.mouse_events, self.mouse_moves, self.samples = [], [], 0, 0
        self.baseline_pid, self.baseline_name, self.baseline_top_pid = None, None, None

    def _emit(self, kind, payload):
        if self.on_event:
            self.on_event(kind, payload)

    def _run(self):
        last = {"active app": self.baseline_pid, "topmost window": self.baseline_top_pid}
        last_mouse = _mouse()
        last_mouse_emit = 0.0
        while not self._stop.is_set():
            now = {"active app": front_process_pid(), "topmost window": top_window_pid()}
            m, t = _mouse(), time.monotonic()
            self.samples += 1
            for signal, f in now.items():
                if f != last[signal]:
                    ev = {"t": t, "signal": signal, "from_pid": last[signal], "to_pid": f,
                          "from_name": pid_name(last[signal]), "to_name": pid_name(f)}
                    self.front_events.append(ev)
                    self._emit("front", ev)
            last = now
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
        self.baseline_pid, self.baseline_top_pid = front_process_pid(), top_window_pid()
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
            "baseline_top_name": pid_name(self.baseline_top_pid),
            "front_events": self.front_events, "mouse_events": self.mouse_events,
            "mouse_moves": self.mouse_moves,
            "focus_moved": bool(self.front_events) or self.mouse_moves > 0,
        }


def count_front_changes(report):
    """Number of front-app changes. One real switch normally changes both signals, so it counts once."""
    signals = [event["signal"] for event in report["front_events"]]
    return max(signals.count("active app"), signals.count("topmost window"))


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
    front_restored  : the signal returned to the app it showed when the run started
    mouse_by_phase  : cursor movements by phase category (tool / model / idle). The agent never
                      posts mouse events, so these are not attributable to it, but the spec
                      wants the person's cursor to stay put, so they are reported.
    """
    baselines = {"active app": report["baseline_name"], "topmost window": report["baseline_top_name"]}
    out = {"front_to_target": [], "front_to_other": [], "front_restored": [], "mouse_by_phase": {}}
    for ev in report["front_events"]:
        base = baselines[ev["signal"]]
        item = {"t": round(ev["t"] - t0, 2), "from": ev["from_name"], "to": ev["to_name"],
                "signal": ev["signal"], "phase": phase_of(ev["t"], phases)}
        if ev["to_name"] in addressed_names and ev["to_name"] != base:
            out["front_to_target"].append(item)
        elif ev["to_name"] == base:
            out["front_restored"].append(item)
        else:
            out["front_to_other"].append(item)
    for (t, _, _) in report["mouse_events"]:
        cat = phase_of(t, phases).split(":")[0]
        out["mouse_by_phase"][cat] = out["mouse_by_phase"].get(cat, 0) + 1
    out["at_start"] = baselines
    out["focus_any"] = report["focus_moved"]
    out["mouse_moved"] = report["mouse_moves"] > 0
    return out