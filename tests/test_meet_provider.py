"""Replace the participant service without changing attendance, audio or receipt policy."""
import asyncio
import time
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from studio import app_meet, cloud_captions, cloud_meet, cloud_meet_link, cloud_operator_live, org_store as store
from studio.attendee import ParticipantProvider
from tests import test_app_meet as apps, test_meet_receipts as receipts


class Rooms(ParticipantProvider):
    """A second implementation with native methods. No Attendee paths or states."""
    namespace = "rooms"
    supports_roster = True

    def __init__(self):
        self.arrivals, self.departures = [], []
        self.state = "joined"
        self.active = False

    def check_ready(self):
        self.active = True

    def openings(self, capacity, tickets):
        return capacity - len(tickets)

    def create(self, **options):
        self.arrivals.append(options)
        return "rooms_1"

    def status(self, bot, *, timeout=None):
        return self.state

    def leave(self, bot):
        self.departures.append(bot)
        return self.state

    def observations(self, bot, since):
        return [], []


class Providers(IsolatedAsyncioTestCase):
    async def fixture(self):
        f = receipts.ReturnWatch()
        f.addCleanup = self.addCleanup  # Includes ReturnWatch.addAsyncCleanup and nested workspace cleanups.
        f.enterContext = self.enterContext  # Register the temporary workspace on this test runner.
        await f.asyncSetUp()
        return f

    def leave(self, f, ref):
        with store.database(f.path, write=True) as db:
            from studio.app_native import Context
            row=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.actor,)).fetchone()
            c=Context(db,int(time.time()),f.actor,service=f.service,row=row,
                      deployment=f.service.config.deployment,request_id="meet_provider_fixture")
            return apps.tools(c)["attend"].handler(c,dict(reference=ref,intent="leave"))

    async def test_both_providers_obey_apps_leave_and_settle_the_original_call(self):
        results = []
        for alternate in (False, True):
            f = await self.fixture()
            if alternate:
                rooms = f.api = Rooms()
                cloud_meet_link._authenticated(rooms)
                self.assertTrue(rooms.active)
                self.assertEqual(cloud_meet_link._openings(rooms, 3, ["pending"]), 2)
                self.assertEqual(cloud_captions.Captions(rooms, "rooms_1", 0).fetch(f.now), ([], [], f.now))
            async with f.worker():
                await f.started.get()
                if alternate:
                    rooms.state = "ended"
                self.leave(f, await f.wait("connected"))
                await f.wait("staying out")
            with store.database(f.path) as db:
                results.append([tuple(r) for r in db.execute("SELECT status,live_seconds,usage_final FROM org_calls")])
            if alternate:
                arrival, = rooms.arrivals
                self.assertEqual(arrival["ticket"], f.invite.ticket)
                self.assertEqual(arrival["audio"], "wss://voice.invalid/test")
                self.assertIsNone(arrival["presentation"])
                self.assertEqual(rooms.departures, ["rooms_1"])
            else:
                self.assertEqual(len(f.visits), 1)
                self.assertEqual(f.visits[0]["recording_settings"], {"format": "none"})
                self.assertEqual(f.leaves, ["/bot_1/leave"])
        self.assertEqual(*results)
        self.assertEqual(results[0], [("ended", 7, 1)])

    async def test_withdraw_during_creation_recovers_participant_without_paid_start(self):
        f = await self.fixture()
        rooms = Rooms()
        entered, release = threading.Event(), threading.Event()
        original = rooms.create

        def create(**request):
            entered.set()
            if not release.wait(4):
                raise TimeoutError()
            return original(**request)

        rooms.create = create
        start = Mock(side_effect=AssertionError("No paid start after Leave."))
        self.enterContext(patch.object(cloud_operator_live, "meeting", start))
        from tests.meet_fixtures import choose_join
        choose_join(f.service,f.invite)
        task = asyncio.create_task(cloud_meet.visit(f.service, rooms, f, f.invite, cloud_meet.Floor()))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.leave(f, await asyncio.wait_for(f.wait("connecting"), 2))
        finally:
            release.set()
        with self.assertRaises(store.Conflict):
            await task
        start.assert_not_called()
        self.assertEqual(rooms.departures, ["rooms_1"])

    async def test_cold_cleanup_only_on_the_original_provider(self):
        f = await self.fixture()
        rooms = f.api = Rooms()
        async with f.worker():
            await f.started.get()
            self.leave(f, await f.wait("connected"))
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SELECT bot FROM org_attendance").fetchone()[0], "rooms_1")
        foreign = Mock(side_effect=AssertionError("No request to another provider."))
        cloud_meet._reconcile(f.service, foreign, f.now + 1, ())
        foreign.assert_not_called()
        rooms.state = "ended"
        cloud_meet._reconcile(f.service, rooms, f.now + 2, ())
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SELECT bot FROM org_attendance").fetchone()[0], "")
        self.assertEqual(len(rooms.arrivals), 1)
        self.assertEqual(rooms.departures, ["rooms_1"])

    async def test_unknown_create_is_never_sent_to_replacement(self):
        f = await self.fixture()
        rooms = Rooms()
        rooms.create = Mock(side_effect=TimeoutError())
        start = Mock(side_effect=AssertionError("No paid start after unknown admission."))
        from tests.meet_fixtures import choose_join
        choose_join(f.service,f.invite)
        with patch.object(cloud_operator_live, "meeting", start), self.assertRaises(TimeoutError):
            await cloud_meet.visit(f.service, rooms, f, f.invite, cloud_meet.Floor())
        start.assert_not_called()
        replacement = Mock(side_effect=AssertionError("Never reissue an uncertain admission."))
        self.assertFalse(cloud_meet._poll(f.service, f.calendar, replacement, f.now, ()))
        replacement.assert_not_called()
        rooms.create.assert_called_once()
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SELECT bot FROM org_attendance").fetchone()[0], "?")
