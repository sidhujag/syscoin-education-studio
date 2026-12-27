"""A passthrough call has one dispatch and two independent provider receipts."""
from dataclasses import replace
from unittest import TestCase

from studio import agent_anam_account, agent_live, client_live
from studio.agent_store import digest, encode
from tests import test_agent_anam_account as fixture


class RendererReceipt(TestCase):
    opening = fixture.Accounts.opening

    def setUp(self):
        fixture.Accounts.setUp(self)
        self.media = dict(avatar_id="avatar-5", avatar_model="cara-4.1-express",
                          voice_id="marin", speech_model=client_live.MODEL)
        agent_anam_account.configure(self.agent, "renderer", "test-org",
                                     value="synthetic-primary-credential", media=self.media)

    def test_independent_sessions_and_cumulative_final_receipts(self):
        grant = self.opening(self.agent, self.media)
        with self.assertRaises(ValueError):
            grant.renderer_receipt("face-one")
        grant.dispatch()
        with self.assertRaises(ValueError):
            grant.renderer_receipt("face-one", 7)
        grant.renderer_receipt("face-one")
        with self.assertRaises(ValueError):
            grant.settle(dict(refused=True), final=True)
        [call] = self.worker.rows()
        self.assertEqual((call["state"], call["session"], call["seconds"]), ("unknown", None, None))
        grant.settle(dict(session_id="voice-one"), final=False)
        grant.settle(dict(seconds=5), final=True)
        for _ in range(2):
            grant.renderer_receipt("face-one")
            grant.renderer_receipt("face-one", 7)
        [call] = self.worker.rows()
        [run] = self.worker.rows("agent_model_runs")
        self.assertEqual((call["session"], call["seconds"], call["final"]), (digest("voice-one"), 5, 1))
        self.assertEqual((run["state"], run["dispatches"]), ("completed", 1))
        self.assertEqual(self.worker.rows("agent_live_renderers"), [dict(ticket=grant.ticket,
            account=grant.anam_account.authority, session=digest("face-one"), seconds=7)])
        with self.assertRaises(ValueError):
            grant.renderer_receipt("face-one", 8)
        other = self.opening(self.agent, self.media, channel="Meet")
        other.dispatch()
        with self.assertRaises(ValueError):
            other.renderer_receipt("face-one")
        other.renderer_receipt("face-two")
        other.renderer_receipt("face-two", 0)
        self.assertEqual([r["seconds"] for r in self.worker.rows("agent_live_renderers")], [7, 0])

    def test_binding_and_unknown_duration_survive_reconciliation(self):
        grant = self.opening(self.agent, self.media)
        grant.dispatch()
        grant.renderer_receipt("face")
        for invalid in (replace(grant, _anam=replace(grant.anam_account, generation="changed")),
                        replace(grant, _record=dict(grant._record, nonce="0"*64)),
                        replace(grant, _media_json=encode(dict(self.media, voice_id="ash")))):
            with self.assertRaises(ValueError):
                invalid.renderer_receipt("face", 2)
        for args in (("wrong",), ("wrong", 3), ("face", True), ("face", -1), ("face", 86401)):
            with self.assertRaises(ValueError):
                grant.renderer_receipt(*args)
        self.worker.outside(grant.ticket, seconds=25)
        self.assertEqual(agent_live.reconcile(self.agent, self.worker.f.send), 1)
        [call], [renderer] = self.worker.rows(), self.worker.rows("agent_live_renderers")
        self.assertEqual((call["state"], call["session"], call["seconds"]), ("ended", None, None))
        self.assertEqual((renderer["session"], renderer["seconds"]), (digest("face"), None))
        self.worker.now = grant._record["expires"] + 1
        grant.renderer_receipt("face", 4)
        self.assertEqual(self.worker.rows("agent_live_renderers")[0]["seconds"], 4)

    def test_unjoined_can_be_refused_and_legacy_calls_do_not_bind_a_second_session(self):
        grant = self.opening(self.agent, self.media)
        grant.dispatch()
        grant.settle(dict(refused=True), final=True)
        with self.assertRaises(ValueError):
            grant.renderer_receipt("late")
        legacy = fixture.profile(1)
        agent_anam_account.configure(self.agent, "renderer", "test-org", media=legacy)
        call = self.opening(self.agent, legacy)
        call.dispatch()
        with self.assertRaises(ValueError):
            call.renderer_receipt("unexpected")
        call.settle(dict(session_id="main"), final=False)
        call.settle(dict(seconds=6), final=True)
        [unused] = self.worker.rows("agent_live_renderers")
        self.assertIsNone(unused["session"])
