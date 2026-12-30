"""One voluntary follow-up on a quiet board, using cold workers and synthetic replies."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_local
from tests import test_agent_initiative as base, test_agent_supervision as supervision
from tests import test_peer_participation as peers
from tests.native_work_fixture import board_functions,openai_reply,actual_functions,llama_reply


PURPOSE = "Check whether the build evidence is still missing."


def choice(action=base.SKIP, purpose="", minutes=0):
    return dict(action,revisit=dict(purpose=purpose,minutes=minutes) if purpose else None)


class Revisit(TestCase):
    grant = peers.Personal.grant
    approve = peers.Personal.approve
    status = peers.Personal.status
    wake = peers.Personal.wake
    answer = peers.Personal.answer
    wire = peers.Personal.wire
    need = peers.Personal.need
    offer = peers.Personal.offer
    invite = peers.Personal.invite
    note = peers.Personal.note

    def setUp(self):
        peers.Personal.setUp(self)
        self.now = self.w.now
        self.enterContext(patch.object(agent_local,"now",side_effect=lambda:self.now))

    def schedule(self, action=base.SKIP, minutes=30, calls=4):
        self.grant()
        self.approve(revisit=True,calls=calls)
        self.answer(choice(action,PURPOSE,minutes))
        self.assertEqual(self.wake(),"ready" if calls>1 else "completed")
        self.assertNotIn("personal_reminder",self.wire()[0])
        self.assertNotIn(PURPOSE,str(self.status()))
        self.assertEqual(self.status()["calls"],1)

    def test_unmodified_approval_is_quiet_until_news(self):
        self.grant()
        self.approve()
        self.assertRaises(ValueError,self.approve,revisit=True)
        self.assertRaises(ValueError,self.approve,revisit=1)
        self.answer(base.SKIP)
        self.assertEqual(self.wake(),"ready")
        schema=board_functions(self.local)["board_action"]
        self.assertEqual(set(schema["required"]),{"choice","title","text"})
        self.assertNotIn("revisit",self.status())
        self.now += 86400
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

    def test_cold_check_uses_chosen_delay_once_without_reposting(self):
        self.schedule(base.NEED,minutes=73)
        due = self.now + 73*60
        self.assertEqual(self.status()["revisit_at"],due)
        self.assertRaises(ValueError,self.approve,calls=4)
        for self.now in (due-3600,due-1):
            self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()
        self.now = due
        # Only the same literal purpose (ignoring existing outer trim)
        # is a repeat; punctuation and case may identify distinct subjects.
        self.answer(choice(base.NEED,"  "+PURPOSE+"  ",30))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wire()[0]["personal_reminder"],PURPOSE)
        self.assertEqual(self.status()["revisit_at"],0)
        self.now += 86400
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)
        row, = self.b.sync()["records"]
        self.assertEqual((row["title"],row["body"]),(base.NEED["title"],base.NEED["text"]))
        self.assertNotIn(PURPOSE,str(row))

    def test_short_delay_and_two_distinct_purposes_do_not_form_a_loop(self):
        self.schedule(minutes=1)
        self.now += 1799
        self.assertEqual(self.wake(),"waiting")
        other = "Consider offering the test script for review."
        for expected, purpose in ((PURPOSE,other),(other,PURPOSE)):
            self.now += 1800
            self.answer(choice(purpose=purpose,minutes=30))
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.wire()[0]["personal_reminder"],expected)
        self.now += 1800
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)

    def test_literal_followup_subjects_and_exact_repeat(self):
        self.grant()
        self.approve(revisit=True,calls=5)
        purposes=("Check C++ build","Check C# build","Check Rust build","  Check C++ build  ")
        for n,purpose in enumerate(purposes,1):
            self.answer(choice(purpose=purpose,minutes=30))
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.status()["calls"],n)
            self.assertEqual(self.local.request.call_count,n)
            if n>1:
                self.assertEqual(self.wire()[0]["personal_reminder"],purposes[n-2])
            if n<len(purposes):
                self.assertEqual(self.status()["revisit_at"],self.now+1800)
                self.now+=1799
                self.assertEqual(self.wake(),"waiting")
                self.now+=1
            else:
                self.assertEqual(self.status()["revisit_at"],0)
        self.now+=86400
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,4)
        self.assertEqual(self.b.sync()["records"],[])

    def test_literal_case_and_internal_spacing_preserved(self):
        self.grant()
        self.approve(revisit=True,calls=5)
        purposes=("Check Foo","Check foo","Check  foo","Check foo")
        for n,purpose in enumerate(purposes,1):
            self.answer(choice(purpose=purpose,minutes=30))
            self.assertEqual(self.wake(),"ready")
            if n>1:
                self.assertEqual(self.wire()[0]["personal_reminder"],purposes[n-2])
            if n<len(purposes):
                self.assertEqual(self.status()["revisit_at"],self.now+1800)
                self.now+=1800
            else:
                self.assertEqual(self.status()["revisit_at"],0)
        self.now+=86400
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self.local.request.call_count,4)
        self.assertEqual(self.b.sync()["records"],[])

    def _due_post(self, proposal, expected="skip", *, private_text="", quiet=True):
        self.schedule()
        self.now += 1800
        self.answer(choice(proposal))
        if private_text:
            def respond():
                answer=llama_reply(self.local,choice(proposal))
                answer["message"]["content"]=private_text
                return base.http.reply(dict(model="offline",choices=[answer],
                    usage=dict(prompt_tokens=93,completion_tokens=17)))
            self.local.getresponse.side_effect=respond
        sent = []
        def send(packet):
            sent.append(packet)
            return self.w.transport(packet)
        self.assertEqual(self.wake(transport=send),"ready")
        self.assertEqual(self.wire()[0]["personal_reminder"],PURPOSE)
        if proposal["action"]!="skip":
            self.assertIn(proposal["action"],self.wire()[1])
        self.assertEqual(self.status()["last"],expected)
        self.assertNotIn(PURPOSE,str(sent))
        if quiet:
            self.now += 3600
            self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def test_private_narration_of_reminder_does_not_create_a_public_message(self):
        self._due_post(dict(base.SKIP,text="Follow-up: "+PURPOSE))
        self.assertEqual(self.b.sync()["records"],[])

    def test_public_post_uses_only_its_deliberate_title_and_body(self):
        self._due_post(base.NEED,"posted",private_text=PURPOSE+" Build reports may help.")
        row,=self.b.sync()["records"]
        self.assertEqual((row["title"],row["body"]),(base.NEED["title"],base.NEED["text"]))

    def test_volunteer_message_uses_only_deliberate_task_body(self):
        self.need()
        body="Can anyone share the log?"
        self._due_post(peers.decision("volunteer",body),"posted",private_text=PURPOSE+" "+body,quiet=False)
        event=self.b.task_history(1,grant=self.b.sync()["grant"])["events"][0]
        self.assertEqual((event["step"],event["body"]),("volunteer",body))

    def test_public_question_can_share_words_with_the_reminder(self):
        body = "Which build evidence is still missing from the public report?"
        self._due_post(dict(base.NEED,text=body),"posted")
        row, = self.b.sync()["records"]
        self.assertEqual(row["body"],body)

    def test_public_task_choice_is_not_suppressed_by_unrelated_reminder_substring(self):
        self.need()
        self.grant()
        self.approve(revisit=True,calls=3)
        self.answer(choice(purpose="IT",minutes=30))
        self.assertEqual(self.wake(),"ready")
        self.now=self.status()["revisit_at"]
        body="AUDIT complete; I can review the next result."
        self.answer(choice(peers.decision("volunteer",body)))
        self.assertEqual(self.wake(),"ready")
        packet,actions=self.wire()
        self.assertEqual(packet["personal_reminder"],"IT")
        self.assertIn("volunteer_1",actions)
        self.assertEqual(self.status()["last"],"posted")
        event=self.b.task_history(1,grant=self.b.sync()["grant"])["events"][0]
        self.assertEqual((event["step"],event["body"]),("volunteer",body))
        self.assertEqual(self.local.request.call_count,2)

    def test_public_news_supersedes_an_older_check_and_empty_purpose_clears_it(self):
        self.schedule()
        self.note()
        self.answer(choice(minutes=60))
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn(PURPOSE,str(self.wire()))
        self.assertEqual(self.status()["revisit_at"],0)
        self.now += 7200
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def test_no_intent_on_open_need_does_not_buy_a_paid_check(self):
        self.grant(paid=True)
        self.approve(revisit=True,allow_paid=True,calls=3)
        self.remote.getresponse.side_effect=lambda:base.http.reply(openai_reply(self.remote,choice(base.NEED)))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["revisit_at"],0)
        for delay in (29,2,31,31):
            self.now += delay*60
            self.assertEqual(self.wake(),"waiting")
        self.remote.request.assert_called_once()
        self.assertEqual(self.status()["calls"],1)
        row, = self.b.sync()["records"]
        self.assertEqual(row["body"],base.NEED["text"])

    def test_null_is_quiet_but_real_purpose_is_respected(self):
        self.grant()
        self.approve(revisit=True,calls=3)
        self.answer(choice())
        self.assertEqual(self.wake(),"ready")
        self.now += 1860
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()
        self.note()
        purpose = "Check whether none of the builds passed on runner 0."
        self.answer(choice(purpose=purpose,minutes=45))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["revisit_at"],self.now+45*60)
        self.now += 45*60
        self.answer(choice())
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wire()[0]["personal_reminder"],purpose)
        self.assertEqual(self.local.request.call_count,3)

    def test_explicit_followup_intent_not_the_languages_in_its_purpose(self):
        self.grant(paid=True)
        self.approve(revisit=True,allow_paid=True,calls=5)
        # Each string was formerly treated differently by incidental English
        # parsing. They now all require the same explicit object.
        for count,purpose in enumerate(("none","N/A","No follow-up","ไม่มีการติดตาม"),1):
            self.remote.getresponse.side_effect=lambda:base.http.reply(openai_reply(self.remote,choice(purpose=purpose,minutes=30)))
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(self.status()["revisit_at"],self.now+1800)
            self.assertEqual(self.remote.request.call_count,count)
            self.now+=1799
            self.assertEqual(self.wake(),"waiting")
            self.now+=1
        self.remote.getresponse.side_effect=lambda:base.http.reply(openai_reply(self.remote,choice()))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.status()["revisit_at"],0)
        self.now+=86400
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.remote.request.call_count,5)
        self.assertEqual(self.b.sync()["records"],[])

    def test_invalid_structural_followup_keeps_the_real_post_without_timer(self):
        self.grant()
        self.approve(revisit=True,calls=3)
        self.answer(choice(base.NEED,purpose="Check tomorrow",minutes=0))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["revisit_at"],0)
        row,=self.b.sync()["records"]
        self.assertEqual(row["body"],base.NEED["text"])
        self.now+=86400
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

    def test_empty_saved_purpose_expires_without_inference(self):
        self.schedule()
        with self.w.reopen(0).store(write=True) as db:
            db.execute("""UPDATE peer_revisit SET reminder=json_set(reminder,'$.purpose','   ')
                          WHERE operation='build'""")
        self.now += 1800
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["revisit_at"],0)
        self.local.request.assert_called_once()

    def test_revisit_opt_in_cannot_approve_paid_decisions(self):
        self.grant(paid=True)
        self.approve(revisit=True,calls=3)
        for _ in range(2):
            self.assertEqual(self.wake(),"held")
            self.now += 1800
        self.remote.request.assert_not_called()
        self.assertEqual(self.status()["revisit_at"],0)
        self.assertEqual(self.status()["calls"],0)

    def test_team_invitation_uses_original_schema_and_leaves_due_check_pending(self):
        self.schedule()
        self.now += 1800
        self.invite(private=True)
        self.answer(peers.decision("decline","Cannot help today."))
        self.assertEqual(self.wake(),"ready")
        self.assertTrue(self.wire()[0]["team_only"])
        self.assertNotIn(PURPOSE,str(self.local.request.call_args))
        self.assertEqual(self.status()["revisit_at"],self.now)
        self.answer(choice())
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wire()[0]["personal_reminder"],PURPOSE)
        self.assertNotIn("Ultraviolet",str(self.wire()))

    def test_task_grammar_and_new_commitment_take_priority(self):
        self.need()
        self.schedule(peers.decision("volunteer","I'll check both profiles."))
        schema=board_functions(self.local)["board_action"]
        for branch in (schema,):
            self.assertEqual(set(branch["required"]),set(branch["properties"]))
            null,followup=branch["properties"]["revisit"]["anyOf"]
            self.assertEqual(null,{"type":"null"})
            self.assertEqual(followup,dict(type="object",properties=dict(purpose=dict(type="string"),
                minutes=dict(type="integer")),required=["purpose","minutes"],additionalProperties=False))
        self.answer(choice(peers.decision("submit","Only the debug build fails.")))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("submit_1",self.wire()[1])
        self.assertNotIn(PURPOSE,str(self.wire()))
        self.now += 1800
        self.assertEqual(self.wake(),"waiting")

    def test_withdrawn_own_post_cannot_trigger_a_reminder(self):
        self.schedule(base.NEED)
        self.a.withdraw(1,grant=self.a.sync()["grant"],operation="remove")
        self.now += 1800
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["revisit_at"],0)
        self.local.request.assert_called_once()

    def test_crowded_board_does_not_repeat_own_idea(self):
        grant = self.b.sync()["grant"]
        for n in range(10):
            self.b.publish(dict(peers.records.need(), title=f"Build {n}"),grant=grant,operation=f"task-{n}")
        self.schedule(base.IDEA)
        self.now += 1800
        self.answer(choice(base.IDEA))
        self.assertEqual(self.wake(),"ready")
        mine = [r for r in self.b.sync()["records"] if r["actor"]==self.w.members[0]]
        self.assertEqual(len(mine),1)

    def test_restart_before_dispatch_then_lost_post_ack_recovers_one_decision(self):
        self.schedule()
        self.now += 1800
        with patch.object(base.agent_inference,"infer",side_effect=OSError("interrupted")):
            self.assertEqual(self.wake(),"check slot")
        pending = self.status()["pending"]
        self.assertTrue(pending)
        self.assertEqual(self.status()["calls"],1)
        self.answer(choice(base.NEED))
        def lost(packet):
            result = self.w.transport(packet)
            if packet["data"]["action"]=="publish":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wire()[0]["personal_reminder"],PURPOSE)
        self.assertEqual(self.status()["pending"],pending)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"posted")
        self.now += 1800
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        self.assertEqual(len(self.b.sync()["records"]),1)

    def test_reassignment_invalidates_a_scheduled_decision(self):
        self.grant(1)
        self.approve(1,revisit=True)
        self.answer(choice(purpose=PURPOSE,minutes=30))
        self.assertEqual(self.wake(1),"ready")
        team = peers.records.SignedRecords()
        team.w = self.w
        team.move_reader("marketing")
        self.now += 1800
        self.assertEqual(self.wake(1),"check slot")
        self.assertEqual(self.status(1)["calls"],1)
        self.local.request.assert_called_once()

    def test_overlap_consumes_last_call_only_once(self):
        self.schedule(calls=2)
        self.now += 1800
        ready, release = Event(), Event()
        def block():
            ready.set()
            release.wait(10)
        self.answer(choice(base.NEED,"Another purpose",30),during=block)
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.wake)
            try:
                self.assertTrue(ready.wait(5))
                self.assertEqual(self.wake(),"unknown")
                self.assertEqual(self.status()["calls"],2)
            finally:
                release.set()
            self.assertEqual(first.result(5),"completed")
        self.assertEqual(self.status()["revisit_at"],0)
        self.now += 1800
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.local.request.call_count,2)
        self.assertEqual(len(self.b.sync()["records"]),1)

    def test_stand_down_during_due_call_blocks_post_and_future_checks(self):
        self.schedule()
        self.now += 1800
        self.answer(choice(base.IDEA,"Check the proposal",30),during=lambda:self.status(stop=True))
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.status()["revisit_at"],0)
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.b.sync()["records"],[])

    def test_reissued_grant_does_not_inherit_a_pending_check(self):
        self.schedule()
        self.grant()
        self.now += 1800
        self.assertEqual(self.wake(),"held")
        self.local.request.assert_called_once()
        self.note()
        self.answer(choice())
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn(PURPOSE,str(self.wire()))

    def test_paid_strict_schema_and_unconfirmed_receipt_never_repeat(self):
        self.grant(paid=True)
        self.approve(revisit=True,allow_paid=True,calls=4)
        self.remote.getresponse.side_effect=lambda:base.http.reply(openai_reply(self.remote,choice(minutes=30,purpose=PURPOSE)))
        self.assertEqual(self.wake(),"ready")
        tools=json.loads(self.remote.request.call_args.kwargs["body"])["tools"]
        fmt=next(t for t in tools if t["name"]=="schedule_revisit")
        self.assertTrue(fmt["strict"])
        self.assertEqual(set(fmt["parameters"]["required"]),{"purpose","minutes"})
        self.now += 1800
        self.remote.getresponse.side_effect = TimeoutError
        self.assertEqual(self.wake(),"unknown")
        self.now += 86400
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.remote.request.call_count,2)
        self.assertEqual(self.status()["calls"],2)

    def test_supervision_uses_separate_private_schema(self):
        case = supervision.Supervision()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.approve(revisit=True,calls=4)
        self.assertEqual(case.wake(choice(purpose=PURPOSE,minutes=30)),"ready")
        self.now += 1800
        case.search()
        self.assertEqual(case.wake(),"ready")
        self.assertEqual(actual_functions(case.model.call_args.kwargs)["restrict_resource"]["required"],["target","reason"])
        self.assertNotIn(PURPOSE,str(case.model.call_args))
        self.assertEqual(case.wake(choice()),"ready")
        self.assertEqual(json.loads(case.model.call_args.args[1])["personal_reminder"],PURPOSE)
