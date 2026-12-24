"""Internal staffing, review and succession on an isolated organization database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_brain_fixture as brain
from studio import org_knowledge as knowledge
from studio import org_store as store
from tests import seeded_roster

NOW = 1_800_000_000






def visible(db, actor):
    who = store.member(db, actor)
    return knowledge.search(db, "", sector=who["sector"], member_id=actor, group_ids=store.ancestors(db, who))


class ManagementTests(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("offline test")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "organization.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path, model_provider="api", catalog={},
                                     models={"worker": "local-a", "analyst": "local-b", "lead": "local-c"})
        seeded_roster.init(self.path, NOW - 30)
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")







    def test_successor_gets_only_current_group_memories_and_no_personal_history(self):
        with store.database(self.path, write=True) as db:
            manager = store.member(db, "protocol")
            store.remember(db,NOW,"protocol","personal",manager,"note","Prior reflection",
                           "Save the client versions with each run.","Earlier reflection")
            store.remember(db, NOW + 1, "owner", "team", manager, "core", "Protocol scope",
                           "Label simulations explicitly.", "Owner review")
            store.remember(db, NOW + 2, "protocol", "team", manager, "lesson", "Current method",
                           "Check both client versions.", "Team review")
            retired = store.remember(db, NOW + 3, "protocol", "team", manager, "lesson", "Old method",
                                     "Discard this approach.", "Team review")
            knowledge.withdraw(db, retired, now=NOW + 4)
            successor = store.retire(db, NOW + 5, manager, "Change team leadership.", True, owner=True)
        seeded_roster.init(self.path, NOW + 10)
        with store.database(self.path) as db:
            new = store.member(db, successor)
            self.assertEqual((new["focus"], new["outlook"], new["turns"], new["last_at"]), ("", "", 0, None))
            self.assertEqual(store.member(db, "auxpow")["parent_id"], successor)
            expected = {"Protocol scope": "owner", "Current method": "protocol"}
            for actor in (successor, "auxpow"):
                notes = [n for n in visible(db, actor) if n["group_id"] == successor]
                self.assertCountEqual((n["title"] for n in notes), expected)
                for note in notes:
                    author = db.execute("SELECT author FROM org_authors WHERE note_id=?", (note["id"],)).fetchone()[0]
                    self.assertEqual(author, expected[note["title"]])
                self.assertFalse(any(n["member_id"] == "protocol" for n in visible(db, actor)))
            self.assertFalse(any(n["group_id"] == successor for n in visible(db, "rpc")))
            personal = knowledge.search(db, "", sector="engineering", member_id="protocol", member_only=True)
            self.assertEqual([n["body"] for n in personal], ["Save the client versions with each run."])
            self.assertFalse(knowledge.search(db, "", sector="engineering", group_ids=["protocol"], only_scope="team"))


    def test_merged_team_keeps_one_editable_note_without_exposing_it_to_siblings(self):
        with store.database(self.path, write=True) as db:
            manager = store.member(db, "protocol")
            branch = store.hire(db, NOW, manager, "manager")
            child = store.hire(db, NOW, store.member(db, branch), "staff")
            note = store.remember(db, NOW, "protocol", "team", manager, "lesson",
                                  "Fixture method", "Original calibration.", "Team review")
            store.remember(db, NOW, "owner", "personal", manager, "core",
                           "Private journal", "Personal observations.", "Diary")
            self.assertIsNone(store.retire(db, NOW + 1, manager, "Merge teams.", False, owner=True))
            new_peer = store.hire(db, NOW + 2, store.member(db, "engineering"), "staff")
        seeded_roster.init(self.path, NOW + 3)
        with store.database(self.path, write=True) as db:
            readers = ("engineering", "auxpow", branch, child)
            outsiders = ("engineering-team", "rpc", new_peer, "marketing", "coordinator")
            for actor in (*readers, *outsiders):
                context, _, _ = brain.prepare(db, store.member(db, actor), {}, NOW + 3)
                self.assertEqual("Original calibration." in str(context["memory"]), actor in readers)
                self.assertNotIn("Personal observations.", str(context["memory"]))
            self.assertEqual([m["id"] for m in knowledge.search(db, "calibration")], [note])
            updated = knowledge.supersede(db, note, title="Fixture method", body="Updated calibration.",
                                           source="Corrected reference", now=NOW + 4)
            for actor in (*readers, *outsiders):
                ids = {m["id"] for m in visible(db, actor)}
                self.assertNotIn(note, ids)
                self.assertEqual(updated in ids, actor in readers)
            self.assertEqual(db.execute("SELECT author FROM org_authors WHERE note_id=?",(updated,)).fetchone()[0],
                             manager["id"])
        with store.database(self.path, write=True) as db:
            knowledge.withdraw(db, updated, now=NOW + 6)
            for actor in readers:
                self.assertNotIn(updated, {m["id"] for m in visible(db, actor)})

    def test_successive_mergers_keep_custody_separate_from_branch_access(self):
        with store.database(self.path, write=True) as db:
            def hire(parent, rank):
                return store.hire(db, NOW, store.member(db, parent), rank)

            def retire(key, replace=False):
                return store.retire(db, NOW + 1, store.member(db, key), "Reorganize.", replace, owner=True)

            middle = hire("protocol", "manager")
            inner = hire(middle, "manager")
            worker = hire(inner, "staff")
            peer = hire(middle, "staff")
            notes = [store.remember(db, NOW, "owner", "team", store.member(db, key), "core",
                                    "Branch guidance", "Review samples.", "Fixture")
                     for key in ("protocol", middle, inner)]
            retire(inner)
            retire("protocol")
            # The middle manager holds the inner group's notes, but cannot
            # pass its private branch's guidance to the other reports.
            retire(middle)
            lead = retire("engineering", True)
            successor = retire(worker, True)
            for actor, expected in ((lead, notes), (successor, notes), (peer, notes[:2]),
                                    ("auxpow", notes[:1]), ("rpc", [])):
                found = {m["id"] for m in visible(db, actor)}
                self.assertEqual(found.intersection(notes), set(expected), actor)

    def test_exit_notices_are_attributed_to_studio_without_inventing_peer_handoffs(self):
        with store.database(self.path, write=True) as db:
            store.retire(db, NOW, store.member(db, "rpc"), "Combine the work.", False, owner=True)
            successor = store.retire(db, NOW + 1, store.member(db, "marketing"), "Change lead.", True, owner=True)
        with store.database(self.path) as db:
            notices = db.execute("SELECT peer_id,member_id FROM org_events WHERE kind='succession' AND unread=1")
            self.assertCountEqual(list(map(tuple,notices)),[("engineering-team","studio"),(successor,"studio")])
            self.assertEqual(db.execute("SELECT count(*) FROM org_members WHERE active=0").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
