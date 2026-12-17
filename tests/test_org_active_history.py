"""Scripted worker and Responses turns against a disposable, private Studio."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import (cloud_tools, cloud_voice, org_capacity, org_knowledge, org_lineage, org_review_links,
                    org_sessions, org_spoken, org_store as store)
from tests import test_cloud_context as wire, test_org_quality as quality, test_org_runtime as worker


ACTOR="coordinator"
OLD="My favorite Orchid color is vermilion."
NEW="My favorite Orchid color is lavender."
QUESTION="Which Orchid color do I prefer?"
FINDING="Red v12 returned a block hash."


class ActiveHistory(TestCase):
    def setUp(self):
        p=self.p=wire.Packet()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.f=p.f

    def bury(self,body=OLD,*,actor=ACTOR,own=False,job=None):
        # Neither head nor tail samples or a transient prompt window can supply this middle row.
        with store.database(self.f.path,write=True) as db:
            def filler(n,at):
                for i in range(n):
                    store.event(db,at,"owner","message","Earlier",f"Did you see example {i}?",peer=actor)
            filler(16,self.f.now-400)
            if own:
                key=store.event(db,self.f.now-350,actor,"owner_update","Reply",body,peer="owner")
            else:
                key=store.event(db,self.f.now-350,"owner","message","Earlier",body,peer=actor)
            if job:
                org_review_links.bind(db,key,{job})
            if own:
                for i in range(8):
                    store.event(db,self.f.now-305,actor,"owner_update","Other",f"Example {i} checked.",peer="owner")
            filler(90,self.f.now-300)
            return key

    def speak(self,body=OLD,*,channel="Studio call"):
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,ACTOR)
            call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                VALUES(?,?,?,?,?,?,'ended',1,'') RETURNING *""",(channel,ACTOR,channel,who["sector"],f.now-5,f.now+10)).fetchone()
            lines=[dict(id="part_01",role="user",text=body,to=900,**{"from":0})]
            org_spoken.write(db,call,who,lines,f.now)
            org_spoken.write(db,call,who,lines,f.now)
            return db.execute("SELECT note FROM org_spoken WHERE call=?",(call["id"],)).fetchone()[0]

    def recall(self,query):
        self.p.lookup=query
        first=wire.content(self.p.turn(question=QUESTION))
        self.assertEqual(len(self.p.packets),2)
        return first,json.loads(self.p.packets[-1]["input"][-1]["output"])

    def test_cold_worker_keeps_a_middle_statement_without_an_extra_call(self):
        key=self.bury()
        self.bury(NEW,actor="engineering")
        store.init(self.f.path,self.f.now)
        packet=wire.content(self.p.turn(question=QUESTION))
        self.assertEqual(len(self.p.packets),1)
        self.assertNotIn("_chat_sources",packet)
        self.assertNotIn(NEW,str(packet))
        rows=packet["private_dialogue"]
        self.assertLessEqual(len(store.compact(rows).encode()),1400)
        self.assertEqual(rows,[dict(text=OLD,ref=f"dm:{key}",kind="fact",speaker="owner",
                                    at="2027-01-15 07:54:10 UTC")])

    def test_natural_topic_can_recall_without_an_explicit_id(self):
        key=self.bury()
        _,result=self.recall("Orchid color")
        self.assertEqual(result["dialogue"][0]["ref"],f"dm:{key}")

    def test_exact_recall_recovers_original_speaker(self):
        key=self.bury(own=True)
        first,result=self.recall(f"@dialogue:dm:{key}")
        self.assertNotIn(OLD,str(first))
        row,=result["dialogue"]
        self.assertEqual((row["speaker"],row["text"]),("you",OLD))

    def test_spoken_statement_and_typed_correction_hide_superseded_detail(self):
        key=self.speak()
        with store.database(self.f.path,write=True) as db:
            newer=store.event(db,self.f.now-1,"owner","message","Changed",NEW,peer=ACTOR)
        first,result=self.recall(f"@dialogue:voice:{key}")
        self.assertNotIn(OLD,str(first))
        self.assertEqual(first["private_dialogue"][0]["text"],NEW)
        current,prior=result["dialogue"]
        self.assertEqual((current["ref"],current["speaker"]),(f"dm:{newer}","owner"))
        self.assertEqual((prior["text"],prior["kind"],prior["replaced_by"]),(OLD,"historical",current["ref"]))

    def test_unread_correction_is_present_only_in_current_mail(self):
        self.bury()
        context=wire.content(self.p.turn(question=NEW))
        self.assertNotIn(OLD,str(context))
        self.assertEqual(str(context).count(NEW),1)

    def no_dialogue(self,*,group=False):
        key=self.bury()
        self.p.lookup=f"@dialogue:dm:{key}"
        first=wire.content(self.p.turn(question=QUESTION if group else "",group=group))
        self.assertNotIn("private_dialogue",first)
        self.assertNotIn("@dialogue:",str(self.p.packets[0]))
        self.assertNotIn("dialogue",json.loads(self.p.packets[-1]["input"][-1]["output"]))
        return first

    def test_shared_room_does_not_gain_private_history_or_exact_lookup(self):
        self.no_dialogue(group=True)

    def test_batched_dm_and_new_group_post_do_not_mix(self):
        self.f.ask(ACTOR,QUESTION)
        packet=self.no_dialogue(group=True)
        self.assertTrue(packet["messages"])
        self.assertTrue(packet["group_chats"][0]["posts"])

    def test_batched_dm_and_colleague_question_do_not_mix(self):
        self.f.ask(ACTOR,QUESTION)
        with store.database(self.f.path,write=True) as db:
            store.event(db,self.f.now,"engineering","handoff","Lead","Inspect the agenda.",peer=ACTOR,notify=True)
        self.assertEqual(len(self.no_dialogue()["messages"]),2)

    def voice_task(self,channel):
        self.speak(QUESTION,channel=channel)
        with store.database(self.f.path,write=True) as db:
            call=db.execute("SELECT * FROM org_calls").fetchone()
            cloud_voice._remember(db,call,store.member(db,ACTOR),self.f.now,"sample",QUESTION,"",work=True)

    def test_task_requested_in_meet_cannot_recall_private_dialogue(self):
        self.voice_task("Meet")
        self.assertEqual(self.no_dialogue()["voice_request"]["source"],"Meet")

    def test_task_requested_in_private_call_has_one_anchored_response(self):
        key=self.bury()
        self.voice_task("Studio call")
        first=wire.content(self.p.turn(question=""))
        self.assertEqual(first["private_dialogue"][0]["ref"],f"dm:{key}")
        self.assertEqual(len(self.p.packets),1)
        self.assertIsNotNone(self.f.one("SELECT seen_turn FROM org_voice_tools")[0])

    def test_unrelated_arrival_does_not_discard_paid_reply(self):
        self.bury()
        self.p.during=lambda:self.f.ask(ACTOR,"What time is the next check-in?")
        first=wire.content(self.p.turn(question=QUESTION))
        self.assertEqual(first["private_dialogue"][0]["text"],OLD)
        self.assertEqual(len(self.p.packets),1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE unread=1 AND member_id='owner'")[0],1)

    def test_references_do_not_change_the_audience(self):
        key=self.bury(actor="engineering")
        meet=self.speak(channel="Meet")
        dm=self.f.ask(ACTOR,QUESTION)
        private=dict(messages=[dict(id=dm,sender="owner",kind="message",body=QUESTION)])
        with store.database(self.f.path) as db:
            def search(query,context):
                return cloud_tools.search(db,store.member(db,ACTOR),query,None,org_lineage.Inputs(),
                                          [],self.f.now,context=context)
            for query in (f"@dialogue:dm:{key}",f"@dialogue:voice:{meet}","@dialogue:dm:broken"):
                self.assertEqual(search(query,private).get("dialogue"),[])
            for context in (None,{},dict(private,simulation=True),dict(private,group_request={"posts":[1]}),
                            dict(private,voice_request=dict(source="Meet",note=meet))):
                self.assertEqual(search("@dialogue",context),{"matches":[]})

    def reviewed(self):
        q=quality.Quality()
        f=self.f
        f.swarm.org_parallelism=2
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
            q.configure(db,f.swarm.org_api_model)
            q.boss=store.member(db,quality.AUTHOR)["parent_id"]
            job=q.launch(db)
            source=q.finish(db,job)
            self.assertEqual(q.review(db,quality.vote(job)),"met")
            org_sessions.configure(db,f.now+10,dict(revision=1,daily=0),model=wire.MODEL,key_revision=1)
        f.now+=4*86400
        key=self.bury(FINDING,own=True,job=job)
        self.p.lookup=f"@dialogue:dm:{key}"
        self.p.memory=FINDING
        return source

    def withdraw(self,source):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=self.f.now))

    def test_on_demand_review_quote_carries_its_source_to_new_memory(self):
        source=self.reviewed()
        first,result=self.recall(self.p.lookup)
        self.assertNotIn(FINDING,str(first))
        self.assertEqual(result["dialogue"][0]["text"],FINDING)
        sql="SELECT withdrawn_at FROM org_notes WHERE source='Personal reflection' AND body=?"
        self.assertIsNone(self.f.one(sql,FINDING)[0])
        self.withdraw(source)
        self.assertIsNotNone(self.f.one(sql,FINDING)[0])

    def interrupted_lookup(self,*,before):
        source=self.reviewed()
        original=cloud_tools.continuation
        def lookup(*args,**kwargs):
            result=original(*args,**kwargs)
            if before:
                self.withdraw(source)
            return result
        def withdraw_in_flight():
            if len(self.p.packets)==2:
                self.withdraw(source)
        self.p.during=withdraw_in_flight
        self.f.ask(ACTOR,QUESTION)
        with patch.object(cloud_tools,"continuation",lookup):
            self.assertTrue(self.f.tick())
        self.assertEqual(len(self.p.packets),1 if before else 2)
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",0 if before else 1))
        self.assertFalse(self.f.rows("SELECT id FROM org_notes WHERE body=?",FINDING))
        self.assertFalse(self.f.rows("SELECT report FROM org_chat_answers"))

    def test_newly_recalled_source_checked_before_followup_send(self):
        self.interrupted_lookup(before=True)

    def test_newly_recalled_source_checked_before_commit(self):
        self.interrupted_lookup(before=False)


class ActiveChanges(TestCase):
    def change(self,when):
        f=worker.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            store.event(db,f.now-300,"owner","message","Color",OLD,peer=ACTOR)
            for i in range(90):
                store.event(db,f.now-200,"owner","message","Earlier",f"Did you see example {i}?",peer=ACTOR)
        f.restart()
        f.ask(ACTOR,"Good morning!")
        self.assertTrue(f.tick(**{when:lambda:f.ask(ACTOR,NEW)},report=OLD,memory=OLD))
        self.assertEqual(tuple(f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",int(when=="during")))
        self.assertFalse(f.rows("SELECT report FROM org_chat_answers"))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body=?",OLD))
        self.assertTrue(f.tick(after=30))
        self.assertNotIn(OLD,str(f.sent[-1]))
        self.assertIn(NEW,str(f.sent[-1]))

    def test_before_first_send(self):
        self.change("before")

    def test_before_first_commit(self):
        self.change("during")
