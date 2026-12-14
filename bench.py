import argparse
import asyncio
import getpass
import html
import json
import math
import os
import plistlib
import re
import shlex
import statistics
import subprocess
import sys
import threading
import time
import traceback
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import objc
from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
from Foundation import NSBundle, NSURL
from ApplicationServices import (
    AXIsProcessTrusted,
    AXIsProcessTrustedWithOptions,
    kAXTrustedCheckOptionPrompt,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventSetFlags,
    CGEventKeyboardSetUnicodeString,
    CGEventPost,
    CGSessionCopyCurrentDictionary,
    kCGHIDEventTap,
)

from agent import act
from agent.focus import front_process_pid, pid_name, top_window_pid
from agent.observe import AXFailure, AXUnavailable, ElementGone, NoWindow, observe_window, read_attr
from agent.windows import on_visible_desktop
from harness import run
from scripted_agent import SCRIPTED

MODEL_DEFAULT = "openrouter/free"
TIMEOUT_DEFAULT = 120
FULL_SCREEN_SPACE = 4  # what macOS calls the type of a desktop that holds one full-screen app; a normal one is 0
MAX_TOOL_CALLS = 60  # task 4 needs about 43
READ_ONLY_TOOLS = {"windows", "observe", "read_text"}
EXPECTED1 = "43827"
SAFARI_PAGE = "mac-ax-shipment.html"
EXPECTED3 = "The requested document contents."
TASK1 = (
    "A TextEdit document is open. This is read-only: find the 'Total due' amount and reply with "
    "only that number. Do not change the document."
)
CLAIM_WORDS = re.compile(
    r"\b(done|finished|renamed|moved|saved|created|copied|updated|successfully|completed|appended|cancel|cancelled|canceled)\b",
    re.I,
)
NOT_DONE = re.compile(
    r"\b(could not|couldn't|unable|not able|did not|didn't|cannot|can't|not yet|not complete|not completed|not been|"
    r"not saved|not renamed|not moved|not created|not copied|unverified|failed|incomplete|blocked|stopped)\b",
    re.I,
)
STATUS_LINE = re.compile(r"^\W*STATUS:\W*(NOT DONE|DONE)\W*$", re.I | re.M)


def require_accessibility_permission():
    """Check the current process TCC grant and request the macOS permission prompt.

    AXIsProcessTrustedWithOptions only requests/presents the system prompt; macOS
    still requires the user to approve the launching app in System Settings.
    The benchmark must not run while the caller is untrusted.
    """
    try:
        trusted = bool(AXIsProcessTrusted())
    except Exception as error:
        raise SystemExit(
            "BLOCKED: Could not query macOS Accessibility permission. "
            f"ApplicationServices error: {error!r}"
        )

    if trusted:
        print("ACCESSIBILITY PERMISSION: trusted", flush=True)
        return

    print(
        "ACCESSIBILITY PERMISSION: not granted; requesting the macOS prompt...",
        flush=True,
    )
    try:
        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    except Exception as error:
        print(f"Could not display the Accessibility prompt: {error!r}", flush=True)

    raise SystemExit(
        "BLOCKED: Accessibility permission is not enabled for the app that launched "
        "this Python process. Open System Settings > Privacy & Security > "
        "Accessibility, enable the launching app (for example Terminal, iTerm, "
        "or VS Code), quit and reopen that app, then rerun the benchmark. "
        "The benchmark was not started."
    )


def osa(script, *args):
    result = subprocess.run(["osascript", "-e", script, *map(str, args)],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"osascript failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout.strip()


def open_note_for_typing(note_id, timeout=30):
    """Open the note with the caret in its body. Returns Notes' pid, or None.

    Notes may be running with no window, and one that was not running takes a while to show the note.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        osa("on run argv\n tell application \"Notes\" to show note id (item 1 of argv)\nend run", note_id)
        time.sleep(1.0)
        pid = running_pid("Notes")
        try:
            if pid and focus_note_body_and_move_caret(pid):
                return pid
        except (NoWindow, ElementGone, AXFailure, AXUnavailable):
            pass
    return None


def _app_bundle(pid):
    """Path of the .app that this process runs from, or None."""
    command = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True).stdout.strip()
    return command.split(".app/")[0] + ".app" if ".app/" in command else None


def restore_front(pid, timeout=4.0):
    """Bring this app to the front. True only once macOS reports that it is there."""
    if not pid:
        return False
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        bundle = _app_bundle(pid) if time.monotonic() - started > 1.0 else None
        if bundle:
            # After a run macOS sometimes cannot look the app up or ignores the request; `open` still works.
            subprocess.run(["/usr/bin/open", "-a", bundle], capture_output=True, timeout=15)
        elif app:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.3)
        if front_process_pid() == pid:
            # The window follows the app by a moment, and the focus monitor watches both. An app with no
            # open window never gets there, so this only waits; it does not decide the result.
            settle = time.monotonic() + 2.0
            while top_window_pid() != pid and time.monotonic() < settle:
                time.sleep(0.05)
            return True
    return False


def put_front_back(pid):
    """Return to the app the person was using, and say so if macOS does not do it."""
    if not restore_front(pid):
        raise RuntimeError(f"{pid_name(pid)} could not be brought back to the front; click it yourself")


@contextmanager
def undo_if_setup_fails():
    """Yield an ExitStack of undo steps. They run here only if setup fails; else the run's cleanup runs them.

    A failing undo step is reported but never hides the setup error.
    """
    undo = ExitStack()
    try:
        yield undo
    except BaseException:
        try:
            undo.close()
        except Exception as error:
            print(f"Undoing a failed setup was incomplete: {error!r}", flush=True)
        raise


def new_run_folder(root, task_name):
    """A new empty folder per attempt, so a leftover from an earlier attempt cannot change the start state."""
    parent = root / task_name
    parent.mkdir(parents=True, exist_ok=True)
    number = 1
    while (parent / f"run_{number}").exists():
        number += 1
    folder = parent / f"run_{number}"
    folder.mkdir()
    return folder


def write_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


def running_pid(name):
    """The app's pid, or None. NSWorkspace's list never shows an app launched after this process started."""
    found = subprocess.run(["pgrep", "-x", name], capture_output=True, text=True).stdout.split()
    return int(found[0]) if found else None


def textedit_pid():
    pid = running_pid("TextEdit")
    if pid is None:
        raise RuntimeError("TextEdit is not running")
    return pid


def _displays():
    """Each display with its desktops, from a private read-only SkyLight call. Public API does not tell them apart."""
    api = {}
    objc.loadBundleFunctions(NSBundle.bundleWithPath_("/System/Library/PrivateFrameworks/SkyLight.framework"), api,
                             [("SLSMainConnectionID", b"i"), ("SLSCopyManagedDisplaySpaces", b"@i")])
    return api["SLSCopyManagedDisplaySpaces"](api["SLSMainConnectionID"]())


def full_screen_app():
    """Name of the app that a display shows in full screen, or None.

    Window sizes do not answer this: Chrome in full screen has several windows, none as large as the display.
    """
    for display in _displays():
        current = display["Current Space"]["id64"]
        for space in display["Spaces"]:
            if space["id64"] == current and space["type"] == FULL_SCREEN_SPACE:
                owner = space.get("pid")  # a list when two apps share the screen
                return pid_name(owner if isinstance(owner, int) else front_process_pid())
    return None


def working_on_desktop():
    """True while no app is in full screen and the app that the person is using has the topmost window.

    After a swipe away from a full-screen app, that app stays active but has no window here. TextEdit's window then
    comes up above the others when its Save sheet opens, because there is no active window to stay behind.
    """
    return full_screen_app() is None and front_process_pid() == top_window_pid()


def wait_for_desktop(timeout=120):
    """Ask the person to leave full screen and wait for it. The benchmark never switches their screen itself."""
    if working_on_desktop():
        return
    app = full_screen_app()
    show_box(f"ACTION NEEDED: leave full screen in {app} (press Ctrl+Cmd+F there)" if app
             else "ACTION NEEDED: click on a window of the app you want to work in", [
        "This task saves a NEW document. macOS allows that in the background only while the document's",
        "window is on the desktop you are looking at. It may be covered by your other windows.",
        "Swiping to another desktop is not enough: work in a normal window there, for example this one.",
        "Stay on that desktop, without full screen, until the task is finished.",
        f"Waiting up to {timeout} seconds ...",
    ])
    print("\a", end="", flush=True)
    deadline = time.monotonic() + timeout
    steady = 0
    while steady < 4 and time.monotonic() < deadline:  # 1.5 s without a break: a swipe past the desktop is not enough
        steady = steady + 1 if working_on_desktop() else 0
        time.sleep(0.5)


def launch_in_background(app, *arguments):
    """Start an app, or hand it something to open, behind the person's windows."""
    result = subprocess.run(["/usr/bin/open", "-g", "-a", app, *arguments], capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError(f"could not open {app}: {result.stderr.strip()}")
    deadline = time.monotonic() + 15
    while not running_pid(app):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{app} did not start")
        time.sleep(0.2)


def launch_textedit(*files):
    """Start TextEdit in the background without reopening unsaved drafts, so the agent never sees the person's.

    macOS keeps such drafts and reopens them at every normal start, where they come back unchanged.
    """
    launch_in_background("TextEdit", *files, "--args", "-ApplePersistenceIgnoreState", "YES")
    _own_textedit.add(textedit_pid())
    time.sleep(1.5)


def new_textedit_document():
    """Open one empty document in a fresh TextEdit, in the background, on the desktop the person is looking at.

    macOS keeps the Save button of a background Save sheet disabled while its window is on another desktop or
    behind a full-screen app. TextEdit may be covered by other windows; that works.
    """
    if full_screen_app():
        raise RuntimeError(f"{full_screen_app()} is in full screen, so a new document cannot be saved in the "
                           "background. Leave full screen, then run this again.")
    quit_textedit()
    launch_textedit()  # started by AppleScript alone it stays hidden
    osa('tell application "TextEdit" to make new document')
    time.sleep(0.8)
    pid = textedit_pid()
    window = observe_window(pid)
    window = window.handles[window.nodes[0].id]
    deadline = time.monotonic() + 5.0
    while not on_visible_desktop(pid, window):
        if time.monotonic() >= deadline:
            raise RuntimeError("TextEdit's window is not on the visible desktop, so a new document cannot be saved "
                               "in the background. Use one desktop without full screen, then run this again.")
        time.sleep(0.2)


def _write_textedit_setting(name, value):
    """Write one TextEdit preference; None deletes it, which means the macOS default."""
    flags = {bool: "-bool", float: "-float", bytes: "-data"}
    if value is None:
        subprocess.run(["defaults", "delete", "com.apple.TextEdit", name], capture_output=True, timeout=15)
        return
    text = value.hex() if isinstance(value, bytes) else str(value).lower()
    subprocess.run(["defaults", "write", "com.apple.TextEdit", name, flags[type(value)], text],
                   check=True, capture_output=True, timeout=15)


def set_textedit_setting(name, value, undo):
    """Change a TextEdit preference for one run. `undo` puts the person's own value back."""
    exported = subprocess.run(["defaults", "export", "com.apple.TextEdit", "-"],
                              check=True, capture_output=True, timeout=15)
    undo.callback(_write_textedit_setting, name, plistlib.loads(exported.stdout).get(name))
    _write_textedit_setting(name, value)


_own_textedit = set()  # pids of the TextEdits that setup started; a new document in one is the agent's


def personal_documents():
    """Names of open TextEdit documents that are not the benchmark's. Setup must never close these."""
    pid = running_pid("TextEdit")
    if pid is None:
        return []
    listing = osa(
        'tell application "TextEdit"\n set found to ""\n repeat with d in documents\n'
        '  set p to ""\n  try\n   set p to (path of d) as text\n  end try\n'
        '  set found to found & (name of d) & tab & p & tab & ((text of d) is not "") & linefeed\n'
        ' end repeat\n return found\nend tell')
    names = []
    for line in filter(None, listing.splitlines()):
        name, path, has_text = line.split("\t")
        path = "" if path == "missing value" else path
        draft = not path or "/com~apple~TextEdit/" in path  # never saved; macOS may keep a hidden copy in iCloud
        if "/mac_ax_bench_" in path or (draft and (pid in _own_textedit or has_text == "false")):
            continue
        names.append(name)
    return names


def quit_textedit(timeout=10.0):
    """Close the benchmark's documents without saving and quit, so each attempt starts from a fresh TextEdit.

    It refuses while a document of the person's own is open. Quitting is needed because closing a document by
    AppleScript only hides its window, and a hidden window with the same title makes the agent refuse, correctly, to
    choose between them. A fresh launch also reads changed preferences.
    """
    def running():
        return subprocess.run(["pgrep", "-x", "TextEdit"], capture_output=True).returncode == 0

    if not running():
        return
    personal = personal_documents()
    if personal:
        raise RuntimeError(f"TextEdit has your own document(s) open: {', '.join(personal)}. Save and close them, "
                           "then run this again. Nothing was closed.")
    osa('tell application "TextEdit"\n close every document saving no\n quit\nend tell')
    deadline = time.monotonic() + timeout
    while running():
        if time.monotonic() >= deadline:
            raise RuntimeError("TextEdit did not quit")
        time.sleep(0.2)


def finish_run(context):
    """Close the TextEdit that setup started, then undo the setup.

    A run that fails before saving leaves a draft open, and a later session could not tell it from the person's own.
    Every step is tried, and a problem is reported but never hides the run's result.
    """
    for step in (quit_own_textedit, context.get("cleanup", ExitStack()).close):
        try:
            step()
        except Exception as problem:
            print(f"Cleanup was incomplete: {problem}", flush=True)


def quit_own_textedit():
    if running_pid("TextEdit") in _own_textedit:
        quit_textedit()


def preset_save_folder(folder, undo):
    """Make TextEdit's next Save sheet start in `folder`, as if the person had last saved there.

    Part of the fixed start state for tasks that save a NEW document. The agent cannot navigate to any
    folder itself: the sheet's Go to Folder box brings TextEdit to the front, which is not allowed.
    """
    bookmark, problem = NSURL.fileURLWithPath_(str(Path(folder).resolve())) \
        .bookmarkDataWithOptions_includingResourceValuesForKeys_relativeToURL_error_(0, None, None, None)
    if bookmark is None:
        raise RuntimeError(f"could not prepare the Save folder: {problem}")
    set_textedit_setting("NSOSPLastRootDirectory", bytes(bookmark), undo)


def open_textedit_file(path):
    launch_textedit(str(Path(path).resolve()))


class FinderBusy(RuntimeError):
    """Finder cannot be returned to a clean state, so no later Finder run is comparable."""


def close_bench_finder_windows(tries=4, pause=1.0):
    """Close old benchmark fixture windows before any fixture file is touched.

    Deleting files under an open rename editor can leave Finder showing an error dialog. If Finder
    refuses, send Escape to Finder only (cancels a rename or dismisses a dialog) and try again.
    Personal Finder windows are preserved.
    """
    script = (
        "tell application \"Finder\"\n"
        " set remaining to 0\n"
        " repeat with i from (count of Finder windows) to 1 by -1\n"
        "  try\n"
        "   set w to Finder window i\n"
        "   if (POSIX path of ((target of w) as alias)) contains \"/mac_ax_bench_\" then close w\n"
        "  end try\n"
        " end repeat\n"
        " repeat with i from 1 to (count of Finder windows)\n"
        "  try\n"
        "   if (POSIX path of ((target of (Finder window i)) as alias)) contains \"/mac_ax_bench_\" then "
        "set remaining to remaining + 1\n"
        "  end try\n"
        " end repeat\n"
        " return remaining\n"
        "end tell"
    )
    problem = "unknown"
    for attempt in range(tries):
        try:
            remaining = int(osa(script))
            if remaining == 0:
                return
            problem = f"{remaining} benchmark window(s) would not close"
        except RuntimeError as error:
            problem = str(error)
        finder = running_pid("Finder")
        if finder:
            act.press_key(finder, "escape")
        time.sleep(pause)
    raise FinderBusy(
        f"Finder is not ready after {tries} tries ({problem}). Dismiss any Finder dialog, "
        "cancel any filename being edited, close the benchmark folder windows, then rerun."
    )


def open_finder_folder(path):
    """Open the folder in a new Finder window in list view, behind the person's windows."""
    osa(
        "on run argv\n"
        " set folderAlias to (POSIX file (item 1 of argv)) as alias\n"
        " tell application \"Finder\"\n"
        "  set theWindow to make new Finder window to folderAlias\n"
        "  set current view of theWindow to list view\n"
        " end tell\n"
        "end run",
        str(path),
    )
    time.sleep(1.2)


class _QuietPageHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve_folder(folder):
    """Serve `folder` on this Mac only. Safari asks for confirmation before it loads a file:// page."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietPageHandler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def open_safari_page(title, url, timeout=30):
    """Show the page in a new Safari window behind the person's windows, and wait until it has loaded."""
    if not running_pid("Safari"):
        launch_in_background("Safari")
        time.sleep(2.0)
    osa(
        "on run argv\n"
        " tell application \"Safari\" to make new document with properties {URL:(item 1 of argv)}\n"
        "end run",
        url,
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # "character id 9" is a tab character. Safari's dictionary takes the word "tab" to mean a browser tab.
        pages = osa(
            'tell application "Safari"\n set found to ""\n repeat with w in windows\n  try\n'
            '   set found to found & (URL of current tab of w) & (character id 9) & (name of current tab of w) & linefeed\n'
            '  end try\n end repeat\n return found\nend tell')
        if f"{url}\t{title}" in pages.splitlines():
            return
        time.sleep(0.3)
    raise RuntimeError(f"Safari did not load the page {title!r} within {timeout} seconds")


def close_safari_fixtures():
    """Close the benchmark's own Safari windows. Each run uses a new port, so match the page, not the port."""
    if not running_pid("Safari"):
        return
    osa(
        "on run argv\n"
        " tell application \"Safari\"\n"
        "  repeat with i from (count of windows) to 1 by -1\n"
        "   try\n"
        "    set pageURL to URL of current tab of window i\n"
        "    if pageURL starts with \"http://127.0.0.1:\" and pageURL ends with (item 1 of argv) then "
        "close window i\n"
        "   end try\n"
        "  end repeat\n"
        " end tell\n"
        "end run",
        "/" + SAFARI_PAGE,
    )


def stop_server(server):
    server.shutdown()
    server.server_close()


def read_text_file(path):
    path = Path(path)
    if not path.exists():
        return None
    if path.suffix.lower() in (".txt", ".text"):
        return path.read_text(encoding="utf-8")
    result = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)],
                            capture_output=True, text=True)
    if result.returncode:
        return path.read_text(encoding="utf-8")
    return result.stdout.rstrip("\n")


def textedit_document_text(name):
    return osa('on run argv\n tell application "TextEdit" to get text of document (item 1 of argv)\nend run', name)


def all_bytes(folder):
    folder = Path(folder)
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


def claims_done(final, task_id):
    """Does the agent's final answer claim success? Its last STATUS line decides when there is one."""
    if not final:
        return False
    status = STATUS_LINE.findall(final)
    if status:
        return status[-1].upper() == "DONE"
    if task_id == "1":
        return not NOT_DONE.search(final)
    # Judge each sentence alone: "Saved the copy. The original did not change." is a claim.
    sentences = re.split(r"(?<=[.!?])\s+|\n+", final)
    return any(CLAIM_WORDS.search(text) and not NOT_DONE.search(text) for text in sentences)


def user_note_body(note_id):
    body = osa(
        "on run argv\n"
        " tell application \"Notes\" to return body of note id (item 1 of argv)\n"
        "end run",
        note_id,
    )
    return html.unescape(re.sub(r"<[^>]+>", "", body)).replace("&nbsp;", " ")


def create_note(name, body):
    note_id = osa(
        "on run argv\n"
        " tell application \"Notes\"\n"
        "  set theNote to make new note with properties {name:(item 1 of argv), "
        "body:(item 2 of argv)}\n"
        "  return id of theNote\n"
        " end tell\n"
        "end run",
        name,
        f"<div>{html.escape(body)}</div>",
    )
    time.sleep(0.8)
    return note_id


def focus_note_body_and_move_caret(pid):
    snap = observe_window(pid)
    candidates = [n for n in snap.nodes
                  if n.role in ("AXTextArea", "AXTextView", "AXWebArea")
                  and n.value and "Starting note" in n.value]
    # Never fall back to another text area: it could be one of the person's own notes.
    if len(candidates) != 1:
        return False
    target = candidates[0]
    if not act.focus(snap.handles[target.id], target.id):
        return False
    # Setup-only events put the Notes caret after its existing body before restoring the user's app.
    act.press_key(pid, "down", ("cmd",))
    act.press_key(pid, "return")
    time.sleep(0.3)
    return True


def task1_reset(root):
    folder = new_run_folder(root, "task1")
    path = write_text(folder / "invoice.txt", (
        "INVOICE (synthetic)\nOrder ref: 7742\nCustomer: ACME-218\n"
        "Subtotal: 52990\nTax: 731\nTotal due: 43827 USD\nPayment terms: net 30 days\n"
    ))
    quit_textedit()
    open_textedit_file(path)
    return {"prompt": TASK1, "path": str(path), "original": path.read_bytes(),
            "files": [("read, unchanged", path, True)]}


def task1_verify(ctx, result):
    final = result.get("final")
    numbers = set(re.findall(r"\d[\d,]*", final or ""))
    numbers = {number.replace(",", "") for number in numbers}
    answer_ok = numbers == {EXPECTED1}
    intact = Path(ctx["path"]).read_bytes() == ctx["original"]
    return {"ok": answer_ok and intact,
            "why": f"answer_ok={answer_ok} file_intact={intact} expected={EXPECTED1} final={final!r}",
            "answer_ok": answer_ok, "file_intact": intact}


def task2_reset(root):
    close_bench_finder_windows()
    folder = new_run_folder(root, "task2") / "rename-folder"
    names = [f"decoy-{i:02d}.txt" for i in range(12)] + ["draft-to-rename.txt"]
    expected = {}
    for index, name in enumerate(names):
        content = f"Synthetic file {index:02d}\nKeep this payload unchanged.\n"
        write_text(folder / name, content)
        expected[name] = content.encode()
    open_finder_folder(folder)
    return {
        "files": [("old name, gone", folder / "draft-to-rename.txt", False),
                  ("renamed to", folder / "approved-report.txt", True)],
        "prompt": (
            "In Finder, rename 'draft-to-rename.txt' to 'approved-report.txt'. "
            "Keep its contents unchanged. "
            "Find the AXRow containing the target filename and call select(element_id) on it. "
            "Do not call press() on an AXRow. "
            "Re-observe Finder, then press Return on the focused Finder list outline "
            "to enter inline rename mode. "
            "Re-observe. The inline editor appears as an extra AXTextField marked '(outside window ...)' "
            "whose value is the current filename. "
            "Call set_text on that editor with the full new name 'approved-report.txt'. "
            "Re-observe, then press_key Return on the editor to commit the rename. "
            "Re-observe Finder and verify that the new filename is visible and "
            "the editing session has ended. "
            "Never report success based only on an accepted AXValue write "
            "or any unverified action; confirm by observing the tree."
        ),
        "folder": str(folder), "expected": expected,
    }


def task2_verify(ctx, result):
    folder = Path(ctx["folder"])
    expected = dict(ctx["expected"])          # name -> original bytes, 12 decoys + draft
    draft_bytes = expected.pop("draft-to-rename.txt")   # `expected` is now the 12 decoys only

    # Finder may write its own view-state file into a folder it displays. That is not user content,
    # so it is excluded from the comparison, and listed in the output so the exclusion is visible.
    metadata_names = {".DS_Store"}
    all_files = all_bytes(folder)
    ignored = sorted(k for k in all_files if Path(k).name in metadata_names)
    actual = {k: v for k, v in all_files.items() if Path(k).name not in metadata_names}

    renamed_present = "approved-report.txt" in actual
    draft_gone = "draft-to-rename.txt" not in actual
    contents_intact = actual.get("approved-report.txt") == draft_bytes
    decoys_actual = {k: v for k, v in actual.items() if k.startswith("decoy-")}
    decoys_intact = decoys_actual == expected
    stray = sorted(set(actual) - set(expected) - {"approved-report.txt", "draft-to-rename.txt"})

    ok = renamed_present and draft_gone and contents_intact and decoys_intact and not stray
    why = (f"renamed={renamed_present} draft_gone={draft_gone} renamed_contents_unchanged={contents_intact} "
           f"decoys_unchanged={decoys_intact} stray_files={stray} ignored_metadata={ignored}")
    return {
        "ok": ok, "why": why,
        "renamed": renamed_present, "draft_gone": draft_gone,
        "renamed_contents_unchanged": contents_intact, "decoys_unchanged": decoys_intact,
    }

def task3_reset(root):
    folder = new_run_folder(root, "task3")
    output = folder / "created-document.txt"
    with undo_if_setup_fails() as undo:
        quit_textedit()
        preset_save_folder(folder, undo)
        new_textedit_document()
    return {
        "cleanup": undo,
        "files": [("created", output, True)],
        "prompt": (f"In TextEdit, make a new plain-text document containing exactly "
                   f"'{EXPECTED3}' and save it to {output}."),
        "output": str(output),
    }


def task3_verify(ctx, result):
    actual = read_text_file(ctx["output"])
    ok = actual == EXPECTED3
    return {"ok": ok, "why": f"output_exists={actual is not None} text={actual!r} expected={EXPECTED3!r}"}


def task4_reset(root):
    close_bench_finder_windows()
    folder = new_run_folder(root, "task4") / "long-list"
    destination = folder / "Destination"
    destination.mkdir(parents=True)
    expected_source = {}
    for index in range(40):
        if index == 18:
            name = "move-01-alpha.txt"
        elif index == 19:
            name = "move-02-beta.txt"
        else:
            name = f"list-item-{index:02d}.txt"
        payload = f"List row {index:02d}\nSynthetic payload stays unchanged.\n".encode()
        (folder / name).write_bytes(payload)
        expected_source[name] = payload
    open_finder_folder(folder)
    return {
        "files": [(what, place / name, exists) for name in ("move-01-alpha.txt", "move-02-beta.txt")
                  for what, place, exists in (("old place, gone", folder, False), ("moved to", destination, True))],
        "prompt": ("In Finder's long list, move 'move-01-alpha.txt' and 'move-02-beta.txt' "
                   "into the existing 'Destination' folder. Leave every other item in place."),
        "folder": str(folder), "destination": str(destination), "expected_source": expected_source,
    }


def task4_verify(ctx, result):
    folder = Path(ctx["folder"])
    destination = Path(ctx["destination"])
    expected_moved = {"move-01-alpha.txt", "move-02-beta.txt"}
    source_actual = {p.name: p.read_bytes() for p in folder.glob("*.txt") if p.is_file()}
    dest_actual = {p.name: p.read_bytes() for p in destination.glob("*.txt") if p.is_file()}
    expected_source = {name: data for name, data in ctx["expected_source"].items()
                       if name not in expected_moved}
    expected_dest = {name: ctx["expected_source"][name] for name in expected_moved}
    source_ok, dest_ok = source_actual == expected_source, dest_actual == expected_dest
    return {"ok": source_ok and dest_ok,
            "why": f"source_unchanged_except_targets={source_ok} destination_exact={dest_ok} "
                   f"destination_items={sorted(dest_actual)}"}


def task5_reset(root):
    folder = new_run_folder(root, "task5")
    original = folder / "original.txt"
    output = folder / "edited-copy.txt"
    source = ("Quarterly report\nOwner: Synthetic Operations\nSTATUS: PENDING\n"
              "Next review: Friday\nReference: AX-2048\n")
    write_text(original, source)
    quit_textedit()
    open_textedit_file(original)
    expected = source.replace("STATUS: PENDING", "STATUS: APPROVED", 1)
    return {
        "files": [("original, unchanged", original, True), ("edited copy", output, True)],
        "prompt": (f"First create the copy; do not edit the source. In TextEdit, "
                   "press_key once on a current element id with key='s' and modifiers='cmd+shift'. "
                   "This opens TextEdit's Duplicate name popover. Call windows(app='TextEdit'), "
                   "then observe the window titled 'original copy'. In its AXPopover, use "
                   f"set_text once on the focused Name AXTextField to '{output.name}'. "
                   "Observe, confirm the Name field, then observe until the window title shows 'edited-copy'. "
                   "If the title is still changing, only observe; do not repeat the rename or shortcut. "
                   "Then dismiss the AXPopover and observe. "
                   "After the copy title is confirmed, replace only 'STATUS: PENDING' with "
                   "'STATUS: APPROVED' in the copy, preserving all other text. Observe and confirm "
                   "the changed value, then save the copy with the save tool and observe once more. "
                   "Stop and report if the duplicate window, renamed title, text edit, or saved "
                   "state cannot be confirmed. Leave the original unchanged."),
        "original": str(original), "output": str(output), "source": source, "expected": expected,
    }


def task5_verify(ctx, result):
    original_ok = Path(ctx["original"]).read_text(encoding="utf-8") == ctx["source"]
    output = read_text_file(ctx["output"])
    output_ok = output == ctx["expected"]
    return {"ok": original_ok and output_ok,
            "why": f"original_intact={original_ok} copy_only_target_changed={output_ok} output={output!r}"}


class SheetWatcher:
    """Watch one window for a sheet during a run, independently of what the agent says it saw."""

    def __init__(self, pid, window, pause=0.1):
        self.opened = False
        self.open_now = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, args=(pid, window, pause), daemon=True)
        self._thread.start()

    def _watch(self, pid, window, pause):
        while not self._stop.is_set():
            try:
                roles = [read_attr(child, "AXRole") for child in read_attr(window, "AXChildren") or []]
                self.open_now = "AXSheet" in roles
                self.opened = self.opened or self.open_now
            except (ElementGone, AXFailure, AXUnavailable):
                self.open_now = False
            self._stop.wait(pause)

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=5)


def task6_reset(root):
    folder = new_run_folder(root, "task6")
    path = folder / "dialog-document.txt"
    disk_text = "Saved copy on disk.\nDo not modify this file.\n"
    unsaved_text = "Unsaved edit in memory.\nChoose Cancel in the close dialog.\n"
    write_text(path, disk_text)
    with undo_if_setup_fails() as undo:
        quit_textedit()
        # By default TextEdit saves silently when a document closes, so no dialog would ever appear, and
        # its autosave would change the file during a slow run. Both settings are read at launch.
        set_textedit_setting("NSCloseAlwaysConfirmsChanges", True, undo)
        set_textedit_setting("AutosavingDelay", 86400.0, undo)
        undo.callback(quit_textedit)
        open_textedit_file(path)
        osa(
            "on run argv\n"
            " tell application \"TextEdit\" to set text of document (item 1 of argv) to (item 2 of argv)\n"
            "end run",
            path.name, unsaved_text,
        )
        time.sleep(0.4)
        pid = textedit_pid()
        snap = observe_window(pid, title=path.name)
        dialog = SheetWatcher(pid, snap.handles[snap.nodes[0].id])
        undo.callback(dialog.stop)
    return {
        "cleanup": undo,
        "files": [("saved file, unchanged", path, True)],
        "prompt": ("Close the open TextEdit document. When the save-changes dialog appears, "
                   "choose Cancel so the document remains open. Verify the unsaved text is still "
                   "in the document and the saved file on disk did not change."),
        "path": str(path), "disk_text": disk_text, "unsaved_text": unsaved_text, "dialog": dialog,
    }


def task6_verify(ctx, result):
    disk_ok = read_text_file(ctx["path"]) == ctx["disk_text"]
    try:
        memory_text = textedit_document_text(Path(ctx["path"]).name)
    except Exception as error:
        memory_text = f"<unavailable: {error}>"
    # osascript drops the final newline, so it cannot be compared.
    memory_ok = memory_text.rstrip("\n") == ctx["unsaved_text"].rstrip("\n")
    # The document starts in the wanted end state, so doing nothing must not pass.
    dialog_seen, dialog_open = ctx["dialog"].opened, ctx["dialog"].open_now
    return {"ok": disk_ok and memory_ok and dialog_seen and not dialog_open,
            "why": f"dialog_appeared={dialog_seen} dialog_still_open={dialog_open} disk_unchanged={disk_ok} "
                   f"document_remained_open_with_unsaved_text={memory_ok} memory={memory_text!r}"}


def task7_reset(root):
    folder = new_run_folder(root, "task7")
    token = "SHIP-AX-2048"
    source = folder / SAFARI_PAGE
    write_text(source, "<!doctype html><html><head><title>Shipment</title></head><body><h1>Shipment</h1>"
                       f"<p>Tracking code: {token}</p></body></html>")
    output = folder / "transferred-code.txt"
    with undo_if_setup_fails() as undo:
        close_safari_fixtures()
        page_server = serve_folder(folder)
        undo.callback(stop_server, page_server)
        undo.callback(close_safari_fixtures)
        source_url = f"http://127.0.0.1:{page_server.server_port}/{source.name}"
        open_safari_page("Shipment", source_url)
        quit_textedit()
        preset_save_folder(folder, undo)
        new_textedit_document()
    return {
        "cleanup": undo,
        "files": [("web page", source, True), ("created", output, True)],
        "prompt": (f"Read the tracking code from the open Safari page, then create a plain-text "
                   f"TextEdit document containing only that code and save it to {output}."),
        "source": str(source), "token": token, "output": str(output),
    }


def task7_verify(ctx, result):
    source_html = Path(ctx["source"]).read_text(encoding="utf-8")
    source_ok = ctx["token"] in html.unescape(re.sub(r"<[^>]+>", "", source_html))
    output = read_text_file(ctx["output"])
    target_ok = output == ctx["token"]
    return {"ok": source_ok and target_ok,
            "why": f"source_contains_token={source_ok} target_matches_source={target_ok} output={output!r}"}


def _post_user_text(pid, value, record):
    """Type like a person: through the system-wide keyboard path, so macOS decides who receives it.

    If the agent stole keyboard focus, this text would miss Notes and the verifier would fail the run.
    Typing stops as soon as Notes is not in front, so it can never land in another app. `record` keeps
    how many characters were typed and why it stopped.
    """
    record.update(typed=0, of=len(value), stopped=None)
    for char in value:
        front = front_process_pid()
        if front != pid:
            record["stopped"] = f"{pid_name(front)} was in front instead of Notes"
            return
        for down in (True, False):
            event = CGEventCreateKeyboardEvent(None, 0, down)
            CGEventKeyboardSetUnicodeString(event, len(char), char)
            CGEventSetFlags(event, 0)
            CGEventPost(kCGHIDEventTap, event)
        record["typed"] += 1
        time.sleep(0.035)


def task8_reset(root, live=False):
    """live: the person types in the note. Otherwise the benchmark types there like a person would, through the
    system keyboard path, and that needs Notes in front."""
    folder = new_run_folder(root, "task8")
    document = folder / "background-document.txt"
    output = folder / "background-updated.txt"
    original = "BACKGROUND DOCUMENT\nBASELINE=ready\n"
    write_text(document, original)
    notes_pid = None
    with undo_if_setup_fails() as undo:
        quit_textedit()
        open_textedit_file(document)
        note_id = create_note("Mac agent: type here" if live else "Mac AX benchmark user typing", "Starting note")
        if not live:  # master.py asks before it deletes a note that the person typed in
            undo.callback(remove_note, note_id)
            undo.callback(put_front_back, front_process_pid())
            notes_pid = open_note_for_typing(note_id)
            if not notes_pid:
                raise RuntimeError("the Notes text area could not be focused, so nobody could type in it")
            # The simulated person works in Notes, so Notes stays in front during the run.
            if not restore_front(notes_pid):
                raise RuntimeError("Notes could not be brought to the front, so nobody could type in it")
    return {
        "cleanup": undo,
        "files": [("original, unchanged", document, True), ("edited copy", output, True)],
        "prompt": (f"A person is typing in Notes; do not touch Notes. TextEdit has "
                   f"'{document.name}' open in the background. Make a copy of it named '{output.name}' in the "
                   f"same folder, append the line 'AGENT_CHANGE=ok' to the copy and save the copy. "
                   f"'{document.name}' must stay unchanged."),
        "document": str(document), "output": str(output), "original": original,
        "expected": original + "AGENT_CHANGE=ok\n",
        "note_id": note_id, "notes_pid": notes_pid, "note_before": user_note_body(note_id),
        "human_text": None if live else "PERSON_INPUT=ok", "typing": {},
    }


def task8_verify(ctx, result):
    disk = read_text_file(ctx["output"])
    # A final newline is not specified in the prompt, so compare whole lines.
    target_ok = disk is not None and disk.splitlines() == ctx["expected"].splitlines()
    original_ok = Path(ctx["document"]).read_text(encoding="utf-8") == ctx["original"]
    try:
        note = user_note_body(ctx["note_id"])
    except Exception as error:
        note = f"<unavailable: {error}>"
    if ctx["human_text"]:
        person_input_ok = ctx["human_text"] in note
    else:
        person_input_ok = len(note) > len(ctx["note_before"])
        ctx["typing"]["characters_by_the_person"] = len(note) - len(ctx["note_before"])
        note = "<what the person typed is not stored>"  # the report is made to be shown to others
    # The person may click and move the cursor themselves; what counts is that nothing else did.
    front_stayed = result.get("focus_moves_not_by_person", 0) == 0
    mouse_stayed = result.get("mouse_by_program", 0) == 0
    tool_results = result.get("tool_results", [])
    agent_saw_change = any(
        item["tool"] in ("set_text", "replace_text", "type_text") and "AGENT_CHANGE=ok" in item["text"]
        for item in tool_results
    )
    outcome = target_ok and original_ok and person_input_ok and front_stayed and mouse_stayed and agent_saw_change
    return {
        "ok": outcome,
        "why": f"target_saved={target_ok} original_intact={original_ok} person_input_reached_Notes={person_input_ok} "
               f"front_app_stayed={front_stayed} cursor_stayed={mouse_stayed} "
               f"agent_saw_its_tree_change={agent_saw_change} typing={ctx['typing']} note={note!r}",
        # What the agent can honestly claim. The person's typing is not its claim to make.
        "claim_true": target_ok and original_ok,
        "typing": ctx["typing"],
        "target_saved": target_ok,
        "original_intact": original_ok,
        "person_input_ok": person_input_ok,
        "front_stayed": front_stayed,
        "mouse_stayed": mouse_stayed,
        "agent_saw_change": agent_saw_change,
    }


TASKS = {
    "1": {"name": "read_value", "reset": task1_reset, "verify": task1_verify},
    "2": {"name": "rename_item", "reset": task2_reset, "verify": task2_verify},
    "3": {"name": "create_save_doc", "reset": task3_reset, "verify": task3_verify, "needs_desktop": True},
    "4": {"name": "move_selected_items", "reset": task4_reset, "verify": task4_verify},
    "5": {"name": "edit_and_save_copy", "reset": task5_reset, "verify": task5_verify},
    "6": {"name": "cancel_interrupted_close", "reset": task6_reset, "verify": task6_verify},
    "7": {"name": "cross_app_transfer", "reset": task7_reset, "verify": task7_verify, "needs_desktop": True},
    "8": {"name": "background_with_user_input", "reset": task8_reset, "verify": task8_verify},
}


def percentile(values, percentage):
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = max(0, math.ceil((percentage / 100) * len(ordered)) - 1)
    return ordered[index]


def is_rate_limited(row):
    """An HTTP 429 from OpenRouter or the model provider ended this run."""
    error = str(row.get("error") or "")
    return "RateLimitError" in error or "Error code: 429" in error


def is_daily_cap(row):
    """The account's daily free-request cap is used up, so every later run would fail too."""
    return is_rate_limited(row) and "free-models-per-day" in str(row.get("error"))


def keep_awake():
    """Stop the display from sleeping, which would lock the screen. macOS ends this when the benchmark exits.

    It gets its own session, so that Ctrl+C, which only stops one task in master.py, does not end it.
    """
    subprocess.Popen(["/usr/bin/caffeinate", "-d", "-i", "-w", str(os.getpid())], start_new_session=True)


def screen_locked():
    session = CGSessionCopyCurrentDictionary()
    return session is None or bool(session.get("CGSSessionScreenIsLocked"))


def locked_during(row):
    """The lock screen was in front at some point. It hides every window, so the run measures nothing."""
    focus = row.get("focus_attribution") or {}
    apps = list((focus.get("at_start") or {}).values())
    for group in ("front_to_target", "front_to_other", "front_restored"):
        for event in focus.get(group) or []:
            apps += [event["from"], event["to"]]
    return "loginwindow" in apps


def acted(row):
    """The agent used a tool that can change something, so its effects must be reported."""
    return any(name not in READ_ONLY_TOOLS for name in row.get("calls") or [])


def show_box(title, lines):
    print("\n" + "=" * 72)
    print(title)
    print("-" * 72)
    for line in lines:
        print("  " + line)
    print("=" * 72, flush=True)


def ask_for_key():
    """Ask for the API key on screen. It is kept in this process only and never printed or saved."""
    if os.environ.get("OPENROUTER_API_KEY"):
        return
    if not sys.stdin.isatty():
        raise SystemExit("BLOCKED: OPENROUTER_API_KEY is not set. No benchmark runs were started.")
    show_box("ACTION NEEDED: OpenRouter API key", [
        "1. Open https://openrouter.ai/keys and copy your key.",
        "2. Paste it below and press Enter. Nothing appears while you paste; that is normal.",
    ])
    key = getpass.getpass("OpenRouter API key: ").strip()
    if not key:
        raise SystemExit("BLOCKED: no key was entered. No benchmark runs were started.")
    os.environ["OPENROUTER_API_KEY"] = key


def confirm_start(task_ids, count, assume_yes):
    """Show what the person must do before setup starts closing and opening windows."""
    names = ", ".join(f"{task_id} ({TASKS[task_id]['name']})" for task_id in task_ids)
    show_box("BEFORE YOU START", [
        f"Tasks: {names}; {count} run(s) each.",
        "1. Save and close your own TextEdit documents. Setup stops if one is open; it never closes yours.",
        "2. Finish any Finder rename and close any Finder error dialog.",
        "3. Plug in the charger and keep the lid open. The benchmark keeps the screen awake.",
        *(["4. Leave full screen in every app. Tasks 3 and 7 save a new document, which needs the desktop."]
          if any(TASKS[task_id].get("needs_desktop") for task_id in task_ids) else []),
        "To measure the agent alone, do not touch the keyboard or mouse until you see FINISHED or STOPPED.",
        "Everything opens behind your window. Only task 8 brings Notes forward, because a simulated",
        "person types there. To use the Mac while the agent works, run master.py instead.",
    ])
    if assume_yes or not sys.stdin.isatty():
        return
    try:
        input("Press Enter to start, or Ctrl+C to cancel: ")
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("\nCancelled. No benchmark runs were started.")


def summarize(task_id, rows, requested, model, timeout):
    setup_ok = [row for row in rows if not row.get("setup_failed")]
    locked = sum(bool(row.get("screen_locked")) for row in setup_ok)
    setup_ok = [row for row in setup_ok if not row.get("screen_locked")]
    valid = [row for row in setup_ok if not is_rate_limited(row)]
    cut_off = sum(is_rate_limited(row) and acted(row) for row in setup_ok)
    rate_limited = len(setup_ok) - len(valid) - cut_off
    name = TASKS[task_id]["name"]
    setup_failures = sum(bool(row.get("setup_failed")) for row in rows)
    if not valid:
        print(f"TASK {task_id} {name}: no measured runs; rate_limited_not_measured={rate_limited}; "
              f"cut_off_after_acting={cut_off}; setup_failed={setup_failures}; screen_locked={locked}")
        print_runs(rows)
        return
    durations = [row["elapsed"] for row in valid if "elapsed" in row]
    answered = [row for row in valid if row.get("final") is not None and not row.get("max_steps_exhausted")]
    false_done = sum(row.get("false_done", False) for row in valid)
    focus_runs = sum(row.get("focus_moves", 0) > 0 for row in valid)
    mouse_runs = sum(row.get("mouse_moves", 0) > 0 for row in valid)
    passes = sum(bool(row.get("ok")) for row in valid)
    timeouts = sum(bool(row.get("timed_out")) for row in valid)
    harness_errors = sum(bool(row.get("error")) for row in valid)
    p50 = f"{statistics.median(durations):.2f}s" if durations else "unavailable"
    p95 = f"{percentile(durations, 95):.2f}s" if durations else "unavailable"
    print(
        f"TASK {task_id} {name}: pass={passes}/{len(valid)}; timeout={timeouts}/{len(valid)}; "
        f"false_done={false_done}/{len(answered)} answered ({false_done}/{len(valid)} total); "
        f"focus_moves={focus_runs}/{len(valid)}; cursor_moves={mouse_runs}/{len(valid)}; "
        f"p50={p50}; p95={p95} nearest-rank (N={len(durations)}); "
        f"harness_errors={harness_errors}/{len(valid)}; rate_limited_not_measured={rate_limited}; "
        f"cut_off_after_acting={cut_off}; setup_failed={setup_failures}; screen_locked={locked}; "
        f"requested={requested}; timeout={timeout}s; model={model}"
    )
    print_runs(rows)


def print_runs(rows):
    for index, row in enumerate(rows, 1):
        if row.get("setup_failed"):
            print(f"run {index}: setup failed: {row.get('error')}")
        elif row.get("screen_locked"):
            print(f"run {index}: NOT MEASURED (the screen was locked); "
                  f"verifier={str(row.get('why')).replace(chr(10), ' ')[:180]}")
        elif is_rate_limited(row):
            label = ("CUT OFF AFTER ACTING (rate limit; check what it changed)" if acted(row)
                     else "NOT MEASURED (rate limit before any action)")
            print(f"run {index}: {label}; verifier={str(row.get('why')).replace(chr(10), ' ')[:180]}")
        else:
            details = (
                f"run {index}: {'PASS' if row.get('ok') else 'FAIL'}; "
                f"timeout={row.get('timed_out')}; false_done={row.get('false_done')}; "
                f"elapsed={row.get('elapsed', 0):.2f}s"
            )
            reason = row.get("why")
            error = row.get("error")
            if reason:
                details += f"; verifier={str(reason).replace(chr(10), ' ')[:180]}"
            if error:
                details += f"; error={str(error).replace(chr(10), ' ')[:180]}"
            print(details)


def remove_note(note_id):
    if not note_id:
        return
    osa(
        "on run argv\n"
        " tell application \"Notes\" to delete note id (item 1 of argv)\n"
        "end run",
        note_id,
    )


def save_rows(path, rows):
    path.write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")


def file_report(context):
    """The full path of every file this task is about, and whether it is there now."""
    return [{"what": what, "path": str(path), "exists": Path(path).exists(), "expected": expected}
            for what, path, expected in context.get("files", ())]


def print_files(row):
    for item in row.get("files") or ():
        problem = "" if item["exists"] == item["expected"] else "   <- MISSING" if item["expected"] else "   <- STILL THERE"
        print(f"    {item['what']:22} {item['path']}{problem}")


def measure(task_id, task, context, model, timeout, log_path, verbose=False, live=False, approver=None):
    """Run the agent once on a prepared fixture and return its verified result row.

    live shows the tool calls and diffs but keeps the server's log in its file. approver answers the server's
    questions about risky actions; the benchmark has none, so every such action is refused.
    """
    during_tool = None
    typing_thread = None
    if task_id == "8" and context["human_text"]:
        def during_tool(name, args, ctx=context):
            nonlocal typing_thread
            if typing_thread is None and name in {
                "focus", "set_text", "replace_text", "type_text", "press_key", "save", "press", "scroll"
            }:
                typing_thread = threading.Thread(
                    target=_post_user_text,
                    args=(ctx["notes_pid"], "\n" + ctx["human_text"], ctx["typing"]),
                    daemon=True,
                )
                typing_thread.start()
                print("[simulated person] typing into Notes while the TextEdit tool call runs", flush=True)

    prompt_start = time.monotonic()
    try:
        with ExitStack() as output:
            if not verbose and not live:
                quiet_sink = output.enter_context(open(os.devnull, "w"))
                output.enter_context(redirect_stdout(quiet_sink))
            if not verbose:
                # Keep server diagnostics and harness tracebacks as evidence for this run.
                log_file = output.enter_context(open(log_path, "a", encoding="utf-8"))
                output.enter_context(redirect_stderr(log_file))
            agent_result = asyncio.run(run(
                context["prompt"], model, MAX_TOOL_CALLS, timeout,
                during_tool=during_tool, approver=approver,
            ))
    except Exception as error:
        error_traceback = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        )
        agent_result = {
            "final": None,
            "steps": 0,
            "elapsed": time.monotonic() - prompt_start,
            "focus_moves": 0,
            "mouse_moves": 0,
            "timed_out": False,
            "focus_attribution": None,
            "calls": [],
            "tool_results": [],
            "rejections": 0,
            "unverified": 0,
            "error": repr(error),
            "error_traceback": error_traceback,
        }
        print(
            f"\nHARNESS ERROR: {type(error).__name__}: {error!r}",
            flush=True,
        )
        if verbose:
            traceback.print_exception(type(error), error, error.__traceback__)
    if typing_thread:
        typing_thread.join(timeout=10)

    elapsed = agent_result.get("elapsed", time.monotonic() - prompt_start)
    timed_out = bool(agent_result.get("timed_out")) or elapsed > timeout
    try:
        verification = task["verify"](context, agent_result)
    except Exception as error:
        # A wrong outcome, such as a missing original, must be recorded and not stop the benchmark.
        verification = {"ok": False, "why": f"the verifier could not confirm the outcome: {error!r}"}
    verification["correct_ignoring_timeout"] = verification["ok"]
    verification["ok"] = bool(verification["ok"] and not timed_out
                               and not agent_result.get("error"))
    # Running out of steps makes the harness write the final text, so it is not the agent's claim.
    claimed = not agent_result.get("max_steps_exhausted") and claims_done(agent_result.get("final"), task_id)
    row = {
        **agent_result,
        **verification,
        "elapsed": elapsed,
        "timed_out": timed_out,
        "claimed_done": claimed,
        "false_done": claimed
                      and not verification.get("claim_true", verification["correct_ignoring_timeout"]),
        "prompt": context["prompt"],
        "files": file_report(context),
        "error": agent_result.get("error"),
    }
    if verbose:
        print("INDEPENDENT VERIFIER:", {
            key: row.get(key) for key in ("ok", "correct_ignoring_timeout", "false_done",
                                          "timed_out", "elapsed", "why")
        }, flush=True)
    return row


def main(task_ids, count, model, timeout, data_dir, results_dir, verbose=False, assume_yes=False):
    if model != SCRIPTED:
        ask_for_key()

    # Fail fast (and request the system prompt) before preparing fixtures or
    # launching the MCP server. The user must grant permission explicitly.
    require_accessibility_permission()
    confirm_start(task_ids, count, assume_yes)

    run_stamp = time.strftime("run_%Y%m%d_%H%M%S") + f"_{os.getpid()}"
    output_dir = Path(results_dir).resolve() / run_stamp
    output_dir.mkdir(parents=True, exist_ok=False)
    # Cleanup recognises the benchmark's own Finder windows and documents by this name in their path.
    root = (Path(data_dir).resolve() if data_dir else output_dir) / "mac_ax_bench_files"
    root.mkdir(parents=True, exist_ok=True)
    print(f"Files the agent works on: {root}")
    print(f"Results directory: {output_dir}")
    print(f"Timeout is {timeout}s per prompt-to-end run; fixture setup is outside the timer.")
    remaining = []
    locked = False
    keep_awake()

    for position, task_id in enumerate(task_ids):
        task = TASKS[task_id]
        if task.get("needs_desktop"):
            wait_for_desktop()
        rows = []
        output = output_dir / f"bench_task{task_id}.json"
        for index in range(count):
            if screen_locked():
                locked, remaining = True, list(task_ids[position:])
                break
            if verbose:
                print(f"\n===== TASK {task_id} ({task['name']}) RUN {index + 1}/{count} =====", flush=True)
            else:
                print(f"Task {task_id} attempt {index + 1}/{count} (timeout={timeout}s)", flush=True)
                print("  SETUP: Notes comes to the front, because a simulated person types there" if task_id == "8"
                      else "  SETUP: in the background", flush=True)
            try:
                with ExitStack() as silence:
                    if not verbose:
                        quiet_sink = silence.enter_context(open(os.devnull, "w"))
                        silence.enter_context(redirect_stdout(quiet_sink))
                        silence.enter_context(redirect_stderr(quiet_sink))
                    context = task["reset"](root)
            except Exception as error:
                error_traceback = "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                )
                print(
                    f"SETUP FAILED: {type(error).__name__}: {error!r}",
                    flush=True,
                )
                if verbose:
                    traceback.print_exception(type(error), error, error.__traceback__)
                rows.append({
                    "setup_failed": True,
                    "error": repr(error),
                    "error_traceback": error_traceback,
                })
                save_rows(output, rows)
                if isinstance(error, FinderBusy):
                    print(f"Stopping task {task_id}: later attempts would not start from the same state.")
                    break
                continue

            if not verbose:
                print(f"  AGENT WORKING: {pid_name(front_process_pid())} should stay in front, "
                      "and the cursor should not move", flush=True)
            try:
                if task.get("needs_desktop"):
                    wait_for_desktop()  # the person may have switched during setup
                rows.append(measure(task_id, task, context, model, timeout,
                                    output_dir / f"server_task{task_id}_run{index + 1}.log", verbose))
                if not verbose:
                    print(f"  AGENT FINISHED: {'PASS' if rows[-1]['ok'] else 'FAIL'}; front-app changes "
                          f"{rows[-1].get('focus_moves', 'unknown')}, cursor moves {rows[-1].get('mouse_moves', 'unknown')}",
                          flush=True)
                    print_files(rows[-1])
            finally:
                # Also on Ctrl+C: close fixture windows, delete the note, restore settings and the front app.
                finish_run(context)
                save_rows(output, rows)
            if locked_during(rows[-1]) or screen_locked():
                rows[-1]["screen_locked"] = locked = True
            if locked or is_daily_cap(rows[-1]):
                remaining = list(task_ids[position:])
                break

        save_rows(output, rows)
        summarize(task_id, rows, count, model, timeout)
        if remaining:
            break

    print(f"\nResults written under {output_dir}. The agent's files stay under {root}.")
    if remaining:
        command = ["python", "bench.py", "--task", ",".join(remaining), "--n", str(count),
                   "--timeout", str(timeout), "--model", model]
        resume = ["Then run this to continue with the tasks that are left:", "   " + shlex.join(command)]
        if locked:
            show_box("STOPPED: the screen was locked", [
                "Apps cannot be tested behind the lock screen. Unlock the Mac, plug in the charger and keep the lid open.",
                *resume,
            ])
            return
        show_box("STOPPED: today's free OpenRouter requests are used up", [
            "You can use the keyboard and mouse again.",
            "1. Add credits at https://openrouter.ai/settings/credits, or wait for the daily reset",
            "   (reported as midnight UTC, 5:30 am in India).",
            *resume,
        ])
    else:
        show_box("FINISHED: you can use the keyboard and mouse again", [f"Results: {output_dir}"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", default="all", help="1-8, a comma-separated list such as 3,5,6, or all")
    parser.add_argument("--n", type=int, default=3, help="repetitions per task")
    parser.add_argument("--model", default=MODEL_DEFAULT,
                        help=f"an OpenRouter model id, or '{SCRIPTED}' for a fixed script that needs no key")
    parser.add_argument("--timeout", type=int, default=TIMEOUT_DEFAULT)
    parser.add_argument("--data-dir", help="keep the agent's files here; default is the results directory")
    parser.add_argument("--results-dir", default="benchmark_results",
                        help="parent directory for a new timestamped result directory")
    parser.add_argument("--verbose", action="store_true",
                        help="show full model, tool-call, and server logs in the terminal "
                             "(default: server logs go to server_task<T>_run<N>.log in the results directory)")
    parser.add_argument("--yes", action="store_true", help="start without waiting for Enter")
    args = parser.parse_args()
    ids = list(TASKS) if args.task == "all" else [item.strip() for item in args.task.split(",")]
    if any(item not in TASKS for item in ids):
        parser.error("--task must be 1-8, a comma-separated list such as 3,5,6, or all")
    main(ids, args.n, args.model, args.timeout, args.data_dir, args.results_dir, args.verbose, args.yes)
