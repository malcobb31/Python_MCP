#!/usr/bin/env python3
"""READ-ONLY identity diagnostic. Changes nothing in any app.

Run from ~/Documents/Python_MCP with the venv active, while the Finder window(s) you care about are open
(ideally right after a benchmark run, so any leftover windows are still there):

    python diag_identity.py Finder 2>&1 | grep -v '^{"ts"'

It prints, in order:
  1. every AX window candidate (title, role, source, AXIdentifier, geometry)
  2. every WindowServer window for the pid and whether it counts as "plausible"
  3. for each AX window: how match_window_server() would match it, and WHY it returns None if it does
  4. two back-to-back snapshots built the same way run_action() builds them (observe, then observe by
     title), their process_token / window_identity, and the first nodes that differ
"""
import sys

from AppKit import NSWorkspace
from ApplicationServices import AXUIElementCreateApplication, kAXTitleAttribute

from agent.observe import (
    _window_candidates, _try_read_attr, ax_geometry, observe_window, _process_start_token,
)
from agent.windows import server_windows, plausible_windows, match_window_server
from agent.pipeline import _signature_value, _identity_problems

TOL = 12.0  # must match agent.windows.match_window_server's default tolerance


def find_pid(name):
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        if app.localizedName() == name:
            return app.processIdentifier()
    return None


def node_tuple(n):
    return (n.depth, n.role, n.title, n.desc, _signature_value(n), n.enabled, n.focused, n.parent)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "Finder"
    pid = find_pid(name)
    if pid is None:
        sys.exit(f"{name} is not running")
    print(f"APP={name} PID={pid} process_token={_process_start_token(pid)!r}")

    ax_app = AXUIElementCreateApplication(pid)

    print("\n== 1. AX window candidates ==")
    ax_windows, seen = [], set()
    for window, source in _window_candidates(ax_app):
        key = str(window)
        role = _try_read_attr(window, "AXRole")
        title = _try_read_attr(window, kAXTitleAttribute)
        ident = _try_read_attr(window, "AXIdentifier")
        geom = ax_geometry(window)
        dup = key in seen
        seen.add(key)
        print(f"  via={source:8} role={role} title={title!r} axid={ident!r} geom={geom} dup_of_earlier={dup}")
        if role == "AXWindow" and not dup:
            ax_windows.append((window, title, geom))

    print("\n== 2. WindowServer windows for this pid ==")
    plaus_ids = {w["id"] for w in plausible_windows(pid)}
    all_ws = server_windows(pid)
    unnamed = sum(1 for w in all_ws if not w.get("name"))
    for w in all_ws:
        flag = "PLAUSIBLE" if w["id"] in plaus_ids else "ignored  "
        print(f"  {flag} id={w['id']} layer={w['layer']} alpha={w['alpha']} onscreen={w['onscreen']} "
              f"name={w['name']!r} bounds=({w['x']},{w['y']},{w['w']},{w['h']})")
    print(f"  -> {unnamed}/{len(all_ws)} WindowServer windows have no name. If most are unnamed, the process "
          "probably lacks Screen Recording permission and title matching cannot work (HYPOTHESIS).")

    print("\n== 3. match_window_server() per AX window ==")
    plaus = plausible_windows(pid)
    for _window, title, geom in ax_windows:
        title_matches = [w["id"] for w in plaus if title and w.get("name") == title]
        geom_matches = []
        if geom is not None:
            for w in plaus:
                try:
                    b = (float(w["x"]), float(w["y"]), float(w["w"]), float(w["h"]))
                except (TypeError, ValueError):
                    continue
                if all(abs(a - e) <= TOL for a, e in zip(b, geom)):
                    geom_matches.append(w["id"])
        result = match_window_server(pid, title=title, geometry=geom)
        print(f"  title={title!r}: title_matches={title_matches} geometry_matches={geom_matches} "
              f"-> {('CGWindow:' + str(result['id'])) if result else None}")
        same_title = sum(1 for _w, t, _g in ax_windows if t == title)
        if same_title > 1:
            print(f"     NOTE: {same_title} AX windows share the title {title!r}; title alone cannot identify one.")

    print("\n== 4. Two snapshots built the way run_action() builds them ==")
    a = observe_window(pid)
    b = observe_window(pid, title=a.window_title)
    for label, s in (("A  observe(pid)", a), ("B  observe(pid,title=A.title)", b)):
        print(f"  {label}: version={s.version} nodes={len(s.nodes)} title={s.window_title!r} "
              f"token={s.process_token!r} window_identity={s.window_identity!r} read_errors={s.read_errors} "
              f"truncated={s.truncated}")
    print(f"  identity problems (A as 'before', B as 'live'): {_identity_problems(a, b) or 'none'}")
    print(f"  same window_identity in A and B: {a.window_identity == b.window_identity}")

    ta, tb = [node_tuple(n) for n in a.nodes], [node_tuple(n) for n in b.nodes]
    print(f"  node count A={len(ta)} B={len(tb)}")
    shown = 0
    for i in range(max(len(ta), len(tb))):
        x = ta[i] if i < len(ta) else None
        y = tb[i] if i < len(tb) else None
        if x != y:
            print(f"   first differences at index {i}:\n     A={x}\n     B={y}")
            shown += 1
            if shown >= 5:
                break
    if shown == 0:
        print("  trees are identical node-for-node")


if __name__ == "__main__":
    main()
