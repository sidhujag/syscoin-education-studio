"""A correction retires derived answers across cold work, recall, voice and grading."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, cloud_memory, cloud_voice
from studio import org_evidence, org_growth, org_knowledge, org_lineage, org_quality, org_reviews
from studio import org_sessions, org_store as store
from tests import test_org_evidence as trials, test_org_quality as checks


class Results(TestCase):
    def setUp(self):
        self.lab=trials.Evidence()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.f=self.lab.fixture
        self.swarm=SimpleNamespace(db_path=self.f.path)
        self.now=checks.NOW+40

    def accepted(self,db,ctx,requests=(2,3)):
        job=self.lab.trial_task(db,ctx,list(requests),minimum_executions=2,trial_check="equal_output")
        note=self.f.finish(db,job,"[1 yes] "+trials.TRIAL_RESULT,helpers=0)
        self.assertEqual(self.f.review(db,trials.trial_vote(job)),"met")
        return job,note

    def assert_visible(self,job,expected):
        query=f"Task #{job}"
        with patch.object(org_evidence,"_resolve",side_effect=AssertionError("No replay on read")):
            items=cloud_briefing.read(self.swarm,self.now)["items"]
            cards={v["id"]:v for v in items if v["category"]=="Task"}
            self.assertEqual(job in cards,expected)
            if expected:
                self.assertEqual(cards[job]["quality"]["status"],"met")
            with store.database(self.f.path) as db:
                turn=db.execute("SELECT turn FROM org_sessions WHERE id=?",(job,)).fetchone()[0]
                owner=store.member(db,"coordinator")
                author=store.member(db,checks.AUTHOR)
                inputs=org_lineage.Inputs()
                for who,field in ((owner,"requested_tasks"),(author,"my_tasks")):
                    ctx=dict(messages=[dict(kind="message",sender="owner",body=query)])
                    org_sessions.recall(db,who,self.now,ctx,inputs)
                    self.assertEqual(job in {r["id"] for r in ctx.get(field,[])},expected)
                    voice=cloud_voice._memory(db,who,query,self.now,None,False)
                    self.assertEqual(job in {r["id"] for r in voice.get("tasks",[])},expected)
                self.assertEqual(bool(org_sessions.for_call(db,author,self.now,turns=[turn])),expected)
                self.assertEqual(org_sessions.current(db,[(job,"completed")]),expected)
                return inputs

    def test_cold_execution_correction_retires_task_and_descendants_but_keeps_audit(self):
        with self.lab.write() as db:
            job,note=self.accepted(db,self.lab.runs(db))
            boss=store.member(db,self.f.boss)
            linked=store.remember(db,self.now,self.f.boss,"personal",boss,"note",
                                  "Result annotation","Indigo workbook.","Reviewed trial")
            org_knowledge.depends_on(db,linked,[note])
            db.execute("INSERT INTO org_member_stores VALUES(?,?,?,?)",(checks.AUTHOR,"fixture","pair",job))
            db.execute("UPDATE org_compute SET feedback='useful',priority=1 WHERE id=3")
        before=self.assert_visible(job,True)
        with self.lab.write() as db:
            self.assertTrue(before.current(db,self.now))
            db.execute("UPDATE org_compute SET output='[1.5]' WHERE id=3")
            self.assertFalse(before.current(db,self.now))
            self.assertFalse(org_evidence.trials(db,job))
            self.assertIsNone(org_reviews._proof(db,checks.AUTHOR))
            self.assertEqual(db.execute("SELECT count(*) FROM org_session_policy").fetchone()[0],1)
            self.assertIn(trials.TRIAL_RESULT,db.execute("SELECT answer FROM org_sessions WHERE id=?",(job,)).fetchone()[0])
        store.init(self.f.path,self.now+1)
        self.assert_visible(job,False)
        with self.lab.write() as db:
            for who,key,query in ((checks.AUTHOR,note,"replication"),(self.f.boss,linked,"Indigo")):
                member=store.member(db,who)
                matches=org_knowledge.search(db,query,member_id=who,sector=member["sector"])
                self.assertNotIn(key,{m["id"] for m in matches})
                self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=?",(key,)).fetchone())
                self.assertNotIn(key,{n["id"] for n in self.f.offer(db,who)[0].get("memory",[])})
            cloud_memory.check_stores(db,checks.AUTHOR,self.now+1)
            self.assertFalse(db.execute("SELECT 1 FROM org_member_stores WHERE actor=?",(checks.AUTHOR,)).fetchone())

    def test_changing_an_alias_does_not_retire_a_separate_reference_to_the_original(self):
        with self.lab.write() as db:
            ctx=self.lab.runs(db)
            alias,_=self.accepted(db,ctx)
            direct,_=self.accepted(db,ctx,(1,3))
            db.execute("UPDATE org_compute SET output='[1.5]' WHERE id=2")
        self.assert_visible(alias,False)
        self.assert_visible(direct,True)

    def test_old_invalidation_is_filtered_on_read_then_migrated_once(self):
        with self.lab.write() as db:
            job,note=self.accepted(db,self.lab.runs(db))
            db.execute("DROP TRIGGER org_retire_trial_result")
            db.execute("UPDATE org_compute SET output='[1.5]' WHERE id=3")
            self.assertIsNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=?",(note,)).fetchone()[0])
        self.assert_visible(job,False)
        with self.lab.write() as db:
            org_quality.install(db)
            self.assertIsNotNone(db.execute("SELECT withdrawn_at FROM org_notes WHERE id=?",(note,)).fetchone()[0])
            changes=db.total_changes
            org_quality.install(db)
            self.assertEqual(db.total_changes,changes)

    def test_changed_command_receipt_after_acceptance_requires_a_new_verification(self):
        with self.lab.write() as db:
            job=self.f.launch(db,choice=dict(checks.TASK,kind="check",helpers=0))
            self.f.finish(db,job,helpers=0)
            db.execute("UPDATE org_sessions SET commands=2 WHERE id=?",(job,))
            org_quality.checks(db,job,(1,0))
            self.assertEqual(self.f.review(db,checks.vote(job)),"pending")
            org_quality.checks(db,job,(0,0))
            self.assertEqual(self.f.review(db,checks.vote(job)),"met")
            proof=org_reviews._proof(db,checks.AUTHOR)
            self.assertTrue(org_reviews._advance(db,store.member(db,checks.AUTHOR),self.f.boss,self.now,proof,"Reviewed."))
            org_quality.checks(db,job,[0,0])
            self.assertEqual(org_reviews.level(db,checks.AUTHOR),1)
        self.assert_visible(job,True)
        with self.lab.write() as db:
            org_quality.checks(db,job,(0,None))
            self.assertEqual(org_reviews.level(db,checks.AUTHOR),0)
            org_quality.checks(db,job,(0,0))
            self.assertEqual(org_reviews.level(db,checks.AUTHOR),0)
            self.assertTrue(org_reviews._evidence(db,checks.AUTHOR)["reassessment"])
        self.assert_visible(job,False)

    def _practice_turn(self,change,*,before=False,expected=False):
        from tests.test_org_runtime import OrganizationRuntime
        with self.lab.write() as db:
            job,_=self.accepted(db,self.lab.runs(db))
            author=store.member(db,checks.AUTHOR)
            proof=org_reviews._proof(db,checks.AUTHOR)
            self.assertTrue(org_reviews._advance(db,author,self.f.boss,self.now,proof,"Reviewed."))
        worker=OrganizationRuntime()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        worker.path=self.f.path
        worker.now=self.now
        worker.restart()
        worker.update("UPDATE org_events SET unread=0")
        worker.ask(checks.AUTHOR,"Check this private draft for me.")
        self.assertTrue(worker.tick())
        self.assertEqual(worker.sent[-1]["my_tasks"][0]["id"],job)
        item,=worker.sent[-1]["practice"]
        self.assertEqual(item["id"],proof)
        claim="Indigo. "+item["detail"]

        def mutate():
            with self.lab.write() as db:
                change(db)

        worker.now+=301
        worker.ask(checks.AUTHOR,"Check this private draft for me.")
        hook={"before" if before else "during":mutate}
        self.assertTrue(worker.tick(**hook,report=claim,memory=claim))
        self.assertEqual(len(worker.sent),1 if before else 2)
        if not before:
            self.assertEqual(worker.sent[-1]["practice"],[item])
            self.assertNotIn("my_tasks",worker.sent[-1])
            self.assertFalse(worker.sent[-1]["memory"])
        worker.restart()
        row=worker.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")
        self.assertEqual(tuple(row),("completed" if expected else "interrupted",int(not before)))
        self.assertEqual(bool(worker.rows("SELECT 1 FROM org_events WHERE body=?",claim)),expected)
        self.assertEqual(bool(worker.rows("SELECT 1 FROM org_notes WHERE body=?",claim)),expected)

    def test_practice_correction_before_authorization_stays_unspent(self):
        self._practice_turn(lambda db: db.execute("UPDATE org_compute SET output='1.5' WHERE id=3"),before=True)

    def test_practice_correction_during_reply_discards_progress_and_memory(self):
        self._practice_turn(lambda db: db.execute("UPDATE org_compute SET output='1.5' WHERE id=3"))

    def test_practice_source_withdrawal_during_reply_discards_progress_and_memory(self):
        def withdraw(db):
            source=db.execute("SELECT note FROM org_compute WHERE id=1").fetchone()[0]
            org_knowledge.withdraw(db,source,now=self.now+301)
        self._practice_turn(withdraw)

    def test_practice_keeps_answer_on_feedback_and_unrelated_progress(self):
        def annotate(db):
            db.execute("UPDATE org_compute SET feedback='useful' WHERE id=3")
            for i in range(4):
                org_growth._record(db,self.now+301,checks.AUTHOR,"review",i,"New example","Separate proof.")
        self._practice_turn(annotate,expected=True)

    def test_practice_rechecks_grade_even_if_completed_session_still_visible(self):
        with self.lab.write() as db:
            job,_=self.accepted(db,self.lab.runs(db))
            context,_=self.f.offer(db,checks.AUTHOR)
            inputs=org_lineage.Inputs()
            inputs.prepare(db,self.now,context,[])
            with patch.object(org_evidence,"_resolve",side_effect=AssertionError("No replay on read")):
                self.assertTrue(inputs.current(db,self.now))
                db.execute("UPDATE org_task_outcomes SET receipt='{}' WHERE job=?",(job,))
                self.assertTrue(org_sessions.current(db,[(job,"completed")]))
                self.assertFalse(inputs.current(db,self.now))

    def test_hidden_milestone_is_not_a_dependency_of_unrelated_work(self):
        from studio import org_coordination
        with self.lab.write() as db:
            self.accepted(db,self.lab.runs(db))
            context,_=self.f.offer(db,checks.AUTHOR)
            item,=context["practice"]
            project=org_coordination.create(db,self.now,dict(title="Separate assignment",
                body="Review the diagram.",track="joint"))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('milestone',?,?)",(item["id"],project))
            inputs=org_lineage.Inputs()
            inputs.scope=set()
            inputs.prepare(db,self.now,context,[])
            self.assertFalse(context["practice"])
            db.execute("UPDATE org_compute SET output='1.5' WHERE id=3")
            self.assertTrue(inputs.current(db,self.now))
