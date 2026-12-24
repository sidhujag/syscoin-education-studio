"""Private note discovery, freshness and closed voice scope in local synthetic transactions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import cloud_voice, org_personal, org_private_notes as notes, org_private_records as records
from studio import org_spoken, org_store as store
from tests import seeded_roster


NOW=1_800_000_000
A,B="rpc","auxpow"
LABEL="Weekend plan"
TEXT="My appointment is at Juniper Hall.\nReserve 0.0025 SYS."
SAVE=dict(action="save",label=LABEL,text=TEXT)
LOGIN=("reddit","unverified-fixture")
OPAQUE=b"synthetic-only-data-Z7gx"


def edit(item,*,forget=False,**changes):
    change=dict(slot=item["slot"],revision=item["revision"])
    if forget:
        return dict(change,action="forget")
    return dict(SAVE,action="edit",**change)|changes


def proof():
    return SimpleNamespace(private_views=[],personal_views=[])


class PrivateNotes(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"notes.db"
        seeded_roster.init(self.path,NOW)
        self.db=self.enterContext(store.database(self.path,write=True))
        self.who=store.member(self.db,A)
        self.key=AESGCM.generate_key(bit_length=256)
        self.records=self.reopen()
        self.context=self.question()
        self.schema={"properties":{},"required":[]}

    def reopen(self):
        return records.Records(AESGCM(self.key),namespace="sample")

    def question(self,actor=A):
        body="Please check my private note."
        key=store.event(self.db,NOW,"owner","message","Request",body,peer=actor,notify=True)
        return dict(you=dict(id=actor),messages=[dict(id=key,sender="owner",kind="message",body=body)])

    def offer(self,context=None,**kw):
        return notes.offer(self.db,self.who,self.context if context is None else context,
                           self.schema,NOW,records=self.records,**kw)

    def apply(self,action=SAVE,inputs=None,context=None,**other):
        return notes.apply(self.db,self.who,self.context if context is None else context,
                           dict(private_note=action,**other),NOW,inputs=inputs,records=self.records)

    def lookup(self,query="@private",*,context=None):
        inputs=proof()
        rows=notes.lookup(self.db,self.who,query,inputs,NOW,self.context if context is None else context,
                          records=self.records)["private_notes"]
        return rows,inputs

    def seed(self):
        self.records.put_credential(self.db,A,"login",0,"Desk account",LOGIN,OPAQUE)
        self.records.put_note(self.db,A,"note",0,LABEL,TEXT)
        self.records.put_note(self.db,B,"note",0,"Other member","Other person's note.")
        self.offer()

    def current(self,inputs):
        return notes.current(self.db,NOW,inputs.private_views,records=self.records)

    def summary(self):
        return notes.summary_current(self.db,self.who,self.context,NOW,records=self.records)

    def test_only_note_count_then_labels_then_explicit_body(self):
        self.seed()
        self.assertEqual(self.context["private_note_count"],1)
        self.assertNotIn("private_note",self.schema["required"])
        self.assertNotIn("@private",self.offer(browse=False))
        for spec in self.schema["properties"]["private_note"]["anyOf"][1:]:
            self.assertFalse(spec["additionalProperties"])
            self.assertEqual(set(spec["required"]),set(spec["properties"]))
        with patch.object(self.records,"read_note",side_effect=AssertionError("Unexpected read")):
            menu,inputs=self.lookup()
            self.assertEqual(menu,[dict(slot="note",revision=1,label=LABEL)])
            self.assertTrue(self.current(inputs))
            for q in ("@private:login:1","@private:note:3","@private:note:0","@private:note",
                      "@private:note:01","@private:note:1 extra","@private:rpc:note:1","@notes:note"):
                self.assertEqual(self.lookup(q)[0],[])
        detail,seen=self.lookup("@private:note:1")
        self.assertEqual(detail,[dict(menu[0],text=TEXT)])
        for term in (LABEL,TEXT,"Juniper"):
            self.assertNotIn(term,str((self.context,self.schema,inputs,seen)))
        for term in ("login","Desk account",LOGIN[1],"Z7gx","Other member","Other person's note."):
            self.assertNotIn(term,str((self.context,inputs,menu,detail,seen)))

    def test_new_note_persists_outside_chat_and_notebooks(self):
        self.assertIn("@private",self.offer())
        self.assertEqual(self.context["private_note_count"],0)
        receipt=self.apply()
        self.assertIs(type(receipt),str)
        self.assertFalse(self.summary())
        self.assertNotIn(TEXT,receipt)
        self.assertNotIn(LABEL,receipt)
        self.db.commit()
        seeded_roster.init(self.path,NOW+1)
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            (row,)=notes.lookup(db,self.who,"@private",proof(),NOW+1,self.context,records=self.reopen())["private_notes"]
            detail=notes.lookup(db,self.who,f"@private:{row['slot']}:{row['revision']}",proof(),
                                NOW+1,self.context,records=self.reopen())
            self.assertEqual(detail["private_notes"][0]["text"],TEXT)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_events").fetchone()[0],1)
            for value in (TEXT,LABEL):
                self.assertNotIn(value.encode(),db.serialize())

    def test_one_exact_label_lookup_returns_the_reference_for_edit_and_forget(self):
        self.seed()
        self.assertIn("@private:label:",self.offer())
        with patch.object(self.records,"read_note",wraps=self.records.read_note) as read:
            rows,seen=self.lookup("@private:label:wEeKeNd pLaN")
            read.assert_called_once_with(self.db,A,"note",1)
        row,=rows
        self.assertEqual(row,dict(slot="note",revision=1,label=LABEL,text=TEXT))
        self.assertNotIn(LABEL.casefold(),str(seen).casefold())
        self.assertNotIn(TEXT,str(seen))
        self.assertIs(type(self.apply(edit(row,label="Straße café",text="Sunday."),seen)),str)
        self.assertFalse(self.current(seen))
        self.assertFalse(self.lookup("@private:label:"+LABEL)[0])
        rows,fresh=self.lookup("@private:label:STRASSE CAFE\u0301")
        self.assertEqual(rows,[dict(slot="note",revision=2,label="Straße café",text="Sunday.")])
        self.assertIs(type(self.apply(edit(rows[0],forget=True),fresh)),str)
        self.assertFalse(self.current(fresh))
        self.assertFalse(self.lookup("@private:label:Straße café")[0])

    def test_label_lookup_never_decrypts_near_matches_ambiguous_or_other_kinds(self):
        self.seed()
        self.records.put_note(self.db,A,"duplicate",0,LABEL.upper(),"Second result.")
        with patch.object(self.records,"read_note",side_effect=AssertionError("No unique private note")):
            for label in (LABEL,LABEL.upper(),"Weekend","weekend  plan","Weekend Plan ",
                          " Weekend Plan","Weekend plans","Weekend plan*","Weekend plan:1",
                          "Desk account","Other member","OTP backup",""):
                with self.subTest(label=label):
                    rows,seen=self.lookup("@private:label:"+label)
                    self.assertFalse(rows)
                    self.assertEqual(seen.private_views,[])
        self.assertEqual(self.lookup("@private:duplicate:1")[0][0]["text"],"Second result.")

    def test_new_label_collision_invalidates_only_the_label_lookup(self):
        self.seed()
        self.records.put_note(self.db,A,"other",0,"Weekday plan","Different body.")
        self.offer()
        rows,by_name=self.lookup("@private:label:"+LABEL)
        _,by_slot=self.lookup("@private:note:1")
        self.records.put_note(self.db,A,"other",1,LABEL.lower(),"Different body.")
        self.assertTrue(self.summary())
        self.assertTrue(self.current(by_slot))
        self.assertFalse(self.current(by_name))
        self.assertIsInstance(self.apply(edit(rows[0],forget=True),by_name),store.Held)
        self.assertEqual(self.records.read_note(self.db,A,"note",1),TEXT)

    def test_numeric_label_and_legacy_slot_name_never_auto_select_between_notes(self):
        self.records.put_note(self.db,A,"number",0,"1",TEXT)
        self.offer()
        rows,seen=self.lookup("@private:label:1")
        self.assertEqual(rows,[dict(label="1",slot="number",revision=1,text=TEXT)])
        self.records.put_note(self.db,A,"label",0,"Separate note","Another body.")
        with patch.object(self.records,"read_note",side_effect=AssertionError("Ambiguous reference")):
            self.assertEqual(self.lookup("@private:label:1")[0],[])
            self.assertFalse(self.current(seen))

    def test_legacy_slot_named_label_still_resolves_by_revision_alone(self):
        self.records.put_note(self.db,A,"label",0,LABEL,TEXT)
        self.offer()
        rows,seen=self.lookup("@private:label:1")
        self.assertEqual(rows,[dict(label=LABEL,slot="label",revision=1,text=TEXT)])
        self.assertIs(type(self.apply(edit(rows[0],forget=True),seen)),str)
        self.assertFalse(self.current(seen))

    def test_label_ref_cannot_edit_a_sibling_or_reveal_a_credential(self):
        self.seed()
        self.records.put_credential(self.db,A,"login",1,LABEL,LOGIN,OPAQUE)
        self.records.put_note(self.db,A,"sibling",0,"Weekday plan","Keep.")
        self.offer()
        rows,seen=self.lookup("@private:label:"+LABEL)
        self.assertEqual(rows,[dict(slot="note",revision=1,label=LABEL,text=TEXT)])
        for slot in ("sibling","login"):
            self.assertIsInstance(self.apply(dict(action="forget",slot=slot,revision=1),seen),store.Held)
        self.assertEqual(self.records.count(self.db,A),3)

    def test_no_tools_or_receipts_for_mixed_shared_or_unaddressed_turns(self):
        self.seed()
        for extra in (dict(group_request={}),dict(messages=[]),dict(public=True),dict(shared=True),
                      dict(open_checks=[1]),dict(huddle={}),dict(voice_request=dict(source="Meet")),
                      dict(simulation=True),dict(you=dict(id=B)),dict(team_result={}),
                      dict(group_chats=[dict(posts=[dict(sender=B,body="Hello")])]),
                      dict(messages=self.context["messages"]+[dict(sender=B,kind="handoff",body="Hello")])):
            with self.subTest(fields=list(extra)):
                ctx=dict(self.context,**extra)
                self.assertFalse(self.offer(ctx))
                self.assertEqual(self.lookup(context=ctx)[0],[])
                self.assertIsInstance(self.apply(context=ctx),store.Held)
        self.db.execute("UPDATE org_events SET unread=0")
        self.assertFalse(self.summary())
        self.assertIsInstance(self.apply(),store.Held)
        self.assertFalse(self.lookup()[0])

    def test_exact_or_list_lookup_required_to_edit_or_forget(self):
        self.seed()
        rows,first=self.lookup()
        _,second=self.lookup("@private:note:1")
        change=edit(rows[0],text="Please arrive Monday.")
        self.assertIsInstance(self.apply(change),store.Held)
        self.assertIs(type(self.apply(change,first)),str)
        self.assertTrue(self.summary())
        self.assertFalse(self.current(first))
        self.assertFalse(self.current(second))
        self.assertIsInstance(self.apply(edit(rows[0],forget=True),second),store.Held)
        newer,latest=self.lookup("@private:note:2")
        self.assertEqual(newer[0]["text"],"Please arrive Monday.")
        self.assertIs(type(self.apply(edit(newer[0],forget=True),latest)),str)
        self.assertFalse(self.current(latest))
        self.assertFalse(self.summary())
        self.assertFalse(self.lookup()[0])
        self.assertEqual(self.records.count(self.db,A),1)

    def test_stale_proof_cannot_move_to_another_member_question_or_slot(self):
        self.seed()
        self.records.put_note(self.db,A,"other",0,"A different note","Pick up the book.")
        self.offer()
        menu,all_seen=self.lookup()
        _,one=self.lookup("@private:note:1")
        by_id={r["slot"]:r for r in menu}
        self.assertIsInstance(self.apply(edit(by_id["other"]),one),store.Held)
        self.assertIsInstance(self.apply(dict(action="forget",slot="login",revision=1),all_seen),store.Held)
        next_dm=self.question()
        self.offer(next_dm)
        self.assertIsInstance(self.apply(edit(by_id["note"]),all_seen,next_dm),store.Held)
        foreign=proof()
        notes.lookup(self.db,store.member(self.db,B),"@private",foreign,NOW,self.question(B),records=self.records)
        self.assertIsInstance(self.apply(edit(by_id["note"]),foreign),store.Held)
        self.assertEqual(self.records.read_note(self.db,A,"note",1),TEXT)

    def test_changing_unseen_member_credential_or_sibling_note_does_not_stale_exact_read(self):
        self.seed()
        self.records.put_note(self.db,A,"other",0,"Desk","At the office.")
        self.offer()
        _,one=self.lookup("@private:note:1")
        _,menu=self.lookup()
        self.records.put_note(self.db,B,"note",1,"Plan","A new plan.")
        self.records.put_credential(self.db,A,"login",1,"Main desk",LOGIN,b"another-dummy-value")
        self.assertTrue(self.current(menu))
        self.records.put_note(self.db,A,"other",1,"Desk","At the park.")
        self.assertTrue(self.current(one))
        self.assertFalse(self.current(menu))
        self.assertTrue(self.summary())

    def test_missing_key_wrong_key_and_replaced_actor_do_not_fall_back(self):
        self.seed()
        _,view=self.lookup()
        for value in (None,records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="sample")):
            self.records=value
            self.assertFalse(self.current(view))
            self.assertFalse(self.summary())
            self.assertFalse(self.offer())
            self.assertEqual(self.lookup()[0],[])
            self.assertIsInstance(self.apply(),store.Held)
        self.records=self.reopen()
        self.db.execute("INSERT INTO org_reading VALUES(?,NULL)",(A,))
        self.assertFalse(self.current(view))
        self.assertFalse(self.summary())
        self.db.execute("DELETE FROM org_reading")
        successor=store.retire(self.db,NOW+1,self.who,"New assignment",True,owner=True)
        self.assertFalse(self.current(view))
        self.assertFalse(self.offer())
        self.assertEqual(self.records.list(self.db,successor),[])

    def test_unsafe_labels_body_and_unexpected_fields_fail_closed(self):
        self.offer()
        for value in ("ghp_dummyexample","passphrase: tiny","Bearer sample","0x1234abcdef",
                      "Recovery words","ＳＫ-ＡＢＣＤＥＦＧ","api\nkey = 123","am_sample","otp 2752"):
            for field in ("text","label"):
                answer=self.apply(dict(SAVE,**{field:value}))
                self.assertIsInstance(answer,store.Held)
                self.assertNotIn(value,answer)
        for item in (dict(SAVE,actor=B),dict(SAVE,value="x"),dict(SAVE,kind="credential"),
                     dict(SAVE,binding=LOGIN),dict(action="forget",slot="slot",revision=True)):
            self.assertIsInstance(self.apply(item),store.Held)
        self.assertEqual(self.records.count(self.db,A),0)
        self.records.put_note(self.db,A,"legacy",0,"OTP backup","Unavailable.")
        self.records.put_note(self.db,A,"hidden",0,"Receipt","Bearer fictional")
        self.assertNotIn("OTP",str(self.lookup()))
        self.assertFalse(self.lookup("@private:hidden:1")[0])

    def test_no_action_mixed_with_account_edits_or_other_directory(self):
        self.offer()
        self.assertIsNone(self.apply(None))
        self.assertIsInstance(self.apply(personal_account=dict(action="forget")),store.Held)
        both=proof()
        both.personal_views.append((A,"sample"))
        self.assertIsInstance(self.apply(inputs=both),store.Held)
        self.assertEqual(self.records.count(self.db,A),0)

    def call(self,channel="Studio call",room=""):
        org_spoken.install(self.db)
        return self.db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
            revision,deployment,room) VALUES(?,?,?,?,?,?,'live',1,'synthetic',?) RETURNING *""",
            ("offline-"+channel,A,channel,self.who["sector"],NOW,NOW+30,room)).fetchone()

    def test_live_voice_is_read_only_with_a_matching_verified_call(self):
        self.seed()
        def voice(call,*,actor=A,now=NOW,context=None,inputs=None):
            return notes.lookup(self.db,store.member(self.db,actor),"@private:note:1",inputs,now,context,
                                records=self.records,private_call=call)["private_notes"]
        call=self.call()
        seen=proof()
        row,=voice(call,inputs=seen)
        self.assertEqual(row["text"],TEXT)
        self.assertEqual(voice(call),[row])
        named=notes.lookup(self.db,self.who,"@private:label:"+LABEL,None,NOW,None,
                           records=self.records,private_call=call)
        self.assertEqual(named["private_notes"],[row])
        self.assertTrue(self.current(seen))
        self.assertIsInstance(self.apply(edit(row,forget=True),seen),store.Held)
        self.assertFalse(voice(call,actor=B))
        self.assertFalse(voice(call,now=NOW+30))
        self.assertFalse(voice(call,context=self.context))
        for wrong in (None,{},self.call("Meet","shared"),dict(call,room="room"),dict(call,ticket="other"),
                      dict(call,revision=4),dict(call,channel="Meet")):
            self.assertFalse(voice(wrong))
        self.db.execute("UPDATE org_calls SET status='ended'")
        self.assertFalse(self.current(seen))
        self.assertFalse(voice(call))
        self.assertFalse(self.db.execute("SELECT 1 FROM org_voice_tools").fetchone())

    def test_pending_private_voice_work_expires_at_acknowledgement(self):
        call=self.call()
        request="Save my weekend plan privately."
        from tests.historical_workspace_fixture import voice_note
        note=voice_note(self.db,call,self.who,NOW,"work",request,work=True)
        voice=dict(note=note,source="Studio call",request=request)
        ctx=dict(you=dict(id=A),messages=[],voice_request=voice)
        self.assertIn("@private",self.offer(ctx))
        self.assertIs(type(self.apply(context=ctx)),str)
        self.offer(ctx)
        rows,seen=self.lookup(context=ctx)
        self.assertEqual(len(rows),1)
        self.assertFalse(self.offer(dict(ctx,voice_request=dict(voice,source="Meet"))))
        self.assertFalse(self.offer(dict(ctx,voice_request=dict(voice,note=0))))
        self.assertFalse(self.offer(dict(ctx,voice_request=dict(voice,request="Other"))))
        turn=self.db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(?,1,?,?,'fixture','completed')""",(A,NOW,NOW+60)).lastrowid
        self.db.execute("UPDATE org_voice_tools SET seen_turn=?",(turn,))
        self.assertFalse(notes.summary_current(self.db,self.who,ctx,NOW,records=self.records))
        self.assertFalse(self.lookup(context=ctx)[0])
        self.assertIsInstance(self.apply(edit(rows[0],forget=True),seen,ctx),store.Held)
        self.assertEqual(self.records.count(self.db,A),1)

    def test_empty_lookup_is_bound_to_notes_only(self):
        self.offer()
        rows,seen=self.lookup()
        self.assertEqual(rows,[])
        self.records.put_credential(self.db,A,"login",0,"Desk",LOGIN,OPAQUE)
        self.assertTrue(self.current(seen))
        self.assertTrue(self.summary())
        self.assertIs(type(self.apply(inputs=seen)),str)
        self.assertFalse(self.current(seen))
        self.assertFalse(self.summary())
        self.offer()
        self.assertIsInstance(self.apply(dict(SAVE,label=LABEL.lower())),store.Held)
        self.assertEqual(len(self.lookup()[0]),1)

    def test_credential_namespace_never_acts_as_a_note_and_never_invokes_an_adapter(self):
        self.seed()
        with patch.object(self.records,"use_credential",side_effect=AssertionError("No adapter access")):
            _,inputs=self.lookup()
            for forget in (True,False):
                action=edit(dict(slot="login",revision=1),forget=forget)
                self.assertIsInstance(self.apply(action,inputs),store.Held)
            self.assertFalse(self.lookup("@private:login:1")[0])
            self.assertEqual(self.records.count(self.db,A),2)

    def test_consulted_note_cannot_be_copied_to_an_action_or_report(self):
        self.seed()
        _,seen=self.lookup("@private:note:1")
        projected=org_personal.private_reply(self.who,dict(report=TEXT,revisit_minutes=30,memory=TEXT,
            messages=[dict(body=TEXT)],other_answer=TEXT,focus=TEXT,read=TEXT),inputs=seen)
        self.assertNotIn(TEXT,str(projected))
        self.assertEqual(projected["messages"],[])
