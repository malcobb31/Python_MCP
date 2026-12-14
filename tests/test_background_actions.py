"""Exercise the background-shortcut, popover and save checks without touching real apps."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests import test_snapshot_stability as base
from agent import act, document, menu, observe, pipeline
import server

Element = base.Element


class BackgroundActionTests(unittest.TestCase):
    setUp = base.SnapshotStabilityTests.setUp
    tree = base.SnapshotStabilityTests.tree

    def run_action(self, before, index, snaps, deliver, **options):
        """run_action against a fixed list of snapshots; the last one repeats."""
        snaps = list(snaps)
        with patch.object(pipeline, "window_state", return_value="present"), \
                patch.object(pipeline, "observe_window",
                             side_effect=lambda *a, **k: snaps.pop(0) if len(snaps) > 1 else snaps[0]), \
                patch.object(pipeline.time, "sleep"):
            return pipeline.run_action(570, before.nodes[index].id, before, deliver, **options)

    def document_with(self, overlay_role, version):
        return self.tree(version, Element("text", "AXTextArea", AXValue="body"),
                         Element("overlay", overlay_role, AXChildren=[
                             Element("name", "AXTextField", AXValue="copy.txt")]))

    def test_nothing_outside_an_open_popover_or_sheet_can_be_acted_on(self):
        for role in ("AXPopover", "AXSheet"):
            deliver = Mock(return_value=True)
            result = self.run_action(self.document_with(role, 1), 1, [self.document_with(role, 2)], deliver)
            self.assertEqual(result["verdict"], "rejected-stale")
            self.assertIn("is open", result["message"])
            deliver.assert_not_called()

    def test_a_field_inside_the_open_popover_can_be_acted_on(self):
        deliver = Mock(return_value=True)
        self.run_action(self.document_with("AXPopover", 1), 3, [self.document_with("AXPopover", 2)], deliver)
        deliver.assert_called_once()

    def test_a_refused_preparation_sends_nothing(self):
        text = lambda v: self.tree(v, Element("text", "AXTextArea", AXValue="body"))
        deliver = Mock(return_value=True)
        result = self.run_action(text(1), 1, [text(2), text(3)], deliver, prepare=lambda live: "menu disabled")
        self.assertEqual(result["verdict"], "rejected-stale")
        self.assertIn("menu disabled", result["message"])
        deliver.assert_not_called()

    def test_a_target_that_changes_during_preparation_is_not_acted_on(self):
        text = lambda v, value: self.tree(v, Element("text", "AXTextArea", AXValue=value))
        deliver = Mock(return_value=True)
        result = self.run_action(text(1, "body"), 1, [text(2, "body"), text(3, "someone typed")], deliver,
                                 prepare=lambda live: None)
        self.assertEqual(result["verdict"], "rejected-stale")
        deliver.assert_not_called()

    def test_a_shortcut_is_refused_while_its_menu_command_is_disabled(self):
        with patch.object(act, "focus_window", return_value=None), \
                patch.object(act, "shortcut_items", return_value=["Save"]), \
                patch.object(act, "wait_until_enabled", return_value=False):
            self.assertIn("disabled", act.prepare_shortcut(570, "window", "CGWindow:42", "s", ("cmd",)))
        with patch.object(act, "focus_window", return_value="no focus") as focus, \
                patch.object(act, "shortcut_items") as items:
            self.assertEqual(act.prepare_shortcut(570, "window", "CGWindow:42", "s", ("cmd",)), "no focus")
            focus.assert_called_once()
            items.assert_not_called()

    def test_saving_an_unnamed_document_cannot_be_verified_by_its_draft(self):
        snap = self.tree(1, Element("text", "AXTextArea", AXValue="body"))
        for title, visible, refused, evidence in (
                ("Save…", True, False, None), ("Save…", False, True, None), ("Save", False, False, "proof")):
            with self.subTest(title=title, visible=visible), \
                    patch.dict(server._state, {"pid": 570, "app": "TextEdit", "snap": snap}), \
                    patch.object(act, "prepare_shortcut", return_value=None), \
                    patch.object(server, "on_visible_desktop", return_value=visible), \
                    patch.object(server, "saved_file_evidence", return_value="proof"), \
                    patch.object(server, "shortcut_items", return_value=[Element("m", "AXMenuItem", AXTitle=title)]), \
                    patch.object(server, "_format"), patch.object(server, "run_action") as run:
                server.save(snap.nodes[1].id)
                self.assertEqual(run.call_args.kwargs["prepare"](snap) is not None, refused)
                self.assertEqual(run.call_args.kwargs["post_check"](snap), evidence)

    def test_pressing_save_in_a_sheet_needs_a_newly_written_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new.txt"
            path.write_text("body")
            root = Element("window", "AXWindow", AXTitle="new.txt", AXDocument=path.as_uri(), AXChildren=[
                Element("text", "AXTextArea", AXValue="body"),
                Element("name", "AXTextField", AXValue="new", AXIdentifier="saveAsNameTextField")])
            snap = observe.Snapshot(1, 570, "start", "CGWindow:42", "new.txt")
            observe._walk(root, 0, snap, [0])
            check = document.SavePanelCheck(snap)
            check.remember(snap)
            self.assertIsNone(check.evidence(snap))  # The old file matches, but nothing was written.
            path.unlink()
            path.with_name("other").write_text("body")
            path.with_name("other").rename(path)
            self.assertIn("new.txt", check.evidence(snap))

    def test_a_save_that_retitles_the_window_keeps_its_evidence(self):
        def window(version, title):
            snap = self.tree(version, Element("text", "AXTextArea", AXValue="body"))
            snap.window_title = title
            return snap

        before, live = window(1, "Untitled"), window(2, "Untitled")
        saved = [window(v, "new.txt") for v in (3, 4, 5)]

        def look(pid, title=None):
            if look.delivered and title == "Untitled":
                raise observe.NoWindow("retitled")
            return saved.pop(0) if look.delivered and len(saved) > 1 else (saved[0] if look.delivered else live)

        look.delivered = False

        def deliver(_handle):
            look.delivered = True
            return True

        with patch.object(pipeline, "window_state", return_value="present"), \
                patch.object(pipeline, "observe_window", side_effect=look), patch.object(pipeline.time, "sleep"):
            result = pipeline.run_action(570, before.nodes[1].id, before, deliver, post_check=lambda _: "proof")
        self.assertEqual((result["verdict"], result["evidence"], result["settled"]), ("verified", "proof", True))

    def test_an_overlay_that_opens_during_preparation_stops_the_shortcut(self):
        plain = lambda v: self.tree(v, Element("text", "AXTextArea", AXValue="body"))
        deliver = Mock(return_value=True)
        result = self.run_action(plain(1), 1, [plain(2), self.document_with("AXPopover", 3)], deliver,
                                 prepare=lambda live: None)
        self.assertIn("opened while preparing", result["message"])
        deliver.assert_not_called()

    def test_a_shortcut_that_opens_another_window_says_so_and_issues_no_ids(self):
        plain = lambda v: self.tree(v, Element("text", "AXTextArea", AXValue="body"))
        old, new = Element("old", "AXWindow", AXTitle="original"), Element("new", "AXWindow", AXTitle="original copy")
        with patch.object(pipeline, "_app_windows", side_effect=[[old], [old, new]]), \
                patch.object(pipeline, "_wait_until_quiet") as quiet, \
                patch.object(pipeline, "_wait_for_reaction", side_effect=lambda pid, ready, title: ready):
            result = self.run_action(plain(1), 1, [plain(2), plain(3)], Mock(return_value=True),
                                     prepare=lambda live: None)
        quiet.assert_called_once_with(570, title="original copy")
        self.assertIn("original copy", result["message"])
        self.assertNotIn("snapshot", result)

    def test_untitled_helper_windows_are_not_reported_as_opened(self):
        old, popover = Element("old", "AXWindow", AXTitle="original"), Element("pop", "AXWindow", AXTitle="")
        copy = Element("new", "AXWindow", AXTitle="original copy")
        self.assertEqual(pipeline._opened_window_titles([old], [old, popover, copy]), ["original copy"])
        self.assertEqual(pipeline._opened_window_titles(None, [old]), [])

    def test_set_text_on_an_unlabelled_field_is_verified_by_the_same_element(self):
        def popover(version, name, key="name"):
            return self.tree(version, Element("overlay", "AXPopover", AXChildren=[
                Element(key, "AXTextField", AXValue=name), Element("tags", "AXTextField", AXValue="tag")]))

        for key, expected in (("name", "verified"), ("replaced", "delivered-unverified")):
            with self.subTest(key=key):
                before = popover(1, "copy")
                result = self.run_action(before, 2, [popover(2, "copy"), popover(3, "new.txt", key)],
                                         Mock(return_value=True), expected_field="value", expected_new="new.txt")
                self.assertEqual(result["verdict"], expected, result.get("message"))

    def test_typed_text_must_arrive_completely_in_the_target(self):
        insertion = pipeline._is_insertion
        self.assertTrue(insertion("ab", "aXYb", "XY"))
        self.assertTrue(insertion("", "hello", "hello"))
        self.assertTrue(insertion("a old b", "a new b", "new"))  # it replaced a selection
        self.assertTrue(insertion("aa", "aaa", "a"))
        for old, new, text in (("a", "ah", "hello"), ("a", "a", "a"), ("ab", "XYzb", "XY"), ("ab", "aXYbc", "XY")):
            self.assertFalse(insertion(old, new, text), (old, new, text))

        def fields(version, to, cc):
            return self.tree(version, *(Element(name, "AXGroup", AXTitle=name, AXChildren=[
                Element(name + "-field", "AXTextField", AXValue=value, AXFocused=name == "To")])
                for name, value in (("To", to), ("Cc", cc))))

        for to, cc, expected in (("ahello", "", "verified"), ("ah", "", "delivered-unverified"),
                                 ("a", "hello", "delivered-unverified")):
            with self.subTest(to=to, cc=cc), patch.object(pipeline.time, "monotonic", side_effect=range(99)):
                before = fields(1, "a", "")
                result = self.run_action(before, 2, [fields(2, "a", ""), fields(3, to, cc)], Mock(return_value=True),
                                         expected_field="value", typed="hello", require_focused=True)
                self.assertEqual(result["verdict"], expected)

    def test_focus_on_a_lookalike_field_is_not_verified(self):
        def fields(version, focused):
            return self.tree(version, *(Element(name, "AXGroup", AXTitle=name, AXChildren=[
                Element(name + "-field", "AXTextField", AXFocused=name == focused)]) for name in ("To", "Cc")))

        for focused, expected in (("To", "verified"), ("Cc", "delivered-unverified")):
            result = self.run_action(fields(1, None), 2, [fields(2, None), fields(3, focused)],
                                     Mock(return_value=True), expected_field="focused", expected_new=True)
            self.assertEqual(result["verdict"], expected)

    def test_set_text_longer_than_the_display_limit_is_verified(self):
        text = "x" * 300
        field = lambda v, value: self.tree(v, Element("text", "AXTextArea", AXValue=value))
        for written, expected in ((text, "verified"), (text[:-1] + "y", "delivered-unverified")):
            with patch.object(pipeline.time, "monotonic", side_effect=range(99)):
                result = self.run_action(field(1, "old"), 1, [field(2, "old"), field(3, written)],
                                         Mock(return_value=True), expected_field="value", expected_new=text)
            self.assertEqual(result["verdict"], expected)

    def test_an_inner_sheet_blocks_the_sheet_around_it(self):
        nested = lambda v: self.tree(v, Element("save", "AXSheet", AXChildren=[
            Element("name", "AXTextField", AXValue="a"),
            Element("replace", "AXSheet", AXTitle="Replace?", AXChildren=[Element("ok", "AXButton", AXTitle="OK")])]))
        for index, sent in ((2, False), (4, True)):
            deliver = Mock(return_value=True)
            self.run_action(nested(1), index, [nested(2)], deliver)
            self.assertEqual(deliver.called, sent)

    def test_preparation_ignores_changes_outside_the_target(self):
        long_text = "x" * 300
        plain = lambda v, *extra: self.tree(v, *extra, Element("text", "AXTextArea", AXValue=long_text))
        for ready, sent in ((plain(3, Element("new", "AXButton", AXTitle="New")), True),
                            (self.tree(3, Element("text", "AXTextArea", AXValue="y" * 300)), False)):
            deliver = Mock(return_value=True)
            with patch.object(pipeline.time, "monotonic", side_effect=range(99)), \
                    patch.object(pipeline, "_app_windows", return_value=None):
                self.run_action(plain(1), 1, [plain(2), ready], deliver, prepare=lambda live: None)
            self.assertEqual(deliver.called, sent)

    def test_menu_lookup_reaches_submenus_and_reports_an_unreadable_menu(self):
        item = lambda key, char, title: Element(key, "AXMenuItem", AXMenuItemCmdChar=char, AXTitle=title)
        bold = item("bold", "B", "Bold")
        font = Element("font", "AXMenuItem", AXChildren=[Element("sub", "AXMenu", AXChildren=[bold])])
        broken = Element("broken", "AXMenuItem", AXMenuItemCmdChar=base.READ_FAILURE)

        def lookup(key, *items):
            bar = Element("bar", "AXMenuBar", AXChildren=[
                Element("file", "AXMenuBarItem", AXChildren=[Element("menu", "AXMenu", AXChildren=list(items))])])
            with patch.object(menu, "AXUIElementCreateApplication",
                              return_value=Element("app", "AXApplication", AXMenuBar=bar)):
                return menu.shortcut_items(570, key, ("cmd",))

        self.assertEqual(lookup("b", font), [bold])
        self.assertEqual(lookup("s", font), [])
        self.assertIsNone(lookup("s", font, broken))
        save = item("save", "S", "Save")
        self.assertEqual(lookup("s", save, broken), [save])
        self.assertFalse(menu.opens_dialog([save]))
        self.assertTrue(menu.opens_dialog(None))
        with patch.object(act, "focus_window", return_value=None), \
                patch.object(act, "shortcut_items", return_value=None):
            self.assertIn("could not be read", act.prepare_shortcut(570, "w", "CGWindow:42", "s", ("cmd",)))

    def test_a_shortcut_is_refused_when_another_document_has_the_keyboard_focus(self):
        target, other = Element("target", "AXWindow"), Element("other", "AXWindow")
        sheet = Element("sheet", "AXSheet", AXParent=target)
        for focused, refused in ((target, False), (sheet, False), (other, True)):
            with self.subTest(refused=refused), patch.object(act, "focus_window", return_value=None), \
                    patch.object(act, "shortcut_items", return_value=["Save"]), \
                    patch.object(act, "wait_until_enabled", return_value=True), \
                    patch.object(act, "AXUIElementCreateApplication",
                                 return_value=Element("app", "AXApplication", AXFocusedWindow=focused)), \
                    patch.object(act.time, "sleep"), patch.object(act.time, "monotonic", side_effect=[0, 9, 9]):
                problem = act.prepare_shortcut(570, target, "CGWindow:42", "s", ("cmd",))
            self.assertEqual(problem is not None, refused)

    def test_confirm_is_verified_only_by_the_confirmed_name(self):
        snap = self.document_with("AXPopover", 1)
        for title, expected in (("copy.txt", "verdict: verified"), ("copy", "verdict: verified"),
                                ("something else", "verdict: changed-unverified")):
            result = {"verdict": "verified", "delivered": True, "settled": True, "snapshot": snap,
                      "title_change": ("original copy", title)}
            with self.subTest(title=title), \
                    patch.dict(server._state, {"pid": 570, "app": "TextEdit", "snap": snap}), \
                    patch.object(server, "run_action", return_value=result):
                self.assertIn(expected, server.confirm(snap.nodes[3].id))

    def test_confirm_and_dismiss_refuse_other_roles(self):
        snap = self.document_with("AXPopover", 1)
        with patch.dict(server._state, {"pid": 570, "app": "TextEdit", "snap": snap}), \
                patch.object(server, "run_action") as run:
            self.assertIn("REJECTED", server.confirm(snap.nodes[1].id))
            self.assertIn("REJECTED", server.dismiss(snap.nodes[1].id))
            run.assert_not_called()

    def test_dismiss_is_verified_only_when_no_popover_is_left(self):
        before = self.document_with("AXPopover", 1)
        closed = self.tree(2, Element("text", "AXTextArea", AXValue="body"))
        for after, expected in ((closed, "verdict: verified"), (before, "verdict: delivered-unverified")):
            result = {"verdict": "delivered-unverified", "delivered": True, "settled": True, "snapshot": after}
            with patch.dict(server._state, {"pid": 570, "app": "TextEdit", "snap": before}), \
                    patch.object(server, "run_action", return_value=result):
                self.assertIn(expected, server.dismiss(before.nodes[2].id))

    def test_save_evidence_needs_the_exact_bytes_in_the_windows_own_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a file.txt"
            area = Element("text", "AXTextArea", AXValue="new text\n")
            root = Element("window", "AXWindow", AXTitle="a file.txt", AXChildren=[area],
                           AXDocument=path.as_uri())
            snap = observe.Snapshot(1, 570, "start", "CGWindow:42", "a file.txt")
            observe._walk(root, 0, snap, [0])
            check = lambda: document.saved_file_evidence(snap, timeout=0)
            self.assertIsNone(check())
            path.write_text("old text\n")
            self.assertIsNone(check())
            path.write_text("new text\n")
            self.assertIn("a file.txt", check())
            sheet = Element("sheet", "AXSheet")
            root.attributes["AXChildren"] = [area, sheet]
            self.assertIsNone(check())  # An autosaved draft can match while the Save sheet is waiting.
            root.attributes["AXChildren"] = [area]
            self.assertIsNone(document.saved_file_evidence(snap, expected_name="other.txt", timeout=0))
            self.assertIsNotNone(document.saved_file_evidence(snap, expected_name="a file", timeout=0))
            del root.attributes["AXDocument"]
            self.assertIsNone(check())


    def replace(self, text, old, new, live_text=None):
        """Call replace_text on a text area. Returns (answer, value written or None)."""
        area = Element("text", "AXTextArea", AXValue=text)
        snaps = [self.tree(1, area)]
        written = []

        def set_value(handle, _id, value):
            written.append(value)
            handle.attributes["AXValue"] = value
            return True

        def run(_pid, _id, snap, deliver, field, wanted):
            if live_text is not None:
                area.attributes["AXValue"] = live_text
            delivered = deliver(area)
            self.assertEqual(field, "value")
            return {"verdict": "verified" if delivered and area.attributes["AXValue"] == wanted else
                    "delivered-unverified", "delivered": delivered, "settled": True}

        with patch.dict(server._state, {"pid": 570, "app": "TextEdit", "snap": snaps[0]}), \
                patch.object(server, "run_action", run), patch.object(server.act, "set_value", set_value):
            return server.replace_text(snaps[0].nodes[1].id, old, new), (written or [None])[0]

    def test_replace_text_keeps_everything_else_even_in_long_text(self):
        text = "x" * 500 + "\nSTATUS: PENDING\nend\n"
        answer, written = self.replace(text, "PENDING", "APPROVED")
        self.assertIn("verdict: verified", answer)
        self.assertEqual(written, "x" * 500 + "\nSTATUS: APPROVED\nend\n")

    def test_replace_text_refuses_to_guess(self):
        for text, old, new in (("a b a", "a", "c"), ("a b", "z", "c"), ("aaa", "aa", "c"), ("a", "", "c"), ("a", "a", "a")):
            answer, written = self.replace(text, old, new)
            self.assertIn("REJECTED", answer)
            self.assertIsNone(written)

    def test_replace_text_never_overwrites_an_edit_made_since_it_looked(self):
        answer, written = self.replace("one two", "two", "2", live_text="one two three")
        self.assertIsNone(written)
        self.assertNotIn("verdict: verified", answer)


if __name__ == "__main__":
    unittest.main()
