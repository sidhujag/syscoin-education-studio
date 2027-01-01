"""One chronological local queue for both explicitly approved Studio sources."""
from contextlib import contextmanager
from itertools import islice
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_chat, agent_messages, agent_observation_turn as attention
from studio import agent_store, org_store, organization
from tests.peer_workspace import peer_workspace


def _separate(db, agent, config, *, combine=True):
    # Original independent source reads: exactly the same current bindings,
    # source predicates, chronological streams and projection.
    for source in attention.sources(config):
        if binding := attention._source_scope(db, agent, source):
            yield source, binding


@contextmanager
def _historical_stream():
    # Freeze the original independent pending-source baseline. Its boolean
    # predicates did not seek the new source expression index.
    shared_source = attention._shared_source
    def predicate(source, *, indexed=False):
        return shared_source(source, indexed=False)
    with patch.object(attention, "_pending_sources", _separate), \
         patch.object(attention, "_shared_source", predicate):
        yield


def _measure(agent):
    ticks = []
    original = agent.store

    @contextmanager
    def counted(*args, **kwargs):
        with original(*args, **kwargs) as db:
            before = db.total_changes
            schema = db.execute("PRAGMA schema_version").fetchone()[0]
            db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
            try:
                yield db
            finally:
                db.set_progress_handler(None, 0)
                assert db.total_changes == before
                assert db.execute("PRAGMA schema_version").fetchone()[0] == schema

    with patch.object(agent, "store", counted):
        return agent.observations(), len(ticks)


class PendingStudio(TestCase):
    def exercise(self):
        with peer_workspace() as team:
            agent, peer = team.agents
            a, b = (agent_chat.Client(member, team.transport) for member in (agent, peer))
            room = a.create("Review channel", operation="pending-room")["group_id"]
            contact = next(c for c in a.contacts()["items"] if c["id"] == b.member)
            invitation = a.invite(a.get(room), contact, operation="pending-invite")
            b.accept(next(c for c in b.invitations()["items"] if c["id"] == invitation["invitation"]),
                     operation="pending-accept")
            card = dict(title="Review check", text="Report the result.", data={}, receiver=a.member,
                        expires=team.now+3600, actions=[dict(id="status", label="Send status",
                            inputSchema=dict(type="object", properties=dict(status=dict(type="string",
                            maxLength=80)), required=["status"], additionalProperties=False))])
            key = a.interactive(a.get(room), card, operation="pending-card")["event_id"]
            b.respond(b.card(key), "status", dict(status="Ready"), operation="pending-response")
            with team.db() as db:
                version = org_store.settings(db)["version"]
            dm = organization.act(team.service.swarm, dict(action="message", version=version,
                request_id="pending-dm", member_id=a.member, body="A current owner observation."),
                now=team.now)["event_id"]
            self.assertEqual(agent_messages.catch_up(agent, team.transport), "caught_up")

            def compare():
                with _historical_stream():
                    expected, old = _measure(agent)
                actual, work = _measure(agent)
                self.assertEqual(agent_store.encode(actual), agent_store.encode(expected))
                return actual, old, work

            info, small, work = compare()
            self.assertLessEqual(work, small+10)
            self.assertEqual({i["source"] for i in info["items"]}, {"studio_chat", "studio_callbacks"})
            with agent.store(write=True) as db:
                scope = agent_messages._scope(db)
                original = json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",
                                                 (dm,)).fetchone()[0])
                callback = json.loads(db.execute("""SELECT payload FROM arrival_observations
                    WHERE json_extract(payload,'$.coordination.type')='card.response'""").fetchone()[0])
                # Genuine local capture writer on valid independently routed
                # source shapes. Vary distinct historical card IDs and times;
                # never requery a remote ID or send a simulated observation.
                prior = []
                for i in range(12000):
                    # A callback's larger event ID must not beat the source
                    # tie rule when the original timestamps agree.
                    at = team.now-10000+(12000-i)//3
                    key = 10000+i
                    if i%3 == 2:
                        payload = dict(callback, id=key, at=at,
                            coordination=dict(callback["coordination"], object=f"card:{40000+i}"))
                    else:
                        payload = dict(original, id=key, at=at, text=f"Prior ordinary report {i}.")
                    if i%11 == 0:
                        payload.pop("at", None)
                    prior.append(payload)
                agent_messages._store_observations(db, scope, prior, replay=True)
                db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,1)",
                           (*scope, 22001, None, team.now))
                db.execute("INSERT INTO arrival_observations(workspace,reference,member,event,payload,observed,pending) VALUES(?,?,?,?,?,?,1)",
                           ("old-workspace", *scope[1:], 22002,
                            agent_store.encode(dict(original, id=22002)), team.now))

            dense, old, work = compare()
            self.assertGreater(dense["pending"], 12000)
            self.assertLess(work*3, old*2)
            with agent.store(write=True) as db:
                db.execute("ANALYZE")
            mature, old, work = compare()
            self.assertEqual(dense, mature)
            self.assertLess(work*3, old*2)

            with agent.store() as db:
                config = dict(observation_sources=["studio_chat", "studio_callbacks"])
                # The attention model receives the same first bounded exact
                # page, including tie order, stamps and individual source IDs.
                with _historical_stream():
                    expected = next(attention._pages(db, agent, config))
                page = next(attention._pages(db, agent, config))
                self.assertEqual(agent_store.encode(page), agent_store.encode(expected))
                items = list(islice(attention._pending_items(db, agent, config), 20))
                self.assertEqual(items, sorted(items, key=attention._chronological))
                self.assertTrue(any(a["source"] == "studio_callbacks" and b["source"] == "studio_chat"
                                    and a["body"]["at"] == b["body"]["at"]
                                    and a["source_id"] > b["source_id"]
                                    for a,b in zip(items,items[1:])))
                for source in ("studio_chat", "studio_callbacks"):
                    only = dict(observation_sources=[source])
                    self.assertTrue(all(i["source"] == source for i in
                                        islice(attention._pending_items(db, agent, only), 20)))
                    self.assertEqual(attention._pending_count(db, agent, only),
                                     next(attention._source_rows(db, agent, scope, source, count_only=True)))

            # Exact consideration is still the only way to retain or remove
            # a local item. Both sources keep their own immutable references.
            first = dense["items"][0]["id"]
            second = dense["items"][1]["id"]
            retained = agent.consume_observations([first], retain=True)
            self.assertEqual(retained, dict(pending=dense["pending"]-1, retained=True))
            discarded = agent.consume_observations([second], retain=False)
            self.assertEqual(discarded, dict(pending=dense["pending"]-2, retained=False))
            opened, = agent.open_observations([first, second])["items"]
            self.assertEqual((opened["id"], opened["pending"]), (first, False))
            after, old, work = compare()
            self.assertEqual(after["pending"], dense["pending"]-2)
            self.assertLess(work*3, old*2)

            # Old retained history cannot drive or revive the pending queue.
            with agent.store(write=True) as db:
                db.execute("UPDATE arrival_observations SET pending=0 WHERE event>=10000 AND event<22000")
            sparse, old, work = compare()
            self.assertEqual(sparse, info)
            self.assertLessEqual(work, old+10)
            with agent.store(write=True) as db:
                db.execute("DROP INDEX arrival_observations_recent")
                db.execute("DROP INDEX arrival_observations_pending")
                db.execute("DROP INDEX arrival_observations_pending_order")
            unindexed, old, work = compare()
            self.assertEqual(unindexed, sparse)
            self.assertLessEqual(work, old+30)
            with agent.store() as db:
                self.assertFalse(db.execute("""SELECT 1 FROM sqlite_master WHERE name IN
                    ('arrival_observations_recent','arrival_observations_pending',
                     'arrival_observations_pending_order')""").fetchone())
            agent.pause()
            self.assertEqual(agent.observations(), dict(items=[], pending=0, more=False))
            team.service.swarm.org_api_request.assert_not_called()

    def test_combined_pending_stream_exact_and_bounded_work(self):
        self.exercise()
