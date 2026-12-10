from ApplicationServices import kAXHelpAttribute
from agent.observe import observe_window, read_attr
from observe_demo import find_pid

pid = find_pid("TextEdit")
snap = observe_window(pid)

for n in snap.nodes:
    if n.role == "AXButton":
        h = snap.handles[n.id]
        print(n.id,
              "help=", repr(read_attr(h, kAXHelpAttribute)),
              "ident=", repr(read_attr(h, "AXIdentifier")))