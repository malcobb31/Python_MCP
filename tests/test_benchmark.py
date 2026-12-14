"""Exercise the benchmark's scoring and cleanup without opening apps. Needs macOS to import bench."""

import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import bench
from agent import focus


def agent_result(final="Saved the copy."):
    return {"final": final, "elapsed": 1.0, "focus_moves": 0, "mouse_moves": 0, "tool_results": []}


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.screen_locked = Mock(return_value=False)

    def run_main(self, verify, agent, count=2):
        """Run the real main loop on a fake task 1. Returns the saved rows and the cleanup mock."""
        cleaned = Mock()

        def reset(_root):
            cleanup = ExitStack()
            cleanup.callback(cleaned)
            return {"prompt": "p", "cleanup": cleanup}

        with patch.dict(bench.TASKS, {"1": {"name": "fake", "reset": reset, "verify": verify}}), \
                patch.object(bench, "ask_for_key"), patch.object(bench, "require_accessibility_permission"), \
                patch.object(bench, "run", agent), patch.object(bench, "keep_awake"), \
                patch.object(bench, "screen_locked", self.screen_locked):
            try:
                bench.main(["1"], count, "fake", 5, str(self.folder / "data"), str(self.folder / "out"), False, True)
            except KeyboardInterrupt:
                pass
        return json.loads(next(self.folder.glob("out/*/bench_task1.json")).read_text()), cleaned

    def test_a_verifier_error_is_a_recorded_failure_and_the_next_run_still_happens(self):
        async def agent(*_args, **_kwargs):
            return agent_result()

        rows, cleaned = self.run_main(Mock(side_effect=FileNotFoundError("original")), agent)
        self.assertEqual([row["ok"] for row in rows], [False, False])
        self.assertTrue(all(row["false_done"] and "FileNotFoundError" in row["why"] for row in rows))
        self.assertEqual(cleaned.call_count, 2)

    def test_ctrl_c_still_cleans_up_and_keeps_earlier_rows(self):
        async def agent(*_args, **_kwargs):
            agent.calls += 1
            if agent.calls == 2:
                raise KeyboardInterrupt
            return agent_result()

        agent.calls = 0
        rows, cleaned = self.run_main(lambda ctx, result: {"ok": True, "why": ""}, agent, count=3)
        self.assertEqual([row["ok"] for row in rows], [True])
        self.assertEqual(cleaned.call_count, 2)

    def test_a_true_claim_is_not_a_false_done_when_only_the_simulated_typing_failed(self):
        async def agent(*_args, **_kwargs):
            return agent_result()

        for claim_true, false_done in ((True, False), (False, True)):
            with self.subTest(claim_true=claim_true):
                self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
                rows, _ = self.run_main(
                    lambda ctx, result, c=claim_true: {"ok": False, "why": "", "claim_true": c}, agent, count=1)
                self.assertEqual((rows[0]["ok"], rows[0]["false_done"]), (False, false_done))

    def test_a_failed_setup_undoes_what_it_already_did(self):
        with patch.object(bench, "serve_folder"), patch.object(bench, "stop_server") as stop, \
                patch.object(bench, "open_safari_page"), patch.object(bench, "close_safari_fixtures") as close, \
                patch.object(bench, "quit_textedit", side_effect=RuntimeError("TextEdit is busy")):
            with self.assertRaisesRegex(RuntimeError, "TextEdit is busy"):
                bench.task7_reset(self.folder)
        stop.assert_called_once()
        self.assertEqual(close.call_count, 2)

    def test_a_failing_undo_step_does_not_hide_the_setup_error(self):
        with self.assertRaises(bench.FinderBusy):
            with bench.undo_if_setup_fails() as undo:
                undo.callback(Mock(side_effect=RuntimeError("front app")))
                raise bench.FinderBusy("busy")

    def test_a_setup_failure_is_saved_before_the_next_attempt(self):
        with patch.dict(bench.TASKS, {"1": {"name": "fake", "verify": None, "reset": Mock(
                side_effect=[RuntimeError("no window"), KeyboardInterrupt])}}), \
                patch.object(bench, "ask_for_key"), patch.object(bench, "require_accessibility_permission"), \
                patch.object(bench, "keep_awake"), patch.object(bench, "screen_locked", return_value=False):
            with self.assertRaises(KeyboardInterrupt):
                bench.main(["1"], 2, "fake", 5, str(self.folder / "data"), str(self.folder / "out"), False, True)
        rows = json.loads(next(self.folder.glob("out/*/bench_task1.json")).read_text())
        self.assertEqual([row["setup_failed"] for row in rows], [True])

    def test_claims_are_read_from_the_status_line_or_sentence_by_sentence(self):
        for text, task, claim in (
                ("Saved the copy as background-updated.txt. The original did not change.", "8", True),
                ("I chose Cancel and the saved file did not change. Task completed.", "6", True),
                ("The document has not been saved.", "3", False),
                ("The task is blocked: window identity is unavailable.", "7", False),
                ("Saved it, I think.\nSTATUS: NOT DONE", "3", False),
                ("The file holds the code.\n**STATUS: DONE**", "7", True),
                ("43827", "1", True), ("I could not read it.", "1", False), (None, "3", False)):
            with self.subTest(text=text):
                self.assertEqual(bench.claims_done(text, task), claim)

    def test_running_out_of_steps_is_not_a_claim(self):
        async def agent(*_args, **_kwargs):
            return {**agent_result("Saved."), "max_steps_exhausted": True}

        rows, _ = self.run_main(lambda ctx, result: {"ok": False, "why": ""}, agent, count=1)
        self.assertFalse(rows[0]["false_done"])

    def test_a_run_behind_the_lock_screen_is_not_measured_and_stops_the_benchmark(self):
        event = {"from": "Finder", "to": "loginwindow"}
        for focus_data in ({"at_start": {"active app": "loginwindow"}},
                           {"at_start": {"active app": "Finder"}, "front_to_other": [event]}):
            async def agent(*_args, **_kwargs):
                return {**agent_result(), "focus_attribution": focus_data}

            self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
            with redirect_stdout(StringIO()) as shown:
                rows, cleaned = self.run_main(lambda ctx, result: {"ok": True, "why": ""}, agent, count=3)
            self.assertEqual([row["screen_locked"] for row in rows], [True])
            cleaned.assert_called_once()
            self.assertIn("no measured runs", shown.getvalue())
            self.assertIn("STOPPED: the screen was locked", shown.getvalue())
            self.assertIn("--task 1 ", shown.getvalue())

    def test_no_run_starts_while_the_screen_is_locked(self):
        self.screen_locked.return_value = True
        agent = Mock()
        rows, cleaned = self.run_main(Mock(), agent)
        self.assertEqual(rows, [])
        agent.assert_not_called()
        cleaned.assert_not_called()

    def test_every_task_gets_enough_tool_calls_for_the_longest_one(self):
        seen = []

        async def agent(_prompt, _model, max_steps, *_args, **_kwargs):
            seen.append(max_steps)
            return agent_result("Saved.")

        self.run_main(lambda ctx, result: {"ok": True, "why": ""}, agent, count=1)
        self.assertGreaterEqual(seen[0], 50)  # task 4's script makes 43 calls

    def test_doing_nothing_does_not_pass_the_close_dialog_task(self):
        path = self.folder / "d.txt"
        path.write_text("disk")
        for opened, still_open, ok in ((False, False, False), (True, True, False), (True, False, True)):
            context = {"path": str(path), "disk_text": "disk", "unsaved_text": "edit\n",
                       "dialog": Mock(opened=opened, open_now=still_open)}
            with patch.object(bench, "textedit_document_text", return_value="edit"):
                self.assertEqual(bench.task6_verify(context, {})["ok"], ok)

    def test_the_simulated_person_never_types_into_a_personal_note(self):
        note = lambda value: Mock(id=value, role="AXTextArea", value=value)
        for values, ready in ((["my own note"], False), (["Starting note", "my own note"], True)):
            nodes = [note(value) for value in values]
            with self.subTest(values=values), patch.object(bench, "act") as act, \
                    patch.object(bench.time, "sleep"), \
                    patch.object(bench, "observe_window", return_value=Mock(nodes=nodes, handles={v: v for v in values})):
                self.assertEqual(bench.focus_note_body_and_move_caret(570), ready)
                self.assertEqual([c.args[0] for c in act.focus.call_args_list], ["Starting note"] if ready else [])

    def test_setup_never_closes_a_document_of_the_person(self):
        listing = ("letter.txt\t/Users/me/letter.txt\ttrue\n"  # theirs, saved
                   "Untitled\tmissing value\ttrue\n"  # theirs, never saved
                   "Untitled 2\tmissing value\tfalse\n"  # empty, so nothing can be lost
                   "keep.txt\t/tmp/mac_ax_bench_x/keep.txt\ttrue\n")  # the benchmark's own
        with patch.object(bench, "running_pid", return_value=7), patch.object(bench, "osa", return_value=listing) as osa, \
                patch.object(bench.subprocess, "run", return_value=Mock(returncode=0)):
            self.assertEqual(bench.personal_documents(), ["letter.txt", "Untitled"])
            with self.assertRaisesRegex(RuntimeError, "letter.txt, Untitled.*Nothing was closed"):
                bench.quit_textedit()
            self.assertFalse(any("close every document" in call.args[0] for call in osa.call_args_list))
            with patch.object(bench, "_own_textedit", {7}):  # a new document in a TextEdit that setup started
                self.assertEqual(bench.personal_documents(), ["letter.txt"])

    def test_the_type_of_the_current_desktop_tells_whether_an_app_is_in_full_screen(self):
        spaces = [{"id64": 1, "type": 0}, {"id64": 2, "type": 4, "pid": 7}, {"id64": 3, "type": 4, "pid": [7, 8]}]
        for current, app in ((1, None), (2, "app 7"), (3, "app 9")):
            with self.subTest(current=current), patch.object(bench, "front_process_pid", return_value=9), \
                    patch.object(bench, "pid_name", side_effect=lambda pid: f"app {pid}"), \
                    patch.object(bench, "_displays", return_value=[{"Current Space": {"id64": current}, "Spaces": spaces}]):
                self.assertEqual(bench.full_screen_app(), app)

    def test_a_finished_run_closes_only_the_textedit_that_setup_started(self):
        for own, quits in (({7}, 1), (set(), 0)):
            undone = []
            undo = bench.ExitStack()
            undo.callback(undone.append, "settings")
            with self.subTest(own=own), patch.object(bench, "_own_textedit", own), \
                    patch.object(bench, "running_pid", return_value=7), redirect_stdout(StringIO()) as shown, \
                    patch.object(bench, "quit_textedit", side_effect=RuntimeError("letter.txt is open")) as quit_textedit:
                bench.finish_run({"cleanup": undo})
            self.assertEqual((quit_textedit.call_count, undone), (quits, ["settings"]))
            self.assertEqual("letter.txt is open" in shown.getvalue(), bool(quits))

    def test_swiping_past_the_desktop_does_not_end_the_wait(self):
        seen = [False, False, True, False, True, True, True, True]
        with patch.object(bench, "working_on_desktop", side_effect=seen) as looks, \
                patch.object(bench, "full_screen_app", return_value="Code"), \
                patch.object(bench.time, "sleep"), redirect_stdout(StringIO()):
            bench.wait_for_desktop()
        self.assertEqual(looks.call_count, len(seen))

    def test_safari_is_never_asked_for_its_word_tab_as_a_separator(self):
        url = "http://127.0.0.1:1/page.html"
        with patch.object(bench, "running_pid", return_value=1), \
                patch.object(bench, "osa", side_effect=["", f"{url}\tShipment\n"]) as osa:
            bench.open_safari_page("Shipment", url)
        self.assertNotIn("& tab &", osa.call_args.args[0])

    def test_a_save_task_waits_until_the_person_works_in_a_window_on_the_desktop(self):
        # full-screen app, active app, app with the topmost window
        for full_screen, active, topmost, waits in ((None, 1, 1, False), ("Code", 1, 1, True), (None, 1, 2, True)):
            with self.subTest(full_screen=full_screen, topmost=topmost), \
                    patch.object(bench, "full_screen_app", return_value=full_screen), \
                    patch.object(bench, "front_process_pid", return_value=active), \
                    patch.object(bench, "top_window_pid", return_value=topmost), \
                    redirect_stdout(StringIO()) as shown:
                bench.wait_for_desktop(timeout=0)
                self.assertEqual("ACTION NEEDED" in shown.getvalue(), waits)

    def test_the_report_names_every_file_and_marks_what_is_wrong(self):
        there, gone = self.folder / "new.txt", self.folder / "old.txt"
        there.write_text("x")
        for expected_there, expected_gone, marks in ((True, False, 0), (False, True, 2)):
            files = bench.file_report({"files": [("renamed to", there, expected_there), ("old name", gone, expected_gone)]})
            self.assertEqual([(item["path"], item["exists"]) for item in files], [(str(there), True), (str(gone), False)])
            with redirect_stdout(StringIO()) as shown:
                bench.print_files({"files": files})
            self.assertIn(str(there), shown.getvalue())
            self.assertEqual(shown.getvalue().count("<-"), marks)

    def test_with_a_live_person_only_what_they_did_not_do_themselves_counts(self):
        document, output = self.folder / "a.txt", self.folder / "b.txt"
        document.write_text("old\n")
        output.write_text("old\nAGENT_CHANGE=ok\n")
        saw_change = {"tool_results": [{"tool": "replace_text", "text": "AGENT_CHANGE=ok"}]}
        for typed, result, ok in (
                ("Starting note hello", {"focus_moves": 4, "mouse_moves": 90}, True),
                ("Starting note", {}, False),  # nobody typed, so it proves nothing
                ("Starting note hello", {"focus_moves_not_by_person": 1}, False),
                ("Starting note hello", {"mouse_by_program": 1}, False)):
            context = {"output": output, "document": document, "original": "old\n", "expected": output.read_text(),
                       "note_id": "n", "note_before": "Starting note", "human_text": None, "typing": {}}
            with self.subTest(typed=typed, result=result), patch.object(bench, "user_note_body", return_value=typed):
                row = bench.task8_verify(context, {**saw_change, **result})
                self.assertEqual(row["ok"], ok)
                self.assertNotIn("hello", str(row))  # what the person typed stays out of the report

    def test_one_switch_counts_once_and_each_signal_has_its_own_baseline(self):
        def event(signal, old, new):
            return {"t": 1.0, "signal": signal, "from_name": old, "to_name": new}

        there_and_back = [event(s, a, b) for a, b in (("Notes", "TextEdit"), ("TextEdit", "Notes"))
                          for s in ("active app", "topmost window")]
        self.assertEqual(focus.count_front_changes({"front_events": there_and_back}), 2)
        self.assertEqual(focus.count_front_changes({"front_events": there_and_back[1:2]}), 1)
        self.assertEqual(focus.count_front_changes({"front_events": []}), 0)

        report = {"baseline_name": "Notes", "baseline_top_name": "TextEdit", "mouse_events": [], "mouse_moves": 0,
                  "focus_moved": True, "front_events": [event("topmost window", "TextEdit", "Preview"),
                                                        event("topmost window", "Preview", "TextEdit")]}
        split = focus.classify(report, [], {"TextEdit"}, 0.0)
        self.assertEqual((len(split["front_to_target"]), len(split["front_restored"])), (0, 1))


if __name__ == "__main__":
    unittest.main()
