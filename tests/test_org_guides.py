"""Synthetic reference cards through the ordinary turn and managed lookup paths."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_sessions, cloud_tools, guide_sources, org_guides, org_knowledge, org_lineage
from studio import org_sessions, org_store as store
from tests import test_cloud_context, test_org_runtime, test_org_skills

URL="https://docs.example.invalid/reference/example#parameters"
CARD=dict(title="Word counts",summary="Check the example with the documented arguments.",url=URL,
          example="client.example.create(mode='demo')")
OFFICIAL=dict(CARD,version="2.1",checked="2026-01-02")
PUBLISHED=guide_sources.OFFICIAL


class Guides(TestCase):
    def setUp(self):
        f=self.f=test_org_runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))

    def action(self,db,actor="auxpow",**changes):
        data=dict(CARD,action="share",id=0,revision=0,source_note=0)
        data.update(changes)
        return org_guides.apply(db,store.member(db,actor),{},{"guide":data},self.f.now)

    def search(self,db,query="@guides",actor="rpc",inputs=None):
        return cloud_tools.search(db,store.member(db,actor),query,None,inputs or org_lineage.Inputs(),[],self.f.now)

    def test_current_card_alongside_tools_without_promotion_or_extra_work(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            test_org_skills.approved(db)
        f.ask("auxpow","Please contribute this public example. Keep our private plan here.")
        self.assertTrue(f.tick(guide=dict(CARD,action="share",id=0,revision=0,source_note=0)))
        self.assertEqual(len(f.sent),1)
        self.assertNotIn(URL,str(f.sent[0]))
        self.assertIn("Shared team guide #1 v1",f.one("SELECT body FROM org_events WHERE title='Reference guide'")[0])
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
            self.assertEqual(db.execute("SELECT sum(charged) FROM org_turns").fetchone()[0],1)

    def test_rejected_guide_only_keeps_the_separate_answer(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            test_org_skills.approved(db)
            self.action(db)
        f.ask("auxpow","Please share the guide with the team.")
        f.ask("auxpow","When is the next check?")
        claim="The new copy is now live."
        self.assertTrue(f.tick(guide=dict(CARD,action="share",id=0,revision=0,source_note=0),
            report=claim,other_answer="The next check is Friday.",memory=claim,
            messages=[dict(test_org_runtime.mail("protocol",claim),for_owner=0)]))
        report=f.one("SELECT body FROM org_events WHERE title='Reference guide'")[0]
        self.assertIn("held",report)
        self.assertIn("Friday",report)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE instr(body,?)",claim))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE instr(body,?)",claim))

    def assignment(self,db,inputs):
        from studio import cloud_turn,org_runtime
        name=self.f.swarm.org_api_model
        now=self.f.now
        actor=store.member(db,"rpc")
        org_sessions.configure(db,now,dict(revision=0,daily=100,model=name,key_revision=1,
            confirm_spend=True),model=name,key_revision=1)
        turn=org_runtime._reserve(db,store.settings(db),"rpc",now,model=name)[0]
        context={}
        org_sessions.attach(db,actor,now,context,{"properties":{},"required":[]})
        self.assertIsNone(cloud_turn.stage(db,actor,turn,now,context,
            dict(task=dict(kind="review",title="Check references",brief="Compare both excerpts.",
                cents=10,helpers=0)),inputs=inputs))
        return db.execute("SELECT * FROM org_sessions WHERE turn=?",(turn,)).fetchone()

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
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(reader,))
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
            private=cloud_voice._memory(db,who,"@guides",self.f.now,None,False)
            self.assertEqual(private["guides"][0]["url"],URL)
            shared=cloud_voice._memory(db,who,"@guides",self.f.now,None,True)
            self.assertNotIn(URL,str(shared))
            self.assertNotIn("guides",shared)


class HostedGuides(TestCase):
    def setUp(self):
        p=self.p=test_cloud_context.Packet()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.enterContext(patch.object(guide_sources,"OFFICIAL",(OFFICIAL,)))

    def test_normal_lookup_is_opt_in_and_returns_data_only(self):
        self.p.lookup="@guides:word counts"
        packet=self.p.turn()
        self.assertNotIn(URL,str(packet))
        self.assertEqual(len(self.p.packets),2)
        self.assertNotIn("guide",[tool.get("name") for tool in packet["tools"]])
        self.assertEqual(packet["text"]["format"]["schema"]["properties"]["guide"]["anyOf"][0],{"type":"null"})
        follow=self.p.packets[-1]
        self.assertEqual(follow["tool_choice"],"none")
        self.assertEqual(json.loads(follow["input"][-1]["output"])["guides"][0]["url"],URL)

    def test_source_retracted_after_dispatch_interrupts_stale_answer(self):
        p=self.p
        p.lookup="@guides"
        def retract():
            if len(p.packets)==2:
                guide_sources.OFFICIAL=()
        p.during=retract
        p.f.ask("coordinator","Which arguments should the example use?")
        self.assertTrue(p.f.tick())
        self.assertEqual(len(p.packets),2)
        self.assertEqual(p.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertEqual(p.f.one("SELECT count(*) FROM org_chat_answers")[0],0)

    def test_managed_replay_invalid_after_deployment_source_removed(self):
        p=self.p
        job=p.managed(preferences=False)
        calls=[("turn","call","@guides")]
        lookup=lambda:cloud_sessions._lookup(p.f.swarm,job,lambda:p.f.now+2,calls)
        output=lookup()
        self.assertEqual(json.loads(output[0])["guides"][0]["example"],CARD["example"])
        self.assertEqual(output,lookup())
        with store.database(p.f.path) as db:
            self.assertTrue(org_sessions.valid(db,job,p.f.now+3,p.f.swarm))
            self.assertEqual(db.execute("SELECT count(*) FROM org_guide_inputs").fetchone()[0],1)
            guide_sources.OFFICIAL=()
            self.assertFalse(org_sessions.valid(db,job,p.f.now+4,p.f.swarm))
        self.assertIsNone(lookup())
