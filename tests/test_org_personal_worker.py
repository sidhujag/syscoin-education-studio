"""Private account labels with disposable workspaces and scripted provider responses."""
import json
from unittest import TestCase

from studio import cloud_tools, cloud_voice, org_chat, org_lineage, org_personal, org_spoken, org_store as store
from tests import test_cloud_context as packets, test_cloud_infer as scripted, test_cloud_provider as http
from tests import test_org_attendance as attendance, test_org_runtime as ordinary
from tests.test_org_access import search
from tests.test_org_personal import MEMO


def save(db,actor,now,memo=MEMO):
    who=store.member(db,actor)
    return org_personal.apply(db,who,{"you":{"id":actor}},{"personal_account":memo},now)


class Worker(TestCase):
    def setUp(self):
        self.w=scripted.PrivateInference()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()
        self.now=self.w.f.now

    def db(self):
        return store.database(self.w.path,write=True)

    def run_reply(self,query="@accounts",urgent=True,**response):
        self.w.replies=([search(query)] if query else [])+[http.response(dict(scripted.END,**response))]
        return self.w.send(urgent=urgent)

    def latest(self):
        with self.db() as db:
            return org_chat.history(db,self.now,"dm:coordinator",owner=True)["items"][-1]

    def test_private_creation_is_local_without_lookup_or_learning(self):
        private=MEMO["identifier"]
        turns=self.run_reply("",personal_account=MEMO,report="Account connected.",
            other_answer="The meeting is Friday.",memory=private,team_lesson=private,focus=private,
            messages=[ordinary.mail("engineering",private)],signal="owner")
        self.assertEqual([r["status"] for r in turns],["completed"])
        first,=self.w.wire()
        self.assertIn("personal_account",first["text"]["format"]["schema"]["properties"])
        self.assertNotIn(private,str(first))
        store.init(self.w.path,self.now+1)
        reply=self.latest()
        self.assertIn("unverified",reply["body"])
        self.assertIn("Friday",reply["body"])
        self.assertNotIn("Account connected",reply["body"])
        self.assertFalse(reply["decision"])
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT revision,identifier FROM org_personal_accounts").fetchone()),(1,private))
            for table in ("org_accounts","org_notes","org_mail_requests","org_work"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE ?",("%"+private+"%",)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_minds WHERE focus=?",(private,)).fetchone())

    def test_only_visible_member_handles_on_the_continuation(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
            save(db,"engineering",self.now,dict(MEMO,label="Neighbor",identifier="other@example.invalid"))
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                 VALUES('coordinator','x','x','hidden-provider','short_name','hidden-reference',?)""",(self.now,))
        private=MEMO["identifier"]
        turns=self.run_reply(report="My design contact is "+private+".",messages=[ordinary.mail("engineering",private)],
                             memory=private,team_lesson=private)
        self.assertEqual([t["status"] for t in turns],["completed","completed"])
        initial,final=self.w.wire()
        self.assertEqual(packets.content(initial)["personal_accounts"],dict(remembered=1,verified=1))
        self.assertNotIn(private,str(initial))
        self.assertNotIn("short_name",str(initial))
        for hidden in ("other@example.invalid","hidden-provider","hidden-reference"):
            self.assertNotIn(hidden,str(final))
        rows=json.loads(final["input"][-1]["output"])["accounts"]
        self.assertEqual([r["identifier"] for r in rows],["short_name",private])
        self.assertIn(private,self.latest()["body"])
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE kind='handoff'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes").fetchone())

    def test_revise_needs_a_current_lookup(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
        self.run_reply(personal_account=dict(MEMO,action="revise",id=1,revision=1,label="New label"))
        store.init(self.w.path,self.now+1)
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT revision,label FROM org_personal_accounts").fetchone()),(2,"New label"))

    def test_forget_uses_row_seen_in_this_turn(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
        self.run_reply(personal_account=dict(action="forget",id=1,revision=1))
        store.init(self.w.path,self.now+1)
        self.assertIn("Forgot",self.latest()["body"])
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_personal_accounts").fetchone())

    def test_no_blind_forget(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
        self.run_reply("",personal_account=dict(action="forget",id=1,revision=1),report="Forgot it.")
        self.assertNotIn("Forgot it",self.latest()["body"])
        with self.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_personal_accounts").fetchone())

    def test_invalid_label_cannot_leak_through_report_or_reflection(self):
        invalid="seed phrase"
        self.run_reply("",personal_account=dict(MEMO,label=invalid),report=invalid,
                       other_answer=invalid,team_lesson=invalid,memory=invalid)
        self.assertIn("No account saved",self.latest()["body"])
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_personal_accounts'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE ?",("%"+invalid+"%",)).fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body=?",(invalid,)).fetchone())

    def changed(self,when):
        with self.db() as db:
            save(db,"coordinator",self.now)
        def update(step):
            if step==2:
                with self.db() as db:
                    db.execute("UPDATE org_personal_accounts SET revision=2,label='Other'")
        setattr(self.w,when,update)
        turns=self.run_reply(personal_account=dict(action="forget",id=1,revision=1),report="Obsolete reply.")
        sent=when=="after"
        self.assertEqual(len(self.w.wire()),1+sent)
        self.assertEqual([(t["status"],t["charged"]) for t in turns],[("completed",1),("interrupted",int(sent))])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT revision FROM org_personal_accounts").fetchone()[0],2)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())

    def test_same_count_edit_before_continuation(self):
        self.changed("before")

    def test_same_count_edit_during_final_reply(self):
        self.changed("after")

    def test_empty_lookup_invalidated_by_concurrent_save(self):
        def add(step):
            if step==2:
                with self.db() as db:
                    save(db,"coordinator",self.now)
        self.w.after=add
        self.assertEqual(self.run_reply()[-1]["status"],"interrupted")

    def test_unrelated_list_in_another_team_does_not_interrupt(self):
        def add(step):
            if step==2:
                with self.db() as db:
                    save(db,"engineering",self.now)
        self.w.after=add
        self.assertEqual(self.run_reply()[-1]["status"],"completed")

    def test_count_change_before_initial_send(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
        def remove(step):
            with self.db() as db:
                db.execute("DELETE FROM org_personal_accounts")
        self.w.before=remove
        self.assertEqual(self.run_reply("")[-1]["charged"],0)
        self.assertFalse(self.w.wire())

    def test_no_authentication_from_ambient_member_identity(self):
        with self.db() as db:
            save(db,"coordinator",self.now)
            who=store.member(db,"coordinator")
            inputs=org_lineage.Inputs()
            for context in (None,{},{"you":{"id":"coordinator"}},
                             {"you":{"id":"coordinator"},"voice_request":{"source":"Studio call","note":1}}):
                answer=cloud_tools.search(db,who,"@accounts",None,inputs,[],self.now,context=context)
                self.assertNotIn("accounts",answer)
            self.assertEqual(inputs.personal_views,[])
        self.run_reply(urgent=False)
        for packet in self.w.wire():
            self.assertNotIn(MEMO["identifier"],str(packet))
            self.assertNotIn("personal_account",str(packet))

    def test_another_private_tool_cannot_authorize_an_account_write(self):
        with self.db() as db:
            actor="coordinator"
            who=store.member(db,actor)
            context={"you":{"id":actor}}
            inputs=org_lineage.Inputs()
            for change,views in ((dict(private_note={"action":"save"}),[]),({},["other lookup"])):
                inputs.private_views=views
                reply=org_personal.private_reply(who,dict(scripted.END,**change,personal_account=MEMO),inputs=inputs)
                receipt=org_personal.apply(db,who,context,reply,self.now,inputs=inputs)
                self.assertIsInstance(receipt,store.Held)
                self.assertIn("separately",receipt)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_personal_accounts'").fetchone())

    def test_private_note_lookup_cannot_echo_plaintext(self):
        with self.db() as db:
            text="An independent private marker"
            result=dict(scripted.END,report=text,memory=text,other_answer=text,messages=[ordinary.mail("engineering",text)])
            inputs=org_lineage.Inputs()
            inputs.private_views=["saw a private note"]
            reply=org_personal.private_reply(store.member(db,"coordinator"),result,inputs=inputs)
            self.assertNotIn(text,str(reply))
            self.assertEqual(reply["messages"],[])


class Audience(TestCase):
    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def mixed(self,*,group=False,dm=True):
        p=self.fixture(packets.Packet)
        f=p.f
        with store.database(f.path,write=True) as db:
            save(db,"coordinator",f.now)
            if group:
                room=org_chat.change(db,f.now,dict(action="create_group",title="Planning",
                    members=["coordinator","marketing"]),actor="owner")["group_id"]
                org_chat.post(db,f.now,dict(group_id=room,revision=1,body="@Aster Venn, what do we know?"),
                              actor="owner",opening=True)
            else:
                store.event(db,f.now,"marketing","handoff","Work","Please check the sample.",
                            peer="coordinator",notify=True)
        p.lookup="@accounts"
        p.turn(question="List your remembered accounts." if dm else "")
        initial,final=p.packets
        self.assertNotIn("personal_account",str(initial))
        self.assertNotIn(MEMO["identifier"],str(final))
        self.assertNotIn("accounts",json.loads(final["input"][-1]["output"]))

    def test_owner_dm_mixed_with_staff_mail(self):
        self.mixed()

    def test_owner_dm_mixed_with_group_post(self):
        self.mixed(group=True)

    def test_group_only(self):
        self.mixed(group=True,dm=False)

    def replay(self,create):
        p=self.fixture(packets.Packet)
        f=p.f
        name="OrchardPress"
        change=dict(MEMO,channel="x",identifier=name)
        if not create:
            with store.database(f.path,write=True) as db:
                save(db,"coordinator",f.now,change)
            p.lookup="@accounts"
        send=p.http.request.side_effect
        def answer(*args,**kwargs):
            send(*args,**kwargs)
            if len(p.packets)==(1 if create else 2):
                reply=dict(scripted.END,report="The design account is "+name+".",
                           personal_account=change if create else None)
                p.http.getresponse.return_value=http.reply(http.response(reply))
        p.http.request.side_effect=answer
        p.turn(question="Remember the design account "+name+"." if create else "Which design account is on file?")
        with store.database(f.path) as db:
            history=org_chat.history(db,f.now,"dm:coordinator",owner=True)
            self.assertIn(name,str(history))
        start=len(p.packets)
        f.now+=601
        p.lookup="@accounts"
        p.turn(question="@Aster Venn, which design account is on file?",group=True)
        self.assertNotIn(name,str(p.packets[start:]))

    def test_original_account_message_does_not_become_group_context(self):
        self.replay(True)

    def test_private_lookup_answer_does_not_become_group_context(self):
        self.replay(False)

    def voice(self,meeting):
        t=self.fixture(attendance.Attendance)
        f=t.f
        actor="engineering" if meeting else "coordinator"
        if meeting:
            ticket=t.join(actor)
        else:
            ticket="private"*4
            cloud_voice.reserve(t.service,actor,ticket)
            cloud_voice.mark_live(t.service,ticket,"test")
        request=dict(name="studio_work",call_id="ask",arguments='{"request":"Remember the design account."}')
        t.say(ticket,request,meeting)
        cloud_voice.end(t.service,ticket)
        self.assertTrue(f.tick(after=5,**({} if meeting else dict(personal_account=MEMO))))
        self.assertEqual(f.sent[-1]["voice_request"]["source"],"Meet" if meeting else "Studio call")
        with t.db() as db:
            context=f.sent[-1]
            who=store.member(db,actor)
            self.assertFalse(org_personal.worker_private(db,who,context,f.now))
            if not meeting:
                self.assertEqual(db.execute("SELECT identifier FROM org_personal_accounts").fetchone()[0],MEMO["identifier"])
                self.assertIn("unverified",org_spoken.work_status(db,who,f.now)[0]["report"])
            else:
                self.assertNotIn("personal_accounts",context)

    def test_private_owner_voice_edit(self):
        self.voice(False)

    def test_meet_request_has_no_personal_directory(self):
        self.voice(True)

    def test_current_private_voice_query_cannot_be_replayed_in_meet_or_after_delivery(self):
        t=self.fixture(attendance.Attendance)
        actor="coordinator"
        ticket="private"*4
        cloud_voice.reserve(t.service,actor,ticket)
        cloud_voice.mark_live(t.service,ticket,"test")
        text="Which design account is on file?"
        request=dict(name="studio_work",call_id="ask",arguments=json.dumps(dict(request=text)))
        saved=json.loads(t.say(ticket,request,False)["events"][0]["item"]["output"])
        cloud_voice.end(t.service,ticket)
        query={"you":{"id":actor},"voice_request":{"note":saved["note"],"request":text,"source":"Studio call"}}
        with t.db(True) as db:
            save(db,actor,t.f.now)
            who=store.member(db,actor)
            def lookup(context):
                return cloud_tools.search(db,who,"@accounts",None,org_lineage.Inputs(),[],t.f.now,context=context)
            self.assertIn(MEMO["identifier"],str(lookup(query)))
            db.execute("UPDATE org_calls SET room='meeting' WHERE ticket=?",(ticket,))
            self.assertNotIn("accounts",lookup(query))
            db.execute("UPDATE org_calls SET room='' WHERE ticket=?",(ticket,))
        self.assertTrue(t.f.tick(after=5))
        with t.db() as db:
            self.assertNotIn("accounts",lookup(query))
