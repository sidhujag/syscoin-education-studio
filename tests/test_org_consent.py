"""Recipient opt-outs on synthetic inbound notifications and a local queued send."""
from unittest import TestCase

from studio import client_mail_send as org_outbound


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
