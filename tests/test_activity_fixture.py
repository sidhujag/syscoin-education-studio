"""Real thread and unittest controls for the offline activity fixture."""
from threading import Event, Timer
from unittest import TestCase, TestResult
from unittest.mock import patch

from studio import agent_activity
from tests.activity_fixture import register_activity_drains, track_activity_reporters
from tests.borrowed_fixture import setup_fixture


class ActivityFixture(TestCase):
    def exercise(self, *, timeout, release_before_cleanup, later_pool=False):
        started, release, finished = Event(), Event(), Event()
        trace, observed = [], []

        def held_send(reporter):
            started.set()
            if release.wait(3):
                trace.append("reporter")
                finished.set()

        class Owner(TestCase):
            def runTest(self):
                self.addCleanup(trace.append, "fixture")
                class Borrowed(TestCase):
                    def setUp(self):
                        self.activity = track_activity_reporters(self, timeout=timeout)
                borrowed = setup_fixture(self, Borrowed())
                reporter = agent_activity._Reporter(None, ("fixture",), None)
                observed.append(reporter)
                self.assertEqual(borrowed.activity.reporters, [reporter])
                track = agent_activity._Track(reporter)
                with agent_activity._changed:
                    reporter.sessions[track] = None
                # The genuine production finish may return before its
                # best-effort reporter thread exits. The fixture must drain.
                self.assertEqual(track.finish("idle"), "idle")
                self.assertTrue(started.wait(2))
                self.assertTrue(reporter.thread.is_alive())
                self.assertFalse(finished.is_set())
                if later_pool:
                    self.addCleanup(trace.append, "replacement pool")
                    register_activity_drains(borrowed)
                if release_before_cleanup:
                    timer = Timer(.04, release.set)
                    timer.start()

        try:
            with patch.object(agent_activity._Reporter, "send", held_send):
                result = Owner().run(TestResult())
                if release_before_cleanup:
                    self.assertTrue(result.wasSuccessful(), result.errors)
                    self.assertEqual(trace, ["reporter", "replacement pool", "fixture"] if later_pool else ["reporter", "fixture"])
                    self.assertFalse(observed[0].thread.is_alive())
                else:
                    self.assertEqual(len(result.failures), 1)
                    self.assertEqual(result.errors, [])
                    self.assertIn("fixture activity reporters did not settle", result.failures[0][1])
                    self.assertEqual(trace, ["fixture"])
                    self.assertTrue(observed[0].thread.is_alive())
        finally:
            release.set()
            for reporter in observed:
                if reporter.thread:
                    reporter.thread.join(3)

    def test_running_reporter_settles_before_fixture_release(self):
        self.exercise(timeout=2, release_before_cleanup=True)

    def test_stalled_reporter_cleanup_fails_instead_of_silent_green(self):
        self.exercise(timeout=.01, release_before_cleanup=False)

    def test_reopened_pool_cleanup_also_waits_for_reporters(self):
        self.exercise(timeout=2, release_before_cleanup=True, later_pool=True)

    def test_nested_tracker_keeps_only_its_actual_store(self):
        from types import SimpleNamespace
        first, second = object(), object()
        agent1 = SimpleNamespace(path=first)
        agent2 = SimpleNamespace(path=second)

        class Owner(TestCase):
            def runTest(self):
                outer = track_activity_reporters(self,owns=lambda agent:agent.path is first)
                inner = track_activity_reporters(self,owns=lambda agent:agent.path is second)
                r1=agent_activity._Reporter(agent1, ("first",), None)
                r2=agent_activity._Reporter(agent2, ("second",), None)
                self.assertEqual(outer.reporters, [r1])
                self.assertEqual(inner.reporters, [r2])

        result = Owner().run(TestResult())
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
