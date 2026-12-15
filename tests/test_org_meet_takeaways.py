"""The same screened words should reach Aster after a restart."""
from unittest import TestCase

from studio import org_knowledge, org_meet_memory as memory, org_store
from tests import test_org_runtime as scripted


def observed(words, suggestion, speaker="participant"):
    return memory.takeaway(suggestion, {"discussion": [
        {"speaker": speaker, "text": words, "via": "caption"}]})


class Observations(TestCase):
    def test_preserve_the_human_statement_instead_of_model_rewording(self):
        for words, suggestion in (
            ("The workshop is at Birch Hall.", "The workshop is at Cedar Park."),
            ("The workshop moved from Alder Hall to Birch Hall.", "The workshop is at Alder Hall."),
            ("El taller será en el parque, solo si hace sol.", "El taller será en el parque."),
            ("The demo is for testnet only.", "The demo is for mainnet."),
        ):
            with self.subTest(words=words):
                self.assertEqual(observed(words, suggestion), words)

    def test_short_remember_request_keeps_the_assertion(self):
        fact = "The picnic is at Juniper Meadows."
        self.assertEqual(observed("Aster, remember the picnic is at Juniper Meadows.", fact), fact)
        self.assertEqual(observed("Remember this for the picnic. " + fact, fact), fact)
        self.assertEqual(observed("Recuerda que el taller es mañana.", "El taller es mañana."),
                         "El taller es mañana.")

    def test_no_self_echo_negation_guess_question_private_or_unsafe_source(self):
        fact = "The workshop is at Alder Hall."
        self.assertFalse(observed(fact, fact, "Aster"))
        for words in ("The workshop is not at Alder Hall.", "Was the workshop at Alder Hall",
                      "I think the workshop is at Alder Hall.", "The workshop is at Alder Hall, right",
                      "Confidential. Remember the workshop is at Alder Hall.",
                      "The workshop is at Alder Hall. My PIN is 1234.",
                      "Visit https://example.invalid. Remember the workshop is at Alder Hall.",
                      fact + " More details." * 14):
            with self.subTest(words=words):
                self.assertFalse(observed(words, fact))
        self.assertFalse(observed(fact, ""))
        self.assertFalse(observed(fact, "The workshop is in room 372."))


class LastHeard(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.first = "The picnic is at Juniper Meadows."
        self.second = "The picnic is at Cypress Grove."

    def test_return_to_original_decision_keeps_one_note_and_survives_restart(self):
        t = self.f.now
        with org_store.database(self.f.path, write=True) as db:
            key = memory.remember(db, t, self.first)
            memory.remember(db, t+6, self.second)
            self.assertEqual(memory.remember(db, t+12, self.first), key)
            self.assertEqual(memory.remember(db, t, self.first), key)
        self.f.restart()
        with org_store.database(self.f.path) as db:
            notes = org_knowledge.search(db, "picnic", sector="studio", member_id="coordinator")
            self.assertEqual([(n["body"], n["created_at"]) for n in notes],
                             [(self.first, t+12), (self.second, t+6)])
            self.assertFalse(org_knowledge.search(db, "picnic", sector="marketing", member_id="marketing"))

    def test_retired_and_owner_authored_notes_remain_untouched(self):
        t = self.f.now
        with org_store.database(self.f.path, write=True) as db:
            withdrawn = memory.remember(db, t, self.first)
            org_knowledge.withdraw(db, withdrawn, now=t+1)
            retired = memory.remember(db, t, self.second)
            org_knowledge.supersede(db, retired, title="New venue", body="Birch Hall.",
                                    source="Owner revision", now=t+1)
            third = "The picnic is in the garden."
            org_store.remember(db, t, "owner", "personal", {"sector":"studio", "id":"coordinator"},
                               "note", "Meeting takeaway", third, "Meet takeaway")
            for body in (self.first, self.second, third):
                memory.remember(db, t+10, body)
            rows = db.execute("""SELECT created_at FROM org_notes WHERE source='Meet takeaway'""")
            self.assertEqual([at for at, in rows], [t,t,t])
            visible = org_knowledge.search(db, "picnic", sector="studio", member_id="coordinator")
            self.assertEqual([item["body"] for item in visible], [third])
