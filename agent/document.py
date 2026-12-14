"""Check a save against the file on disk instead of trusting the window."""

import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from agent.log import debug
from agent.observe import read_attr, ElementGone, AXFailure, AXUnavailable


def _document_path(window):
    url = read_attr(window, "AXDocument")
    parsed = urlparse(str(url)) if url else None
    return Path(unquote(parsed.path)) if parsed is not None and parsed.scheme == "file" else None


def _sheet_open(window):
    return any(read_attr(child, "AXRole") == "AXSheet" for child in read_attr(window, "AXChildren") or [])


def saved_file_evidence(snap, expected_name=None, timeout=3.0, pause=0.2):
    """Text evidence when the window's file holds exactly the text shown in the window, else None.

    With expected_name, the window's file must also have that name (".txt" may be added by the app).
    Works for plain-text documents with one text area. Rich text, or a document that has no file yet,
    gives no evidence, so its save stays unverified unless the window title changes.

    An open sheet means the save is still waiting for an answer. TextEdit also autosaves a document that
    was never named as a draft in iCloud, so a matching file proves nothing while a sheet is open.
    """
    areas = [node for node in snap.nodes if node.role == "AXTextArea"]
    if len(areas) != 1:
        return None
    deadline = time.monotonic() + timeout
    try:
        while True:
            window = snap.handles[snap.nodes[0].id]
            path = _document_path(window)
            if path is None and expected_name is None:
                return None
            if path is not None and not _sheet_open(window) and path.is_file() and (
                    expected_name is None or path.name in (expected_name, expected_name + ".txt")):
                shown = read_attr(snap.handles[areas[0].id], "AXValue")
                if isinstance(shown, str) and path.read_bytes() == shown.encode("utf-8"):
                    return f"the file '{path}' on disk holds exactly the text shown in the window"
            if time.monotonic() >= deadline:
                return None
            time.sleep(pause)
    except (ElementGone, AXFailure, AXUnavailable, OSError, UnicodeError) as exc:
        debug("save_check", f"could not compare the window with its file: {exc}")
        return None


class SavePanelCheck:
    """Proves that pressing Save in a Save sheet wrote the window's file, not that an old file matches."""

    def __init__(self, snap):
        names = [node for node in snap.nodes if node.identifier == "saveAsNameTextField"]
        self.name = names[0].value if len(names) == 1 else None
        self.before = None

    @staticmethod
    def _file_state(snap):
        """(path, inode, size, modification time) of the window's current file, or None."""
        try:
            path = _document_path(snap.handles[snap.nodes[0].id])
            if path is None:
                return None
            stat = path.stat()
            return path, stat.st_ino, stat.st_size, stat.st_mtime_ns
        except (ElementGone, AXFailure, AXUnavailable, OSError):
            return None

    def remember(self, live):
        """Call right before the press."""
        self.before = self._file_state(live)

    def evidence(self, live):
        if not self.name:
            return None
        found = saved_file_evidence(live, expected_name=self.name)
        if found is None or self._file_state(live) == self.before:
            return None
        return found
