"""Withdrawals follow exact reviewed excerpts without revoking independent tools."""
from unittest import TestCase
from tests import archived_review_fixture

from studio import cloud_voice, org_guides, org_knowledge, org_lineage, org_skills, org_reference_sources, org_store as store
from tests import test_org_review_memory as reviews, test_org_skills as tools

GUIDE=dict(action="share",id=0,revision=0,source_note=0,title="Samples",summary="Compare two public samples.",
           url="https://docs.example.invalid/samples",example="")


class GuideSources(TestCase):
    def setUp(self):
        self.t=t=archived_review_fixture.ArchivedReview()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=t.f
        self.job,self.note=t.result()
        body="Prepare a public example. "+reviews.FACT
        event=t.handoff(self.job,"auxpow",body)
        self.context=t.message(event,body)

    def share(self,action="share_studio",**fields):
        with store.database(self.f.path,write=True) as db:
            reply=org_guides.apply(db,store.member(db,"auxpow"),self.context,
                                   dict(guide=dict(GUIDE,action=action,**fields)),self.f.now)
            self.assertIn("Shared",reply)

    def skill(self,action):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            context=dict(self.context)
            org_skills.offer(db,who,context,{"properties":{}},self.f.now)
            reply=org_skills.apply(db,who,context,dict(skill=action),self.f.now)
            self.assertIn("awaits",reply)

    def lookup(self,actor="rpc",key=1,inputs=None):
        with store.database(self.f.path) as db:
            return org_guides.discover(db,store.member(db,actor),f"@guides:{key}",
                inputs or org_lineage.Inputs(),self.f.now).get("guides",[])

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
                return cloud_voice._shared_search(db,store.member(db,"marketing"),"@guides:1",
                                                  self.f.now,None)
        self.assertNotIn(reviews.FACT,str(voice()))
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
                                      dict(guide=dict(GUIDE,**fields)),self.f.now)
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
        self.assertNotIn(independent,str(self.context))
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertEqual(self.lookup("marketing")[0]["summary"],independent)

    def test_managed_lookup_only_links_copied_answers_and_rechecks_pending_task(self):
        self.share(summary=reviews.FACT)
        inputs=org_lineage.Inputs()
        self.assertTrue(self.lookup("marketing",inputs=inputs))
        # Explicit archived lookup pins and current copied-source dependency,
        # not the retired hosted stage/finish writer.
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"marketing")
            copied=store.remember(db,self.f.now,"marketing","personal",who,"note","Copied example",
                                  reviews.NOTE,"Exact observed guide")
            clean=store.remember(db,self.f.now,"marketing","personal",who,"note","Separate evidence",
                                 "Separate evidence.","Independent note")
            for note,body in ((copied,reviews.NOTE),(clean,"Separate evidence.")):
                org_knowledge.depends_on(db,note,org_reference_sources.dependencies(db,inputs,body))
            org_guides.remember(db,self.job,inputs.guides)
            pending=dict(id=self.job,actor="marketing")
            self.assertTrue(org_guides.session_current(db,pending,self.f.now))
        self.t.withdraw(self.note)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertFalse(org_guides.session_current(db,pending,self.f.now))
            for note,live in ((copied,False),(clean,True)):
                self.assertEqual(db.execute("SELECT withdrawn_at IS NULL FROM org_notes WHERE id=%s",
                                            (note,)).fetchone()[0],live)

    def test_current_guide_only_links_the_observed_excerpt_to_another_card(self):
        self.share(summary=reviews.FACT)
        inputs=org_lineage.Inputs()
        self.assertTrue(self.lookup("marketing",inputs=inputs))
        with store.database(self.f.path,write=True) as db:
            context=dict(_reference_sources=org_reference_sources.relay(inputs))
            who=store.member(db,"marketing")
            self.assertIn("Shared",org_guides.apply(db,who,context,
                          dict(guide=dict(GUIDE,action="share",example=reviews.FACT)),self.f.now))
            note=store.remember(db,self.f.now,who["id"],"personal",who,"note","Example",
                                reviews.NOTE,"Guide")
            org_knowledge.depends_on(db,note,org_reference_sources.dependencies(db,inputs,reviews.NOTE))
        self.assertTrue(self.t.active(reviews.NOTE))
        self.assertIn(reviews.FACT,str(self.lookup("marketing",2)))
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertFalse(self.t.active(reviews.NOTE))
        self.assertFalse(self.lookup("marketing",2))

    def test_withdrawal_changes_only_private_skill_label_and_preserves_approval(self):
        proposal=tools.action(**dict(tools.PROPOSE,action="propose_studio",intent=reviews.FACT))
        self.skill(proposal)
        now=self.f.now
        job=dict(id=88,actor="rpc",title="Lookup speedup",brief="Compare two lookup speedups.")
        with store.database(self.f.path,write=True) as db:
            self.assertIn("passed",tools.apply(db,"protocol",now,id=1,revision=1,action="test",
                                               example=[3,10,7],expected=7))
            for reviewer in ("protocol","engineering","coordinator"):
                org_skills.adopt(db,reviewer,now,1,1,"promote_studio","Independent test passed.")
            self.assertEqual(org_skills.session_tools(db,job,start=now)[0]["intent"],reviews.FACT)
            public=org_skills.discover(db,"marketing","lookup speedup",now)
            self.assertTrue(public)
            self.assertNotIn(reviews.FACT,str(public))
            receipt=org_skills.call(db,"rpc",now,1,1,tools.lookup_refs(db,"rpc"))
            org_skills.call(db,"marketing",now,1,1,tools.lookup_refs(db,"marketing"))
            self.assertEqual(org_skills.recent(db,"marketing",now)[0]["scope"],"studio")
            refs=org_lineage.Inputs()
            labels=org_guides.discover(db,store.member(db,"rpc"),"@guides:lookup speedup",refs,now)
            self.assertIn(reviews.FACT,str(labels["approved_skills"]))
            org_guides.remember(db,job["id"],refs.guides)
            self.assertTrue(org_guides.session_current(db,job,now))
            external=org_lineage.Inputs()
            labels=org_guides.discover(db,store.member(db,"marketing"),"@guides:lookup speedup",external,now)
            self.assertNotIn(reviews.FACT,str(labels["approved_skills"]))
            self.assertFalse(external.reference_sources)
        self.t.withdraw(self.note)
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(org_skills.discover(db,"marketing","lookup speedup",now),public)
            card,=org_skills.session_tools(db,job)
            self.assertEqual(card["name"],tools.PROPOSE["name"])
            self.assertEqual(card["intent"],public[0]["intent"])
            self.assertFalse(org_guides.session_current(db,job,now))
            self.assertTrue(external.current(db,now))
            self.assertTrue(org_skills.current(db,"rpc",receipt))
            self.assertTrue(org_skills.call(db,"rpc",now,1,1,tools.lookup_refs(db,"rpc"))["ok"])

    def test_pending_skill_review_rechecks_the_team_description(self):
        proposal=tools.action(**dict(tools.PROPOSE,intent=reviews.FACT))
        self.skill(proposal)
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"protocol")
            context={}
            org_skills.offer(db,who,context,{"properties":{}},self.f.now)
            self.assertIn(reviews.FACT,str(context["skill_review"]))
            self.assertTrue(org_skills.offer_current(db,self.f.now,who["id"],context))
        self.t.withdraw(self.note)
        with store.database(self.f.path,write=True) as db:
            self.assertFalse(org_skills.offer_current(db,self.f.now,who["id"],context))
            current={}
            org_skills.offer(db,who,current,{"properties":{}},self.f.now)
            self.assertTrue(current["skill_review"])
            self.assertNotIn(reviews.FACT,str(current["skill_review"]))
