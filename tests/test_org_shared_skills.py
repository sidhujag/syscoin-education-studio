"""Studio-wide calculations. Script decisions and providers, exercise real workers and receipts."""
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import org_economy as eco, org_skills as skills, org_store as store
from tests import numeric_history as history
from tests import historical_workspace_fixture as historical
from tests.test_org_economy import allocate, run
from tests.test_org_skills import action, apply, NOW, PROPOSE, lookup_refs


SHARE = dict(PROPOSE,action="propose_studio",name="orchid_private",intent="Quince personal example")
CHECK = dict(id=1,revision=1,action="test",example=[3,7,9],expected=4)
APPROVE = dict(id=1,revision=1,action="promote_studio",reason="Independent example passed.")
WITHDRAW = dict(APPROVE,action="withdraw_studio",reason="No longer a general purpose method.")
TOPIC = "Compare public lookup speedups and find the largest adjacent gap."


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
    who = store.member(db,actor)
    history.offer(db,who,context,NOW)
    return context


class SharedSkills(TestCase):
    def setUp(self):
        self.f = historical.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_control SET enabled=1")  # historical ledger record only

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
            self.assertTrue(history.call(db,"rpc",NOW,1,1,lookup_refs(db,"rpc"))["ok"])

    def test_same_calculation_needs_independent_revalidation_after_reapproval(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            trial=run(db,1,"marketing")
            initial=history.adopt_use(db,"marketing",NOW,trial,"largest_gap","Compare working notes.")
            allocate(db,initial)
            proposal=dict(SHARE,id=1,revision=1,intent="Measure spacing in the updated tutorial.")
            self.assertIn("awaits",apply(db,"operations",now=NOW+1,**proposal))
            self.assertIn("passed",apply(db,"engineering-team",now=NOW+2,**dict(CHECK,revision=2)))
            self.assertIn("approved",release(db,now=NOW+3,**dict(APPROVE,revision=2)))
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(eco.receipt(db,NOW+4,initial["id"])["status"],"invalidated")
            history.call(db,"marketing",NOW+5,1,2,lookup_refs(db,"marketing"))
            same=next(r for r in skills.recent(db,"marketing",NOW+5) if r["phase"]=="run")
            prior=history.adopt_use(db,"marketing",NOW+5,same["trial_id"],"largest_gap","Same inputs.")
            self.assertEqual((prior["id"],prior["status"]),(initial["id"],"invalidated"))
            self.assertEqual(len(eco.evidence(db,NOW+5)),1)
            history.call(db,"marketing",NOW+6,1,2,lookup_refs(db,"marketing",3))
            current=next(r for r in skills.recent(db,"marketing",NOW+6) if r["phase"]=="run")
            self.assertEqual(skills.trial(db,"marketing",current["trial_id"])["refs"],lookup_refs(db,"marketing",3))
            new=history.adopt_use(db,"marketing",NOW+7,current["trial_id"],"largest_gap","Three pages.")
            self.assertTrue(new["earned"])
            self.assertFalse(new["allocated"])
            self.assertNotEqual(initial["id"],new["id"])
            self.assertEqual(eco.summary(db,"operations",NOW+7)["earned"],1)
            self.assertEqual(history.adopt_use(db,"marketing",NOW+7,current["trial_id"],"largest_gap","Replay."),new)
            self.assertEqual(len(eco.evidence(db,NOW+7)),2)

    def test_unused_successor_cannot_restore_an_old_priority_on_rollback(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            initial=history.adopt_use(db,"marketing",NOW,run(db,1,"marketing"),"largest_gap","Spacing.")
            allocate(db,initial)
            self.assertIn("awaits",apply(db,"operations",now=NOW+1,
                          **dict(SHARE,id=1,revision=1,intent="Compare adjacent lookup timings.")))
            self.assertIn("passed",apply(db,"engineering-team",now=NOW+2,**dict(CHECK,revision=2)))
            self.assertIn("approved",release(db,now=NOW+3,**dict(APPROVE,revision=2)))
            history.adopt(db,"engineering-team",NOW+4,1,2,"rollback","Restore the prior version.")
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
            self.assertIn("held",history.apply(db,actor,stale,action(**APPROVE),NOW))
            self.assertFalse(skills.due(db,NOW))
            self.assertFalse(skills.discover(db,"marketing",TOPIC,NOW))

    def test_inflight_session_and_adopter_receipts_require_current_access(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            job = dict(id=81,actor="visual",title=TOPIC,brief="Compare sources.")
            pin, = history.session_tools(db,job,start=NOW)
            result = history.call(db,"visual",NOW,1,1,lookup_refs(db,"visual"),turn=-81,call_id="once")
            self.assertEqual(result,history.call(db,"visual",NOW,1,1,lookup_refs(db,"visual"),turn=-81,call_id="once"))
            self.assertTrue(skills.current(db,"visual",result))
            self.assertFalse(skills.current(db,"marketing",result))
            self.assertFalse(skills.current(db,"operations",result))
            db.execute("INSERT INTO org_skill_outputs VALUES(%s,%s,%s)",(81,"once",store.compact(result)))
            self.assertTrue(skills.session_current(db,job))
            self.assertEqual(history.session_tools(db,job),[pin])
            trial, = skills.recent(db,"visual",NOW)
            self.assertNotIn("orchid",json.dumps(trial))
            self.assertIsNone(skills.trial(db,"operations",trial["trial_id"]))
            contribution = history.adopt_use(db,"visual",NOW,trial["trial_id"],"largest_gap","Measured change.")
            allocate(db,contribution)
            self.assertEqual(eco.preferred(db,NOW,["rpc","operations"],1),"operations")
            self.assertIn("withdrawn",apply(db,"engineering-team",**WITHDRAW))
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            self.assertFalse(skills.session_current(db,job))
            self.assertFalse(history.session_tools(db,job))
            self.assertIsNone(skills.trial(db,"visual",trial["trial_id"]))
            self.assertFalse(skills.recent(db,"visual",NOW))
            self.assertEqual(eco.receipt(db,NOW,contribution["id"])["status"],"invalidated")
            self.assertIsNone(eco.preferred(db,NOW,["rpc","operations"],1))
            self.assertFalse(eco.summary(db,"operations",NOW)["earned"])
            with self.assertRaises(ValueError):
                history.call(db,"visual",NOW,1,1,lookup_refs(db,"visual"),turn=-81,call_id="once")

    def test_retired_moved_or_simulated_participants_cannot_back_a_preference(self):
        with store.database(self.f.path,write=True) as db:
            approved(db)
            trial = run(db,1,"visual")
            entry = history.adopt_use(db,"visual",NOW,trial,"largest_gap","Used in a report.")
            allocate(db,entry)
            for actor in ("operations","engineering-team","visual"):
                for sql in ("UPDATE org_members SET active=0,retired_at=1800000001 WHERE id=%s",
                            "INSERT INTO org_reading(member_id) VALUES(%s)"):
                    with self.subTest(actor=actor,sql=sql):
                        db.execute("SAVEPOINT control")
                        db.execute(sql,(actor,))
                        self.assertFalse(eco.receipt(db,NOW,entry["id"])["earned"])
                        self.assertIsNone(eco.preferred(db,NOW,["auxpow","operations"],1))
                        with self.assertRaises(ValueError):
                            history.call(db,"visual",NOW,1,1,lookup_refs(db,"visual"))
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
                    history.adopt_use(db,actor,NOW,ident,"largest_gap","My own check.")
            trial = run(db,1,"marketing")
            with self.assertRaises(ValueError):
                history.adopt_use(db,"visual",NOW,trial,"largest_gap","Someone else's run.")
            failed = history.adopt_use(db,"marketing",NOW,trial,"spread","Same value on two inputs.")
            self.assertEqual(failed["outcome"],"quality_failed")
            self.assertFalse(eco.summary(db,"operations",NOW)["earned"])
            self.assertIn("awaits",apply(db,"auxpow",**dict(SHARE,name="new_alias")))
            self.assertIn("passed",apply(db,"protocol",**dict(CHECK,id=2)))
            self.assertIn("approved",release(db,"protocol",**dict(APPROVE,id=2)))
            trial = run(db,1,"visual")
            clone = run(db,2,"visual")
            proof = history.adopt_use(db,"visual",NOW,trial,"largest_gap","My own use.")
            self.assertEqual(history.adopt_use(db,"visual",NOW,clone,"largest_gap","Double count."),proof)
            self.assertEqual(eco.summary(db,"auxpow",NOW)["earned"],0)
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],1)
            self.assertEqual(len(eco.evidence(db,NOW)),2)
            eco.withdraw(db,"visual",NOW,proof["id"],"This comparison was superseded.")
            self.assertEqual(eco.summary(db,"operations",NOW)["earned"],0)
            withdrawn=history.adopt_use(db,"visual",NOW,clone,"largest_gap","Retry the withdrawn use.")
            self.assertEqual((withdrawn["id"],withdrawn["status"]),(proof["id"],"withdrawn"))
            self.assertEqual(len(eco.evidence(db,NOW)),2)

    def test_cross_team_compute_uses_only_consumers_own_current_receipts(self):
        from hashlib import sha256
        from studio import org_benchmark, org_compute, org_knowledge
        with store.database(self.f.path,write=True) as db:
            approved(db,proposal=dict(SHARE,field="lookup_speedup",steps=["max"],expected=10),
                     check=dict(CHECK,expected=9))
            # This is an explicit retained, already-claimed numeric receipt.
            # Current Studio must never admit another historical hosted job.
            program=org_benchmark.source(42)
            inputs=store.compact([3])
            job=db.execute("""INSERT INTO org_compute(actor,turn,epoch,policy,created,device,purpose,
                program,fingerprint,state,worker,started,deadline,fresh,seed,inputs,benchmark,image)
                VALUES('marketing',1,%s,%s,%s,'cpu','Synthetic local receipt',%s,%s,
                       'running','fixture',%s,%s,1,42,%s,%s,%s) RETURNING id""",
                (store.settings(db)["epoch"],org_compute.policy(db)["revision"],NOW,program,
                 sha256(store.compact(["cpu",program,42,inputs,org_benchmark.NAME]).encode()).hexdigest(),
                 NOW,NOW+150,inputs,org_benchmark.NAME,"sha256:"+"0"*64)).fetchone()[0]
            db.execute("UPDATE org_compute SET execution_id=%s WHERE id=%s",(job,job))
            numbers = [42,4096,256,7660639,7660639,3,12,0,1]+[4,2]*5
            self.assertEqual(org_compute.exchange(db,NOW+1,"fixture","cpu",dict(job=job,output=json.dumps(numbers)),
                accept=False),{"ok":True})
            receipt=org_compute.evidence(db,job)
            self.assertEqual((receipt["actor"],receipt["execution_actor"],receipt["execution_id"],receipt["samples"]),
                             ("marketing","marketing",job,1))
            for other in ("operations","engineering-team","visual","coordinator"):
                with self.assertRaises(ValueError):
                    history.call(db,other,NOW+2,1,1,[str(job)])
            trial = run(db,1,"marketing",refs=[str(job)],now=NOW+2)
            credit = history.adopt_use(db,"marketing",NOW+2,trial,"max","Recorded the measured peak.")
            self.assertTrue(credit["earned"])
            self.assertIsNone(skills.trial(db,"operations",trial))
            self.assertFalse(eco.recent(db,"operations",NOW+2))
            note = db.execute("SELECT note FROM org_compute WHERE id=%s",(job,)).fetchone()[0]
            org_knowledge.withdraw(db,note,now=NOW+3)
            self.assertFalse(eco.receipt(db,NOW+4,credit["id"])["earned"])
            self.assertFalse(skills.recent(db,"marketing",NOW+4))

    def test_legacy_winners_missing_controls_remain_history_without_current_credit(self):
        # Both old six-check records lack the evidence needed to distinguish
        # these objectives. Reading history cannot execute either calculation.
        from tests import numeric_comparison as checks
        lucky = [[3,11,7], [5,13,9,10], [21,4,10], [12,3,6,9], [17,2,8,11,15]]
        def cases(field, key, seen):
            self.assertEqual(field, "lookup_speedup")
            self.assertFalse(any(tuple(sorted(x)) in seen for x in lucky))
            return iter(lucky)
        with store.database(self.f.path,write=True) as db, patch.object(checks,"_cases",cases):
            self.assertIn("awaits",apply(db,"visual",**PROPOSE))
            self.assertIn("passed",apply(db,"design",**CHECK))
            self.assertIn("approved",apply(db,"design",**dict(APPROVE,action="promote")))
            for actor,objective in (("marketing","spread"),("changes","largest_gap")):
                ident = run(db,1,actor)
                trial = skills.trial(db,actor,ident)
                result = history.adopt_use(db,actor,NOW,ident,objective,"Checked a pair.")
                self.assertEqual((result["passed"],result["checks"]),(6,6))
                self.assertEqual(result["earned"],actor=="changes")
                self.assertEqual(result["control_passed"]==result["control_checks"],actor=="changes")
                task = db.execute("SELECT task FROM org_contributions WHERE trial=%s",(ident,)).fetchone()[0]
                excluded = {tuple(sorted(x)) for x in (PROPOSE["example"],CHECK["example"],trial["inputs"])}
                prior = checks.compare(trial,None,objective,task,excluded)
                self.assertEqual(prior["outcome"],"adopted")
                digest = eco._proof(trial,"visual","design",task,None,prior)
                db.execute("UPDATE org_contributions SET measurement=%s,proof=%s WHERE trial=%s",
                           (store.compact(prior),digest,ident))
            rows = [tuple(r) for r in db.execute("SELECT * FROM org_contributions ORDER BY id")]
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(eco.receipt(db,NOW,1)["status"],"invalidated")
            self.assertEqual(eco.receipt(db,NOW,2)["status"],"invalidated")
            self.assertEqual(eco.summary(db,"visual",NOW)["reputation"],0)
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
            original, = history.session_tools(db,job,start=NOW)
            self.assertEqual(original["name"],SHARE["name"])
            db.execute("UPDATE org_members SET sector='community' WHERE id='operations'")
            refreshed, = history.session_tools(db,job)
            self.assertEqual(refreshed["digest"],original["digest"])
            self.assertNotIn(SHARE["name"],json.dumps(refreshed))
            self.assertIn("withdrawn",apply(db,"engineering",**WITHDRAW))
            self.assertFalse(history.session_tools(db,job))
