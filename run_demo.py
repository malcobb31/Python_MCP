from agent.observe import observe_window
from agent.pipeline import run_press
from observe_demo import find_pid

pid = find_pid("TextEdit")
before = observe_window(pid)
bold = next(n for n in before.nodes if n.desc == "bold")
print("before:", bold.id, "value", bold.value)

new = '0' if bold.value == '1' else '1'
r = run_press(pid, bold.id, before, "value", new)
r.pop("snapshot")
print(r)