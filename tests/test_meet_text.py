"""Historical pre-cutover Meet captions keep their source checks; new speech remains local."""
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_captions, cloud_provider, cloud_tools, cloud_voice, org_dispatch, org_knowledge
from tests import test_org_attendance as calls
from tests.meet_legacy_fixture import seed


QUESTION="What is 17 times 4?"
HEARD="We need to confirm item one."


class MeetText(TestCase):
    def setUp(self):
        self.meet=calls.Attendance()
        self.addCleanup(self.meet.doCleanups)
        self.meet.setUp()
        self.f=self.meet.f
        self.ticket=self.meet.join(calls.PEER)
        self.track=cloud_captions.Captions(None,"test",0)
        self.speak("one",0,HEARD)

    def speak(self,key,start,text):
        line={"id":key,"role":"user","from":start,"to":start+900,"text":text}
        self.track.spacing([line])
        # These tests exercise correction/withdrawal of already retained historical
        # notes. New Meet ingress is intentionally unable to create such records.
        self.assertEqual(seed(self.meet.service,self.ticket,[line],now=self.f.now),1)

    def caption(self,name,text,start,duration):
        return dict(speaker_uuid="b" if start else "a",speaker_name=name,timestamp_ms=start,
                    duration_ms=duration,transcription=dict(transcript=text))

    def label(self,name="Mark",text=HEARD,duration=900):
        self.track.ingest([self.caption(name,text,0,duration)],[],self.f.now)
        self.assertTrue(self.track.reconcile(self.f.path,self.ticket))

    def answer(self,question=QUESTION,*,report="The answer is 68.",before=None,during=None,expect=True):
        f=self.f
        ask=f.owner_action("message",member_id=calls.PEER,body=question)["event_id"]
        self.assertTrue(f.tick(after=5,before=before,during=during,meet_action="none",
                               meet_status=False,other_answer="",report=report))
        status=f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(status,"completed" if expect else "interrupted")
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",ask)[0],int(not expect))
        answers=f.rows("""SELECT body FROM org_events JOIN org_chat_answers ON id=report
                          WHERE message=?""",ask)
        self.assertEqual([r[0] for r in answers],[report] if expect else [])

    def test_first_name_before_send_does_not_cancel_a_private_answer(self):
        self.answer(before=self.label)
        packet=self.f.sent[-1]
        self.assertEqual(packet["meet"]["state"],"connected")
        self.assertNotIn("display_name",packet["recent_dialogue"][0])
        self.f.restart()
        self.answer()
        self.assertEqual(self.f.sent[-1]["recent_dialogue"][0]["display_name"],"Mark")

    def test_first_name_during_lookup_answer_does_not_block_later_mail(self):
        f=self.f
        def provider(*args,**kwargs):
            if "continuation" not in kwargs:
                self.assertTrue(kwargs["lookup"])
                kwargs["before_send"]()
                return cloud_tools.Search("@roster","search_1",[]),calls.scripted.USAGE
            return f.provider(*args,**kwargs)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        f.swarm.org_cloud_engineering=True
        f.swarm.org_api_request=request
        def overlap():
            self.label()
            self.speak("two",5000,"The next agenda item is packaging.")
        self.answer(during=overlap)
        self.assertEqual(request.call_count,2)
        self.assertEqual(f.one("SELECT sum(charged) FROM org_turns")[0],2)
        f.restart()
        with self.meet.db() as db:
            self.assertFalse(org_dispatch.blocked(db))
        self.answer("How many seats for four groups of seventeen?")

    def test_explicit_speaker_question_still_rechecks_a_first_name(self):
        self.answer("Who just spoke?",during=self.label,expect=False)

    def test_request_to_speak_is_independent_of_a_participant_name(self):
        self.answer("Can you start speaking?",report="I'll wait for a gap.",during=self.label)

    def test_voice_identification_rechecks_a_first_name(self):
        self.answer("Can you identify the voice?",during=self.label,expect=False)

    def test_explicit_speaker_question_in_spanish_still_rechecks_a_first_name(self):
        self.answer("¿Quién acaba de hablar?",during=self.label,expect=False)

    def test_named_person_still_rechecks_a_first_name(self):
        self.answer("Did Mark already ask?",during=lambda:self.label("Mark Lee"),expect=False)

    def test_recalled_meet_quote_keeps_its_own_source_check(self):
        self.answer("What did they need to confirm?",during=self.label,expect=False)
        self.assertEqual(self.f.sent[-1]["earlier_studio"][0]["via"],"Meet")

    def test_semantic_match_also_keeps_its_own_source_check(self):
        with patch("studio.org_episodes._similar",side_effect=lambda index,vector,rows:rows) as nearest:
            self.answer("What should be double-checked?",during=self.label,expect=False)
            nearest.assert_called_once()
        self.assertEqual(self.f.sent[-1]["earlier_studio"][0]["via"],"Meet")

    def test_visible_speaker_correction_still_interrupts(self):
        self.label()
        self.answer(during=lambda:self.label("June"),expect=False)
        self.assertEqual(self.f.sent[-1]["recent_dialogue"][0]["display_name"],"Mark")

    def test_visible_speaker_removal_still_interrupts(self):
        self.label()
        self.answer(before=lambda:self.label(text=""),expect=False)
        self.assertFalse(self.f.sent)

    def test_joining_two_anonymous_notes_is_not_a_label_only_change(self):
        self.speak("two",1000," And item two.")
        self.answer(during=lambda:self.label(text=HEARD+" And item two.",duration=1900),expect=False)

    def test_splitting_one_line_across_two_speakers_still_interrupts(self):
        def split():
            offset=HEARD.index("item")
            self.track.boundary("one",offset,500)
            self.track.ingest([self.caption("Mark",HEARD[:offset],0,500),
                               self.caption("June",HEARD[offset:],500,400)],[],self.f.now)
            self.assertEqual(len(self.track.reconcile(self.f.path,self.ticket)),2)
        self.answer(during=split,expect=False)

    def test_additive_name_does_not_hide_a_withdrawal(self):
        def withdraw():
            self.label()
            with self.meet.db(True) as db:
                note=db.execute("SELECT note FROM org_spoken WHERE event='one'").fetchone()[0]
                org_knowledge.withdraw(db,note,now=self.f.now)
        self.answer(during=withdraw,expect=False)

    def test_new_meet_transcript_does_not_enter_existing_history(self):
        fresh="New private meeting subject never exported."
        line={"id":"fresh","role":"user","from":1200,"to":1800,"text":fresh}
        result=cloud_voice.process(self.meet.service,self.ticket,dict(lines=[line],seconds=3),meeting=True)
        self.assertEqual(result["saved"],0)
        self.answer()
        self.assertNotIn(fresh,str(self.f.sent[-1]))
        self.assertEqual(self.f.sent[-1]["recent_dialogue"][0]["text"],HEARD)
        with self.meet.db() as db:
            rows=db.execute("SELECT event FROM org_spoken").fetchall()
            self.assertEqual([r[0] for r in rows],["one"])
