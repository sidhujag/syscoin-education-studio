"""Current native source proof readers and pure evidence validators, no hosted writers."""

from copy import deepcopy
from unittest import TestCase

from studio import org_activity, org_evidence, org_knowledge, org_lineage, org_quality
from studio import org_review_links, org_sessions, org_steering, org_store as store
from tests import historical_session_fixture as receipts
from tests import test_cloud_direct_review as archive
from tests import org_quality_fixture as quality


class ArchivedPins(TestCase):
    def setUp(self):
        self.a=archive.DirectReview()
        self.addCleanup(self.a.doCleanups)
        self.a.setUp()
        self.f=self.a.f
        self.job=self.a.job
        self.key=f"session:{self.job}"
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,archive.ACTOR)
            def note(title):
                return store.remember(db,self.f.now-1,"owner","shared",who,"core",title,
                                      "Yarrow evidence for this brief only.","Owner fixture")
            self.original=note("Reference")
            self.looked_up=note("Extra source")
            self.unseen=note("Other")
            self.other=store.remember(db,self.f.now-1,"owner","personal",store.member(db,"marketing"),
                                      "core","Private other actor","Private input never sent to the task.","Owner fixture")
            # Existing archived lookup format stores only selected ID revocation
            # edges; it never copies either notebook text or unseen reference.
            db.execute("INSERT INTO org_session_lookups(job,call_id,digest,note_ids) VALUES(%s,%s,%s,%s)",
                       (self.job,"@brief","",store.compact([self.original,self.looked_up])))
            self.assertFalse(db.table_exists("org_quality"))

    def read(self):
        with store.database(self.f.path) as db:
            job=db.execute("SELECT * FROM org_sessions WHERE id=%s",(self.job,)).fetchone()
            self.assertCountEqual(org_sessions.references(db,job),[self.original,self.looked_up])
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            return org_sessions.sources_current(db,job,self.f.now,org_lineage.Inputs())

    def detail(self):
        with store.database(self.f.path) as db:
            return org_activity.detail(db,self.f.now,self.key)

    def retire_note(self,key):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,key,now=self.f.now+1))
        self.f.now+=2
        self.f.restart()

    def test_exact_selected_lookup_pins_revalidate_without_notebook_text(self):
        self.assertTrue(self.read())
        before=self.detail()
        self.assertIn(archive.FACT,str(before))
        self.assertNotIn("Yarrow",str(before))
        self.assertNotIn("Private input",str(before))
        self.retire_note(self.unseen)
        self.assertTrue(self.read())
        self.assertEqual(self.detail(),before)
        self.retire_note(self.looked_up)
        self.assertFalse(self.read())
        with self.assertRaises(store.Conflict):
            self.detail()
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT answer FROM org_sessions WHERE id=%s",(self.job,)).fetchone()[0],archive.FACT)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns WHERE status!='completed'").fetchone())
        self.f.request.assert_not_called()

    def test_archived_direction_receipt_rechecks_its_exact_source(self):
        with store.database(self.f.path,write=True) as db:
            # Only fixture records, no historical task stage or runner.
            linked,note=receipts.seed_completed(db,self.f.now,archive.ACTOR,"Separate checked result.",
                                          title="Earlier reviewed source")
            direction=store.event(db,self.f.now,"owner","message","Update",
                                  "Use the earlier reviewed source.",peer=archive.ACTOR)
            org_review_links.bind(db,direction,{linked})
            db.execute("INSERT INTO org_steers(event,job,nonce,state) VALUES(%s,%s,'fixture-current','accepted')",
                       (direction,self.job))
            ignored=store.event(db,self.f.now,"owner","message","Update","Not associated.",peer=archive.ACTOR)
        with store.database(self.f.path) as db:
            self.assertEqual(org_steering.receipts(db,[direction,ignored]),
                             {direction:dict(task=self.job,status="accepted")})
        self.assertTrue(self.read())
        self.detail()
        self.retire_note(note)
        self.assertFalse(self.read())
        with self.assertRaises(store.Conflict):
            self.detail()
        with store.database(self.f.path) as db:
            self.assertEqual(org_steering.receipts(db,[direction]),
                             {direction:dict(task=self.job,status="accepted")})
        self.f.request.assert_not_called()

    def test_other_actor_private_pin_is_not_a_read_grant(self):
        self.assertTrue(self.read())
        with store.database(self.f.path,write=True) as db:
            db.execute("INSERT INTO org_session_lookups(job,call_id,digest,note_ids) VALUES(%s,%s,%s,%s)",
                       (self.job,"wrong-audience","",store.compact([self.other])))
        with store.database(self.f.path) as db:
            job=db.execute("SELECT * FROM org_sessions WHERE id=%s",(self.job,)).fetchone()
            self.assertFalse(org_sessions.sources_current(db,job,self.f.now,org_lineage.Inputs()))
        with self.assertRaises(store.Conflict):
            self.detail()
        self.f.request.assert_not_called()


class PureEvidence(TestCase):
    def test_subject_binding_survives_case_and_spacing_but_not_prefix_or_crossed_names(self):
        for value in ("Red","Bluebell","Red Blue","Blue-X","Blue.1","https://blue.example Blue"):
            answer=quality.RESULT.replace("Blue v7",value+" v7")
            evidence=deepcopy(quality.EVIDENCE)
            evidence[1]["quote"]=answer.splitlines()[1].split("] ")[1]
            self.assertIsNone(org_quality._coverage(dict(targets=quality.TARGETS,result=answer),quality.vote(1,evidence=evidence)))
        targets=[dict(subject="Côté bleu",accept="yes"),dict(subject="Côté bleu clair",accept="yes")]
        answer="[1 yes] CÔTÉ  bleu: v7 returned a hash.\n[2 yes] Côté bleu clair. A hash returned in v4."
        evidence=[dict(target=1,disposition="yes",quote="v7 returned a hash."),
                  dict(target=2,disposition="yes",quote="A hash returned in v4.")]
        self.assertTrue(org_quality._coverage(dict(targets=targets,result=answer),quality.vote(1,evidence=evidence)))
        self.assertFalse(org_quality._coverage(dict(targets=targets,result=answer.replace("bleu:","bleu clair:")),
                                               quality.vote(1,evidence=evidence)))

    def test_ordinary_text_is_not_execution_evidence_and_explicit_rules_still_apply(self):
        task=dict(kind="review",brief="Quote the draft. The script runs 3 checks.",
                  verify="Use only the supplied copy.")
        self.assertTrue(org_evidence.satisfied(dict(task,result="The caption states that reverted contract executions still consume gas.")))
        for reference in ("Run# 3","Execution ID: #4","Execution ID4","Ejecución #３"):
            with self.subTest(reference=reference):
                self.assertFalse(org_evidence.satisfied(dict(task,result=reference+" matched.")))
        trials=[dict(execution_id=1,output="0.375"),dict(execution_id=3,output="0.375")]
        item=dict(task,result="Replication had distinct execution IDs 1 and 3. Both returned 0.375.",
                  minimum_executions=2,trial_check="equal_output",compute_trials=trials)
        self.assertTrue(org_evidence.satisfied(item))
        self.assertFalse(org_evidence.satisfied(dict(item,result="Replication had executions #1 and #4.")))
        self.assertFalse(org_evidence.satisfied(dict(item,compute_trials=[trials[0],trials[0]])))
        self.assertFalse(org_evidence.satisfied(dict(item,compute_trials=[trials[0],dict(trials[1],output="0.25")])))
        negative=[dict(run,outcome="negative",value=1.999999,target=2) for run in trials]
        for check in ("observe","meet_target","miss_target"):
            self.assertFalse(org_evidence.satisfied(dict(item,trial_check=check,compute_trials=negative,
                            research_scope=dict(trial_rule=dict(minimum_executions=2,trial_check="equal_output")))))
        self.assertFalse(org_evidence.satisfied(dict(item,compute_trials=negative,trial_check="meet_target")))
        self.assertTrue(org_evidence.satisfied(dict(item,compute_trials=negative,trial_check="miss_target")))
        self.assertTrue(org_evidence.satisfied(dict(item,compute_trials=negative,trial_check="observe")))

    def test_source_offsets_follow_normalized_text(self):
        result=quality.observed(text="\n \n"+quality.REPORT+"\n")
        for ref,url in zip(result.evidence["opened"],quality.PAGES,strict=True):
            self.assertEqual(quality.REPORT[ref["start"]:ref["start"]+ref["length"]],url)
