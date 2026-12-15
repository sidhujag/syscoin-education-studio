"""Private role guidance with scripted members and a disposable, offline PR."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_adoption, org_direction, org_store
from tests import test_org_coding as coding, test_org_direction as direction


class WorkScope(TestCase):
    def setUp(self):
        self.team = direction.Direction()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()
        self.addCleanup(self.team.f.request.assert_not_called)

    def test_managers_and_staff_keep_routine_changes_small_and_sensitive_work_private(self):
        for room in (False, True):
            for actor in ("coordinator","engineering","protocol","operations","developers",
                          "app-ideas","marketing","visual","community","community-africa"):
                with self.subTest(actor=actor, room=room):
                    context = self.team.prompt(actor,room=room)
                    scope = " ".join(context["work_scope"])
                    for term in ("routine Syscoin Core PRs","small non-consensus fixes in Engineering",
                                 "without a Marketing handoff or extra project","post-quantum",
                                 "Engineering or DevOps","only if published guidance needs to change",
                                 "security fixes confidential","coordinated disclosure after the upgrade",
                                 "approved public releases, adoption and design discussions"):
                        self.assertIn(term,scope)
        self.assertFalse(self.team.f.rows("SELECT 1 FROM org_projects"))
        self.assertFalse(self.team.f.rows("SELECT 1 FROM org_coding"))

    def test_topic_choice_and_sourced_feedback_reach_regional_and_creative_roles(self):
        for actor in ("coordinator","community","community-africa","marketing","design","visual"):
            with self.subTest(actor=actor):
                context = self.team.prompt(actor)
                field = "channel_work" if actor=="visual" else "markets"
                guide = " ".join(context[field]["outreach"])
                self.assertIn("choose their own topics",guide)
                self.assertIn("real feedback, including criticism",guide)
                self.assertIn("source, time window and relevant denominator",guide)
                self.assertIn("missing counts unknown",guide)
                self.assertIn("Never present simulations as real feedback",guide)
        self.assertNotIn("channel_work", self.team.prompt("operations"))

    def test_reader_never_receives_the_brief_even_when_forwarded(self):
        actor = "africa-workshops"
        for text in org_direction.WORK_SCOPE:
            self.team.f.ask(actor,text)
        question = "Which sentence is hard to follow?"
        self.team.f.ask(actor,question)
        for room in (False, True):
            context = self.team.prompt(actor,room=room)
            self.assertTrue(context["simulation"])
            self.assertNotIn("work_scope",context)
            self.assertNotIn("markets",context)
            for text in (*org_direction.WORK_SCOPE,*org_direction.OUTREACH):
                self.assertNotIn(text,str(context))
            if not room:
                self.assertIn(question,str(context["messages"]))


class PullRequestGuidance(TestCase):
    def test_core_receipt_remains_evidence_without_creating_a_marketing_brief(self):
        self.enterContext(patch.object(coding,"REPO","syscoin/syscoin"))
        r = coding.Assignments()
        self.addCleanup(r.doCleanups)
        r.setUp()
        r.send(**dict(r.request,submit_pr=True))
        r.tick()
        r.review("accept")
        with org_store.database(r.path) as db:
            plan = org_adoption.snapshot(db,r.clock)
            self.assertIn("1 accepted locally",str(plan["evidence"]))
            self.assertIn("before proposing any docs or website work",plan["next_action"])
            self.assertIn("confirmed release",plan["measure"])
            self.assertFalse(db.execute("SELECT 1 FROM org_briefs_workflow").fetchone())
        self.assertFalse(r.card()["coding"]["marketing_requested"])
        r.submit.assert_called_once()
