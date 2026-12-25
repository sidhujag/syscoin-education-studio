"""A newly requested provider receipt cannot use a retired local renderer account."""
import asyncio
from importlib.util import find_spec
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import patch

from studio import agent_anam, agent_anam_account, agent_cloud
from tests import test_agent_anam_transport as fixture

_CONNECT = agent_anam.connect


@skipUnless(fixture.AVAILABLE and find_spec("agents"), "Install optional call media dependencies")
class RendererDuration(IsolatedAsyncioTestCase):
    open, stop = fixture.SignedMedia.open, fixture.SignedMedia.stop

    async def asyncSetUp(self):
        await fixture.SignedMedia.asyncSetUp(self)

    async def exercise(self, change):
        import httpx2
        from openai import DefaultHttpxClient
        agent = self.worker.agent
        reads = []

        def replace(key):
            agent_anam_account.configure(agent, "renderer", "test-org", value=key,
                                         replace=True, media=fixture.MEDIA)

        def retire():
            if change == "forget":
                self.assertTrue(agent_cloud.forget_secret(agent, "renderer", "anam"))
            elif change == "pause":
                agent.pause()
            elif change == "expiry":
                self.worker.now = self.grant._record["expires"] + 1
            else:
                replace("synthetic-other-renderer-key")
                if change == "aba":
                    replace(self.anam_key)
            self.assertFalse(self.grant.current())

        def response(request):
            reads.append((request.url.path, request.headers["Authorization"]))
            return httpx2.Response(200, json={"id": self.peer.session_id,
                "endTime": "fixture-ended", "sessionLengthMs": 7000})

        def client(**options):
            # Retire between actual HTTP client construction and the first GET.
            if change == "during_setup":
                retire()
            return DefaultHttpxClient(transport=httpx2.MockTransport(response), **options)

        with (patch.object(agent_anam, "connect", _CONNECT),
              patch("anam.AnamClient", return_value=self.peer.client),
              patch("openai.DefaultHttpxClient", side_effect=client)):
            self.assertEqual((await self.open())["type"], "session.started")
            self.assertTrue(self.grant.current())
            if change not in ("current", "during_setup"):
                retire()
            await self.commands.put(dict(type="session.close"))
            await asyncio.wait_for(self.pump, 5)

        [call], [run] = self.worker.rows(), self.worker.rows("agent_model_runs")
        self.assertEqual(run["dispatches"], 1)
        self.peer.client.close.assert_awaited_once()
        self.peer.client.connect_async.assert_awaited_once()
        if change in ("current", "pause", "expiry"):
            self.assertEqual(reads, [("/v1/sessions/" + self.peer.session_id,
                                      "Bearer " + self.anam_key)])
            self.assertEqual((call["state"],call["seconds"],call["final"]), ("ended",7,1))
        else:
            self.assertEqual(reads, [])
            self.assertEqual((call["state"],call["seconds"],call["final"]), ("ended",None,0))

    async def test_current_receipt(self): await self.exercise("current")
    async def test_pause_receipt(self): await self.exercise("pause")
    async def test_expired_receipt(self): await self.exercise("expiry")
    async def test_forgotten_account(self): await self.exercise("forget")
    async def test_replaced_account(self): await self.exercise("replace")
    async def test_identical_reinstated_key_never_restores_old_account(self): await self.exercise("aba")
    async def test_account_changes_during_client_setup(self): await self.exercise("during_setup")


@skipUnless(fixture.AVAILABLE and find_spec("agents") and os.getenv("STUDIO_TEST_PG_URL"),
            "Use disposable PostgreSQL")
class PostgresRendererDuration(RendererDuration):
    async def asyncSetUp(self):
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())

        class FixturePool:
            db = SimpleNamespace(close=lambda: None)
            connection = pool.connection

        self.enterContext(patch("tests.test_agent_hiring._Pool", return_value=FixturePool()))
        await super().asyncSetUp()
