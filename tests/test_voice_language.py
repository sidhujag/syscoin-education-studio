"""Inspect actual private and Meet session payloads, with no audio or transport."""
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

from studio import cloud_voice, org_spoken, org_store as store

if not find_spec("agents"):
    raise SkipTest("Session profiles need the hosted Agents SDK.")


class VoiceLanguage(TestCase):
    def test_no_history_does_not_suggest_a_previous_conversation(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        store.init(path,now=now)
        with store.database(path) as db:
            for actor, in db.execute("SELECT id FROM org_members WHERE active"):
                profile=cloud_voice.setup(db,store.member(db,actor),now,"offline")
                opener,=profile["input"]
                self.assertEqual(opener["role"],"developer")
                self.assertIn("first known private exchange",opener["content"][0]["text"])
                self.assertNotIn("Pick up from your latest conversation",profile["instructions"])
                self.assertNotIn("Use recent dialogue to continue",profile["instructions"])
                self.assertIn("No prior dialogue is attached",profile["instructions"])
                self.assertIn("search_studio",profile["instructions"])

    def test_new_private_call_retains_earlier_sources_without_assigning_them_to_today(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        store.init(path,now=now)
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=path),
            config=SimpleNamespace(model="offline",deployment="test"),
            vault=SimpleNamespace(metadata=lambda:dict(revision=1,configured=True)))
        actor="engineering"
        clock=self.enterContext(patch.object(cloud_voice,"time",wraps=cloud_voice.time))
        clock.time.return_value=now
        for i,(room,role,words) in enumerate([("","assistant","I suggested the launch theme."),
                    ("meeting","user","I prefer the green logo."),("","user","Could you review the guide?")]):
            ticket=f"local-test-call-number-{i}"
            clock.time.return_value=now+i*100
            profile,_=cloud_voice.reserve(service,actor,ticket,room=room)
            if i==0:
                self.assertEqual([i["role"] for i in profile["input"]],["developer"])
            cloud_voice.mark_live(service,ticket,"offline")
            with store.database(path,write=True) as db:
                call,who=cloud_voice.current(db,service,ticket,clock.time())
                org_spoken.write(db,call,who,[{"id":"item","role":role,"from":0,"to":400,"text":words}],clock.time()+1)
            cloud_voice.end(service,ticket)
        store.init(path,now=now+86400)
        clock.time.return_value=now+86400
        profile,_=cloud_voice.reserve(service,actor,"local-test-call-after-restart")
        lines=[item["content"][0]["text"] for item in profile["input"]]
        self.assertEqual([x["role"] for x in profile["input"]],["assistant","user","user","developer"])
        self.assertIn("casual hello",lines[-1])
        self.assertIn("Earlier Studio call · you",lines[0])
        self.assertIn("Earlier Meet · unidentified participant",lines[1])
        self.assertIn("Earlier Studio call · owner",lines[2])
        self.assertIn("Could you review the guide?",lines[2])
        self.assertIn("new call",profile["instructions"])
        self.assertNotIn("Pick up from your latest conversation",profile["instructions"])
        self.assertIn("earlier questions",profile["instructions"])
        self.assertIn("your own words",profile["instructions"])
        with store.database(path) as db:
            self.assertEqual(cloud_voice.setup(db,store.member(db,actor),clock.time(),"offline",shared=True)["input"],[])
            other=cloud_voice.setup(db,store.member(db,"marketing"),clock.time(),"offline")["input"]
            self.assertEqual([x["role"] for x in other],["developer"])
            self.assertIn("first known private exchange",str(other))

    def test_draft_is_private_context_after_redial_and_never_spoken_evidence(self):
        from studio import org_voice_recall
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        store.init(path,now=now)
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=path),
            config=SimpleNamespace(model="offline",deployment="test"),
            vault=SimpleNamespace(metadata=lambda:dict(revision=1,configured=True)))
        actor="engineering"
        self.enterContext(patch.object(cloud_voice,"time",wraps=cloud_voice.time)).time.return_value=now
        for room in ("","meeting"):
            ticket="local-test-draft-call-"+room
            cloud_voice.reserve(service,actor,ticket,room=room)
            cloud_voice.mark_live(service,ticket,"offline")
            with store.database(path,write=True) as db:
                call,who=cloud_voice.current(db,service,ticket,now)
                line={"id":"answer","role":"draft","from":0,"to":400,"text":"All set."}
                self.assertEqual(org_spoken.write(db,call,who,[line],now),1)
                self.assertEqual(org_spoken.write(db,call,who,[line],now),0)
                with self.assertRaises(store.Conflict):
                    org_spoken.write(db,call,who,[dict(line,role="assistant")],now)
            cloud_voice.end(service,ticket)
        store.init(path,now=now+60)
        with store.database(path) as db:
            history=org_spoken.history(db,actor,now+60)
            self.assertEqual([(r["role"],r["playback"]) for r in history],[("assistant","unconfirmed")]*2)
            self.assertEqual(org_voice_recall.rows(db,actor,now+60),[])
            member=store.member(db,actor)
            private=cloud_voice.setup(db,member,now+60,"offline")
            self.assertIn("[Voice draft, playback unconfirmed] All set.",str(private["input"]))
            self.assertNotIn("All set.",str(cloud_voice.setup(db,member,now+60,"offline",shared=True)))

    def test_live_speaker_controls_language_across_members_and_channels(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        store.init(path,now=now)
        with store.database(path,write=True) as db:
            actors=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active")]
            self.assertGreater(len(actors),30)
            for actor in actors:
                store.event(db,now,"owner","message","Owner direction",
                    "La última conversación fue en español.",peer=actor)
            for actor in actors:
                for shared in (False,True):
                    profile=cloud_voice.setup(db,store.member(db,actor),now+1,"offline",shared=shared)
                    guide=profile["instructions"]
                    self.assertIn("ask the speaker to repeat just that part", " ".join(guide.split()))
                    self.assertNotIn("Spanish by default",guide)
                    self.assertIn("open in English",guide)
                    self.assertIn("Switch immediately",guide)
                    self.assertIn("When speaking Spanish",guide)
                    self.assertIn("Latin American",guide)
                    self.assertIn("Spain",guide)
                    self.assertIn("interpret",guide)
                    self.assertIn("current speaker",profile["delegation"]["responses"]["instructions"])
                    self.assertEqual("última conversación" in str(profile["input"]),not shared)
                    if not shared:
                        self.assertIn("Earlier Studio · owner",profile["input"][0]["content"][0]["text"])
                    self.assertEqual(profile["audio"]["output"]["voice"],cloud_voice.voice(actor))
