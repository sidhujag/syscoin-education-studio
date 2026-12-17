"""One private receipt must not close an independent owner request."""
from unittest import TestCase

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import org_private_records, org_store as store
from tests import test_cloud_infer as worker, test_cloud_provider as http, test_org_attendance as meet
from tests.test_cloud_context import content
from tests.test_org_access import search
from tests.test_org_personal import MEMO
from tests.test_org_personal_worker import save
from tests.test_org_private_notes import LABEL, SAVE, TEXT, edit


def records():
    return org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="delivery")


class PrivateDelivery(TestCase):
    def setUp(self):
        w=self.w=worker.PrivateInference()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.swarm.org_private_records=self.records=records()
        w.replies=[]

    def db(self):
        return store.database(self.w.path,write=True)

    def ask(self,text):
        with self.db() as db:
            return store.event(db,self.w.f.now,"owner","message","Request",text,peer="coordinator",notify=True)

    def reply(self,lookup="",**fields):
        if lookup:
            self.w.replies.append(search(lookup))
        self.w.replies.append(http.response(dict(worker.END,**fields)))
        turns=self.w.send(budget=12,urgent=False)
        self.assertTrue(all(t["status"]=="completed" for t in turns),turns)
        self.assertEqual(len(self.w.replies),len(self.w.wire()))

    def independent(self,source,question,receipt):
        self.w.f.now+=5
        store.init(self.w.path,self.w.f.now)
        with self.db() as db:
            self.assertEqual([x[0] for x in db.execute("SELECT id FROM org_events WHERE unread AND peer_id='coordinator'")],[question])
            message,body=db.execute("""SELECT a.message,e.body FROM org_chat_answers a
                                       JOIN org_events e ON e.id=a.report""").fetchone()
            self.assertEqual(message,source)
            self.assertIn(receipt,body)
            self.assertNotIn("Juniper",body)
            self.assertFalse(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=?",(question,)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%Juniper%'").fetchone())
        self.reply(report="Friday at ten.")
        packet=content(self.w.wire()[-1])
        self.assertEqual([m["id"] for m in packet["messages"]],[question])
        self.assertNotIn("Juniper",str(packet))
        self.assertNotIn(MEMO["identifier"],str(packet))
        with self.db() as db:
            self.assertEqual([tuple(r) for r in db.execute("""SELECT a.message,e.body FROM org_chat_answers a
                JOIN org_events e ON e.id=a.report ORDER BY a.report""")],[(source,body),(question,"Friday at ten.")])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)

    def test_note_first(self):
        source=self.ask("Save a private note. "+TEXT)
        question=self.ask("When is the demo?")
        self.reply(private_question=source,private_note=SAVE,report=TEXT,other_answer=TEXT,memory=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),1)
        self.independent(source,question,"Saved")

    def test_lookup_without_edit(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","note",0,LABEL,TEXT)
        question=self.ask("When is the demo?")
        source=self.ask("Look up my private weekend note.")
        self.reply("@private:note:1",private_question=source,report=TEXT,other_answer=TEXT,memory=TEXT)
        self.assertIn("Juniper",str(self.w.wire()[-1]["input"]))
        self.independent(source,question,"out of chat")

    def test_note_edit(self):
        with self.db() as db:
            self.records.put_note(db,"coordinator","note",0,LABEL,"The original plan.")
        question=self.ask("When is the demo?")
        source=self.ask("Change my private note to "+TEXT)
        self.reply("@private:note:1",private_question=source,private_note=edit(dict(slot="note",revision=1)))
        self.independent(source,question,"Updated")

    def test_label_second(self):
        question=self.ask("When is the demo?")
        source=self.ask("Remember this public account label "+MEMO["identifier"])
        self.reply(private_question=source,personal_account=MEMO,other_answer="Friday at ten.")
        self.independent(source,question,"unverified")

    def test_account_lookup(self):
        with self.db() as db:
            save(db,"coordinator",self.w.f.now)
        source=self.ask("Which address is under Design?")
        question=self.ask("When is the demo?")
        self.reply("@accounts",private_question=source,report=MEMO["identifier"])
        self.independent(source,question,MEMO["identifier"])

    def test_edit_account(self):
        with self.db() as db:
            save(db,"coordinator",self.w.f.now)
        source=self.ask("Rename the Design label to Studio.")
        question=self.ask("When is the demo?")
        self.reply("@accounts",private_question=source,
                   personal_account=dict(MEMO,id=1,revision=1,action="revise",label="Studio"))
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT label,revision FROM org_personal_accounts").fetchone()),("Studio",2))
        self.independent(source,question,"unverified")

    def test_separate_note_and_account_requests_each_get_one_receipt(self):
        account=self.ask("Remember "+MEMO["identifier"])
        note=self.ask("Save a private note. "+TEXT)
        self.reply(private_question=note,private_note=SAVE)
        self.w.f.now+=5
        store.init(self.w.path,self.w.f.now)
        self.reply(personal_account=MEMO)
        self.assertNotIn("Juniper",str(content(self.w.wire()[-1])))
        with self.db() as db:
            rows=db.execute("""SELECT a.message,e.kind FROM org_chat_answers a JOIN org_events e
                              ON e.id=a.report ORDER BY e.id""")
            self.assertEqual([tuple(r) for r in rows],[(note,"private_note"),(account,"personal_account")])
            self.assertEqual(self.records.count(db,"coordinator"),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_personal_accounts").fetchone()[0],1)

    def test_ordinary_question_batch_still_takes_one_turn(self):
        one=self.ask("When is the demo?")
        two=self.ask("Which room?")
        self.reply(private_question=0,report="Friday at ten, in the orchard room.")
        with self.db() as db:
            rows=db.execute("SELECT report,message FROM org_chat_answers ORDER BY message").fetchall()
            self.assertEqual([r[1] for r in rows],[one,two])
            self.assertEqual(rows[0][0],rows[1][0])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)

    def test_dual_action_is_refused(self):
        source=self.ask("Save my private note and remember the account.")
        question=self.ask("When is the demo?")
        self.reply(private_question=source,private_note=SAVE,personal_account=MEMO,other_answer=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),0)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_personal_accounts'").fetchone())
        self.independent(source,question,"separately")

    def test_new_question_during_one_private_reply(self):
        source=self.ask("Save the private note.")
        later=[]
        self.w.after=lambda n:later.append(self.ask("When is the demo?")) if n==1 else None
        self.reply(private_note=SAVE)
        self.independent(source,later[0],"Saved")

    def test_unbound_change_preserves_both_messages(self):
        first=self.ask("When is the demo?")
        second=self.ask("Save my private note.")
        self.reply(private_question=0,private_note=SAVE,other_answer=TEXT)
        with self.db() as db:
            self.assertEqual(self.records.count(db,"coordinator"),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM org_events WHERE unread ORDER BY id")],[first,second])
            self.assertGreater(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],self.w.f.now)


class PrivateMeet(TestCase):
    def test_explicit_leave_and_note_and_an_independent_question(self):
        a=meet.Attendance()
        self.addCleanup(a.doCleanups)
        a.setUp()
        a.join(meet.PEER)
        f=a.f
        f.swarm.org_private_records=records()
        private=f.ask(meet.PEER,"Save my private plan.")
        leave=f.ask(meet.PEER,"Leave the Meet now.")
        later=f.ask(meet.PEER,"When is the demo?")
        self.assertTrue(f.tick(private_question=private,private_note=SAVE,meet_action="leave",
                               meet_request=leave,meet_status=False,other_answer=TEXT))
        self.assertEqual(a.view(meet.PEER)["state"],"leaving")
        self.assertEqual([r[0] for r in f.rows("SELECT id FROM org_events WHERE unread AND peer_id=?",meet.PEER)],[later])
        rows=f.rows("SELECT a.message,e.kind,e.body FROM org_chat_answers a JOIN org_events e ON e.id=a.report")
        self.assertEqual({k:kind for k,kind,_ in rows},{leave:"progress",private:"private_note"})
        self.assertFalse(any("Juniper" in body for _,_,body in rows))

    def test_status_without_an_id_cannot_claim_an_unrelated_dm(self):
        a=meet.Attendance()
        self.addCleanup(a.doCleanups)
        a.setUp()
        a.join(meet.PEER)
        f=a.f
        private=f.ask(meet.PEER,"Remember my account label and confirm attendance.")
        later=f.ask(meet.PEER,"When is the demo?")
        self.assertTrue(f.tick(private_question=private,personal_account=MEMO,meet_action="none",
                               meet_request=0,meet_status=True))
        self.assertEqual(f.one("SELECT message FROM org_chat_answers")[0],private)
        self.assertEqual(f.one("SELECT id FROM org_events WHERE unread AND peer_id=?",meet.PEER)[0],later)
