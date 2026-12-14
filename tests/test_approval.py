"""Ask for approval in a real pseudo-terminal, as a person would see it."""

import fcntl
import os
import pty
import subprocess
import sys
import termios
import time
import unittest
from pathlib import Path

ASK = """
import sys, threading, time
from unittest.mock import patch
import harness
harness.APPROVAL_SECONDS = float(sys.argv[1])
print("READY", flush=True)
time.sleep(0.5)
with patch.object(harness.subprocess, "Popen"):  # no notification during a test
    print("RESULT", harness.ask_on_terminal("The agent wants to delete a.txt", threading.Event()), flush=True)
"""


class ApprovalPromptTests(unittest.TestCase):
    def ask(self, answer, early=b"", seconds=5):
        """Run the prompt in its own terminal. `early` is typed before the question, `answer` after it."""
        person, terminal = pty.openpty()
        child = subprocess.Popen(
            [sys.executable, "-c", ASK, str(seconds)], cwd=Path(__file__).parent.parent,
            stdin=terminal, stdout=terminal, stderr=terminal, start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(terminal)
        self.addCleanup(os.close, person)
        self.addCleanup(child.wait)
        seen, typed_early, answered = b"", False, False
        deadline = time.monotonic() + 30
        while b"RESULT" not in seen and time.monotonic() < deadline:
            try:
                seen += os.read(person, 4096)
            except OSError:
                break
            if b"READY" in seen and not typed_early:
                os.write(person, early)
                typed_early = True
            if b"means NO: " in seen and not answered:
                os.write(person, answer)
                answered = True
        self.assertIn(b"The agent wants to delete a.txt", seen)
        return b"RESULT True" in seen

    def test_only_a_clear_yes_approves(self):
        for answer, approved in ((b"y\n", True), (b"n\n", False), (b"yellow\n", False)):
            with self.subTest(answer=answer):
                self.assertEqual(self.ask(answer), approved)

    def test_keys_typed_before_the_question_do_not_answer_it(self):
        for early in (b"y\ny\n", b"y"):  # with and without Enter
            with self.subTest(early=early):
                self.assertFalse(self.ask(b"\n", early=early))

    def test_no_answer_in_time_means_no(self):
        self.assertFalse(self.ask(b"", seconds=0.6))


if __name__ == "__main__":
    unittest.main()
