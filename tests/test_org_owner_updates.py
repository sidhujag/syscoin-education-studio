"""Historical owner update receipt and current read permissions, without model execution."""
import json
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import cloud_view, org_chat, org_decisions, org_dialogue, org_store, org_work
from tests import historical_workspace_fixture as runtime

NEWS="We reproduced the missing Spanish caption on two phones."


def update(text=NEWS,**extra):
    return dict(to="owner",subject="Caption review",body=text,**extra)


class PrivateUpdates(TestCase):
    def setUp(self):
        self.f=f=runtime.History()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def save_work(self, actor, spec):
        """Explicitly reconstruct a past stored revision (never run a provider)."""
        f=self.f
        with org_store.database(f.path,write=True) as db:
            return org_work.save(db,f.now,org_store.member(db,actor),
                org_work.prepare(dict(code="",fixture="",revision_of=0) | spec,None),[])

    def record(self, actor="coordinator", messages=None, *, deliverable=None, reports=()):
        """Seed exact historical update rows; no implicit report/decision/hosted turn."""
        f=self.f
        f.now+=600
        work=None
        if deliverable:
            # The old receipt has explicit revision links; current reads must
            # never resolve an old attachment to new data.
            spec=dict(code="",fixture="",revision_of=0)
            spec.update(deliverable)
            work=self.save_work(actor,spec)
        with org_store.database(f.path,write=True) as db:
            who=org_store.member(db,actor)
            context=org_brain.prepare(db,who,[],f.now)[0]
            return [org_chat.owner_update(db,f.now,who,context,message,work,reports=reports)
                    for message in ([update()] if messages is None else messages)]

    def record_report(self, actor, body, *, question=None, decision=False, title="Caption review", work=None):
        """Create the known archived event and its explicit exact associations."""
        f=self.f
        with org_store.database(f.path,write=True) as db:
            event=org_store.event(db,f.now,actor,"owner" if decision else "progress",title,body,
                                  attention=decision,work_id=work)
            if question:
                org_chat.answer(db,actor,event,[dict(id=question,body="Recorded question")])
                db.execute("UPDATE org_events SET unread=0 WHERE id=?",(question,))
            if decision:
                org_decisions.direct(db,f.now,event,dict(messages=[]),dict(signal="owner",report=body))
            return event

    def notes(self):
        return self.f.rows("SELECT id,body FROM org_events WHERE kind='owner_update' ORDER BY id")

    def test_fyi_is_private_durable_and_requires_no_answer(self):
        f=self.f
        self.record()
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
        f.request.assert_not_called()

    def test_read_does_not_trigger_reminders_and_does_not_clear_newer_updates(self):
        f=self.f
        self.record("engineering")
        first=self.notes()[0][0]
        self.record("engineering",[update("Two tests passed.")])
        self.record("engineering",[update("Progress without a new result.")])
        self.assertEqual(len(self.notes()),2)
        with org_store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(thread="dm:engineering",through=first))
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],1)
        f.restart()
        self.record("engineering",[update(NEWS.swapcase().replace(" ","  "))])
        self.assertEqual(len(self.notes()),2)
        self.record("engineering",[update("The Spanish caption passed on a third phone.")])
        self.assertEqual(len(self.notes()),3)
        f.request.assert_not_called()

    def test_duplicate_update_does_not_overwrite_a_real_owner_answer(self):
        self.record()
        question=self.f.ask("coordinator","Who checked the caption?")
        self.record_report("coordinator","The translation lead checked it.",question=question)
        self.assertEqual(len(self.notes()),1)
        self.assertEqual(self.f.one("""SELECT e.body FROM org_chat_answers a JOIN org_events e
            ON e.id=a.report WHERE a.message=?""",question)[0],"The translation lead checked it.")

    def test_read_reply_cannot_return_as_a_reformatted_update(self):
        f=self.f
        question=f.ask("engineering","What did the team reproduce?")
        report=self.record_report("engineering",NEWS,question=question)
        with org_store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(thread="dm:engineering",through=report))
        f.restart()
        self.record("engineering",[update(NEWS.swapcase().replace(" ","  "))])
        self.assertEqual(self.notes(),[])
        with org_store.database(f.path) as db:
            self.assertEqual(org_chat.inbox(db,f.now)["unread"],0)

    def test_approval_stays_open_even_after_reading_the_update(self):
        f=self.f
        question="May I publish the approved glossary?"
        self.record("marketing")
        self.record_report("marketing",question,decision=True,title="Glossary")
        f.restart()
        with org_store.database(f.path,write=True) as db:
            key=self.notes()[0][0]
            org_chat.seen(db,dict(thread="dm:marketing",through=key))
            decision,=org_decisions.owner_requests(db,f.now)
            self.assertEqual(decision["question"],question)
            self.assertEqual([item["kind"] for item in org_chat.inbox(db,f.now)["latest"]],["decision"])

    def test_coaching_reply_cannot_be_redirected_to_owner(self):
        f=self.f
        with org_store.database(f.path,write=True) as db:
            key=org_store.event(db,f.now,"coordinator","coach","Caption testing","What would help?",peer="engineering")
        self.record("engineering",[update(check_in=key)])
        self.assertFalse(self.notes())

    def test_no_update_without_an_explicit_manager_message(self):
        self.record(messages=[])
        self.record("engineering",[update("Please connect an inbox provider for our team.")])
        self.record("rpc")
        self.assertFalse(self.notes())

    def test_new_owner_question_is_not_marked_answered_by_an_independent_update(self):
        self.f.ask("coordinator","When can I check the fix?")
        self.record()
        self.assertEqual(len(self.notes()),1)
        self.assertTrue(self.f.one("SELECT unread FROM org_events WHERE kind='message' AND member_id='owner'")[0])
        self.assertFalse(self.f.rows("SELECT * FROM org_chat_answers"))
