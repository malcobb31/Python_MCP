# Design note

## What the model sees

The model sees one app window at a time: role, title, description, a value capped at 200
characters, enabled/focused state, and depth in the accessibility tree. A short TextEdit note
recommends plain text. Each ID has a process-lifetime snapshot version and a walk-order index;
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
target value changes to the requested value. `focus` is verified only when the accessibility
focused state becomes true. `select` is verified only when the same row becomes
selected. Clicks, keys and scrolls are always reported as `delivered-unverified`, with the tree diff,
because a change alone does not prove the intended effect. `save`
is verified when the window title changes or TextEdit exposes a labelled file proxy; that is GUI
evidence of a save, not proof of file bytes. The benchmark separately reads files, checks source
and destination contents, and checks the Notes input and focus monitor. It never
trusts the model's claim to be done; task 1 compares the reported number with the known value.

Keyboard events use `CGEventPostToPid`; `set_text` writes the named AX value. The focus tool asks
the target element for AX focus and checks the resulting tree without calling `activate` or
raising a window. Scroll events are posted to the target process with the target element's AX
bounds as the event location; the physical cursor is not moved. The benchmark's focus monitor
samples the front app and pointer every 20 ms for the whole run.

The tree is a partial view. It is limited to 400 nodes and depth 12, values are shortened, and
some AX attributes can be unreadable. Writes require a process launch token and a window
identity: a WindowServer window number matched to AX bounds or, failing that, a corroborated AX
identifier. Actions stop when neither is available. The matching filter (layer, alpha, size, and bounds) still needs validation on more
apps and display configurations. A 20 ms sampler can miss shorter focus transitions. Save's
title/proxy check cannot prove the contents written to disk; the independent benchmark verifier
catches that for its fixtures.

## One approach ruled out

We ruled out treating a tree index or window title as identity. Titles can change on Save and walk
indices can shift; IDs are versioned, and targets must also have a unique role/label path in the
latest tree.
