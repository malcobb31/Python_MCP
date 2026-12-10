from agent.observe import observe_window
from agent.diff import diff_changes, diff_nodes
from observe_demo import find_pid

pid = find_pid("TextEdit")
a = observe_window(pid)
input("In TextEdit, type one letter (or Cmd+Shift+T to show/hide the ruler), then press Enter... ")
b = observe_window(pid)

added, removed = diff_nodes(a, b)
changes, title = diff_changes(a, b)
print("added:  ", [(n.role, n.desc or n.title) for n in added])
print("removed:", [(n.role, n.desc or n.title) for n in removed])
print("title:  ", title)
for fp, field, old, new in changes:
    print("changed:", fp[-1], field, repr(old), "->", repr(new))