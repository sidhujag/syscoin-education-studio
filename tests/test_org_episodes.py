"""Historical private cross-channel readers and evidence rechecks, offline."""
import unittest
from unittest.mock import patch
from tests.historical_workspace_fixture import History
from studio import org_continuity, org_episodes, org_spoken, org_store as store, org_voice_recall


class PersonalRecall(unittest.TestCase):
    def setUp(self):
        f = self.f = History()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def speaking(self,actor,prompt,answer=None):
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,actor)
            prior=(m["text"] for m in reversed(org_spoken.history(db,actor,f.now))
                   if m["role"]=="user" and m["source"]!="Meet" and m["text"]!=prompt)
            query=org_episodes.lookup(prompt,*prior)
            _,pin=org_continuity.lookup(db,actor,f.now,query,direct=True)
            history=org_episodes.statements(db,query,f.now,member=actor,direct=True,
                          replaced_events=pin.replaced_events,replaced_notes=pin.replaced_notes)
            ticket="offline-"+str(f.now)
            call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,
                status,revision,deployment) VALUES(?,?,'Studio call',?,?,?,'live',1,'offline') RETURNING *""",
                (ticket,actor,who["sector"],f.now,f.now+1800)).fetchone()
            fragments=[{"id":"one","role":"user","from":0,"to":500,"text":prompt}]
            if answer:
                fragments.append({"id":"two","role":"assistant","from":1200,"to":1800,"text":answer})
            f.now+=2
            org_spoken.write(db,call,who,fragments,f.now)
            db.execute("UPDATE org_calls SET status='ended',finished=? WHERE ticket=?",(f.now,ticket))
            return history

    def turn(self, actor, prompt, *, voice=False, **options):
        f = self.f
        f.now += 4
        if voice:
            return self.speaking(actor,prompt,options.get("answer"))
        key=f.owner_action("message",member_id=actor,body=prompt)["event_id"]
        f.update("UPDATE org_events SET unread=0 WHERE id=?",key)
        # Query the exact retained historical reader directly: no hosted model turn.
        with store.database(f.path) as db:
            return org_episodes.statements(db,prompt,f.now,member=actor,before=key)

    def test_meet_display_handles_keep_literal_punctuation_when_ranking_questions(self):
        names=["Ana (a_b_c)","a.b.c","a-b-c","a.b.c.","a b c","abc","What","Last","Meet"]
        lines=[dict(id=i,note=i,after_event=0,at=self.f.now+i,via="Meet",room_id=1,sender="participant",
                    sender_name=name,text="Is the build ready?" if i==0 else "The build was delayed.")
               for i,name in enumerate(names)]
        with patch.object(org_voice_recall,"rows",return_value=lines),store.database(self.f.path) as db:
            def lookup(handle):
                q="What did "+handle+" say in the last Meet?"
                return [m["sender_name"] for m in org_episodes.statements(db,q,self.f.now+10,member="coordinator")]
            self.assertEqual(lookup("A_B_C"),[names[0]])
            self.assertEqual(lookup("a-b-c"),[names[2]])
            self.assertEqual(lookup("a.b-c"),[])

    def test_a_reply_corrects_its_subject_across_a_restart_and_call(self):
        f=self.f
        actor="auxpow"
        first=f.owner_action("message",member_id=actor,body="The Eucalyptus build runs on Friday.")
        f.update("UPDATE org_events SET unread=0 WHERE id=?",first["event_id"])
        self.turn(actor,"The Lavender build runs on Thursday.")
        correction=f.owner_action("message",member_id=actor,body="Actually use Tuesday instead.",reply_to=first["event_id"])
        f.update("UPDATE org_events SET unread=0 WHERE id=?",correction["event_id"])
        f.restart()
        for topic,day in [("Eucalyptus","Tuesday"),("Lavender","Thursday")]:
            result=self.turn(actor,topic,voice=True)
            self.assertIn(day,result[0]["text"])
            if topic=="Eucalyptus":
                self.assertIn(topic,result[0]["reply"]["text"])
            else:
                self.assertNotIn("Tuesday",str(result))

    def test_owner_amendment_of_recalled_post_stops_inflight_answer(self):
        f=self.f
        actor="auxpow"
        post=f.owner_action("message",member_id=actor,body="The Eucalyptus build runs on Friday.")
        question=f.owner_action("message",member_id=actor,body="When is the Eucalyptus build?")["event_id"]
        f.update("UPDATE org_events SET unread=0 WHERE id=?",post["event_id"])
        f.now+=1
        evidence={}
        with store.database(f.path) as db:
            self.assertIn("Friday",str(org_episodes.statements(db,"When is the Eucalyptus build?",
                f.now,member=actor,before=question,evidence=evidence)))
            self.assertTrue(org_episodes.current(db,actor,evidence,f.now))
        f.now+=1
        f.owner_action("message",member_id=actor,body="Make that Tuesday instead.",reply_to=post["event_id"])
        with store.database(f.path) as db:
            self.assertFalse(org_episodes.current(db,actor,evidence,f.now))
            self.assertIn("Tuesday",str(org_episodes.statements(db,"When is the Eucalyptus build?",
                f.now,member=actor,direct=True)))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body='Obsolete date.'"))

    def test_same_topic_different_people_and_latest_correction(self):
        for actor,place in (("engineering","Maple Park"),("marketing","Clover Glen"),("auxpow","Eagle Bay")):
            self.turn(actor,"Meet for the picnic at "+place+".")
        self.turn("engineering","Scratch that, let's go to Birch Grove instead.")
        self.f.restart()
        question = "Where did we decide to have the picnic?"
        for actor,place in (("engineering","Birch Grove"),("marketing","Clover Glen"),("auxpow","Eagle Bay")):
            with self.subTest(actor=actor):
                history = self.turn(actor,question,voice=True)
                self.assertIn(place,history[0]["text"])
                self.assertEqual(history[0]["sender"],"owner")
                for other in {"Birch Grove","Clover Glen","Eagle Bay"}-{place}:
                    self.assertNotIn(other,str(history))

    def test_reply_keeps_its_original_question_and_attribution(self):
        self.turn("engineering","What did you think of the coast?",voice=True,
                  answer="I liked watching the eagles on Oak Beach.")
        self.f.restart()
        history = self.turn("engineering","What did you say about the coast?")
        self.assertTrue(any(i["sender"]=="you" and "Oak Beach" in i["text"] for i in history))
        self.assertFalse(self.turn("marketing","What did you say about the coast?"))

    def test_new_subject_precedes_previous_question(self):
        self.turn("coordinator","The mural depicts a hummingbird.")
        self.turn("coordinator","The picnic is at Willow Point.")
        self.turn("coordinator","What is on the mural?",voice=True)
        self.f.restart()
        result = self.turn("coordinator","Who told you where the picnic is?",voice=True)
        self.assertIn("Willow Point",str(result))
        self.assertNotIn("hummingbird",str(result))
        self.assertIn("Willow Point",str(self.turn("coordinator","How do you know?",voice=True)))

    def test_correction_between_calls_follows_the_member_on_restart(self):
        self.turn("protocol","Our newsletter title is Orchard.",voice=True)
        self.turn("protocol","Correction. Our newsletter title is Grove.")
        self.f.restart()
        self.assertIn("Grove",self.turn("protocol","What is the newsletter title?",voice=True)[0]["text"])
