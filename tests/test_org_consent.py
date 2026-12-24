"""Recipient opt-outs on synthetic inbound notifications and a local queued send."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_correspondence, cloud_mail, org_capacity, org_correspondence as mail
from studio import org_grants, org_outbound, org_store as store
from tests import test_org_outbound as wire
from tests.test_org_grants import payload
from tests import seeded_roster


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
        # A real signed independent worker and current owner grant, fake mail provider.
        from tests.test_app_worker_mail import WorkerMail
        fixture=WorkerMail()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.related("email_send")
        with fixture.f.db(True) as db:
            target=db.execute("SELECT target FROM org_grants WHERE id=?",(fixture.grant_id,)).fetchone()[0]
            # Make the next already-authorized inbox poll due before this pending send.
            db.execute("UPDATE org_accounts SET next_at=? WHERE member_id='coordinator'",(fixture.f.now,))
        fixture.f.now+=1
        fixture.incoming=wire.incoming(message_id="stop",timestamp=fixture.f.now,text=wording)
        cloud_mail.tick(fixture.s,clock=fixture.clock)
        fixture.requests.clear()
        fixture.key.reset_mock()
        self.assertTrue(fixture.deliver())
        self.assertFalse(fixture.requests or fixture.posts or fixture.key.called)
        self.assertFalse(fixture.deliver())
        self.assertEqual(fixture.status(),"cancelled")  # client() reopens the signed agent slot
        with fixture.f.db() as db:
            self.assertTrue(org_outbound.blocked(db,"coordinator",wire.SENDER))
            self.assertFalse(org_outbound.blocked(db,"coordinator","other@example.invalid"))
            self.assertFalse(org_grants.find(db,fixture.f.now,"coordinator","email_send",target))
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
