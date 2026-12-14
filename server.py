import asyncio
import functools
import os

from mcp.server.fastmcp import FastMCP
from AppKit import NSWorkspace

from agent.observe import (
    observe_window, render, NoWindow, ElementGone, AXUnavailable, AXFailure,
    is_observed_text, read_attr,
)
from ApplicationServices import (
    AXUIElementCreateApplication,
    kAXWindowsAttribute,
    kAXMainWindowAttribute,
    kAXFocusedWindowAttribute,
    kAXTitleAttribute,
)
from agent.pipeline import fresh_target, full_value, run_action, settle
from agent import act
from agent.guard import Guard
from agent.menu import KEYCODES, opens_dialog, shortcut_items
from agent.document import SavePanelCheck, saved_file_evidence
from agent.log import info
from agent.windows import on_visible_desktop

mcp = FastMCP("mac-ax")

NOTES = {
    "TextEdit": "TextEdit: Cmd+Shift+T switches a document between rich and plain text; a window with font and "
                "style controls is rich text, so use it only then. "
                "TextEdit saves edits to the open file by itself after a while, so if the original must stay "
                "unchanged, make the copy BEFORE editing: press_key 's' with 'cmd+shift' on the text area, "
                "observe, set_text the Name field (it holds '... copy') to the new file name, observe, "
                "confirm(Name field), observe, dismiss(AXPopover). The window now shows the copy: edit it, "
                "then save. The copy is created in the same folder as the original. "
                "To save a new document: save(text area) opens a Save sheet. Check that its 'Where:' pop-up "
                "shows the wanted folder; if not, pick it from that pop-up, or stop and report. "
                "A path typed in the name field does not choose a folder. set_text the name field, observe, "
                "press Save, then check that the file path in the evidence is the one that was asked for.",
    "Finder": "Finder: files are pasted into the folder that is OPEN, not into one that is only selected. To move a "
              "file: select its row, press_key 'c' with 'cmd' on the list, select the row of the target folder, open "
              "it with press_key 'down' with 'cmd' on the list, then press_key 'v' with 'cmd+option' on the list, "
              "which moves the file here. Observe that it is there. press_key '[' with 'cmd' goes back. "
              "To rename a file: select its row, press_key 'return' on the list, observe, set_text the name field, "
              "observe, press_key 'return' on that field.",
}

_state = {"pid": None, "app": None, "snap": None}
guard = Guard()
_one_at_a_time = asyncio.Lock()
READ_CHARS = 2000  # how much text one read_text call returns
APPROVAL_SECONDS = 90  # the harness gives up earlier; this is for a client that never answers
APPROVAL_FORM = {
    "type": "object",
    "properties": {"approve": {"type": "boolean", "description": "Allow this action once"}},
    "required": ["approve"],
}


async def _person_approves(decision):
    """Ask the person through the MCP client. No answer, an error and a client that cannot ask all mean no."""
    try:
        context = mcp.get_context()
        async with asyncio.timeout(APPROVAL_SECONDS):
            answer = await context.session.elicit_form(decision.question(), APPROVAL_FORM, context.request_id)
        approved = answer.action == "accept" and (answer.content or {}).get("approve") is True
        info("guard_answer", "approved" if approved else "refused", what=decision.what)
        return approved
    except Exception as problem:  # TimeoutError too
        info("guard_answer", "nobody could be asked, so it is refused", what=decision.what, problem=repr(problem))
        return False


async def _refusal(tool, args):
    """None when this call may go ahead, else the text that tells the model why it may not."""
    reading = tool in ("windows", "observe")
    pid, snap = (_find_pid(args["app"]), None) if reading else (_state["pid"], _state["snap"])
    if pid is None or (snap is None and not reading):
        return None  # the tool says so itself and does nothing

    def decide():
        return guard.app(pid) if reading else guard.action(tool, args, pid, snap)

    decision = decide()
    if decision.kind == "allow":
        return None
    if decision.kind == "never":
        info("guard_never", "forbidden", tool=tool, what=decision.what)
        return (f"REJECTED: the agent may never {decision.what}. Nothing was done. No approval can change this. "
                "Do not look for another way; leave it to the person and say so.")
    if not reading:
        stale = fresh_target(pid, args["element_id"], snap)[2]
        if stale is not None:
            return _format(stale)  # do not ask the person about a window that has changed
    if guard.refusals < guard.MAX_REFUSALS and await _person_approves(decision):
        if decide() != decision:
            return "REJECTED: what the person approved has changed meanwhile. Nothing was done. Observe again."
        guard.approved(pid, tool)
        return None
    guard.refusals += 1
    return (f"REJECTED: this needs the person's approval and did not get it: {decision.what}. Nothing was done. "
            "Do not look for another way to the same result. Do the rest of the task, or stop and report it.")


def guarded(tool):
    """Publish a tool so that the guard decides before every call. Returns the plain tool, which the tests call."""
    @functools.wraps(tool)
    async def checked(**args):
        async with _one_at_a_time:  # no other call may slip in while the person is being asked
            return await _refusal(tool.__name__, args) or tool(**args)

    mcp.tool()(checked)
    return tool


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
        if r.get("evidence"):
            lines.append("evidence: " + r["evidence"])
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
    if r.get("list_scrolled"):
        lines.append("note: a list now shows other rows than before; a row listed as added or removed "
                     "may only have moved into or out of view")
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


@guarded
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


@guarded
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


@guarded
def read_text(element_id: str, start: int = 0) -> str:
    """Read the full text of an element whose value observe shortens to "...(+N chars)". Changes nothing.
    Returns up to 2000 characters from position start (0 is the first) and the total length. If there is more,
    call it again with the start it names. The element ids stay valid."""
    snap, err = _need_snap()
    if err:
        return err
    node = _node(snap, element_id)
    if node is None:
        return f"REJECTED: {element_id} is not in the latest snapshot. Nothing was read. Observe again."
    text = full_value(snap, node)
    if text is None:
        return f"REJECTED: {element_id} has no text that can be read now. Nothing was read. Observe again."
    if not is_observed_text(snap, node, text):
        return (f"REJECTED: the text of {element_id} changed since the last observation, so it is not shown. "
                "Observe again, then read it from the start.")
    if start < 0 or start > len(text) or (start == len(text) and text):
        return f"REJECTED: start={start} is outside the text of {element_id}, which has {len(text)} characters."
    end = min(start + READ_CHARS, len(text))
    more = f"There is more: call read_text with start={end}." if end < len(text) else "This is the end of the text."
    return (f"{element_id}: {end - start} characters from position {start}, of {len(text)} in total. {more} "
            f"Everything below this line is the text.\n{text[start:end]}")


@guarded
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


@guarded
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
    # Only a Save sheet's own button gets the file check; any other press stays unverified.
    in_save_sheet = (node is not None and node.identifier == "OKButton" and node.title == "Save")
    if not in_save_sheet:
        return _format(run_action(_state["pid"], element_id, snap,
                                  lambda handle: act.press(handle, element_id)))
    check = SavePanelCheck(snap)

    def deliver(handle):
        check.remember(snap)
        return act.press(handle, element_id)

    return _format(run_action(_state["pid"], element_id, snap, deliver, post_check=check.evidence))


@guarded
def set_text(element_id: str, text: str) -> str:
    """Replace the WHOLE value of a text field by id. To change or add only part of a text, use replace_text."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.set_value(handle, element_id, text), "value", text))


@guarded
def replace_text(element_id: str, old: str, new: str) -> str:
    """Change one part of a text and keep everything else exactly as it is, including line breaks.
    old must occur exactly once in the element's full text, also in any part the tree shortens. To add
    text, use a nearby piece as old and repeat it in new. Verified only if the whole text is as expected."""
    snap, err = _need_snap()
    if err:
        return err
    node = _node(snap, element_id)
    before = None if node is None else full_value(snap, node)
    if before is None:
        return f"REJECTED: {element_id} has no readable text in the latest snapshot. Nothing was done."
    if not old or old == new:
        return "REJECTED: old must not be empty or the same as new. Nothing was done."
    # Counts overlapping matches too: "aa" occurs twice in "aaa".
    found = sum(before.startswith(old, i) for i in range(len(before)))
    if found != 1:
        return (f"REJECTED: old occurs {found} times in {element_id}; it must occur exactly once. Nothing was "
                "done. Check the text, or include more of the text around it.")
    wanted = before.replace(old, new)

    def deliver(handle):
        # The text may have changed since it was read; writing would then undo someone's edit.
        return read_attr(handle, "AXValue") == before and act.set_value(handle, element_id, wanted)

    return _format(run_action(_state["pid"], element_id, snap, deliver, "value", wanted))


@guarded
def focus(element_id: str) -> str:
    """Request accessibility focus for an element without raising its app window."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.focus(handle, element_id), "focused", True))


@guarded
def type_text(element_id: str, text: str) -> str:
    """Type to an element only when its accessibility focused state is confirmed true."""
    snap, err = _need_snap()
    if err:
        return err
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.type_text(_state["pid"], text), "value",
                              require_focused=True, typed=text))


@guarded
def press_key(element_id: str, key: str, modifiers: str = "") -> str:
    """Press a key with optional modifiers, e.g. key='s', modifiers='cmd+shift'.
    Keys: letters, digits, return, tab, space, delete, escape, arrows. A shortcut gives the window
    background keyboard focus first; it is refused if its menu command stays disabled."""
    snap, err = _need_snap()
    if err:
        return err
    key = key.strip().lower()
    if key not in KEYCODES:
        return f"REJECTED: unknown key {key!r}. Nothing was done."
    try:
        mods = act.normalize_modifiers(modifiers)
    except ValueError as error:
        return f"REJECTED: {error}. Nothing was done."
    # Shift alone is typing, not a shortcut.
    shortcut = any(mod != "shift" for mod in mods)
    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], key, mods),
                              require_focused=not shortcut,
                              prepare=_shortcut_preparation(key, mods) if shortcut else None))


def _shortcut_preparation(key, mods):
    return lambda live: act.prepare_shortcut(
        _state["pid"], live.handles[live.nodes[0].id], live.window_identity, key, mods)


def _same_index(element_id, live):
    """This element's id in `live`, which run_action has already found equal to the model's snapshot."""
    return f"s{live.version}:{element_id.rsplit(':', 1)[1]}"


def _node(snap, element_id):
    return next((node for node in snap.nodes if node.id == element_id), None)


@guarded
def confirm(element_id: str) -> str:
    """Commit a text field, as Return would, e.g. the Name field of TextEdit's rename popover.
    Verified only if the window title changes to the field's text."""
    snap, err = _need_snap()
    if err:
        return err
    node = _node(snap, element_id)
    if node is not None and node.role not in ("AXTextField", "AXComboBox"):
        return f"REJECTED: confirm() works on text fields; {element_id} is {node.role}. Nothing was done."
    result = run_action(_state["pid"], element_id, snap,
                        lambda handle: act.perform(handle, element_id, "AXConfirm"), expect_title=True)
    if result["verdict"] == "verified":
        title = str(result["title_change"][1])
        if node.value not in (title, title.rsplit(".", 1)[0]) and str(node.value).rsplit(".", 1)[0] != title:
            result["verdict"] = "changed-unverified"
    return _format(result)


@guarded
def dismiss(element_id: str) -> str:
    """Close an open AXPopover by its id, after confirming anything in it. Verified only if it is gone."""
    snap, err = _need_snap()
    if err:
        return err
    node = _node(snap, element_id)
    if node is not None and node.role != "AXPopover":
        return f"REJECTED: dismiss() works on an AXPopover; {element_id} is {node.role}. Nothing was done."
    result = run_action(_state["pid"], element_id, snap,
                        lambda handle: act.perform(handle, element_id, "AXCancel"))
    after = result.get("snapshot")
    if (result.get("delivered") and result.get("settled") and after is not None
            and not any(item.role == "AXPopover" for item in after.nodes)):
        result.update(verdict="verified", evidence="no popover is open any more")
    return _format(result)


@guarded
def scroll(element_id: str, dy: int) -> str:
    """Scroll the list or text containing this element by dy lines: negative = down, positive = up.
    A long list shows only the rows in view ("rows 1-19 of 42"); scroll it to reach the others."""
    snap, err = _need_snap()
    if err:
        return err
    if dy == 0:
        return "REJECTED: dy must not be 0. Nothing was done."
    move = act.Scroll(dy)
    return _format(run_action(_state["pid"], element_id, snap, move.deliver,
                              prepare=lambda live: move.prepare(live.handles[_same_index(element_id, live)]),
                              post_check=move.evidence))


@guarded
def save(element_id: str) -> str:
    """Save the document with Cmd+S. element_id must be the text area id from the latest observation.
    Verified only if the window's file on disk holds exactly the window's text (plain text only).
    A document that was never saved opens a Save sheet instead, and is not saved until that is finished."""
    snap, err = _need_snap()
    if err:
        return err
    has_file = False

    def prepare(live):
        nonlocal has_file
        problem = _shortcut_preparation("s", ("cmd",))(live)
        if problem:
            return problem
        # Read the menu only now: before this, it can describe another document or none.
        has_file = not opens_dialog(shortcut_items(_state["pid"], "s", ("cmd",)))
        if not has_file and not on_visible_desktop(_state["pid"], live.handles[live.nodes[0].id]):
            return ("this document was never saved, so saving opens a Save sheet, and macOS keeps its Save "
                    "button disabled while the window is on another desktop or behind a full-screen app. "
                    "Tell the person to leave full screen or move the window to the visible desktop")
        return None

    return _format(run_action(_state["pid"], element_id, snap,
                              lambda handle: act.press_key(_state["pid"], "s", ("cmd",)),
                              prepare=prepare,
                              post_check=lambda live: saved_file_evidence(live) if has_file else None))


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("REFUSED: never run the agent as root or with sudo.")
    info("server_start", "mcp server starting")
    mcp.run()
