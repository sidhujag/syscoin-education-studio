"""Exercise recall on a private fixture database with an offline, deterministic index."""
import json
import struct
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import (org_recall, org_chat, org_knowledge, org_projects,
                    org_semantic, org_store as store)
from tests import historical_workspace_fixture as scripted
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
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=?, review_at=0", self.f.now + 7 * store.DAY)

    def latest(self, actor=ACTOR):
        with store.database(self.f.path) as db:
            return org_recall.latest(db,actor)["items"]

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
