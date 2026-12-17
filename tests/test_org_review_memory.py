"""Offline task results and their dependent, separately withdrawable learning."""
from unittest import TestCase

from studio import org_capacity, org_knowledge, org_perspective, org_store as store
from tests import test_org_quality as q, test_org_runtime as scripted


IDLE=dict(kind="",title="",brief="",helpers=0,cents=0,targets=[],verify="")
FACT="Red v12 returned a block hash."
NOTE=FACT+" Track that result for the compatibility table."
LESSON="Recheck Red v12 before the next release."


def view(source):
    return dict(kind="insight",subject="Review plan",thought="Keep a separate checklist.",
                why="The examples use distinct criteria.",confidence="likely",
                attention="active",evidence=source,replaces=0)


class ReviewMemory(TestCase):
    def setUp(self):
        f=self.f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.tasks=q.Quality()
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
            self.tasks.configure(db,f.swarm.org_api_model)
            self.boss=store.member(db,q.AUTHOR)["parent_id"]

    def result(self,actor=q.AUTHOR):
        with store.database(self.f.path,write=True) as db:
            job=self.tasks.launch(db,actor)
            return job,self.tasks.finish(db,job)

    def turn(self,actor,request="",**fields):
        f=self.f
        f.restart()
        f.swarm.org_cloud_engineering=True
        f.swarm.org_parallelism=2
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        f.update("UPDATE org_minds SET next_at=0 WHERE id=?",actor)
        if request:
            f.ask(actor,request)
        self.assertTrue(f.tick(after=10,**dict(dict(task=IDLE),**fields)))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        return f.sent[-1]

    def withdraw(self,source):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=self.f.now+1))

    def active(self,text):
        return bool(self.f.rows("""SELECT id FROM org_notes WHERE body=? AND withdrawn_at IS NULL
                                   AND superseded_by IS NULL""",text))

    def test_review_withdrawal_reaches_cold_manager_and_team_recall(self):
        job,source=self.result()
        self.turn(self.boss,"Review task #1.",quality=q.vote(job),memory=NOTE,team_lesson=LESSON)
        self.assertEqual(self.f.one("SELECT status FROM org_quality")[0],"met")
        query="Which Red v12 compatibility check is next?"
        manager=self.turn(self.boss,query)["memory"]
        staff=self.turn("auxpow",query)["memory"]
        self.assertIn(NOTE,str(manager))
        self.assertIn(LESSON,str(staff))
        self.assertNotIn(NOTE,str(staff))
        self.withdraw(source)
        for actor in (self.boss,"auxpow"):
            self.assertNotIn("Red v12",str(self.turn(actor,query)["memory"]))
        self.assertFalse(self.active(NOTE))
        self.assertFalse(self.active(LESSON))

    def test_superseding_original_hides_old_interpretations_only(self):
        job,source=self.result()
        self.turn(self.boss,quality=q.vote(job),memory=NOTE,team_lesson=LESSON)
        with store.database(self.f.path,write=True) as db:
            revised=org_knowledge.supersede(db,source,now=self.f.now+1,title="Correction",
                body="Red v12 failed independent verification.",source="New trial")
        self.assertFalse(self.active(NOTE))
        self.assertFalse(self.active(LESSON))
        self.assertNotIn(FACT,str(self.turn(self.boss,"What was the Red result?")["memory"]))
        self.assertIn(revised,[n["id"] for n in self.turn(q.AUTHOR,"Red verification?")["memory"]])

    def test_only_the_selected_review_is_an_implicit_source(self):
        first,unrelated=self.result("auxpow")
        second,source=self.result()
        packet=self.turn(self.boss,quality=q.vote(second),memory=NOTE,team_lesson=LESSON)
        self.assertCountEqual([v["task_id"] for v in packet["quality_inbox"]],[first,second])
        self.withdraw(unrelated)
        self.assertTrue(self.active(NOTE))
        self.assertTrue(self.active(LESSON))
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))
        self.assertFalse(self.active(LESSON))

    def test_named_results_in_one_packet_can_be_withdrawn_separately(self):
        first,one=self.result("auxpow")
        second,two=self.result()
        detail=f"Task #{second} produced an example."
        lesson=f"Task #{first} needs a repeat."
        packet=self.turn("coordinator",f"Compare task #{first} and task #{second}.",
                         memory=detail,team_lesson=lesson)
        self.assertCountEqual([t["id"] for t in packet["requested_tasks"]],[first,second])
        self.withdraw(one)
        self.assertFalse(self.active(lesson))
        self.assertTrue(self.active(detail))
        self.withdraw(two)
        self.assertFalse(self.active(detail))

    def test_withdrawal_during_review_never_pins_a_stale_answer(self):
        job,source=self.result()
        self.turn(self.boss,quality=q.vote(job),memory=NOTE,team_lesson=LESSON,
                  during=lambda:self.withdraw(source))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_notes WHERE body IN (?,?)",NOTE,LESSON))

    def test_thought_can_cite_a_different_visible_review(self):
        first,source=self.result("auxpow")
        second,other=self.result()
        self.turn(self.boss,quality=q.vote(second),memory=view(f"task:{first}"),team_lesson=LESSON)
        self.withdraw(other)
        self.assertFalse(self.active(LESSON))
        with store.database(self.f.path) as db:
            change,=org_perspective.changes(db,self.boss,self.f.now+2)
            self.assertEqual(change["source"],f"Task #{first}")
        self.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_perspective.changes(db,self.boss,self.f.now+2))

    def test_message_evidence_stays_independent_of_simultaneous_review(self):
        job,source=self.result()
        message=self.f.ask(self.boss,"Keep a separate checklist.")
        self.turn(self.boss,quality=q.vote(job),memory=view(f"message:{message}"),team_lesson=LESSON)
        self.withdraw(source)
        self.assertFalse(self.active(LESSON))
        with store.database(self.f.path) as db:
            change,=org_perspective.changes(db,self.boss,self.f.now+2)
            self.assertIn("Private message",change["source"])

    def test_literal_finding_also_retires_when_thought_cites_the_request(self):
        job,source=self.result()
        message=self.f.ask(self.boss,"What did you observe?")
        thought=dict(view(f"message:{message}"),thought=NOTE)
        self.turn(self.boss,quality=q.vote(job),memory=thought)
        with store.database(self.f.path) as db:
            self.assertEqual(len(org_perspective.changes(db,self.boss,self.f.now)),1)
        self.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_perspective.changes(db,self.boss,self.f.now+2))

    def test_deduplication_does_not_adopt_old_notes_as_new_derivatives(self):
        job,source=self.result()
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,self.boss)
            for scope,kind,body,origin in (("personal","note",NOTE,"Personal reflection"),
                                           ("team","lesson",LESSON,"Team review")):
                store.remember(db,self.f.now+10,self.boss,scope,who,kind,"Checked an example",body,origin)
        self.turn(self.boss,quality=q.vote(job),memory=NOTE,team_lesson=LESSON)
        self.withdraw(source)
        self.assertTrue(self.active(NOTE))
        self.assertTrue(self.active(LESSON))

    def test_deferred_review_does_not_bind_unrelated_notes(self):
        _,source=self.result()
        unrelated="Bring paper to the editorial meeting."
        wait=q.vote(0,outcome="",reason="",complete=False,evidence=[])
        self.turn(self.boss,"Prepare for the editorial meeting.",quality=wait,memory=unrelated)
        self.withdraw(source)
        self.assertTrue(self.active(unrelated))

    def test_completed_result_reaches_author_and_requesting_coordinator(self):
        job,source=self.result()
        self.assertEqual(self.turn(q.AUTHOR,memory=NOTE)["my_tasks"][0]["id"],job)
        packet=self.turn("coordinator",f"Check task #{job}.",memory=NOTE,team_lesson=LESSON)
        self.assertEqual(packet["requested_tasks"][0]["id"],job)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_notes WHERE body=?",NOTE)[0],2)
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))
        self.assertFalse(self.active(LESSON))

    def test_author_retry_binds_the_original_after_return_was_already_read(self):
        job,source=self.result()
        self.turn(q.AUTHOR)
        decision=q.vote(job,outcome="revise",route="helpers",complete=False,cents=15,evidence=q.EVIDENCE[:1])
        self.turn(self.boss,quality=decision)
        packet=self.turn(q.AUTHOR,task=dict(q.TASK,followup=job,cents=10,brief="Check the manuals."),memory=NOTE)
        self.assertNotIn("my_tasks",packet)
        self.assertEqual(packet["quality_followup"][0]["task_id"],job)
        self.assertTrue(self.active(NOTE))
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))

    def test_explicit_reference_to_an_open_task_survives_only_while_current(self):
        job,source=self.result()
        wait=q.vote(0,outcome="",reason="",complete=False,evidence=[])
        self.turn(self.boss,f"Check task #{job}.",quality=wait,memory=NOTE)
        self.assertTrue(self.active(NOTE))
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))

    def test_verified_milestone_carries_the_original_result(self):
        job,source=self.result()
        self.turn(self.boss,quality=q.vote(job))
        key=self.f.one("SELECT id FROM org_milestones WHERE kind='verified'")[0]
        self.turn(q.AUTHOR,memory=view(f"milestone:{key}"))
        with store.database(self.f.path) as db:
            self.assertTrue(org_perspective.changes(db,q.AUTHOR,self.f.now))
        self.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_perspective.changes(db,q.AUTHOR,self.f.now+2))

    def test_explicit_lesson_influence_is_transitive_but_recall_alone_is_not(self):
        job,source=self.result()
        self.turn(self.boss,quality=q.vote(job),team_lesson=LESSON)
        key=self.f.one("SELECT id FROM org_notes WHERE kind='lesson'")[0]
        independent="Print next week's checklist."
        for actor,body,origin in (("auxpow",NOTE,key),("zk-research",independent,0)):
            packet=self.turn(actor,"Which Red version?",memory=body,
                             focus=dict(step="Check the version.",inspired_by=origin,feeling="curious"))
            self.assertIn(LESSON,str(packet["memory"]))
            self.assertNotIn("my_tasks",packet)
        self.assertTrue(self.active(NOTE))
        self.withdraw(source)
        self.assertFalse(self.active(NOTE))
        self.assertTrue(self.active(independent))
