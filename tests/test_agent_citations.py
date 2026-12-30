"""One signed lookup opens only the current record named in a Studio citation."""
import json
from tests.borrowed_fixture import setup_fixture
from tests import historical_hosted_receipts as archived
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import guide_sources, agent_history, org_guides, org_knowledge, org_library_view, org_store
from studio.agent import Agent
from tests import test_agent_mail_context as mail, test_org_agent_library as signed
from tests.independent_fixtures import CARD
from tests.test_peer_records import evidence, need, recipe


class Citations(TestCase):
    def setUp(self):
        library = self.library = signed.Library()
        self.addCleanup(library.doCleanups)
        library.setUp()
        self.f, self.p, self.t = library.f, library.p, library.t
        self.index = self.p.service.swarm.org_index = Mock()
        self.index.query.return_value = None
        self.access = dict(grant=self.f.bob.catalog()["resources"]["knowledge"],
                           purpose="Check the published reference.")

    def copy(self, key):
        with self.p.db() as db:
            card = org_library_view.page(db, self.p.now, item=key)["item"]
        suffix = f"Revision {card['revision']}" if card["revision"] else card["version"]
        return " · ".join(filter(None, (key, card["title"], suffix)))

    def read(self, query, family=None):
        start = len(self.p.sent)
        data = Agent(self.f.bob.agent.path).history(query, transport=self.p.exchange)["studio"]["library"]
        self.assertEqual([r["action"] for r in self.p.sent[start:]], ["history"])
        self.index.query.assert_not_called()
        self.assertFalse(data.pop("truncated"))
        found = {k: rows for k, rows in data.items() if rows}
        if not family:
            self.assertFalse(found)
            return
        self.assertEqual(list(found), [family])
        card, = found[family]
        return card

    def test_copied_method_and_note_evidence_without_task_or_executable(self):
        ref = self.t.post(self.t.ada, recipe(self.t.key))
        note = self.t.post(self.t.ada, dict(recipe(self.t.key), format="note"))
        check = evidence(ref, "pass", "new case")
        self.t.post(self.t.dan, check)
        self.t.post(self.t.dan, evidence(ref, "used", "new input", validation=check["receipt"]))
        key = f"method:{ref}"
        query = self.copy(key)
        card = self.read(query, "contributions")
        self.assertEqual(card, self.read(key, "contributions"))
        self.assertEqual(card, self.read("@guides:" + query, "contributions"))
        self.assertEqual((card["id"], card["source"], card["version"]), (ref, "Build instructions", 1))
        self.assertEqual((card["checks"], card["uses"], card["local_uses"], card["recommended"]), (0, 0, 1, True))
        self.assertNotIn(check["receipt"], str(card))
        self.assertEqual(self.f.bob.guides(query, operation="check", **self.access)["cards"], [card])
        self.assertEqual(self.read(self.copy(f"note:{note}"), "contributions")["format"], "note")
        for wrong in (f"tool:{ref}", f"note:{ref}", f"method:{note}", f"report:{ref}", f"method:{2**63}"):
            self.read(wrong)
        self.t.post(self.t.bob, evidence(ref, "fail", "mismatch"))
        self.assertTrue(self.read(query, "contributions")["contested"])
        self.t.post(self.t.ada, dict(recipe(self.t.key, replaces=ref), body="Revised instructions."))
        self.read(query)

    def test_tool_uses_only_the_tool_grant_and_exposes_no_program(self):
        ref = self.library.tool()
        query = self.copy(f"tool:{ref}")
        info = self.read(query, "tools")
        self.assertTrue(info["fingerprint"])
        self.assertNotIn("artifact", info)
        self.assertNotIn("memory.copy", str(info))
        self.assertFalse(self.f.bob.guides(query, operation="tool", **self.access)["cards"])
        self.assertFalse(self.f.bob.knowledge(query=query, **self.access)["notes"])
        events = self.f.ada.overview()["events"]
        def block(kind):
            event = next(e["id"] for e in events if e["resource"] == kind)
            self.f.ada.restrict(event, reason="Check references.", operation="restrict-" + kind)
        block("knowledge")
        self.assertEqual(self.read(query, "tools"), info)
        block("tools")
        self.read(query)

    def test_knowledge_lookup_cannot_open_private_sources_or_withdrawn_notes(self):
        with self.p.db() as db:
            public = self.library.note(db, "Published")
            private = self.library.note(db, "Restricted", member_id=self.library.actor, shared=False)
            project = self.library.note(db, "Work update", member_id=self.library.actor, shared=False)
        for key in (private, project, 2**63):
            query = f"knowledge:{key} · Compiler"
            self.read(query)
            self.assertFalse(self.f.bob.knowledge(query=query, **self.access)["notes"])
        query = self.copy(f"knowledge:{public}")
        card = self.read(query, "notes")
        self.assertEqual(self.f.bob.knowledge(query=query, **self.access)["notes"], [card])
        self.assertFalse(self.f.bob.knowledge(query=query, ids=[project], **self.access)["notes"])
        self.assertEqual(self.f.bob.knowledge(query=query, ids=[public], **self.access)["notes"], [card])
        self.assertEqual(self.f.bob.guides(query, operation="lookup", **self.access)["cards"], [card])
        with self.p.db() as db:
            org_knowledge.withdraw(db, public, now=self.p.now)
        self.read(query)

    def test_report_recheck_and_private_owner_reply_use_the_current_receipt(self):
        writer = self.f.ada
        access = writer.catalog()
        report = writer.lesson("Release steps", "Rebuild the missing package.", operation="lesson",
                               grant=access["grant"], knowledge=access["resources"]["knowledge"])
        query = self.copy(f"report:{report['id']}")
        card = self.read(query, "lessons")
        self.assertFalse(card["verified"])
        saved = self.f.bob.guides(query, operation="lookup", **self.access)
        self.assertEqual(saved["cards"], [card])
        source = self.f.ask(self.f.bob, "Check the report.\n" + query)
        page, reply = self.f.read(self.f.bob, source, agent_history.selector(query))
        self.assertEqual(page["library"]["lessons"], [card])
        writer.withdraw(report["id"], grant=access["grant"], operation="withdraw")
        self.read(query)
        self.assertEqual(self.f.bob.resource(dict(action="guide_check", reference=saved["reference"])),
                         {"current": False})
        self.assertRaises(ValueError, self.f.call, self.f.bob, "deliver", reply)

    def test_revision_and_starter_pins_do_not_fall_back_to_matching_text(self):
        def change(action, **fields):
            item = dict(CARD, action=action, id=0, revision=0, source_note=0)
            with self.p.db() as db:
                return org_guides.apply(db, org_store.member(db, self.library.ada), {},
                                        {"guide": dict(item, **fields)}, self.p.now)
        self.assertIn("Studio guide", change("share_studio"))
        self.assertIn("team guide", change("share", title="Other example"))
        self.assertIn("Studio guide", change("share_studio", title="Held example", example="confidential"))
        original = self.copy("guide:1:1")
        self.assertEqual(self.read(original, "guides")["revision"], 1)
        self.read("guide:2:1")
        self.read("guide:3:1")
        self.assertIn("v2", change("replace", id=1, revision=1, summary="Use the newer method."))
        self.read(original)
        self.assertFalse(self.f.bob.guides(original, operation="stale", **self.access)["cards"])
        newer = self.copy("guide:1:2")
        self.assertEqual(self.read(newer, "guides")["revision"], 2)
        self.assertIn("Withdrew", change("withdraw", id=1, revision=2))
        self.read(newer)
        with self.p.db() as db:
            starter = org_library_view.page(db, self.p.now, search="Managed agent sessions")["items"][0]
        query = self.copy(starter["key"])
        self.assertEqual(self.read(query, "guides")["title"], starter["title"])
        with patch.object(guide_sources, "OFFICIAL", ()):
            self.read(query)

    def test_topic_guide_lookup_and_exact_citation_use_same_public_projection(self):
        # This is exactly the member-note projection. Public starter cards
        # can legitimately match the topic as the deployment catalog evolves.
        self.enterContext(patch.object(guide_sources, "OFFICIAL", ()))
        with self.p.db() as db:
            author = org_store.member(db, self.library.ada)
            for i in range(8):
                guide = dict(CARD, title=f"Release packaging {i}", id=0, revision=0,
                             source_note=0, action="share_studio",
                             example="Check both builds." if i == 0 else "Keep the report confidential.")
                self.assertIn("Shared Studio", org_guides.apply(db, author, {}, {"guide":guide}, self.p.now))
        card = self.read("guide:1:1", "guides")
        history = Agent(self.f.bob.agent.path).history("Release packaging", transport=self.p.exchange)["studio"]["library"]
        self.assertEqual(history["guides"], [card])
        # All seven excluded cards are newer than the eligible result. The
        # ordinary signed guide lookup must not show them or lose the safe hit.
        page = self.f.bob.guides("Release packaging", operation="topic", **self.access)
        guides = [r for r in page["cards"] if r.get("kind") == "member note"]
        self.assertEqual([r["id"] for r in guides], [1])
        self.assertEqual(guides, [card])
        self.assertNotIn("confidential", json.dumps(page))
        self.assertEqual(self.f.bob.guides("guide:1:1", operation="exact", **self.access)["cards"], guides)
        self.assertFalse(self.f.bob.guides("guide:2:1", operation="hidden", **self.access)["cards"])
        self.assertEqual(self.f.bob.resource(dict(action="guide_check", reference=page["reference"])), {"cards":page["cards"]})
        with self.p.db() as db:
            guide = dict(CARD, title="Release packaging 0", id=1, revision=1, source_note=0,
                         action="replace", example="Keep the report confidential.")
            self.assertIn("v2", org_guides.apply(db, org_store.member(db,self.library.ada), {}, {"guide":guide}, self.p.now))
        self.assertEqual(self.f.bob.resource(dict(action="guide_check", reference=page["reference"])), {"current":False})
        fresh = self.f.bob.guides("Release packaging", operation="fresh", **self.access)
        self.assertFalse([r for r in fresh["cards"] if r.get("kind") == "member note"])

    def test_no_team_only_or_stopped_projection(self):
        private = self.t.post(self.t.ada, need(audience="team"))
        ref = self.t.post(self.t.ada, recipe(private))
        self.read(f"method:{ref}")
        other = self.t.post(self.t.ada, recipe(self.t.key))
        query = self.copy(f"method:{other}")
        self.p.share(False)
        self.assertRaises(org_store.Conflict, self.read, query)


class Worker(TestCase):
    def test_private_worker_reads_the_cited_method_after_restart(self):
        c = setup_fixture(self,mail.Context())
        key = c.task()
        client = mail.Client(c.p.agent, c.p.exchange)
        ref = client.publish(recipe(key), grant=client.sync()["grant"], operation="instructions")["id"]
        citation = f"method:{ref} · Find first error · Revision 1"
        event = c.f.owner(body="Which instructions should I check?\n" + citation)["event_id"]
        answer = "Look at the first missing target line."
        c.model.side_effect = [mail.decision("history", citation), mail.decision("answer", answer)]
        self.assertEqual(c.wake(), "ready")
        self.assertEqual(c.wake(cold=True), "completed")
        self.assertEqual(c.model.call_count, 2)
        page = json.loads(c.model.call_args.args[1])["page"]
        item, = page["library"]["contributions"]
        self.assertEqual((item["id"], item["source"], item["checks"]), (ref, "Build instructions", 0))
        reply, = c.requests("deliver")
        self.assertEqual((reply["event"], reply["body"]), (event, answer))
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(c.model.call_count, 2)
