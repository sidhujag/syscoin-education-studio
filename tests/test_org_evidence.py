"""Pure evidence parsing and current archived source checks."""
from copy import deepcopy
from unittest import TestCase

from studio import org_evidence, org_knowledge, org_lineage, org_quality, org_sessions, org_store as store
from tests import historical_session_fixture as historical_sessions
from tests import org_quality_fixture as f
from tests.org_quality_fixture import PAGES, REPORT, observed


TRIAL=dict(kind="review",title="Review the two submitted trials",helpers=0,cents=12,
           brief="Compare the two linked executions and report whether the outputs match.",
           verify="Require two distinct successful executions with equal output values.",
           targets=[dict(subject="Replication",test="Were the trials distinct with equal output?",accept="yes")])


class SourceEvidence(TestCase):
    """Pure evidence parsing and the current exact native archived source fence."""
    def test_completed_helper_needs_evidence_in_its_own_turn(self):
        controls=(dict(helper="I could not check these manuals."),dict(helper=REPORT),
                  dict(helper="[2 yes] Red is supported. "+PAGES[0]),dict(child_url=PAGES[1]),
                  dict(child_status="incomplete"),dict(child_turn="unrelated"),dict(phase="commentary"))
        for args in controls:
            with self.subTest(args=args):
                result=observed(**args)
                self.assertEqual(result.evidence["helper_tests"],[])
                self.assertEqual(len(result.evidence["opened"]),4)

    def test_subject_binding_survives_case_and_spacing_but_not_prefix_or_crossed_names(self):
        for value in ("Red","Bluebell","Red Blue","Blue-X","Blue.1","https://blue.example Blue"):
            answer=f.RESULT.replace("Blue v7",value+" v7")
            evidence=deepcopy(f.EVIDENCE)
            evidence[1]["quote"]=answer.splitlines()[1].split("] ")[1]
            self.assertIsNone(org_quality._coverage(dict(targets=f.TARGETS,result=answer),f.vote(1,evidence=evidence)))
        targets=[dict(subject="Côté bleu",accept="yes"),dict(subject="Côté bleu clair",accept="yes")]
        answer="[1 yes] CÔTÉ  bleu: v7 returned a hash.\n[2 yes] Côté bleu clair. A hash returned in v4."
        evidence=[dict(target=1,disposition="yes",quote="v7 returned a hash."),
                  dict(target=2,disposition="yes",quote="A hash returned in v4.")]
        self.assertTrue(org_quality._coverage(dict(targets=targets,result=answer),f.vote(1,evidence=evidence)))
        self.assertFalse(org_quality._coverage(dict(targets=targets,result=answer.replace("bleu:","bleu clair:")),
                                               f.vote(1,evidence=evidence)))


    def test_source_offsets_follow_normalized_text_and_reject_replacement(self):
        result=observed(text="\n \n"+REPORT+"\n")
        for ref,url in zip(result.evidence["opened"],PAGES,strict=True):
            self.assertEqual(REPORT[ref["start"]:ref["start"]+ref["length"]],url)

    def test_explicit_archived_lookup_sources_only_resolve_selected_notes(self):
        from hashlib import sha256
        from studio import org_activity
        from tests import seeded_roster
        from tests.native_pg_fixture import reopen_workspace
        workspace=seeded_roster.init(self,now=f.NOW)
        with store.database(workspace,write=True) as db:
            owner=store.member(db,"coordinator")
            def remember(title):
                return store.remember(db,f.NOW-1,"owner","shared",owner,"core",title,
                                      "Private input never sent to the task.","Owner fixture")
            original,looked_up,unseen=map(remember,("Reference","Extra source","Other"))
            job,note=historical_sessions.seed_completed(db,f.NOW,f.AUTHOR,"Exact reviewed result.")
            for key in (original,looked_up):
                call=f"recorded-lookup-{key}"
                db.execute("INSERT INTO org_session_lookups VALUES(%s,%s,%s,%s)",
                           (job,call,sha256(call.encode()).hexdigest(),store.compact([key])))
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(job,)).fetchone()
            self.assertCountEqual(org_sessions.references(db,row),[original,looked_up])
            self.assertNotIn("Private input",str(org_activity.detail(db,f.NOW,f"session:{job}")))
            org_knowledge.withdraw(db,unseen,now=f.NOW+1)
            self.assertTrue(org_sessions.sources_current(db,row,f.NOW+1,org_lineage.Inputs()))
            org_knowledge.withdraw(db,looked_up,now=f.NOW+2)
        cold=reopen_workspace(self,workspace)
        with store.database(cold) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(job,)).fetchone()
            self.assertFalse(org_sessions.sources_current(db,row,f.NOW+2,org_lineage.Inputs()))
            self.assertIsNone(org_activity.card(db,f.NOW+2,f"session:{job}"))
            with self.assertRaises(store.Conflict):
                org_activity.detail(db,f.NOW+2,f"session:{job}")
            self.assertFalse(db.table_exists("org_quality"))
            self.assertEqual(row["note"],note)

    def test_unmarked_text_and_empty_requests_do_not_create_execution_evidence(self):
        from tests import seeded_roster
        workspace=seeded_roster.init(self,now=f.NOW)
        task=dict(kind="review",brief="Quote the draft. The script runs 3 checks.",
                  verify="Use only the supplied copy.")
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            for change in (dict(minimum_executions=1),dict(trial_check="observe"),
                           dict(minimum_executions=2,trial_check="equal_output")):
                with self.subTest(change=change),self.assertRaises(store.Conflict):
                    org_evidence.prepare(db,{},dict(task,**change))
            self.assertEqual(org_evidence.prepare(db,{},task),(True,[]))
            for text in ("Require two distinct successful runs with equal output values.",
                         "Verify that both executions returned 0.375.",
                         "Comprueba dos ejecuciones independientes con el mismo resultado."):
                with self.subTest(criterion=text),self.assertRaises(store.Conflict):
                    org_evidence.prepare(db,{},dict(TRIAL,verify=text,minimum_executions=2,
                                                   trial_check="equal_output",evidence_jobs=[]))
            public=dict(kind="research",verify="Compare the results of two trials in the public report.")
            self.assertEqual(org_evidence.prepare(db,{},public),(True,[]))
            for sentence in ("The caption states that reverted contract executions still consume gas.",
                             "The release script runs 3 checks before packaging."):
                editorial=dict(kind="review",title="Check the supplied wording",brief="Our draft says: "+sentence,
                               verify="Answer only from the supplied copy.")
                self.assertEqual(org_evidence.prepare(db,{},editorial),(True,[]))
        for reference in ("Run# 3","Execution ID: #4","Execution ID4","Ejecución #３"):
            with self.subTest(reference=reference):
                self.assertFalse(org_evidence.satisfied(dict(task,result=reference+" matched.")))
