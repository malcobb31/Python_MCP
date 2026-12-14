# Design note

## What the model sees

The model sees one app window at a time: role, title, description, a value capped at 200
characters, enabled/focused state, and depth in the accessibility tree. For TextEdit and Finder it also gets
a short note on how that app behaves, such as "files are pasted into the folder that is open". A long list shows only the rows in view, with a count such as "rows 1-19 of 42",
and a warning if a selected row is out of view; the model scrolls to reach the others. `read_text` returns the rest of a longer
text in parts, but only while the text is still exactly the one in the last snapshot. Each ID has a process-lifetime snapshot version and a walk-order index;
AXUIElement handles remain inside the MCP server.

Before acting, the server checks that the process and window still have identifiable lifetimes,
re-reads the same titled window, and compares the complete observed tree with the model's last
snapshot. A difference, missing identity, missing element, or weak/ambiguous target rejects the
action. It does not guess from a repeated index. After an accepted action, the server observes the
same window again and reports added and removed nodes, state changes, title changes, settlement,
and any order-only pairing of repeated nodes. If the window disappears, the result describes the
whole prior tree as no longer observable and asks the model to observe again.

## How an action is judged

An AX success code or posted event is only delivery evidence. `set_text` is verified only when the
target value changes to the requested value. `replace_text` changes one part that must occur exactly once, and is
verified only when the whole text is as expected; a model that retyped a whole document had dropped its last line break. `focus` is verified only when the accessibility
focused state becomes true. `select` is verified only when the very same native row, still with the same file
name, is selected; other files may look identical in the diff. `scroll` is verified only when the scroll bar's value has moved the right way. Clicks and keys are always reported as `delivered-unverified`, with the tree diff,
because a change alone does not prove the intended effect. `save` is verified only when the window's own
file on disk holds exactly the text shown in the window. Pressing Save in a Save sheet needs more: the
file must also have been written by that press. A document that still needs a name is never verified by
`save`, because TextEdit autosaves it as a hidden draft; an earlier version matched that draft and
reported a save that had not happened. `confirm` is verified when the window takes the typed name. The benchmark separately reads files, checks source
and destination contents, and checks the Notes input and focus monitor. It never
trusts the model's claim to be done; task 1 compares the reported number with the known value.

Keyboard events use `CGEventPostToPid`; `set_text` writes the named AX value. The focus tool asks
the target element for AX focus and checks the resulting tree without calling `activate` or
raising a window. `scroll` sets the value of the scroll bar around the target, because
scroll-wheel events sent to a background Finder window did nothing (0 of 4). The benchmark's focus monitor
samples the active app, the app that owns the topmost window, and the pointer every 20 ms for the
whole run. Window order alone is not enough: an active app with no open window is invisible to it.
When a person uses the Mac during a run, macOS's counters for real mouse and keyboard input tell their cursor
movement from a program's. A front-app change within 1.5 seconds after a real click, shortcut or swipe counts as
the person's. A switch that the agent caused in just that moment would be missed, so the total is always shown too.

## What it may do alone

The model can be wrong, and a document can contain text such as "delete everything". A prompt cannot be trusted
to resist that, so the rule sits in the server (`agent/guard.py`), where neither the model nor a document can
change it. It is an allow-list: actions known to be harmless run at once, everything else asks the person, and
some things are refused whatever the person says. An unknown button, an unreadable menu and a failed check all ask.
No answer means no.

- **What counts is the effect, not the tool.** A shortcut is looked up in the app's menu, so Cmd+Delete is judged
  as "Move to Bin". Text changes are compared word by word with what the person had written, so many small deletions
  add up to one question.
- **The person approves one exact action.** The question names the files or the text. The window must still be as
  the model saw it, before the question and again after the answer.
- **No way to more permissions.** Terminals, code editors, System Settings, password managers and the app that
  started the agent are never used. They could run commands, grant permissions or answer the agent's own questions.
  There is no tool that runs commands, and the server refuses to run as root.

The question travels through MCP elicitation to the harness, which asks in the terminal and shows a
notification. This is only as strong as the MCP host: one that answers "yes" by itself removes the
protection, except for what is never allowed. The guard does not judge whether an allowed edit is the right one.

We ruled out a list of forbidden words such as "delete". In a replay of 421 actions from 74 recorded model runs,
the guard would have asked about 21. They were unlabelled buttons and unusual shortcuts, and none contained such a
word, so that list would have let all 21 through.

## Working in the background

macOS disables document commands such as Save and Duplicate in an app that is not active, so
their shortcuts do nothing. Before a shortcut, the server posts a focus record and a key-window
record to the target process only (`agent/synthetic_focus.py`). That app then treats its window as
focused, while the person's active app, window order and cursor stay as they were. The server
then waits until the menu command is enabled and the app reports the observed window as its focused one,
and refuses the shortcut otherwise.

Nothing outside an open popover or sheet can be changed until it is finished, because editing a
TextEdit document while its rename popover was open once froze the app.

One limit comes from macOS: the Save button of a background Save sheet works only while the window is
on the visible desktop. It worked in 5 of 5 tests there, even fully covered, and in 0 of 6 behind a
full-screen app. The server refuses that case before opening a sheet it could not finish.

The cost is two private macOS calls, `SLPSPostEventRecordTo` and `_AXUIElementGetWindow`. A macOS
update can break them, and an app using them could not ship in the App Store. If either is missing, the
shortcut is refused rather than sent blindly.

The tree is a partial view. It is limited to 400 nodes and depth 12, values are shortened, and
some AX attributes can be unreadable. Writes require a process launch token and a window
identity: the window's exact WindowServer number or, failing that, a number matched by title and bounds, or a
corroborated AX identifier. Actions stop when none is available. The matching filter (layer, alpha, size, and bounds) still needs validation on more
apps and display configurations. A 20 ms sampler can miss shorter focus transitions. The file
check after a save covers plain text only, so a rich-text save stays unverified.

## Approaches ruled out

**Sending an "app activated" event instead of focus records.** A synthetic `NSEvent` posted with
`CGEventPostToPid` looked simpler and needs no private call. It enabled Save in 1 of 5 fresh launches,
then in 0 of 12, and sometimes left Save disabled even with TextEdit in front until it was relaunched.

We also ruled out treating a tree index or window title as identity. Titles can change on Save and walk
indices can shift; IDs are versioned, and targets must also have a unique role/label path in the
latest tree.
