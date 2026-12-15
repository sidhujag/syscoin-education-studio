"""Standup approval and revocation in an isolated Studio with no live services."""
from unittest import TestCase

from studio import organization, org_knowledge, org_meet_memory as memory, org_runtime, org_store
from tests import test_org_runtime as scripted


WRONG_AUDIENCE_OR_KIND = (
    dict(scope="shared"), dict(scope="team"), dict(member_id="engineering"),
    dict(kind="core"), dict(kind="note"),
)
UNSAFE = ("See https://example.invalid", "www.example.invalid", "example.invalid/path",
          "user@example.invalid", "abc-defg-hij", "password: example", "Bearer demo",
          "STUDIO_ATTENDEE_KEY=example", '{"token":"sample"}', "Speaker 1: Direct quote.",
          "sk-" + "z"*30, "WEBVTT\n00:10.000 --> 00:13.000\nPrivate",
          '{"timestamp_ms":9,"speaker_name":"Private"}', "x"*1401)


class MeetMemory(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.request = 0

    def owner(self, action, **data):
        self.request += 1
        version = self.f.one("SELECT version FROM org_control")[0]
        return organization.act(self.f.swarm, dict(action=action, version=version,
                                request_id=f"meeting-{self.request}", **data), now=self.f.now)

    def lesson(self, body, **changes):
        fields = dict(scope="personal", member_id="coordinator", kind="lesson",
                      source=memory.SOURCE, title="Private working title", body=body)
        return self.owner("remember", **{**fields, **changes})["note_id"]

    def snapshot(self):
        with org_store.database(self.f.path) as db:
            return memory.snapshot(db)

    def current(self, saved):
        with org_store.database(self.f.path) as db:
            return saved.current(db, self.f.now)

    def test_only_exactly_approved_owner_lessons_survive_restart(self):
        self.assertEqual(memory.SOURCE, "Approved for standup")
        self.f.ask("coordinator", "Private conversation")
        keep = self.lesson("Use the test build only.")
        # Historical records predate the source-specific owner API checks.
        with org_store.database(self.f.path, write=True) as db:
            for index, fields in enumerate(WRONG_AUDIENCE_OR_KIND):
                target = org_store.member(db, fields.get("member_id","coordinator"))
                org_store.remember(db, self.f.now, "owner", fields.get("scope","personal"), target,
                                   fields.get("kind","lesson"), "Private", f"Old {index}", memory.SOURCE)
        self.lesson("Lowercase source", source="approved for standup")
        self.lesson("Longer source", source="Approved for standup later")
        self.lesson("Only the title matches", title=memory.SOURCE, source="Owner")
        self.f.restart()
        saved = self.snapshot()
        self.assertEqual(saved.ids, (keep,))
        self.assertEqual(saved.bodies, ("Use the test build only.",))
        self.assertTrue(self.current(saved))
        with self.assertRaises(AttributeError):
            saved._entries = ()
        self.assertFalse(self.f.rows("SELECT * FROM org_turns"))

    def test_owner_api_rejects_wrong_audience_kind_and_unsafe_body_without_saving(self):
        for fields in WRONG_AUDIENCE_OR_KIND:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.lesson("Example lesson.", **fields)
        for body in UNSAFE:
            with self.subTest(body=body[:30]), self.assertRaises(ValueError):
                self.lesson(body, source="  Approved for standup  ")
        self.assertFalse(self.f.rows("SELECT * FROM org_notes"))
        self.assertFalse(self.f.rows("SELECT * FROM org_receipts"))

    def test_no_implicit_approval_from_missing_or_duplicate_authorship(self):
        absent = self.lesson("Missing author.")
        self.f.update("DELETE FROM org_authors WHERE note_id=?", absent)
        with org_store.database(self.f.path, write=True) as db:
            actor = org_store.member(db, "coordinator")
            other = org_store.remember(db, self.f.now, "coordinator", "personal", actor, "lesson",
                                       "Private working title", "Member note.", memory.SOURCE)
        # Identical content reuses the original note ID and cannot change its author.
        self.assertEqual(self.lesson("Member note."), other)
        saved = self.snapshot()
        self.assertEqual((saved.ids, saved.bodies), ((), ()))
        self.assertTrue(self.current(saved))

    def test_invalid_material_does_not_hide_older_approved_lesson(self):
        key = self.lesson("Check the second result.")
        with org_store.database(self.f.path, write=True) as db:
            # Include legacy rows that bypass the current owner's input validation.
            for body in UNSAFE:
                note = org_knowledge.remember(db, sector="studio", member_id="coordinator",
                    kind="lesson", title="Omit", body=body, source=memory.SOURCE, now=self.f.now)
                db.execute("INSERT INTO org_authors VALUES(?, 'owner')", (note,))
        self.assertEqual(self.snapshot().ids, (key,))

    def test_find_standup_filters_before_limit_and_pins_exact_meet_selection(self):
        older = self.lesson("Small enough to fit.")
        with org_store.database(self.f.path, write=True) as db:
            actor = org_store.member(db, "coordinator")
            for i in range(65):
                newest = org_store.remember(db, self.f.now, "owner", "personal", actor, "lesson",
                                            f"Long {i}", "x"*1000, memory.SOURCE)
            for i in range(65):
                org_store.remember(db, self.f.now, "owner", "personal", actor, "note",
                                   memory.SOURCE, f"{memory.SOURCE} {i}", "Draft")
            org_store.remember(db, self.f.now, "coordinator", "personal", actor, "lesson",
                               "Wrong author", "A member's note.", memory.SOURCE)
            org_store.remember(db, self.f.now, "owner", "personal", actor, "lesson",
                               "Invalid", "https://example.invalid", memory.SOURCE)
        query = dict(scope="personal", member_id="coordinator", q=memory.SOURCE)
        ordinary = organization.read(self.f.swarm, "notes", query)
        self.assertTrue(all(n["kind"]=="note" for n in ordinary["items"]))
        result = organization.read(self.f.swarm, "notes", dict(query, standup="1"))
        self.assertEqual(result["approved_ids"], [newest, older])
        self.assertEqual([n["id"] for n in result["items"][:2]], list(self.snapshot().ids))
        self.assertTrue(result["more"])
        self.assertEqual(len(result["items"]), 60)
        self.assertTrue(all(n["title"].startswith("Long") for n in result["items"][2:]))
        self.owner("withdraw", note_id=newest)
        fresh = organization.read(self.f.swarm, "notes", dict(query, standup="1"))
        self.assertEqual(fresh["approved_ids"], list(self.snapshot().ids))
        self.assertNotIn(newest, [n["id"] for n in fresh["items"]])
        for change in (dict(scope="shared"), dict(member_id="engineering"), dict(q="unrelated")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                organization.read(self.f.swarm, "notes", {**query,"standup":"1",**change})

    def test_newest_five_then_newer_writes_do_not_expand_a_frozen_snapshot(self):
        keys = [self.lesson(f"Lesson {i}") for i in range(7)]
        saved = self.snapshot()
        self.assertEqual(saved.ids, tuple(reversed(keys[-5:])))
        for i in range(5):
            self.lesson(f"Later {i}")
        self.assertTrue(self.current(saved))
        self.assertEqual(saved.bodies, tuple(f"Lesson {i}" for i in range(6, 1, -1)))
        self.assertFalse(set(saved.ids) & set(self.snapshot().ids))

    def test_exact_combined_limit_skips_whole_lessons_without_truncation(self):
        last = self.lesson("Final.")
        self.lesson("Do not cut off the testnet limitation.")
        first = self.lesson("é"*1394)
        saved = self.snapshot()
        self.assertEqual(saved.ids, (first, last))
        self.assertEqual(saved.bodies, ("é"*1394, "Final."))

    def test_revision_during_preparation_invalidates_send_before_charge(self):
        original = self.lesson("Use the first draft.")
        with org_store.database(self.f.path, write=True) as db:
            turn, *_ = org_runtime._reserve(db, org_store.settings(db), "coordinator", self.f.now)
            saved = memory.snapshot(db)
        with org_store.database(self.f.path, write=True) as db:
            revised = org_knowledge.supersede(db, original, title="Corrected",
                body="Use the second draft.", source=memory.SOURCE, now=self.f.now)
        with self.assertRaises(org_runtime.Interrupted):
            org_runtime._sending(self.f.path, turn, self.f.now, inputs=saved)
        self.assertEqual(self.f.one("SELECT charged FROM org_turns WHERE id=?", turn)[0], 0)
        self.assertFalse(self.current(saved))
        self.assertEqual(self.snapshot().ids, (revised,))
        with org_store.database(self.f.path, write=True) as db:
            org_knowledge.supersede(db, revised, title="Private",
                body="Still under review.", source="Owner", now=self.f.now)
        self.assertFalse(self.snapshot().bodies)

    def test_withdrawal_and_attribution_change_invalidate_only_affected_snapshots(self):
        keep = self.lesson("One approved detail.")
        first = self.snapshot()
        revoke = self.lesson("Temporary detail.")
        both = self.snapshot()
        self.owner("withdraw", note_id=revoke)
        self.f.restart()
        self.assertFalse(self.current(both))
        self.assertTrue(self.current(first))
        self.assertEqual(self.snapshot(), first)
        self.f.update("UPDATE org_authors SET author='coordinator' WHERE note_id=?", keep)
        self.assertFalse(self.current(first))
        self.assertFalse(self.snapshot().ids)

    def test_in_place_body_change_is_not_the_approved_snapshot(self):
        key = self.lesson("An approved detail.")
        saved = self.snapshot()
        self.f.update("UPDATE org_notes SET body='A different detail.' WHERE id=?", key)
        self.assertFalse(self.current(saved))
