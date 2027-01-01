"""Exact signed peer text and optional card source projection on native PostgreSQL."""
from contextlib import contextmanager
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch
from studio import org_arrival_mail as mail, org_peer_access as access, org_roster, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import measure_reads
from tests.test_agent_chat import Channels


@contextmanager
def original_scope():
    """Only the old _incoming fallback; other signed transport paths are unchanged."""
    incoming = mail._incoming
    full = []
    def prior(db, now, actor, actors=(), *, read_only=False):
        result = access.Scope(db, now, actor, read_only=read_only)
        full.append((actor, len(result._members)))
        return result
    def old(*args, **kwargs):
        with patch.object(access.Scope, "current_actors", side_effect=prior):
            yield from incoming(*args, **kwargs)
    with patch.object(mail, "_incoming", side_effect=old):
        yield full


class ExactMailScope(TestCase):
    def fixture(self):
        return setup_fixture(self, Channels())

    def exact(self, client, msg):
        return client.exchange("poll", dict(event=msg["id"], source=msg["source"]))

    def test_signed_peer_exact_reopen_and_reply_scale(self):
        f = self.fixture()
        actor, sender = f.ids["Bob"], f.ids["Ada"]
        for count in (0, 1000):
            with self.subTest(unrelated=count):
                if count:
                    with f.team.db() as db:
                        db.executemany(org_roster._INSERT, ((f"mail-other-{i:05d}", "coordinator", "studio", "staff",
                            f"Other {i:05d}", "Reviewer", "Global", "", "", f.team.now) for i in range(count)))
                        db.execute("ANALYZE org_members,org_arrivals,org_reading")
                with f.team.db() as db:
                    full = access.Scope(db, f.team.now, actor)
                    narrow = access.Scope.current_actors(db, f.team.now, actor)
                    self.assertEqual(narrow.seat(actor), full.seat(actor))
                    self.assertEqual(narrow.seat(actor).parent, full.seat(actor).parent)
                    self.assertEqual(narrow.seat(actor).grant, full.grant)
                    self.assertFalse(hasattr(narrow, "grant"))
                    self.assertLessEqual(len(narrow._members), 3)
                ids = [f.ada.post(actor, "Please check this exact report.", operation=f"scope-{count}-{side}", needs_reply=True)["result"]["event"]
                       for side in ("old", "current")]
                inbox = f.bob.inbox()["result"]["messages"]
                messages = [next(m for m in inbox if m["id"] == key) for key in ids]
                self.assertTrue(all(m["kind"] == "handoff" and m["can_reply"] and not m.get("reply_card") for m in messages))
                start = perf_counter()
                with original_scope() as selected, measure_reads() as before:
                    old = self.exact(f.bob, messages[1])
                elapsed_old = perf_counter() - start
                self.assertEqual(len(selected), 1)
                self.assertEqual(selected[0][0], actor)
                self.assertGreaterEqual(selected[0][1], count + 5)
                start = perf_counter()
                with patch.object(access, "_full_roster", wraps=access._full_roster) as wide, measure_reads() as after:
                    current = self.exact(f.bob, messages[1])
                elapsed_current = perf_counter() - start
                wide.assert_not_called()
                self.assertEqual(old, current)
                self.assertEqual(current["messages"], [messages[1]])
                self.assertEqual(current["contacts"], [])
                # Reopen another actor's exact source is still refused.
                self.assertEqual(f.dan.exchange("poll", dict(event=ids[1], source=messages[1]["source"]))["messages"], [])
                # Two equivalent actual writes, retaining their separate source
                # and receipt IDs. Reproduce only the original scope selection.
                start = perf_counter()
                with original_scope() as reply_scope, measure_reads() as before_reply:
                    first = f.bob.reply(ids[0], "Checked the report.", source=messages[0]["source"])["result"]
                elapsed_reply_old = perf_counter() - start
                self.assertEqual(len(reply_scope), 1)
                start = perf_counter()
                with patch.object(access, "_full_roster", wraps=access._full_roster) as reply_wide, measure_reads() as after_reply:
                    second = f.bob.reply(ids[1], "Checked the report.", source=messages[1]["source"])["result"]
                elapsed_reply_current = perf_counter() - start
                self.assertEqual(first["state"], second["state"])
                self.assertEqual(f.bob.reply(ids[1], "Checked the report.", source=messages[1]["source"])["result"], second)
                with f.team.db() as db:
                    for event, result in zip(ids, (first, second)):
                        self.assertEqual(tuple(db.execute("SELECT member_id,peer_id,reply_to,body,kind FROM org_events WHERE id=%s",
                            (result["event"],)).fetchone()), (actor, sender, event, "Checked the report.", "handoff"))
                        self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",
                            (result["event"],)).fetchone()[0], 1)
                print("EXACT_MAIL_SCOPE_PG", dict(unrelated=count, full_members=selected[0][1],
                    reopen_before=dict(queries=len(before.statements), blocks=before.blocks, traced_s=round(elapsed_old,4)),
                    reopen_after=dict(queries=len(after.statements), blocks=after.blocks, traced_s=round(elapsed_current,4)),
                    reply_before=dict(queries=len(before_reply.statements), blocks=before_reply.blocks, traced_s=round(elapsed_reply_old,4)),
                    reply_after=dict(queries=len(after_reply.statements), blocks=after_reply.blocks, traced_s=round(elapsed_reply_current,4)),
                    reply_remaining_full=reply_wide.call_count), flush=True)
                if count:
                    self.assertLess(after.blocks, before.blocks)
                    self.assertLess(after_reply.blocks, before_reply.blocks)
                for key, msg in zip(ids, messages):
                    self.assertEqual(self.exact(f.bob, msg)["messages"], [])

    def test_signed_exact_card_expands_current_authority_once(self):
        f = self.fixture()
        actor = f.ids["Bob"]
        room = f.ada.chat.create("Current report", operation="exact-scope-room")["group_id"]
        f.join(room, f.ada, f.bob, "exact-scope-join")
        event = f.ada.chat.post(f.ada.chat.get(room), "Check current build.", operation="exact-scope-question", mentions=[actor])["event_id"]
        initial = next(m for m in f.bob.inbox()["result"]["messages"] if m["id"] == event)
        def compare(msg, enabled):
            with original_scope():
                expected = self.exact(f.bob, msg)
            with patch.object(access, "_full_roster", wraps=access._full_roster) as wide:
                actual = self.exact(f.bob, msg)
            self.assertEqual(actual, expected)
            self.assertEqual(actual["messages"], [msg])
            self.assertEqual(bool(msg.get("reply_card")), enabled)
            self.assertEqual(wide.call_count, int(enabled and msg["kind"] == "group"))
        compare(initial, True)
        f.join(room, f.ada, f.cam, "exact-scope-changed")
        changed = next(m for m in f.bob.inbox()["result"]["messages"] if m["id"] == event)
        self.assertNotEqual(initial["source"], changed["source"])
        self.assertNotEqual(initial["reply_card"], changed["reply_card"])
        self.assertEqual(self.exact(f.bob, initial)["messages"], [])
        compare(changed, True)
        with f.team.db() as db:
            dm = store.event(db, f.team.now, "owner", "message", "Question", "Show a private report.", peer=actor, notify=True)
        owner = next(m for m in f.bob.inbox()["result"]["messages"] if m["id"] == dm)
        compare(owner, True)
        f.team.share(False)
        paused = f.bob.inbox()
        paused_owner = next(m for m in paused["result"]["messages"] if m["id"] == dm)
        compare(paused_owner, False)
        paused_group = next(m for m in f.bob.inbox(groups_after=paused["groups_after"])["result"]["messages"] if m["id"] == event)
        compare(paused_group, False)
        self.assertEqual(self.exact(f.bob, changed)["messages"], [])
        f.team.share(True)
        self.assertEqual(self.exact(f.bob, paused_group)["messages"], [])
