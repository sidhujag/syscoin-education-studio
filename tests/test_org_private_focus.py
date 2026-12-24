"""Read historical personal steps without giving Studio new private work."""
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import cloud_memory, cloud_voice, org_knowledge, org_lineage, org_perspective, org_spoken
from studio import org_store as store
from tests import test_org_review_memory as review


STEP="Check the Red result against another client. "+review.FACT


class PrivateFocus(TestCase):
    def setUp(self):
        self.t=t=review.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=t.f
        self.manager=self.f.one("SELECT parent_id FROM org_members WHERE id=?",t.boss)[0]

    def attributed(self):
        t=self.t
        job,source=t.result()
        ctx=t.reviewed(job)
        with store.database(self.f.path,write=True) as db:
            before=db.execute("SELECT max(id) FROM org_notes").fetchone()[0]
            note=t.note(db,review.NOTE)
            org_perspective.link_results(db,ctx,dict(quality=review.q.vote(job),memory=review.NOTE),
                                         before,note,None,None)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                        VALUES(?,1,?,?,'fixture','completed')""",(t.boss,self.f.now,self.f.now+60)).lastrowid
            db.execute("UPDATE org_minds SET focus=? WHERE id=?",(STEP,t.boss))
            org_perspective.influence(db,t.boss,turn,self.f.now,
                                      dict(step=STEP,inspired_by=note,feeling="curious"),
                                      [("note",note,"full")])
        return source,note

    def private_views(self,actor,expected):
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,actor)
            self.assertEqual(cloud_memory.identity(db,who,self.f.now+2,private=True).get("focus"),expected)
            self.assertNotIn("focus",cloud_voice._status(db,who,self.f.now+2)["member"])

    def test_historical_team_contact_does_not_expose_private_focus(self):
        self.attributed()
        with store.database(self.f.path) as db:
            packet=org_brain.prepare(db,store.member(db,self.manager),{},self.f.now+2)[0]
            person,=[r for r in packet["contacts"] if r["id"]==self.t.boss]
            self.assertNotIn("focus",person)
            self.assertNotIn(STEP,str(packet))
        self.private_views(self.t.boss,STEP)

    def test_withdrawal_follows_explicit_credit_and_stays_with_the_actor(self):
        source,_=self.attributed()
        self.f.update("UPDATE org_minds SET focus=? WHERE id='marketing'",STEP)
        self.private_views(self.t.boss,STEP)
        self.t.withdraw(source)
        self.private_views(self.t.boss,None)
        self.private_views("marketing",STEP)

    def test_direct_note_withdrawal_allows_a_fresh_independent_step(self):
        _,note=self.attributed()
        self.t.withdraw(note)
        self.private_views(self.t.boss,None)
        other="Arrange the conference."
        self.f.update("UPDATE org_minds SET focus=? WHERE id=?",other,self.t.boss)
        self.private_views(self.t.boss,other)

    def test_correction_retires_the_old_step_and_invalidates_exact_source_watch(self):
        source,_=self.attributed()
        with store.database(self.f.path,write=True) as db:
            inputs=org_lineage.Inputs()
            self.assertEqual(inputs.focus(db,self.f.now,store.member(db,self.t.boss)),STEP)
            self.assertTrue(inputs.current(db,self.f.now))
            org_knowledge.supersede(db,source,now=self.f.now+1,title="Correction",
                                    body="Red v12 failed verification.",source="Second trial")
            self.assertFalse(inputs.current(db,self.f.now+1))
        self.private_views(self.t.boss,None)
