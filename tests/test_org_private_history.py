"""Offline private replies and Live lookups share a member-bound history."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_voice, org_knowledge, org_runtime, org_store as store
from tests import test_cloud_direct as direct, test_cloud_direct_review as reviewed


class PrivateHistory(TestCase):
    def setUp(self):
        f=self.f=direct.Direct()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        clock=self.enterContext(patch.object(cloud_voice,"time",wraps=cloud_voice.time))
        clock.time.side_effect=lambda:f.now
        f.s.config.deployment="offline"
        f.swarm.org_index=Mock()
        f.swarm.org_index.query.return_value=None
        self.actor="coordinator"
        self.calls=0

    def bury(self,count=72):
        f=self.f
        with store.database(f.path,write=True) as db:
            for i in range(count):
                store.event(db,f.now,"owner","message","Unrelated",f"Check item {i}?",peer=self.actor)
        f.now+=1

    def open(self):
        f=self.f
        self.calls+=1
        self.ticket=f"offline-private-history-{self.calls}"
        profile,_=cloud_voice.reserve(f.s,self.actor,self.ticket)
        cloud_voice.mark_live(f.s,self.ticket,"local")
        self.started=f.now
        return profile

    def speak(self,text,role="user"):
        f=self.f
        start=(f.now-self.started)*1000
        part=dict(id=f"part-{start}",text=text,role=role,**{"from":start,"to":start+500})
        f.now+=1
        result=cloud_voice.process(f.s,self.ticket,dict(lines=[part]))
        self.assertEqual(result["saved"],1)
        with store.database(f.path) as db:
            return db.execute("SELECT max(note) FROM org_spoken").fetchone()[0]

    def lookup(self,query):
        tool=dict(name="search_studio",call_id="offline_lookup",arguments=json.dumps(dict(query=query)))
        events=cloud_voice.process(self.f.s,self.ticket,dict(tools=[tool]))["events"]
        return json.loads(next(e["item"]["output"] for e in events if e["type"]=="response.item.create"))

    def test_quote_alone_selects_its_latest_correction_after_other_updates(self):
        f=self.f
        first=f.post("My Avalon launch color is lavender.")["event_id"]
        second=f.post("Actually use turquoise instead.",reply_to=first)["event_id"]
        for i in range(12):
            f.now+=30
            f.post(f"Correction. The flight {i} fare is {200+i} EUR.")
        store.init(f.path,now=f.now)
        request=f.post("Does this still apply?",reply_to=first)
        self.assertEqual(f.ask(request)["state"],"answered")
        packet=json.loads(f.sent[0]["input"])
        self.assertIn("lavender",packet["messages"][0]["body"])
        self.assertEqual(packet["person"]["private_dialogue"][0]["ref"],f"dm:{second}")
        self.assertIn("turquoise",packet["person"]["private_dialogue"][0]["text"])

    def test_live_quoted_question_carries_the_update_before_the_new_message(self):
        f=self.f
        original=f.post("My Avalon color is violet.")["event_id"]
        update=f.post("Actually use turquoise instead.",reply_to=original)["event_id"]
        self.bury()
        self.open()
        question=f.post("Is this still current?",reply_to=original)["event_id"]
        delivery=cloud_voice.process(f.s,self.ticket,dict(lines=[]))
        self.assertEqual(delivery["through"],question)
        first,last=delivery["events"]
        self.assertIn("turquoise",first["content"])
        self.assertIn("dm:"+str(update),first["content"])
        self.assertIn("UTC",first["content"])
        self.assertIn("violet",last["content"])
        self.assertIn("Is this still current?",last["content"])
        self.assertEqual(cloud_voice.process(f.s,self.ticket,dict(through=question))["events"],[])
        cloud_voice.end(f.s,self.ticket)
        f.now+=2
        for i in range(2):
            profile=self.open()
            self.assertIn("turquoise",str(profile))
            self.assertNotIn("violet",str(profile))
            result=self.lookup("Is this still current?")
            self.assertNotIn("violet",str(result))
            self.assertEqual(result["dialogue"][0]["ref"],"dm:"+str(update))
            self.assertNotIn("turquoise",str(self.lookup("the regional engineering line")))
            cloud_voice.end(f.s,self.ticket)
            f.now+=2

    def test_stopped_and_redial_keep_corrected_preference_beyond_recent_history(self):
        f=self.f
        self.bury(14)
        first=f.post("My Avalon launch color is lavender.")["event_id"]
        self.bury()
        second=f.post("Actually use turquoise instead.",reply_to=first)["event_id"]
        self.bury()
        store.init(f.path,now=f.now)
        request=f.post("Which color did I choose for Avalon?")
        receipt=f.ask(request)
        self.assertEqual(receipt["state"],"answered")
        self.assertEqual(f.ask(request),receipt)
        self.assertEqual(len(f.sent),1)
        packet=json.loads(f.sent[0]["input"])
        rows=packet["person"]["private_dialogue"]
        self.assertLessEqual(len(store.compact(rows).encode()),1400)
        self.assertEqual(rows[0]["ref"],f"dm:{second}")
        self.assertEqual(rows[0]["speaker"],"owner")
        self.assertIn("turquoise",rows[0]["text"])
        self.assertNotIn("lavender",str(packet))
        self.assertNotIn("dialogue",packet["memory"])
        live=self.open()
        self.assertIn(f"dm:{second}",live["instructions"])
        self.assertIn("turquoise",live["instructions"])
        self.assertNotIn("lavender",str(live))
        self.assertIn("turquoise",str(self.lookup("Avalon color")["dialogue"]))
        old=self.lookup(f"@dialogue:dm:{first}")["dialogue"]
        self.assertEqual([(r["ref"],r["kind"]) for r in old],
                         [(f"dm:{second}","correction"),(f"dm:{first}","historical")])
        self.assertEqual(len(f.sent),1)

    def test_voice_pointer_preserves_speaker_and_scope_even_if_ids_overlap(self):
        f=self.f
        self.open()
        user=self.speak("My Moonstone launch time is noon.")
        own=self.speak("I suggested dawn for Moonstone.","assistant")
        another=f.post("The other member's team prefers orange.",actor="marketing")
        self.assertFalse(self.lookup(f"@dialogue:dm:{another['event_id']}")["dialogue"])
        for note,speaker,word in ((user,"owner","noon"),(own,"you","dawn")):
            query=f"@dialogue:voice:{note}"
            result=self.lookup(query)
            row,=result["dialogue"]
            self.assertEqual((row["ref"],row["speaker"]),(f"voice:{note}",speaker))
            self.assertIn(word,row["text"])
            with store.database(f.path) as db:
                for actor,shared in (("marketing",False),(self.actor,True)):
                    who=store.member(db,actor)
                    profile=cloud_voice.setup(db,who,f.now,"offline",shared=shared)
                    self.assertNotIn("Moonstone",str(profile))
                    self.assertNotIn(f"voice:{note}",str(profile))
                    hidden=cloud_voice._memory(db,who,query,f.now,f.swarm.org_index,shared)
                    self.assertFalse(hidden.get("dialogue") or hidden["matches"])
        f.swarm.org_index.query.assert_not_called()
        cloud_voice.end(f.s,self.ticket)
        store.init(f.path,now=f.now)
        self.assertEqual(f.ask(f.post(f"@dialogue:voice:{own}"))["state"],"answered")
        result=json.loads(f.sent[0]["input"])["memory"]["dialogue"]
        self.assertEqual(result[0]["speaker"],"you")
        self.assertIn("dawn",result[0]["text"])

    def test_long_private_message_keeps_a_pointer_and_loads_the_full_detail_locally(self):
        f=self.f
        self.bury(14)
        body="My Alder budget is fixed. "+"Keep the label unchanged. "*18+"Use 0.0025 SYS, not 0.025 SYS."
        item=f.post(body)
        ref=f"dm:{item['event_id']}"
        self.bury()
        profile=self.open()
        self.assertIn(ref,profile["instructions"])
        self.assertNotIn(body,str(profile))
        match,=self.lookup("@dialogue:"+ref)["dialogue"]
        self.assertEqual((match["speaker"],match["text"]),("owner",body))
        self.assertFalse(f.sent)
        self.assertEqual(f.ask(f.post("@dialogue:"+ref))["state"],"answered")
        self.assertEqual(len(f.sent),1)
        packet=json.loads(f.sent[0]["input"])
        self.assertEqual(packet["memory"]["dialogue"],[match])

    def test_withdrawal_before_dispatch_is_free_and_removes_the_pointer(self):
        f=self.f
        self.open()
        note=self.speak("My Marigold release time is midday.")
        def remove(_):
            with store.database(f.path,write=True) as db:
                self.assertTrue(org_knowledge.withdraw(db,note,now=f.now))
            return "fixture-only"
        f.sector.side_effect=remove
        data=f.post("When is the Marigold release?")
        self.assertEqual(f.ask(data)["state"],"saved")
        self.assertFalse(f.sent)
        self.assertFalse(self.lookup(f"@dialogue:voice:{note}")["dialogue"])
        cloud_voice.end(f.s,self.ticket)
        store.init(f.path,now=f.now)
        with store.database(f.path) as db:
            self.assertEqual(org_runtime.allowance(db,f.now)["calls"],0)
        profile=self.open()
        self.assertNotIn(f"voice:{note}",str(profile))
        self.assertNotIn("midday",str(profile))
        self.assertIn("When is the Marigold release?",str(profile["input"]))

    def test_spoken_correction_during_direct_reply_saves_usage_only(self):
        f=self.f
        self.open()
        note=self.speak("My Juniper launch color is magenta.")
        def correct():
            self.speak("Correction, my Juniper launch color is teal instead.")
            return direct.reply(direct.response(dict(answer="Magenta.")))
        f.transport.getresponse.side_effect=correct
        data=f.post("Which Juniper launch color did I choose?")
        self.assertEqual(f.ask(data)["state"],"unconfirmed")
        self.assertEqual(f.ask(data)["state"],"unconfirmed")
        self.assertEqual(len(f.sent),1)
        with store.database(f.path) as db:
            self.assertEqual(org_runtime.allowance(db,f.now)["calls"],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
        recalled=self.lookup("Juniper launch color")
        self.assertNotIn("magenta",str(recalled).lower())
        self.assertIn("teal",str(recalled))
        self.assertEqual(self.lookup(f"@dialogue:voice:{note}")["dialogue"][0]["kind"],"correction")


class PrivateReview(TestCase):
    def test_only_explicit_private_detail_supplies_a_reviewed_quote(self):
        f=reviewed.DirectReview()
        self.addCleanup(f.doCleanups)
        f.setUp()
        source=f.seed()
        f.bury(72)
        report,packet=f.ask(f"@dialogue:dm:{source}")
        self.assertNotIn(reviewed.FACT,str(packet["history"]))
        row,=packet["memory"]["dialogue"]
        self.assertEqual(row["speaker"],"you")
        self.assertIn(reviewed.FACT,row["text"])
        f.correct(withdraw=True)
        f.check_hidden(report)
        with store.database(f.f.path) as db:
            who=store.member(db,reviewed.ACTOR)
            hidden=cloud_voice._memory(db,who,f"@dialogue:dm:{source}",f.f.now,None,False)
            self.assertFalse(hidden["dialogue"])
