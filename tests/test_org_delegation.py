"""A manager delegates one private Studio brief to a direct report."""
from unittest import TestCase

from studio import attention
from tests import test_org_coordination as coordination, test_org_runtime as turns, test_org_source as sources


class Delegation(TestCase):
    def setUp(self):
        self.team = coordination.Coordination()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()
        self.r = self.team.r
        self.editor = self.team.call("add",member_id="marketing",rank="staff",role="Workshop editor")["member_id"]
        self.r.update("UPDATE org_events SET unread=0 WHERE kind='hire'")
        self.due = self.r.now+4200
        self.r.update("UPDATE org_minds SET next_at=? WHERE id=?",self.due,self.editor)

    def delegate(self, *, source=None, child=False):
        self.team.create("marketing",**(source or {}))
        self.team.turn("coordinator",lead="marketing",status="active")
        if child:
            self.r.tick(after=6,project=dict(action="create",id=0,lead_id=self.editor,status="active",
                        title="Draft a schedule",body=sources.QUOTE))
            self.team.turn("marketing",note="Waiting for the schedule.")
        else:
            self.team.turn("marketing",messages=[turns.mail(self.editor,"Check the venue hours.")])
        self.assertEqual(self.r.one("SELECT count(*) FROM org_events WHERE unread AND peer_id=?",self.editor)[0],1)

    def test_cancel_restores_only_the_displaced_deadline(self):
        self.delegate()
        self.team.decide("archive")
        self.r.restart()
        self.assertEqual(self.r.one("SELECT next_at FROM org_minds WHERE id=?",self.editor)[0],self.due)
        self.assertFalse(self.r.tick(after=15))
        self.assertEqual(self.r.usage()["calls"],2)
        self.assertTrue(self.r.tick(after=self.due-self.r.now))
        self.assertEqual(self.r.sent[-1]["you"]["id"],self.editor)
        self.assertFalse(self.r.sent[-1]["messages"])

    def test_unrelated_owner_message_still_wakes_the_editor(self):
        self.delegate(source=self.team.source())
        self.team.call("message",member_id=self.editor,body="Review the gallery.")
        self.team.decide("archive")
        self.r.restart()
        self.assertTrue(self.r.tick(after=6))
        self.assertEqual([m["body"] for m in self.r.sent[-1]["messages"]],["Review the gallery."])

    def test_archiving_one_manual_brief_preserves_the_other_invitation(self):
        self.delegate()
        self.team.create("marketing",title="Independent task")
        self.team.turn("coordinator",key=2,lead="marketing",status="active")
        self.team.decide("archive")
        self.r.restart()
        view = self.team.turn("marketing",key=2,deliverable=turns.BRIEF)
        self.assertEqual([m["project_id"] for m in view["messages"]],[2])
        self.assertEqual(self.team.item(2)["phase"],"check_marketing")

    def test_manual_archive_before_dispatch(self):
        self.delegate()
        self.r.tick(after=6,before=lambda:self.team.decide("archive"))
        self.assertEqual(len(self.r.sent),2)
        self.assertEqual(tuple(self.r.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",0))

    def test_manual_correction_during_reply_keeps_only_usage(self):
        self.delegate()
        self.r.tick(after=6,during=lambda:self.team.decide("return",body="Change the venue."),
                    deliverable=turns.BRIEF,messages=[turns.mail("marketing","Previous venue confirmed.")])
        self.assertEqual(tuple(self.r.one("""SELECT status,charged,input_tokens,output_tokens
                     FROM org_turns ORDER BY id DESC LIMIT 1""")),("interrupted",1,*turns.USAGE))
        self.assertEqual(self.r.one("SELECT count(*) FROM org_work")[0],0)
        self.assertFalse(self.r.rows("SELECT id FROM org_events WHERE unread AND peer_id='marketing'"))

    def test_held_child_resumes_once_with_its_original_scope(self):
        source = self.team.source()
        self.delegate(source=source,child=True)
        item = attention.enqueue(self.r.path,event_key="release",title="Review",body="Verify this.",
                    category="release_authority",run_id=source["source_id"],mode="openai")
        self.r.restart()
        self.r.tick(after=6)
        self.assertNotIn(sources.QUOTE,str(self.r.sent[-1]))
        self.assertFalse(self.r.sent[-1]["projects"])
        self.assertEqual(self.r.one("SELECT count(*) FROM org_held_events")[0],1)
        attention.act(self.r.path,item,"resolve")
        self.r.restart()
        self.assertTrue(self.r.tick(after=20,deliverable=turns.BRIEF))
        self.assertEqual(self.r.sent[-1]["projects"][0]["body"],sources.QUOTE)
        self.assertEqual(self.r.one("SELECT project_id FROM org_brief_links WHERE family='work' AND ref=1")[0],1)
        self.assertFalse(self.r.tick(after=20))

    def test_archived_child_absent_on_later_turn(self):
        self.delegate(source=self.team.source(),child=True)
        self.team.decide("archive")
        self.team.call("message",member_id=self.editor,body="Review your desk.")
        self.r.restart()
        self.r.tick(after=6)
        self.assertNotIn(sources.QUOTE,str(self.r.sent[-1]))
        self.assertFalse(self.r.sent[-1]["projects"])

    def test_successor_does_not_receive_a_held_child_title(self):
        source = self.team.source()
        self.delegate(source=source,child=True)
        successor = self.team.call("retire",member_id=self.editor,replace=True,body="Transfer the schedule.")["member_id"]
        self.r.update("UPDATE runs SET status='failed' WHERE id=?",source["source_id"])
        self.r.restart()
        self.assertTrue(self.r.tick(after=6))
        view = self.r.sent[-1]
        self.assertEqual(view["you"]["id"],successor)
        self.assertNotIn("Draft a schedule",str(view))
        self.assertNotIn(sources.QUOTE,str(view))
        self.assertFalse(view["projects"])

    def test_stopped_standup_withholds_the_held_child_and_preserves_its_invitation(self):
        source = self.team.source()
        self.delegate(source=source,child=True)
        self.team.call("stop")
        self.r.update("UPDATE runs SET status='failed' WHERE id=?",source["source_id"])
        self.team.call("ask",member_id=self.editor,body="What about Project #2?")
        def answer(name, model, context, schema, instructions, *, before_send, **kwargs):
            self.assertEqual(name,"organization_reply")
            before_send()
            self.assertNotIn(sources.QUOTE,str(context))
            self.assertFalse(context["projects"])
            return {"answer":"I need the source to be checked first."},turns.USAGE
        self.r.request.side_effect = answer
        self.assertTrue(self.r.tick(after=6))
        self.assertEqual(self.r.one("SELECT status FROM org_questions")[0],"answered")
        self.assertEqual(self.r.one("SELECT count(*) FROM org_events WHERE unread AND peer_id=?",self.editor)[0],1)
        self.assertFalse(self.r.tick(after=30))
