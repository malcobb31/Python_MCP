from agent.observe import observe_window, fingerprint, strength
from observe_demo import find_pid

snap = observe_window(find_pid("TextEdit"))
for n in snap.nodes:
    if n.role in ("AXTextArea", "AXButton", "AXCheckBox"):
        print(n.id, n.role, strength(snap, n.id), fingerprint(snap, n.id))