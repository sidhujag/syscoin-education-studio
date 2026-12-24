"""Prior directory labels are isolated; new signed calls have no private Studio notebook."""
import json
from unittest import TestCase
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from studio import cloud_voice, org_personal, org_private_records, org_store as store
from tests.historical_workspace_fixture import History
from tests import test_operator_voice_only as signed
from tests.test_org_personal import MEMO

ACTOR="coordinator"

def save(db,actor,now,memo=MEMO):
    who=store.member(db,actor)
    return org_personal.apply(db,who,{"you":{"id":actor}},{"personal_account":memo},now)


class Channels(TestCase):
    def setUp(self):
        self.history=History()
        self.addCleanup(self.history.doCleanups)
        self.history.setUp()
        with store.database(self.history.path,write=True) as db:
            save(db,ACTOR,self.history.now)

    def test_named_identifiers_do_not_hide_ordinary_work(self):
        c=self.history
        with store.database(c.path,write=True) as db:
            who=store.member(db,ACTOR)
            for channel in ("x","reddit","social"):
                save(db,ACTOR,c.now,dict(MEMO,channel=channel,identifier="test_"+channel))
            cases={"What is your Twitter handle?":"x","tu cuenta de Reddit":"reddit",
                   "Your social handle, please?":"social","¿Cuál es tu correo electrónico?":"email",
                   "What’s your work email address for a meeting?":"email",
                   "¿Cuál es tu correo para una invitación?":"email"}
            for q,channel in cases.items():
                self.assertEqual([r["channel"] for r in org_personal.handles(db,who,c.now,q)],[channel])
            for prompt,channels in (
                ("What are your email and your X handle?",{"email","x"}),
                ("What are your email address and X handle?",{"email","x"}),
                ("Can you share your email, Reddit username and your X handle?",{"email","reddit","x"}),
                ("Can I have your email for the invitation?",{"email"}),
                ("Can I send a note to your email?",{"email"}),
                ("¿Me puedes dar tu correo para la invitación?",{"email"}),
                ("Dime tu correo y tu cuenta de Reddit.",{"email","reddit"})):
                pair=org_personal.handles(db,who,c.now,prompt)
                self.assertEqual({r["channel"] for r in pair},channels,prompt)
            for text in ("Can you handle this demo?","What is Sol's email address?",
                         "Can you review your email draft?","¿Puedes revisar el correo para el taller?",
                         "Did you check your email?","¿Has revisado tu correo?",
                         "Did you check your email and your Reddit account?",
                         "¿Revisaste tu correo y tu cuenta de Reddit?",
                         "Can you respond to your emails?","Are you able to sign in to your Reddit account?",
                         "What did people on Reddit say?"):
                self.assertEqual(org_personal.handles(db,who,c.now,text),[])


    def test_new_signed_private_call_must_not_read_old_studio_private_records(self):
        c=signed.OperatorOnly()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.pair()
        self.assertTrue(c.consent(worker=True)["enabled"])
        with c.db() as db:
            save(db,ACTOR,c.now)
            records=org_private_records.Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="test")
            records.put_note(db,ACTOR,"garden",0,"Visitor","The drawing is under the lilac.")
        profile,_=cloud_voice.reserve(c.service,ACTOR,signed.TICKET)
        cloud_voice.mark_live(c.service,signed.TICKET,"synthetic-session")
        for text in (MEMO["identifier"],"drawing","@accounts"):
            self.assertNotIn(text,str(profile))
        for i,query in enumerate(("@accounts","@private:label:Visitor","@private","@dialogue")):
            result=cloud_voice.process(c.service,signed.TICKET,dict(tools=[dict(name="search_studio",
                    call_id=f"query-{i}",arguments=json.dumps(dict(query=query)))]))
            self.assertNotIn(MEMO["identifier"],str(result))
            self.assertNotIn("drawing",str(result))
        cloud_voice.end(c.service,signed.TICKET)
