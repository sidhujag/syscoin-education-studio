"""Check the actual private and shared delivery paths with disposable actor identities."""
import json
from unittest import TestCase

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import cloud_voice, org_chat, org_personal, org_private_records, org_store as store
from tests import test_org_private_history as calls, test_org_personal_worker as workers
from tests.test_org_personal import MEMO


class Channels(TestCase):
    def setUp(self):
        self.records=org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="test")
        self.other="colleague@example.invalid"
        self.text="The drawing is under the lilac."

    def voice(self):
        call=calls.PrivateHistory()
        self.addCleanup(call.doCleanups)
        call.setUp()
        f=call.f
        f.s.private_records=f.swarm.org_private_records=self.records
        with store.database(f.path,write=True) as db:
            workers.save(db,"coordinator",f.now)
            workers.save(db,"marketing",f.now,dict(MEMO,identifier=self.other))
            self.records.put_note(db,call.actor,"garden",0,"Visitor",self.text)
            self.records.put_credential(db,call.actor,"sign",0,"Studio partner",("example","abc"),b"opaque-example-q23K")
        return call

    def test_stopped_label_lookup_uses_own_handles_and_never_reads_a_private_note(self):
        f=self.voice().f
        request=f.post("What is your saved email address?")
        reply=f.ask(request)
        self.assertEqual(reply["state"],"answered")
        self.assertEqual(f.ask(request),reply)
        wire,=f.sent
        entry,=json.loads(wire["input"])["memory"]["accounts"]
        self.assertEqual((entry["identifier"],entry["source"]),(MEMO["identifier"],"remembered"))
        self.assertNotIn(self.other,str(wire))
        self.assertNotIn(self.text,str(wire))
        self.assertNotIn("Studio partner",str(wire))
        with store.database(f.path) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT event FROM org_private_exchanges")},
                             {request["event_id"],reply["report"]})
            self.assertEqual(org_chat.history(db,f.now,"dm:coordinator",owner=True)["items"][-1]["id"],reply["report"])

    def test_stopped_unrelated_packet_has_no_accounts(self):
        f=self.voice().f
        self.assertEqual(f.ask(f.post("Which team runs QA?"))["state"],"answered")
        self.assertNotIn(MEMO["identifier"],str(f.sent))
        self.assertNotIn(self.text,str(f.sent))

    def test_named_identifiers_do_not_hide_ordinary_work(self):
        c=self.voice()
        with store.database(c.f.path,write=True) as db:
            who=store.member(db,c.actor)
            for channel in ("x","reddit","social"):
                workers.save(db,c.actor,c.f.now,dict(MEMO,channel=channel,identifier="test_"+channel))
            cases={"What is your Twitter handle?":"x","tu cuenta de Reddit":"reddit",
                   "Your social handle, please?":"social","¿Cuál es tu correo electrónico?":"email",
                   "What’s your work email address for a meeting?":"email",
                   "¿Cuál es tu correo para una invitación?":"email"}
            for q,channel in cases.items():
                self.assertEqual([r["channel"] for r in org_personal.handles(db,who,c.f.now,q)],[channel])
            for prompt,channels in (
                ("What are your email and your X handle?",{"email","x"}),
                ("What are your email address and X handle?",{"email","x"}),
                ("Can you share your email, Reddit username and your X handle?",{"email","reddit","x"}),
                ("Can I have your email for the invitation?",{"email"}),
                ("Can I send a note to your email?",{"email"}),
                ("¿Me puedes dar tu correo para la invitación?",{"email"}),
                ("Dime tu correo y tu cuenta de Reddit.",{"email","reddit"})):
                pair=org_personal.handles(db,who,c.f.now,prompt)
                self.assertEqual({r["channel"] for r in pair},channels,prompt)
            for text in ("Can you handle this demo?","What is Sol's email address?",
                         "Can you review your email draft?","¿Puedes revisar el correo para el taller?",
                         "Did you check your email?","¿Has revisado tu correo?",
                         "Did you check your email and your Reddit account?",
                         "¿Revisaste tu correo y tu cuenta de Reddit?",
                         "Can you respond to your emails?","Are you able to sign in to your Reddit account?",
                         "What did people on Reddit say?"):
                self.assertEqual(org_personal.handles(db,who,c.f.now,text),[])

    def test_live_exact_directory_and_no_browser_note_or_foreign_member(self):
        c=self.voice()
        profile=c.open()
        self.assertIn("@accounts",str(profile))
        self.assertNotIn(MEMO["identifier"],str(profile))
        self.assertNotIn(self.text,str(profile))
        visible=c.lookup("@accounts")
        self.assertIn(MEMO["identifier"],str(visible))
        self.assertNotIn(self.other,str(visible))
        self.assertNotIn("Studio partner",str(visible))
        self.assertNotIn(self.text,str(visible))
        for query in ("@accounts:marketing","@private","@private:garden:1","@private:label:Visitor","@private:sign:1"):
            self.assertEqual(set(c.lookup(query)),{"matches","as_of_utc"})
        self.assertFalse(c.f.swarm.org_index.query.called)

    def test_meeting_cannot_lookup_a_directory_or_private_note(self):
        c=self.voice()
        c.open()
        with store.database(c.f.path) as db:
            who=store.member(db,c.actor)
            call=dict(db.execute("SELECT * FROM org_calls").fetchone(),room="one",channel="Meet")
            self.assertNotIn("@accounts",str(cloud_voice.setup(db,who,c.f.now,"offline",shared=True)))
            for query in ("@accounts","@private:label:Visitor"):
                task=dict(name="search_studio",call_id="meeting",arguments=json.dumps(dict(query=query)))
                self.assertEqual(cloud_voice._tool(db,call,who,c.f.now,None,task),{"matches":[]})

    def test_worker_lookup_keeps_derived_note_out_of_reports_learning_and_other_workers(self):
        w=workers.Worker()
        self.addCleanup(w.doCleanups)
        w.setUp()
        w.w.swarm.org_private_records=self.records
        with w.db() as db:
            self.records.put_note(db,"coordinator","garden",0,"Visitor",self.text)
            self.records.put_note(db,"marketing","garden",0,"Visitor","Foreign note")
        turns=w.run_reply("@private:label:Visitor",report=self.text,memory=self.text,team_lesson=self.text)
        self.assertEqual(turns[-1]["status"],"completed")
        first,last=w.w.wire()
        self.assertNotIn(self.text,str(first))
        self.assertIn(self.text,str(last))
        self.assertNotIn("Foreign note",str(last))
        self.assertNotIn(self.text,w.latest()["body"])
        with w.db() as db:
            for table in ("org_events","org_notes","org_work"):
                self.assertFalse(db.execute("SELECT 1 FROM "+table+" WHERE body LIKE ?",("%"+self.text+"%",)).fetchone())
