"""Historical private cross-channel readers and evidence rechecks, offline."""
import unittest
from unittest.mock import patch
from tests.historical_workspace_fixture import History
from studio import org_episodes, org_spoken, org_store as store, org_voice_recall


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
            history=org_episodes.statements(db,query,f.now,member=actor,direct=True)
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
