"""Current private dialogue admission and encrypted storage controls."""
from contextlib import ExitStack
from unittest import TestCase
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import org_personal, org_private_records as records, org_spoken, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from tests.native_signed_checks import stored_text

NOW=1_800_000_000
A,B="rpc","auxpow"
LABEL="Weekend plan"
TEXT="My appointment is at Juniper Hall.\nReserve 0.0025 SYS."
LOGIN=("reddit","unverified-fixture")
OPAQUE=b"synthetic-only-data-Z7gx"


class PrivateNotes(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,now=NOW)
        self.writer=self.enterContext(ExitStack())
        self.db=self.writer.enter_context(store.database(self.path,write=True))
        self.who=store.member(self.db,A)
        self.key=AESGCM.generate_key(bit_length=256)
        self.records=self.reopen()
        self.context=self.question()

    def reopen(self):
        return records.Records(AESGCM(self.key),namespace="sample")

    def question(self,actor=A):
        body="Please check my private note."
        key=store.event(self.db,NOW,"owner","message","Request",body,peer=actor,notify=True)
        return dict(you=dict(id=actor),messages=[dict(id=key,sender="owner",kind="message",body=body)])

    def seed(self):
        self.records.put_credential(self.db,A,"login",0,"Desk account",LOGIN,OPAQUE)
        self.records.put_note(self.db,A,"note",0,LABEL,TEXT)
        self.records.put_note(self.db,B,"note",0,"Other member","Other person's note.")

    def test_new_note_persists_outside_chat_and_notebooks(self):
        self.records.put_note(self.db,A,"note",0,LABEL,TEXT)
        self.writer.close()
        cold=reopen_workspace(self,self.path)
        with store.database(cold) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(self.reopen().read_note(db,A,"note",1),TEXT)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],1)
            persisted=stored_text(db)
            for value in (TEXT,*TEXT.splitlines(),LABEL):
                self.assertNotIn(value,persisted)
                self.assertNotIn(value.encode().hex(),persisted)

    def test_private_admission_rejects_mixed_shared_or_unaddressed_turns(self):
        self.seed()
        for extra in (dict(group_request={}),dict(messages=[]),dict(public=True),dict(shared=True),
                      dict(open_checks=[1]),dict(huddle={}),dict(voice_request=dict(source="Meet")),
                      dict(simulation=True),dict(you=dict(id=B)),dict(team_result={}),
                      dict(group_chats=[dict(posts=[dict(sender=B,body="Hello")])]),
                      dict(messages=self.context["messages"]+[dict(sender=B,kind="handoff",body="Hello")])):
            with self.subTest(fields=list(extra)):
                ctx=dict(self.context,**extra)
                self.assertFalse(org_personal.worker_private(self.db,self.who,ctx,NOW))
        self.db.execute("UPDATE org_events SET unread=0")
        self.assertFalse(org_personal.worker_private(self.db,self.who,self.context,NOW))

    def call(self,channel="Studio call",room=""):
        org_spoken.install(self.db)
        return self.db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
            revision,deployment,room) VALUES(%s,%s,%s,%s,%s,%s,'live',1,'synthetic',%s) RETURNING *""",
            ("offline-"+channel,A,channel,self.who["sector"],NOW,NOW+30,room)).fetchone()

    def test_pending_private_voice_work_expires_at_acknowledgement(self):
        call=self.call()
        request="Save my weekend plan privately."
        from tests.historical_workspace_fixture import voice_note
        note=voice_note(self.db,call,self.who,NOW,"work",request,work=True)
        voice=dict(note=note,source="Studio call",request=request)
        ctx=dict(you=dict(id=A),messages=[],voice_request=voice)
        self.assertTrue(org_personal.worker_private(self.db,self.who,ctx,NOW))
        for altered in (dict(voice,source="Meet"),dict(voice,note=0),dict(voice,request="Other")):
            self.assertFalse(org_personal.worker_private(self.db,self.who,dict(ctx,voice_request=altered),NOW))
        turn=self.db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(%s,1,%s,%s,'fixture','completed') RETURNING id""",(A,NOW,NOW+60)).fetchone()[0]
        self.db.execute("UPDATE org_voice_tools SET seen_turn=%s",(turn,))
        self.assertFalse(org_personal.worker_private(self.db,self.who,ctx,NOW))
