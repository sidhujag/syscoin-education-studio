"""Studio-wide calculations. Script decisions and providers, exercise real workers and receipts."""
import json
from threading import Event
from unittest import TestCase

from studio import org_economy as eco, org_runtime, org_skills as skills, org_store as store
from tests import test_cloud_skill_tools as wire, test_org_runtime as runtime
from tests.test_org_economy import allocate, run
from tests.test_org_skills import action, apply, NOW, PROPOSE, PUBLIC


SHARE = dict(PROPOSE,action="propose_studio",name="orchid_private",intent="Quince personal example")
CHECK = dict(id=1,revision=1,action="test",example=[3,7,9],expected=4)
APPROVE = dict(id=1,revision=1,action="promote_studio",reason="Independent example passed.")
WITHDRAW = dict(APPROVE,action="withdraw_studio",reason="No longer a general purpose method.")
TOPIC = "Compare public source word counts and find the largest adjacent gap."


def release(db, tester="engineering-team", now=NOW, **options):
    for manager in (tester,"engineering"):
        assert "endorsed" in apply(db,manager,now=now,**options)
    return apply(db,"coordinator",now=now,**options)


def approved(db, *, proposal=SHARE, check=CHECK):
    assert "awaits" in apply(db,"operations",**proposal)
    assert "passed" in apply(db,"engineering-team",**check)
    assert "approved" in release(db,**APPROVE)


def packet(db,actor):
    context = {"messages":[{"body":TOPIC}]}
    schema = {"properties":{}}
    who = store.member(db,actor)
    skills.offer(db,who,context,schema,NOW)
    eco.offer(db,who,context,schema,NOW)
    return context


class SharedSkills(TestCase):
    def setUp(self):
        self.f = runtime.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_worker_review_reuse_credit_and_eligible_turn_across_restarts(self):
        f = self.f
        f.ask("operations","Propose a calculation for reuse across Studio.")
        self.assertTrue(f.tick(skill=action(**SHARE)))
        self.assertTrue(f.tick(after=20,skill=action(**CHECK)))
        offer, = f.sent[-1]["skill_review"]
        self.assertEqual((offer["scope"],offer["author"],offer["checks"]),("studio","operations",[]))
        f.restart()
        for left in (3,2,1):
            self.assertTrue(f.tick(after=20,skill=action(**APPROVE)))
            card, = f.sent[-1]["skill_review"]
            self.assertEqual(card["decision"],"promote_studio or reject")
            self.assertEqual(card["reviews_left"],left)
        f.ask("marketing",TOPIC)
        self.assertTrue(f.tick(after=20,skill=action(action="run",id=1,revision=1,refs=PUBLIC)))
        card, = f.sent[-1]["skills"]
        self.assertEqual(card["scope"],"studio")
        self.assertNotIn("skill_measurements",f.sent[-1])
        self.assertNotIn(SHARE["name"],json.dumps(f.sent[-1]))
        with store.database(f.path) as db:
            self.assertFalse(eco.installed(db))
            trial, = skills.recent(db,"marketing",f.now)
            self.assertTrue(trial["ok"])
            self.assertFalse(any(PUBLIC[0] in row[0] for row in db.execute("SELECT body FROM org_events")))
        f.restart()
        f.ask("marketing","Evaluate that tool for this comparison.")
        use = dict(action="adopt",id=trial["trial_id"],objective="largest_gap",reason="Compared these excerpts.",replace=0)
        self.assertTrue(f.tick(after=20,economy=use))
        self.assertEqual(f.sent[-1]["economy"]["uses"][0]["trial_id"],trial["trial_id"])
        with store.database(f.path) as db:
            proof = eco.receipt(db,f.now,1)
            self.assertEqual((proof["user"],proof["author"],proof["reviewer"]),("marketing","operations","coordinator"))
            self.assertEqual((proof["passed"],proof["checks"],proof["earned"],proof["cents"]),(6,6,True,None))
            self.assertEqual(eco.summary(db,"operations",f.now)["reputation"],1)
            self.assertFalse(eco.recent(db,"operations",f.now))
            self.assertIsNone(eco.preferred(db,f.now,["auxpow","operations"],1))
        f.ask("coordinator","Who earned a turn preference?")
        self.assertTrue(f.tick(after=20,economy=dict(action="allocate",id=1,objective="",reason="Useful method.",replace=0)))
        option, = f.sent[-1]["economy"]["candidates"]
        self.assertEqual((option["author"],option["outcome"]),("operations","verified"))
        self.assertFalse({"user","trial_id","observed","artifact_sha256"}.intersection(option))
        self.assertNotIn(SHARE["name"],json.dumps(option))
        f.restart()
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+5000)
        f.update("UPDATE org_minds SET next_at=?,last_at=? WHERE id IN ('auxpow','operations')",f.now,f.now)
        with store.database(f.path) as db:
            self.assertEqual(eco.preferred(db,f.now,["auxpow","operations"],1),"operations")
            self.assertIsNone(eco.preferred(db,f.now,["auxpow","operations"],0))
        # Two additional real reviews use the last slots in the first hour.
        self.assertFalse(f.tick(after=901))
        self.assertEqual(f.usage()["recent"],8)
        self.assertTrue(f.tick(after=2700))
        self.assertEqual([p["you"]["id"] for p in f.sent],["operations","engineering-team","engineering-team",
                                                          "engineering","coordinator","marketing","marketing",
                                                          "coordinator","operations"])
        self.assertEqual(f.one("SELECT count(*) FROM org_priority_debits")[0],1)
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='completed' AND charged=1")[0],9)
        self.assertTrue(f.tick(after=10))
        self.assertEqual(f.sent[-1]["you"]["id"],"auxpow")
        self.assertEqual(f.one("SELECT count(*) FROM org_priority_debits")[0],1)

    def test_provider_continuation_invalidated_by_withdrawal(self):
        # The deferred tool and result both use the consumer's identity. Withdrawal
        # between the local call and final commit must not refund either sent turn.
        f = wire.http.HostedProvider()
        self.addCleanup(f.doCleanups)
        f.setUp()
        swarm = f.started()
        swarm.org_api_model = wire.MODEL
        swarm.org_cloud_engineering = True
        swarm.org_parallelism = 1
        swarm.org_shutdown = Event()
        with store.database(swarm.db_path,write=True) as db:
            db.execute("UPDATE org_control SET budget=2")
            db.execute("UPDATE org_api_start SET model=?,budget=2",(wire.MODEL,))
            db.execute("UPDATE org_events SET unread=0 WHERE kind='control'")
            approved(db)
            store.event(db,NOW,"owner","message","Compare",TOPIC,peer="marketing",notify=True)
        def answer():
            if f.http.getresponse.call_count==1:
                return wire.http.reply(wire.http.response(output=[*wire.loaded(),wire.function(nested=False)]))
            with store.database(swarm.db_path,write=True) as db:
                self.assertIn("withdrawn",apply(db,"operations",**WITHDRAW))
            return wire.http.reply(wire.http.response(wire.END))
        f.http.getresponse.side_effect = answer
        self.assertTrue(org_runtime.process_one(swarm,clock=lambda:NOW))
        self.assertEqual(f.http.request.call_count,2)
        self.assertNotIn(SHARE["name"],str(f.http.request.call_args_list))
        with store.database(swarm.db_path) as db:
            self.assertEqual([tuple(t) for t in db.execute("SELECT member_id,status,charged FROM org_turns ORDER BY id")],
                             [("marketing","completed",1),("marketing","interrupted",1)])
            self.assertEqual(db.execute("SELECT actor FROM org_skill_trials WHERE phase='run'").fetchone()[0],"marketing")
            self.assertFalse(skills.recent(db,"marketing",NOW))
            self.assertFalse(eco.installed(db))

    def test_scope_is_explicit_for_each_revision_and_never_transmits_author_text(self):
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",apply(db,"operations",**SHARE))
            self.assertIn("held",apply(db,"operations",**CHECK))
            self.assertIn("held",apply(db,"engineering-team",**APPROVE))
            self.assertIn("held",apply(db,"engineering-team",**dict(CHECK,example=[7,8,10],expected=2)))
            self.assertIn("passed",apply(db,"engineering-team",**CHECK))
            self.assertIn("held",apply(db,"engineering-team",**dict(APPROVE,action="promote")))
            self.assertIn("held",apply(db,"marketing",**APPROVE))
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))
            self.assertIn("approved",release(db,**APPROVE))
            sectors = set()
            for member,sector in db.execute("SELECT id,sector FROM org_members WHERE sector!='engineering'"):
                sectors.add(sector)
                context = packet(db,member)
                card, = context["skills"]
                self.assertEqual(set(card),{"id","revision","field","steps","digest","name","intent","scope"})
                self.assertNotIn("orchid",json.dumps(context))
                self.assertNotIn("Quince",json.dumps(context))
                self.assertFalse(skills.discover(db,member,"orchid Quince",NOW))
                self.assertFalse(skills.recent(db,member,NOW))
                for trial in (1,2):
                    self.assertIsNone(skills.trial(db,member,trial))
            self.assertEqual(sectors,{"marketing","community","developers","studio"})
            self.assertIn("awaits",apply(db,"operations",**dict(SHARE,action="propose",id=1,revision=1)))
            self.assertIn("passed",apply(db,"engineering-team",**dict(CHECK,revision=2)))
            self.assertIn("held",apply(db,"engineering-team",**dict(APPROVE,revision=2)))
            self.assertIn("approved",apply(db,"engineering-team",**dict(APPROVE,revision=2,action="promote")))
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))
            self.assertIn("withdrawn",apply(db,"operations",**WITHDRAW))
            self.assertIn("rolled back",apply(db,"engineering-team",**dict(APPROVE,revision=2,action="rollback")))
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))
            self.assertTrue(skills.call(db,"rpc",NOW,1,1,PUBLIC)["ok"])

    def test_same_calculation_needs_independent_revalidation_after_reapproval(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            trial=run(db,1,"marketing")
            initial=eco.adopt(db,"marketing",NOW,trial,"largest_gap","Compare working notes.")
            allocate(db,initial)
            proposal=dict(SHARE,id=1,revision=1,intent="Measure spacing in the updated tutorial.")
            self.assertIn("awaits",apply(db,"operations",now=NOW+1,**proposal))
            self.assertIn("passed",apply(db,"engineering-team",now=NOW+2,**dict(CHECK,revision=2)))
            self.assertIn("approved",release(db,now=NOW+3,**dict(APPROVE,revision=2)))
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(eco.receipt(db,NOW+4,initial["id"])["status"],"invalidated")
            skills.call(db,"marketing",NOW+5,1,2,PUBLIC)
            self.assertEqual(eco._uses(db,"marketing"),[])
            skills.call(db,"marketing",NOW+6,1,2,[*PUBLIC,"comparison"])
            current,=eco._uses(db,"marketing")
            new=eco.adopt(db,"marketing",NOW+7,current["trial_id"],"largest_gap","Three pages.")
            self.assertTrue(new["earned"])
            self.assertFalse(new["allocated"])
            self.assertNotEqual(initial["id"],new["id"])
            self.assertEqual(eco.summary(db,"operations",NOW+7)["earned"],1)
            self.assertEqual(eco._uses(db,"marketing"),[])
            self.assertEqual(len(eco.evidence(db,NOW+7)),2)

    def test_unused_successor_cannot_restore_an_old_priority_on_rollback(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            initial=eco.adopt(db,"marketing",NOW,run(db,1,"marketing"),"largest_gap","Spacing.")
            allocate(db,initial)
            self.assertIn("awaits",apply(db,"operations",now=NOW+1,
                          **dict(SHARE,id=1,revision=1,intent="Compare adjacent guide lengths.")))
            self.assertIn("passed",apply(db,"engineering-team",now=NOW+2,**dict(CHECK,revision=2)))
            self.assertIn("approved",release(db,now=NOW+3,**dict(APPROVE,revision=2)))
            skills.adopt(db,"engineering-team",NOW+4,1,2,"rollback","Restore the prior version.")
            restored=eco.receipt(db,NOW+5,initial["id"])
            self.assertTrue(restored["earned"] and restored["available"])
            self.assertFalse(restored["allocated"])
            allocate(db,restored,NOW+6)
            self.assertTrue(eco.receipt(db,NOW+6,initial["id"])["allocated"])

    def test_withdrawal_cancels_pending_review_and_stale_actions(self):
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",apply(db,"operations",**SHARE))
            self.assertIn("passed",apply(db,"engineering-team",**CHECK))
            actor = store.member(db,"engineering-team")
            stale = packet(db,actor["id"])
            self.assertIn("held",apply(db,"marketing",**WITHDRAW))
            self.assertIn("withdrawn",apply(db,"operations",**WITHDRAW))
            self.assertIn("held",skills.apply(db,actor,stale,{"skill":action(**APPROVE)},NOW))
            self.assertFalse(skills.due(db,NOW))
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))

    def test_inflight_session_and_adopter_receipts_require_current_access(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            job = dict(id=81,actor="visual",title=TOPIC,brief="Compare sources.")
            pin, = skills.session_tools(db,job,start=NOW)
            result = skills.call(db,"visual",NOW,1,1,PUBLIC,turn=-81,call_id="once")
            self.assertEqual(result,skills.call(db,"visual",NOW,1,1,PUBLIC,turn=-81,call_id="once"))
            self.assertTrue(skills.current(db,"visual",result))
            self.assertFalse(skills.current(db,"marketing",result))
            self.assertFalse(skills.current(db,"operations",result))
            db.execute("INSERT INTO org_skill_outputs VALUES(?,?,?)",(81,"once",store.compact(result)))
            self.assertTrue(skills.session_current(db,job))
            self.assertEqual(skills.session_tools(db,job),[pin])
            trial, = skills.recent(db,"visual",NOW)
            self.assertNotIn("orchid",json.dumps(trial))
            self.assertIsNone(skills.trial(db,"operations",trial["trial_id"]))
            contribution = eco.adopt(db,"visual",NOW,trial["trial_id"],"largest_gap","Measured change.")
            allocate(db,contribution)
            self.assertEqual(eco.preferred(db,NOW,["rpc","operations"],1),"operations")
            self.assertIn("withdrawn",apply(db,"engineering-team",**WITHDRAW))
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertFalse(skills.session_current(db,job))
            self.assertFalse(skills.session_tools(db,job))
            self.assertIsNone(skills.trial(db,"visual",trial["trial_id"]))
            self.assertFalse(skills.recent(db,"visual",NOW))
            self.assertEqual(eco.receipt(db,NOW,contribution["id"])["status"],"invalidated")
            self.assertIsNone(eco.preferred(db,NOW,["rpc","operations"],1))
            self.assertFalse(eco.summary(db,"operations",NOW)["earned"])
            with self.assertRaises(ValueError):
                skills.call(db,"visual",NOW,1,1,PUBLIC,turn=-81,call_id="once")

    def test_retired_moved_or_simulated_participants_cannot_back_a_preference(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            trial = run(db,1,"visual")
            entry = eco.adopt(db,"visual",NOW,trial,"largest_gap","Used in a report.")
            allocate(db,entry)
            for actor in ("operations","engineering-team","visual"):
                for sql in ("UPDATE org_members SET active=0,retired_at=1800000001 WHERE id=?",
                            "INSERT INTO org_reading(member_id) VALUES(?)"):
                    with self.subTest(actor=actor,sql=sql):
                        db.execute("SAVEPOINT control")
                        db.execute(sql,(actor,))
                        self.assertFalse(eco.receipt(db,NOW,entry["id"])["earned"])
                        self.assertIsNone(eco.preferred(db,NOW,["auxpow","operations"],1))
                        with self.assertRaises(ValueError):
                            skills.call(db,"visual",NOW,1,1,PUBLIC)
                        db.execute("ROLLBACK TO control")
                        db.execute("RELEASE control")
            self.assertTrue(eco.receipt(db,NOW,entry["id"])["earned"])
            db.execute("UPDATE org_members SET sector='engineering' WHERE id='visual'")
            self.assertIsNone(skills.trial(db,"visual",trial))
            self.assertFalse(eco.receipt(db,NOW,entry["id"])["earned"])
            db.execute("UPDATE org_members SET parent_id='protocol' WHERE id='operations'")
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))

    def test_no_self_review_clone_replay_or_lucky_match_credit(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            for actor in ("operations","engineering-team"):
                ident = run(db,1,actor)
                with self.assertRaises(ValueError):
                    eco.adopt(db,actor,NOW,ident,"largest_gap","My own check.")
            trial = run(db,1,"marketing")
            with self.assertRaises(ValueError):
                eco.adopt(db,"visual",NOW,trial,"largest_gap","Someone else's run.")
            failed = eco.adopt(db,"marketing",NOW,trial,"spread","Same value on two inputs.")
            self.assertEqual(failed["outcome"],"quality_failed")
            self.assertFalse(eco.summary(db,"operations",NOW)["earned"])
            self.assertIn("awaits",apply(db,"auxpow",**dict(SHARE,name="new_alias")))
            self.assertIn("passed",apply(db,"protocol",**dict(CHECK,id=2)))
            self.assertIn("approved",release(db,"protocol",**dict(APPROVE,id=2)))
            trial = run(db,1,"visual")
            clone = run(db,2,"visual")
            context = packet(db,"visual")
            proof = eco.adopt(db,"visual",NOW,trial,"largest_gap","My own use.")
            duplicate = dict(action="adopt",id=clone,objective="largest_gap",reason="Double count.",replace=0)
            actor = store.member(db,"visual")
            self.assertIn("held",eco.apply(db,actor,context,{"economy":duplicate},NOW))
            self.assertEqual(eco.summary(db,"auxpow",NOW)["earned"],0)
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],1)
            self.assertEqual(len(eco.evidence(db,NOW)),2)
            eco.withdraw(db,"visual",NOW,proof["id"],"This comparison was superseded.")
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],0)
            self.assertIn("held",eco.apply(db,actor,context,{"economy":duplicate},NOW))

    def test_cross_team_compute_uses_only_consumers_own_current_receipts(self):
        from studio import org_compute, org_fleet, org_knowledge
        with store.database(self.f.path,write=True) as db:
            approved(db,proposal=dict(SHARE,field="lookup_speedup",steps=["max"],expected=10),
                     check=dict(CHECK,expected=9))
            org_fleet.sample(db,"fixture",1,"Fixture CPU",NOW,{},offer=True)
            actor = store.member(db,"marketing")
            context = {}
            org_compute.attach(db,actor,NOW,context,dict(required=[],properties={}))
            job = org_compute.stage(db,actor,1,NOW,context,dict(action="cpu",program="lookup-v1",job=0,
                  purpose="Synthetic local receipt",seed=42,inputs=[3],fresh=True))
            self.assertEqual(org_compute.exchange(db,NOW,"fixture","cpu",{})["job"],job)
            numbers = [42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
            org_compute.exchange(db,NOW+1,"fixture","cpu",dict(job=job,output=json.dumps(numbers)))
            for other in ("operations","engineering-team","visual","coordinator"):
                with self.assertRaises(ValueError):
                    skills.call(db,other,NOW+2,1,1,[str(job)])
            trial = run(db,1,"marketing",refs=[str(job)],now=NOW+2)
            credit = eco.adopt(db,"marketing",NOW+2,trial,"max","Recorded the measured peak.")
            self.assertTrue(credit["earned"])
            self.assertIsNone(skills.trial(db,"operations",trial))
            self.assertFalse(eco.recent(db,"operations",NOW+2))
            note = db.execute("SELECT note FROM org_compute WHERE id=?",(job,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+3)
            self.assertFalse(eco.receipt(db,NOW+4,credit["id"])["earned"])
            self.assertFalse(skills.recent(db,"marketing",NOW+4))

    def test_team_credit_rechecks_legacy_winners_without_rewriting_receipts(self):
        # Reproduce the old, genuine six-check receipts on the same two inputs.
        # Only one of these two claimed objectives is actually a largest gap.
        from studio import org_skill_comparison as checks
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",apply(db,"visual",**PROPOSE))
            self.assertIn("passed",apply(db,"design",**CHECK))
            self.assertIn("approved",apply(db,"design",**dict(APPROVE,action="promote")))
            for actor,objective in (("marketing","spread"),("changes","largest_gap")):
                ident = run(db,1,actor)
                trial = skills.trial(db,actor,ident)
                result = eco.adopt(db,actor,NOW,ident,objective,"Checked a pair.")
                self.assertEqual((result["passed"],result["checks"]),(6,6))
                self.assertEqual(result["earned"],actor=="changes")
                self.assertEqual(result["control_passed"]==result["control_checks"],actor=="changes")
                task = db.execute("SELECT task FROM org_contributions WHERE trial=?",(ident,)).fetchone()[0]
                excluded = {tuple(sorted(x)) for x in (PROPOSE["example"],CHECK["example"],trial["inputs"])}
                prior = checks.compare(trial,None,objective,task,excluded)
                self.assertEqual(prior["outcome"],"adopted")
                digest = eco._proof(trial,"visual","design",task,None,prior)
                db.execute("UPDATE org_contributions SET measurement=?,proof=? WHERE trial=?",
                           (store.compact(prior),digest,ident))
            rows = [tuple(r) for r in db.execute("SELECT * FROM org_contributions ORDER BY id")]
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(eco.receipt(db,NOW,1)["status"],"invalidated")
            self.assertEqual(eco.receipt(db,NOW,2)["status"],"active")
            self.assertEqual(eco.summary(db,"visual",NOW)["reputation"],1)
            self.assertEqual(rows,[tuple(r) for r in db.execute("SELECT * FROM org_contributions ORDER BY id")])

    def test_cross_team_reviewer_and_changed_membership_keep_scoped_inventory(self):
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",apply(db,"engineering",**SHARE))
            review, = packet(db,"coordinator")["skill_review"]
            self.assertEqual(review["checks"],[])
            self.assertNotIn(SHARE["name"],json.dumps(review))
            self.assertIn("passed",apply(db,"coordinator",**CHECK))
            self.assertIsNone(skills.trial(db,"engineering",2))
            self.assertIn("approved",apply(db,"coordinator",**APPROVE))
            self.assertFalse(skills.discover(db,"visual","Review the Studio roster.",NOW))
            job = dict(id=82,actor="operations",title=TOPIC,brief="")
            original, = skills.session_tools(db,job,start=NOW)
            self.assertEqual(original["name"],SHARE["name"])
            db.execute("UPDATE org_members SET sector='community' WHERE id='operations'")
            refreshed, = skills.session_tools(db,job)
            self.assertEqual(refreshed["digest"],original["digest"])
            self.assertNotIn(SHARE["name"],json.dumps(refreshed))
            self.assertIn("withdrawn",apply(db,"engineering",**WITHDRAW))
            self.assertFalse(skills.session_tools(db,job))
