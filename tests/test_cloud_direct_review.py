"""A stopped answer must inherit only reviewed evidence the member actually saw."""
import json
from unittest import TestCase

from studio import cloud_voice, org_capacity, org_chat, org_knowledge, org_review_links, org_spoken
from studio import org_store as store
from tests import test_cloud_direct as direct, test_org_quality as quality


FACT=quality.EVIDENCE[0]["quote"]
ANSWER="The supported conclusion was “"+FACT+"”"
OTHER="Bring the spare notebooks to tomorrow’s meeting."
ACTOR="engineering"


class DirectReview(TestCase):
    def setUp(self):
        f=self.f=direct.Direct()
        self.addCleanup(f.doCleanups)
        f.setUp()
        q=quality.Quality()
        with store.database(f.path,write=True) as db:
            org_capacity.start(db,2,f.now,deployment="",ceiling=2)
            q.configure(db,quality.ASTRA)
            q.boss=store.member(db,quality.AUTHOR)["parent_id"]
            self.job=q.launch(db)
            self.note=q.finish(db,self.job)
            self.assertEqual(q.review(db,quality.vote(self.job)),"met")
            self.assertFalse(store.settings(db)["enabled"])
        f.now+=10

    def seed(self,body=None,actor=ACTOR):
        with store.database(self.f.path,write=True) as db:
            event=store.event(db,self.f.now,actor,"owner","Previous answer",body or "Saffron trial. "+FACT+" "+OTHER)
            org_review_links.bind(db,event,{self.job})
            return event

    def bury(self,count=12):
        with store.database(self.f.path,write=True) as db:
            for i in range(count):
                store.event(db,self.f.now,ACTOR,"owner","Discussion",f"Weather update {i}.")

    def ask(self,question="Please elaborate.",answer=ANSWER,actor=ACTOR,**kwargs):
        f=self.f
        f.now+=1
        event=f.post(question,actor,**kwargs)
        f.transport.getresponse.side_effect=lambda:direct.reply(direct.response({"answer":answer}))
        receipt=f.ask(event)
        self.assertEqual(receipt["state"],"answered")
        self.assertEqual(f.ask(event),receipt)
        packet=json.loads(f.sent[-1]["input"])
        self.assertEqual(set(packet),{"person","memory","history","messages"})
        for msg in packet["history"]:
            self.assertFalse(set(msg)&{"event","reply_to","origins","job","id"})
        return receipt["report"],packet

    def correct(self,*,withdraw=False):
        f=self.f
        f.now+=1
        with store.database(f.path,write=True) as db:
            if withdraw:
                self.assertTrue(org_knowledge.withdraw(db,self.note,now=f.now))
            else:
                org_knowledge.supersede(db,self.note,now=f.now,title="Correction",
                    body="The trial could not be repeated.",source="Replacement check")

    def check_hidden(self,report,actor=ACTOR):
        f=self.f
        store.init(f.path,now=f.now)
        with store.database(f.path) as db:
            messages=org_chat.history(db,f.now,"dm:"+actor)["items"]
            row=next(m for m in messages if m["id"]==report)
            self.assertTrue(row.get("held"))
            earlier=org_spoken.history(db,actor,f.now)
            memory=cloud_voice._memory(db,store.member(db,actor),"Red v12 returned what?",f.now,None,False)
            for data in (messages,earlier,memory):
                self.assertNotIn(FACT,str(data))
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?",(report,)).fetchone()[0],ANSWER)

    def test_literal_history_survives_restart_only_while_current(self):
        self.seed()
        report,packet=self.ask()
        self.assertIn(FACT,str(packet["history"]))
        self.assertNotIn(FACT,str(packet["memory"]))
        self.correct(withdraw=True)
        self.check_hidden(report)
        self.assertEqual(len(self.f.sent),1)

    def test_explicit_old_quote_outside_both_windows(self):
        old=self.seed()
        self.bury(70)
        report,packet=self.ask(reply_to=old)
        self.assertIn(FACT,packet["messages"][0]["body"])
        self.assertNotIn(FACT,str(packet["history"])+str(packet["memory"]))
        self.correct()
        self.check_hidden(report)

    def test_recent_owner_followup_contains_only_a_visible_quote_of_the_origin(self):
        old=self.seed()
        self.bury(70)
        self.f.post("Please save this for later.",ACTOR,reply_to=old)
        report,packet=self.ask()
        self.assertIn(FACT,str(packet["history"]))
        self.correct()
        self.check_hidden(report)

    def test_old_answer_selected_only_by_memory(self):
        self.seed()
        self.bury()
        report,packet=self.ask("What was the Saffron trial?")
        self.assertNotIn(FACT,str(packet["history"]))
        self.assertIn(FACT,str(packet["memory"]["messages"]))
        self.assertFalse(any("id" in item for item in packet["memory"]["messages"]))
        self.correct(withdraw=True)
        self.check_hidden(report)

    def test_old_quote_selected_only_by_memory(self):
        old=self.seed()
        self.bury(70)
        self.f.post("Use this in the Jaunty comparison.",ACTOR,reply_to=old)
        self.bury()
        report,packet=self.ask("What was the Jaunty comparison?")
        self.assertNotIn(FACT,str(packet["history"]))
        self.assertIn(FACT,str(packet["memory"]["messages"][0]["reply"]))
        self.correct()
        self.check_hidden(report)

    def test_private_notebook_match_and_named_task(self):
        author,first=self.ask("What happened in Red v12?",actor=quality.AUTHOR)
        self.assertIn(FACT,str(first["memory"]["matches"]))
        leader,second=self.ask("Explain task #1.",actor="coordinator")
        self.assertIn(FACT,str(second["memory"]["tasks"]))
        self.correct(withdraw=True)
        self.check_hidden(author,quality.AUTHOR)
        self.check_hidden(leader,"coordinator")

    def test_hidden_tail_is_not_evidence_even_if_the_answer_guesses_it(self):
        old=self.seed("Notebooks and binders. "*15+FACT)
        self.bury(70)
        report,packet=self.ask(reply_to=old)
        self.assertIn("Notebooks",packet["messages"][0]["body"])
        self.assertNotIn(FACT,str(packet))
        self.correct()
        self.check_visible(report,ACTOR,ANSWER)

    def check_visible(self,report,actor,body):
        with store.database(self.f.path) as db:
            self.assertFalse(list(org_review_links.links(db,[report])))
            history=org_chat.history(db,self.f.now,"dm:"+actor)["items"]
            self.assertEqual(next(x["body"] for x in history if x["id"]==report),body)

    def test_topic_number_paraphrase_and_separate_sentence_are_unrelated(self):
        self.seed()
        answers=["Task #1 mentions Red v12.","The Red client supplied a hash in that run.",OTHER]
        reports=[self.ask(answer=answer)[0] for answer in answers]
        self.correct()
        for report,text in zip(reports,answers):
            self.check_visible(report,ACTOR,text)

    def test_same_words_do_not_claim_another_members_hidden_sources(self):
        self.seed()
        report,_=self.ask()
        controls=[]
        for member in ("marketing","auxpow"):
            key,packet=self.ask(actor=member)
            self.assertNotIn(FACT,str(packet))
            controls.append((member,key))
        self.correct()
        self.check_hidden(report)
        for member,key in controls:
            self.check_visible(key,member,ANSWER)

    def test_mixed_voice_window_does_not_treat_displaced_chat_as_shown(self):
        f=self.f
        self.seed()
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            call=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                VALUES('local',?,'Studio call','global',?,?,'live',7,'')""",(ACTOR,f.now+1,f.now+60)).lastrowid
            active=db.execute("SELECT * FROM org_calls WHERE id=?",(call,)).fetchone()
            f.now+=15
            frames=[dict(id=str(i),role="user",text=f"Weather update {i}.",
                         **{"from":i*1000,"to":i*1000+500}) for i in range(10)]
            self.assertEqual(org_spoken.write(db,active,store.member(db,ACTOR),frames,f.now),10)
        report,packet=self.ask("What is the weather?")
        self.assertEqual(len(packet["history"]),10)
        self.assertNotIn(FACT,str(packet))
        self.correct()
        self.check_visible(report,ACTOR,ANSWER)

    def test_recursive_direct_copy_retires_after_cold_reopen(self):
        self.seed()
        first,_=self.ask()
        self.bury(70)
        second,packet=self.ask(reply_to=first)
        self.assertIn(FACT,packet["messages"][0]["body"])
        self.correct(withdraw=True)
        self.check_hidden(second)

    def test_correction_before_send_keeps_the_call_unspent(self):
        f=self.f
        self.seed()
        def before(_):
            self.correct()
            return "fixture-only"
        f.sector.side_effect=before
        self.assertEqual(f.ask(f.post("Please elaborate.",ACTOR))["state"],"saved")
        self.assertFalse(f.sent)
        with store.database(f.path) as db:
            self.assertEqual(direct.org_runtime.allowance(db,f.now)["calls"],0)

    def test_correction_in_flight_saves_usage_without_answer(self):
        f=self.f
        old=self.seed()
        self.bury(70)
        def after():
            self.correct()
            return direct.reply(direct.response({"answer":ANSWER}))
        f.transport.getresponse.side_effect=after
        request=f.post("Please elaborate.",ACTOR,reply_to=old)
        self.assertEqual(f.ask(request)["state"],"unconfirmed")
        self.assertEqual(f.ask(request)["state"],"unconfirmed")
        self.assertEqual(len(f.sent),1)
        with store.database(f.path) as db:
            self.assertEqual(direct.org_runtime.allowance(db,f.now)["output_tokens"],34)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
