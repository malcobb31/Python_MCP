"""Give one background window keyboard focus without bringing its app to the front.

macOS disables document menu commands (Save, Duplicate) in an app that has no key window, so their
shortcuts do nothing in the background. Two event records posted only to the target process make it
treat the window as its key window. The front app, the window order and the cursor are not touched.

This uses PRIVATE SkyLight API, so a macOS update can break it. Every failure is reported to the
caller, which must then refuse the action. Nothing here calls activate or raises a window.
"""

import ctypes
import struct
import time

from agent.focus import APP_SERVICES, ProcessSerialNumber, front_process_pid
from agent.log import info, error
from agent.windows import exact_window_id

_SKYLIGHT = "/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight"
_RECORD_SIZE = 0xF8


def _record(window_id, fields):
    record = (ctypes.c_uint8 * _RECORD_SIZE)()
    record[0x04] = _RECORD_SIZE
    record[0x3C:0x40] = list(struct.pack("<I", window_id))
    for offset, value in fields.items():
        record[offset] = value
    return record


def _focus_records(window_id):
    """A focus record, then the down/up pair that makes the window key (both were needed in tests)."""
    key = {0x3A: 0x10, **{offset: 0xFF for offset in range(0x20, 0x30)}}
    return (
        _record(window_id, {0x08: 0x0D, 0x8A: 0x01}),
        _record(window_id, {**key, 0x08: 0x01}),
        _record(window_id, {**key, 0x08: 0x02}),
    )


def _window_id(pid, window, identity):
    """(exact WindowServer id, None), or (None, problem) when it is missing or is not the observed window."""
    number, problem = exact_window_id(pid, window)
    if problem:
        return None, problem
    prefix, _, known = (identity or "").partition(":")
    if prefix == "CGWindow" and known != str(number):
        return None, f"the window id {number} contradicts the observed window {known}"
    return number, None


def focus_window(pid, window, identity):
    """Return None when the window was given focus (or its app is already in front), else the problem."""
    try:
        front = front_process_pid()
        if front == pid:
            return None
        if front is None:
            return "the front app could not be determined"
        skylight = ctypes.CDLL(_SKYLIGHT)
        services = ctypes.CDLL(APP_SERVICES)
        post = skylight.SLPSPostEventRecordTo
        get_process = services.GetProcessForPID
        window_id, problem = _window_id(pid, window, identity)
    except (OSError, AttributeError) as exc:
        error("synthetic_focus", f"private focus API is unavailable: {exc}", pid=pid)
        return "background window focus is not available on this macOS version"
    if problem:
        error("synthetic_focus", problem, pid=pid, identity=identity)
        return problem
    get_process.argtypes = [ctypes.c_int32, ctypes.POINTER(ProcessSerialNumber)]
    get_process.restype = ctypes.c_int32
    post.argtypes = [ctypes.POINTER(ProcessSerialNumber), ctypes.c_void_p]
    post.restype = ctypes.c_int32

    process = ProcessSerialNumber()
    status = get_process(pid, ctypes.byref(process))
    if status != 0:
        error("synthetic_focus", "no process serial number", pid=pid, status=status)
        return f"the target process could not be addressed (status {status})"
    for index, record in enumerate(_focus_records(window_id)):
        status = post(ctypes.byref(process), record)
        if status != 0:
            error("synthetic_focus", "focus record rejected", pid=pid, record=index, status=status)
            return f"macOS refused the background focus request (status {status})"
        if index == 0:
            time.sleep(0.04)

    info("synthetic_focus", "focus records posted", pid=pid, window=window_id)
    if front_process_pid() == pid:
        error("synthetic_focus", "target app came to the front", pid=pid, previous_front=front)
        return "the target app came to the front unexpectedly"
    return None
