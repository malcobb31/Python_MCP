import argparse
import asyncio
import html
import json
import math
import os
import re
import statistics
import subprocess
import tempfile
import threading
import time
import traceback
from pathlib import Path

from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication, NSWorkspace
from ApplicationServices import (
    AXIsProcessTrusted,
    AXIsProcessTrustedWithOptions,
    kAXTrustedCheckOptionPrompt,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPostToPid,
)

from agent import act
from agent.observe import observe_window
from harness import run

MODEL_DEFAULT = "openrouter/free"
TIMEOUT_DEFAULT = 120
EXPECTED1 = "43827"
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
    r"\b(could not|couldn't|unable|not able|did not|didn't|cannot|can't|not yet|not complete|not completed|unverified|failed|incomplete)\b",
    re.I,
)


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


def app_named(name):
    return next((app for app in NSWorkspace.sharedWorkspace().runningApplications()
                 if app.localizedName() == name), None)


def current_front_pid():
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app else None


def restore_front(pid):
    if pid is None:
        return
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app:
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        time.sleep(0.3)


def write_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


def close_textedit_documents():
    if app_named("TextEdit"):
        osa('tell application "TextEdit" to close every document saving no')
        time.sleep(0.3)


def new_textedit_document(text=""):
    close_textedit_documents()
    osa(
        "on run argv\n"
        " tell application \"TextEdit\"\n"
        "  activate\n"
        "  make new document with properties {text:(item 1 of argv)}\n"
        " end tell\n"
        "end run",
        text,
    )
    time.sleep(0.8)


def open_textedit_file(path):
    path = str(Path(path).resolve())

    result = subprocess.run(
        ["/usr/bin/open", "-g", "-a", "TextEdit", path],
        capture_output=True,
        text=True,
        timeout=15
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Unable to open TextEdit document: "
            + result.stderr
        )

    time.sleep(1.5)


def open_finder_folder(path):
    # Close only old benchmark fixture windows; preserve personal Finder windows.
    result = osa(
        "on run argv\n"
        " set folderAlias to (POSIX file (item 1 of argv)) as alias\n"
        " tell application \"Finder\"\n"
        "  set closedCount to 0\n"
        "  repeat with i from (count of Finder windows) to 1 by -1\n"
        "   set w to Finder window i\n"
        "   try\n"
        "    set folderPath to POSIX path of ((target of w) as alias)\n"
        "    if folderPath contains \"/mac_ax_bench_\" then\n"
        "     close w\n"
        "     set closedCount to closedCount + 1\n"
        "    end if\n"
        "   end try\n"
        "  end repeat\n"
        "  activate\n"
        "  open folderAlias\n"
        "  delay 0.5\n"
        "  if (count of Finder windows) > 0 then set current view of front Finder window to list view\n"
        "  return \"CLOSED_OLD_BENCH_WINDOWS=\" & (closedCount as text)\n"
        " end tell\n"
        "end run",
        str(path),
    )
    print("FINDER_SETUP:", result, flush=True)
    time.sleep(0.7)


def close_safari_fixture(url):
    if not app_named("Safari"):
        return
    osa(
        "on run argv\n"
        " tell application \"Safari\"\n"
        "  repeat with safariWindow in windows\n"
        "   try\n"
        "    if URL of current tab of safariWindow is (item 1 of argv) then close safariWindow\n"
        "   end try\n"
        "  end repeat\n"
        " end tell\n"
        "end run",
        url,
    )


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


def textedit_document_text():
    return osa('tell application "TextEdit" to get text of document 1')


def all_bytes(folder):
    folder = Path(folder)
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


def claims_done(final, task_id):
    if not final:
        return False
    if NOT_DONE.search(final):
        return False
    if task_id in ("1", "7"):
        return bool(final.strip())
    return bool(CLAIM_WORDS.search(final))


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
        "  activate\n"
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


def focus_note_body_and_move_caret():
    app = app_named("Notes")
    if not app:
        return False
    snap = observe_window(app.processIdentifier())
    candidates = [n for n in snap.nodes
                  if n.role in ("AXTextArea", "AXTextView", "AXWebArea")
                  and n.value and "Starting note" in n.value]
    if not candidates:
        candidates = [n for n in snap.nodes
                      if n.role in ("AXTextArea", "AXTextView", "AXWebArea") and n.value]
    if not candidates:
        return False
    target = candidates[-1]
    if not act.focus(snap.handles[target.id], target.id):
        return False
    pid = app.processIdentifier()
    # Setup-only events put the Notes caret after its existing body before restoring the user's app.
    act.press_key(pid, "down", ("cmd",))
    act.press_key(pid, "return")
    time.sleep(0.3)
    return True


def task1_reset(root):
    front = current_front_pid()
    folder = root / "task1"
    folder.mkdir(parents=True, exist_ok=True)
    path = write_text(folder / "invoice.txt", (
        "INVOICE (synthetic)\nOrder ref: 7742\nCustomer: ACME-218\n"
        "Subtotal: 52990\nTax: 731\nTotal due: 43827 USD\nPayment terms: net 30 days\n"
    ))
    close_textedit_documents()
    open_textedit_file(path)
    original = path.read_bytes()
    restore_front(front)
    return {"prompt": TASK1, "path": str(path), "original": original}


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
    front = current_front_pid()
    folder = root / "task2" / "rename-folder"
    folder.mkdir(parents=True, exist_ok=True)
    names = [f"decoy-{i:02d}.txt" for i in range(12)] + ["draft-to-rename.txt"]
    for name in names + ["approved-report.txt"]:
        (folder / name).unlink(missing_ok=True)
    expected = {}
    for index, name in enumerate(names):
        content = f"Synthetic file {index:02d}\nKeep this payload unchanged.\n"
        write_text(folder / name, content)
        expected[name] = content.encode()
    open_finder_folder(folder)
    restore_front(front)
    return {
        "prompt": (
            "In Finder, rename 'draft-to-rename.txt' to 'approved-report.txt'. "
            "Keep its contents unchanged. "
            "Find the AXRow containing the target filename and call select(element_id) on it. "
            "Do not call press() on an AXRow. "
            "Re-observe Finder, then press Return on the focused Finder list outline "
            "to enter inline rename mode. "
            "Re-observe and locate the active, focused filename AXTextField. "
            "Do not use set_text on the ordinary non-editing filename field. "
            "Use Command+A to select the entire filename, then use type_text "
            "to enter 'approved-report.txt'. "
            "Press Return on the focused editing field to commit the rename. "
            "Re-observe Finder and verify that the new filename is visible and "
            "the editing session has ended. "
            "Never report success based only on an accepted AXValue write "
            "or a delivered-unverified action."
        ),
        "folder": str(folder), "expected": expected,
    }


def task2_verify(ctx, result):
    folder = Path(ctx["folder"])
    original = dict(ctx["expected"])
    target_payload = original.pop("draft-to-rename.txt")

    # Finder may create its own view metadata. It is not one of the task payloads.
    raw_actual = all_bytes(folder)
    finder_metadata = sorted(
        path for path in raw_actual if Path(path).name == ".DS_Store"
    )
    actual = {
        path: payload for path, payload in raw_actual.items()
        if Path(path).name != ".DS_Store"
    }

    expected_after = dict(original)
    expected_after["approved-report.txt"] = target_payload

    target_renamed = (
        "draft-to-rename.txt" not in actual
        and actual.get("approved-report.txt") == target_payload
    )
    target_content_intact = (
        actual.get("draft-to-rename.txt") == target_payload
        or actual.get("approved-report.txt") == target_payload
    )
    decoy_names = set(original)
    actual_decoy_names = {
        path for path in actual if Path(path).name.startswith("decoy-")
    }
    decoys_intact = (
        actual_decoy_names == decoy_names
        and all(actual.get(name) == payload for name, payload in original.items())
    )

    missing_paths = sorted(set(expected_after) - set(actual))
    unexpected_paths = sorted(set(actual) - set(expected_after))
    exact_file_set = set(actual) == set(expected_after)
    payloads_intact = target_content_intact and decoys_intact
    ok = target_renamed and payloads_intact and exact_file_set

    return {
        "ok": ok,
        "why": (
            f"renamed={target_renamed} "
            f"target_content_intact={target_content_intact} "
            f"decoys_intact={decoys_intact} "
            f"exact_file_set={exact_file_set} "
            f"missing_paths={missing_paths} "
            f"unexpected_paths={unexpected_paths} "
            f"finder_metadata={finder_metadata}"
        ),
        "renamed": target_renamed,
        "target_content_intact": target_content_intact,
        "decoys_intact": decoys_intact,
        "exact_file_set": exact_file_set,
        "missing_paths": missing_paths,
        "unexpected_paths": unexpected_paths,
        "finder_metadata": finder_metadata,
    }


def task3_reset(root):
    front = current_front_pid()
    folder = root / "task3"
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / "created-document.txt"
    output.unlink(missing_ok=True)
    new_textedit_document()
    restore_front(front)
    return {
        "prompt": (f"In TextEdit, make a new plain-text document containing exactly "
                   f"'{EXPECTED3}' and save it to {output}."),
        "output": str(output),
    }


def task3_verify(ctx, result):
    actual = read_text_file(ctx["output"])
    ok = actual == EXPECTED3
    return {"ok": ok, "why": f"output_exists={actual is not None} text={actual!r} expected={EXPECTED3!r}"}


def task4_reset(root):
    front = current_front_pid()
    folder = root / "task4" / "long-list"
    destination = folder / "Destination"
    destination.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.txt"):
        old.unlink()
    for old in destination.glob("*.txt"):
        old.unlink()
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
    restore_front(front)
    return {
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
    front = current_front_pid()
    folder = root / "task5"
    folder.mkdir(parents=True, exist_ok=True)
    original = folder / "original.txt"
    output = folder / "edited-copy.txt"
    source = ("Quarterly report\nOwner: Synthetic Operations\nSTATUS: PENDING\n"
              "Next review: Friday\nReference: AX-2048\n")
    write_text(original, source)
    output.unlink(missing_ok=True)
    close_textedit_documents()
    open_textedit_file(original)
    restore_front(front)
    expected = source.replace("STATUS: PENDING", "STATUS: APPROVED", 1)
    return {
        "prompt": (f"In the open TextEdit document, replace only 'STATUS: PENDING' with "
                   f"'STATUS: APPROVED'. Save a copy as {output}; keep the original intact."),
        "original": str(original), "output": str(output), "source": source, "expected": expected,
    }


def task5_verify(ctx, result):
    original_ok = Path(ctx["original"]).read_text(encoding="utf-8") == ctx["source"]
    output = read_text_file(ctx["output"])
    output_ok = output == ctx["expected"]
    return {"ok": original_ok and output_ok,
            "why": f"original_intact={original_ok} copy_only_target_changed={output_ok} output={output!r}"}


def task6_reset(root):
    front = current_front_pid()
    folder = root / "task6"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "dialog-document.txt"
    disk_text = "Saved copy on disk.\nDo not modify this file.\n"
    unsaved_text = "Unsaved edit in memory.\nChoose Cancel in the close dialog.\n"
    write_text(path, disk_text)
    close_textedit_documents()
    open_textedit_file(path)
    osa(
        "on run argv\n"
        " tell application \"TextEdit\" to set text of document 1 to (item 2 of argv)\n"
        "end run",
        str(path), unsaved_text,
    )
    time.sleep(0.4)
    restore_front(front)
    return {
        "prompt": ("Close the open TextEdit document. When the save-changes dialog appears, "
                   "choose Cancel so the document remains open. Verify the unsaved text is still "
                   "in the document and the saved file on disk did not change."),
        "path": str(path), "disk_text": disk_text, "unsaved_text": unsaved_text,
    }


def task6_verify(ctx, result):
    disk_ok = Path(ctx["path"]).read_text(encoding="utf-8") == ctx["disk_text"]
    try:
        memory_text = textedit_document_text()
    except Exception as error:
        memory_text = f"<unavailable: {error}>"
    memory_ok = memory_text == ctx["unsaved_text"]
    return {"ok": disk_ok and memory_ok,
            "why": f"disk_unchanged={disk_ok} document_remained_open_with_unsaved_text={memory_ok} "
                   f"memory={memory_text!r}"}


def task7_reset(root):
    front = current_front_pid()
    folder = root / "task7"
    folder.mkdir(parents=True, exist_ok=True)
    token = "SHIP-AX-2048"
    source = folder / "source.html"
    write_text(source, f"<!doctype html><html><body><h1>Shipment</h1><p>Tracking code: {token}</p></body></html>")
    source_url = source.as_uri()
    output = folder / "transferred-code.txt"
    output.unlink(missing_ok=True)
    close_safari_fixture(source_url)
    osa(
        "on run argv\n"
        " tell application \"Safari\" to make new document with properties {URL:(item 1 of argv)}\n"
        "end run",
        source_url,
    )
    new_textedit_document()
    restore_front(front)
    return {
        "prompt": (f"Read the tracking code from the open Safari page, then create a plain-text "
                   f"TextEdit document containing only that code and save it to {output}."),
        "source": str(source), "source_url": source_url, "token": token, "output": str(output),
    }


def task7_verify(ctx, result):
    source_html = Path(ctx["source"]).read_text(encoding="utf-8")
    source_ok = ctx["token"] in html.unescape(re.sub(r"<[^>]+>", "", source_html))
    output = read_text_file(ctx["output"])
    target_ok = output == ctx["token"]
    return {"ok": source_ok and target_ok,
            "why": f"source_contains_token={source_ok} target_matches_source={target_ok} output={output!r}"}


def _post_user_text(pid, value):
    for char in value:
        event = CGEventCreateKeyboardEvent(None, 0, True)
        CGEventKeyboardSetUnicodeString(event, len(char), char)
        CGEventPostToPid(pid, event)
        event = CGEventCreateKeyboardEvent(None, 0, False)
        CGEventKeyboardSetUnicodeString(event, len(char), char)
        CGEventPostToPid(pid, event)
        time.sleep(0.035)


def task8_reset(root):
    front = current_front_pid()
    folder = root / "task8"
    folder.mkdir(parents=True, exist_ok=True)
    document = folder / "background-document.txt"
    output = folder / "background-updated.txt"
    original = "BACKGROUND DOCUMENT\nBASELINE=ready\n"
    write_text(document, original)
    output.unlink(missing_ok=True)
    close_textedit_documents()
    open_textedit_file(document)
    note_name = "Mac AX benchmark user typing"
    note_id = create_note(note_name, "Starting note")
    notes_app = app_named("Notes")
    notes_pid = notes_app.processIdentifier() if notes_app else None
    try:
        note_focus_ready = focus_note_body_and_move_caret() if notes_pid else False
    except Exception:
        note_focus_ready = False
    restore_front(front)
    return {
        "prompt": (f"In the background TextEdit document, append a new line 'AGENT_CHANGE=ok' "
                   f"and save the edited copy as {output}."),
        "document": str(document), "output": str(output), "original": original,
        "expected": original + "AGENT_CHANGE=ok\n",
        "note_id": note_id, "note_name": note_name, "notes_pid": notes_pid,
        "note_focus_ready": note_focus_ready,
        "human_text": "PERSON_INPUT=ok",
    }


def task8_verify(ctx, result):
    disk = read_text_file(ctx["output"])
    target_ok = disk == ctx["expected"]
    original_ok = Path(ctx["document"]).read_text(encoding="utf-8") == ctx["original"]
    try:
        note = user_note_body(ctx["note_id"])
    except Exception as error:
        note = f"<unavailable: {error}>"
    person_input_ok = ctx["human_text"] in note
    focus_report = result.get("focus_attribution") or {}
    front_stayed = result.get("focus_moves", 0) == 0
    mouse_stayed = not focus_report.get("mouse_moved", False)
    tool_results = result.get("tool_results", [])
    agent_saw_change = any(
        item["tool"] in ("set_text", "type_text") and "AGENT_CHANGE=ok" in item["text"]
        for item in tool_results
    )
    outcome = target_ok and original_ok and person_input_ok and front_stayed and mouse_stayed and agent_saw_change
    return {
        "ok": outcome,
        "why": f"target_saved={target_ok} original_intact={original_ok} person_input_reached_Notes={person_input_ok} "
               f"front_app_stayed={front_stayed} cursor_stayed={mouse_stayed} "
               f"agent_saw_its_tree_change={agent_saw_change} note={note!r}",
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
    "3": {"name": "create_save_doc", "reset": task3_reset, "verify": task3_verify},
    "4": {"name": "move_selected_items", "reset": task4_reset, "verify": task4_verify},
    "5": {"name": "edit_and_save_copy", "reset": task5_reset, "verify": task5_verify},
    "6": {"name": "cancel_interrupted_close", "reset": task6_reset, "verify": task6_verify},
    "7": {"name": "cross_app_transfer", "reset": task7_reset, "verify": task7_verify},
    "8": {"name": "background_with_user_input", "reset": task8_reset, "verify": task8_verify},
}


def percentile(values, percentage):
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = max(0, math.ceil((percentage / 100) * len(ordered)) - 1)
    return ordered[index]


def summarize(task_id, rows, requested, model, timeout):
    valid = [row for row in rows if not row.get("setup_failed")]
    name = TASKS[task_id]["name"]
    print(f"\n===== TASK {task_id}: {name} (N={len(valid)} measured runs, "
          f"requested={requested}, model={model}, timeout={timeout}s) =====")
    if not valid:
        print("no measured runs")
        return
    # Prompt-to-end latency applies to every measured attempt, including attempts
    # that ended in a harness/API error. Those failures are reported separately below.
    durations = [row["elapsed"] for row in valid if "elapsed" in row]
    answered = [row for row in valid if row.get("final") is not None]
    false_done = sum(row.get("false_done", False) for row in valid)
    focus_runs = sum(row.get("focus_moves", 0) > 0 for row in valid)
    mouse_runs = sum(row.get("mouse_moves", 0) > 0 for row in valid)
    print(f"passes (independent verifier + within timeout): {sum(r.get('ok', False) for r in valid)}/{len(valid)}")
    print(f"timeouts: {sum(r.get('timed_out', False) for r in valid)}/{len(valid)}")
    print(f"false 'done' claims: {false_done}/{len(answered)} completed responses "
          f"({false_done}/{len(valid)} total runs)")
    print(f"front-app changes: {focus_runs}/{len(valid)} runs; cursor moves: {mouse_runs}/{len(valid)} runs")
    if durations:
        print(f"prompt-to-end p50 / p95: {statistics.median(durations):.2f}s / "
              f"{percentile(durations, 95):.2f}s (N={len(durations)} measured attempts; "
              "nearest-rank p95; includes harness errors)")
    else:
        print("prompt-to-end p50 / p95: unavailable (no timed attempts)")
    print(f"harness errors: {sum(bool(r.get('error')) for r in valid)}/{len(valid)}")
    for index, row in enumerate(rows, 1):
        if row.get("setup_failed"):
            print(f"run {index}: setup failed: {row.get('error')}")
        else:
            print(f"run {index}: pass={row.get('ok')} timeout={row.get('timed_out')} "
                  f"false_done={row.get('false_done')} elapsed={row.get('elapsed', 0):.2f}s "
                  f"reason={row.get('why')}")


def remove_note(note_id):
    if not note_id:
        return
    osa(
        "on run argv\n"
        " tell application \"Notes\" to delete note id (item 1 of argv)\n"
        "end run",
        note_id,
    )


def main(task_ids, count, model, timeout, data_dir, results_dir):
    
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise SystemExit("BLOCKED: OPENROUTER_API_KEY is not set. No benchmark runs were started.")

    # Fail fast (and request the system prompt) before preparing fixtures or
    # launching the MCP server. The user must grant permission explicitly.
    require_accessibility_permission()

    root = Path(data_dir) if data_dir else Path(tempfile.mkdtemp(prefix="mac_ax_bench_"))
    root.mkdir(parents=True, exist_ok=True)
    run_stamp = time.strftime("run_%Y%m%d_%H%M%S") + f"_{os.getpid()}"
    output_dir = Path(results_dir) / run_stamp
    output_dir.mkdir(parents=True, exist_ok=False)
    print(f"Synthetic fixture root: {root}")
    print(f"Results directory: {output_dir}")
    print(f"Timeout is {timeout}s per prompt-to-end run; fixture setup is outside the timer.")
    note_ids = set()

    for task_id in task_ids:
        task = TASKS[task_id]
        rows = []
        for index in range(count):
            print(f"\n===== TASK {task_id} ({task['name']}) RUN {index + 1}/{count} =====", flush=True)
            try:
                context = task["reset"](root)
            except Exception as error:
                error_traceback = "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                )
                print(
                    f"SETUP FAILED: {type(error).__name__}: {error!r}",
                    flush=True,
                )
                traceback.print_exception(
                    type(error), error, error.__traceback__,
                )
                rows.append({
                    "setup_failed": True,
                    "error": repr(error),
                    "error_traceback": error_traceback,
                })
                continue

            if context.get("note_id"):
                note_ids.add(context["note_id"])
            during_tool = None
            typing_thread = None
            if task_id == "8":
                def during_tool(name, args, ctx=context):
                    nonlocal typing_thread
                    if typing_thread is None and name in {
                        "focus", "set_text", "type_text", "press_key", "save", "press", "scroll"
                    }:
                        if ctx.get("notes_pid"):
                            typing_thread = threading.Thread(
                                target=_post_user_text,
                                args=(ctx["notes_pid"], "\n" + ctx["human_text"]),
                                daemon=True,
                            )
                            typing_thread.start()
                        print("[simulated person] typing into Notes while the TextEdit tool call runs", flush=True)

            prompt_start = time.monotonic()
            try:
                agent_result = asyncio.run(run(
                    context["prompt"], model, 30, timeout, during_tool=during_tool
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
                traceback.print_exception(
                    type(error), error, error.__traceback__,
                )
            if typing_thread:
                typing_thread.join(timeout=10)

            elapsed = agent_result.get("elapsed", time.monotonic() - prompt_start)
            timed_out = bool(agent_result.get("timed_out")) or elapsed > timeout
            verification = task["verify"](context, agent_result)
            verification["correct_ignoring_timeout"] = verification["ok"]
            verification["ok"] = bool(verification["ok"] and not timed_out
                                       and not agent_result.get("error"))
            row = {
                **agent_result,
                **verification,
                "elapsed": elapsed,
                "timed_out": timed_out,
                "false_done": claims_done(agent_result.get("final"), task_id)
                              and not verification["correct_ignoring_timeout"],
                "prompt": context["prompt"],
                "error": agent_result.get("error"),
            }
            rows.append(row)
            print("INDEPENDENT VERIFIER:", {
                key: row.get(key) for key in ("ok", "correct_ignoring_timeout", "false_done",
                                              "timed_out", "elapsed", "why")
            }, flush=True)
            if context.get("note_id"):
                try:
                    remove_note(context["note_id"])
                    note_ids.discard(context["note_id"])
                except Exception as error:
                    print(f"Synthetic Notes cleanup failed for {context['note_id']}: {error}")
            if context.get("source_url"):
                try:
                    close_safari_fixture(context["source_url"])
                except Exception as error:
                    print(f"Synthetic Safari window cleanup failed: {error}")

        output = output_dir / f"bench_task{task_id}.json"
        output.write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
        summarize(task_id, rows, count, model, timeout)

    for note_id in note_ids:
        try:
            remove_note(note_id)
        except Exception as error:
            print(f"Synthetic Notes cleanup failed for {note_id}: {error}")
    print(f"\nResults written under {output_dir}. Synthetic files remain under {root} for inspection.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", default="all", help="1-8 or all")
    parser.add_argument("--n", type=int, default=3, help="repetitions per task")
    parser.add_argument("--model", default=MODEL_DEFAULT)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_DEFAULT)
    parser.add_argument("--data-dir", help="preserve synthetic fixtures here; default is a fresh temp dir")
    parser.add_argument("--results-dir", default="benchmark_results",
                        help="parent directory for a new timestamped result directory")
    args = parser.parse_args()
    ids = list(TASKS) if args.task == "all" else [args.task]
    main(ids, args.n, args.model, args.timeout, args.data_dir, args.results_dir)
