"""Historical reference-card projection and exact source checks; no hosted dispatch."""
from tests import historical_session_fixture as historical_sessions
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_capacity, guide_sources, org_guides, org_knowledge, org_lineage
from studio import org_sessions, org_store as store
from tests import historical_workspace_fixture as historical, test_org_skills

URL="https://docs.example.invalid/reference/example#parameters"
CARD=dict(title="Word counts",summary="Check the example with the documented arguments.",url=URL,
          example="client.example.create(mode='demo')")
OFFICIAL=dict(CARD,version="2.1",checked="2026-01-02")
PUBLISHED=guide_sources.OFFICIAL


class Guides(TestCase):
    def setUp(self):
        f=self.f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))

    def action(self,db,actor="auxpow",**changes):
        data=dict(CARD,action="share",id=0,revision=0,source_note=0)
        data.update(changes)
        return org_guides.apply(db,store.member(db,actor),{},{"guide":data},self.f.now)

    def search(self,db,query="@guides",actor="rpc",inputs=None):
        return dict(matches=[], **org_guides.discover(db,store.member(db,actor),query,inputs or org_lineage.Inputs(),self.f.now))

    def test_current_card_alongside_tools_without_promotion_or_extra_work(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            test_org_skills.approved(db)
        f.ask("auxpow","Please contribute this public example. Keep our private plan here.")
        with store.database(f.path,write=True) as db:
            self.assertIn("Shared",self.action(db))
        f.request.assert_not_called()
        f.restart()
        with store.database(f.path) as db:
            for topic in ("word counts","@guides:word counts"):
                found=self.search(db,topic)
                self.assertEqual(found["approved_skills"][0]["name"],"source_gap")
                card,=found["guides"]
                self.assertEqual((card["kind"],card["version"],card["checked"]),("member note","unknown","unknown"))
                self.assertEqual(card["example"],CARD["example"])
                self.assertNotIn("private plan",str(found))
            self.assertFalse(self.search(db,actor="marketing").get("guides"))
            self.assertFalse(self.search(db,"unrelated topic").get("guides"))
            self.assertFalse(self.search(db,"@team").get("guides"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_skill_trials WHERE phase='run'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def assignment(self,db,inputs):
        name=self.f.swarm.org_api_model
        now=self.f.now
        actor=store.member(db,"rpc")
        historical_sessions.configure(db,now,dict(revision=0,daily=100,model=name,key_revision=1,
            confirm_spend=True),model=name,key_revision=1)
        org_capacity.start(db,4,now,deployment="local",ceiling=4)
        turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(%s,1,%s,%s,'fixture','completed') RETURNING id""",("rpc",now,now+60)).fetchone()[0]
        context={}
        historical_sessions.attach(db,actor,now,context,{"properties":{},"required":[]})
        historical_sessions.stage(db,actor,turn,now,context,
            dict(kind="review",title="Check references",brief="Compare both excerpts.",
                cents=10,helpers=0),inputs=inputs)
        return db.execute("SELECT * FROM org_sessions WHERE turn=%s",(turn,)).fetchone()

    def test_guide_read_before_staging_is_required_until_collection(self):
        with store.database(self.f.path,write=True) as db:
            self.action(db)
            inputs=org_lineage.Inputs()
            self.search(db,inputs=inputs)
            self.assertTrue(inputs.guides)
            job=self.assignment(db,inputs)
            current=lambda:org_sessions.sources_current(db,job,self.f.now,org_lineage.Inputs())
            self.assertTrue(current())
            self.action(db,action="withdraw",id=1,revision=1)
            self.assertFalse(current())

    def test_skill_result_used_in_brief_is_checked_after_rollback(self):
        from studio import org_skills
        with store.database(self.f.path,write=True) as db:
            test_org_skills.approved(db)
            inputs=org_lineage.Inputs()
            receipt=org_skills.call(db,"rpc",self.f.now,1,1,test_org_skills.PUBLIC)
            inputs.skills.append(("rpc",receipt))
            job=self.assignment(db,inputs)
            current=lambda:org_sessions.sources_current(db,job,self.f.now,org_lineage.Inputs())
            self.assertTrue(current())
            org_skills.adopt(db,"protocol",self.f.now,1,1,"rollback","Withdraw this tool.")
            self.assertFalse(current())

    def test_author_only_compare_and_swap_and_inflight_retraction(self):
        with store.database(self.f.path,write=True) as db:
            self.assertIn("v1",self.action(db))
            first=org_lineage.Inputs()
            self.search(db,inputs=first)
            edit=dict(action="replace",id=1,revision=1,summary="Revised.")
            self.assertIn("held",self.action(db,"rpc",**edit))
            self.assertTrue(first.current(db,self.f.now))
            self.assertIn("v2",self.action(db,**edit))
            self.assertFalse(first.current(db,self.f.now))
            self.assertIn("held",self.action(db,**edit))
            self.assertIn("held",self.action(db,action="withdraw",id=1,revision=1))
            second=org_lineage.Inputs()
            self.assertEqual(self.search(db,inputs=second)["guides"][0]["summary"],"Revised.")
            self.assertIn("Withdrew",self.action(db,action="withdraw",id=1,revision=2))
            self.assertFalse(second.current(db,self.f.now))
            self.assertFalse(self.search(db).get("guides"))

    def test_owner_source_is_not_copied_and_its_withdrawal_invalidates_lookups(self):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            def note(scope):
                return store.remember(db,self.f.now,"owner",scope,who,"core","Reference","Original text.",URL)
            self.assertIn("held",self.action(db,source_note=note("personal")))
            source=note("shared")
            self.assertIn("held",self.action(db,source_note=source,url=URL+"2"))
            self.assertIn("v1",self.action(db,source_note=source))
            inputs=org_lineage.Inputs()
            self.assertNotIn("Original text",str(self.search(db,inputs=inputs)))
            self.assertTrue(inputs.current(db,self.f.now))
            self.assertIn(source,inputs.note_ids)
            org_knowledge.withdraw(db,source,now=self.f.now)
            self.assertFalse(inputs.current(db,self.f.now))
            self.assertFalse(self.search(db).get("guides"))

    def test_no_reader_or_automatic_authority_and_no_private_source(self):
        with store.database(self.f.path,write=True) as db:
            for fields in (dict(url="file:///not-a-source"),dict(url="https://localhost/test"),
                           dict(url=URL.split("#")[0]+"?personal=yes"),dict(url="https://user@docs.example.invalid"),
                           dict(example="person@example.invalid"),dict(checked="2026-01-01")):
                self.assertIn("held",self.action(db,**fields))
            self.assertIn("v1",self.action(db))
            reader="rpc"
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(reader,))
            self.assertIsNone(self.action(db,reader))
            self.assertEqual(self.search(db,actor=reader),{"matches":[]})
            guide_sources.OFFICIAL=(OFFICIAL,)
            shared,=self.search(db,actor="marketing")["guides"]
            self.assertEqual((shared["kind"],shared["checked"],shared["version"]),("official link","2026-01-02","2.1"))
            self.assertEqual(self.search(db,actor="auxpow")["guides"][-1]["kind"],"member note")

    def test_explicit_browse_and_official_sources_remain_distinct(self):
        with store.database(self.f.path,write=True) as db:
            guide_sources.OFFICIAL=(dict(CARD,version="guess"),dict(CARD,checked="2099-12-31"))+(OFFICIAL,)*4
            self.assertIn("v1",self.action(db))
            cards=self.search(db)["guides"]
            self.assertEqual(len(cards),4)
            self.assertEqual([(c["version"],c["checked"]) for c in cards[:2]],[("unknown","unknown")]*2)
            card,=self.search(db,"@guides:mine","auxpow")["guides"]
            self.assertEqual((card["kind"],card["version"],card["checked"]),("member note","unknown","unknown"))
            self.assertEqual(self.search(db,"@guides:1")["guides"],[card])
            self.assertNotIn("guides",self.search(db,"@guides:mine"))
            guide_sources.OFFICIAL=(dict(OFFICIAL,version="3.0"),)
            self.assertNotIn("guides",self.search(db,"@guides:mine","auxpow"))
            guide_sources.OFFICIAL=()
            self.assertNotIn("guides",self.search(db))

    def test_studio_reference_is_optional_scoped_to_the_card_and_retractable(self):
        guide_sources.OFFICIAL=PUBLISHED
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(len(list(org_guides._official(self.f.now))),len(PUBLISHED))
            self.assertGreaterEqual(len(PUBLISHED),29)
            for phrase,example in (("persistence","clock"),("subagent","subagents"),
                                   ("outcome","set_outcome"),("openapi","operationId"),
                                   ("claude","messages.create")):
                hits=self.search(db,"@guides:"+phrase,actor="marketing")["guides"]
                self.assertIn(example,str(hits))
                self.assertTrue(all(r["kind"]=="official link" for r in hits))
            self.assertNotIn("guides",self.search(db,"message"))
            self.assertIn("held",self.action(db,action="share_studio",source_note=9))
            self.assertIn("Studio guide",self.action(db,action="share_studio"))
            inputs=org_lineage.Inputs()
            cards=self.search(db,actor="marketing",inputs=inputs)["guides"]
            self.assertEqual((len(cards),cards[-1]["audience"]),(4,"Studio"))
            self.assertEqual(cards[-1]["example"],CARD["example"])
            self.assertTrue(inputs.current(db,self.f.now))
            self.assertIn("held",self.action(db,"marketing",action="withdraw",id=1,revision=1))
            self.assertIn("v2",self.action(db,action="replace",id=1,revision=1,example="changed"))
            self.assertFalse(inputs.current(db,self.f.now))
            self.assertEqual(self.search(db,"@guides:1",actor="marketing")["guides"][0]["example"],"changed")
            self.assertIn("Withdrew",self.action(db,action="withdraw",id=1,revision=2))
            self.assertNotIn("guides",self.search(db,"@guides:1",actor="marketing"))

    def test_shared_meet_keeps_its_existing_restricted_search(self):
        from studio import cloud_voice
        with store.database(self.f.path,write=True) as db:
            self.assertIn("v1",self.action(db))
            who=store.member(db,"rpc")
            private=self.search(db,actor=who["id"])
            self.assertEqual(private["guides"][0]["url"],URL)
            shared=cloud_voice._shared_search(db,who,"@guides",self.f.now,None)
            self.assertNotIn(URL,str(shared))
            self.assertNotIn("guides",shared)
