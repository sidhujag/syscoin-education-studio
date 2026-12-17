"""Recipient opt-outs on synthetic inbound notifications and a local queued send."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_correspondence, cloud_mail, org_capacity, org_correspondence as mail
from studio import org_grants, org_outbound, org_store as store
from tests import test_org_outbound as wire
from tests.test_org_grants import payload


class InboundConsent(TestCase):
    def test_clear_requests_in_subject_body_or_preview(self):
        for wording in (
            "Please stop all emails.", "STOP E-MAILS", "Could you please stop further messages?",
            "Stop all future communications to me.", "Thanks, please discontinue all correspondence.",
            "Please stop all e‑mails from your team.", "Please stop all email communications.",
            "Please stop all emails from our project team.", "Stop emails regarding the course.",
            "Please stop all promotional emails.", "Stop any further marketing messages to me.",
            "Please stop all emails to this email address.", "Stop these emails starting next week.",
            "I no longer wish to receive these emails.", "I don't want any further messages.",
            "No quiero más correos sobre la guía.", "Ya no deseamos recibir mensajes del equipo.",
            "No quiero ningún correo.", "Quiero dejar de recibir sus correos.",
            "Hello\nPlease stop all emails about the guide\nThanks",
            "Por favor, no me escriban más.", "No me escriba, por favor.", "No nos escribáis.",
            "No me envíen más correos.", "No me contacten.", "Dejen de escribirme.",
            "No me vuelvan a contactar.", "No quiero recibir más correos.", "Deme de baja.",
            "Por favor, dejen de enviar correos.", "No deseo recibir sus mensajes.",
        ):
            for field in ("subject", "text", "extracted_text", "preview"):
                with self.subTest(wording=wording, field=field):
                    self.assertTrue(org_outbound._stop({field:wording}))

    def test_questions_about_nodes_filters_and_missing_messages_remain_eligible(self):
        for wording in (
            "How do I stop the local node?", "How can I stop all emails going to spam?",
            "Please stop the local node.", "Please stop email forwarding on the server.",
            "Can this filter stop all emails?", "Please don't stop all emails.",
            "Can you stop emails from going to spam?", "Please stop emails from being filtered.",
            "Please stop the email service for maintenance.", "Can you stop emails bouncing?",
            "I don't want emails to go to spam.", "I don't want emails going to my spam folder.",
            "I don't want email forwarding enabled.", "Please do not unsubscribe me.",
            "No quiero dejar de recibir correos.", "No deseo dejar de recibir mensajes.",
            "Please don't stop emailing me.", "Do not stop sending the guide.",
            "No me escriben desde ayer.", "No me han enviado el correo.",
            "¿Cómo detengo el nodo local?", "No dejen de escribirme.",
        ):
            with self.subTest(wording=wording):
                self.assertFalse(org_outbound._stop(dict(text=wording)))

    def test_standalone_request_between_greeting_and_signature(self):
        self.assertTrue(org_outbound._stop(dict(text="Hi Studio\r\nStop all emails\r\nJules")))
        self.assertFalse(org_outbound._stop(dict(text="How do I\nstop all emails going to spam?")))

    def queued_opt_out(self,wording):
        fixture=wire.Outbound()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        now=wire.NOW+2
        original,=fixture.deliver(wire.incoming(text="Please send me the requested guide."))
        swarm=SimpleNamespace(db_path=fixture.path,org_shutdown=Event(),org_deployment="fixture",
            org_api_model="test-local",model_provider="api",org_parallelism=1,org_api_request=Mock())
        with store.database(fixture.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=36")
            org_capacity.start(db,1,now,deployment="fixture",ceiling=1)
            db.execute("CREATE TABLE org_api_start(id INTEGER PRIMARY KEY,epoch,model,budget)")
            db.execute("INSERT INTO org_api_start VALUES(1,0,'test-local',36)")
            mail.edit(db,now,dict(action="mail_contact",actor="rpc",source=original["id"],name="Reader",
                                  purpose="Send the guide",expires_at=now+3600,confirm=True))
            targets=[t for t,_ in mail.targets(db,now)]
            target=next(t["target"] for t in targets if t["action"]=="email_send")
            org_grants.manage(db,now,payload(operation="email_send",actor="rpc",team=False,
                target=target,included=True,max_micros=0,limit_micros=0),targets)
            context={}
            who=store.member(db,"rpc")
            mail.offer(db,who,context,dict(properties={}),now)
            choice,=context["mail_choices"]
            draft=dict(action="email_send",id=choice["id"],subject="Guide",text="Here is the example.")
            self.assertIn("queued",mail.apply(db,who,context,dict(correspondence=draft),now))
        self.assertFalse(fixture.deliver(wire.incoming(message_id="stop",timestamp=now,text=wording)))
        store.init(fixture.path,now+1)
        fixture.timeline.clear()
        with patch.object(cloud_mail,"_key") as key:
            self.assertTrue(cloud_correspondence.tick(SimpleNamespace(swarm=swarm),clock=lambda:now+2))
            key.assert_not_called()
        self.assertFalse(fixture.timeline)
        with store.database(fixture.path) as db:
            self.assertTrue(org_outbound.blocked(db,"rpc",wire.SENDER))
            self.assertFalse(org_outbound.blocked(db,"rpc","other@example.invalid"))
            self.assertFalse(org_grants.find(db,now+2,"rpc","email_send",target))
            self.assertEqual(tuple(db.execute("SELECT status,subject,body FROM org_mail_outbox").fetchone()),
                             ("cancelled","",""))

    def test_english_stop_all_cancels_before_dispatch_after_restart(self):
        self.queued_opt_out("Please stop all emails.")

    def test_qualified_opt_out_cancels_the_requested_guide(self):
        for wording in ("Please stop all emails about the guide.", "Please stop all emails from Studio.",
                        "Please stop all emails to this email address.", "No quiero más correos sobre la guía."):
            with self.subTest(wording=wording):
                self.queued_opt_out(wording)

    def test_spanish_team_opt_out_cancels_before_dispatch_after_restart(self):
        self.queued_opt_out("Por favor, no me escriban más.")
