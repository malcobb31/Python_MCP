MAC AX ACTION / WINDOW IDENTITY PATCH

Included files (copy these over the corresponding files in Python_MCP):
  server.py                 project root
  agent/observe.py          agent/
  agent/act.py              agent/
  agent/windows.py          agent/
  agent/pipeline.py         agent/
  agent/menu.py             agent/ (included from the supplied code; defensive error handling)

Main changes
1. server.press_key and agent.act normalize modifier formats such as cmd+shift,
   shift+cmd, cmd,shift, command+option, and option/control aliases.
2. agent.observe no longer calls PyObjC's unsupported AXValueGetValue wrapper.
   It safely parses AXValueRef's labelled representation for AXPosition/AXSize.
   That fixes geometry matching without risking a Python process crash.
3. agent.windows matches AX windows to one unique WindowServer window by exact
   unique title first, then geometry with a 12-point tolerance. Ambiguous matches
   return None rather than guessing.
4. agent.pipeline accepts either a unique AXIdentifier or a matched CGWindow id,
   always paired with the NSRunningApplication launch-date process token.
   It does NOT bypass stale-ID or ambiguous-target checks.
5. The pipeline ignores the aggregate read_errors counter in snapshot equality;
   it is telemetry, not UI identity. Actual node attributes remain compared.
6. When an action opens/replaces the selected window, the pipeline returns the
   newly observed snapshot and invalidates old IDs instead of losing the new state.
7. Optional AX failures are handled consistently during pre/post-action checks.

Install from the Python_MCP project root. The ZIP extracts into mac_ax_action_fix/:

  cp server.py server.py.before_action_fix.bak
  cp agent/observe.py agent/observe.py.before_action_fix.bak
  cp agent/act.py agent/act.py.before_action_fix.bak
  cp agent/windows.py agent/windows.py.before_action_fix.bak
  cp agent/pipeline.py agent/pipeline.py.before_action_fix.bak

Then, after extracting the ZIP to /tmp/mac_ax_action_fix:

  cp /tmp/mac_ax_action_fix/server.py ./server.py
  cp /tmp/mac_ax_action_fix/agent/observe.py ./agent/observe.py
  cp /tmp/mac_ax_action_fix/agent/act.py ./agent/act.py
  cp /tmp/mac_ax_action_fix/agent/windows.py ./agent/windows.py
  cp /tmp/mac_ax_action_fix/agent/pipeline.py ./agent/pipeline.py
  cp /tmp/mac_ax_action_fix/agent/menu.py ./agent/menu.py

Compile:
  .venv/bin/python -m py_compile server.py agent/observe.py agent/act.py \
      agent/windows.py agent/pipeline.py agent/menu.py

Then validate only Task 2 or Task 3 first:
  .venv/bin/python -u bench.py --task 2 --n 1 --timeout 120 --model openrouter/free

Do not weaken agent.precheck. A repeated, unlabelled Finder row will still be
rejected as ambiguous; select a uniquely labelled child/element instead.

Limitations
- The source has been syntax-checked and helper logic has been tested against
  representative AXValue descriptions in this build environment. The macOS AX
  and WindowServer APIs cannot be executed here; validate the live result on Mac.
- OpenRouter free-provider 429s are independent of these local code fixes. The
  `openrouter/free` router can still be rate-limited during a long multi-task run.
