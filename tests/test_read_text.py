"""read_text returns the part of a long text that observe shortens. No real app is touched."""

import unittest
from unittest.mock import patch

from tests import test_snapshot_stability as base
import server

Element = base.Element
HEADER = "Everything below this line is the text.\n"


class ReadTextTests(unittest.TestCase):
    tree = base.SnapshotStabilityTests.tree

    def setUp(self):
        base.SnapshotStabilityTests.setUp(self)
        # Reading must never send anything to the app.
        for name in ("run_action", "fresh_target"):
            self.enterContext(patch.object(server, name, side_effect=AssertionError(f"{name} was called")))

    def show(self, value):
        """Make an element with this value the latest snapshot."""
        self.area = Element("text", "AXTextArea", AXValue=value)
        self.snap = self.tree(1, self.area)
        self.enterContext(patch.dict(server._state, pid=570, app="TextEdit", snap=self.snap))

    def test_a_long_text_can_be_read_completely(self):
        text = "".join(f"line {number} é😀\n" for number in range(500))[:5000]
        self.show(text)
        parts, start = [], 0
        while start < len(text):
            answer = server.read_text("s1:1", start)
            self.assertIn("of 5000 in total", answer)
            parts.append(answer.split(HEADER, 1)[1])
            start += len(parts[-1])
            self.assertIn("This is the end" if start == len(text) else f"start={start}", answer)
        self.assertEqual([len(part) for part in parts], [2000, 2000, 1000])
        self.assertEqual("".join(parts), text)
        self.assertIs(server._state["snap"], self.snap)  # the ids stay valid

    def test_short_and_empty_texts(self):
        for text in ("", "short", "x" * 200, "x" * 201):
            with self.subTest(length=len(text)):
                self.show(text)
                self.assertEqual(server.read_text("s1:1").split(HEADER, 1)[1], text)

    def test_a_text_that_changed_is_not_returned(self):
        long = "x" * 500
        for before, after in ((long, "x" * 499 + "SECRET"), (long, "x" * 494 + "SECRET"), (long, "SECRET"),
                              ("short", "SECRET"), ("short", long + "SECRET"), ("", "SECRET"),
                              # Text that looks exactly like the shortened form of the text before it.
                              (long, "x" * 200 + "...(+300 chars)")):
            with self.subTest(before=len(before), after=len(after)):
                self.show(before)
                self.area.attributes["AXValue"] = after
                answer = server.read_text("s1:1")
                self.assertIn("changed since the last observation", answer)
                self.assertNotIn("SECRET", answer)
                self.assertNotIn(HEADER, answer)

    def test_an_id_that_is_not_in_the_latest_snapshot_is_refused(self):
        self.show("text")
        for element_id in ("s0:1", "s2:1", "s1:9", "nonsense", ""):
            with self.subTest(id=element_id):
                self.assertIn("not in the latest snapshot", server.read_text(element_id))
        with patch.dict(server._state, snap=None):
            self.assertIn("Call observe", server.read_text("s1:1"))

    def test_an_element_without_readable_text_is_refused(self):
        for value in (None, 5, base.READ_FAILURE):
            with self.subTest(value=value):
                self.show(value)
                self.assertIn("no text that can be read", server.read_text("s1:1"))

    def test_a_start_outside_the_text_is_refused(self):
        self.show("x" * 500)
        for start in (-1, 500, 9999):
            with self.subTest(start=start):
                self.assertIn("500 characters", server.read_text("s1:1", start))


if __name__ == "__main__":
    unittest.main()
