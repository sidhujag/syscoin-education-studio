"""Real unittest regression controls for nested fixture error reporting."""
import asyncio
from contextlib import contextmanager
from threading import Event
from unittest import IsolatedAsyncioTestCase, TestCase, TestResult

from tests.borrowed_fixture import borrow_fixture, drain_fixture_executor, setup_fixture


class BorrowedFixture(TestCase):
    def test_cleanup_failure_reports_original_traceback_and_preserves_lifo(self):
        trace = []

        def fail():
            trace.append("failure")
            raise RuntimeError("injected cleanup")

        @contextmanager
        def resource():
            trace.append("open")
            try:
                yield
            finally:
                trace.append("close")

        class Inner(TestCase):
            def setUp(self):
                self.addCleanup(trace.append, "inner-old")
                self.addCleanup(fail)
                self.enterContext(resource())

        class Middle(TestCase):
            def setUp(self):
                self.addCleanup(trace.append, "middle-old")
                setup_fixture(self, Inner())
                self.addCleanup(trace.append, "middle-new")

        class Outer(TestCase):
            def runTest(self):
                self.addCleanup(trace.append, "outer-old")
                setup_fixture(self, Middle())
                self.addCleanup(trace.append, "outer-new")

        result = Outer().run(TestResult())
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("RuntimeError: injected cleanup", result.errors[0][1])
        self.assertIn("in fail", result.errors[0][1])
        self.assertEqual(trace, ["open", "outer-new", "middle-new", "close",
                                 "failure", "inner-old", "middle-old", "outer-old"])

    def test_current_context_tasks_placement_chain_propagates_cleanup(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tests import test_arrival_context as context, test_peer_tasks as tasks, test_peer_placement as placement
        trace=[]
        def fail():
            trace.append("failure")
            raise RuntimeError("nested placement cleanup")
        def placement_setup(fixture):
            fixture.agent=object()
            fixture.service=SimpleNamespace(swarm=SimpleNamespace())
            fixture.addCleanup(trace.append,"placement-old")
            fixture.addCleanup(fail)
            fixture.addCleanup(trace.append,"placement-new")
        def client(agent,exchange):
            return SimpleNamespace(agent=agent,sync=lambda:{"actor":"fixture"})
        class Owner(TestCase):
            def runTest(self):
                self.addCleanup(trace.append,"outer-old")
                setup_fixture(self,context.Context())
                self.addCleanup(trace.append,"outer-new")
        with (patch.object(placement.Placement,"setUp",placement_setup),
              patch.object(placement.Placement,"submit",return_value=object()),
              patch.object(placement.Placement,"decision",return_value={}),
              patch.object(placement.Placement,"call",return_value={"placed":4}),
              patch.object(tasks.Tasks,"post",return_value=1),
              patch.object(tasks,"Client",client),patch.object(context,"Client",client)):
            result=Owner().run(TestResult())
        self.assertEqual(result.testsRun,1)
        self.assertEqual(len(result.errors),1)
        self.assertIn("RuntimeError: nested placement cleanup",result.errors[0][1])
        self.assertEqual(result.failures,[])
        self.assertEqual(trace,["outer-new","placement-new","failure","placement-old","outer-old"])

    def test_explicit_nested_fixture_methods_forward_cleanup_before_acquisition(self):
        trace=[]
        def fail():
            trace.append("failure")
            raise RuntimeError("explicit workspace cleanup")
        class Inner(TestCase):
            def workspace(self):
                self.addCleanup(trace.append,"inner-old")
                self.addCleanup(fail)
                self.addCleanup(trace.append,"inner-new")
                return "workspace"
        class Middle(TestCase):
            def connect(self):
                self.addCleanup(trace.append,"middle-old")
                result=borrow_fixture(self,Inner()).workspace()
                self.addCleanup(trace.append,"middle-new")
                return result
        class Outer(TestCase):
            def setUp(self):
                self.addCleanup(trace.append,"outer-old")
                self.assertEqual(borrow_fixture(self,Middle()).connect(),"workspace")
                self.addCleanup(trace.append,"outer-new")
            def runTest(self):
                trace.append("body")
        result=Outer().run(TestResult())
        self.assertEqual(len(result.errors),1)
        self.assertIn("RuntimeError: explicit workspace cleanup",result.errors[0][1])
        self.assertEqual(result.failures,[])
        self.assertEqual(trace,["body","outer-new","middle-new","inner-new","failure",
                                "inner-old","middle-old","outer-old"])

    def test_setup_failure_still_releases_every_acquired_resource(self):
        import socket
        from unittest.mock import patch
        connect, resolve = socket.socket.connect, socket.getaddrinfo
        trace = []

        class Inner(TestCase):
            def setUp(self, *, name):
                self.addCleanup(trace.append, name)
                self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("Offline only")))
                self.enterContext(patch.object(socket, "getaddrinfo", side_effect=AssertionError("Offline only")))
                raise RuntimeError("injected setup")

        class Middle(TestCase):
            def setUp(self):
                self.addCleanup(trace.append, "middle")
                setup_fixture(self, Inner(), name="inner")

        class Outer(TestCase):
            def setUp(self):
                self.addCleanup(trace.append, "outer")
                setup_fixture(self, Middle())

            def runTest(self):
                self.fail("Must not enter body after setup failed")

        result = Outer().run(TestResult())
        self.assertEqual(len(result.errors), 1)
        self.assertIn("RuntimeError: injected setup", result.errors[0][1])
        self.assertEqual(result.failures, [])
        self.assertEqual(trace, ["inner", "middle", "outer"])
        self.assertIs(socket.socket.connect, connect)
        self.assertIs(socket.getaddrinfo, resolve)

    def test_cancelled_executor_work_settles_before_owner_cleanup(self):
        entered, release, finished = Event(), Event(), Event()
        trace = []

        class Fixture(TestCase):
            def setUp(self):
                def assert_drained():
                    if not finished.is_set():
                        raise AssertionError("fixture released before executor settled")
                    trace.append("cleanup")
                self.addCleanup(assert_drained)

        class Outer(IsolatedAsyncioTestCase):
            async def asyncSetUp(self):
                setup_fixture(self, Fixture())

            async def runTest(self):
                def background():
                    entered.set()
                    if release.wait(2):
                        trace.append("thread")
                        finished.set()
                task = asyncio.create_task(asyncio.to_thread(background))
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                self.assertTrue(task.cancelled())
                self.assertFalse(finished.is_set())
                asyncio.get_running_loop().call_later(.01, release.set)

            async def asyncTearDown(self):
                await drain_fixture_executor()

        try:
            result = Outer().run(TestResult())
            self.assertTrue(result.wasSuccessful(), result.errors)
            self.assertEqual(trace, ["thread", "cleanup"])
        finally:
            release.set()
