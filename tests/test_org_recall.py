"""Exercise recall on a private fixture database with an offline, deterministic index."""
import json
import struct
from unittest import TestCase

from studio import (organization, org_brain, org_chat, org_knowledge, org_projects,
                    org_runtime, org_semantic, org_store as store)
from tests import test_org_runtime as scripted
from tests.test_org_readers import answer


ACTOR, PEER = "auxpow", "protocol-research"


class SampleEncoder:
    """Treat two sample terms as synonyms without loading a system model."""
    tag = "local-fixture"

    def encode(self, texts, *, query=False):
        def sample(text):
            related = any(word in text.casefold() for word in ("amethyst", "crystalline"))
            return self.tag, struct.pack("ff", related, not related)
        return [sample(text) for text in texts]


class RecallTests(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=?, review_at=0", self.f.now + 7 * store.DAY)

    def turn(self, prompt, actor=ACTOR, **answer):
        self.f.ask(actor, prompt)
        self.assertTrue(self.f.tick(after=10, **answer))
        self.assertEqual(self.f.sent[-1]["you"]["id"], actor)
        return self.f.sent[-1]

    def latest(self, actor=ACTOR):
        return organization.read(self.f.swarm, "member", {"id": actor}, now=self.f.now)["recall"]["items"]

    def team_lesson(self):
        # A match is needed to bring this lesson back beyond the two most recent.
        with store.database(self.f.path, write=True) as db:
            manager = store.member(db, "protocol")
            key = store.remember(db, self.f.now, "protocol", "team", manager, "lesson",
                                 "Legend", "Amethyst means draft.", "Team review")
            for title in ("Borders", "Spacing"):
                store.remember(db, self.f.now, "protocol", "team", manager, "lesson",
                               title, "Compare two layouts.", "Team review")
        return key

    def test_new_group_question_retrieves_team_lesson_without_replaying_own_or_read_posts(self):
        f = self.f
        key = self.team_lesson()
        with store.database(f.path, write=True) as db:
            group = org_chat.change(db, f.now, dict(action="create_group", title="Examples",
                                    members=[ACTOR, "wallet-dev"]))["group_id"]
            post = dict(group_id=group, revision=1, body="Which amethyst label?")
            org_chat.post(db, f.now, post)
        f.restart()
        f.swarm.org_index = None
        f.update("UPDATE org_minds SET next_at=? WHERE id=?", f.now, ACTOR)
        self.assertTrue(f.tick(messages=[dict(action="group_message", group_id=group,
                                               body="I found an amethyst label.")]))
        self.assertEqual(f.sent[-1]["messages"], [])
        self.assertIn(key, [n["id"] for n in f.sent[-1]["memory"]])
        with store.database(f.path) as db:
            def packet(actor):
                return org_brain.prepare(db, store.member(db, actor), {}, f.now)[0]
            followup = packet(ACTOR)
            self.assertEqual(followup["group_chats"][0]["earlier"][0]["body"], post["body"])
            self.assertEqual(followup["group_chats"][0]["posts"][0]["sender"], ACTOR)
            self.assertNotIn(key, [n["id"] for n in followup["memory"]])
            self.assertNotIn(key, [n["id"] for n in packet("wallet-dev")["memory"]])

    def test_manager_priority_and_revised_assignment_retrieve_by_meaning_after_restart(self):
        f = self.f
        key = self.team_lesson()
        f.update("UPDATE org_control SET goal='Compare crystalline labels.'")
        f.update("UPDATE org_minds SET focus='Measure margins.'")
        with store.database(f.path, write=True) as db:
            actor = store.member(db, "protocol")
            group = org_chat.change(db, f.now, dict(action="create_group", title="Drafts",
                                    members=[PEER, "wallet-dev"]))["group_id"]
            org_chat.post(db, f.now, dict(group_id=group, revision=1, body="Which crystalline marks?"))
            project = org_projects.apply(db, actor, f.now, dict(action="create", id=0, title="Draft",
                                         body="Compare colors.", lead_id=ACTOR, status="active"))
            org_projects.apply(db, actor, f.now, dict(action="update", id=project, title="",
                               body="Compare crystalline colors.", lead_id="", status=""))
        f.restart()
        index = org_semantic.Index(SampleEncoder())
        self.assertGreater(index.update(f.path, limit=250), 0)
        with store.database(f.path) as db:
            for member in ("protocol", ACTOR, PEER):
                ctx = org_brain.prepare(db, store.member(db, member), {}, f.now, index=index)[0]
                self.assertEqual("direction" in ctx, member=="protocol")
                self.assertIn(key, [note["id"] for note in ctx["memory"]], member)

    def test_reflection_uses_committed_project_and_avoids_guessing_between_cards(self):
        f = self.f
        with store.database(f.path, write=True) as db:
            manager = store.member(db, "protocol")
            first, second = [org_projects.apply(db, manager, f.now, dict(action="create", id=0,
                             title=title, body="Check labels.", lead_id=ACTOR, status="active"))
                             for title in ("Layout", "Legend")]
        self.assertTrue(f.tick(memory="Two assignments."))
        self.turn("Review both.", memory="Amethyst is a draft.", project=dict(
            action="update", id=second, title="", body="Checked the legend.", lead_id="", status=""))
        f.restart()
        self.assertEqual([r[0] for r in f.rows("SELECT project FROM org_context ORDER BY turn_id")],
                         [None, second])
        for project in (first, second):
            ctx = self.turn(f"Project #{project}: Check amethyst.")
            lesson = next(n for n in ctx["memory"] if n["body"]=="Amethyst is a draft.")
            self.assertEqual("Same project or conversation" in lesson["why"], project==second)

    def test_dormant_memory_keeps_source_and_regains_detail_on_a_match(self):
        f = self.f
        old = f.now - 40 * store.DAY
        body = "A stamp marks the example. Only the lilac stamp marks a draft."
        with store.database(f.path, write=True) as db:
            actor = store.member(db, ACTOR)
            key = store.remember(db, old, "owner", "personal", actor, "note", "Key", body, "Sample guide")
            core = store.remember(db, old, "owner", "shared", actor, "core", "Legend", body, "Reference")
        first = {row["id"]: row for row in self.turn("Margins")["memory"]}
        self.assertEqual((first[key]["detail"], first[key]["body"]), ("gist", "A stamp marks the example."))
        self.assertEqual(first[core]["body"], body)
        self.assertEqual(f.one("SELECT body FROM org_notes WHERE id=?", key)[0], body)
        f.restart()
        second = {row["id"]: row for row in self.turn("lilac")["memory"]}
        self.assertEqual((second[key]["body"], second[key]["source"]), (body, "Sample guide"))
        trace = {row["id"]: row for row in self.latest()}
        self.assertEqual((trace[key]["detail"], trace[key]["uses"], trace[key]["scope"]), ("full", 2, "personal"))
        self.assertIn("lilac", trace[key]["why"].lower())
        self.turn("lilac", PEER)
        shared, = self.latest(PEER)
        self.assertEqual((shared["id"], shared["uses"], shared["scope"]), (core, 1, "shared"))
        self.assertEqual(self.latest(), list(trace.values()))

    def test_old_private_reflection_survives_crowded_shared_results_and_recall_rolls_back(self):
        f = self.f
        self.turn("Compare margins", memory="The opaline label needs a border.")
        with store.database(f.path, write=True) as db:
            actor = store.member(db, ACTOR)
            for i in range(3):
                store.remember(db, f.now, "owner", "personal", actor, "note", f"Other {i}", "Adjust spacing.", "Desk")
            for i in range(20):
                store.remember(db, f.now, "owner", "shared", actor, "lesson", f"Opaline {i}", "Opaline.", "Desk")
        f.restart()
        ctx = self.turn("opaline")
        private, = [row for row in ctx["memory"] if row["source"] == "Personal reflection"]
        self.assertIn("Same project or conversation", private["why"])
        self.assertEqual(f.one("SELECT author FROM org_authors WHERE note_id=?", private["id"])[0], ACTOR)
        saved = self.latest()
        with self.assertLogs(org_runtime.LOG, "WARNING"):
            self.turn("opaline", memory="Discard this reflection.",
                      messages=[{**scripted.mail("protocol"), "subject": "x" * 126}])
        f.restart()
        self.assertEqual(self.latest(), saved)
        self.assertEqual(f.one("SELECT count(*) FROM org_context")[0], 1)
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body='Discard this reflection.'"))

    def test_persisted_vectors_recover_an_older_outlook_without_sharing_it_as_a_profile(self):
        f = self.f
        original = "The amethyst symbol needs a border."
        trait = dict(action="add", id=0, kind="habit", text="Check the amethyst symbol.",
                     why="The two shapes look similar.", perspective=original)
        self.turn("First", memory="Use the amethyst label.", outlook=trait)
        self.turn("Second", outlook={**trait, "text": "Inspect the date.", "perspective": ""})
        for i in range(21):
            self.turn("Next", memory=f"Margin {i}.", outlook=f"Try sample {i}.")
        self.turn("Next", PEER, memory="Amethyst peer detail.", outlook="Amethyst peer view.")
        self.turn("Next", PEER, outlook="A later peer view.")
        index = org_semantic.Index(SampleEncoder())
        self.assertGreater(index.update(f.path, limit=250), 0)
        f.restart()
        f.swarm.org_index = org_semantic.Index(SampleEncoder())
        ctx = self.turn("crystalline")
        self.assertEqual(ctx["earlier_view"]["perspective"], original)
        related, other = ctx["you"]["traits"]
        self.assertEqual(related["text"], trait["text"])
        self.assertTrue(related["related_to_task"])
        self.assertNotIn("related_to_task", other)
        self.assertIn("Use the amethyst label.", [r["body"] for r in ctx["memory"]])
        self.assertNotIn("Amethyst peer", json.dumps(ctx))
        old, = [r for r in self.latest() if r["kind"] == "outlook"]
        self.assertEqual((old["text"], old["scope"], old["why"]), (original, "personal", "Similar meaning."))
        profiles = organization.read(f.swarm, "people", {"q": "crystalline"}, now=f.now)
        self.assertTrue(profiles["search"]["used"])
        self.assertEqual(profiles["items"], [])

    def test_revisions_and_inflight_withdrawal_remove_old_recall_after_restart(self):
        f = self.f
        self.turn("Look at the legend", memory="Amber indicates a draft.")
        self.turn("amber")
        original, = self.latest()
        with store.database(f.path, write=True) as db:
            revised = org_knowledge.supersede(db, original["id"], now=f.now, title="Legend",
                                              body="Blue indicates a draft.", source="Corrected guide")
        self.assertFalse(self.latest())
        self.turn("blue")
        current, = self.latest()
        self.assertEqual((current["id"], current["uses"]), (revised, 1))
        self.assertEqual(f.one("SELECT author FROM org_authors WHERE note_id=?", revised)[0], ACTOR)

        def withdraw():
            version = f.one("SELECT version FROM org_control")[0]
            organization.act(f.swarm, dict(action="withdraw", note_id=revised, version=version,
                                            request_id="withdraw-fixture-note"), now=f.now)

        self.turn("blue", during=withdraw, memory="A stale copy of blue.")
        f.restart()
        self.assertFalse(self.latest())
        self.assertFalse(f.rows("SELECT * FROM org_recalled WHERE family='note'"))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body='A stale copy of blue.'"))
        self.assertFalse(self.turn("blue")["memory"])

    def test_reader_memory_requires_own_authorship_and_neutral_content(self):
        f = self.f
        actor = "spanish-glossary"
        source = "Personal reflection"
        version = f.one("SELECT version FROM org_control")[0]
        organization.act(f.swarm, dict(action="remember", version=version, member_id=actor, scope="personal",
                         request_id="owner-reflection", kind="note", title="Caption", source=source,
                         body="I prefer indigo labels."), now=f.now)
        with store.database(f.path, write=True) as db:
            who = store.member(db, actor)
            store.remember(db, f.now, actor, "personal", who, "note", "My note", "Compare both labels.", source)
            store.remember(db, f.now, actor, "personal", who, "note", "Earlier", "Promote the marketing campaign.", source)
        f.restart()
        f.ask(actor, "Which indigo label is clearer?")
        with store.database(f.path) as db:
            ctx, _, _ = org_brain.prepare(db, store.member(db, actor), {}, f.now)
        self.assertEqual(ctx["memory"], [{"body": "Compare both labels."}])

    def test_reader_reflection_tracks_one_visible_project_without_guessing_between_two(self):
        f = self.f
        actor = "spanish-glossary"

        def invite(title, goal):
            with store.database(f.path, write=True) as db:
                facilitator = store.member(db, store.member(db, actor)["parent_id"])
                project = dict(action="create", id=0, title=title, body=goal, status="active", lead_id=actor)
                return org_projects.apply(db, facilitator, f.now, project)

        def provider(name, model, ctx, schema, instructions, *, before_send, **kwargs):
            before_send()
            f.sent.append(ctx)
            choice = dict(action="", id=0, title="", body="", status="", lead_id="")
            return answer(memory=f.answer.get("memory", ""), project=choice), scripted.USAGE

        f.request.side_effect = provider
        goal = "Which labels need dates?"
        first = invite("Sample labels", goal)
        self.assertTrue(f.tick(memory="The indigo label needs a date."))
        self.assertEqual(f.sent[-1]["assigned"], [{"id": first, "goal": goal}])
        f.restart()
        self.turn("Which label is indigo?", actor)
        item, = self.latest(actor)
        self.assertIn("Same project or conversation", item["why"])
        invite("Sample colors", "Can both colors be distinguished?")
        self.assertTrue(f.tick(after=10, memory="A darker border could help."))
        self.assertEqual(len(f.sent[-1]["assigned"]), 2)
        self.assertEqual([row[0] for row in f.rows("SELECT project FROM org_context ORDER BY turn_id")],
                         [first, None])
