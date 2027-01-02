"""Optional guide experiments through the ordinary proposal, evidence and lookup paths."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import guide_sources, org_formation, org_guides, org_knowledge, org_standing
from studio import org_learning as studies, org_lineage, org_store as store
from tests import independent_fixtures as guides, test_org_learning as fixtures
from tests.native_pg_fixture import reopen_workspace
from tests.app_pg_observe import measured_read


class GuideMethods(TestCase):
    def setUp(self):
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))
        self.t=t=fixtures.Learning()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.db=t.db
        studies.install(self.db)
        self.design=fixtures.with_control(self.db,t.now,fixtures.DESIGN)
        self.card("share",0)

    def card(self,action,rev,*,actor="auxpow",held=False,**extra):
        item=dict(guides.CARD,action=action,id=int(bool(rev)),revision=rev,source_note=0)
        item.update(extra)
        answer=org_guides.apply(self.db,store.member(self.db,actor),{},dict(guide=item),self.t.now)
        self.assertEqual(isinstance(answer,store.Held),held,answer)
        return answer

    def lookup(self,query="@guides",actor="rpc",inputs=None):
        return org_guides.discover(self.db,store.member(self.db,actor),query,inputs or org_lineage.Inputs(),
                                   self.t.now).get("guides",[])

    def study(self,rev,actor="rpc",**fields):
        data=dict(self.design,artifact=f"guide:1/v:{rev}")
        data.update(fields)
        return self.t.propose(actor,**data)

    def measured(self,rev,count=6,**fields):
        row=self.t.call(self.study(rev,**fields),"start")
        self.t.observe(row,numerator=count,source_ref="observed-"+str(row["id"]))
        self.t.now=row["end"]
        return self.t.read(row)

    def adopt(self,rev,**fields):
        return self.t.call(self.t.verify(self.measured(rev,**fields)),"decide",**fixtures.LEARN)

    def reputation(self):
        return org_standing.view(self.db,"auxpow",self.t.now)["reputation"]

    def test_one_volunteer_may_skip_no_simulation_unrelated_team_or_author_review(self):
        self.assertNotIn("verified_study",self.lookup()[0])
        self.assertEqual(self.reputation(),0)
        self.card("trial_revision",1,held=True)
        for fields in (dict(actor="auxpow"),dict(actor="marketing"),dict(source="simulation"),
                       dict(end=self.t.now+15*store.DAY),dict(lead_id="operations"),
                       dict(collaborators=["operations"]),dict(artifact="guide:1/v:2")):
            with self.assertRaises(ValueError):
                self.study(1,**fields)
        self.assertFalse(self.lookup(actor="marketing"))
        self.assertFalse(self.db.table_exists("org_turns"))
        first=self.study(1)
        with self.assertRaises(store.Conflict):
            self.study(1,actor="operations",metric="other_measure")
        self.assertEqual(studies.get(self.db,self.t.now,first["id"],"rpc")["status"],"proposed")
        self.assertFalse(self.db.table_exists("org_turns"))
        with self.assertRaises(store.Conflict):
            self.t.call(first,"start",reviewers=["auxpow"])
        running=self.t.call(first,"start")
        self.t.observe(running)
        self.t.now=running["end"]
        due=self.t.read(first)
        with self.assertRaises(PermissionError):
            self.t.verify(due,"auxpow")
        with self.assertRaises(store.Conflict):
            self.t.call(due,"decide",**fixtures.LEARN)

    def test_positive_trial_does_not_graduate_on_a_claim_review_or_private_outcome(self):
        result=self.measured(1)
        self.assertTrue(result["meets_threshold"])
        self.assertNotIn("verified_study",self.lookup()[0])
        reviewed=self.t.verify(result)
        self.assertNotIn("verified_study",self.lookup()[0])
        private=self.t.call(reviewed,"decide",**dict(fixtures.LEARN,share=False))
        self.assertNotIn("verified_study",self.lookup()[0])
        self.assertEqual(self.reputation(),0)
        published=self.t.call(private,"share")
        verified=self.lookup()[0]["verified_study"]
        self.assertEqual((verified["id"],verified["change_pp"],verified["receipt"]),
                         (result["id"],20,published["receipt"]))
        self.assertEqual(self.reputation(),1)
        self.adopt(1)
        self.assertEqual(self.reputation(),1)

    def test_one_revision_at_a_time_and_a_later_verified_loss_reverts_the_recommendation(self):
        original=self.adopt(1)
        self.card("trial_revision",1,summary="Candidate text")
        self.card("trial_revision",1,held=True)
        self.assertNotIn("Candidate text",str(self.lookup()))
        self.assertEqual(self.lookup()[0]["trial_revision"],2)
        self.assertEqual([r["revision"] for r in self.lookup("@guides:1")],[1,2])
        second=self.adopt(2,prior_id=original["id"])
        self.assertEqual(second["method_version"],2)
        inputs=org_lineage.Inputs()
        self.assertEqual([r["revision"] for r in self.lookup(inputs=inputs)],[2])
        failed=self.measured(2,2)
        self.assertEqual(self.lookup()[0]["revision"],2)
        checked=self.t.verify(failed)
        self.assertFalse(checked["meets_threshold"])
        self.assertEqual(self.lookup()[0]["revision"],1)
        self.assertFalse(inputs.current(self.db,self.t.now))
        with self.assertRaises(store.Conflict):
            self.t.call(checked,"decide",**fixtures.LEARN)
        rejected=self.t.call(checked,"decide",decision="reject",reason="Below target.",share=True,
                             lesson="The second version did worse.")
        self.assertEqual(studies.history(self.db,self.t.now,rejected["id"])[-1]["decision"],"reject")
        self.assertEqual(self.lookup()[0]["verified_study"]["id"],original["id"])
        self.assertNotIn("Candidate text",str(self.lookup("@guides:1")))

    def note(self):
        return store.remember(self.db,self.t.now,"owner","shared",store.member(self.db,"auxpow"),
                              "core","Reference",f"Never include this text. Sample {self.t.now}",guides.URL)

    def test_current_guide_verdicts_do_not_reproject_retired_revisions(self):
        self._current_verdicts(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_guide_verdicts_postgres(self):
        self._current_verdicts(postgres=True)

    def _current_verdicts(self, *, postgres):
        first=self.adopt(1)
        self.card("trial_revision",1,summary="Fresh candidate text")
        second=self.adopt(2,prior_id=first["id"])
        if postgres:
            self.t.finish_write()
            previous=self.t.path
            self.t.path=reopen_workspace(self,previous)
            previous.pool.close()
            self.db=self.t.start_write()
        def sample():
            return (self.lookup(),self.lookup("@guides:1"),org_guides.adopters(self.db,self.t.now))
        before,ticks=measured_read(self.db,sample)
        self.assertEqual(before[0][0]["verified_study"]["id"],second["id"])
        row=dict(self.db.execute("SELECT * FROM org_studies WHERE id=%s",(first["id"],)).fetchone())
        cols=[k for k in row if k!="id"]
        design=json.loads(row["design"])
        from psycopg import sql
        insert=sql.SQL("INSERT INTO org_studies({}) VALUES({})").format(
            sql.SQL(",").join(map(sql.Identifier,cols)),sql.SQL(",").join(sql.Placeholder() for _ in cols))
        self.db.executemany(insert,
            (tuple(store.compact(dict(design,artifact=f"guide:1/v:{i+3}")) if k=="design" else
                   "withdrawn" if k=="status" else row[k] for k in cols) for i in range(10000)))
        with patch.object(studies,"_report",wraps=studies._report) as report:
            actual,large=measured_read(self.db,sample)
        self.assertEqual(actual,before)
        self.assertLess(large,ticks+6000)
        self.assertLess(report.call_count,20) # Current/fallback and their own ancestors only.
        # Later valid contrary evidence for the current revision is not an
        # obsolete row. It still invalidates the recommendation and retains
        # the exact independently adopted fallback and its original receipt.
        failed=self.measured(2,2)
        self.t.verify(failed)
        self.assertEqual(self.lookup()[0]["verified_study"]["id"],first["id"])
        self.assertEqual(self.lookup("@guides:1")[0]["revision"],1)
        self.assertEqual(self.reputation(),1)
        control=studies.get(self.db,self.t.now,int(self.design["baseline_ref"].split(":")[1]))
        self.t.call(control,"stop_study","owner",reason="Control invalid.")
        self.assertFalse(any(c.get("verified_study") for c in self.lookup()))
        self.assertEqual(self.reputation(),0)

    def test_guide_verdicts_reuse_coordinator_only_in_a_repeatable_snapshot(self):
        from studio import org_roster

        first=self.adopt(1)
        self.card("share",0,title="Another network guide")
        second=self.adopt(1,artifact="guide:2/v:1")
        original_report=studies._report
        original_coordinator=org_roster.coordinator

        def sample(db, *, key=None):
            direct=depth=0
            def coordinator(*args,**kwargs):
                nonlocal direct
                if not depth:
                    direct+=1
                return original_coordinator(*args,**kwargs)
            def report(*args,**kwargs):
                nonlocal depth
                depth+=1
                try:
                    return original_report(*args,**kwargs)
                finally:
                    depth-=1
            with patch.object(org_roster,"coordinator",coordinator), patch.object(studies,"_report",report):
                result=org_guides._methods(db,self.t.now,adopters=True,key=key)
            return result,direct

        # A write scope cannot reuse a potentially changing reporting root.
        self.assertFalse(self.db.repeatable_snapshot)
        expected,reads=sample(self.db)
        self.assertEqual(reads,2)
        self.assertEqual({verdict[0]["id"] for verdict in expected.values()}, {first["id"],second["id"]})
        self.assertEqual(sample(self.db,key=999999),({},0))
        self.t.finish_write()
        with store.database(self.t.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            self.assertEqual(sample(db), (expected,1))
            self.assertEqual(sample(db,key=999999),({},0))

    def test_member_standing_only_reprojects_that_authors_current_guide_trials(self):
        first=self.adopt(1)
        self.card("trial_revision",1,summary="Fresh candidate text")
        self.card("share_studio",0,actor="marketing",title="Another member's guide")
        second=self.adopt(1,artifact="guide:2/v:1")
        expected={"auxpow":{"rpc"},"marketing":{"rpc"}}
        self.assertEqual(org_guides.adopters(self.db,self.t.now),expected)
        self.assertEqual(self.lookup("@guides:1")[0]["verified_study"]["id"],first["id"])

        def standing(member, reputation, artifact=None):
            with patch.object(studies,"_report",wraps=studies._report) as report:
                self.assertEqual(org_standing.view(self.db,member,self.t.now)["reputation"],reputation)
            artifacts=[json.loads(call.args[2]["design"]).get("artifact")
                       for call in report.call_args_list if call.kwargs.get("ancestors",True)]
            self.assertEqual(set(artifacts),{artifact} if artifact else set())
            self.assertEqual(org_guides.adopters(self.db,self.t.now,author=member),
                             {member:expected[member]} if reputation else {})

        standing("auxpow",1,"guide:1/v:1")
        standing("marketing",1,"guide:2/v:1")
        standing("operations",0)
        self.card("withdraw",2)
        self.assertTrue(self.t.read(second)["verified"])
        standing("auxpow",0)
        self.assertEqual(org_guides.adopters(self.db,self.t.now),{"marketing":{"rpc"}})

    def test_withdrawn_current_source_rolls_back_after_restart_without_restoring_a_lost_base(self):
        one=self.note()
        self.card("replace",1,source_note=one)
        self.adopt(2)
        two=self.note()
        self.assertNotEqual(one,two)
        self.card("trial_revision",2,source_note=two,summary="Candidate")
        result=self.adopt(3)
        inputs=org_lineage.Inputs()
        self.assertEqual(self.lookup(inputs=inputs)[0]["revision"],3)
        self.assertTrue(inputs.current(self.db,self.t.now))
        self.assertNotIn("Never include",str(self.lookup()))
        org_knowledge.withdraw(self.db,two,now=self.t.now)
        self.t.finish_write()
        previous=self.t.path
        self.t.path=reopen_workspace(self,previous)
        previous.pool.close()
        with store.database(self.t.path) as self.db:
            self.assertEqual(self.db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(self.lookup()[0]["revision"],2)
            self.assertFalse(inputs.current(self.db,self.t.now))
            self.assertEqual(studies.get(self.db,self.t.now,result["id"])["status"],"withdrawn")
        self.db=self.t.start_write()
        org_knowledge.supersede(self.db,one,title="Replaced",body="New findings.",source=guides.URL,now=self.t.now)
        self.assertFalse(self.lookup())
        self.assertEqual(self.reputation(),0)

    def test_owner_withdrawing_verdict_rolls_back_but_author_withdrawal_removes_all(self):
        self.adopt(1)
        self.card("trial_revision",1,example="Second version")
        result=self.adopt(2)
        self.t.call(result,"stop_study","owner",reason="Withdrawing trial evidence.")
        self.assertEqual([c["revision"] for c in self.lookup()],[1])
        self.card("withdraw",2,actor="rpc",held=True)
        self.card("withdraw",2)
        self.assertFalse(self.lookup("@guides:1"))
        self.assertEqual(self.reputation(),0)

    def test_full_replace_removes_content_and_older_finding_does_not_follow(self):
        first=self.adopt(1)
        self.card("trial_revision",1,summary="Temporary")
        self.card("replace",2,summary="Unreviewed revision")
        card,=self.lookup()
        self.assertEqual(card["revision"],3)
        self.assertNotIn("verified_study",card)
        self.assertEqual(self.reputation(),0)
        self.assertEqual(self.t.read(first)["status"],"withdrawn")

    def test_one_volunteer_counts_once_across_guides_while_permission_is_current(self):
        first=self.adopt(1)
        self.card("share",0,title="A second network guide")
        second=self.adopt(1,artifact="guide:2/v:1")
        self.assertCountEqual([card["verified_study"]["id"] for card in self.lookup()],
                              [first["id"],second["id"]])

        def check(count):
            self.assertEqual(self.reputation(),count)
            facts=org_formation._evidence(self.db,self.t.now,["auxpow"])["auxpow"]
            self.assertEqual(facts["reputation"],count)
            self.assertNotIn("credits",facts)

        check(1)
        self.db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        self.assertFalse(self.lookup())
        check(0)
        self.db.execute("DELETE FROM org_reading WHERE member_id='rpc'")
        check(1)

    def test_discussion_and_reuse_lose_stale_approval_while_historical_record_survives(self):
        old=self.adopt(1)
        self.card("trial_revision",1,summary="Only during the trial.")
        self.adopt(2)
        self.assertFalse(studies.lessons(self.db,self.t.now,actor="marketing"))
        inputs=org_lineage.Inputs()
        self.lookup(actor="operations",inputs=inputs)
        lesson,=studies.lessons(self.db,self.t.now,actor="operations")
        self.assertTrue(inputs.current(self.db,self.t.now))
        self.assertEqual(lesson["artifact"],"guide:1/v:2")
        checked=self.t.verify(self.measured(2,count=2))
        self.assertFalse(inputs.current(self.db,self.t.now))
        self.t.call(checked,"decide",decision="reject",reason="The measured result declined.")
        with self.assertRaises(store.Conflict):
            self.study(2,prior_id=lesson["id"])
        self.assertEqual(studies.lessons(self.db,self.t.now)[0]["id"],old["id"])
        self.assertEqual(studies.get(self.db,self.t.now,lesson["id"])["status"],"kept")

    def test_retired_independent_reviewer_removes_promotion(self):
        kept=self.adopt(1)
        inputs=org_lineage.Inputs()
        self.lookup(inputs=inputs)
        store.retire(self.db,self.t.now,store.member(self.db,"developers"),"Change reviewer.",True,owner=True)
        self.assertFalse(inputs.current(self.db,self.t.now))
        self.assertEqual(self.reputation(),0)
        self.assertFalse(self.lookup())
        self.assertEqual(self.t.read(kept)["status"],"kept")
        self.assertFalse(self.t.read(kept)["verified"])

    def test_disputing_an_unmeasured_repeat_cannot_erase_a_verified_comparison(self):
        first=self.adopt(1)
        repeat=self.study(1)
        self.t.call(repeat,"challenge","operations",reason="The comparison needs a different control.")
        self.assertEqual(self.lookup()[0]["verified_study"]["id"],first["id"])
        self.assertEqual(self.reputation(),1)
        self.t.call(first,"challenge","operations",reason="The recorded counts are now disputed.")
        self.assertEqual(self.reputation(),0)
        self.assertFalse(self.lookup())

    def test_manager_cannot_endorse_for_a_volunteer_or_bypass_lost_control(self):
        checked=self.t.verify(self.measured(1))
        result=self.t.call(checked,"decide","coordinator",**fixtures.LEARN)
        self.assertTrue(result["shared"])
        self.assertEqual(self.reputation(),0)
        control=studies.get(self.db,self.t.now,int(self.design["baseline_ref"].split(":")[1]))
        self.t.call(control,"stop_study","owner",reason="Control invalid.")
        self.assertFalse(self.lookup())
        self.assertEqual(self.t.read(result)["status"],"withdrawn")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_exact_author_profile_does_not_need_other_retained_bases(self):
        first=self.adopt(1)
        self.card("trial_revision",1,summary="Current target candidate.")
        self.card("share_studio",0,actor="marketing",title="Independent guide")
        self.adopt(1,artifact="guide:2/v:1")
        item=dict(guides.CARD,action="trial_revision",id=2,revision=1,source_note=0,
                  title="Independent candidate",summary="Unrelated trial revision.")
        self.assertFalse(isinstance(org_guides.apply(self.db,store.member(self.db,"marketing"),{},
            dict(guide=item),self.t.now),store.Held))
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_guide_bases").fetchone()[0],2)
        self.t.finish_write()
        previous=self.t.path
        self.t.path=reopen_workspace(self,previous)
        previous.pool.close()
        expected_adopters={"auxpow":{"rpc"},"marketing":{"rpc"}}
        def profile(db):
            return org_standing.view(db,"auxpow",self.t.now)
        with store.database(self.t.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            expected=profile(db)
            self.assertEqual(expected["reputation"],1)
            self.assertEqual(org_guides.adopters(db,self.t.now),expected_adopters)
            self.assertEqual(org_guides._bases(db,1)[1]["revision"],1)
            self.assertEqual(org_guides.discover(db,store.member(db,"rpc"),"@guides:1",
                org_lineage.Inputs(),self.t.now)["guides"][0]["verified_study"]["id"],first["id"])
        # Native read of one selected author must not decode every unrelated
        # retained trial fallback. Broad organization evidence stays identical.
        from psycopg import sql
        from tests.native_pg_metrics import advance_fixture_identity
        count=1000
        with store.database(self.t.path,write=True) as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            head=dict(db.execute("SELECT * FROM org_guides WHERE id=2").fetchone())
            card=json.loads(db.execute("SELECT card FROM org_guide_bases WHERE guide=2").fetchone()[0])
            columns=list(head)
            insert=sql.SQL("INSERT INTO org_guides({}) VALUES({})").format(
                sql.SQL(",").join(map(sql.Identifier,columns)),sql.SQL(",").join(sql.Placeholder() for _ in columns))
            rows=[dict(head,id=10000+i,title="Unrelated trial "+str(i)) for i in range(count)]
            db.executemany(insert,(tuple(row[k] for k in columns) for row in rows))
            db.executemany("INSERT INTO org_guide_bases(guide,card) VALUES(%s,%s)",
                ((row["id"],store.compact(dict(card,id=row["id"],title="Unrelated base "+str(row["id"])))) for row in rows))
            advance_fixture_identity(db,"org_guides")
            db.execute("ANALYZE org_guides,org_guide_bases")
        with store.database(self.t.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            records=[]
            original=org_guides._bases
            def counted(*a,**kw):
                result=original(*a,**kw)
                if (len(a)==1 or a[1] is None) and kw.get("key") is None:
                    records.append((kw.get("author"),set(result)))
                return result
            with patch.object(org_guides,"_bases",side_effect=counted):
                self.assertEqual(profile(db),expected)
            self.assertEqual(records,[("auxpow",{1})])
            self.assertEqual(len(org_guides._bases(db)),count+2)
            self.assertEqual(org_guides.adopters(db,self.t.now),expected_adopters)
            self.assertEqual(org_guides._bases(db,1)[1]["revision"],1)
            selected=org_guides.discover(db,store.member(db,"rpc"),"@guides:1",org_lineage.Inputs(),self.t.now)["guides"][0]
            self.assertEqual(selected["verified_study"]["id"],first["id"])
