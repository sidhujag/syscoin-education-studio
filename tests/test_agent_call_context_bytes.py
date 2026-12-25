"""Bound exact actor-local UTF-8 context through the live, unified projection."""
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_call_memory as memory, agent_live, agent_recall, agent_store, client_live
from tests.test_agent_live import Live


class CaptionContext(TestCase):
    def exercise(self, postgres):
        if postgres:
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            class FixturePool:
                db = SimpleNamespace(close=lambda: None)
                connection = pool.connection
            self.enterContext(patch("tests.test_agent_hiring._Pool", return_value=FixturePool()))

        fixture = Live()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        agent = fixture.agent
        agent.memory(enabled=True)
        call = fixture.reserve()
        session = "context-bytes-synthetic"
        call.dispatch()
        call.settle({"session_id": session}, final=False)
        call.begin_observer(session)

        def caption(i, body, *, draft=False):
            return dict(type=client_live.OUTPUT_DRAFT if draft else "session.input_transcript.delta",
                        event_id=f"context-{i}", start_ms=i*10+1, end_ms=i*10+5, delta=body)

        bodies = [f'Caption {i}: "Résumé" — 北京。' for i in range(64)]
        for start in range(0,64,16):
            call.remember_captions(session, [caption(i,bodies[i],draft=i%3==0)
                                   for i in range(start,min(64,start+16))])
        long = "Oversized local marker " + ("界"*1700)
        call.remember_captions(session, [caption(64,long)])
        call.settle({"seconds":10}, final=True)
        call.end_observer(session,closed=True)

        fixture.now+=1  # Later genuine receipt, not an unrelated equal-time tie.
        meeting=fixture.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"context-bytes-meet"},final=False)
        meeting.remember_captions("context-bytes-meet",[caption(100,"Attended meeting note.")])
        meeting.settle({"seconds":1},final=True)

        fixture.now+=1
        future=fixture.reserve()
        future.dispatch()
        future.settle({"session_id":"context-bytes-future"},final=False)
        future.begin_observer("context-bytes-future")
        future.remember_captions("context-bytes-future",[caption(101,"Already heard by this call.")])
        with agent.store() as db:
            # Actual generic history preserves full prior caption data, source
            # labels and stable exact pins independent of bounded live input.
            from studio import agent_observation_turn as attention
            rows=attention.observations(db,agent,["studio_calls"],limit=128)
            self.assertEqual(len(rows),66)
            self.assertEqual({r["body"]["text"] for r in rows},set(bodies+[long,"Already heard by this call."]))
            pins={r["id"]:agent_recall.record_pin(db,r["id"],agent) for r in rows}
            self.assertTrue(all(pins.values()))

        # The actual private provider context uses bounded source-labelled
        # bodies, not the retired standalone formatter. Signed events in this
        # fixture travel through the ordinary real synthetic workspace.
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=fixture.f.send):
            seen={}
            context=future.live_context("",seen)
            body=json.loads(context[context.index("[{"):])
            self.assertLessEqual(len(body),8)
            self.assertTrue(body)
            self.assertLessEqual(sum(len(agent_store.encode(r).encode())+1 for r in body),3600)
            self.assertNotIn(long,context)
            self.assertNotIn("Already heard by this call.",context)
            self.assertIn("Attended meeting note.",context)
            self.assertTrue(all(r["source"] in ("studio_calls","meet_calls") for r in body))
            self.assertTrue(all(r["audience"] in ("private_call","meeting") for r in body))
            for r in body:
                if r["text"] in bodies:
                    i=bodies.index(r["text"])
                    self.assertEqual((r["direction"],r["speech"]),
                        ("outgoing","playback_unconfirmed") if i%3==0 else ("incoming","fragment"))
            self.assertEqual(set(seen),{r["id"] for r in body})
            followup=future.live_context("",seen)
            if followup:
                extra=json.loads(followup[followup.index("[{"):])
                self.assertTrue({r["id"] for r in body}.isdisjoint(r["id"] for r in extra))  # No duplicate append.
        future.settle({"seconds":1},final=True)
        future.end_observer("context-bytes-future",closed=True)

    def test_exact_utf8_local_context_bytes(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_exact_utf8_local_context_bytes_postgres(self):
        self.exercise(True)
