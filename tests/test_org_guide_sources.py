"""Withdrawals follow exact reviewed excerpts without revoking independent tools."""
from unittest import TestCase
from unittest.mock import Mock

from studio import cloud_provider, cloud_tools, cloud_voice, org_guides, org_knowledge, org_lineage, org_skills, org_store as store
from tests import test_org_paired_answers as paired, test_org_review_memory as reviews, test_org_skills as tools
from tests.test_org_runtime import mail


class GuideSources(TestCase):
    def setUp(self):
        self.t=t=reviews.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=t.f
        self.job,self.note=t.result()
        t.turn(t.boss,quality=reviews.q.vote(self.job),
               messages=[mail("auxpow","Prepare a public example. "+reviews.FACT)])

    def share(self,action="share_studio",**fields):
        packet=self.t.turn("auxpow","Share your public reference.",
                           guide=dict(paired.GUIDE,action=action,**fields))
        self.assertIn(reviews.FACT,str(packet["messages"]))
        self.assertNotIn("_reference_sources",packet)

    def lookup(self,actor="rpc",key=1,inputs=None):
        with store.database(self.f.path) as db:
            return cloud_tools.search(db,store.member(db,actor),f"@guides:{key}",None,
                inputs or org_lineage.Inputs(),[],self.f.now).get("guides",[])

    def test_public_example_access_before_and_after_withdrawal(self):
        self.share(example=reviews.FACT)
        inputs=org_lineage.Inputs()
        card,=self.lookup("marketing",inputs=inputs)
        self.assertEqual(card["example"],reviews.FACT)
        self.assertEqual(card["source_note"],0)
        self.assertNotIn("job",card)
        self.assertNotIn("protocol-research",str(card))
        def voice():
            with store.database(self.f.path) as db:
                return cloud_voice._memory(db,store.member(db,"marketing"),"@guides:1",
                                           self.f.now,None,False)
        self.assertIn(reviews.FACT,str(voice()))
        with store.database(self.f.path) as db:
            self.assertTrue(inputs.current(db,self.f.now))
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertNotIn(reviews.FACT,str(voice()))
        self.assertFalse(self.lookup("marketing"))
        self.assertFalse(self.lookup("auxpow"))
        with store.database(self.f.path) as db:
            self.assertFalse(inputs.current(db,self.f.now))

    def test_team_only_title_remains_pinned_across_edits_but_separate_guide_survives(self):
        self.share("share",title=reviews.FACT)
        self.assertFalse(self.lookup("marketing"))
        self.assertEqual(self.lookup()[0]["title"],reviews.FACT)
        def save(**fields):
            with store.database(self.f.path,write=True) as db:
                return org_guides.apply(db,store.member(db,"auxpow"),{},
                                      dict(guide=dict(paired.GUIDE,**fields)),self.f.now)
        self.assertIn("Shared",save(title="Unrelated"))
        self.assertIn("Shared",save(id=1,revision=1,action="replace",summary="Example. "+reviews.FACT))
        self.assertIn(reviews.FACT,self.lookup()[0]["summary"])
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.note,now=self.f.now+1,title="Correction",
                                    body="Red failed verification.",source="New trial")
        self.f.restart()
        self.assertFalse(self.lookup())
        self.assertEqual(self.lookup(key=2)[0]["title"],"Unrelated")
        self.assertIn("held",save(id=1,revision=2,action="replace",example=reviews.FACT))
        self.assertIn("Shared",save(id=1,revision=2,action="replace"))
        self.assertEqual(self.lookup()[0]["revision"],3)
        self.assertFalse(self.lookup("marketing"))

    def test_unseen_part_of_review_cannot_invalidate_independent_guide(self):
        independent=reviews.q.EVIDENCE[2]["quote"]
        self.share(summary=independent)
        self.assertNotIn(independent,str(self.f.sent[-1]))
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertEqual(self.lookup("marketing")[0]["summary"],independent)

    def test_managed_lookup_only_links_copied_answers_and_rechecks_pending_task(self):
        self.share(summary=reviews.FACT)
        inputs=org_lineage.Inputs()
        self.assertTrue(self.lookup("marketing",inputs=inputs))
        def start(db):
            job=self.t.tasks.launch(db,"marketing")
            org_guides.remember(db,job,inputs.guides)
            return job
        with store.database(self.f.path,write=True) as db:
            copied=self.t.tasks.finish(db,start(db),reviews.NOTE)
            clean=self.t.tasks.finish(db,start(db),"Separate evidence.")
            pending=start(db)
            self.assertTrue(copied and clean)
        self.t.withdraw(self.note)
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertIsNone(self.t.tasks.finish(db,pending,reviews.FACT))
            for note,live in ((copied,False),(clean,True)):
                self.assertEqual(db.execute("SELECT withdrawn_at IS NULL FROM org_notes WHERE id=?",
                                            (note,)).fetchone()[0],live)

    def test_worker_followup_copies_current_guide_to_memory_and_another_card(self):
        self.share(summary=reviews.FACT)
        steps=[]
        def lookup(*args,**kwargs):
            self.assertNotIn("_reference_sources",args[2])
            steps.append("continuation" in kwargs)
            if "continuation" not in kwargs:
                self.assertTrue(kwargs["lookup"])
                kwargs["before_send"]()
                return cloud_tools.Search("@guides:1","call_1",[]),reviews.scripted.USAGE
            reply=kwargs["continuation"][1]
            self.assertIn(reviews.FACT,str(reply))
            self.assertNotIn("protocol-research",str(reply))
            self.assertNotIn("_reference_sources",str(reply))
            return self.f.provider(*args,**kwargs)
        self.f.request=Mock(spec=cloud_provider.Provider,side_effect=lookup)
        self.f.request.routed.return_value=self.f.request
        self.t.turn("marketing","Read guide one. Share the example with your team.",
                    guide=dict(paired.GUIDE,example=reviews.FACT))
        self.t.turn("operations","Recall the example from guide one.",memory=reviews.NOTE)
        self.assertEqual(steps,[False,True,False,True])
        self.assertTrue(self.t.active(reviews.NOTE))
        self.assertIn(reviews.FACT,str(self.lookup("marketing",2)))
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertFalse(self.t.active(reviews.NOTE))
        self.assertFalse(self.lookup("marketing",2))

    def test_withdrawal_changes_only_private_skill_label_and_preserves_approval(self):
        proposal=tools.action(**dict(tools.PROPOSE,action="propose_studio",intent=reviews.FACT))
        self.t.turn("auxpow","Propose a calculation.",skill=proposal)
        now=self.f.now
        job=dict(id=88,actor="rpc",title="Source words",brief="Compare two source word counts.")
        with store.database(self.f.path,write=True) as db:
            self.assertIn("passed",tools.apply(db,"protocol",now,id=1,revision=1,action="test",
                                               example=[3,10,7],expected=7))
            for reviewer in ("protocol","engineering","coordinator"):
                org_skills.adopt(db,reviewer,now,1,1,"promote_studio","Independent test passed.")
            self.assertEqual(org_skills.session_tools(db,job,start=now)[0]["intent"],reviews.FACT)
            public=org_skills.discover(db,"marketing","source words",now)
            self.assertTrue(public)
            self.assertNotIn(reviews.FACT,str(public))
            receipt=org_skills.call(db,"rpc",now,1,1,tools.PUBLIC)
            org_skills.call(db,"marketing",now,1,1,tools.PUBLIC)
            self.assertEqual(org_skills.recent(db,"marketing",now)[0]["scope"],"studio")
            refs=org_lineage.Inputs()
            labels=org_guides.discover(db,store.member(db,"rpc"),"@guides:source words",refs,now)
            self.assertIn(reviews.FACT,str(labels["approved_skills"]))
            org_guides.remember(db,job["id"],refs.guides)
            self.assertTrue(org_guides.session_current(db,job,now))
            external=org_lineage.Inputs()
            labels=org_guides.discover(db,store.member(db,"marketing"),"@guides:source words",external,now)
            self.assertNotIn(reviews.FACT,str(labels["approved_skills"]))
            self.assertFalse(external.reference_sources)
        self.t.withdraw(self.note)
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(org_skills.discover(db,"marketing","source words",now),public)
            card,=org_skills.session_tools(db,job)
            self.assertEqual(card["name"],tools.PROPOSE["name"])
            self.assertEqual(card["intent"],public[0]["intent"])
            self.assertFalse(org_guides.session_current(db,job,now))
            self.assertTrue(external.current(db,now))
            self.assertTrue(org_skills.current(db,"rpc",receipt))
            self.assertTrue(org_skills.call(db,"rpc",now,1,1,tools.PUBLIC)["ok"])

    def test_pending_skill_review_rechecks_the_team_description(self):
        proposal=tools.action(**dict(tools.PROPOSE,intent=reviews.FACT))
        self.t.turn("auxpow","Propose a private team calculation.",skill=proposal)
        packet=self.t.turn("protocol","Check the pending skill.",memory=reviews.NOTE,
                           during=lambda:self.t.withdraw(self.note))
        self.assertIn(reviews.FACT,str(packet["skill_review"]))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.t.active(reviews.NOTE))
        pending=self.t.turn("protocol","Check the pending skill again.")["skill_review"]
        self.assertTrue(pending)
        self.assertNotIn(reviews.FACT,str(pending))
