import ctypes
import threading
import time

from AppKit import NSRunningApplication
from Quartz import (
    CGEventCreate, CGEventGetLocation,
    CGEventSourceCounterForEventType, CGEventSourceSecondsSinceLastEventType, kCGEventSourceStateHIDSystemState,
    CGWindowListCopyWindowInfo, kCGWindowListOptionOnScreenOnly,
    kCGWindowListExcludeDesktopElements, kCGNullWindowID,
)

# Event types that macOS counts for the real keyboard, mouse and trackpad. Keys that the agent posts to one app
# are not counted there, and neither is a cursor moved by a program (both tested), so these tell the person's
# input from a program's. Plain typing is left out on purpose: an app that comes to the front while the person
# only types is exactly what must be caught. Type 30 is undocumented: trackpad swipes between desktops.
_SWITCHES_APPS = (1, 3, 25, 12, 30)  # clicks, a modifier key (Cmd+Tab), desktop swipes
_MOVES_CURSOR = (5, 6, 7, 27)  # moving and dragging
PERSON_SECONDS = 1.5  # an app comes to the front within this time after the click or shortcut that chose it


def _mouse():
    p = CGEventGetLocation(CGEventCreate(None))
    return (round(p.x), round(p.y))


def _person_just_switched():
    """The person clicked, used a modifier key or swiped a moment ago, so a front-app change can be theirs."""
    return min(CGEventSourceSecondsSinceLastEventType(kCGEventSourceStateHIDSystemState, kind)
               for kind in _SWITCHES_APPS) < PERSON_SECONDS


def _hardware_moves():
    """How often the real mouse or trackpad has moved the cursor since the Mac started."""
    return sum(CGEventSourceCounterForEventType(kCGEventSourceStateHIDSystemState, kind) for kind in _MOVES_CURSOR)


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
    'signal' field says which one changed ('active app' or 'topmost window'), and 'by_person' whether
    the person's own click, shortcut or swipe came just before it.
    Timestamps are absolute time.monotonic() so the caller can attribute events to phases.
    on_event(kind, payload) is called from the sampling thread: kind 'front' always,
    kind 'mouse' at most once per second (for the live view)."""

    def __init__(self, interval=0.02, on_event=None):
        self.interval = interval
        self.on_event = on_event
        self._stop = threading.Event()
        self._thread = None
        self.front_events, self.mouse_events, self.mouse_moves, self.samples = [], [], 0, 0
        self.mouse_by_program = 0
        self.baseline_pid, self.baseline_name, self.baseline_top_pid = None, None, None
        self._front, self._cursor, self._moves, self._moves_before = {}, None, 0, 0
        self._unexplained, self._last_mouse_emit = False, 0.0

    def _emit(self, kind, payload):
        if self.on_event:
            self.on_event(kind, payload)

    def _begin(self):
        self.baseline_pid, self.baseline_top_pid = front_process_pid(), top_window_pid()
        self.baseline_name = pid_name(self.baseline_pid)
        self._front = {"active app": self.baseline_pid, "topmost window": self.baseline_top_pid}
        self._cursor, self._moves = _mouse(), _hardware_moves()
        self._moves_before = self._moves

    def _sample(self):
        now = {"active app": front_process_pid(), "topmost window": top_window_pid()}
        cursor, moves, t = _mouse(), _hardware_moves(), time.monotonic()
        self.samples += 1
        for signal, pid in now.items():
            before = self._front[signal]
            if pid != before:
                event = {"t": t, "signal": signal, "from_pid": before, "to_pid": pid,
                         "from_name": pid_name(before), "to_name": pid_name(pid), "by_person": _person_just_switched()}
                self.front_events.append(event)
                self._emit("front", event)
        self._front = now

        # The hardware count can arrive one sample before or after the cursor position. Both count as the person's.
        if self._unexplained and moves == self._moves:
            self.mouse_by_program += 1
            self._emit("mouse_by_program", {"t": t, "pos": cursor})
        self._unexplained = cursor != self._cursor and moves == self._moves_before
        if cursor != self._cursor:
            self.mouse_moves += 1
            if len(self.mouse_events) < 2000:
                self.mouse_events.append((t, cursor[0], cursor[1]))
            if t - self._last_mouse_emit >= 1.0:
                self._emit("mouse", {"t": t, "pos": cursor})
                self._last_mouse_emit = t
        self._cursor, self._moves, self._moves_before = cursor, moves, self._moves

    def _run(self):
        while not self._stop.is_set():
            self._sample()
            time.sleep(self.interval)

    def start(self):
        self._begin()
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
            "mouse_moves": self.mouse_moves, "mouse_by_program": self.mouse_by_program,
            "focus_moved": bool(self.front_events) or self.mouse_moves > 0,
        }


def count_front_changes(report, unexplained_only=False):
    """Number of front-app changes. One real switch normally changes both signals, so it counts once.

    unexplained_only leaves out the changes that followed the person's own click, shortcut or swipe.
    """
    signals = [event["signal"] for event in report["front_events"]
               if not (unexplained_only and event.get("by_person"))]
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
                "signal": ev["signal"], "phase": phase_of(ev["t"], phases), "by_person": ev.get("by_person", False)}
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