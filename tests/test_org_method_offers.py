"""Check guide advice in real worker turns even if no managed task is requested."""
from unittest import TestCase

from studio import org_quality
from tests import test_org_method_cases as cases, test_org_quality as q, test_org_runtime as runtime


QUESTION = "Which baseline is available for this check?"
CLAIM = "The approved baseline is Word counts, guide #1 revision 1."
SKIP = dict(kind="",title="",brief="",helpers=0,cents=0,verify="",targets=[],effort="")


class MethodOffers(TestCase):
    def setUp(self):
        self.m = cases.Methods()
        self.addCleanup(self.m.doCleanups)
        self.m.setUp()

    def restart(self, f):
        f.restart()
        f.swarm.org_cloud_engineering=True
        f.swarm.org_api_model=q.ASTRA
        f.update("UPDATE org_api_start SET model=?",q.ASTRA)

    def worker(self):
        m = self.m
        m.db.commit()
        f = runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.path,f.now = m.g.t.path,q.NOW+20
        self.restart(f)
        return f

    def withdraw(self, when, *, choose=False, group=False):
        grant = q.assigned(self.m.db) if choose else {}
        f = self.worker()
        if group:
            name = f.one("SELECT name FROM org_members WHERE id=?",q.AUTHOR)[0]
            room = f.owner_action("create_group",title="Check",members=[q.AUTHOR,"marketing"])["group_id"]
            message = f.owner_action("group_message",group_id=room,revision=1,body=f"@{name} {QUESTION}")["event_id"]
        else:
            message = f.ask(q.AUTHOR,QUESTION)

        def revoke():
            self.m.g.t.now=f.now
            self.m.g.card("withdraw",1)
            self.m.db.commit()

        task = self.m.task(effort="",helpers=0,**grant) if choose else dict(SKIP,method="")
        reply = dict(group_reply=CLAIM) if group else {}
        self.assertTrue(f.tick(task=task,report=CLAIM,memory=CLAIM,**reply,**{when:revoke}))
        self.assertEqual(len(f.sent),int(when=="during"))
        if f.sent:
            self.assertEqual(f.sent[0]["method_choices"],[dict(method=cases.BASE,phase="baseline",title="Word counts")])
        self.assertEqual(tuple(f.one("SELECT member_id,status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         (q.AUTHOR,"interrupted",int(when=="during")))
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))
        self.assertFalse(f.rows("SELECT 1 FROM org_notes WHERE instr(body,?)",CLAIM))
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE instr(body,?)",CLAIM))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message))
        self.restart(f)
        idle = dict(SKIP,scope_id=0,scope_revision=0) if choose else SKIP
        self.assertTrue(f.tick(after=301,task=idle,report="No current baseline."))
        self.assertNotIn("method_choices",f.sent[-1])
        self.assertEqual(len(f.rows("SELECT 1 FROM org_chat_answers WHERE message=?",message)),1)
        self.assertFalse(f.rows("SELECT id FROM org_sessions"))

    def test_before_advice(self):
        self.withdraw("before")

    def test_during_advice(self):
        self.withdraw("during")

    def test_during_group_advice(self):
        self.withdraw("during",group=True)

    def test_before_task(self):
        self.withdraw("before",choose=True)

    def test_during_task(self):
        self.withdraw("during",choose=True)

    def test_current_selection_queues_the_offered_baseline(self):
        grant = q.assigned(self.m.db)
        f = self.worker()
        f.ask(q.AUTHOR,QUESTION)
        self.assertTrue(f.tick(task=self.m.task(effort="",helpers=0,**grant)))
        self.assertEqual(tuple(f.one("SELECT state,artifact FROM org_sessions JOIN org_method_cases ON job=id")),
                         ("queued",cases.BASE))

    def test_revised_candidate_invalidates_advice_even_if_baseline_stays(self):
        m = self.m
        m.revise()
        context,_ = m.offer()
        self.assertTrue(org_quality.current(m.db,context,q.NOW))
        m.g.card("trial_revision",2,summary="Recheck the next revision.")
        self.assertIn(cases.BASE,m.choices())
        self.assertNotIn(cases.TRIAL,m.choices())
        self.assertFalse(org_quality.current(m.db,context,q.NOW))

    def test_newer_guides_do_not_retire_an_eligible_offer_or_retarget_selection(self):
        m = self.m
        grant = q.assigned(m.db)
        context,schema = m.offer()
        for key in (2,3):
            m.g.card("share",0,title=f"Second method {key}")
            m.g.adopt(1,artifact=f"guide:{key}/v:1")
        q.NOW = m.g.t.now
        self.assertNotIn(cases.BASE,m.choices())
        self.assertTrue(org_quality.current(m.db,context,q.NOW))
        job = m.f.launch(m.db,choice=m.task(**grant),prior=(context,schema))
        self.assertEqual(m.db.execute("SELECT artifact FROM org_method_cases WHERE job=?",(job,)).fetchone()[0],
                         cases.BASE)
