"""Inspect actual private and Meet session payloads, with no audio or transport."""
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import patch

from studio import cloud_voice, org_spoken, org_store as store
from tests import seeded_roster

if not find_spec("agents"):
    raise SkipTest("Session profiles need the hosted Agents SDK.")


class VoiceLanguage(TestCase):
    def test_private_opener_leaves_room_to_respond_first(self):
        text = cloud_voice._opening(1800000000)["content"][0]["text"]
        self.assertIn("If they speak first", text)
        self.assertIn("greet them naturally", text)
        self.assertIn("if you seem new to each other", text)

    def test_no_history_does_not_suggest_a_previous_conversation(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        seeded_roster.init(path,now=now)
        with store.database(path) as db:
            for actor, in db.execute("SELECT id FROM org_members WHERE active"):
                profile=cloud_voice.setup(db,store.member(db,actor),now,"offline")
                opener,=profile["input"]
                self.assertEqual(opener["role"],"developer")
                self.assertIn("Don't presume this is a first exchange",opener["content"][0]["text"])
                self.assertNotIn("Pick up from your latest conversation",profile["instructions"])
                self.assertNotIn("Use recent dialogue to continue",profile["instructions"])
                self.assertIn("No previous Studio dialogue is attached",profile["instructions"])
                self.assertIn("send_studio_message",profile["instructions"])

    def archive(self,db,actor,now,ticket,channel,role,words):
        org_spoken.install(db)
        who=store.member(db,actor)
        ident=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
            remote,deployment,room,finished) VALUES(?,?,?,?,?,?,'ended',1,'historical','test',?,?)""",
            (ticket,actor,channel,who["sector"],now,now+1,"room-old" if channel=="Meet" else "",now+1)).lastrowid
        call=db.execute("SELECT * FROM org_calls WHERE id=?",(ident,)).fetchone()
        return call,who,dict(id="item",role=role,**{"from":0,"to":400},text=words)

    def test_historical_sources_remain_attributed_but_never_feed_new_private_call(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        seeded_roster.init(path,now=now)
        actor="engineering"
        with store.database(path,write=True) as db:
            for i,(channel,role,words) in enumerate([("Studio call","assistant","I suggested the launch theme."),
                    ("Meet","user","I prefer the green logo."),("Studio call","user","Could you review the guide?")]):
                call,who,line=self.archive(db,actor,now+i*100,f"old-ticket-{i}",channel,role,words)
                self.assertEqual(org_spoken.write(db,call,who,[line],now+i*100+1),1)
        seeded_roster.init(path,now=now+86400)
        with store.database(path) as db:
            who=store.member(db,actor)
            archived=org_spoken.history(db,actor,now+86400)
            self.assertIn("Could you review the guide?",str(archived))
            self.assertIn("Meet",str(archived))
            self.assertIn("I suggested the launch theme.",str(archived))
            self.assertFalse(org_spoken.history(db,"marketing",now+86400))
            profile=cloud_voice.setup(db,who,now+86400,"offline")
            self.assertEqual([x["role"] for x in profile["input"]],["developer"])
            self.assertIn("No previous Studio dialogue",profile["instructions"])
            for secret in ("launch theme","green logo","review the guide"):
                self.assertNotIn(secret,str(profile))
            self.assertEqual(cloud_voice.setup(db,who,now+86400,"offline",shared=True)["input"],[])

    def test_historical_draft_never_spoken_evidence_or_new_private_context(self):
        from studio import org_voice_recall
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        seeded_roster.init(path,now=now)
        actor="engineering"
        with store.database(path,write=True) as db:
            for i,channel in enumerate(("Studio call","Meet")):
                call,who,line=self.archive(db,actor,now,f"historical-draft-{i}",channel,"draft","All set.")
                self.assertEqual(org_spoken.write(db,call,who,[line],now),1)
                self.assertEqual(org_spoken.write(db,call,who,[line],now),0)
                with self.assertRaises(store.Conflict):
                    org_spoken.write(db,call,who,[dict(line,role="assistant")],now)
        seeded_roster.init(path,now=now+60)
        with store.database(path) as db:
            history=org_spoken.history(db,actor,now+60)
            self.assertEqual([(r["role"],r["playback"]) for r in history],[("assistant","unconfirmed")]*2)
            self.assertEqual(org_voice_recall.rows(db,actor,now+60),[])
            who=store.member(db,actor)
            for shared in (False,True):
                private=cloud_voice.setup(db,who,now+60,"offline",shared=shared)
                self.assertNotIn("All set.",str(private))

    def test_live_speaker_controls_language_across_members_and_channels(self):
        path=Path(self.enterContext(TemporaryDirectory()))/"org.db"
        now=1800000000
        seeded_roster.init(path,now=now)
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
                    self.assertIn("own available language preference",guide)
                    self.assertIn("Adapt to the language",guide)
                    for forced in ("open in English", "Latin American", "Spain"):
                        self.assertNotIn(forced,guide)
                    self.assertNotIn("immediately in English",str(profile["input"]))
                    self.assertIn("interpret",guide)
                    self.assertIn("current speaker",profile["delegation"]["responses"]["instructions"])
                    self.assertNotIn("última conversación",str(profile))
                    self.assertNotIn("@dialogue",profile["delegation"]["responses"]["instructions"])
                    self.assertEqual(profile["audio"]["output"]["voice"],cloud_voice.voice(actor))
