"""Synthetic public questions, local references and draft-only receipts."""
from unittest import TestCase

from studio import org_public_support as support, org_store as store
from tests import test_org_public_safeguards as checks
from tests.test_org_public_references import TIMING


QUESTION="¿Qué hace el secuenciador de zkSYS?"


class SupportLanguage(TestCase):
    def setUp(self):
        self.case=checks.Safeguards()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.project=self.case.project

    def select(self,question,needle):
        self.project.intake(question if question.startswith("@") else "@StudioMember "+question)
        packet=self.project.packet()
        brief,=packet["support_questions"]
        ref=next(r for r in brief["references"] if needle in r["facts"])
        return packet,ref["reference_id"]

    def test_fractional_intervals_cannot_quote_the_whole_number(self):
        packet,ref=self.select(TIMING,"150 seconds")
        for value in (".150","-.150","−.150","± .150",",150","−,150","．１５０","0,150","150e-3"):
            with self.subTest(value=value):
                text=f"Core targets a block every {value} seconds."
                self.assertIsInstance(self.case.draft(packet,text,ref),store.Held)
        self.project.restart()
        self.assertFalse(self.project.view()["questions"][0]["draft"])
        self.assertIn("Nothing was sent",self.case.draft(packet,"Core targets a 150-second interval.",ref))

    def test_decimal_comma_preserves_all_digits(self):
        packet,ref=self.select("¿Cuánto SYS? How much does NEVM credit the block beneficiary per eligible block?",
                               "10.55 SYS")
        def draft(value):
            return self.case.draft(packet,f"NEVM abona {value} SYS al beneficiario de cada bloque elegible.",ref)
        for wrong in (",1055","−10,55","10,55000000000000001","1055"):
            self.assertIsInstance(draft(wrong),store.Held)
        self.assertIn("Nothing was sent",draft("10,55"))
        self.assertEqual(support._numbers("19,986 segundos","es"),{"19.986"})
        self.assertEqual(support._numbers("2,000 headers"),{"2000"})

    def test_algorithm_name_retains_the_unsigned_value(self):
        self.assertEqual(support._numbers("Keccak-256"),{"256"})
        packet,ref=self.select("¿La red acepta Keccak-256 en los blobs de datos?","Keccak-256")
        self.assertIn("Nothing was sent",self.case.draft(packet,"Se aplica Keccak-256 a la lista de resúmenes.",ref))

    def test_spanish_requests_for_no_reply_never_create_a_case(self):
        endings=("Por favor no responder.","No quiero respuestas.","NO  CONTESTAR, por favor.",
                 "¡No responder!","(No responder.)","«No contestar»","[No responder]",
                 "— No responder.","“No responder”","¡  No volver a escribirnos!",
                 "No deseamos recibir más respuestas.","No quiero que me respondan.",
                 "Ya no quiero seguir recibiendo mensajes.")
        self.project.intake(*("@StudioMember "+QUESTION+" "+suffix for suffix in endings))
        self.project.restart()
        self.assertFalse(self.project.view()["questions"])
        self.assertNotIn("support_questions",self.project.packet())

    def test_question_about_failure_to_respond_still_gets_a_draft(self):
        packet,ref=self.select(QUESTION+" ¿Por qué puede no responder?","The sequencer orders transactions.")
        text="El secuenciador ordena las transacciones del lote."
        self.assertIn("Nothing was sent",self.case.draft(packet,text,ref))
        self.assertIsNotNone(support.classify("¿Por qué no responde el nodo?","StudioMember"))
