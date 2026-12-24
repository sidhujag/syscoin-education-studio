"""Historical caption attribution, exact recall rechecks and private new speech."""
from unittest import TestCase

from studio import cloud_captions, cloud_voice, org_knowledge, org_voice_recall
from tests import test_org_attendance as calls
from tests.meet_legacy_fixture import seed


HEARD="We need to confirm item one."


class MeetText(TestCase):
    def setUp(self):
        self.meet=calls.Attendance()
        self.addCleanup(self.meet.doCleanups)
        self.meet.setUp()
        self.f=self.meet.f
        self.ticket=self.meet.join(self.meet.peer)
        self.track=cloud_captions.Captions(None,"test",0)
        self.speak("one",0,HEARD)

    def speak(self,key,start,text):
        line={"id":key,"role":"user","from":start,"to":start+900,"text":text}
        self.track.spacing([line])
        # Explicitly seeded preexisting notes for the retained reader only.
        self.assertEqual(seed(self.meet.service,self.ticket,[line],now=self.f.now),1)

    def caption(self,name,text,start,duration):
        return dict(speaker_uuid="b" if start else "a",speaker_name=name,timestamp_ms=start,
                    duration_ms=duration,transcription=dict(transcript=text))

    def label(self,name="Mark",text=HEARD,duration=900):
        self.track.ingest([self.caption(name,text,0,duration)],[],self.f.now)
        self.assertTrue(self.track.reconcile(self.f.path,self.ticket))

    def rows(self):
        with self.meet.db() as db:
            return org_voice_recall.rows(db,self.meet.peer,self.f.now)

    def current(self,rows):
        with self.meet.db() as db:
            return org_voice_recall.current(db,self.meet.peer,rows,self.f.now)

    def test_first_label_changes_exact_evidence_but_preserves_text(self):
        before=self.rows()
        self.assertNotIn("sender_name",before[0])
        self.assertTrue(self.current(before))
        self.label()
        self.assertFalse(self.current(before))
        self.f.restart()
        after=self.rows()
        self.assertEqual(after[0]["sender_name"],"Mark")
        self.assertEqual(after[0]["text"],HEARD)
        self.assertTrue(self.current(after))

    def test_visible_speaker_correction_reopens_attributed_source(self):
        self.label()
        before=self.rows()
        self.label("June")
        self.assertFalse(self.current(before))
        self.assertEqual(self.rows()[0]["sender_name"],"June")

    def test_visible_speaker_removal_reopens_attributed_source(self):
        self.label()
        before=self.rows()
        self.label(text="")
        self.assertFalse(self.current(before))
        self.assertNotIn("sender_name",self.rows()[0])

    def test_joining_two_anonymous_notes_is_not_a_label_only_change(self):
        self.f.now+=2
        self.speak("two",1000," And item two.")
        before=self.rows()
        self.assertEqual(len(before),2)
        self.label(text=HEARD+" And item two.",duration=1900)
        self.assertFalse(self.current(before))
        self.assertIn("And item two",str(self.rows()))

    def test_splitting_one_line_across_two_speakers_changes_original_excerpt(self):
        before=self.rows()
        offset=HEARD.index("item")
        self.track.boundary("one",offset,500)
        self.track.ingest([self.caption("Mark",HEARD[:offset],0,500),
                           self.caption("June",HEARD[offset:],500,400)],[],self.f.now)
        self.assertEqual(len(self.track.reconcile(self.f.path,self.ticket)),2)
        self.assertFalse(self.current(before))
        self.assertEqual({r["sender_name"] for r in self.rows()},{"Mark","June"})

    def test_additive_name_does_not_hide_a_withdrawal(self):
        before=self.rows()
        self.label()
        with self.meet.db(True) as db:
            note=db.execute("SELECT note FROM org_spoken WHERE event='one'").fetchone()[0]
            org_knowledge.withdraw(db,note,now=self.f.now)
        self.assertFalse(self.current(before))
        self.assertFalse(self.rows())

    def test_new_meet_transcript_does_not_enter_existing_history(self):
        fresh="New private meeting subject never exported."
        line={"id":"fresh","role":"user","from":1200,"to":1800,"text":fresh}
        result=cloud_voice.process(self.meet.service,self.ticket,dict(lines=[line],seconds=3),meeting=True)
        self.assertEqual(result["saved"],0)
        self.assertNotIn(fresh,str(self.rows()))
        self.assertEqual(self.rows()[0]["text"],HEARD)
        with self.meet.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT event FROM org_spoken")],["one"])
