"""Caption evidence belongs to one live visit and never enters a Studio archive."""
from unittest import TestCase

from studio import cloud_captions, cloud_voice
from tests import test_org_attendance as calls


HEARD="We need to confirm item one."


class MeetText(TestCase):
    def setUp(self):
        self.track=cloud_captions.Captions(None,"test",0)
        self.speak("one",0,HEARD)

    def speak(self,key,start,text):
        line={"id":key,"role":"user","from":start,"to":start+900,"text":text}
        self.track.observe([line])

    def caption(self,name,text,start,duration):
        return dict(speaker_uuid="b" if start else "a",speaker_name=name,timestamp_ms=start,
                    duration_ms=duration,transcription=dict(transcript=text))

    def label(self,name="Mark",text=HEARD,duration=900):
        self.track.ingest([self.caption(name,text,0,duration)],[],duration)
        return self.track.reconcile_live()

    def test_first_label_preserves_heard_text_and_does_not_replay(self):
        self.assertFalse(self.track.reconcile_live())
        self.assertEqual(self.label(),[dict(display="Mark",heard=HEARD)])
        self.assertEqual(self.label(),[])
        self.assertEqual(self.track.live_lines[0]["text"],HEARD)

    def test_corrected_speaker_replaces_the_previous_label(self):
        self.label()
        self.assertEqual(self.label("June"),[dict(display="June",heard=HEARD)])
        self.assertEqual(self.label("June"),[])

    def test_removed_label_emits_exactly_one_correction(self):
        self.label()
        self.assertEqual(self.label(text=""),[dict(display="unknown",heard=HEARD)])
        self.assertEqual(self.label(text=""),[])

    def test_joining_two_heard_lines_preserves_the_boundary(self):
        self.speak("two",1000," And item two.")
        whole=HEARD+" And item two."
        self.assertEqual(self.label(text=whole,duration=1900),[dict(display="Mark",heard=whole)])
        self.assertEqual(self.label(text="",duration=1900),[dict(display="unknown",heard=whole)])

    def test_splitting_one_line_across_two_speakers_preserves_the_words(self):
        offset=HEARD.index("item")
        self.track.boundary("one",offset,500)
        self.track.ingest([self.caption("Mark",HEARD[:offset],0,500),
                           self.caption("June",HEARD[offset:],500,400)],[],900)
        self.assertEqual(self.track.reconcile_live(),[
            dict(display="Mark",heard=HEARD[:offset].strip()),dict(display="June",heard=HEARD[offset:])])

    def test_label_cannot_revive_a_previous_visit_or_an_expired_utterance(self):
        self.label()
        caption=self.caption("June",HEARD,0,900)
        other=cloud_captions.Captions(None,"another",0)
        other.ingest([caption],[],900)
        self.assertEqual(other.reconcile_live(),[])
        self.track.ingest([caption],[],62000)
        self.assertEqual(self.track.reconcile_live(),[])
        self.assertFalse(self.track.live_lines)
        self.assertFalse(self.track.captions)

    def test_live_meet_keeps_no_shared_transcript_after_reopen(self):
        meet=calls.Attendance()
        self.addCleanup(meet.doCleanups)
        meet.setUp()
        ticket=meet.join(meet.peer)
        fresh="New private meeting subject never exported."
        line={"id":"fresh","role":"user","from":1200,"to":1800,"text":fresh}
        result=cloud_voice.process(meet.service,ticket,dict(lines=[line],seconds=3),meeting=True)
        self.assertEqual(result["saved"],0)
        with meet.db() as db:
            for table in ("org_spoken","org_meet_names","org_meet_parts","org_meet_splits"):
                self.assertFalse(db.table_exists(table),table)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body=%s",(fresh,)).fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_calls WHERE ticket=%s",(ticket,)).fetchone())
