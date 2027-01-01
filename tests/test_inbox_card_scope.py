"""Exact current signed card offers from a single inbox read snapshot."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_arrival_mail as mail, org_peer_access as access, org_store as store
from tests import test_agent_chat as chat


class InboxCardScope(TestCase):
    def _scenario(self):
        f = chat.Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        actor = f.ids["Bob"]
        rooms, events = [], []
        for i in range(4):
            room = f.ada.chat.create(f"Current report {i}", operation=f"room-{i}")["group_id"]
            f.join(room, f.ada, f.bob, f"join-{i}")
            event = f.ada.chat.post(f.ada.chat.get(room), f"Check current build {i}.",
                operation=f"question-{i}", mentions=[actor])["event_id"]
            rooms.append(room)
            events.append(event)

        def read(cursor=None):
            result = f.bob.inbox(groups_after=cursor)
            return result["result"], result["groups_after"]

        # Compare every field, including each opaque source, grant-bound card
        # offer and order, to a read that independently checks each audience.
        audience = mail._card_audience
        def independent(db, now, applicant, room, **kwargs):
            return audience(db, now, applicant, room)

        def snapshot(cursor=None, *, full_scopes=1):
            with patch.object(mail, "_card_audience", independent):
                expected = read(cursor)
            with patch.object(access, "Scope", wraps=access.Scope) as scopes:
                actual = read(cursor)
            self.assertEqual(actual, expected)
            work = [call for call in scopes.call_args_list if call.args[2] == actor
                    and not call.kwargs.get("owner") and not call.kwargs.get("read_only")]
            self.assertEqual(len(work), full_scopes)
            return actual

        initial, _ = snapshot()
        self.assertEqual([m["id"] for m in initial["messages"]], events)
        self.assertTrue(all(m.get("reply_card") for m in initial["messages"]))
        prior = initial["messages"][0]
        with f.team.db() as db:
            dm = store.event(db, f.team.now, "owner", "message", "Question",
                             "Show a private report.", peer=actor, notify=True)
        # Only channel offers need one full current roster, even across rooms.
        # The owner DM already has its exact receiving seat.
        private, cursor = snapshot(full_scopes=0)
        self.assertEqual([m["id"] for m in private["messages"]], [dm])
        self.assertIn("reply_card", private["messages"][0])
        self.assertTrue(cursor)
        groups, _ = snapshot(cursor)
        self.assertEqual(groups["messages"], initial["messages"])
        self.assertEqual(groups["contacts"], [])

        # A fresh room membership and shared-work generation invalidate just
        # the appropriate previous offers, not the original question IDs.
        f.join(rooms[0], f.ada, f.cam, "changed-audience")
        changed, _ = snapshot(cursor)
        current = changed["messages"][0]
        self.assertEqual(current["id"], prior["id"])
        self.assertNotEqual(current["source"], prior["source"])
        self.assertNotEqual(current["reply_card"], prior["reply_card"])
        self.assertEqual(changed["messages"][1:], groups["messages"][1:])
        card = dict(title="Current report", text="A synthetic result.", data={"ready": True})
        def send(msg, pin):
            return f.bob.reply(msg["id"], source=msg["source"], attachment=card, reply_card=pin)["result"]
        self.assertRaises(ValueError, send, current, prior["reply_card"])
        f.team.share(False)
        paused, paused_cursor = snapshot(full_scopes=0)
        paused_groups, _ = snapshot(paused_cursor, full_scopes=0)
        self.assertEqual([m["id"] for m in paused_groups["messages"]], events)
        self.assertTrue(all("reply_card" not in m for m in paused["messages"] + paused_groups["messages"]))
        self.assertRaises(ValueError, send, current, current["reply_card"])
        f.team.share(True)
        resumed, cursor = snapshot(full_scopes=0)
        restored, = resumed["messages"]
        self.assertEqual(restored["id"], dm)
        self.assertNotEqual(restored["reply_card"], private["messages"][0]["reply_card"])
        reopened, _ = snapshot(cursor)
        fresh = reopened["messages"][0]
        self.assertEqual(fresh["id"], current["id"])
        self.assertNotEqual(fresh["source"], current["source"])
        self.assertNotEqual(fresh["reply_card"], current["reply_card"])
        self.assertRaises(ValueError, send, fresh, current["reply_card"])
        result = send(fresh, fresh["reply_card"])
        self.assertEqual(send(fresh, fresh["reply_card"]), result)
        self.assertEqual(result["observation"]["card_content"], card)
        self.assertEqual(f.ada.chat.card(result["event"])["data"], card["data"])
        self.assertRaises(ValueError, f.dan.chat.card, result["event"])
        with f.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_mail WHERE event=%s",
                                       (result["event"],)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_cards WHERE event=%s",
                                       (result["event"],)).fetchone()[0], 1)
            self.assertFalse(db.table_exists("org_turns"))

    def test_signed_inbox_current_scope_and_exact_card_receipt(self):
        self._scenario()

    def test_reject_foreign_read_only_and_wrong_transaction_scope(self):
        f = chat.Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        actor, now = f.ids["Bob"], f.team.now
        with f.team.db() as db:
            applicant = db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'", (actor,)).fetchone()
            scope = access.Scope(db, now, actor)
            expected = mail._card_audience(db, now, applicant, None)
            self.assertTrue(expected)
            self.assertEqual(mail._card_audience(db, now, applicant, None, scope=scope), expected)
            for invalid in (access.Scope(db, now, f.ids["Ada"]), access.Scope(db, now, "owner", owner=True),
                            access.Scope(db, now, actor, read_only=True), access.Scope(db, now-1, actor)):
                self.assertIsNone(mail._card_audience(db, now, applicant, None, scope=invalid))
        with f.team.db() as db:
            self.assertIsNone(mail._card_audience(db, now, applicant, None, scope=scope))
