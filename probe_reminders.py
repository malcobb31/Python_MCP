#!/usr/bin/env python3
"""Probe Reminders' AX tree: what is readable, settable, pressable, and does a write reach the real model.

Run from ~/Documents/Python_MCP with the venv active, after `python reminders_setup.py`:
    python probe_reminders.py 2>&1 | head -80        # dump tree only (read-only)
    python probe_reminders.py --try 2>&1 | tail -50   # also run write experiments on list 'bench'

Experiments (only touch synthetic list 'bench'; rerun reminders_setup.py to reset):
  A) rename "item 3" via AXValue write, verify through AppleScript (independent of AX)
  B) if the model did not change: send Return per-pid (background commit), verify again
  C) AXPress the checkbox in the "item 4" row, verify `completed` through AppleScript
Everything printed is observed output; interpretations in the final block are HYPOTHESES.
"""
import argparse
import re
import subprocess
import sys
import time

from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCopyActionNames,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementIsAttributeSettable,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
)
from Quartz import CGEventCreateKeyboardEvent, CGEventPostToPid

LIST = "bench"
APP = "Reminders"


def find_pid(name):
    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.localizedName() == name:
            return a.processIdentifier()
    return None


def attr(el, name):
    err, val = AXUIElementCopyAttributeValue(el, name, None)
    return val if err == 0 else None


def get_window(app):
    # AXWindows is unreliable (finding 3): try main, focused, then windows list.
    for name in ("AXMainWindow", "AXFocusedWindow"):
        w = attr(app, name)
        if w is not None:
            return w, name
    ws = attr(app, "AXWindows")
    if ws:
        return ws[0], "AXWindows[0]"
    return None, None


def walk(root, max_nodes=400, max_depth=14):
    nodes = []

    def rec(el, depth, parent):
        if len(nodes) >= max_nodes or depth > max_depth:
            return
        idx = len(nodes)
        err, sett = AXUIElementIsAttributeSettable(el, "AXValue", None)
        err2, acts = AXUIElementCopyActionNames(el, None)
        nodes.append({
            "i": idx, "el": el, "depth": depth, "parent": parent,
            "role": attr(el, "AXRole"),
            "title": attr(el, "AXTitle"),
            "desc": attr(el, "AXDescription"),
            "value": attr(el, "AXValue"),
            "settable": bool(sett) if err == 0 else False,
            "actions": list(acts) if err2 == 0 and acts else [],
        })
        for k in (attr(el, "AXChildren") or []):
            rec(k, depth + 1, idx)

    rec(root, 0, None)
    return nodes


def label(n):
    for k in ("value", "title", "desc"):
        v = n[k]
        if v not in (None, ""):
            return str(v)
    return ""


def dump(nodes):
    for n in nodes:
        acts = ",".join(a.replace("AX", "") for a in n["actions"])
        print(
            f"{n['i']:3} {'  ' * n['depth']}{n['role']}"
            f" t={str(n['title'])[:30]!r} d={str(n['desc'])[:30]!r} v={str(n['value'])[:30]!r}"
            f"{' [SETTABLE]' if n['settable'] else ''}{' acts=' + acts if acts else ''}"
        )
    print(f"-- {len(nodes)} nodes (cap 400)")


def subtree(nodes, i):
    d = nodes[i]["depth"]
    out = []
    for n in nodes[i + 1:]:
        if n["depth"] <= d:
            break
        out.append(n)
    return out


def osa(script):
    p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if p.returncode != 0:
        print(f"osascript failed: {p.stderr}", file=sys.stderr)
    return p.stdout.strip()


def model_state():
    return osa(f'''
tell application "Reminders"
    set out to ""
    repeat with r in (reminders of list "{LIST}")
        set out to out & (name of r) & " [done=" & (completed of r) & "]; "
    end repeat
    return out
end tell''')


def post_key(pid, code):
    for down in (True, False):
        ev = CGEventCreateKeyboardEvent(None, code, down)
        CGEventPostToPid(pid, ev)
        time.sleep(0.03)


def find_text(nodes, text):
    c = [n for n in nodes if text in (str(n["value"]), str(n["title"]), str(n["desc"]))]
    settable = [n for n in c if n["settable"]]
    return (settable or c or [None])[0]


def experiments(pid, app, nodes):
    print("\n=== EXPERIMENTS ===")
    print("model before:", model_state())

    # A) rename
    t3 = find_text(nodes, "item 3")
    if t3 is None:
        print("A) no node with text 'item 3' found in AX tree (is list 'bench' selected in the window?)")
    else:
        print(f"A) target node #{t3['i']} role={t3['role']} settable={t3['settable']}")
        err = AXUIElementSetAttributeValue(t3["el"], "AXValue", "item 3 renamed")
        print(f"A) AXValue write returned err={err}")
        time.sleep(1.0)
        print("A) AX readback  :", attr(t3["el"], "AXValue"))
        print("A) model (AppleScript):", model_state())
        if "item 3 renamed" not in model_state():
            print("B) model unchanged -> sending Return per-pid to try to commit (background)")
            post_key(pid, 36)
            time.sleep(1.0)
            print("B) AX readback  :", attr(t3["el"], "AXValue"))
            print("B) model (AppleScript):", model_state())

    # C) checkbox press in the row of 'item 4'
    t4 = find_text(nodes, "item 4")
    if t4 is None:
        print("C) no node with text 'item 4'")
    else:
        j = t4["parent"]
        box = None
        while j is not None:
            sub = subtree(nodes, j)
            others = [n for n in sub if re.fullmatch(r"item \d+", label(n)) and label(n) != "item 4"]
            if others:
                break  # climbed into a container holding other rows
            boxes = [n for n in sub if n["role"] in ("AXCheckBox", "AXButton", "AXRadioButton")
                     and "AXPress" in n["actions"]]
            if boxes:
                box = boxes[0]
                break
            j = nodes[j]["parent"]
        if box is None:
            print("C) no pressable checkbox/button found inside the item 4 row")
        else:
            print(f"C) pressing node #{box['i']} role={box['role']} desc={box['desc']!r} val={box['value']!r}")
            err = AXUIElementPerformAction(box["el"], "AXPress")
            print(f"C) AXPress returned err={err}")
            time.sleep(1.0)
            print("C) model (AppleScript):", model_state())

    print("\nInterpretation guide (HYPOTHESES until you paste output):")
    print("- A model shows 'item 3 renamed' => titles settable+committed via AX in background.")
    print("- A AX readback changed but model not, B fixes it => needs Return commit (per-pid works).")
    print("- Neither => rename not drivable here; fallback is Notes or state it in the design note.")
    print("- C done=true => completion drivable; 'move between lists' still needs a separate probe (drag is not AX).")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--try", dest="try_", action="store_true", help="run write experiments on list 'bench'")
    args = ap.parse_args()

    pid = find_pid(APP)
    if pid is None:
        sys.exit("Reminders is not running. Run: python reminders_setup.py")
    app = AXUIElementCreateApplication(pid)
    win, src = get_window(app)
    if win is None:
        sys.exit("No window via AXMainWindow/AXFocusedWindow/AXWindows. Open Reminders window and retry.")
    print(f"pid={pid} window via {src} title={attr(win, 'AXTitle')!r}")
    nodes = walk(win)
    dump(nodes)
    if args.try_:
        experiments(pid, app, nodes)


if __name__ == "__main__":
    main()
