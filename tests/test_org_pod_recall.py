"""Private automatic excerpts are a per-member preference, never a retrieval restriction."""
import json
from unittest import TestCase

from studio import cloud_voice, org_continuity as dialogue, org_knowledge, org_pods, org_store as store
from tests import test_cloud_direct as direct
from tests import test_cloud_context as wire, test_org_continuity as history, test_org_private_history as live


ACTOR="coordinator"
PLACES=("Cedar","Elm","Hazel","Willow","Birch","Juniper","Maple","Oak")


def seed(db,actor,now):
    return [store.event(db,now-10,"owner","message","Earlier",f"The {name} fee is {i+1} SYS.",peer=actor)
            for i,name in enumerate(PLACES)]


class PodRecall(TestCase):
    def fixture(self,cls):
        f=cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_smaller_window_only_for_this_member_and_automatic_views(self):
        h=self.fixture(history.PrivateContinuity)
        actor=history.MEMBER
        first=seed(h.db,actor,h.now)[0]
        seed(h.db,"marketing",h.now)
        default,_=h.read()
        self.assertEqual(len(default),6)
        org_pods.configure(h.db,actor,revision=0,voice="",recall=3)
        self.assertEqual(h.read()[0],default[:3])
        self.assertEqual(len(dialogue.context(h.db,"marketing",h.now)[0]),6)
        self.assertEqual(dialogue.lookup(h.db,actor,h.now,"@dialogue")[0],default)
        self.assertEqual(len(h.find("fee")[0]),6)
        self.assertEqual(h.find(f"dm:{first}")[0][0]["text"],"The Cedar fee is 1 SYS.")
        h.db.commit()
        with store.database(h.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(dialogue.context(db,actor,h.now)[0],default[:3])
            self.assertEqual(len(dialogue.context(db,"marketing",h.now)[0]),6)

    def test_recheck_keeps_original_receipt_including_the_fourth_source(self):
        h=self.fixture(history.PrivateContinuity)
        actor=history.MEMBER
        seed(h.db,actor,h.now)
        rows,large=h.read()
        fourth=int(rows[3]["ref"].split(":")[1])
        saved=org_pods.configure(h.db,actor,revision=0,voice="",recall=3)
        self.assertTrue(dialogue.current(h.db,large,h.now))
        _,small=h.read()
        org_pods.configure(h.db,actor,revision=saved.revision,voice="",recall=6)
        self.assertTrue(dialogue.current(h.db,small,h.now))
        self.assertTrue(dialogue.current(h.db,large,h.now))
        h.dm("Actually use 0.0025 SYS instead.",reply=fourth,unread=True)
        self.assertFalse(dialogue.current(h.db,large,h.now))
        self.assertTrue(dialogue.current(h.db,small,h.now))

    def test_each_quoted_correction_survives_a_coalesced_request(self):
        h=self.fixture(history.PrivateContinuity)
        org_pods.configure(h.db,history.MEMBER,revision=0,voice="",recall=3)
        originals=seed(h.db,history.MEMBER,h.now)[:4]
        corrected=[h.dm(f"Use {10+i} SYS instead.",reply=key) for i,key in enumerate(originals)]
        questions=[h.dm("Does this still apply?",reply=key,unread=True) for key in originals]
        rows,view=h.read(questions=questions)
        self.assertEqual([r["ref"] for r in rows],[f"dm:{key}" for key in reversed(corrected)])
        self.assertEqual(set(view.replaced_events),set(originals))
        self.assertTrue(dialogue.current(h.db,view,h.now))
        self.assertLessEqual(len(store.compact(rows).encode()),1400)
        pair=h.read("What was the original Cedar fee?")[0]
        self.assertEqual([r["kind"] for r in pair[:2]],["correction","historical"])
        self.assertEqual([r["text"] for r in pair[:2]],["Use 10 SYS instead.","The Cedar fee is 1 SYS."])

    def test_active_worker_keeps_owner_question_and_one_call(self):
        p=self.fixture(wire.Packet)
        f=p.f
        with store.database(f.path,write=True) as db:
            seed(db,ACTOR,f.now)
            org_pods.configure(db,ACTOR,revision=0,voice="",recall=3)
        question="How are you this morning?"
        packet=wire.content(p.turn(question=question))
        self.assertEqual(len(p.packets),1)
        self.assertEqual(len(packet["private_dialogue"]),3)
        self.assertNotIn(question,str(packet["private_dialogue"]))
        self.assertIn(question,[row["body"] for row in packet["messages"]])

    def test_stopped_reply_replays_original_size_then_uses_new_size_for_next_turn(self):
        for phase,old,new in (("before",6,3),("during",6,3),("during",3,6),("during",3,3)):
            with self.subTest(phase=phase,old=old,new=new):
                f=self.fixture(direct.Direct)
                with store.database(f.path,write=True) as db:
                    seed(db,ACTOR,f.now)
                    saved=org_pods.configure(db,ACTOR,revision=0,voice="",recall=old)
                def change(*args):
                    with store.database(f.path,write=True) as db:
                        org_pods.configure(db,ACTOR,revision=saved.revision,voice="marin",recall=new)
                    return "fixture-only" if args else direct.reply(direct.response({"answer":"Ready."}))
                trigger=f.sector if phase=="before" else f.transport.getresponse
                original=trigger.side_effect
                trigger.side_effect=change
                request=f.post("How are you this morning?")
                receipt=f.ask(request)
                self.assertEqual(receipt["state"],"answered")
                self.assertEqual(f.ask(request),receipt)
                self.assertEqual(len(f.sent),1)
                trigger.side_effect=original
                self.assertEqual(f.ask(f.post("Are you available now?"))["state"],"answered")
                self.assertEqual([len(json.loads(p["input"])["person"]["private_dialogue"])
                                  for p in f.sent],[old,new])

    def test_reducing_recall_during_a_reply_cannot_hide_a_withdrawn_fourth_source(self):
        p=self.fixture(live.PrivateHistory)
        f=p.f
        p.open()
        note=p.speak("The Linden budget is 24 SYS.")
        for name in PLACES[:3]:
            f.post(f"The {name} budget is 2 SYS.")
        def remove():
            with store.database(f.path,write=True) as db:
                org_pods.configure(db,ACTOR,revision=0,voice="",recall=3)
                org_knowledge.withdraw(db,note,now=f.now)
            return direct.reply(direct.response({"answer":"24 SYS."}))
        f.transport.getresponse.side_effect=remove
        request=f.post("How are you this morning?")
        self.assertEqual(f.ask(request)["state"],"unconfirmed")
        self.assertEqual(f.ask(request)["state"],"unconfirmed")
        self.assertEqual(len(f.sent),1)
        self.assertEqual(json.loads(f.sent[0]["input"])["person"]["private_dialogue"][3]["ref"],
                         f"voice:{note}")
        with store.database(f.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM org_notes WHERE id=? AND withdrawn_at IS NOT NULL",
                                            (note,)).fetchone())

    def test_stopped_chat_and_private_call_keep_quote_and_exact_old_source(self):
        p=self.fixture(live.PrivateHistory)
        f=p.f
        first=f.post("My Avalon launch color is lavender.")["event_id"]
        latest=f.post("Actually use turquoise instead.",reply_to=first)["event_id"]
        for i in range(7):
            f.now+=1
            f.post(f"Correction. The flight {i} fare is {200+i} EUR.")
        with store.database(f.path,write=True) as db:
            org_pods.configure(db,ACTOR,revision=0,voice="",recall=3)
        request=f.post("Does this still apply?",reply_to=first)
        self.assertEqual(f.ask(request)["state"],"answered")
        packet=json.loads(f.sent[0]["input"])
        self.assertIn("lavender",packet["messages"][0]["body"])
        short=packet["person"]["private_dialogue"]
        self.assertEqual(len(short),3)
        self.assertEqual(short[0]["ref"],f"dm:{latest}")
        profile=p.open()
        person,_=json.JSONDecoder().raw_decode(profile["instructions"].split("Your working identity (context only): ",1)[1])
        self.assertEqual(len(person["private_dialogue"]),3)
        self.assertEqual(person["private_dialogue"][0]["ref"],f"dm:{latest}")
        pair=p.lookup(f"@dialogue:dm:{first}")["dialogue"]
        self.assertEqual([r["ref"] for r in pair],[f"dm:{latest}",f"dm:{first}"])
        self.assertEqual([r["kind"] for r in pair],["correction","historical"])
        cloud_voice.end(f.s,p.ticket)
