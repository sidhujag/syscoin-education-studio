"""Cold-worker journeys. Real role packets and storage, no inference or external actions."""

import json
from unittest import TestCase

from studio import cloud_briefing, cloud_tools, cloud_view, org_chat, org_knowledge, org_lineage
from studio import org_perspective, org_store
from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply


def thought(**values):
    return dict(dict(kind="relationship",subject="Marki and first-time users",
                     thought="Marki might prefer a working demo before a lecture.",
                     why="He asked to try the example himself.", confidence="tentative",
                     attention="background", evidence="", replaces=0),**values)


class Perspective(TestCase):
    def setUp(self):
        f=self.f=dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        f.transport=self.transport
        f.setUp()
        self.path=f.owner.swarm.db_path
        self.packets=[]
        with org_store.database(self.path,write=True) as db:
            self.other=db.execute("SELECT id FROM org_members WHERE parent_id='coordinator' LIMIT 1").fetchone()[0]
            db.execute("UPDATE org_members SET name='Marki' WHERE id=?",(self.other,))
            org_chat.change(db,f.now,dict(action="create_group",title="First steps",
                                         members=["coordinator",self.other]))
            self.post=org_chat.post(db,f.now,dict(group_id=1,revision=1,
                        body="Can we try the example first?"),actor=self.other)["event_id"]
        f.start(40)

    def transport(self,*args,**kwargs):
        conn=dispatch.SharedDispatch.transport(self.f,*args,**kwargs)
        original=conn.request.side_effect
        def send(method,path,*,body,headers):
            original(method,path,body=body,headers=headers)
            self.packets.append(json.loads(json.loads(body)["input"]))
            doc=json.loads(conn.getresponse.return_value.getvalue())
            part=doc["output"][-1]["content"][0]
            part["text"]=json.dumps(dict(json.loads(part["text"]),**self.reply))
            conn.getresponse.return_value=reply(doc)
        conn.request.side_effect=send
        return conn

    def advance(self, actor="coordinator", **reply_fields):
        self.reply=reply_fields
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0",(self.f.now+85000,))
            db.execute("UPDATE org_minds SET next_at=0 WHERE id=?",(actor,))
        count=len(self.packets)
        self.assertTrue(self.f.tick(self.f.cold(),after=count*610))
        self.assertEqual(len(self.packets),count+1)
        self.assertEqual(self.packets[-1]["you"]["id"],actor)
        result=self.f.rows(self.f.owner,"SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")
        self.assertEqual(result,[("completed",)])
        return self.packets[-1]

    def ask(self, text):
        self.f.action("message",member_id="coordinator",body=text,request_id="question-"+str(len(self.packets)),
                      version=self.f.owner.settings()["version"])

    def notes(self,actor="coordinator"):
        with org_store.database(self.f.cold().swarm.db_path) as db:
            return org_perspective.changes(db,actor,self.f.now)

    def test_group_to_dm_to_revision_and_individual_recall(self):
        group=self.advance(memory=thought(evidence=f"post:{self.post}"))
        post=group["group_chats"][0]["posts"][0]
        self.assertEqual((post["sender"],post["id"]),(self.other,self.post))
        first,=self.notes()
        self.assertEqual(first["source"],"Group discussion · Marki")
        self.assertEqual(first["confidence"],"tentative")
        self.assertNotIn("working demo",str(self.advance()["memory"]))
        self.ask("Marki clarified he likes to try the demo when learning a new tool. What do we know about Marki?")
        with org_store.database(self.path) as db:
            original=db.execute("SELECT note_id FROM org_perspectives").fetchone()[0]
            message=db.execute("SELECT max(id) FROM org_events WHERE member_id='owner' AND kind='message'").fetchone()[0]
        packet=self.advance(memory=thought(replaces=original,confidence="likely",
            thought="Marki likes hands-on introductions to unfamiliar tools.",
            why="Jag clarified the scope. It is a learning preference.",
            evidence=f"message:{message}"))
        view=next(x for x in packet["memory"] if x["id"]==original)
        self.assertIn("My impression (tentative)",view["body"])
        self.assertEqual(view["perspective"]["evidence"],"post:"+str(self.post))
        change,=self.notes()
        self.assertIn("working demo",change["previous"])
        self.assertIn("unfamiliar tools",change["body"])
        self.assertEqual(change["source"],"Private message")
        self.assertNotIn("working demo",str(self.advance(self.other)))
        self.assertEqual(self.notes(self.other),[])
        with org_store.database(self.path) as db:
            for actor, should in (("coordinator", True),(self.other,False)):
                result=cloud_tools.search(db,org_store.member(db,actor),"Marki",None,org_lineage.Inputs(),[],self.f.now)
                self.assertEqual("unfamiliar tools" in str(result),should)
                self.assertNotIn("working demo",str(result))
        self.assertNotIn("unfamiliar tools",str(cloud_view.snapshot(self.f.owner.swarm)))
        self.assertNotIn("unfamiliar tools",str(cloud_briefing.read(self.f.owner.swarm)))

    def test_personal_belief_and_goal_persist_through_distractions(self):
        self.advance(memory=thought(kind="belief",subject="Access",attention="core",
            thought="People should be able to check a claim without trusting us.",why="An explorer is not a proof."))
        self.advance(memory=thought(kind="goal",subject="Syscoin onboarding",attention="active",
            thought="Let newcomers verify their first transfer.",why="It is a small test of the experience."))
        with org_store.database(self.path,write=True) as db:
            for n in range(48):
                org_store.remember(db,self.f.now+900+n,"owner","personal",org_store.member(db,"coordinator"),
                                   "note",f"Unrelated {n}","Buy groceries","Notebook")
        current=self.advance()
        self.assertIn("without trusting",str(current["memory"]))
        self.assertIn("first transfer",str(current["memory"]))
        self.assertLess(len(current["memory"]),12)
        self.assertEqual(self.f.rows(self.f.owner,"SELECT count(*) FROM org_notes WHERE kind='core'"),[(0,)])

    def test_unseen_evidence_and_cross_member_edit_do_not_change_anyone(self):
        self.advance(memory=thought(evidence="post:99999"))
        self.assertEqual(self.notes(),[])
        self.advance(memory=thought())
        with org_store.database(self.path) as db:
            original=db.execute("SELECT note_id FROM org_perspectives").fetchone()[0]
        self.advance(self.other,memory=thought(replaces=original))
        self.assertEqual(self.notes(self.other),[])
        self.assertEqual(len(self.notes()),1)
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,original,now=self.f.now+1800)
        self.assertEqual(self.notes(),[])
    def test_reflection_drives_a_step_and_only_the_shared_lesson_crosses_teams(self):
        self.advance(memory=thought(kind="belief",attention="core",evidence=f"post:{self.post}"))
        with org_store.database(self.path) as db:
            origin=db.execute("SELECT note_id FROM org_perspectives").fetchone()[0]
        self.advance()
        self.assertNotIn("action",self.notes()[0])
        step="Offer a first-run example before the long guide."
        lesson="Try the quickstart in a fresh wallet before publishing."
        self.advance(focus=dict(step=step, inspired_by=origin, feeling="concerned"),team_lesson=lesson)
        effect=self.notes()[0]["action"]
        self.assertEqual((effect["step"],effect["applied"]),(step,0))
        self.f.action("message",member_id=self.other,body="How should we try the quickstart in a fresh wallet?",
                      request_id="follow-lesson",version=self.f.owner.settings()["version"])
        other=self.advance(self.other,focus=dict(step="Add a wallet walkthrough.",inspired_by=effect["lesson"],
                                                 feeling="curious"))
        self.assertNotIn("working demo",str(other))
        self.assertNotIn("recent_mood",other)
        self.assertIn(lesson,str(other["memory"]))
        self.assertEqual(self.notes()[0]["action"]["applied"],1)
        self.assertEqual(self.advance()["recent_mood"]["feeling"],"concerned")
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,effect["lesson"],now=self.f.now+4000)
        self.assertNotIn("applied",self.notes()[0]["action"])

    def test_a_linked_step_can_leave_the_mood_and_its_age_alone(self):
        def step(feeling):
            return self.advance(focus=dict(step="Check the next draft.",inspired_by=0,feeling=feeling))
        step("warm")
        original = step("")["recent_mood"]
        later = step("neutral")["recent_mood"]
        self.assertEqual((original["feeling"],later["feeling"]), ("warm","warm"))
        self.assertLess(later["weight"], original["weight"])
        self.assertNotIn("recent_mood", self.advance())

    def test_unseen_note_ids_never_credit_a_shared_lesson_and_mood_fades(self):
        from studio import org_affect
        self.advance(focus=dict(step="Set up a walk-through.",inspired_by=999,feeling="skeptical"))
        with org_store.database(self.f.cold().swarm.db_path) as db:
            for age, weight in ((0,1.0),(2400,0.5),(4800,0.25),(14400,None)):
                current={}
                org_affect.attach(db,"coordinator",self.f.now+age,current)
                self.assertEqual(current.get("recent_mood",{}).get("weight"),weight)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_influences'").fetchone())


    def test_coordinators_team_lesson_belongs_at_the_leads_table(self):
        self.advance(team_lesson="Keep the Juniper walkthrough runnable offline.")
        with org_store.database(self.f.cold().swarm.db_path,write=True) as db:
            boss=org_store.member(db,"coordinator")
            org_store.remember(db,self.f.now,"coordinator","personal",boss,"note","Juniper",
                              "An unshared thought on Juniper.","Private")
            def recall(actor):
                return str(cloud_tools.search(db,org_store.member(db,actor),"Juniper",None,
                   org_lineage.Inputs(),[],self.f.now))
            staff=db.execute("""SELECT id FROM org_members WHERE sector='engineering'
                AND rank='staff' AND active=1 LIMIT 1""").fetchone()[0]
            self.assertIn("unshared thought",recall("coordinator"))
            self.assertIn("walkthrough runnable",recall("engineering"))
            self.assertNotIn("unshared thought",recall("engineering"))
            self.assertNotIn("walkthrough runnable",recall(staff))
            self.assertNotIn("unshared thought",recall(staff))


    def test_first_hand_voice_evidence_can_change_a_view_and_follows_withdrawal(self):
        import secrets
        from studio import cloud_voice
        ticket=secrets.token_urlsafe(24)
        cloud_voice.reserve(self.f.owner,"coordinator",ticket)
        cloud_voice.mark_live(self.f.owner,ticket,"synthetic")
        cloud_voice.process(self.f.owner,ticket,dict(lines=[{"id":"event1","from":0,"to":450,
            "role":"user","text":"Marki wants to run the example before the lecture."}]))
        cloud_voice.end(self.f.owner,ticket)
        note=self.f.rows(self.f.owner,"SELECT note FROM org_spoken")[0][0]
        self.ask("What did you learn about our workshop?")
        first=self.advance(memory=thought(evidence=f"voice:{note}"))
        self.assertEqual(first["recent_dialogue"][-1]["note"],note)
        self.assertIn("working demo",str(self.notes()))
        def owner_view():
            return json.loads(self.f.cold().owner_action("messages",{},"coordinator").body)
        self.assertEqual(owner_view()["learning"][0]["source"],f"Voice note #{note}")
        self.advance(memory=thought(subject="Wrong observation",evidence="voice:99999"))
        self.assertNotIn("Wrong observation",str(self.notes()))
        with org_store.database(self.path,write=True) as db:
            org_knowledge.withdraw(db,note,now=self.f.now+3200)
        self.assertNotIn("working demo",str(self.notes()))
        self.assertNotIn("learning",owner_view())
