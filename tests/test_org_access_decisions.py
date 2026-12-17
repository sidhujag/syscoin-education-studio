"""Private decisions survive separate access holds, with the real scheduler and fake services."""
from itertools import product
from unittest import TestCase

from studio import cloud_briefing, cloud_voice, org_chat, org_decisions, org_experiments, org_store as store
from tests import test_operations as operations, test_org_attendance as meeting
from tests import test_org_experiments as studies, test_org_paired_answers as paired, test_org_public as social
from tests import test_org_requests as services, test_org_runtime as scripted


QUESTION="Should we also include a French version?"
PRIVATE="The planning session starts at 16:40 UTC."
CLAIM="I completed the requested change."


class AccessDecisions(TestCase):
    def fixture(self,cls):
        case=cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def ask(self,f,actor,body):
        return f.owner_action("message",member_id=actor,body=body)["event_id"]

    def turn(self,f,actor,ids,notice,*,signal="owner",mixed=False,**fields):
        f.update("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!=?",f.now+store.DAY,actor)
        self.assertTrue(f.tick(after=5,title=CLAIM,report=(CLAIM+" " if mixed else "")+QUESTION,
            signal=signal,other_answer=PRIVATE,memory=CLAIM,team_lesson=CLAIM,**fields))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        f.restart()
        with store.database(f.path) as db:
            items=org_chat.history(db,f.now,"dm:"+actor)["items"]
        reply,=[m for m in items if m["answers"]]
        self.assertCountEqual(reply["answers"],ids)
        self.assertEqual(reply["body"].count(notice),1)
        self.assertEqual(sum(m["body"].count(PRIVATE) for m in items),1)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",CLAIM,CLAIM))
        self.assertFalse(f.rows("SELECT 1 FROM org_notes WHERE instr(body,?)",CLAIM))
        self.assertEqual([tuple(r) for r in f.rows("SELECT status,charged FROM org_turns")],[("completed",1)])
        actions=f.rows("SELECT id,kind,title,body FROM org_events WHERE member_id=? AND attention=1",actor)
        if mixed:
            self.assertIn("held the decision request",reply["body"])
            self.assertFalse(actions)
            self.assertFalse(f.rows("SELECT 1 FROM org_decision_queue"))
            return
        self.assertNotIn("held the decision request",reply["body"])
        self.assertEqual(len(actions),1)
        key,kind,title,body=actions[0]
        self.assertEqual((kind,title,body),(signal,"Decision needed",notice+"\n\n"+QUESTION))
        self.assertFalse(f.rows("SELECT 1 FROM org_chat_answers WHERE report=?",key))
        self.assertEqual(sum(m["body"].count(QUESTION) for m in items),int(signal=="owner"))
        if signal=="owner":
            self.assertFalse(f.tick(after=301))
            return reply["body"]
        self.assertTrue(f.tick(after=5,signal="owner",team_decision=dict(action="escalate",body="Check the audience.")))
        packet=f.sent[-1]
        self.assertEqual(packet["you"]["id"],"coordinator")
        self.assertEqual(packet["decision_request"]["body"],body)
        for private in (PRIVATE,CLAIM,"private-input","private-result","Check the budget","requested to leave"):
            self.assertNotIn(private,str(packet))
        f.restart()
        card,=[r for r in cloud_briefing.read(f.swarm,f.now)["items"] if r["category"]=="Decision"]
        self.assertEqual((card["id"],card["lead_id"],card["question"]),(key,actor,body))
        self.assertEqual(tuple(f.one("SELECT event_id,action,answer_id FROM org_decision_queue")),
                         (key,"escalate",card["revision"]))
        self.assertFalse(f.tick(after=301))
        self.assertEqual(f.one("SELECT sum(charged) FROM org_turns")[0],2)
        return reply["body"]

    def service(self,signal,*,mixed=False,meet=False):
        visit=self.fixture(meeting.Attendance) if meet else None
        f=visit.f if visit else self.fixture(scripted.OrganizationRuntime)
        actor="engineering"
        if visit:
            ticket=visit.join(actor)
        if signal=="delegate":
            with store.database(f.path,write=True) as db:
                org_decisions.configure(db,f.now,dict(enabled=True))
        api=self.fixture(services.Requests)
        api.path=api.swarm.db_path=f.path
        api.permit(actor=actor,action="service_write",limit_micros=80)
        self.assertIn("queued",api.submit(actor=actor))
        self.assertTrue(api.tick()) # The next reservation would exceed the remaining 55 micros.
        who="Aster" if signal=="delegate" else "me"
        ids=[self.ask(f,actor,"Request a private document check."),
             self.ask(f,actor,"What time is our private meeting?"),
             self.ask(f,actor,"Ask "+who+" about adding French.")]
        fields={}
        if visit:
            ids.append(self.ask(f,actor,"Leave this Meet."))
            fields.update(meet_action="leave",meet_status=False,meet_request=ids[-1])
        request=dict(action="send",target=api.target,operation="check",arguments='{"id":"private-input"}',
                     question=ids[0],recipe="")
        reply=self.turn(f,actor,ids,"Service request held.",signal=signal,mixed=mixed,service_request=request,**fields)
        if visit:
            self.assertIn("requested to leave",reply)
            cloud_voice.end(visit.service,ticket,departed=True)
            f.restart()
            self.assertNotIn(actor,visit.sync())
            self.assertEqual(visit.view(actor)["state"],"staying out")
        self.assertFalse(api.tick())
        self.assertEqual(api.calls,1)
        self.assertEqual(api.rows("SELECT state,question FROM org_service_requests"),[("succeeded",None)])
        self.assertEqual(api.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("succeeded",25)])

    def paired(self,f,actor,signal,mixed,answer_id,*,duplicate=False,**fields):
        self.ask(f,actor,"Ask about adding French." if duplicate else
                 "Ask about adding French and remind me of the private meeting time.")
        f.update("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!=?",f.now+store.DAY,actor)
        report=(CLAIM+" " if mixed else "")+QUESTION
        self.assertTrue(f.tick(after=5,title=CLAIM,report=report,
                              signal=signal,other_answer=report if duplicate else PRIVATE,**fields))
        f.restart()
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE title=? OR instr(body,?)",CLAIM,CLAIM))
        with store.database(f.path) as db:
            chat=org_chat.history(db,f.now,"dm:"+actor)["items"]
        answer,=[m["body"] for m in chat if answer_id in m["answers"]]
        self.assertEqual(answer.count(PRIVATE),int(not duplicate))
        self.assertNotIn(QUESTION,answer)
        self.assertEqual("held the decision request" in answer,mixed)
        decisions=f.rows("SELECT kind,title,body FROM org_events WHERE member_id=? AND attention=1",actor)
        self.assertEqual(len(decisions),int(not mixed))
        if not mixed:
            question,=decisions
            self.assertEqual(question["kind"],signal)
            self.assertEqual(question["body"],QUESTION)
            self.assertIn("Decision needed",question["title"])
            self.assertNotIn(PRIVATE,question["body"])
        self.assertEqual(len(f.rows("SELECT 1 FROM org_decision_queue")),int(not mixed and signal=="delegate"))

    def test_queued_writes_never_become_completed_decision_claims(self):
        for signal in ("owner","delegate"):
            for mixed,duplicate in product((False,True),repeat=2):
                with self.subTest(signal=signal,mixed=mixed,duplicate=duplicate):
                    f=self.fixture(scripted.OrganizationRuntime)
                    with store.database(f.path,write=True) as db:
                        org_decisions.configure(db,f.now,dict(enabled=True))
                    api=self.fixture(services.Requests)
                    api.path=api.swarm.db_path=f.path
                    api.permit(actor="engineering",action="service_write")
                    key=self.ask(f,"engineering","Request a private document check.")
                    request=dict(action="send",target=api.target,operation="check",arguments='{"id":"private-input"}',
                                 question=key,recipe="")
                    self.paired(f,"engineering",signal,mixed,key,duplicate=duplicate,service_request=request)
                    self.assertEqual(api.calls,0)
                    self.assertEqual(api.rows("SELECT state FROM org_service_requests"),[("queued",)])

    def test_draft_waiting_for_review_never_becomes_an_approved_decision_claim(self):
        for provider,mixed,duplicate in product(("x","reddit"),(False,True),(False,True)):
            with self.subTest(provider=provider,mixed=mixed,duplicate=duplicate):
                site=self.fixture(social.Public)
                site.ready(provider)
                key=self.ask(site.f,"marketing","Prepare a guide draft.")
                draft=dict(action="draft",provider=provider,post_id=0,stage="guide",source=social.SOURCE,
                           copy=social.COPY,digest="")
                self.paired(site.f,"marketing","owner",mixed,key,duplicate=duplicate,public_post=draft)
                self.assertEqual(site.view()["posts"][0]["state"],"review")
                self.assertFalse(site.calls())

    def test_distinct_clauses_in_decisions_use_the_same_punctuation_rules(self):
        from studio.org_runtime import _separate_question
        for separator in ("… ", "... ", " — ", " – ", " ‒ ", " - ", "。", "\u2029", "\n"):
            with self.subTest(separator=separator):
                self.assertFalse(_separate_question("I sent the draft"+separator+QUESTION,""))
        for independent in ("¿Incluimos la versión 1.2?", "Should we double-check it at 16:40?",
                            "Should we use weeks 1–2？", "Is 0,25 SYS sufficient?"):
            self.assertTrue(_separate_question(independent,""),independent)
        self.assertFalse(_separate_question("Should we use Option １?","Option 1"))

    def test_private_words_in_other_words_do_not_hold_a_separate_question(self):
        from studio.org_runtime import _separate_question
        for question,answer in (("Should we publish the notes?","No"),
                                ("Should we publish the notes?","No."),
                                ("¿Incluimos la síntesis?","Sí"),
                                ("Are we shipping 3.14.15?","3.14"),
                                ("¿Son suficientes 0,25 SYS?","25"),
                                ("Can we review at 16:40?","40"),
                                ("Can we cover version 1.2?","1"),
                                ("Should we cover version 12?","2"),
                                ("Can we release it today?","day")):
            with self.subTest(question=question):
                self.assertTrue(_separate_question(question,answer))
        for question,answer in (("Should we print “ＮＯ” here?","no"),
                                ("¿Podemos decir sí?","Sí"),
                                ("Should we tell Aster Cobalt 8127?","Cobalt 8127."),
                                ("¿Revelamos el Proyecto 123?","Proyecto 123。"),
                                ("Can I share the amber 4521 note?","Amber 4521!"),
                                ("Should we send it at 16:40?","16:40."),
                                ("Should we use project   47?","Project 47"),
                                ("Is 42% enough?","42%"),
                                ("Should we show $10?","$10")):
            with self.subTest(question=question):
                self.assertFalse(_separate_question(question,answer))

    def test_short_private_answer_does_not_swallow_a_queued_decision(self):
        question="Should we add Spanish to the release notes?"
        f=self.fixture(scripted.OrganizationRuntime)
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,dict(enabled=True))
        api=self.fixture(services.Requests)
        api.path=api.swarm.db_path=f.path
        api.permit(actor="engineering",action="service_write")
        key=self.ask(f,"engineering","Check the document. Is our call off? Ask Aster about Spanish.")
        f.update("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!='engineering'",f.now+store.DAY)
        request=dict(action="send",target=api.target,operation="check",arguments='{"id":"private-input"}',
                     question=key,recipe="")
        self.assertTrue(f.tick(after=5,title="Check",report=question,signal="delegate",
                               other_answer="No",service_request=request))
        f.restart()
        with store.database(f.path) as db:
            chat=org_chat.history(db,f.now,"dm:engineering")["items"]
        answer,=[m["body"] for m in chat if key in m["answers"]]
        self.assertTrue(answer.endswith("\n\nNo"))
        self.assertNotIn("held the decision request",answer)
        self.assertEqual(api.calls,0)
        self.assertTrue(f.tick(after=5,signal="owner",team_decision=dict(action="escalate",body="Get a review.")))
        self.assertEqual(f.sent[-1]["decision_request"]["body"],question)

    def test_budget_hold_keeps_the_owner_question(self):
        self.service("owner")

    def test_departure_and_private_answer_stay_out_of_the_aster_question(self):
        self.service("delegate",meet=True)

    def test_mixed_claim_and_question_still_cannot_reach_aster(self):
        self.service("delegate",mixed=True)

    def test_stale_public_approval_keeps_only_the_independent_question(self):
        for provider in ("x","reddit"):
            with self.subTest(provider=provider):
                site=self.fixture(social.Public)
                site.ready(provider)
                draft=site.draft(provider)
                f=site.f
                ids=[self.ask(f,"coordinator",q) for q in ("Review the guide.","Ask me about French. When is our meeting?")]
                decision=dict(action="approve",post_id=draft["id"],provider=provider,stage="",source="",copy="",digest="0"*64)
                self.turn(f,"coordinator",ids,"Public action held.",public_post=decision)
                self.assertEqual(site.view()["posts"][0]["state"],"review")
                self.assertFalse(site.calls())

    def test_rollout_removed_during_inference_cannot_run(self):
        f=self.fixture(scripted.OrganizationRuntime)
        rpc=self.fixture(operations.Rollouts)
        rpc.path=f.path
        rpc.permit(actor="engineering")
        reference=rpc.offer("engineering")["rpc_rollouts"][0]["reference"]
        question=self.ask(f,"engineering","Prepare the RPC change. Ask me about French and confirm our private date.")
        self.turn(f,"engineering",[question],"RPC rollout held.",rpc_rollout=reference,during=rpc.configure)
        self.assertFalse(f.rows("SELECT 1 FROM org_grant_claims"))
        rpc.bridge.assert_not_called()

    def test_invalid_study_does_not_suppress_a_separate_question(self):
        f=self.fixture(scripted.OrganizationRuntime)
        with store.database(f.path,write=True) as db:
            org_experiments.install(db)
        question=self.ask(f,"engineering","Plan a study. Ask me about French and confirm our private date.")
        self.turn(f,"engineering",[question],"Study held.",study=dict(studies.DESIGN,minimum=0))
        self.assertFalse(f.rows("SELECT 1 FROM org_studies"))

    def test_refused_task_labels_only_the_selected_study_and_rollout(self):
        for selected in (False,True):
            with self.subTest(selected=selected):
                f=self.fixture(paired.PairedAnswers).f
                rpc=self.fixture(operations.Rollouts)
                rpc.path=f.path
                rpc.permit(actor="engineering")
                with store.database(f.path,write=True) as db:
                    org_experiments.install(db)
                reference=rpc.offer("engineering")["rpc_rollouts"][0]["reference"]
                self.ask(f,"engineering","Review the study and rollout. Ask me about French.")
                self.assertTrue(f.tick(signal="owner",report=QUESTION,task=dict(paired.TASK,cents=101),
                    study=studies.DESIGN if selected else "none",rpc_rollout=reference if selected else ""))
                f.restart()
                body=f.one("SELECT body FROM org_events WHERE kind='owner' AND attention=1")[0]
                status="No task started."+(" Study held. RPC rollout held." if selected else "")
                self.assertEqual(body,status+"\n\n"+QUESTION)
                self.assertFalse(f.rows("SELECT 1 FROM org_studies UNION ALL SELECT 1 FROM org_sessions"))
                self.assertFalse(f.rows("SELECT 1 FROM org_grant_claims"))
                rpc.bridge.assert_not_called()
