"""Read-only call invitations against a synthetic Studio roster."""
from contextlib import closing
import sqlite3
from unittest import TestCase

from studio import org_invite, org_roster


class InvitationTests(TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(org_roster.SCHEMA)
        org_roster.bootstrap(self.db, 1)

    def resolve(self, text):
        self.db.execute("PRAGMA query_only=ON")
        try:
            return org_invite.resolve(self.db, text)
        finally:
            self.db.execute("PRAGMA query_only=OFF")

    def matches(self, text, *ids):
        reply = self.resolve(text)
        self.assertIsNotNone(reply, text)
        self.assertEqual(set(reply), {"members","message"})
        expected = [dict(self.db.execute("SELECT id,name FROM org_members WHERE id=?", (key,)).fetchone())
                    for key in ids]
        self.assertEqual(reply["members"], expected, text)
        self.assertTrue(reply["message"].strip())
        for member in expected:
            self.assertIn(member["name"], reply["message"])

    def test_direct_named_and_role_invites(self):
        for text in (
            "Aster, bring Keiko and the marketing lead into this call",
            "Bring in Keiko Tann and Romi Tejada",
            "Please invite Keiko & Romi to join us on the call.",
            "@Aster, could you please add Keiko and the head of Marketing to this meeting?",
            "Hey, Aster Venn! Invite Keiko and Romi, please.",
            "pull Keiko and Romi in",
            "Ask Keiko and Romi to join the call",
            "Have Keiko and Romi join this meeting",
            "Aster, invite Keiko and Romi to join our call",
        ):
            with self.subTest(text=text):
                self.matches(text, "engineering-tools", "marketing")
        self.matches("Aster can you get Romi Tejada on the call?", "marketing")
        self.matches("Invite Keiko, Romi, and the community manager.", "engineering-tools", "marketing", "community")

    def test_plural_roles_and_duplicate_references_are_ordered_once(self):
        self.matches("Invite the heads of Marketing and Engineering", "marketing", "engineering")
        self.matches("Invite the engineering and marketing leads", "engineering", "marketing")
        self.matches("Add the head of development to our call", "developers")
        self.matches("Invite Keiko, Keiko Tann, and Keiko", "engineering-tools")
        self.matches("Invite Romi and the marketing lead", "marketing")
        self.matches("Invite the product development lead and the community lead", "developers", "community")

    def test_spanish(self):
        for text in (
            "Aster, invita a Keiko y a la líder de marketing a la llamada",
            "Oye Áster, ¿puedes invitar a Keiko y a Romi a esta reunión?",
            "Por favor, añade a Keiko y a Romi a la llamada.",
            "Aster, trae a Keiko y a la jefa de mercadotecnia a esta llamada",
        ):
            with self.subTest(text=text):
                self.matches(text, "engineering-tools", "marketing")
        self.matches("Áster, ¿puedes invitar a Romi Tejada a esta reunión?", "marketing")
        self.matches("Invita a los líderes de la comunidad e ingeniería", "community", "engineering")
        self.matches("Agrega al responsable de desarrollo de productos", "developers")

    def test_ordinary_conversation_must_not_be_handled_as_an_invitation(self):
        for text in (
            None, "", "Aster", "bring marketing a report", "Aster, bring Keiko a summary",
            "Aster, can you get Romi Tejada's report?", "Add Keiko and Romi to the project",
            "Add Romi to the calendar invite", "Aster, ask Keiko about marketing",
            "Did you invite Keiko?", "Can you tell me how to invite Romi?", "Should we invite Keiko?",
            "How do I add the marketing lead?", "Will Keiko join the call?", "Keiko, invite Romi.",
            "Aster, don't invite Keiko", "Aster, can you not add Romi to the call?",
            "If Romi agrees, invite Keiko", "Invite Romi only if Keiko agrees.",
            "Invite Romi, but not Keiko.", "Invite Keiko tomorrow.", "Invite Keiko? I’m undecided.",
            "Aster, invite Keiko. Actually don't.", 'She told me "invite Romi".', "Invite Keiko?",
            "¿Invitaste a Romi?", "No invites a Romi a la llamada", "Invita a Keiko si está disponible",
            "Aster, invita a Romi después de la llamada", "¿Cómo puedes invitar a Keiko?",
            "Aster, add these numbers", "Aster, get Keiko's picture", "Aster, tell me about invitations",
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.resolve(text))

    def test_do_not_guess_a_missing_name_or_match_only_half_the_request(self):
        for text in ("Invite Keik", "Invite Keiko Tann Jr", "Invite Romi Tejad", "Invite Mika Soren-Lee",
                     "Invite the head of Engineering and Unknown Visitor", "Invite Keiko and NotHere",
                     "Invite Keiko or Romi", "Aster, get Nora Soren on this call", "Invita a Keiko y a nadie"):
            with self.subTest(text=text):
                self.matches(text)
        self.assertNotIn("Unknown Visitor", self.resolve("Invite Unknown Visitor")["message"])

    def test_duplicate_first_names_and_retired_members(self):
        other = org_roster.add(self.db, "engineering", "staff", "Keiko Lopez", "", "", 2)
        self.matches("Invite Keiko")
        self.matches("Invite Romi and Keiko")
        self.matches("Invite Keiko Tann", "engineering-tools")
        self.matches("Invite Keiko López", other)
        org_roster.retire(self.db, other, "test", 3)
        self.matches("Invite Keiko Lopez")
        self.matches("Invite Keiko", "engineering-tools")

    def test_head_follows_turnover_not_name_or_role_title(self):
        other = org_roster.add(self.db, "marketing", "manager", "Romi Roy", "Marketing lead", "", 2)
        self.matches("Invite the marketing lead", "marketing")
        head = org_roster.retire(self.db, "marketing", "test", 3)
        self.assertNotEqual(other, head)
        self.matches("Invite the head of Marketing", head)
        self.matches("Invite Romi Tejada")
        self.matches("Invita a la directora de marketing a la reunión", head)

    def test_unicode_normalization_and_exact_surnames(self):
        key = org_roster.add(self.db, "marketing", "staff", "José D’Avila", "", "", 2)
        self.matches("Invite  JOSE   D'AVILA  to  the  call", key)
        self.matches("Invita a José D’Avila", key)
        self.matches("Invite José D")
