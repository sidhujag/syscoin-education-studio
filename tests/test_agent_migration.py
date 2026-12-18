"""Owner-only profile copy and reversible preference updates against an existing workspace."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import agent_migration, org_knowledge, org_pods, org_store
from studio.agent import Agent


NOW = 1_800_000_000


class Migration(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.workspace, self.person = self.home / "studio.db", self.home / "personal.db"
        org_store.init(self.workspace, NOW)
        with org_store.database(self.workspace, write=True) as db:
            org_pods.configure(db, "engineering", revision=0, voice="ash", recall=3)
            self.own = org_store.remember(db, NOW, "engineering", "personal", org_store.member(db, "engineering"),
                                          "note", "Tests", "I prefer a clean checkout.", "Personal reflection")
            self.others = org_store.remember(db, NOW, "marketing", "personal", org_store.member(db, "marketing"),
                                             "note", "Launch", "Private launch details", "Personal reflection")
            self.team = org_store.remember(db, NOW, "engineering", "team", org_store.member(db, "engineering"),
                                           "note", "Agenda", "Team-only agenda", "Personal reflection")
            self.linked = org_store.remember(db, NOW, "engineering", "personal", org_store.member(db, "engineering"),
                                             "note", "Review", "Linked claim", "Personal reflection")
            org_knowledge.depends_on(db, self.linked, [self.team])
            self.assigned = org_store.remember(db, NOW, "owner", "personal", org_store.member(db, "engineering"),
                                               "note", "Advice", "Private from owner", "Personal reflection")
            org_store.event(db, NOW, "owner", "message", "Owner DM", "Voice transcript",
                            peer="engineering", notify=True)
            db.execute("CREATE TABLE org_private_records (opaque TEXT)")
            db.execute("INSERT INTO org_private_records VALUES('private slot payload')")

    def settings(self):
        with org_store.database(self.workspace) as db:
            return org_pods.settings(db, "engineering")

    def test_preview_and_copy_are_explicit_and_private(self):
        before = self.workspace.read_bytes()
        report = agent_migration.preview(self.workspace, "engineering", notes=[self.own])
        self.assertEqual(before, self.workspace.read_bytes())
        self.assertEqual(report["selected"], [f"personal-note:{self.own}"])
        migrated = Agent.migrate(self.person, self.workspace, "engineering", notes=[self.own])
        self.assertEqual(migrated.name, "Mika Soren")
        self.assertEqual(migrated.preferences(), {"voice": "ash", "recall": 3})
        target = self.home / "archive"
        migrated.export(target)
        archived = target.read_text()
        self.assertIn("I prefer a clean checkout.", archived)
        for private in ("Voice transcript", "Private launch details", "Team-only agenda", "Linked claim",
                        "Private from owner", "private slot payload", "migration", "org_members"):
            self.assertNotIn(private, archived)
        self.assertEqual(self.settings().revision, 1)
        with self.assertRaises(ValueError):
            Agent.restore(self.home / "restored", target).return_preferences(self.workspace)

    def test_copy_verified_personal_reflection_but_not_a_cited_or_lookalike_note(self):
        from tests.test_org_runtime import OrganizationRuntime
        worker = OrganizationRuntime()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        actor = "engineering"
        for subject, cited in (("Practice", False), ("Owner request", True)):
            message = worker.ask(actor, "Please review this private checklist.")
            thought = dict(kind="goal", subject=subject, thought="Practice short openers.",
                           why="They make the lesson clear.", attention="active", confidence="likely",
                           evidence=f"message:{message}" if cited else "", replaces=0)
            self.assertTrue(worker.tick(after=7, memory=thought))
        (own, label), (linked, _) = worker.rows("""SELECT n.id,n.source FROM org_notes n
            JOIN org_perspectives p ON p.note_id=n.id WHERE p.member_id=? ORDER BY n.id""", actor)
        with org_store.database(worker.path, write=True) as db:
            other = org_store.remember(db, worker.now, actor, "personal", org_store.member(db, actor),
                                       "note", "Other", "Unverified origin.", label)
        for denied in (linked, other):
            with self.assertRaises(ValueError):
                agent_migration.preview(worker.path, actor, notes=[denied])
            with self.assertRaises(ValueError):
                Agent.migrate(self.person, worker.path, actor, notes=[own, denied])
            self.assertFalse(self.person.exists())
        worker.restart()
        preview = agent_migration.preview(worker.path, actor, notes=[own])
        self.assertEqual(preview["selected"], [f"personal-note:{own}"])
        self.assertNotIn("Practice", str(preview))
        migrated = Agent.migrate(self.person, worker.path, actor, notes=[own])
        note, = migrated.recall("openers")
        self.assertIn("Practice short openers.", note["text"])
        self.assertNotIn("private checklist", str(migrated.inspect()))

    def test_default_excludes_even_own_notes(self):
        migrated = Agent.migrate(self.person, self.workspace, "engineering")
        self.assertEqual(migrated.inspect()["memories"], [])
        self.assertEqual(migrated.return_preferences(self.workspace, rollback=True)["state"], "unchanged")

    def test_unknown_other_team_linked_and_superseded_notes_are_rejected(self):
        with org_store.database(self.workspace, write=True) as db:
            org_knowledge.withdraw(db, self.own, now=NOW + 1)
        for key in (9999, self.others, self.team, self.linked, self.assigned, self.own):
            with self.subTest(key=key), self.assertRaises(ValueError):
                Agent.migrate(self.person, self.workspace, "engineering", notes=[key])
            self.assertFalse(self.person.exists())

    def test_return_and_rollback_survive_lost_ack_and_restart(self):
        migrated = Agent.migrate(self.person, self.workspace, "engineering")
        migrated.preferences(voice="cedar", recall=6)
        for _ in range(2):
            self.assertEqual(Agent(self.person).return_preferences(self.workspace)["revision"], 2)
        self.assertEqual(self.settings().voice, "cedar")
        for _ in range(2):
            result = Agent(self.person).return_preferences(self.workspace, rollback=True)
            self.assertEqual(result, {"state": "reverted", "revision": 3})
        self.assertEqual((self.settings().voice, self.settings().recall), ("ash", 3))

    def test_no_overwrite_of_newer_hosted_settings_or_wrong_workspace(self):
        migrated = Agent.migrate(self.person, self.workspace, "engineering")
        wrong = self.home / "wrong"
        org_store.init(wrong, NOW)
        with self.assertRaises(ValueError):
            migrated.return_preferences(wrong)
        migrated.preferences(voice="cedar", recall=6)
        migrated.return_preferences(self.workspace)
        with org_store.database(self.workspace, write=True) as db:
            org_pods.configure(db, "engineering", revision=2, voice="shimmer", recall=3)
        with self.assertRaises(ValueError):
            migrated.return_preferences(self.workspace, rollback=True)
        self.assertEqual(self.settings().voice, "shimmer")


    def test_preview_cannot_initialize_a_missing_workspace(self):
        missing = self.home / "wrong.db"
        with self.assertRaises(ValueError):
            agent_migration.preview(missing, "engineering")
        self.assertFalse(missing.exists())
