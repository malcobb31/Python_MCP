"""Stopping, the time limit and the person's thinking time, with a fake connection instead of the server."""

import asyncio
import signal
import time
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import harness

NO_FOCUS_EVENTS = {"front_events": [], "mouse_events": [], "mouse_moves": 0, "mouse_by_program": 0,
                   "focus_moved": False, "baseline_name": "Code", "baseline_top_name": "Code"}


@asynccontextmanager
async def connection(*_args, **_kwargs):
    yield None, None


@asynccontextmanager
async def session(_reader, _writer, elicitation_callback=None):
    try:
        yield SimpleNamespace(initialize=AsyncMock(), ask=elicitation_callback,
                              list_tools=AsyncMock(return_value=SimpleNamespace(tools=[])))
    except asyncio.CancelledError:  # the real one does this when it is stopped in the middle of a call
        raise ExceptionGroup("closing", [ConnectionError("broken")])


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        self.enterContext(patch.object(harness, "stdio_client", connection))
        self.enterContext(patch.object(harness, "ClientSession", session))
        monitor = Mock(stop=Mock(return_value=NO_FOCUS_EVENTS))
        self.enterContext(patch.object(harness, "FocusMonitor", Mock(return_value=Mock(start=lambda: monitor))))

    def run_agent(self, loop, timeout=5, approver=None):
        with patch.object(harness, "run_scripted_loop", loop):
            return asyncio.run(harness.run("task", harness.SCRIPTED, timeout=timeout, approver=approver))

    def test_ctrl_c_stops_the_run_instead_of_being_recorded_as_a_failure(self):
        async def loop(**_kwargs):
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(5)

        with self.assertRaises(KeyboardInterrupt):
            self.run_agent(loop)

    def test_the_time_limit_is_a_timeout_and_not_an_error(self):
        async def loop(**_kwargs):
            await asyncio.sleep(5)

        result = self.run_agent(loop, timeout=1)
        self.assertEqual((result["timed_out"], result["error"], result["final"]), (True, None, None))

    def test_the_person_may_think_longer_than_the_time_limit(self):
        def person(_question, _stop):
            time.sleep(1.3)
            return True

        async def loop(session, **_kwargs):
            answer = await session.ask(None, SimpleNamespace(message="delete a.txt?"))
            return {"final": answer.action, "steps": 1}

        result = self.run_agent(loop, timeout=1, approver=person)
        self.assertEqual((result["timed_out"], result["final"]), (False, "accept"))
        self.assertEqual(result["approvals"], [{"question": "delete a.txt?", "approved": True}])
        self.assertLess(result["elapsed"], 1)

    def test_without_anybody_to_ask_the_server_is_told_so(self):
        async def loop(session, **_kwargs):
            return {"final": str(session.ask), "steps": 0}

        self.assertEqual(self.run_agent(loop)["final"], "None")


if __name__ == "__main__":
    unittest.main()
