"""Cold hosted turns with a shared scripted inference provider and individual objectives."""
from unittest import TestCase

from studio import cloud_memory, cloud_voice, org_knowledge, org_spoken, org_store as store
from tests import test_org_review_memory as review, test_org_runtime as scripted


STEP = "Check the Red result against another client. " + review.FACT


class PrivateFocus(TestCase):
    def setUp(self):
        t = self.t = review.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f = t.f
        self.manager = self.f.one("SELECT parent_id FROM org_members WHERE id=?",t.boss)[0]

    def attributed(self):
        t = self.t
        job,source = t.result()
        t.turn(t.boss,"Review task #1.",quality=review.q.vote(job),memory=review.NOTE)
        note = self.f.one("SELECT id FROM org_notes WHERE body=?",review.NOTE)[0]
        t.turn(t.boss,"What remains for Red v12?",
               focus=dict(step=STEP,inspired_by=note,feeling="curious"))
        self.assertEqual(tuple(self.f.one("SELECT member_id,origin,step FROM org_influences")),
                         (t.boss,note,STEP))
        return source,note

    def private_views(self,actor,expected):
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            org_spoken.install(db)
            who = store.member(db,actor)
            now = self.f.now+2
            self.assertEqual(cloud_memory.identity(db,who,now,private=True).get("focus"),expected)
            self.assertEqual(cloud_voice._status(db,who,now)["member"].get("focus"),expected)

    def test_activity_and_explicit_work_reach_manager_without_private_plan(self):
        t = self.t
        ask = "Would you check the diagram?"
        t.turn(t.boss,"Prepare a diagram.",focus=STEP,deliverable=scripted.BRIEF,
               messages=[dict(scripted.mail(self.manager,ask),attach_work=-1)])
        packet = t.turn(self.manager)
        person, = [r for r in packet["contacts"] if r["id"]==t.boss]
        self.assertEqual((person["relation"],person["turns"],person["artifacts"]),("direct report",1,1))
        for field in ("pending","signal","last_at","coached_at"):
            self.assertIn(field,person)
        self.assertNotIn("focus",person)
        self.assertNotIn(review.FACT,str(packet))
        self.assertIn(ask,str(packet["messages"]))
        self.assertEqual(packet["my_work"]["inspect"]["body"],scripted.BRIEF["body"])
        self.assertEqual(t.turn(t.boss)["you"]["focus"],STEP)

    def test_withdrawing_a_private_source_does_not_interrupt_manager(self):
        source,_ = self.attributed()
        packet = self.t.turn(self.manager,"What is in progress?",during=lambda:self.t.withdraw(source))
        self.assertNotIn(review.FACT,str(packet))
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")
        self.assertNotIn(review.FACT,str(self.t.turn(self.manager,"Continue.")))

    def test_withdrawal_follows_credit_and_stays_with_the_actor(self):
        source,_ = self.attributed()
        self.t.turn("marketing",focus=STEP)
        self.private_views(self.t.boss,STEP)
        self.t.withdraw(source)
        self.private_views(self.t.boss,None)
        self.private_views("marketing",STEP)
        for actor in (self.t.boss,self.manager):
            self.assertNotIn(review.FACT,str(self.t.turn(actor,"What remains to do?")))

    def test_direct_note_withdrawal_allows_a_fresh_independent_step(self):
        _,note = self.attributed()
        self.t.withdraw(note)
        self.private_views(self.t.boss,None)
        other = "Arrange the conference."
        self.assertFalse(self.t.turn(self.t.boss,focus=other)["you"]["focus"])
        self.private_views(self.t.boss,other)

    def test_correction_retires_the_old_step(self):
        source,_ = self.attributed()
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,source,now=self.f.now+1,title="Correction",
                                      body="Red v12 failed verification.",source="Second trial")
        self.private_views(self.t.boss,None)
        self.assertNotIn(review.FACT,str(self.t.turn(self.t.boss,"What is your next step?")))

    def test_withdrawal_mid_turn_fences_focus_even_if_note_was_not_recalled(self):
        source,note = self.attributed()
        t,f = self.t,self.f
        with store.database(f.path,write=True) as db:
            who = store.member(db,t.boss)
            for n in range(6):
                store.remember(db,f.now+2,"owner","personal",who,"note","Pacific conference",
                               f"Schedule session {n}.","Owner note")
        packet = t.turn(t.boss,"What time is the Pacific conference?",report=STEP,memory=STEP,
                        during=lambda:t.withdraw(source))
        self.assertEqual(packet["you"]["focus"],STEP)
        self.assertNotIn(note,[r.get("id") for r in packet["memory"]])
        self.assertEqual(tuple(f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",1))
        self.assertFalse(t.active(STEP))
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE body=?",STEP))
        self.assertNotIn(review.FACT,str(t.turn(t.boss)))
