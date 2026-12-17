"""Optional owner news and decision requests are distinct on the same worker turn."""
from unittest import TestCase

from studio import org_chat, org_decisions, org_store as store
from tests import test_org_owner_updates as updates


class UpdateRequests(TestCase):
    def test_facts_do_not_turn_into_access_requests(self):
        for text in (
            "The inbox provider failed to connect. Two replies are delayed.",
            "We set up AgentMail yesterday. All six addresses now receive messages.",
            "The AgentMail dashboard link is broken.",
            "Link to the inbox provider dashboard is broken.",
            "Access was restored. The team can connect again.",
            "We granted access yesterday. Approval is on file.",
            "No pudimos conectar el proveedor de correo.",
            "Podemos recibir mensajes de nuevo.",
            "Reconnect failed. Two replies are still queued.",
            "Set up the account yesterday. It's working.",
            "Solicitamos acceso al panel ayer. Seguimos esperando respuesta.",
            "Conectar el proveedor de correo volvió a fallar.",
            "Reconnect timed out.",
            "Reconnect to the mail provider timed out.",
            "Reconnect to AgentMail failed. Two replies are delayed.",
            "Reconnect to AgentMail succeeded.",
            "Reconnect succeeded. All inboxes are receiving mail.",
            "Set up the account this morning.",
            "Solicitamos acceso al panel esta mañana.",
            "Solicitamos acceso al panel la semana pasada.",
            "Conectar el proveedor de correo funcionó.",
            "Registramos la pregunta «¿Puedo publicar la guía?».",
            'The new heading is "Can I publish this?".',
        ):
            with self.subTest(text=text):
                self.assertFalse(org_chat._asks_for_permission(text))

    def test_requests_are_recognized_by_wording_independently_of_service(self):
        for text in (
            "Can I get access to AgentMail?",
            "Could you give us access to the inbox provider?",
            "I have a draft ready, could you authorize it?",
            "Please connect an inbox provider for our team.",
            "The build is ready. Could you please grant us read access?",
            "May I publish the revised guide?",
            "Can you approve the draft?",
            "¿Me das acceso al panel?",
            "Would you mind giving Community access to the dashboard?",
            "The guide is finished and we need your approval to publish.",
            "Please let the team use the calendar.",
            "¿Me autorizas a conectar el proveedor?",
            "¿Puedo publicar la guía corregida?",
            "¿Puedes volver a conectar el proveedor?",
            "¿Puedes darnos permiso para publicar?",
            "We need your permission to retry the failed import.",
            "We need your approval to publish the new guide because it is ready.",
            "Grant the team access to the project that was approved.",
            "Solicito permiso para repetir la importación que falló.",
            "El título es «¿Puedo publicar?». ¿Puedes darme acceso?",
            "The FAQ now says “Can I publish the guide?” We need your approval to release the update.",
            "The error reads “Import failed.” Please approve a retry.",
            "El error dice «Falló la importación.» Solicito permiso para reintentar.",
            "Reconnect to AgentMail to retry the failed import.",
        ):
            with self.subTest(text=text):
                self.assertTrue(org_chat._asks_for_permission(text))

    def test_existing_grants_negations_and_work_on_permission_errors_are_news(self):
        for text in (
            "We have access to the dashboard.",
            "Have access to the dashboard now. The schedule is ready.",
            "Permission to publish was granted this afternoon.",
            "We requested access yesterday.",
            "I’m not requesting permission to publish.",
            "We need no additional access. Existing permissions are sufficient.",
            "We need to fix the permissions check.",
            "We need to fix access errors on the dashboard.",
            "The team needs a new access log.",
            "Ya tenemos acceso al panel.",
            "No necesitamos permiso para publicar.",
        ):
            with self.subTest(text=text):
                self.assertFalse(org_chat._asks_for_permission(text))

    def test_direct_and_polite_requests_belong_on_the_decision_route(self):
        for text in (
            "I'm requesting access to the dashboard for the team.",
            "I’m requesting your permission to publish the corrected guide.",
            "We are asking for permission to publish.",
            "The brief is ready, please approve it.",
            "Can I have permission to use the studio?",
            "We need you to grant access for the team.",
            "Please give the team access now.",
            "Requesting approval to publish the revised release notes.",
            "Permission to publish the corrected guide, please?",
            "I'd like your approval to publish the revised notes.",
            "The team needs your approval to send the corrected announcement.",
            "Solicito permiso para publicar la guía corregida.",
            "¿Me das permiso para publicar la guía corregida?",
            "El borrador está listo, por favor autoriza la revisión.",
        ):
            with self.subTest(text=text):
                self.assertTrue(org_chat._asks_for_permission(text))

    def test_bare_headings_are_not_commands_in_the_body(self):
        for noun in ("issue","problems","update","failure","status"):
            with self.subTest(noun=noun):
                self.assertFalse(org_chat._asks_for_permission("Reconnect "+noun,subject=True))
        self.assertTrue(org_chat._asks_for_permission("Reconnect accounts"))
        for request in ("Reconnect now","Reconnect the failed service.","Can you reconnect the service?",
                        "Grant the team access to the project that was approved."):
            with self.subTest(request=request):
                self.assertTrue(org_chat._asks_for_permission(request,subject=True))

    def test_reported_action_and_requested_action_have_different_subjects(self):
        for report,request in (
            ("Reconnect status", "Reconnect the inbox to retry the failed delivery."),
            ("Reconnect successful", "Reconnect to the service that failed."),
            ("Reconnect attempt failed. Two replies are waiting.", "Reconnect the failed service."),
            ("Reconnect still failing.", "Reconnect the failing inbox."),
            ("Reconnect to the service failed twice.", "Reconnect to the service to verify status."),
            ("Set up the phone yesterday.", "Set up the phone that arrived yesterday."),
            ("Conectar el buzón sigue fallando.", "Conectar el buzón que falló ayer."),
            ("Solicitamos acceso al buzón hace una hora.", "Solicitamos acceso al informe de ayer, por favor."),
            ("Solicitamos acceso al panel hace dos días.", "Solicitamos acceso al informe de ayer."),
        ):
            with self.subTest(report=report):
                self.assertFalse(org_chat._asks_for_permission(report))
            with self.subTest(request=request):
                self.assertTrue(org_chat._asks_for_permission(request))

    def turn(self,subject,body,**fields):
        t=updates.PrivateUpdates()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.turn("engineering",[dict(updates.update(body),subject=subject)],
               deliverable=updates.runtime.BRIEF,**fields)
        t.f.restart()
        self.assertEqual(t.f.one("SELECT count(*) FROM org_work")[0],1)
        with store.database(t.f.path) as db:
            return ([r[1] for r in t.notes()],
                    [r["question"] for r in org_decisions.owner_requests(db,t.f.now)],
                    org_chat.inbox(db,t.f.now)["unread"])

    def test_factual_update_can_accompany_a_separate_approval(self):
        news="The provider failed to connect. Two replies are delayed."
        question="Should we publish the revised draft?"
        self.assertEqual(self.turn("Inbox provider",news,signal="owner",report=question),([news],[question],2))

    def test_permission_question_in_subject_does_not_create_a_decision(self):
        self.assertEqual(self.turn("Please grant me access","The build is ready."),([],[],0))

    def test_request_echo_does_not_displace_the_real_decision(self):
        question="May we publish the guide?"
        self.assertEqual(self.turn("Release","Could you approve publication?",signal="owner",report=question),
                         ([],[question],1))

    def test_approval_and_unrelated_status_survive_restart_independently(self):
        question="Should we publish the release notes?"
        news="We need to fix access errors on the dashboard. Three users are blocked."
        self.assertEqual(self.turn("Status",news,signal="owner",report=question),([news],[question],2))

    def test_polite_request_cannot_duplicate_a_decision(self):
        question="Should we publish the release notes?"
        self.assertEqual(self.turn("Release","I'd like your approval to publish the revised notes.",
                                   signal="owner",report=question),([],[question],1))

    def test_recovery_heading_keeps_news_and_a_separate_decision(self):
        question="Should we publish the release notes?"
        news="All five inboxes are receiving mail again."
        self.assertEqual(self.turn("Reconnect successful",news,signal="owner",report=question),
                         ([news],[question],2))

    def test_past_date_in_requested_item_does_not_turn_an_ask_into_news(self):
        question="¿Aprobamos la traducción?"
        ask="Solicitamos acceso al informe de ayer, por favor."
        self.assertEqual(self.turn("Soporte",ask,signal="owner",report=question),([],[question],1))
