from agent.observe import observe_window
from agent.precheck import precheck, Rejected
from observe_demo import find_pid

pid = find_pid("TextEdit")
snap = observe_window(pid)
snap2 = observe_window(pid)   # now s(N+1) is the latest

bold = next(n for n in snap2.nodes if n.desc == "bold")
anon = next(n for n in snap2.nodes if n.role == "AXButton" and not (n.desc or n.title))
old_id = bold.id.replace(f"s{snap2.version}:", f"s{snap.version}:")

for label, node_id in (("fresh strong", bold.id), ("stale", old_id), ("weak", anon.id)):
    try:
        precheck(node_id, snap2)
        print(label, "-> OK")
    except Rejected as e:
        print(label, "->", e)