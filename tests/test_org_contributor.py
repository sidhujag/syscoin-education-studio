"""An invited person, a signed owner and real hosted scheduling with a fake provider."""
from pathlib import Path
from unittest import TestCase

from studio import model, org_contributor, org_runtime, org_store as store
from tests import test_org_community as human
from tests.hosted_fixture import authorize, hosted


class Exchanges(TestCase):
    detail="El selector muestra la cadena solo al girar la pantalla."
    reply="¿Se ve el nombre completo al poner el teléfono en horizontal?"

    def setUp(self):
        self.f=f=human.Community()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.owner,self.person=f.a,f.b
        self.project=f.invite(f.b)
        f.submit(f.b,"join",consent=True,credit="Private credit")
        f.submit(f.b,"question",body="Private question qwerty",source="https://github.com/syscoin/syscoin/issues/407")
        with store.database(f.path,write=True) as db:
            self.actor=db.execute("SELECT lead_id FROM org_cases").fetchone()[0]
            db.execute("UPDATE org_control SET enabled=1,budget=96")
            db.execute("UPDATE org_minds SET next_at=?,review_at=?",(f.now+store.DAY,f.now+store.DAY))
            db.execute("UPDATE org_minds SET next_at=? WHERE id=?",(f.now,self.actor))
        self.before=self.during=None
        self.opening="ask"
        self.answer=self.reply
        self.sent=[]
        self.restart()

    def restart(self):
        self.swarm=hosted(self.f.path,Path(__file__).resolve().parents[1]/"sources")
        self.swarm.org_community_viewers=lambda:self.f.s.config.viewers
        store.init(self.f.path,self.f.now)
        authorize(self.swarm,self.f.now,self.provider)

    def provider(self,name,model_name,context,schema,prompt,*,before_send,**options):
        self.assertEqual(name,"organization_turn")
        if "audience" in context:
            self.assertFalse(set(options)&{"lookup","infer","images","routes","tools"})
            self.assertEqual(context["role"],"Community lead")
            self.assertNotRegex(str((context,prompt)),r"Private|qwerty|credit|407|https|@|Luna|messages|case_id")
            result=dict(revisit_minutes=10)
            if "feedback" in context:
                result.update(reply=self.answer)
            else:
                result.update(choice=self.opening)
        else:
            self.assertNotIn(self.detail,str(context))
            result=dict(title="Regular turn",report="Routine review.",signal="waiting",focus="Review guidance.",
                memory="",outlook="",revisit_minutes=10,messages=[],read="",reference="",
                project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),team_lesson="",
                management=dict(action="",member_id="",rank="",role="",region="",reason=""))
            if "study" in schema["properties"]:
                result["study"]="none"
            if "assessments" in schema["properties"]:
                result["assessments"]=[]
        self.assertTrue(model._matches(result,schema),schema["required"])
        if self.before:
            self.before()
        before_send()
        self.sent.append(context)
        if self.during:
            self.during()
        return result,(16,28)

    def turn(self,delay=0):
        self.f.now+=delay
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.f.now))

    def state(self,user=None):
        return self.f.member(user or self.person)["posts"][0].get("exchange")

    def act(self,action,*,user=None,**extras):
        user=user or self.person
        member=self.f.member(user)
        post=member["posts"][0]
        self.f.act(user,action,member,post=post["id"],scope=post["exchange"]["scope"],**extras)

    def ask(self):
        self.act("ask_lead",topic="network",consent=True)

    def observe(self,kind="challenge"):
        self.ask()
        self.turn()
        self.assertEqual(self.state()["state"],"invited")
        self.act("exchange_detail",kind=kind,detail=self.detail,consent=True)

    def approve(self):
        self.act("approve_exchange",user=self.owner,approved=True)

    def status(self):
        with store.database(self.f.path) as db:
            return tuple(db.execute("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1").fetchone())

    def test_challenge_moderated_twice_and_resolution_separate_across_restarts(self):
        self.observe()
        self.assertIn("etiqueta",self.state()["opening"])
        self.assertEqual(self.state()["state"],"checking")
        self.assertNotIn(self.detail,str(self.sent))
        self.approve()
        self.restart()
        self.turn(601)
        self.assertNotIn("audience",self.sent[-1])  # normal work between private exchanges
        self.turn(601)
        self.assertEqual(self.sent[-1]["feedback"],dict(kind="challenge",observation=self.detail))
        self.assertEqual(self.state()["state"],"review")
        self.assertNotIn(self.reply,str(self.f.read(self.person)))
        self.assertEqual(self.state(self.owner)["answer"],self.reply)
        self.assertEqual(self.f.metrics()["question_resolution"]["missing"],1)
        self.restart()
        self.approve()
        self.assertEqual(self.state()["answer"],self.reply)
        self.assertEqual(self.f.metrics()["question_resolution"]["missing"],1)
        self.act("confirm_exchange",confirmed=True)
        self.assertEqual(self.f.metrics()["question_resolution"]["numerator"],1)
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT status FROM org_cases").fetchone()[0],"answered")
            self.assertEqual(db.execute("SELECT sum(charged) FROM org_turns").fetchone()[0],3)
            for table in ("org_events","org_case_history","org_notes","org_milestones","org_turns"):
                values=str([tuple(r) for r in db.execute("SELECT * FROM "+table)])
                self.assertNotIn(self.detail,values)
                self.assertNotIn(self.reply,values)
        self.act("withdraw_exchange")
        self.assertIsNone(self.state())
        self.assertNotIn(self.detail,str(self.f.read(self.owner)))
        self.assertEqual(self.f.metrics()["question_resolution"]["missing"],1)

    def test_teach_once_no_agent_turn_before_owner_release(self):
        self.observe("teach")
        self.turn(601)
        self.turn(601)
        self.assertEqual(self.state()["state"],"checking")
        with self.assertRaises(store.Conflict):
            self.act("exchange_detail",kind="challenge",detail="Something different",consent=True)
        with self.assertRaises(store.Conflict):
            self.act("confirm_exchange",confirmed=True)
        self.assertNotIn(self.detail,str(self.sent))
        self.approve()
        self.turn(601)
        self.assertEqual(self.sent[-1]["feedback"]["kind"],"teach")

    def test_optional_no_contact_without_specific_consent_or_on_stopped_team(self):
        with self.assertRaises(store.Conflict):
            self.act("ask_lead",topic="network",consent=False)
        self.turn()
        self.assertNotIn("audience",self.sent[0])
        self.ask()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.f.now+601))
        self.assertEqual(self.state()["state"],"waiting")

    def test_owner_cannot_consent_or_confirm_on_behalf_of_contributor(self):
        f=self.f
        f.invite(f.c,self.project)
        f.submit(f.c,"join",consent=True)
        m=f.member(f.b)
        post=m["posts"][0]
        for user in (self.owner,f.c):
            with self.assertRaises(PermissionError):
                f.act(user,"ask_lead",m,post=post["id"],topic="network",scope=post["exchange"]["scope"],consent=True)
        self.observe()
        self.assertNotIn(self.detail,str(f.read(f.c)))
        with self.assertRaises(PermissionError):
            self.act("approve_exchange",approved=True)
        with self.assertRaises(PermissionError):
            self.act("confirm_exchange",user=self.owner,confirmed=True)

    def test_personal_details_links_and_private_references_never_forwarded(self):
        self.ask()
        self.turn()
        for detail in ("My address is p@example.invalid","example.invalid","https://example.invalid/",
                       "Work #12","caso 17","ｐ＠ｅｘａｍｐｌｅ．ｃｏｍ","a\nsecond line","x"*221):
            with self.subTest(detail=detail),self.assertRaises(ValueError):
                self.act("exchange_detail",kind="teach",detail=detail,consent=True)
        self.assertEqual(self.state()["state"],"invited")

    def test_withdraw_before_send_suppresses_authorization(self):
        self.ask()
        self.before=lambda:self.act("withdraw_exchange")
        self.turn()
        self.assertEqual(self.status(),("interrupted",0))
        self.assertFalse(self.sent)
        self.assertIsNone(self.state())

    def test_withdraw_during_followup_keeps_charge_only(self):
        self.observe()
        self.approve()
        self.turn(601)
        # The page may still show the offer from just before the send.
        m=self.f.member(self.person)
        post=m["posts"][0]
        self.during=lambda:self.f.act(self.person,"withdraw_exchange",m,post=post["id"],scope=post["exchange"]["scope"])
        self.turn(601)
        self.assertEqual(self.status(),("interrupted",1))
        self.assertIsNone(self.state())
        self.assertNotIn(self.detail,str(self.f.read(self.owner)))

    def test_owner_revoke_clears_rows_and_cannot_reanimate_on_restart(self):
        self.observe()
        self.f.act(self.owner,"revoke",self.f.member(self.owner))
        self.restart()
        self.assertEqual(self.f.read(self.person),[])
        with store.database(self.f.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_community_exchange").fetchone())
        self.turn(601)
        self.assertNotIn(self.detail,str(self.sent))

    def test_case_change_before_owner_moderation_invalidates_scope(self):
        self.observe()
        m=self.f.member(self.owner)
        post=m["posts"][0]
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_cases SET revision=revision+1,title='A separate private issue'")
        with self.assertRaises(store.Conflict):
            self.f.act(self.owner,"approve_exchange",m,post=post["id"],scope=post["exchange"]["scope"],approved=True)
        self.assertEqual(self.state()["state"],"ended")
        self.assertNotIn("private issue",str(self.f.read(self.person)))
        self.act("withdraw_exchange")

    def test_stale_proposal_after_human_answer_never_replaces_it(self):
        self.ask()
        def answer():
            m=self.f.member(self.owner)
            self.f.act(self.owner,"answer",m,post=m["posts"][0]["id"],body="A personal reply",approved=True)
        self.during=answer
        self.turn()
        self.assertEqual(self.status(),("interrupted",1))
        self.assertIsNone(self.state())
        self.assertEqual(self.f.member(self.person)["posts"][0]["reply"],"A personal reply")

    def test_viewer_removal_fences_pending_request(self):
        self.ask()
        self.before=lambda:setattr(self.f.s.config,"viewers",())
        self.turn()
        self.assertFalse(self.sent)
        self.assertEqual(self.state(self.owner)["state"],"ended")

    def test_link_from_agent_never_reaches_either_human(self):
        self.observe()
        self.approve()
        self.answer="Visit https://local.invalid for an answer."
        self.turn(601)
        self.turn(601)
        self.assertEqual(self.state()["state"],"declined")
        self.assertNotIn("local.invalid",str(self.f.read(self.owner)))
        self.assertNotIn("local.invalid",str(self.f.read(self.person)))

    def test_expiry_and_actor_retirement_are_not_a_new_permission(self):
        self.ask()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(self.f.now,self.actor))
        self.assertEqual(self.state()["state"],"ended")
        self.f.now+=15*store.DAY
        self.assertEqual(self.state()["state"],"ended")

    def test_permission_does_not_wake_an_off_duty_manager(self):
        self.ask()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?",(self.f.now+3600,))
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.f.now))
        self.assertEqual(self.sent,[])
        self.assertEqual(self.state()["state"],"waiting")

    def test_owner_message_does_not_share_a_turn_with_feedback(self):
        self.ask()
        with store.database(self.f.path,write=True) as db:
            store.event(db,self.f.now,"owner","message","Question","Existing private discussion",
                        peer=self.actor,notify=True)
        self.turn()
        self.assertNotIn("audience",self.sent[-1])
        self.assertIn("Existing private discussion",str(self.sent[-1]))
        self.assertEqual(self.state()["state"],"waiting")

    def test_choice_is_for_one_question_only_and_no_response_is_valid(self):
        first=self.f.member(self.person)
        self.f.submit(self.person,"question",body="A separate private question")
        other=self.f.member(self.person)
        p,q=other["posts"]
        with self.assertRaises(store.Conflict):
            self.f.act(self.person,"ask_lead",other,post=q["id"],scope=p["exchange"]["scope"],
                       topic="network",consent=True)
        self.assertNotEqual(first["posts"][0]["id"],p["id"])
        self.opening="decline"
        self.ask()
        self.turn()
        self.assertEqual([r["exchange"]["state"] for r in self.f.member(self.person)["posts"]],
                         ["declined","offer"])
        self.assertEqual(self.f.metrics()["question_resolution"]["numerator"],0)

    def test_unconfirmed_send_is_not_reissued_when_restored(self):
        self.ask()
        def stop():
            with store.database(self.f.path,write=True) as db:
                db.execute("UPDATE org_control SET enabled=0")
        self.during=stop
        self.turn()
        self.assertEqual(self.status(),("interrupted",1))
        self.assertEqual(self.state()["state"],"unconfirmed")
        self.restart()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            m=store.member(db,self.actor)
            self.assertIsNone(org_contributor.prepare(db,self.swarm,m,{},self.f.now+7200))
        self.act("withdraw_exchange")
        self.assertIsNone(self.state())
