from mcp.server.fastmcp import FastMCP
from AppKit import NSWorkspace

from agent.observe import (
    observe_window, render, NoWindow, ElementGone, AXUnavailable, AXFailure,
    read_attr,
)
from ApplicationServices import (
    AXUIElementCreateApplication,
    kAXWindowsAttribute,
    kAXMainWindowAttribute,
    kAXFocusedWindowAttribute,
    kAXTitleAttribute,
)
from agent.pipeline import run_action, settle
from agent import act
from agent.log import info

mcp = FastMCP("mac-ax")

NOTES = {
    "TextEdit": "TextEdit: switch to plain text first (Format > Make Plain Text) unless rich text is needed. "
                "Plain typing works in the background; Cmd+S saves without raising the window.",
}

_state = {"pid": None, "app": None, "snap": None}


def _find_pid(name):
    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.localizedName() == name:
            return a.processIdentifier()
    return None


def _need_snap():
    if _state["snap"] is None:
        return None, "No action-ready snapshot. Call observe(app, title) first."
    return _state["snap"], None


def _format(r):
    # A rejected or single-read diagnostic snapshot must never authorize a write.
    snap = r.get("snapshot")
    is_current = r.get("settled") is True and r["verdict"] != "rejected-stale"
    _state["snap"] = snap if is_current else None
    lines = [f"verdict: {r['verdict']}"]
    if "message" in r:
        lines.append(r["message"])
        if snap is not None and "[snapshot s" not in r["message"]:
            lines.append(render(snap))
        if r.get("window_unobservable"):
            lines.append("window_unobservable: the prior window tree is no longer available")
    else:
        lines.append(f"delivered: {r['delivered']}  settled: {r['settled']}")
        if r.get("focus_warning"):
            lines.append("warning: " + r["focus_warning"])
        if r["verdict"] == "delivered-unverified":
            lines.append("The expected result could not be verified. Observe and check.")
        elif r["verdict"] == "changed-unverified":
            lines.append("The window changed, but nothing here confirms the intended effect. "
                         "Read the diff, then observe and check before relying on it.")
    for k in ("added", "removed", "changes", "title_change"):
        if r.get(k):
            lines.append(f"{k}: {r[k]}")
    if r.get("weak_pairing_by_order"):
        lines.append("warning: ambiguous repeated elements were omitted from the identity-based diff")
    lines.append("Call observe(app, title) for fresh element IDs before the next action.")
    return "\n".join(lines)


def _safe_candidates(ax_app):
    """Read all supported window entry points independently.

    AXWindows may be empty or unavailable while AXMainWindow / AXFocusedWindow
    still return a usable window. A failure reading one source must not prevent
    trying the others.
    """
    candidates = []
    try:
        windows = read_attr(ax_app, kAXWindowsAttribute) or []
    except (NoWindow, ElementGone, AXUnavailable, AXFailure):
        windows = []
    for window in windows:
        candidates.append((window, "AXWindows"))

    for attribute, source in (
        (kAXMainWindowAttribute, "AXMainWindow"),
        (kAXFocusedWindowAttribute, "AXFocusedWindow"),
    ):
        try:
            window = read_attr(ax_app, attribute)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            window = None
        if window is not None:
            candidates.append((window, source))
    return candidates


@mcp.tool()
def windows(app: str) -> str:
    """List an app's accessible windows so observe(app, title) can target one."""
    pid = _find_pid(app)
    if pid is None:
        return f"App not running: {app}"

    ax_app = AXUIElementCreateApplication(pid)
    found = []
    for window, source in _safe_candidates(ax_app):
        try:
            role = read_attr(window, "AXRole")
            title = read_attr(window, kAXTitleAttribute)
        except (NoWindow, ElementGone, AXUnavailable, AXFailure):
            continue
        if role == "AXWindow":
            item = {"title": title, "source": source}
            if item not in found:
                found.append(item)

    if not found:
        return f"No accessible windows found for {app}. Nothing was done."
    return "Accessible windows: " + "; ".join(
        f"title={item['title']!r} via {item['source']}" for item in found
    ) + ". Call observe(app, title) for one window."


@mcp.tool()
def observe(app: str, title: str | None = None) -> str:
    """Observe ONE window and issue element IDs only after the tree stabilizes."""
    pid = _find_pid(app)
    if pid is None:
        _state.update(pid=None, app=None, snap=None)
        return f"App not running: {app}"

    # Invalidate old IDs before starting a new observation.
    _state.update(pid=pid, app=app, snap=None)

    try:
        snap = observe_window(pid, title=title)
        snap, stable = settle(
            pid,
            snap,
            tries=8,
            pause=0.2,
            window_title=title,
        )
        if not stable:
            return (
                "Observation could not confirm two matching, sufficiently complete snapshots "
                "of the same process and window. No action-ready snapshot was issued. "
                "Check the server's settle diagnostics before retrying observe(app, title)."
            )
    except (NoWindow, ElementGone, AXUnavailable, AXFailure) as error:
        return (
            f"Cannot observe app={app!r} title={title!r}: {error}. "
            "Call windows(app) to inspect AXWindows, AXMainWindow, and AXFocusedWindow."
        )

    _state.update(pid=pid, app=app, snap=snap)
    note = NOTES.get(app, "")
    return (f"NOTE: {note}\n\n" if note else "") + render(snap)


@mcp.tool()
def select(element_id: str) -> str:
    """Select a uniquely identifiable Finder AXRow through AXSelected."""
    snap, err = _need_snap()
    if err:
        return err

    node = next((item for item in snap.nodes if item.id == element_id), None)
    if node is None:
        return f"REJECTED: {element_id} is not in the latest snapshot. Observe again."
    if node.role != "AXRow":
        return (
            f"REJECTED: select() only supports AXRow elements; "
            f"{element_id} is {node.role}. Nothing was done."
        )

    return _format(
        run_action(
            _state["pid"],
            element_id,
            snap,
            lambda handle: act.select_row(handle, element_id),
            "selected",
            True,
        )
    )


@mcp.tool()
def press(element_id: str) -> str:
    """Press (click) a button/checkbox/etc. by id from the latest observation."""
    snap, err = _need_snap()
    if err:
        return err
    node = next((item for item in snap.nodes if item.id == element_id), None)
    if node is not None and node.role == "AXRow":
        return (
            "AXRow does not support AXPress in this Finder view. "
            "Use select(element_id) instead. Nothing was done."
        )
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press(handle, element_id)))


@mcp.tool()
def set_text(element_id: str, text: str) -> str:
    """Replace the whole value of a text field by id."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.set_value(handle, element_id, text), "value", text))


@mcp.tool()
def focus(element_id: str) -> str:
    """Request accessibility focus for an element without raising its app window."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.focus(handle, element_id), "focused", True))


@mcp.tool()
def type_text(element_id: str, text: str) -> str:
    """Type to an element only when its accessibility focused state is confirmed true."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.type_text(_state["pid"], text), "value",
                              require_focused=True))


@mcp.tool()
def press_key(element_id: str, key: str, modifiers: str = "") -> str:
    """Press a key with optional modifiers, e.g. key='s', modifiers='cmd+shift'.
    Keys: letters a,s,c,v,n,w,z,x, return, tab, space, delete, escape, arrows."""
    snap, err = _need_snap()
    if err:
        return err
    try:
        mods = act.normalize_modifiers(modifiers)
    except ValueError as error:
        return f"Invalid modifiers: {error}"
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], key, mods),
                              require_focused=not bool(mods)))


@mcp.tool()
def scroll(element_id: str, dy: int) -> str:
    """Scroll the app by dy lines (positive = up)."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.scroll(_state["pid"], dy, handle)))


@mcp.tool()
def save(element_id: str) -> str:
    """Save the document with Cmd+S. element_id must be the text area id from the latest observation.
    Verified only if the window title changes (e.g. Untitled -> file name)."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], "s", ("cmd",)),
                              expect_title=True))


if __name__ == "__main__":
    info("server_start", "mcp server starting")
    mcp.run()
