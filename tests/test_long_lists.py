"""Exercise lists that show only part of their rows, and scrolling, without touching real apps."""

import unittest
from unittest.mock import Mock, patch

from tests import test_snapshot_stability as base
from agent import act, observe, pipeline

Element = base.Element


class LongListTests(unittest.TestCase):
    setUp = base.SnapshotStabilityTests.setUp
    tree = base.SnapshotStabilityTests.tree

    def long_list(self, first, last, total=500, selected=()):
        rows = [Element(f"row{i}", "AXRow", AXChildren=[
            Element(f"name{i}", "AXStaticText", AXValue=f"file-{i}.txt")]) for i in range(1, total + 1)]
        return Element("list", "AXOutline", AXDescription="list view", AXRows=rows,
                       AXChildren=[*rows, Element("column", "AXColumn")],
                       AXVisibleRows=rows[first - 1:last], AXSelectedRows=[rows[i - 1] for i in selected])

    def names(self, snap):
        return [n.value for n in snap.nodes if n.role == "AXStaticText"]

    def test_only_the_rows_in_view_are_shown_and_the_rest_are_counted(self):
        snap = self.tree(1, self.long_list(301, 303))
        self.assertEqual(self.names(snap), ["file-301.txt", "file-302.txt", "file-303.txt"])
        self.assertFalse(snap.truncated)
        self.assertIn("(rows 301-303 of 500 in view", observe.render(snap))
        self.assertEqual(sum(n.role == "AXColumn" for n in snap.nodes), 1)

    def test_a_selected_row_out_of_view_is_reported(self):
        self.assertIn("WARNING: 1 selected row(s) out of view",
                      observe.render(self.tree(1, self.long_list(1, 3, selected=(2, 9)))))
        self.assertNotIn("WARNING", observe.render(self.tree(1, self.long_list(1, 3, selected=(2,)))))

    def test_a_list_whose_visible_rows_do_not_add_up_is_shown_whole(self):
        for change in ({"AXVisibleRows": None}, {"AXVisibleRows": []}, {"AXRows": base.READ_FAILURE},
                       {"AXVisibleRows": [Element("stranger")]}):
            rows = self.long_list(1, 3, total=6)
            rows.attributes.update(change)
            snap = self.tree(1, rows)
            self.assertEqual(len(self.names(snap)), 6, change)
            self.assertNotIn("in view", observe.render(snap))

    def test_a_list_scrolled_since_the_last_look_is_a_changed_window(self):
        before, after = self.tree(1, self.long_list(1, 3)), self.tree(2, self.long_list(2, 4))
        self.assertIsNotNone(pipeline.first_mismatch(before, after))
        self.assertTrue(pipeline._list_scrolled(before, after))
        self.assertFalse(pipeline._list_scrolled(before, self.tree(3, self.long_list(1, 3, selected=(9,)))))
        # A selection made out of view also counts as a change: a copy would include it.
        self.assertIsNotNone(pipeline.first_mismatch(before, self.tree(4, self.long_list(1, 3, selected=(9,)))))

    def scroll(self, start, dy, height=1000.0):
        bar = Element("bar", "AXScrollBar", AXValue=start)
        content = Element("list", "AXOutline")
        area = Element("area", "AXScrollArea", AXVerticalScrollBar=bar, AXChildren=[content, bar])
        sizes = {"area": (0, 0, 100, 200.0), "list": (0, 0, 100, height)}
        move = act.Scroll(dy)

        def set_value(element, _name, value):
            element.attributes["AXValue"] = value
            return 0

        self.enterContext(patch.object(act, "ax_geometry", lambda e: sizes.get(e.key)))
        setter = Mock(side_effect=set_value)
        self.enterContext(patch.object(act, "AXUIElementSetAttributeValue", setter))
        return move, content, bar, setter

    def test_scrolling_moves_by_lines_and_stops_at_the_ends(self):
        move, content, bar, _ = self.scroll(0.0, -10)  # 10 lines of 20 points over 800 hidden points
        self.assertIsNone(move.prepare(content))
        self.assertTrue(move.deliver(content))
        self.assertAlmostEqual(bar.attributes["AXValue"], 0.25)
        self.assertIn("0% to 25%", move.evidence(None))
        move, content, bar, _ = self.scroll(0.9, -100)
        self.assertIsNone(move.prepare(content))
        self.assertEqual(move.goal, 1.0)

    def test_a_scroll_that_cannot_move_is_refused(self):
        for start, dy, height, reason in ((1.0, -5, 1000.0, "bottom"), (0.0, 5, 1000.0, "top"),
                                          (0.0, -5, 150.0, "already in view")):
            move, content, _, _ = self.scroll(start, dy, height)
            self.assertIn(reason, move.prepare(content))
        self.assertIn("vertical scroll bar", act.Scroll(-5).prepare(Element("button", "AXButton")))

    def test_a_scroll_that_did_not_move_gives_no_evidence(self):
        move, content, bar, setter = self.scroll(0.5, -10)
        setter.side_effect = lambda *_: 0  # accepted, but nothing happens
        self.assertIsNone(move.prepare(content))
        self.assertTrue(move.deliver(content))
        self.assertIsNone(move.evidence(None))
        bar.attributes["AXValue"] = 0.2  # moved the wrong way
        self.assertIsNone(move.evidence(None))


if __name__ == "__main__":
    unittest.main()
