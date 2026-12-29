"""Current signed skill versions, repairs, independent review and release-specific evidence."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_skill, agent_wasm, org_standing
from studio.agent_release import typed_key
from studio.agent_store import digest
from tests import test_peer_skills
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import HTTPStatusError, evidence, need, recipe, records


class SkillVersions(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self, test_peer_skills.PeerSkills())
        self.tool = f.submit(echo(), "tool")["id"]
        f.approve(self.tool)
        self.original = agent_skill.compose(
            name="Build annotation", purpose="Preserve the selected build label.",
            instructions="Use the first confirmed build label. Copy the selected label.",
            references=[typed_key("peer", self.tool, 1)])
        self.old = self.submit(self.original, "original")
        f.approve(self.old, test_peer_skills.WORKED)

    def submit(self, artifact, op, replaces=None):
        f = self.f
        result = f.a.publish_skill(f.root, artifact, grant=f.ga, operation=op,
                                   source="Build checklist", replaces=replaces)
        self.assertEqual(result["state"], "pending")
        return result["id"]

    def endorse(self, key):
        f = self.f
        self.assertEqual(f.review(f.manager, key, f"check-{key}", test_peer_skills.WORKED)["state"], "checked")
        self.assertEqual(f.review(f.manager, key, f"endorse-{key}")["state"], "checked")
        page = f.head.sync()
        return records(page)[key], page["grant"]

    def adopt(self, key):
        f = self.f
        check = evidence(key, "pass", f"sample-{key}")
        use = evidence(key, "used", f"use-{key}", validation=check["receipt"])
        for item in (check, use):
            f.b.publish(item, grant=f.gb, operation=f"{item['result']}-{key}")

    def test_team_release_remains_inspectable_when_knowledge_withholds_the_text(self):
        from studio import org_library_view as library, org_store, org_team_board
        f = self.f
        revised = dict(self.original, purpose="Pin the version before installation.",
                       instructions="Keep the working build until the next review.")
        entry = self.submit(revised, "pin", self.old)
        key = typed_key("peer", entry, 2)
        with f.w.db() as db:
            pending = library.page(db, f.w.now, item=key)["item"]
            self.assertEqual((pending["state"], pending["citation"]), ("pending", ""))
            self.assertTrue(library.page(db, f.w.now, item=typed_key("peer", self.old, 1))["item"]["citation"])
        f.approve(entry, test_peer_skills.WORKED)
        self.adopt(entry)
        with f.w.db() as db:
            card = org_team_board.release_card(library._scope(db, f.w.now), key)
            self.assertEqual((card["state"], card["reference"]), ("approved", ""))
            row = library.page(db, f.w.now, item=key)["item"]
            self.assertEqual((row["key"], row["skill"], row["state"], row["checks"], row["uses"]),
                             (key, True, "approved", 1, 1))
            self.assertFalse(any(row[k] for k in ("citation", "body", "source", "summary", "evidence")))
            self.assertFalse(library.page(db, f.w.now, search=key)["items"])
            self.assertRaises(org_store.Conflict, library.check_citations, db, f.w.now, key,
                              [dict(key=key, status=row["status"])])
        f.a.withdraw(entry, grant=f.ga, operation="retire")
        with f.w.db() as db:
            self.assertRaises(org_store.Conflict, library.page, db, f.w.now, item=key)

    def test_same_references_new_instructions_need_review_and_start_with_no_evidence(self):
        f = self.f
        self.adopt(self.old)
        revised = dict(self.original, instructions="Use the last confirmed build label. Copy the selected label.")
        self.assertEqual(agent_skill.fingerprint(revised), agent_skill.fingerprint(self.original))
        self.assertNotEqual(digest(revised), digest(self.original))
        self.assertRaises(HTTPStatusError, self.submit, self.original, "copy")
        self.assertRaises(HTTPStatusError, self.submit, dict(self.original, name="Retitled"), "retitle", self.old)
        self.assertRaises(HTTPStatusError, f.b.publish_skill, f.root, revised, grant=f.gb, operation="not-mine",
                          source="Other notes", replaces=self.old)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("References are links")):
            new = self.submit(revised, "wording-only", self.old)
            self.assertNotIn(new, records(f.b.sync()))
            self.assertRaises(HTTPStatusError, f.b.fetch, new, grant=f.gb)
            self.assertRaises(HTTPStatusError, f.review, f.manager, new, "without-examples")
            card, grant = self.endorse(new)
            self.assertEqual(f.head.review_source(card, grant=grant)["artifact"], revised)
            old = f.b.fetch(self.old, grant=f.gb)
            self.assertEqual((old["artifact"], old["record"]["uses"]), (self.original, 1))
            self.assertEqual(f.review(f.head, new, "release")["state"], "active")
        current = f.b.fetch(new, grant=f.gb)
        self.assertEqual(current["artifact"], revised)
        self.assertFalse(current["validation"])
        row = current["record"]
        self.assertEqual((row["replaces"], row["version"], row["checks"], row["uses"]), (self.old, 2, 0, 0))
        self.assertFalse(row["recommended"])
        self.assertEqual(records(f.b.sync())[self.old]["state"], "superseded")
        self.assertRaises(HTTPStatusError, f.b.fetch, self.old, grant=f.gb)
        self.assertRaises(HTTPStatusError, self.submit, self.original, "stale-version", self.old)

    def test_distinct_procedures_can_share_a_reference_without_duplicating_adopters(self):
        f = self.f
        other = self.submit(dict(self.original, instructions="Compare each candidate to the release notes."), "compare")
        f.approve(other, test_peer_skills.WORKED)
        for key in (self.old, other):
            self.assertEqual(f.b.fetch(key, grant=f.gb)["record"]["version"], 1)
            self.adopt(key)
        with f.w.db() as db:
            work = org_standing.view(db, f.w.members[0], f.w.now)["work"]
        self.assertEqual(work["adopters"], 1)

    def test_repair_a_held_release_without_reopening_it_or_skipping_the_reporting_line(self):
        f = self.f
        newer = f.submit(dict(echo(), source=echo()["source"].replace("(module", "(module\n ", 1)),
                         "replace-tool", replaces=self.tool)["id"]
        f.approve(newer)
        self.assertEqual(records(f.b.sync())[self.old]["state"], "held")
        self.assertRaises(HTTPStatusError, f.b.fetch, self.old, grant=f.gb)
        self.assertRaises(HTTPStatusError, self.submit, self.original, "stale-link", self.old)
        repaired = dict(self.original, references=[typed_key("peer", newer, 2)])
        self.assertRaises(HTTPStatusError, f.b.publish_skill, f.root, repaired, grant=f.gb, operation="wrong-author",
                          source="Build checklist", replaces=self.old)
        self.assertRaises(HTTPStatusError, f.submit, repaired, "fork-held", fork=self.old)
        self.assertRaises(HTTPStatusError, f.a.publish, recipe(f.root, replaces=self.old), grant=f.ga,
                          operation="skip-review")
        other = f.a.publish(need(), grant=f.ga, operation="another-task")["id"]
        self.assertRaises(HTTPStatusError, f.submit, repaired, "wrong-task", root=other, replaces=self.old)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("No automatic invocation")):
            new = self.submit(repaired, "repair", self.old)
            self.assertNotIn(new, records(f.b.sync()))
            self.assertRaises(HTTPStatusError, f.b.fetch, new, grant=f.gb)
            self.endorse(new)
            self.assertRaises(HTTPStatusError, f.b.fetch, self.old, grant=f.gb)
            self.assertEqual(records(f.b.sync())[self.old]["state"], "held")
            self.assertEqual(f.review(f.head, new, "release")["state"], "active")
        selected = f.b.fetch(new, grant=f.gb)
        self.assertEqual(selected["artifact"], repaired)
        self.assertEqual((selected["record"]["version"], selected["record"]["replaces"]), (2, self.old))
        self.assertEqual(records(f.b.sync())[self.old]["state"], "superseded")
        self.assertRaises(HTTPStatusError, f.b.fetch, self.old, grant=f.gb)
        stale = dict(repaired, instructions="Use the final label in the release notes.")
        self.assertRaises(HTTPStatusError, self.submit, stale, "stale-repair", self.old)

    def test_a_second_repair_cannot_retire_a_superseded_predecessor(self):
        f = self.f
        f.a.withdraw(self.tool, grant=f.ga, operation="remove-tool")
        self.assertEqual(records(f.a.sync())[self.old]["state"], "held")
        first = self.submit(dict(self.original, references=[]), "manual", self.old)
        next_one = self.submit(dict(self.original, references=[], instructions="Read each label."), "other", self.old)
        card, grant = self.endorse(next_one)
        f.approve(first, test_peer_skills.WORKED)
        self.assertRaises(HTTPStatusError, f.head.review_tool, card, grant=grant, operation="late",
                          decision="approve", reason="Reviewed before the other release.")
        rows = records(f.a.sync())
        self.assertEqual((rows[self.old]["state"], rows[first]["state"], rows[next_one]["state"]),
                         ("superseded", "active", "held"))
        self.assertNotIn(next_one, records(f.b.sync()))
        proposed = dict(self.original, references=[], instructions="Look up the first public label.")
        self.assertRaises(HTTPStatusError, self.submit, proposed, "replace-held-draft", next_one)

    def test_replacement_cannot_retire_an_indirect_reference_even_across_requests(self):
        f = self.f
        other = f.a.publish(need(), grant=f.ga, operation="another-task")["id"]
        link = dict(self.original, references=[typed_key("peer", self.old, 1)])
        for root in (f.root, other):
            with self.subTest(root=root):
                middle = f.a.publish_skill(root, link, grant=f.ga, source="Release notes",
                                           operation=f"link-{root}")["id"]
                f.approve(middle, test_peer_skills.WORKED)
                update = dict(self.original, references=[typed_key("peer", middle, 1)])
                operation = f"replace-{root}"
                self.assertRaises(HTTPStatusError, self.submit, update, operation, self.old)
                self.assertIsNone(f.a.reconcile(operation))
                self.assertEqual(f.b.fetch(self.old, grant=f.gb)["artifact"], self.original)
                self.assertEqual(f.b.fetch(middle, grant=f.gb)["artifact"], link)
