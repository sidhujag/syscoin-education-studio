"""A signed status read can overtake the final call observer reply."""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, agent_live_sdk, client_live
from tests import test_agent_live as fixture
from tests.borrowed_fixture import setup_fixture


class ObserverClose(IsolatedAsyncioTestCase):
    async def close_call(self, *, withdraw=False, conflicts=0):
        worker = setup_fixture(self, fixture.Live())
        grant = worker.reserve()
        session = "private-session"
        grant.dispatch()
        grant.settle({"session_id": session}, final=False)
        grant.begin_observer(session)
        grant.remember_captions(session, [
            dict(type="session.input_transcript.delta", event_id="in", start_ms=0, end_ms=20, delta="Question"),
            dict(type=client_live.OUTPUT_DRAFT, event_id="out", start_ms=20, end_ms=40, delta="Answer"),
        ])
        worker.outside(grant.ticket, remote=session, seconds=3)
        relay = agent_live_sdk._Relay(grant, None, None, set(), session)
        await relay.terminal(SimpleNamespace(session=SimpleNamespace(id=session),
            reason="close_requested", usage=SimpleNamespace(seconds=3)))

        probes, decisions = [], []

        def overlap(packet):
            reply = worker.f.send(packet)
            probes.append(packet)
            if len(probes) == 1:
                status = agent_arrival.voice(worker.agent, worker.f.send, enabled=False if withdraw else None)
                decisions.append(status["enabled"])
            if len(probes) <= conflicts:
                # A work poll, unlike checking voice consent, takes a new serial.
                agent_arrival.call(worker.agent, "poll", {}, worker.f.send)
            return reply

        overlap.studio_origin = worker.f.send.studio_origin
        with patch.object(agent_arrival, "https", return_value=overlap):
            await relay.finish_observer()
        self.assertTrue(probes)
        self.assertEqual(decisions, [not withdraw])
        self.assertTrue(all(p["action"] == "voice" and p["data"] == dict(ticket=grant.ticket, observer=True)
                            for p in probes))
        self.assertEqual(len({p["nonce"] for p in probes}), len(probes))
        self.assertEqual([p["serial"] for p in probes], [probes[0]["serial"] + i for i in range(len(probes))])
        [call] = worker.rows()
        self.assertEqual((call["state"], call["seconds"], call["final"]), ("ended", 3, 1))
        [observer] = worker.rows("agent_direct_observers")
        return observer["state"], [r["role"] for r in worker.rows("agent_private_captions")], len(probes)

    async def test_new_signed_status_preserves_the_draft(self):
        self.assertEqual(await self.close_call(), ("closed", ["user", "draft"], 1))

    async def test_new_operation_retries_the_observer_only(self):
        self.assertEqual(await self.close_call(conflicts=1), ("closed", ["user", "draft"], 2))

    async def test_withdrawal_prevents_qualified_close_and_keeps_observed_speech(self):
        state, roles, _ = await self.close_call(withdraw=True)
        self.assertEqual((state, roles), ("unknown", ["user", "draft"]))

    async def test_continuous_conflicts_leave_the_observer_unknown(self):
        self.assertEqual(await self.close_call(conflicts=4), ("unknown", ["user", "draft"], 3))
