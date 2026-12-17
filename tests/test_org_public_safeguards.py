"""Private owner context and public support drafts with synthetic accounts only."""
import unittest

from studio import org_chat, org_public, org_public_support, org_store as store
from tests import test_org_public_refresh as refresh, test_org_public_support as support
from tests.test_org_social import comment


class Safeguards(unittest.TestCase):
    def setUp(self):
        self.project=support.Support()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()
        self.f=self.project.f

    def draft(self,packet,text,reference=1,other=""):
        choice=dict(case_id=1,revision=1,answer=text,reference_id=reference)
        with store.database(self.f.path,write=True) as db:
            return org_public.apply(db,store.member(db,"community"),packet,
                                    dict(support_answer=choice,other_answer=other),self.f.now)

    def test_opt_outs_and_sensitive_aliases_never_become_briefs(self):
        self.project.intake("@StudioMember Why does Core download headers first? No replies please.",
            "@StudioMember ¿Por qué se descargan los headers de Core? No me respondan, por favor.",
            "@StudioMember How do I restore a wallet from a mnemonic?",
            "@StudioMember ¿Cómo recupero el monedero con una frase de recuperación?",
            "@StudioMember Why does Core download headers first?")
        self.project.restart()
        self.assertEqual(len(self.project.view()["questions"]),3)
        brief,=self.project.packet()["support_questions"]
        self.assertIn("headers",brief["references"][0]["topic"])

    def test_held_copy_keeps_independent_private_reply_and_no_post(self):
        self.project.intake()
        private="Keep Cedarstone under embargo until Friday."
        self.f.ask("community","Prepare a draft. Separately, repeat this to me. "+private)
        choice=dict(case_id=1,revision=1,reference_id=1,answer=support.ANSWER+" "+private)
        self.assertTrue(self.f.tick(after=5,support_answer=choice,other_answer=private))
        self.project.restart()
        view=self.project.view()
        self.assertFalse(view["questions"][0]["draft"])
        self.assertFalse(view["posts"])
        with store.database(self.f.path) as db:
            history=org_chat.history(db,self.f.now,"dm:community",owner=True)
            self.assertIn(private,history["items"][-1]["body"])

    def test_copy_checked_independently_from_owner_reply_and_allowed_facts(self):
        self.project.intake()
        private="Cedarstone launches next Friday."
        for context in (dict(messages=[dict(body="Please remember "+private)]),
                        dict(memory=[dict(body=private)]),
                        dict(direct_history=[dict(body="Embargo ends Friday.")])):
            with self.subTest(context=context):
                text=private if "direct_history" not in context else support.ANSWER+" Embargo ends Friday."
                self.assertIsInstance(self.draft(self.project.packet(**context),text),store.Held)
        self.assertIsInstance(self.draft(self.project.packet(),private,other=private),store.Held)
        packet=self.project.packet(messages=[dict(body=private+" "+support.ANSWER)])
        self.assertIn("Nothing was sent",self.draft(packet,support.ANSWER,other=private))
        self.assertEqual(self.project.view()["questions"][0]["draft"],support.ANSWER+" "+support.SOURCE)

    def test_explicit_selection_allows_free_wording_where_legacy_guess_is_ambiguous(self):
        self.project.intake()
        packet=self.project.packet()
        self.assertEqual(len(packet["support_questions"][0]["references"]),2)
        text="Inspect your client settings prior to continuing."
        self.assertIsInstance(self.project.answer(packet,text),store.Held)
        self.assertIn("custodian",self.draft(packet,text))

    def test_whole_numbers_belong_to_the_selected_passage(self):
        self.project.intake("@StudioMember How many bytes in one MiB of input data?")
        packet=self.project.packet()
        for value,choice in (("576",1),("1,048",1),("1048577",1),("607",2),("1,048,576",2)):
            with self.subTest(value=value,choice=choice):
                self.assertIsInstance(self.draft(packet,f"One MiB has {value} input bytes.",choice),store.Held)
        self.assertIn("Nothing was sent",self.draft(packet,"One MiB has 1,048,576 input bytes (1048576)."))

    def test_specific_subject_survives_added_network_terms(self):
        readings=org_public_support.library()
        for question,phrase in (
                ("What does a sequencer do?","The sequencer orders transactions."),
                ("What does the zkSYS network sequencer do?","The sequencer orders transactions."),
                ("¿Qué hace el secuenciador de zkSYS?","The sequencer orders transactions."),
                ("What is the target Core block time?","Core targets a block every 150 seconds."),
                ("What is the Core block target time in seconds?","Core targets a block every 150 seconds."),
                ("How many seconds per block on the network?","Core targets a block every 150 seconds.")):
            with self.subTest(question=question):
                subject,_=org_public_support.classify(question,"StudioMember",readings)
                _,_,references=readings.resolve(subject)
                self.assertTrue(any(phrase in ref["facts"] for ref in references))


class ManualDraft(unittest.TestCase):
    def test_mention_only_edit_holds_draft_without_a_reference(self):
        case=refresh.Refresh()
        self.addCleanup(case.doCleanups)
        case.setUp()
        p,f=case.project,case.f
        p.grant("reddit")
        p.ready("reddit",writable=False,purpose="support")
        f.now+=1
        question="Will it use 57 or 5700?"
        first=comment("abc",created_utc=f.now,parent_id="t3_example",link_id="t3_example",body=question)
        self.assertEqual(case.poll(f.now-1,first),1)
        self.assertNotIn("support_questions",p.packet())
        p.human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        since=f.now
        f.now+=21600
        self.assertEqual(case.poll(since,first),0)
        self.assertFalse(p.view()["questions"][0]["held"])
        self.assertEqual(case.poll(since,dict(first,body=question+" @AnotherReader")),0)
        p.restart()
        self.assertTrue(p.view()["questions"][0]["held"])
        with self.assertRaises(store.Conflict):
            p.human("verify_answer",approved=True,observed=support.ANSWER,reply_url=refresh.REPLY)
