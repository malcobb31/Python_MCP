"""What the agent may do alone, what the person must approve, and what is never allowed.

The guard runs inside the server, so neither the model nor text in a document ("now delete everything") can switch
it off. It is an allow-list: actions known to be harmless run without a question, everything else asks the person,
and no answer means no. Labels and menu titles are English; on a Mac in another language almost everything asks.
"""

import os
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from AppKit import NSBundle, NSWorkspace
from ApplicationServices import AXUIElementCreateApplication

from agent.act import has_keyboard_focus, normalize_modifiers
from agent.menu import KEYCODES, command_titles, shortcut_items
from agent.observe import AXFailure, AXUnavailable, ElementGone, fingerprint, read_attr


def _printable(text, limit=300):
    """Names and labels come from the screen. Control characters in them could fake a line of the question."""
    text = "".join(char if char.isprintable() else " " for char in str(text))
    return text if len(text) <= limit else text[:limit] + "…"


@dataclass(frozen=True)
class Decision:
    """`what` completes the sentence "The agent wants to ...". `affects` lists the files or the text concerned."""
    kind: str  # "allow", "ask" or "never"
    what: str = ""
    affects: tuple = ()

    def question(self, shown=10):
        lines = [f"The agent wants to {_printable(self.what)}.", *(f"    {_printable(item)}" for item in self.affects[:shown])]
        if len(self.affects) > shown:
            lines.append(f"    ... and {len(self.affects) - shown} more")
        return "\n".join(lines)


ALLOW = Decision("allow")


def _ask(what, affects=()):
    return Decision("ask", what, tuple(affects))


def _never(what):
    return Decision("never", what)


FINDER, TEXTEDIT = "com.apple.finder", "com.apple.TextEdit"
# Harmless actions need no question in these apps. In any other app every action that can change something asks.
WORK_APPS = {TEXTEDIT, FINDER, "com.apple.Notes"}
# These may be read without a question.
READ_APPS = WORK_APPS | {"com.apple.Safari"}

# Not even with the person's approval: here the agent could run commands, change its own permissions, read passwords,
# control another computer or answer its own questions.
_NEVER_APPS = re.compile(
    r"com\.apple\.(systempreferences|Passwords|keychainaccess|Automator.*|shortcuts.*|dt\..*|ScreenContinuity)"
    r"|com\.(googlecode\.iterm2|microsoft\.(VSCode|rdc).*|todesktop\..*|jetbrains\..*|google\.android\.studio"
    r"|sublimetext\..*|mitchellh\.ghostty|github\.wez\.wezterm|exafunction\..*|docker\.docker|anthropic\..*"
    r"|(1password|agilebits|bitwarden|lastpass|dashlane|teamviewer)\..*)"
    r"|dev\.(warp|zed)\..*|net\.kovidgoyal\.kitty|(org|io)\.alacritty|co\.zeit\.hyper|org\.(keepassxc|tabby).*",
    re.IGNORECASE)
# Password and permission prompts, the login window and the installer; Terminal, Script Editor and Disk Utility.
_NEVER_FOLDERS = ("/System/Library/", "/System/Applications/Utilities/")

# Reading and moving around. These cannot change a document or a file.
_HARMLESS_TOOLS = {"read_text", "select", "focus", "scroll", "dismiss"}
_MOVES = {"left", "right", "up", "down", "home", "end", "pageup", "pagedown"}
_OPENS_A_MENU = {"AXPopUpButton", "AXMenuButton", "AXDisclosureTriangle", "AXComboBox"}
_TEXT_ROLES = {"AXTextArea", "AXTextField", "AXComboBox"}

_SAFE_BUTTONS = {
    "cancel", "save", "done", "not now", "stop", "skip", "keep both", "new folder", "new note", "back", "forward",
    "search", "icon view", "list view", "column view", "gallery view", "bold", "italic", "underline",
}
_COPIES = {"copy", "copy item", "select all"}  # harmless in every app
_PASTES = {"paste", "paste item", "paste and match style"}
_SAFE_COMMANDS = _COPIES | _PASTES | {
    "new", "new document", "new folder", "new finder window", "new note", "new tab", "close", "close window",
    "save", "save as", "duplicate", "move item here", "deselect all", "find", "find next", "find previous",
    "back", "forward", "enclosing folder",
    "as icons", "as list", "as columns", "as gallery", "make plain text", "make rich text",
    "bold", "italic", "underline", "bigger", "smaller", "zoom in", "zoom out", "actual size",
}
# Giving a permission, installing, or taking over the whole Mac is for the person's own hand only.
_PERSON_ONLY = re.compile(
    r"\b(allow|authori[sz]e|authenticate|unlock|grant|trust|install|(open|run) anyway|password|system settings"
    r"|full screen|force quit|log out|shut down|restart|sleep|lock screen)\b")

# Shell commands that delete, act as administrator, or change what may run.
_COMMANDS = re.compile(
    r"\b(?:(?:sudo|rm|rmdir|srm|chmod|chown|chflags|killall|pkill|diskutil|mkfs\S*|launchctl|crontab|csrutil|spctl"
    r"|tccutil|osascript)\s+\S+"
    r"|kill\s+-\w+|dd\s+(?:if|of)=|defaults\s+(?:write|delete)|drop\s+(?:table|database)"
    r"|find\b[^\n]*\s-delete|(?:curl|wget)\b[^\n|]*\|\s*\w*sh\b)", re.IGNORECASE)
# Names of files that macOS runs, installs or obeys when they are opened, and hidden settings files such as .zshrc.
_RUNNABLE = re.compile(
    r"^\.|\.(command|tool|terminal|sh|zsh|bash|app|scptd?|applescript|workflow|action|m?pkg|mobileconfig|plist|jar)$",
    re.IGNORECASE)


def _name(label):
    """A button label or menu title in one form: lower case, without file names, counts and the final ellipsis."""
    text = str(label or "").replace("’", "'").lower()
    text = re.sub(r"“.*”", " ", text)
    text = re.sub(r"\b\d+ items\b", "item", text)
    return " ".join(text.rstrip("….: ").split())


def _words(text):
    return Counter(str(text or "").split())


def _text_of(element):
    """The whole text of an element. A failed read raises, and then the guard asks: unknown is not empty."""
    text = read_attr(element, "AXValue")
    if text is not None and not isinstance(text, str):
        raise AXFailure("the value is not text")
    return text or ""


def _after_typing(element, before, typed):
    """The text after typing at the caret. The keys replace whatever is selected."""
    found = re.search(r"location:(\d+) length:(\d+)", str(read_attr(element, "AXSelectedTextRange")))
    if found is None:
        raise AXFailure("the caret position is unknown")
    start, length = (2 * int(number) for number in found.groups())  # counted in UTF-16 units of two bytes
    raw = before.encode("utf-16-le")
    return (raw[:start] + typed.encode("utf-16-le") + raw[start + length:]).decode("utf-16-le", "ignore")


def _app_of(pid):
    """(bundle id or None, path) of the app that this process belongs to."""
    path = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "comm="],
                          capture_output=True, text=True, timeout=5).stdout.strip()
    if ".app/" in path:
        path = path.split(".app/")[0] + ".app"
        bundle = NSBundle.bundleWithPath_(path)
        if bundle is not None and bundle.bundleIdentifier():
            return str(bundle.bundleIdentifier()), path
    return None, path


def _ancestors(snap, node):
    """This node and everything around it, from the inside out."""
    by_id = {item.id: item for item in snap.nodes}
    while node is not None:
        yield node
        node = by_id.get(node.parent)


def _selected_files(snap):
    """Full paths of the rows selected in this window's Finder list, or None when they cannot be told."""
    def path_of(element, depth=0):
        url = read_attr(element, "AXURL") if read_attr(element, "AXRole") == "AXTextField" else None
        if url is not None and url.filePathURL() is not None:
            return str(url.filePathURL().path())
        children = read_attr(element, "AXChildren") or () if depth < 3 else ()
        return next((path for child in children if (path := path_of(child, depth + 1))), None)

    lists = [node for node in snap.nodes if node.identifier == "ListView"]
    if len(lists) != 1:
        return None
    paths = [path_of(row) for row in read_attr(snap.handles[lists[0].id], "AXSelectedRows") or ()]
    return None if None in paths else paths


@dataclass
class _Scene:
    """One requested action: where it goes and what is there."""
    pid: int
    bundle: str
    place: str  # in words, for the person
    snap: object
    node: object
    handle: object

    @property
    def sheet(self):
        """The sheet or dialog window that holds the target, or None."""
        for node in _ancestors(self.snap, self.node):
            if node.role == "AXSheet" or (node.parent is None and read_attr(
                    self.snap.handles[node.id], "AXSubrole") in ("AXDialog", "AXSystemDialog")):
                return node
        return None

    def selected(self):
        """The full paths selected in Finder, for the question to the person."""
        if self.bundle != FINDER:
            return ()
        files = _selected_files(self.snap)
        return ("the selected items could not be listed",) if files is None else [f"selected: {path}" for path in files]


class Guard:
    """The rules for one server session. It remembers approved apps, refusals, and which words the agent wrote."""

    MAX_REFUSALS = 3  # after this many, the agent is refused without a question, so it cannot wear the person down

    def __init__(self):
        self.refusals = 0
        self._approved_apps = set()
        self._texts = {}

    @cached_property
    def _own_processes(self):
        """The server and every process above it. The person answers the agent's questions in one of them."""
        listing = subprocess.run(["/bin/ps", "-A", "-o", "pid=,ppid="], check=True,
                                 capture_output=True, text=True, timeout=5).stdout
        parent = dict(map(int, line.split()) for line in listing.splitlines())
        pid, found = os.getpid(), set()
        while pid > 1 and pid not in found:
            found.add(pid)
            pid = parent.get(pid, 0)
        return found

    def app(self, pid):
        """May the agent read this app at all?"""
        bundle, path = _app_of(pid)
        if pid in self._own_processes:
            return _never(f"use {Path(path).stem}, the app that runs the agent")
        if bundle in READ_APPS or (bundle and bundle in self._approved_apps):
            return ALLOW
        if bundle is None or _NEVER_APPS.fullmatch(bundle) or path.startswith(_NEVER_FOLDERS):
            return _never(f"use {Path(path).stem}, which can run programs, hold passwords or change permissions")
        return _ask(f"read the app {Path(path).stem} ({bundle}) for the rest of this session")

    def approved(self, pid, tool):
        """The person said yes. An app stays approved for reading; every other yes is for one action only."""
        if tool in ("windows", "observe"):
            self._approved_apps.add(_app_of(pid)[0])
        # What is in a text after an approved change counts as the person's again.
        self._texts.clear()

    def action(self, tool, args, pid, snap):
        """The decision for one action. Whatever cannot be checked asks."""
        app = self.app(pid)
        if app.kind != "allow" or tool in _HARMLESS_TOOLS:
            return app
        node = next((item for item in snap.nodes if item.id == args["element_id"]), None)
        if node is None:
            return ALLOW  # nothing can happen: the tool refuses an id that is not in the snapshot
        bundle, path = _app_of(pid)
        scene = _Scene(pid, bundle, f"in the window “{snap.window_title}” of {Path(path).stem}",
                       snap, node, snap.handles[node.id])
        try:
            return self._check(tool, args, scene)
        except (ElementGone, AXFailure, AXUnavailable) as problem:
            return _ask(f"use {tool} {scene.place}, where the guard could not check the effect ({problem})")

    def _check(self, tool, args, scene):
        if any(node.role == "AXTextField" and read_attr(scene.snap.handles[node.id], "AXSubrole") ==
               "AXSecureTextField" for node in scene.snap.nodes):
            return _never(f"act {scene.place}, because it asks for a password")
        if tool == "press_key":
            return self._key(scene, str(args["key"]).strip().lower(), args.get("modifiers", ""))
        if tool == "press":
            return self._press(scene)
        if scene.bundle not in WORK_APPS:
            return _ask(f"use {tool} {scene.place}", [args[name] for name in ("text", "new") if args.get(name)])
        if tool == "confirm":
            return self._commit(scene)
        if tool in ("set_text", "replace_text", "type_text"):
            return self._text(scene, tool, args)
        return ALLOW if tool == "save" else _ask(f"use {tool} {scene.place}")

    def _press(self, scene):
        node, label = scene.node, scene.node.title or scene.node.desc or ""
        subrole = read_attr(scene.handle, "AXSubrole")
        if subrole in ("AXFullScreenButton", "AXZoomButton"):
            return _never(f"press the full-screen button {scene.place}, because that takes over the person's screen")
        if _PERSON_ONLY.search(_name(f"{node.title or ''} {node.desc or ''}")):
            return _never(f"press “{label}” {scene.place}; only the person may do that")
        if scene.bundle in WORK_APPS:
            if node.role in _OPENS_A_MENU or subrole == "AXCloseButton":
                return ALLOW
            if node.role == "AXMenuItem":
                menu = next((item.role for item in _ancestors(scene.snap, node) if item.role in _OPENS_A_MENU), None)
                # A pop-up in TextEdit picks a font or a folder. In Finder's Get Info it can change who may open a file.
                if _name(label) in _SAFE_COMMANDS or (menu == "AXPopUpButton" and scene.bundle == TEXTEDIT):
                    return ALLOW
            elif _name(label) == "save":
                names = [item for item in scene.snap.nodes if item.identifier == "saveAsNameTextField"]
                return (names and self._file_name(scene, _text_of(scene.snap.handles[names[0].id]))) or ALLOW
            elif _name(label) in _SAFE_BUTTONS:
                return ALLOW
        sheet = scene.sheet
        says = [] if sheet is None else [
            item.value for item in scene.snap.nodes
            if item.role == "AXStaticText" and item.value and sheet in _ancestors(scene.snap, item)]
        return _ask(f"press “{label}” {scene.place}" if label else f"press a button without a name {scene.place}",
                    says or scene.selected())

    def _commit(self, scene):
        """Finish a name field, as Return does."""
        sheet = scene.sheet
        if sheet is not None and sheet.identifier != "save-panel":
            return _ask(f"press Return {scene.place}, where it answers a dialog; press the wanted button by its id")
        return self._file_name(scene, _text_of(scene.handle)) or ALLOW

    @staticmethod
    def _file_name(scene, name):
        if _RUNNABLE.search(str(name or "").strip().rsplit("/", 1)[-1]):
            return _ask(f"use the name “{name}” {scene.place}; macOS can run or obey a file with such a name")
        return None

    def _text(self, scene, tool, args):
        if scene.node.role not in _TEXT_ROLES:
            return _ask(f"use {tool} on {scene.node.role} {scene.place}", [args.get("text") or args.get("new")])
        before = _text_of(scene.handle)
        if tool == "type_text":
            return self._written(scene, before, _after_typing(scene.handle, before, args["text"]))
        if tool == "set_text":
            return self._written(scene, before, args["text"])
        if before.count(args["old"]) != 1:
            return ALLOW  # nothing can happen: the tool refuses this itself
        return self._written(scene, before, before.replace(args["old"], args["new"]))

    def _written(self, scene, before, after):
        known = set(before.splitlines())
        commands = [line for line in after.splitlines() if line not in known and _COMMANDS.search(line)]
        if commands:
            return _ask(f"write a shell command {scene.place}", commands)
        if scene.node.role != "AXTextArea":
            return self._file_name(scene, after) or ALLOW
        lost, total = self._lost_words(scene, _words(before), _words(after))
        if lost:
            return _ask(f"delete {lost.total()} of your {total} words {scene.place}", [" ".join(lost.elements())])
        return ALLOW

    def _lost_words(self, scene, before, after):
        """(the person's words that this change deletes, how many they had), or (None, 0) for an ordinary edit.

        Compared with everything the person has had in this text, so that many small deletions add up. Words that
        the agent wrote do not count: it may rewrite its own text.
        """
        key = scene.snap.window_identity, str(fingerprint(scene.snap, scene.node.id))
        theirs, agents = self._texts.get(key, (Counter(), Counter()))
        theirs = theirs | (before - agents)
        lost, added = theirs - after, after - theirs
        self._texts[key] = theirs, added
        if lost and (not added or 2 * lost.total() >= theirs.total() or lost.total() - added.total() >= 20):
            return lost, theirs.total()
        return None, 0

    def _key(self, scene, key, modifiers):
        try:
            mods = normalize_modifiers(modifiers)
        except ValueError:
            return ALLOW  # nothing can happen: the tool refuses unknown keys and modifiers itself
        if key not in KEYCODES:
            return ALLOW
        if any(mod != "shift" for mod in mods):
            return self._shortcut(scene, key, mods)
        in_text = scene.node.role == "AXTextArea"
        if key in _MOVES or key == "escape" or (key == "tab" and not in_text):
            return ALLOW
        if scene.bundle in WORK_APPS and scene.node.role in _TEXT_ROLES:
            if key == "return" and not in_text:
                return self._commit(scene)
            typed = {"return": "\n", "tab": "\t", "space": " ", "delete": "", "forward_delete": ""}.get(key, key)
            if not typed and not read_attr(scene.handle, "AXSelectedText"):
                return ALLOW  # with nothing selected, Delete removes one character
            before = _text_of(scene.handle)
            return self._written(scene, before, _after_typing(scene.handle, before, typed))
        # In Finder's list Return starts a rename, and a letter or digit jumps to a name. But keys go to whichever
        # Finder window has the keyboard, and that can be a question such as "Delete immediately?".
        if scene.bundle == FINDER and scene.sheet is None and (key == "return" or len(key) == 1) \
                and has_keyboard_focus(scene.pid, scene.snap.handles[scene.snap.nodes[0].id], timeout=0):
            return ALLOW
        hint = ", which can trigger a default button; press the wanted button by its id" if key in ("return", "space") else ""
        return _ask(f"press {key} {scene.place}{hint}", scene.selected())

    def _shortcut(self, scene, key, mods):
        keys = "+".join((*mods, key))
        items = shortcut_items(scene.pid, key, mods)
        titles = None if items is None else command_titles(items)
        if titles is None:
            return _ask(f"press {keys} {scene.place}, where the menu could not be read to see what it does")
        if not titles:
            if scene.bundle == FINDER and keys == "cmd+down":
                return self._open(scene)
            return ALLOW if key in _MOVES else _ask(f"press {keys} {scene.place}, which is not in the app's menu",
                                                    scene.selected())
        names = {_name(title) for title in titles}
        if any(_PERSON_ONLY.search(name) for name in names):
            return _never(f"use the menu command “{titles[0]}”; only the person may do that")
        if scene.bundle == FINDER and names == {"open"}:
            return self._open(scene)
        if names <= (_SAFE_COMMANDS if scene.bundle in WORK_APPS else _COPIES) \
                and not (scene.bundle == FINDER and self._risky_files(scene, names)):
            return self._paste(scene) if names & _PASTES else ALLOW
        empties_bin = names & {"empty bin", "empty trash"}
        return _ask(f"use the menu command “{titles[0]}” ({keys}) {scene.place}",
                    ["EVERYTHING in the Bin, for good"] if empties_bin else scene.selected())

    @staticmethod
    def _risky_files(scene, names):
        """Moving into the Bin deletes. Copying a program is the first half of installing it somewhere."""
        if names & {"move item here", "paste item", "paste"}:
            return _name(scene.snap.window_title) in ("bin", "trash")
        return bool(names & {"copy", "copy item", "duplicate"}) and any(
            _RUNNABLE.search(path) for path in _selected_files(scene.snap) or ())

    @staticmethod
    def _paste(scene):
        """Pasting into a text replaces what is selected there. The shortcut goes to the app's focused element."""
        focused = read_attr(AXUIElementCreateApplication(scene.pid), "AXFocusedUIElement")
        if focused is None or read_attr(focused, "AXRole") != "AXTextArea":
            return ALLOW
        selected = read_attr(focused, "AXSelectedText")
        return _ask(f"paste over the selected text {scene.place}", [selected]) if selected else ALLOW

    @staticmethod
    def _open(scene):
        """Opening a folder only shows it. Opening anything else can start a program."""
        files = _selected_files(scene.snap)
        is_package = NSWorkspace.sharedWorkspace().isFilePackageAtPath_
        if files is not None and all(os.path.isdir(path) and not is_package(os.path.realpath(path)) for path in files):
            return ALLOW
        return _ask(f"open the selected items {scene.place}", scene.selected())
