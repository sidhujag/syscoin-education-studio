"""Real signed Studio reads with a deterministic, offline reference index."""
from contextlib import contextmanager
import os
from unittest import TestCase
from unittest.mock import Mock, call, patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_history as history
from studio import cloud_voice, org_knowledge, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_arrival_context as context
from tests.test_org_agent_library import packed,publish


TOPIC = "shoreline"
VECTOR = ("fixture", packed(1,0))


class Semantic(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        f = self.f = setup_fixture(self,context.Context())
        self.p = f.p
        self.bob = f.bob
        self.index = self.p.service.swarm.org_index = Mock()
        self.index.query.return_value = VECTOR
        self.fallback = self.enterContext(patch.object(cloud_voice, "_voice_index", return_value=self.index))
        self.grant = self.bob.catalog()["resources"]["knowledge"]
        with self.p.db() as db:
            def note(body, **scope):
                key = org_knowledge.remember(db, sector="engineering", kind="note", title="Canary",
                    body=body, source="Build log", now=self.p.now, **scope)
                publish(db,VECTOR[0],[(key,[VECTOR[1]])])
                return key
            self.shared = note("The artifact passed.", shared=True)
            note("Private draft.", member_id="coordinator")
            note("Sector draft.")

    def search(self, query=TOPIC, ids=()):
        return self.bob.knowledge(grant=self.grant, purpose="Check the release", query=query, ids=ids)

    def page(self, query=TOPIC, **filters):
        return self.f.call(self.bob, "history", history.selector(query, **filters))

    def check_notes(self, page):
        self.assertEqual([n["id"] for n in page["notes"]], [self.shared])

    def test_legacy_search_encodes_between_read_and_write_and_only_returns_shared_notes(self):
        database = store.database
        events = []

        @contextmanager
        def traced(path, write=False, **options):
            with database(path, write=write, **options) as db:
                if not write:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                events.append("write" if write else "read")
                yield db
            events.append("closed")

        def encode(query):
            events.append(query)
            return VECTOR

        self.index.query.side_effect = encode
        with patch.object(store, "database", traced):
            self.check_notes(self.search())
        self.assertEqual(events, ["read", "closed", TOPIC, "write", "closed"])
        self.fallback.assert_not_called()

    def test_signed_topic_preflight_scopes_current_actor(self):
        from studio import cloud_assembly, org_peer_access, org_roster
        before=self.page()
        self.check_notes(before["library"])
        with self.p.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            actors=[f"semantic-worker-{i:05d}" for i in range(100)]
            db.executemany(org_roster._INSERT,((key,"coordinator" if i==0 else actors[(i-1)//16],
                "studio","manager" if i*16+1<len(actors) else "staff",
                f"Unrelated worker {i}","Reviewer","Global","","",self.p.now)
                for i,key in enumerate(actors)))
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            frontier=db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,identity,public_key,reference,
                invite_hash,expires,submitted,placed,placed_after)
                VALUES(%s,'placed',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                ((self.p.batch,key,f"{i+10000:032x}",
                  Ed25519PrivateKey.from_private_bytes((i+20000).to_bytes(32,"big")).public_key().public_bytes_raw().hex(),
                  f"{i+30000:032x}",f"{i+40000:064x}",
                  self.p.now+3600,self.p.now,self.p.now,frontier) for i,key in enumerate(actors)))
        preflight=cloud_assembly._shared_topic
        def scoped(*args,**kwargs):
            with patch.object(org_peer_access,"_full_roster",wraps=org_peer_access._full_roster) as full, \
                    patch.object(org_peer_access,"_roster_projection",wraps=org_peer_access._roster_projection) as projection:
                topic=preflight(*args,**kwargs)
            full.assert_not_called()
            self.assertTrue(projection.call_args_list)
            for call in projection.call_args_list:
                self.assertFalse(set(actors)&set(call.args[1]))
            return topic
        with patch.object(cloud_assembly,"_shared_topic",side_effect=scoped) as checked:
            self.assertEqual(self.page(),before)
            self.check_notes(self.search())
            self.check_notes(self.page(f"knowledge:{self.shared}")["library"])
        self.assertEqual(checked.call_count,2)
        self.assertEqual(self.index.query.call_args_list,[call(TOPIC)]*3)

    def test_history_and_mail_recheck_only_the_topic_and_retry_keeps_receipt(self):
        self.check_notes(self.page()["library"])
        source = self.f.ask(self.bob, "Which release passed the review?")
        page, reply = self.f.read(self.bob, source, history.selector(TOPIC))
        self.check_notes(page["library"])
        result = self.f.call(self.bob, "deliver", reply)
        self.assertEqual(result["state"], "delivered")
        self.assertEqual(self.f.call(self.bob, "deliver", reply), result)
        self.assertEqual(self.index.query.call_args_list, [call(TOPIC)] * 3)

    def test_no_model_or_failing_index_keeps_lexical_search(self):
        self.p.service.swarm.org_index = None
        self.check_notes(self.page()["library"])
        self.fallback.assert_called_once_with()
        self.index.query.side_effect = RuntimeError("Offline index")
        self.check_notes(self.search("Canary"))
        self.assertEqual(self.search()["notes"], [])
        self.fallback.return_value = None
        self.check_notes(self.page("Canary")["library"])

    def test_exact_recent_filtered_and_sensitive_reads_skip_encoding(self):
        self.check_notes(self.search("", ids=[self.shared]))
        self.assertEqual(self.search(ids=[self.shared])["notes"], [])
        self.page("")
        self.page(direction="sent")
        self.page(person="owner")
        self.page(group="Room")
        self.page(before=12)
        for query in ("@accounts", "@private:map:1", "maker@example.test"):
            self.search(query)
        self.index.query.assert_not_called()

    def test_bad_signature_missing_intent_unplaced_and_stale_serial_never_encode(self):
        alice = self.p.submit("Alice")
        self.assertRaises(ValueError, wire.call, alice, "history", history.selector(TOPIC), self.p.exchange)
        with patch.object(history, "sign_intent"):
            self.assertRaises(ValueError, self.page)
        packet = wire._request(self.bob.agent, "history", history.selector(TOPIC), invitation="")
        self.assertRaises(ValueError, self.p.exchange, dict(packet, signature="0" * 128))
        self.index.query.assert_not_called()
        self.p.exchange(packet)
        self.assertRaises(ValueError, self.p.exchange, packet)
        self.index.query.assert_called_once_with(TOPIC)

    def test_paused_expired_grant_and_knowledge_hold_skip_encoding(self):
        self.p.share(False)
        self.assertRaises(ValueError, self.page)
        self.p.share(True)
        self.assertRaises(ValueError, self.search)
        self.grant = self.bob.catalog()["resources"]["knowledge"]
        event = self.search("")["use"]
        self.f.ada.restrict(event, operation="hold", reason="Correction pending")
        self.assertRaises(ValueError, self.search)
        self.assertEqual(self.page()["library"]["notes"], [])
        self.index.query.assert_not_called()

    def test_departed_member_never_encodes(self):
        # Independent placement, rather than retired hosted context preference,
        # is the capability boundary for performing a shared vector lookup.
        self.f.call(self.bob,"leave",{})
        self.assertRaises(ValueError,self.page)
        self.index.query.assert_not_called()

    def test_non_owner_stale_and_superseded_mail_sources_never_encode(self):
        sent = mail.post(self.f.ada.agent, self.f.b, "Which build?", self.p.exchange,
                         operation="ask", needs_reply=True)["result"]["event"]
        lookup = history.selector(TOPIC)
        peer = self.f.request(self.bob, sent)
        self.assertRaises(ValueError, self.f.read, self.bob, peer, lookup)
        owner = self.f.ask(self.bob)
        self.assertRaises(ValueError, self.f.read, self.bob, dict(owner, source="0" * 64), lookup)
        self.f.owner("message",member_id=self.f.b,supersedes=owner["event"],reply_to=owner["event"],body="Corrected question.")
        self.assertRaises(ValueError, self.f.read, self.bob, owner, lookup)
        self.index.query.assert_not_called()

    def test_access_changed_while_encoding_is_rechecked_before_the_result(self):
        def pause(query):
            self.p.share(False)
            return VECTOR

        self.index.query.side_effect = pause
        self.assertRaises(ValueError, self.page)
        self.index.query.assert_called_once_with(TOPIC)
