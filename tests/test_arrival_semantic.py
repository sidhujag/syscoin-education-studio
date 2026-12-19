"""Real signed Studio reads with a deterministic, offline reference index."""
from contextlib import contextmanager
from struct import pack
from unittest import TestCase
from unittest.mock import Mock, call, patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_history as history
from studio import cloud_voice, org_knowledge, org_primary, org_store as store
from tests import test_arrival_context as context


TOPIC = "shoreline"
VECTOR = ("fixture", pack("=ff", 1, 0))


class Semantic(TestCase):
    def setUp(self):
        f = self.f = context.Context()
        self.addCleanup(f.doCleanups)
        f.setUp()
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
                db.execute("INSERT INTO org_vectors VALUES('note',?,'0',?,?)", (key, *VECTOR))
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
        def traced(path, write=False):
            with database(path, write=write) as db:
                if not write:
                    db.execute("PRAGMA query_only=ON")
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

    def test_current_only_member_never_encodes(self):
        with self.p.db() as db:
            db.execute("UPDATE org_control SET enabled=1")
            org_primary.install(db, [], "trial")
            db.execute("""INSERT INTO org_primary_preferences(epoch,actor,context,scope,checks)
                VALUES(?,?,'current','next','[]')""", (store.settings(db)["epoch"], self.f.b))
        self.assertRaises(ValueError, self.page)
        self.index.query.assert_not_called()

    def test_non_owner_stale_and_held_mail_sources_never_encode(self):
        sent = mail.post(self.f.ada.agent, self.f.b, "Which build?", self.p.exchange,
                         operation="ask", needs_reply=True)["result"]["event"]
        lookup = history.selector(TOPIC)
        peer = self.f.request(self.bob, sent)
        self.assertRaises(ValueError, self.f.read, self.bob, peer, lookup)
        owner = self.f.ask(self.bob)
        self.assertRaises(ValueError, self.f.read, self.bob, dict(owner, source="0" * 64), lookup)
        with self.p.db() as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)", (owner["event"], self.p.now + 300))
        self.assertRaises(ValueError, self.f.read, self.bob, owner, lookup)
        self.index.query.assert_not_called()

    def test_busy_member_never_encodes(self):
        with self.p.db() as db:
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,0,?,?,'local','preparing')""", (self.f.b, self.p.now, self.p.now+60))
        self.assertRaises(ValueError, self.page)
        self.index.query.assert_not_called()

    def test_access_changed_while_encoding_is_rechecked_before_the_result(self):
        def pause(query):
            self.p.share(False)
            return VECTOR

        self.index.query.side_effect = pause
        self.assertRaises(ValueError, self.page)
        self.index.query.assert_called_once_with(TOPIC)
