"""Bounded actor-local captions serialize each exact context item once."""
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_call_memory as memory, agent_store, client_live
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
        call = fixture.reserve()
        session = "context-bytes-synthetic"
        call.dispatch()
        call.settle({"session_id": session}, final=False)
        call.begin_observer(session)
        next_call = fixture.record()

        def caption(i, body, *, draft=False):
            return dict(type=client_live.OUTPUT_DRAFT if draft else "session.input_transcript.delta",
                        event_id=f"context-{i}", start_ms=i*10+1, end_ms=i*10+5, delta=body)

        def item(body, *, draft=False):
            return dict(role="draft" if draft else "user", text=body,
                        speech="playback_unconfirmed" if draft else "fragment")

        def context(**options):
            with agent.store() as db:
                changes = db.total_changes
                schema = db.execute("PRAGMA schema_version").fetchone()[0]
                value = memory.context(db, next_call, keys=(), **options)
                self.assertEqual(db.total_changes, changes)
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], schema)
                return value

        bodies = [f'Caption {i}: "Résumé" — 北京。' for i in range(64)]
        expected = [item(body, draft=i%3==0) for i, body in enumerate(bodies)]
        call.remember_captions(session, [caption(0,bodies[0],draft=True)])
        one = context()
        prefix, _, _ = one.partition("\n")
        prefix += "\n"
        self.assertTrue(prefix.startswith("Recent local private call captions."))
        self.assertEqual(one, prefix+agent_store.encode(expected[:1]))
        self.assertEqual(context(budget=len(one.encode())), one)
        self.assertEqual(context(budget=len(one.encode())-1), "")
        for start in range(1,64,16):
            call.remember_captions(session, [caption(i,bodies[i],draft=i%3==0)
                                   for i in range(start,min(64,start+16))])

        serialized = []
        def encode(value):
            result = agent_store.encode(value)
            serialized.append(len(result.encode()))
            return result
        with patch.object(memory, "encode", side_effect=encode):
            dense = context()
        self.assertEqual(dense, prefix+agent_store.encode(expected))
        self.assertEqual(len(serialized), 64)
        self.assertEqual(sum(serialized), len(agent_store.encode(expected).encode())-65)

        # Exact UTF-8 bytes, including JSON quoting, separators and array
        # brackets. Losing even one byte cannot admit the previous item.
        two = prefix+agent_store.encode(expected[-2:])
        self.assertEqual(context(budget=len(two.encode())), two)
        self.assertEqual(context(budget=len(two.encode())-1), prefix+agent_store.encode(expected[-1:]))

        # Skip an indivisible first record, but stop rather than look past
        # it once a newer item fits. Explicit screened text stays excluded.
        long = "Screened local marker " + ("x"*6000)
        call.remember_captions(session, [caption(64,long)])
        self.assertEqual(context(budget=len(two.encode())), two)
        newest = item("Latest independent caption.")
        call.remember_captions(session, [caption(65,newest["text"])])
        with_screen = prefix+agent_store.encode([expected[-1],newest])
        budget = len(with_screen.encode())
        self.assertEqual(context(budget=budget), prefix+agent_store.encode([newest]))
        with agent.store() as db:
            self.assertEqual(memory.context(db, next_call, keys=("Screened local marker",), budget=budget),
                             with_screen)
            self.assertEqual(memory.context(db, call._record, keys=()), "")
            self.assertEqual(memory.context(db, dict(next_call,reference="retired-placement"), keys=()), "")
        call.settle({"seconds":10}, final=True)
        call.end_observer(session,closed=True)
        self.assertEqual(context(budget=budget), prefix+agent_store.encode([newest]))

        # A distinct attended source remains a deliberate choice. No raw
        # meeting caption can enter the actual private-call context.
        meeting = fixture.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"context-bytes-meet"},final=False)
        meeting.remember_captions("context-bytes-meet",[caption(100,"Attended meeting note.")])
        meeting.settle({"seconds":1},final=True)
        self.assertNotIn("Attended meeting note.",context())
        chosen = context(source="Meet")
        label,_,_ = chosen.partition("\n")
        self.assertEqual(chosen,label+"\n"+agent_store.encode([item("Attended meeting note.")]))

    def test_exact_utf8_local_context_bytes(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_exact_utf8_local_context_bytes_postgres(self):
        self.exercise(True)
