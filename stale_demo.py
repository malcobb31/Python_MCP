from ApplicationServices import kAXValueAttribute

from agent.observe import observe_window, read_attr
from observe_demo import find_pid


def text_area(snap):
    return next(n for n in snap.nodes if n.role == "AXTextArea")


pid = find_pid("TextEdit")

a = observe_window(pid)
ta_a = text_area(a)
print("first :", ta_a.id, repr(ta_a.value))

input("\nIn TextEdit, replace the text with something different, then press Enter here... ")

b = observe_window(pid)
ta_b = text_area(b)
print("second:", ta_b.id, repr(ta_b.value))

print("\nreading the OLD handle", ta_a.id, "directly:")
print(repr(read_attr(a.handles[ta_a.id], kAXValueAttribute)))