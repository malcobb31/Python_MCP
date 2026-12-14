"""Who changed the front app or moved the cursor: the person or a program? No real input is needed."""

import unittest
from unittest.mock import patch

from agent import focus

VS_CODE, TEXTEDIT = 100, 200


class FocusMonitorTests(unittest.TestCase):
    def watch(self, *samples):
        """Feed the monitor one (front pid, cursor, hardware moves, seconds since the person's last click) per sample."""
        events = []
        monitor = focus.FocusMonitor(on_event=lambda kind, event: events.append(kind))
        for number, (front, cursor, moves, since_click) in enumerate(samples):
            with patch.object(focus, "front_process_pid", return_value=front), \
                    patch.object(focus, "top_window_pid", return_value=front), \
                    patch.object(focus, "pid_name", side_effect=str), \
                    patch.object(focus, "_mouse", return_value=cursor), \
                    patch.object(focus, "_hardware_moves", return_value=moves), \
                    patch.object(focus, "CGEventSourceSecondsSinceLastEventType", return_value=since_click):
                monitor._sample() if number else monitor._begin()
        return monitor.stop(), events

    def test_a_front_app_change_belongs_to_the_person_only_right_after_their_click(self):
        for since_click, by_others in ((0.2, 0), (30.0, 1)):
            with self.subTest(since_click=since_click):
                report, _ = self.watch((VS_CODE, (5, 5), 0, 60.0), (TEXTEDIT, (5, 5), 0, since_click))
                self.assertEqual(focus.count_front_changes(report), 1)
                self.assertEqual(focus.count_front_changes(report, unexplained_only=True), by_others)

    def test_a_cursor_moved_by_hand_is_not_blamed_on_a_program(self):
        report, events = self.watch((VS_CODE, (5, 5), 10, 60.0), (VS_CODE, (9, 9), 14, 60.0), (VS_CODE, (12, 9), 15, 60.0))
        self.assertEqual((report["mouse_moves"], report["mouse_by_program"]), (2, 0))
        self.assertNotIn("mouse_by_program", events)

    def test_the_hardware_count_may_arrive_one_sample_late(self):
        report, _ = self.watch((VS_CODE, (5, 5), 10, 60.0), (VS_CODE, (9, 9), 10, 60.0), (VS_CODE, (9, 9), 14, 60.0))
        self.assertEqual(report["mouse_by_program"], 0)

    def test_the_hardware_count_may_arrive_one_sample_early(self):
        report, _ = self.watch((VS_CODE, (5, 5), 10, 60.0), (VS_CODE, (5, 5), 14, 60.0), (VS_CODE, (9, 9), 14, 60.0),
                               (VS_CODE, (9, 9), 14, 60.0))
        self.assertEqual(report["mouse_by_program"], 0)

    def test_a_cursor_that_moves_without_the_hardware_was_moved_by_a_program(self):
        report, events = self.watch((VS_CODE, (5, 5), 10, 60.0), (VS_CODE, (9, 9), 10, 60.0), (VS_CODE, (9, 9), 10, 60.0))
        self.assertEqual(report["mouse_by_program"], 1)
        self.assertIn("mouse_by_program", events)


if __name__ == "__main__":
    unittest.main()
