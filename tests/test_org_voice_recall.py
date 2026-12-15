"""Read-only Standup recall from synthetic owner questions and team-room records."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_huddle as room, org_store as store, org_voice_recall as voice


NOW = 1_800_000_000


class VoiceRecall(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen",
                       "studio.codex_runner.request"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        path = Path(self.enterContext(TemporaryDirectory())) / "team.db"
        store.init(path, NOW-100)
        self.db = self.enterContext(store.database(path, write=True))
        self.key = self.change("open_huddle")["huddle_id"]

    def change(self, action, member=None, **fields):
        return room.change(self.db, NOW, dict(action=action, huddle_id=getattr(self, "key", None), **fields), member)

    def invite(self, member="engineering", mode="voice"):
        self.change("invite_huddle", member, mode=mode)

    def private(self, actor="engineering", body="Standup topic", answer="My reply",
                status="answered", at=NOW-10):
        return self.db.execute("""INSERT INTO org_questions(member_id, at, question, answer, status, ended_at)
            VALUES(?,?,?,?,?,?)""",(actor, at, body, answer, status, at+1)).lastrowid

    def ask(self, member="engineering", body="Room topic", **kwargs):
        actor = store.member(self.db, member)
        data = dict(huddle_id=self.key, body=body, request_id=str(self.db.total_changes), **kwargs)
        return room.ask(self.db, data, actor, "codex", NOW)["item_id"]

    def answer(self, item, member="engineering", body="Room reply"):
        self.db.execute("UPDATE org_questions SET status='answered',answer=?,ended_at=? WHERE id=?",
                        (body, NOW, item))
        if body:
            room.link(self.db, self.key, item, member, NOW)

    def read(self, member="engineering"):
        before = self.db.total_changes
        items = voice.rows(self.db, member, NOW)
        self.assertLessEqual(len(items), 64)
        self.assertTrue(voice.current(self.db, member, items, NOW))
        self.assertEqual(before, self.db.total_changes)
        return items

    def test_private_identity_and_current_answer_only(self):
        key = self.private()
        self.private("coordinator", "Other conversation")
        self.private(status="cancelled")
        self.private(status="pending")
        self.private(at=NOW)
        self.private(at=NOW+10)
        items = self.read()
        self.assertEqual(items, [
            dict(id=key, via="private Standup", at=NOW-9, sender="you", text="My reply"),
            dict(id=key, via="private Standup", at=NOW-10, sender="owner", text="Standup topic")])
        self.assertFalse(voice.current(self.db, "coordinator", items, NOW))
        self.db.execute("UPDATE org_questions SET answer='Correction' WHERE id=?", (key,))
        self.assertFalse(voice.current(self.db, "engineering", items, NOW))

    def test_invited_during_answer_cannot_see_parent_or_reply(self):
        self.invite()
        item = self.ask()
        self.invite("marketing")
        self.answer(item)
        self.assertEqual(self.read("marketing"), [])
        self.assertEqual([i["sender"] for i in self.read()], ["you", "owner"])
        self.change("post_huddle", body="After joining")
        self.assertEqual([i["text"] for i in self.read("marketing")], ["After joining"])

    def test_room_closure_preserves_participation_but_reinviting_resets_it(self):
        self.invite()
        self.invite("marketing")
        self.answer(self.ask())
        old = self.read("marketing")
        self.assertEqual([i["sender"] for i in old], ["engineering", "owner"])
        self.assertTrue(all(i["room_id"]==self.key and i["via"]=="team room" for i in old))
        self.invite("marketing", "chat")
        self.assertEqual(old, self.read("marketing"))
        self.change("remove_huddle", "marketing")
        self.assertFalse(voice.current(self.db, "marketing", old, NOW))
        self.change("post_huddle", body="Out of room")
        self.invite("marketing")
        self.assertEqual(self.read("marketing"), [])
        self.change("post_huddle", body="New invitation")
        self.change("close_huddle")
        self.key = self.change("open_huddle")["huddle_id"]
        self.invite()
        self.change("post_huddle", body="Other team")
        self.assertEqual([i["text"] for i in self.read("marketing")], ["New invitation"])
        self.assertEqual([i["text"] for i in self.read()],
                         ["Other team", "New invitation", "Out of room", "Room reply", "Room topic"])

    def test_open_floor_pass_does_not_duplicate_post_or_create_speech(self):
        self.invite()
        self.invite("marketing")
        post = self.change("post_huddle", body="Design feedback")["message_id"]
        self.answer(self.ask(body="Design feedback", floor_id=post))
        self.answer(self.ask("marketing", "Design feedback", floor_id=post), "marketing", "")
        self.assertEqual([i["text"] for i in self.read("marketing")], ["Room reply", "Design feedback"])

    def test_source_links_withhold_both_sides_and_recheck_after_preparation(self):
        self.invite()
        private = self.private()
        post = self.change("post_huddle", body="Independent post")["message_id"]
        self.assertEqual(post, private)  # Independent ID spaces.
        asked = self.ask()
        self.answer(asked)
        old = self.read()
        self.assertEqual(len(old),5)
        self.db.execute("CREATE TABLE org_brief_links(family, ref, project_id)")
        self.db.executemany("INSERT INTO org_brief_links VALUES('question',?,17)", [(private,), (asked,)])
        self.assertEqual([i["text"] for i in self.read()], ["Independent post"])
        self.assertFalse(voice.current(self.db, "engineering", old, NOW))

    def test_current_rechecks_selected_ids_even_after_window_moves(self):
        self.invite()
        self.private()
        self.change("post_huddle", body="Old message")
        old = self.read()
        for n in range(90):
            self.change("post_huddle", body=f"Message {n}")
        recent = self.read()
        self.assertEqual(len(recent), 64)
        self.assertEqual(recent[0]["text"], "Message 89")
        self.assertTrue(voice.current(self.db, "engineering", old, NOW))
        self.db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering'", (NOW,))
        self.assertFalse(voice.current(self.db, "engineering", old, NOW))
        self.assertEqual(self.read(), [])

    def test_simulated_reader_keeps_neutral_material_only(self):
        actor = "spanish-glossary"
        self.private(actor, "A private staffing decision")
        self.private(actor, "How does this look?", "A marketing campaign.")
        self.invite(actor)
        self.change("post_huddle", body="Campaign objectives")
        self.change("post_huddle", body="The accent is missing.")
        self.assertEqual([i["text"] for i in self.read(actor)], ["The accent is missing."])
