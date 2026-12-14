"""Exercise observation, settling and stale-action rejection without sending AX actions."""

import sys
import unittest
from contextlib import nullcontext, redirect_stderr
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch


class Element:
    """Two bridge wrappers may represent the same remote accessibility element."""

    def __init__(self, key, role="AXRow", **attributes):
        self.key = key
        self.attributes = {"AXRole": role, "AXEnabled": True, **attributes}
        children = attributes.get("AXChildren")
        if isinstance(children, list):
            for child in children:
                child.attributes["AXParent"] = self


def linux_imports():
    ax = Mock()
    for attr in ("Role", "Title", "Description", "Value", "Enabled", "Focused",
                 "Selected", "Children", "Identifier", "Parent", "Windows", "MainWindow",
                 "FocusedWindow", "Position", "Size"):
        setattr(ax, f"kAX{attr}Attribute", "AX" + attr)
    ax.kAXErrorSuccess = 0
    ax.kAXErrorFailure = -25200
    ax.kAXErrorNoValue = -25212
    ax.kAXErrorAttributeUnsupported = -25205
    ax.kAXErrorInvalidUIElement = -25202
    ax.AXUIElementRef = Element
    fastmcp = SimpleNamespace(FastMCP=lambda name: SimpleNamespace(tool=lambda: lambda f: f))
    return patch.dict(sys.modules, {
        "ApplicationServices": ax, "Quartz": Mock(), "AppKit": Mock(),
        "CoreFoundation": Mock(), "mcp.server.fastmcp": fastmcp,
    })


with linux_imports() if sys.platform != "darwin" else nullcontext():
    from agent import observe, pipeline, windows
    import server


READ_FAILURE = object()


def read_element(element, attr, _out):
    if attr not in element.attributes:
        return -25212, None
    value = element.attributes[attr]
    if value is READ_FAILURE:
        return -25200, None
    return 0, value


class SnapshotStabilityTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stderr(StringIO()))
        self.enterContext(patch.object(observe, "AXUIElementCopyAttributeValue", read_element))
        self.enterContext(patch.object(observe, "CFEqual", lambda a, b: a.key == b.key))
        self.enterContext(patch.object(observe, "AXUIElementRef", Element))

    def tree(self, version, *children):
        root = Element("window", "AXWindow", AXTitle="rename-folder", AXChildren=list(children))
        snap = observe.Snapshot(version, 570, "finder-start", "CGWindow:42", "rename-folder")
        observe._walk(root, 0, snap, [0])
        return snap

    def settle(self, before, *following):
        with patch.object(pipeline, "observe_window", side_effect=following) as capture:
            result = pipeline.settle(570, before, tries=len(following), pause=0,
                                     window_title="rename-folder")
        self.assertLessEqual(capture.call_count, len(following))
        return result

    def test_real_proxy_values_compare_by_remote_element(self):
        old_ref, new_ref = Element("same"), Element("same")
        before = self.tree(1, Element("row", AXValue=old_ref))
        after = self.tree(2, Element("row", AXValue=new_ref))
        self.assertIs(before.nodes[1].value_element, old_ref)
        ready, stable = self.settle(before, after)
        self.assertTrue(stable)
        self.assertIs(ready, after)
        other = self.tree(3, Element("row", AXValue=Element("different")))
        self.assertFalse(self.settle(after, other)[1])

    def test_pointer_like_user_text_is_still_text(self):
        before = self.tree(1, Element("row", AXValue="<AXUIElement 0x1>"))
        after = self.tree(2, Element("row", AXValue="<AXUIElement 0x2>"))
        self.assertIsNone(before.nodes[1].value_element)
        self.assertFalse(self.settle(before, after)[1])

    def test_text_change_beyond_render_limit_still_invalidates_comparison(self):
        prefix = "x" * (observe.MAX_VALUE_CHARS + 10)
        before = self.tree(1, Element("row", AXValue=prefix + "A"))
        after = self.tree(2, Element("row", AXValue=prefix + "B"))
        self.assertFalse(self.settle(before, after)[1])

    def test_duplicate_fingerprints_still_count_for_state_order_and_multiplicity(self):
        a = Element("a", AXValue="first")
        b = Element("b", AXValue="second")
        before = self.tree(1, a, b)
        for after in (self.tree(2, a), self.tree(2, a, b, Element("c")),
                      self.tree(2, b, a), self.tree(2, a, Element("b", AXValue="changed"))):
            with self.subTest(values=[n.value for n in after.nodes]):
                self.assertFalse(self.settle(before, after)[1])
        ready = self.tree(3, a)
        observed, stable = self.settle(before, self.tree(2, a), ready)
        self.assertTrue(stable)
        self.assertIs(observed, ready)

    def test_missing_or_changed_window_and_process_identity(self):
        for field, old, new in (
            ("process_token", None, None), ("process_token", "start-a", "start-b"),
            ("window_identity", None, None), ("window_identity", "CGWindow:42", "CGWindow:99"),
        ):
            with self.subTest(field=field, old=old, new=new):
                before, after = self.tree(1), self.tree(2)
                setattr(before, field, old)
                setattr(after, field, new)
                self.assertFalse(self.settle(before, after)[1])

    def test_same_public_window_identity_does_not_mask_a_replacement(self):
        before, after = self.tree(1), self.tree(2)
        after.handles["s2:0"] = Element("another-window", "AXWindow")
        self.assertFalse(self.settle(before, after)[1])

    def test_main_window_fallback_preserves_exact_requested_title(self):
        window = Element("target", "AXWindow", AXTitle="rename-folder")
        for enumeration in ([], READ_FAILURE):
            app = Element("app", "AXApplication", AXWindows=enumeration, AXMainWindow=window)
            with self.subTest(enumeration=enumeration), \
                    patch.dict(sys.modules, {"agent.windows": windows}), \
                    patch.object(observe, "AXUIElementCreateApplication", return_value=app), \
                    patch.object(observe, "_process_start_token", return_value="finder-start"), \
                    patch.object(windows, "plausible_windows",
                                 return_value=[{"id": 42, "name": "rename-folder"}]):
                seen = observe.observe_window(570, title="rename-folder")
                self.assertEqual(seen.window_source, "main")
                self.assertEqual(seen.window_identity, "CGWindow:42")
                self.assertEqual(seen.window_title, "rename-folder")
                self.assertIs(seen.handles[seen.nodes[0].id], window)
                with self.assertRaises(observe.NoWindow):
                    observe.observe_window(570, title="wrong-folder")

    def test_quartz_matching_refuses_conflicting_or_ambiguous_evidence(self):
        geometry = (50, 50, 600, 400)
        match = dict(id=42, name="rename-folder", x=50, y=50, w=600, h=400)
        for candidates in ([dict(match, name="wrong")], [dict(match, x=375)],
                           [match, dict(match, id=99)]):
            with self.subTest(candidates=candidates), \
                    patch.object(windows, "plausible_windows", return_value=candidates):
                self.assertIsNone(windows.match_window_server(570, "rename-folder", geometry))

    def test_explicit_title_cannot_select_one_of_two_same_named_quartz_windows(self):
        candidate = dict(id=42, name="rename-folder", x=50, y=50, w=600, h=400)
        other = dict(candidate, id=99, x=400)
        with patch.object(windows, "plausible_windows", return_value=[candidate, other]):
            with self.assertRaises(observe.NoWindow):
                windows.match_window_server(570, "rename-folder", (50, 50, 600, 400),
                                            require_unique_title=True)

    def test_identity_report_records_the_decision_on_the_same_native_reads(self):
        listed = Element("listed", "AXWindow", AXTitle="other-window", AXIdentifier="FinderWindow")
        target = Element("target", "AXWindow", AXTitle="rename-folder", AXIdentifier="FinderWindow",
                         AXPosition=(50, 60), AXSize=(600, 400))
        app = Element("finder", "AXApplication", AXWindows=[listed], AXMainWindow=target)
        cg_window = {
            "kCGWindowOwnerPID": 570, "kCGWindowLayer": 0, "kCGWindowAlpha": 1,
            "kCGWindowNumber": 42,
            "kCGWindowBounds": {"X": 50, "Y": 60, "Width": 600, "Height": 400},
        }
        for cg_rows, identity, branch, cg_branch in (
            ([], None, "fallback_not_enumerated", "no_plausible_windows"),
            ([cg_window], "CGWindow:42", "cg_verified", "matched"),
        ):
            with self.subTest(branch=branch), patch.dict(sys.modules, {"agent.windows": windows}), \
                    patch.object(observe, "AXUIElementCreateApplication", return_value=app), \
                    patch.object(observe, "AXUIElementCopyAttributeValue", side_effect=read_element) as copy, \
                    patch.object(observe, "_process_start_token", return_value="finder-start"), \
                    patch.object(windows, "CGWindowListCopyWindowInfo", return_value=cg_rows) as cg, \
                    patch.object(observe, "debug") as log:
                snapshot = observe.observe_window(570, title="rename-folder")
                self.assertEqual(snapshot.window_source, "main")
                self.assertEqual(snapshot.window_identity, identity)
                events = [entry.kwargs for entry in log.call_args_list
                          if entry.args[0] == "window_identity_evidence"]
                self.assertEqual(len(events), 1)
                report = events[0]
                self.assertEqual(report["outcome"], branch)
                self.assertEqual(report["quartz"]["outcome"], cg_branch)
                self.assertEqual(report["source_statuses"]["AXWindows"], 0)
                self.assertEqual(report["enumerated_count"], 1)
                self.assertEqual(report["source"], "main")
                self.assertFalse(report["candidates"][0]["title_match"])
                self.assertNotIn("other-window", str(report))
                if identity is None:
                    self.assertEqual(report["uncovered_source"], "main")
                cg.assert_called_once()
                requests = [entry.args[:2] for entry in copy.call_args_list]
                for request in ((app, "AXWindows"), (target, "AXPosition"), (target, "AXSize")):
                    self.assertEqual(requests.count(request), 1)

    def test_quartz_diagnostics_preserve_duplicate_title_rejection(self):
        rows = [
            {"kCGWindowOwnerPID": 570, "kCGWindowNumber": number, "kCGWindowLayer": 0,
             "kCGWindowName": "rename-folder", "kCGWindowAlpha": 1,
             "kCGWindowBounds": {"X": x, "Y": 60, "Width": 600, "Height": 400}}
            for number, x in ((42, 50), (99, 250))
        ]
        evidence = {}
        with patch.object(windows, "CGWindowListCopyWindowInfo", return_value=rows) as cg:
            with self.assertRaises(observe.NoWindow):
                windows.match_window_server(570, "rename-folder", (50, 60, 600, 400),
                                            require_unique_title=True, evidence=evidence)
        cg.assert_called_once()
        self.assertEqual(evidence["outcome"], "duplicate_title")

    def test_quartz_distinguishes_missing_and_empty_native_results(self):
        for native, lookup in ((None, "null"), ([], "empty")):
            with self.subTest(lookup=lookup), \
                    patch.object(windows, "CGWindowListCopyWindowInfo", return_value=native):
                evidence = {}
                self.assertIsNone(windows.match_window_server(570, "rename-folder", evidence=evidence))
                self.assertEqual(evidence["lookup"], lookup)
                self.assertEqual(evidence["pid_window_count"], 0)

    def test_quartz_limits_report_size_and_redacts_other_window_titles(self):
        rows = [
            {"kCGWindowOwnerPID": 570, "kCGWindowNumber": number, "kCGWindowLayer": 0,
             "kCGWindowName": "private-window", "kCGWindowAlpha": 1,
             "kCGWindowBounds": {"X": 50, "Y": 60, "Width": 600, "Height": 400}}
            for number in range(20)
        ]
        evidence = {}
        with patch.object(windows, "CGWindowListCopyWindowInfo", return_value=rows):
            self.assertIsNone(windows.match_window_server(570, "rename-folder", evidence=evidence))
        self.assertNotIn("private-window", str(evidence))
        self.assertEqual(evidence["reason_counts"], {"title_mismatch": 20})
        self.assertLess(len(evidence["candidates"]), len(rows))
        self.assertTrue(evidence["candidates"])

    def test_soft_read_failure_is_distinct_from_absence_and_from_readable_text(self):
        for attr, readable in (("AXFocused", None), ("AXDescription", "<unreadable>")):
            with self.subTest(attr=attr):
                before = self.tree(1, Element("row", **{attr: READ_FAILURE}))
                repeated = self.tree(2, Element("row", **{attr: READ_FAILURE}))
                self.assertEqual(before.unreadable_fields[1], {attr})
                self.assertTrue(self.settle(before, repeated)[1])
                after = self.tree(3, Element("row", **{attr: readable}))
                self.assertFalse(self.settle(repeated, after)[1])

    def test_repeated_failed_children_cannot_prove_a_complete_tree(self):
        row = Element("row", AXChildren=READ_FAILURE)
        before, after = self.tree(1, row), self.tree(2, row)
        self.assertFalse(self.settle(before, after)[1])

    def test_diagnostic_reports_the_actual_field_without_another_capture(self):
        before = self.tree(1, Element("row", AXSelected=False))
        after = self.tree(2, Element("row", AXSelected=True))
        with patch.object(pipeline, "debug") as log, \
                patch.object(pipeline, "observe_window", return_value=after) as capture:
            self.assertFalse(pipeline.settle(570, before, tries=1, pause=0)[1])
        capture.assert_called_once()
        event = next(c for c in log.call_args_list if c.args[0] == "settle_mismatch")
        self.assertEqual(event.kwargs["field"], "selected")
        self.assertEqual(event.kwargs["after_node"]["id"], "s2:1")

    def test_only_a_settled_action_result_exposes_ids(self):
        old, diagnostic = self.tree(1), self.tree(2)
        with patch.dict(server._state, pid=570, app="Finder", snap=old):
            server._format({"verdict": "rejected-stale", "message": "Re-observe.",
                            "snapshot": diagnostic, "delivered": False})
            self.assertIsNone(server._state["snap"])
            for settled in (True, False):
                server._format({"verdict": "delivered-unverified", "snapshot": diagnostic,
                                "settled": settled, "delivered": True})
                self.assertIs(server._state["snap"], diagnostic if settled else None)

    def test_failed_observe_invalidates_previously_issued_ids(self):
        old = self.tree(1)
        with patch.dict(server._state, pid=570, app="Finder", snap=old), \
                patch.object(server, "_find_pid", return_value=570), \
                patch.object(server, "observe_window", return_value=self.tree(2)), \
                patch.object(server, "settle", return_value=(self.tree(3), False)), \
                patch.object(server, "run_action") as action:
            server.observe("Finder", "rename-folder")
            self.assertIsNone(server._state["snap"])
            server.select("s1:0")
            action.assert_not_called()

    def test_replaced_row_at_same_index_is_never_acted_on(self):
        before = self.tree(1, Element("target", AXTitle="report"))
        replacement = self.tree(2, Element("replacement", AXTitle="report"))
        action = Mock()
        with patch.object(pipeline, "window_state", return_value="present"), \
                patch.object(pipeline, "observe_window", return_value=replacement):
            result = pipeline.run_action(570, "s1:1", before, action, "selected", True)
        action.assert_not_called()
        self.assertEqual(result["verdict"], "rejected-stale")

    def test_ambiguous_rows_are_refused_before_delivery(self):
        rows = [Element(key, AXChildren=[Element(key + "-field", "AXTextField",
                                                AXValue="same.txt")]) for key in ("a", "b")]
        before = self.tree(1, *rows)
        action = Mock()
        with patch.object(pipeline, "observe_window") as capture:
            result = pipeline.run_action(570, "s1:1", before, action, "selected", True)
        self.assertEqual(result["verdict"], "rejected-stale")
        action.assert_not_called()
        capture.assert_not_called()

    def test_unreadable_competing_filename_cannot_establish_uniqueness(self):
        named = Element("first", AXChildren=[Element("a", "AXTextField", AXValue="draft.txt")])
        unknown = Element("second", AXChildren=[Element("b", "AXTextField", AXValue=READ_FAILURE)])
        before = self.tree(1, named, unknown)
        # The two AXRows and the two AXTextFields have identical role/label paths.
        for target_id in ("s1:1", "s1:2"):
            with self.subTest(target_id=target_id), self.assertRaises(pipeline.Rejected):
                pipeline.precheck(target_id, before)

    def test_unrelated_observed_change_cannot_verify_a_generic_key(self):
        def capture(version, status):
            return self.tree(version, Element("list", "AXOutline", AXFocused=True),
                             Element("status", "AXStaticText", AXTitle="status", AXValue=status))

        before, live = capture(1, "loading"), capture(2, "loading")
        first, final = capture(3, "ready"), capture(4, "ready")
        send_key = Mock(return_value=True)
        with patch.object(pipeline, "window_state", return_value="present"), \
                patch.object(pipeline.time, "sleep"), \
                patch.object(pipeline, "observe_window", side_effect=[live, first, final]):
            result = pipeline.run_action(570, "s1:1", before, send_key, require_focused=True)
        send_key.assert_called_once_with(live.handles["s2:1"])
        self.assertTrue(result["settled"])
        self.assertTrue(result["changes"])
        self.assertEqual(result["verdict"], "delivered-unverified")

    def test_replaced_selected_row_cannot_verify_delivery(self):
        for key, prefix, expected in (
            ("target", [], "verified"),
            ("target", [Element("decoy", AXTitle="decoy")], "verified"),
            ("other", [], "delivered-unverified"),
        ):
            with self.subTest(post_action_row=key, prefix=bool(prefix)):
                before = self.tree(1, Element("target", AXTitle="report", AXSelected=False))
                live = self.tree(2, Element("target", AXTitle="report", AXSelected=False))
                first = self.tree(3, *prefix, Element(key, AXTitle="report", AXSelected=True))
                final = self.tree(4, *prefix, Element(key, AXTitle="report", AXSelected=True))
                action = Mock(return_value=True)
                with patch.object(pipeline, "window_state", return_value="present"), \
                        patch.object(pipeline.time, "sleep"), \
                        patch.object(pipeline, "observe_window", side_effect=[live, first, final]):
                    result = pipeline.run_action(570, "s1:1", before, action, "selected", True)
                action.assert_called_once_with(live.handles["s2:1"])
                self.assertEqual(result["verdict"], expected)

    def test_selecting_one_of_two_lookalike_files_is_verified_only_for_the_right_one(self):
        def file_row(key, filename, selected):
            field = Element(key + "-field", "AXTextField", AXValue=filename)
            cell = Element(key + "-cell", "AXCell", AXChildren=[field])
            return Element(key, AXChildren=[cell], AXSelected=selected)

        def capture(version, filename, selected):
            return self.tree(version, file_row("target-slot", filename, selected),
                             file_row("decoy-slot", "decoy.txt", False))

        # Both rows have the same role and label; only the file name inside tells them apart. Finder can also reuse
        # a row for another file.
        for now_selected, verdict in (("draft-to-rename.txt", "verified"), ("other.txt", "delivered-unverified")):
            before = capture(1, "draft-to-rename.txt", False)
            live = capture(2, "draft-to-rename.txt", False)
            first, final = capture(3, now_selected, True), capture(4, now_selected, True)
            action = Mock(return_value=True)
            with self.subTest(now_selected=now_selected), \
                    patch.object(pipeline, "window_state", return_value="present"), \
                    patch.object(pipeline.time, "sleep"), \
                    patch.object(pipeline, "observe_window", side_effect=[live, first, final]):
                result = pipeline.run_action(570, "s1:1", before, action, "selected", True)
                action.assert_called_once_with(live.handles["s2:1"])
                self.assertEqual(result["verdict"], verdict)


if __name__ == "__main__":
    unittest.main()
