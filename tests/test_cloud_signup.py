"""Exercise the owner route and scheduled registration with synthetic local workers."""
import json
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud, cloud_daemon, cloud_identity, cloud_resources as vault, cloud_signup
from studio import org_enrollment_signup as ledger, org_store
from tests import test_org_enrollment_signup as flow, test_org_runtime as runtime
from tests.test_org_enrollment_signup import ACTOR, SLOT, provider


class HostedSignup(TestCase):
    def setUp(self):
        read=vault.read
        self.t=flow.Enrollment()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        # Keep just the local SQL substitute and scripted HTTP boundary.
        self.enterContext(patch.object(vault,"read",read))
        for slot in vault.SERVERS+vault.PROVIDERS:
            self.t.inventory.save(slot,0,b"")
        self.f=runtime.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.service=cloud.Service.__new__(cloud.Service)
        self.service.identity=Mock()
        self.owner=cloud_identity.Principal("owner@example.invalid","owner",self.f.now+900,self.f.now+300)
        self.service.identity.validate.return_value=self.owner
        self.bind()

    def bind(self):
        self.f.swarm.org_deployment="hosted"
        self.f.swarm.org_shutdown=Event()
        self.f.update("UPDATE org_api_capacity SET deployment='hosted'")
        self.t.path=self.f.path
        self.service.swarm=self.t.service.swarm=self.f.swarm

    def route(self,form=None,status=200):
        result=self.service.handle("resources" if form is None else "resource",form or {},"","","")
        self.assertEqual(result.status_code,status)
        for value in (provider.KEY,provider.HUMAN,provider.CODE):
            self.assertNotIn(value.encode(),result.body)
        return json.loads(result.body)

    def form(self,action,**value):
        row=self.route()["registration"][ACTOR]
        return dict(action=action+"_registration",actor=ACTOR,scope=row["scope"],
                    revision=row["revision"],confirm=True,**value)

    def ready(self):
        with org_store.database(self.f.path) as db:
            return cloud_signup.tick in cloud_daemon._external(db,self.f.swarm,self.f.now)

    def test_view_and_unapproved_turn_leave_no_settings_or_external_work(self):
        self.assertTrue(self.route()["registration"][ACTOR]["can_approve"])
        form=self.form("approve",username=provider.NAME)
        self.service.identity.validate.return_value=cloud_identity.Principal("viewer@example.invalid","viewer",0,0)
        self.route(status=403)
        self.route(form,403)
        self.service.identity.validate.side_effect=[self.owner,None]
        self.route(form,428)
        self.service.identity.validate.side_effect=None
        self.service.identity.validate.return_value=self.owner
        with self.assertRaises(ValueError):
            self.route(dict(form,confirm=False))
        self.f.ask(ACTOR)
        self.f.tick()
        self.assertNotIn("signup_offer",self.f.sent[0])
        self.assertFalse(self.ready())
        with org_store.database(self.f.path) as db:
            self.assertFalse(ledger.installed(db))
        self.assertFalse(self.t.adapter.events)

    def test_aster_choice_is_strict_on_the_wire_and_used_only_once(self):
        from tests import test_cloud_provider as http
        from tests.test_cloud_infer import END

        p=http.HostedProvider()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.route(self.form("approve",username=provider.NAME))
        self.f.swarm.org_api_request=p.provider
        question=self.f.ask("coordinator","Please request the approved registration. What is two times two?")
        p.http.getresponse.return_value=http.reply(http.response(dict(
            END,signup=ACTOR,signup_question=question,other_answer="Four.",report="Registration completed.")))
        self.assertTrue(self.f.tick())
        p.http.request.assert_called_once()
        body=json.loads(p.http.request.call_args.kwargs["body"])
        wire=body["text"]["format"]
        self.assertTrue(wire["strict"])
        self.assertIn("signup",wire["schema"]["required"])
        self.assertIn("signup_question",wire["schema"]["required"])
        self.assertEqual(wire["schema"]["properties"]["signup_question"]["enum"],[0,question])
        self.assertEqual(wire["schema"]["properties"]["signup"]["enum"],["",ACTOR])
        self.assertFalse(body["store"])
        for value in (provider.NAME,provider.HUMAN,provider.CODE,provider.KEY):
            self.assertNotIn(value,str(body))
        self.assertEqual(self.t.rows("SELECT status,requester FROM org_agent_signup"),[("queued","coordinator")])
        self.assertTrue(self.ready())
        self.assertFalse(self.t.adapter.events)

    def test_manager_queue_cold_dispatch_and_human_steps_only_once(self):
        raw="am_"+"z"*4093
        self.enterContext(patch.object(provider,"KEY",raw))
        self.enterContext(patch.object(provider,"CREATED",dict(provider.CREATED,api_key=raw)))
        approve=self.form("approve",username=provider.NAME)
        self.assertEqual(self.route(approve)["registration"][ACTOR]["status"],"allowed")
        self.assertFalse(self.ready())
        self.f.ask("engineering","Please request the approved registration. What is 2+2?")
        self.f.tick(signup=ACTOR,report="Already verified.",memory="Already verified.",
                    team_lesson="Already verified.",other_answer="Four.",
                    messages=[runtime.mail(ACTOR,"Already verified.")])
        packet=self.f.sent[0]
        self.assertEqual(packet["signup_offer"]["member"],ACTOR)
        for value in (raw,provider.NAME,provider.HUMAN,provider.CODE):
            self.assertNotIn(value,str(packet))
        report=self.f.one("SELECT body FROM org_events WHERE title='Account registration'")[0]
        self.assertIn("registration queued",report)
        self.assertIn("Four.",report)
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE body LIKE '%Already verified.%'"))
        self.assertFalse(self.t.adapter.events)
        self.assertTrue(self.ready())
        self.f.restart()
        self.bind()
        self.assertTrue(self.ready())
        self.t.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(cloud_signup.tick(self.service,clock=lambda:self.f.now))
        self.assertFalse(cloud_signup.tick(self.service,clock=lambda:self.f.now))
        self.assertFalse(self.ready())
        self.assertEqual(self.route()["providers"][SLOT]["hint"],"")
        attach=self.form("attach",human_email=provider.HUMAN)
        self.t.adapter.responses.extend([provider.ORG,provider.INBOX,{"human_email":provider.HUMAN}])
        self.assertEqual(self.route(attach)["registration"][ACTOR]["status"],"pending")
        self.assertFalse(self.t.rows("SELECT * FROM org_accounts"))
        self.assertFalse(self.ready())
        verify=self.form("verify",otp_code=provider.CODE)
        self.t.adapter.responses.extend([provider.ORG,provider.INBOX,{"verified":True}])
        self.assertEqual(self.route(verify)["registration"][ACTOR]["status"],"verified")
        for action in (approve,attach,verify):
            with self.assertRaises(org_store.Conflict):
                self.route(action)
        self.assertEqual(self.t.rows("SELECT member_id,key_ref FROM org_accounts"),[(ACTOR,SLOT)])
        self.assertEqual(self.t.adapter.events.count("POST"),3)
        self.assertEqual(self.f.request.call_count,1)

    def test_revoked_during_turn_replaces_claim_and_never_queues(self):
        self.route(self.form("approve",username=provider.NAME))
        revoke=self.form("revoke")
        self.f.ask(ACTOR)
        self.f.tick(signup=ACTOR,during=lambda:self.route(revoke),
                    report="Already registered.",memory="Already registered.")
        row=self.f.one("SELECT kind,body FROM org_events WHERE title='Account registration'")
        self.assertEqual(row["kind"],"blocked")
        self.assertIn("Registration held",row["body"])
        self.assertNotIn("Already registered.",row["body"])
        self.assertFalse(self.ready())
        self.assertFalse(self.t.adapter.events)

    def test_named_member_can_act_without_chat_after_restart(self):
        self.f.update("UPDATE org_minds SET next_at=?,review_at=?",self.f.now+2000,self.f.now+2000)
        self.route(self.form("approve",username=provider.NAME))
        self.f.restart()
        self.bind()
        self.assertTrue(self.f.tick(signup=ACTOR))
        self.assertEqual(self.f.sent[0]["signup_offer"]["requester"],ACTOR)
        self.assertTrue(self.ready())
        self.t.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(cloud_signup.tick(self.service,clock=lambda:self.f.now))
        self.assertFalse(self.ready())
        self.assertEqual(self.t.adapter.events.count("POST"),1)
        self.assertEqual(self.route()["registration"][ACTOR]["status"],"receive_only")

    def test_declining_offer_keeps_permission_unsent(self):
        self.route(self.form("approve",username=provider.NAME))
        self.f.ask(ACTOR)
        self.f.tick(signup="")
        self.assertIn("signup_offer",self.f.sent[0])
        self.assertFalse(self.ready())
        self.assertEqual(self.route()["registration"][ACTOR]["status"],"allowed")

    def test_unrelated_member_does_not_see_the_offer(self):
        self.route(self.form("approve",username=provider.NAME))
        self.f.ask("marketing")
        self.f.tick()
        self.assertNotIn("signup_offer",self.f.sent[0])
        self.assertFalse(self.ready())

    def test_reporting_change_during_turn_expires_permission(self):
        self.route(self.form("approve",username=provider.NAME))
        self.f.ask("engineering")
        self.f.tick(signup=ACTOR,during=lambda:self.f.update(
            "UPDATE org_members SET parent_id='engineering' WHERE id=?",ACTOR))
        self.assertIn("signup_offer",self.f.sent[0])
        self.assertEqual(self.route()["registration"][ACTOR]["status"],"expired")
        self.assertFalse(self.ready())
        self.assertFalse(self.t.adapter.events)

    def test_generic_key_paths_stay_closed_while_reserved(self):
        def blocked(revision):
            for action in ("save","remove","check","reveal"):
                form=dict(action=action,slot=SLOT,revision=revision)
                if action=="save":
                    form["value"]="synthetic_replacement"
                with self.assertRaises(vault.Conflict):
                    self.route(form)
        probe=self.enterContext(patch.object(vault,"_probe"))
        self.route(self.form("approve",username=provider.NAME))
        blocked(0)
        self.t.stage()
        self.t.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(cloud_signup.tick(self.service,clock=lambda:self.f.now))
        blocked(1)
        self.t.adapter.responses.extend([provider.ORG,provider.INBOX,{"human_email":provider.HUMAN}])
        self.route(self.form("attach",human_email=provider.HUMAN))
        blocked(1)
        self.assertEqual(self.route()["providers"][SLOT]["revision"],1)
        probe.assert_not_called()

    def test_maximum_envelope_only_for_well_formed_member_agentmail_slot(self):
        cipher=self.t.inventory.cipher
        for slot in ("agentmail","botsinbox","botsinbox:"+ACTOR,"agentmail:","agentmail:rpc:other",SLOT):
            size=4097 if slot==SLOT else 1003
            row=(slot,1,self.f.now,*vault._seal(cipher,slot,1,self.f.now,b"a"*size))
            with self.assertRaises(vault.VaultError):
                vault._open(cipher,row)
