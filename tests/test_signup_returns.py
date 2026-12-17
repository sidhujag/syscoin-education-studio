"""Private registration receipts with a real scheduler, owner routes and an offline provider."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_signup, org_chat, org_replies, org_spoken, org_store as store
from tests import test_cloud_signup as hosted
from tests.test_org_enrollment_signup import ACTOR, provider
from tests.test_org_runtime import mail


class SignupReturns(TestCase):
    def setUp(self):
        h=self.h=hosted.HostedSignup()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.f=h.f
        self.adapter=h.t.adapter
        h.route(h.form("approve",username=provider.NAME))

    def restart(self):
        self.f.restart()
        self.h.bind()

    def turn(self,actor,**options):
        self.f.now+=5
        self.h.t.now=self.f.now
        self.restart()
        self.assertTrue(self.f.tick(**options))
        self.assertEqual(self.f.sent[-1]["you"]["id"],actor)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"completed")

    def ask(self):
        self.question=self.f.ask("coordinator","Ask Engineering for the approved RPC signup. Confirm when verified.")
        self.turn("coordinator",messages=[mail("engineering","Request the approved RPC signup.")])
        self.check=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.question)[0]

    def queue(self):
        self.ask()
        self.turn("engineering",signup=ACTOR,signup_question=self.check)

    def dispatch(self,*responses):
        self.restart()
        self.adapter.responses.extend(responses)
        return cloud_signup.tick(self.h.service,clock=lambda:self.f.now)

    def receive(self):
        self.assertTrue(self.dispatch(provider.CREATED,provider.ORG,provider.INBOX))
        self.assertEqual(self.state(),"receive_only")
        self.inactive()

    def confirm(self,verified=True):
        self.restart()
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"human_email":provider.HUMAN}])
        self.h.route(self.h.form("attach",human_email=provider.HUMAN))
        self.assertEqual(self.state(),"pending")
        self.inactive()
        self.restart()
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"verified":verified}])
        self.h.route(self.h.form("verify",otp_code=provider.CODE))
        self.restart()

    def state(self):
        return self.h.route()["registration"][ACTOR]["status"]

    def history(self,actor="coordinator"):
        with store.database(self.f.path) as db:
            return org_chat.history(db,self.f.now,"dm:"+actor)["items"]

    def inactive(self):
        for table in ("org_accounts","org_mail_pool","org_mail_requests","org_enrollment"):
            self.assertFalse(self.f.rows("SELECT 1 FROM "+table))
        self.assertNotIn(provider.ADDRESS,str(self.history()))

    def status(self,phrase):
        row,=[m for m in self.history() if phrase in m["body"]]
        self.assertEqual(row["answers"],[self.question])
        check=self.f.one("SELECT answer,report FROM org_chat_routes WHERE event=?",self.check)
        self.assertEqual(check["report"],row["id"])
        pair=self.f.one("SELECT * FROM org_events WHERE id=?",check["answer"])
        self.assertEqual((pair["member_id"],pair["peer_id"],pair["reply_to"],pair["unread"]),
                         ("engineering","coordinator",self.check,0))
        self.assertIn(phrase,pair["body"])
        self.assertNotIn(provider.ADDRESS,pair["body"])
        for secret in (provider.KEY,provider.HUMAN,provider.CODE,"premature claim","transport error"):
            self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE instr(body,?)",secret))
        self.assertFalse(self.dispatch())
        self.assertEqual(row,self.history()[-1])

    def test_cold_return_does_not_consume_other_dm_or_create_extra_work(self):
        self.ask()
        other=self.f.ask("engineering","What is two plus two?")
        self.turn("engineering",signup=ACTOR,signup_question=self.check,other_answer="Four.",
                  messages=[mail("coordinator","premature claim")])
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",self.check)[0],0)
        self.assertGreater(self.f.one("SELECT next_at FROM org_minds WHERE id='engineering'")[0],self.f.now)
        self.assertEqual(self.history("engineering")[-1]["answers"],[other])
        self.assertEqual(self.history("engineering")[-1]["body"],"Four.")
        self.receive()
        self.status("needs private human verification")
        self.confirm()
        self.status("verified and linked")
        self.assertEqual(sum("needs private human verification" in m["body"] for m in self.history()),1)
        self.assertEqual([m["answers"] for m in self.history() if provider.ADDRESS in m["body"]],[[self.question]])
        self.assertNotIn(provider.ADDRESS,str(self.history("engineering")))
        self.assertEqual(self.adapter.events.count("POST"),3)
        self.assertEqual(self.f.request.call_count,2)
        with store.database(self.f.path) as db:
            self.assertFalse(org_replies.pending(db,self.f.now))
            self.assertFalse(db.execute("SELECT 1 FROM org_signup_returns").fetchone())

    def test_two_direct_questions_only_selected_one_gets_receipt(self):
        asked=self.f.ask("engineering","Register the approved inbox.")
        other=self.f.ask("engineering","What is two plus two?")
        self.turn("engineering",signup=ACTOR,signup_question=asked,other_answer="Four.")
        self.receive()
        self.confirm()
        chat=self.history("engineering")
        self.assertEqual([m["body"] for m in chat if other in m["answers"]],["Four."])
        self.assertEqual([m["answers"] for m in chat if provider.ADDRESS in m["body"]],[[asked]])
        self.assertFalse(self.history())

    def test_independent_signup_is_not_an_answer_to_unrelated_dm(self):
        other=self.f.ask("engineering","What is two plus two?")
        self.turn("engineering",signup=ACTOR,signup_question=0,other_answer="Four.")
        self.receive()
        self.confirm()
        self.assertEqual([m["body"] for m in self.history("engineering") if m["answers"]==[other]],["Four."])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE title='Registration update'"))

    def test_delegated_loss_after_dispatch_is_one_unknown_after_restart(self):
        self.queue()
        self.assertTrue(self.dispatch(TimeoutError("transport error")))
        self.assertEqual(self.state(),"unknown")
        self.status("unconfirmed outcome")
        self.inactive()
        self.assertEqual(self.adapter.events.count("POST"),1)

    def test_crash_after_authorization_does_not_reissue(self):
        self.queue()
        def crash(*args):
            self.assertTrue(args[2]())
            raise SystemExit()
        with patch.object(cloud_signup.adapter,"_post",side_effect=crash),self.assertRaises(SystemExit):
            self.dispatch()
        self.assertEqual(self.state(),"registering")
        self.f.now+=90
        self.h.t.now=self.f.now
        self.assertTrue(self.dispatch())
        self.assertEqual(self.state(),"unknown")
        self.status("unconfirmed outcome")
        self.inactive()
        self.assertEqual(self.adapter.events,["reserve"])

    def test_provider_refusal(self):
        self.queue()
        self.assertTrue(self.dispatch((409,{})))
        self.status("was refused")
        self.inactive()

    def test_withdrawal_revokes_old_route_even_if_new_permission_is_issued(self):
        self.queue()
        self.h.route(self.h.form("revoke"))
        self.status("was withdrawn")
        self.h.route(self.h.form("approve",username=provider.NAME))
        self.assertEqual(self.state(),"allowed")
        self.assertFalse(self.dispatch())
        self.assertFalse(self.adapter.events)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_signup_returns"))
        self.inactive()

    def test_verification_held_has_only_one_checkpoint_and_no_activation(self):
        self.queue()
        self.receive()
        self.confirm(verified=False)
        self.assertEqual(self.state(),"held")
        self.status("is on hold")
        self.inactive()

    def test_new_reporting_identity_does_not_inherit_old_question(self):
        self.queue()
        self.f.update("UPDATE org_members SET created_at=created_at+1 WHERE id='engineering'")
        self.assertTrue(self.dispatch())
        self.assertEqual(self.state(),"expired")
        self.assertFalse(self.adapter.events)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE title='Registration update'"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_signup_returns"))
        self.inactive()

    def test_archived_original_question_gets_no_late_delivery(self):
        self.queue()
        self.receive()
        self.f.update("UPDATE org_chat_log SET thread='trash:coordinator' WHERE event_id=?",self.question)
        self.confirm()
        self.assertEqual(self.state(),"verified")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE instr(body,?)",provider.ADDRESS))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_signup_returns"))

    def test_private_call_origin_stays_with_same_work_item(self):
        from studio import cloud_voice
        f=self.f
        with store.database(f.path,write=True) as db:
            org_spoken.install(db)
            who=store.member(db,"coordinator")
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                          deployment,room,usage_final,dm_cursor)
                          VALUES('trial','coordinator','Studio call',?,?,?,'live',1,'local','',NULL,0)""",
                       (who["sector"],f.now,f.now+1800))
            call=db.execute("SELECT * FROM org_calls").fetchone()
            cloud_voice._remember(db,call,who,f.now,"example","Ask Engineering to request signup.","neutral",work=True)
            db.execute("UPDATE org_calls SET status='closed',finished=?",(f.now+1,))
        self.turn("coordinator",messages=[mail("engineering","Request signup.")])
        check=f.one("SELECT event FROM org_chat_routes WHERE voice IS NOT NULL")[0]
        self.turn("engineering",signup=ACTOR,signup_question=check)
        self.receive()
        self.confirm()
        with store.database(f.path) as db:
            result,=org_spoken.work_status(db,who,f.now)
        self.assertEqual(result["receipt"],self.history()[-1]["id"])
        self.assertIn("verified and linked",result["report"])
        self.assertNotIn(provider.ADDRESS,result["report"])

    def test_nested_handoff_settles_only_its_own_chain(self):
        self.ask()
        self.turn("engineering",messages=[mail("engineering-team","Request RPC signup.")])
        middle=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",self.check)[0]
        self.turn("engineering-team",signup=ACTOR,signup_question=middle)
        self.receive()
        self.confirm()
        self.status("verified and linked")
        answered=self.f.rows("""SELECT r.event,r.report,e.peer_id,e.unread FROM org_chat_routes r
                                JOIN org_events e ON e.id=r.answer ORDER BY r.event""")
        report=self.history()[-1]["id"]
        self.assertEqual([tuple(row) for row in answered],[(self.check,report,"coordinator",0),
                                                          (middle,report,"engineering",0)])
        self.assertEqual(len(self.f.rows("SELECT 1 FROM org_events WHERE instr(body,?)",provider.ADDRESS)),1)

    def test_second_check_same_sender_is_not_closed_or_enrolled(self):
        q=self.f.ask("coordinator","Please arrange the RPC signup.")
        other=self.f.ask("coordinator","Who owns the reference guide?")
        self.question=q
        self.turn("coordinator",messages=[dict(mail("engineering","Register RPC."),for_owner=q),
                     dict(mail("engineering","Who owns the guide?"),for_owner=other)])
        self.check=self.f.one("SELECT event FROM org_chat_routes WHERE question=?",q)[0]
        self.turn("engineering",signup=ACTOR,signup_question=self.check)
        self.receive()
        self.confirm()
        self.status("verified and linked")
        self.assertEqual(tuple(self.f.one("SELECT answer,report FROM org_chat_routes WHERE question=?",other)),
                         (None,None))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_mail_requests"))

    def test_receipt_does_not_reopen_on_repeat_request_before_verification(self):
        self.queue()
        self.receive()
        second=self.f.ask("engineering","Is registration verified yet?")
        self.turn("engineering",report="Check Resources for verification.")
        self.assertNotIn("signup_offer",self.f.sent[-1])
        self.assertFalse(self.dispatch())
        self.assertEqual(self.adapter.events.count("POST"),1)
        self.confirm()
        self.status("verified and linked")
        self.assertEqual(self.history("engineering")[-1]["answers"],[second])
        self.assertNotIn(provider.ADDRESS,str(self.history("engineering")))
        self.assertEqual(self.adapter.events.count("POST"),3)

    def test_competing_pending_request_does_not_create_grant(self):
        self.queue()
        self.f.update("INSERT INTO org_mail_requests VALUES('rpc','agentmail','c','n','',1)")
        self.assertTrue(self.dispatch())
        self.assertEqual(self.state(),"expired")
        self.status("expired before dispatch")
        self.assertEqual(self.adapter.events,[])
        self.assertFalse(self.f.rows("SELECT 1 FROM org_mail_pool"))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_accounts"))
        self.assertEqual(len(self.f.rows("SELECT 1 FROM org_mail_requests")),1)

    def test_slow_dispatch_reserves_check_even_on_next_ordinary_turn(self):
        self.queue()
        self.f.ask("engineering","What should we look at next?")
        self.turn("engineering",report="Review RPC.")
        packet=self.f.sent[-1]
        self.assertNotIn(self.check,[m["id"] for m in packet.get("open_checks",[])])
        self.assertFalse(self.adapter.events)
        self.receive()
        self.confirm()
        self.status("verified and linked")

    def test_unanswered_other_question_remains_unread(self):
        self.ask()
        other=self.f.ask("engineering","Who covers the API?")
        self.turn("engineering",signup=ACTOR,signup_question=self.check)
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",other)[0],1)
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?",self.check)[0],0)
        self.turn("engineering",report="The API team.")
        self.assertEqual(self.history("engineering")[-1]["answers"],[other])
        self.receive()
        self.confirm()
        self.status("verified and linked")

    def test_lost_verification_response_resolves_as_unknown_without_another_send(self):
        self.queue()
        self.receive()
        self.adapter.responses.extend([provider.ORG,provider.INBOX,{"human_email":provider.HUMAN}])
        self.h.route(self.h.form("attach",human_email=provider.HUMAN))
        verify=self.h.form("verify",otp_code=provider.CODE)
        self.adapter.responses.extend([provider.ORG,provider.INBOX,TimeoutError("transport error")])
        self.h.route(verify)
        self.restart()
        self.assertEqual(self.state(),"unknown")
        with self.assertRaises(store.Conflict):
            self.h.route(verify)
        self.status("unconfirmed outcome")
        self.inactive()
        self.assertEqual(self.adapter.events.count("POST"),3)

    def test_reassigned_target_cannot_continue_the_old_human_step(self):
        self.queue()
        self.receive()
        form=self.h.form("attach",human_email=provider.HUMAN)
        self.f.update("UPDATE org_members SET parent_id='engineering' WHERE id=?",ACTOR)
        self.restart()
        self.assertEqual(self.state(),"held")
        with self.assertRaises(store.Conflict):
            self.h.route(form)
        self.assertFalse(self.dispatch())
        self.assertEqual(self.adapter.events.count("POST"),1)
        self.inactive()
