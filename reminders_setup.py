#!/usr/bin/env python3
"""Create synthetic Reminders list 'bench' with 5 items and show it.

Run from ~/Documents/Python_MCP with the venv active:
    python reminders_setup.py

First run triggers a macOS Automation prompt (Terminal/VS Code -> Reminders). Allow it.
Deletes and recreates ONLY a list named 'bench'.
"""
import subprocess
import sys
import time

LIST = "bench"
N = 5

CREATE = f'''
tell application "Reminders"
    if exists list "{LIST}" then delete list "{LIST}"
    set l to make new list with properties {{name:"{LIST}"}}
    repeat with i from 1 to {N}
        make new reminder at end of l with properties {{name:"item " & i}}
    end repeat
end tell
'''

SHOW = f'''
tell application "Reminders"
    activate
    show list "{LIST}"
end tell
'''

READ = f'''
tell application "Reminders"
    set out to ""
    repeat with r in (reminders of list "{LIST}")
        set out to out & (name of r) & " | completed=" & (completed of r) & linefeed
    end repeat
    return out
end tell
'''


def osa(script: str, check: bool = True) -> str:
    p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if p.returncode != 0:
        print(f"osascript failed (rc={p.returncode}):\n{p.stderr}", file=sys.stderr)
        if check:
            sys.exit(1)
    return p.stdout


def main() -> None:
    osa(CREATE)
    time.sleep(1.0)
    # HYPOTHESIS: `show list` exists in this macOS's Reminders dictionary. Non-fatal if not.
    osa(SHOW, check=False)
    time.sleep(1.0)
    print(osa(READ))
    print("Reminders list 'bench' ready. If the window did not select the list, click it once in the sidebar.")


if __name__ == "__main__":
    main()
