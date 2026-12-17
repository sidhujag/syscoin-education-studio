"""Private, optional updates share the ordinary work turn and chat read cursor."""
import json
from unittest import TestCase

from studio import cloud_view, org_chat, org_decisions, org_dialogue, org_store
from tests import test_org_runtime as runtime


NEWS="We reproduced the missing Spanish caption on two phones."


def update(text=NEWS,**extra):
    return dict(to="owner",subject="Caption review",body=text,**extra)


class PrivateUpdates(TestCase):
    def setUp(self):
        self.f=f=runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def turn(self,actor="coordinator",messages=None,**choice):
        f=self.f
        f.update("UPDATE org_minds SET next_at=CASE WHEN id=? THEN 0 ELSE ? END,review_at=0",
                 actor,f.now+org_store.DAY)
        before=len(f.sent)
        self.assertTrue(f.tick(after=600,messages=[update()] if messages is None else messages,**choice))
        self.assertEqual(len(f.sent),before+1)
        self.assertEqual(f.sent[-1]["you"]["id"],actor)

    def notes(self):
        return self.f.rows("SELECT id,body FROM org_events WHERE kind='owner_update' ORDER BY id")

    def test_fyi_is_private_durable_and_requires_no_answer(self):
        f=self.f
        self.turn()
        f.restart()
        (key,body),=self.notes()
        self.assertEqual(body,NEWS)
        self.assertNotIn(NEWS,json.dumps(cloud_view.snapshot(f.swarm,now=f.now)))
        with org_store.database(f.path,write=True) as db:
            item,=org_chat.history(db,f.now,"dm:coordinator")["items"]
            self.assertEqual((item["id"],item["answers"],item["decision"]),(key,[],0))
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],1)
            self.assertTrue(any(m["text"]==NEWS and m["via"]=="owner DM"
                                for m in org_dialogue.rows(db,"coordinator",f.now)))
            self.assertFalse(any(m["text"]==NEWS for m in org_dialogue.rows(db,"engineering",f.now)))
            org_chat.seen(db,dict(thread="dm:coordinator",through=key))
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],0)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE unread OR attention"))
        self.assertEqual(len(f.sent),1)

    def test_read_does_not_trigger_reminders_and_does_not_clear_newer_updates(self):
        f=self.f
        self.turn("engineering")
        first=self.notes()[0][0]
        self.turn("engineering",[update("Two tests passed.")])
        self.turn("engineering",[update("Progress without a new result.")])
        self.assertEqual(len(self.notes()),2)
        with org_store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(thread="dm:engineering",through=first))
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],1)
        f.restart()
        self.turn("engineering",[update(NEWS.swapcase().replace(" ","  "))])
        self.assertEqual(len(self.notes()),2)
        self.turn("engineering",[update("The Spanish caption passed on a third phone.")])
        self.assertEqual(len(self.notes()),3)

    def test_duplicate_update_does_not_overwrite_a_real_owner_answer(self):
        self.turn()
        question=self.f.ask("coordinator","Who checked the caption?")
        self.turn(report="The translation lead checked it.")
        self.assertEqual(len(self.notes()),1)
        self.assertEqual(self.f.one("""SELECT e.body FROM org_chat_answers a JOIN org_events e
            ON e.id=a.report WHERE a.message=?""",question)[0],"The translation lead checked it.")

    def test_read_reply_cannot_return_as_a_reformatted_update(self):
        f=self.f
        f.ask("engineering","What did the team reproduce?")
        self.turn("engineering",[],report=NEWS)
        with org_store.database(f.path,write=True) as db:
            thread="dm:engineering"
            report=org_chat.history(db,f.now,thread)["items"][-1]["id"]
            org_chat.seen(db,dict(thread=thread,through=report))
        f.restart()
        self.turn("engineering",[update(NEWS.swapcase().replace(" ","  "))])
        self.assertEqual(self.notes(),[])
        with org_store.database(f.path) as db:
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],0)

    def test_approval_stays_open_even_after_reading_the_update(self):
        f=self.f
        question="May I publish the approved glossary?"
        self.turn("marketing",signal="owner",report=question,title="Glossary")
        f.restart()
        with org_store.database(f.path,write=True) as db:
            key=self.notes()[0][0]
            org_chat.seen(db,dict(thread="dm:marketing",through=key))
            decision,=org_decisions.owner_requests(db,f.now)
            self.assertEqual(decision["question"],question)
            self.assertEqual([item["kind"] for item in org_chat.inbox(db,f.now)["latest"]],["decision"])

    def test_coaching_reply_cannot_be_redirected_to_owner(self):
        self.turn(messages=[],management=dict(action="coach",member_id="engineering",
                  reason="What would help with caption testing?"))
        key=self.f.one("SELECT id FROM org_events WHERE kind='coach'")[0]
        self.turn("engineering",[update(check_in=key)])
        self.assertFalse(self.notes())

    def test_no_update_without_an_explicit_manager_message(self):
        self.turn(messages=[])
        self.turn("engineering",[update("Please connect an inbox provider for our team.")])
        self.turn("rpc")
        self.assertFalse(self.notes())

    def test_new_owner_question_during_an_update_is_not_marked_answered(self):
        f=self.f
        self.turn(during=lambda:f.ask("coordinator","When can I check the fix?"))
        self.assertEqual(len(self.notes()),1)
        self.assertTrue(f.one("SELECT unread FROM org_events WHERE kind='message' AND member_id='owner'")[0])
        self.assertFalse(f.rows("SELECT * FROM org_chat_answers"))
