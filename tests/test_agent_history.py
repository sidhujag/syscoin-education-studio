"""Private worker memory and signed Studio reads across independent worker restarts."""
import json
from unittest import TestCase

from studio import agent_history, model, org_knowledge
from tests.borrowed_fixture import setup_fixture
from tests import strict_schema
from tests.native_work_fixture import actual_functions
from tests import test_agent_mail_context as mail


def fields(**options):
    return {k:v for k,v in agent_history.selector(**options).items() if k != "action"}


class History(TestCase):
    def setUp(self):
        self.ctx = c = setup_fixture(self,mail.Context())
        self.f, self.p = c.f, c.p
        c.actor.remember("Compiler reflection Cedar stays on the operator.")

    def note(self):
        with self.p.db() as db:
            return org_knowledge.remember(db, now=self.p.now, sector="studio", kind="note",
                title="Compiler", body="Compiler build 613 passed.", source="https://example.org/build", shared=True)

    def direct(self):
        self.f.owner(body="The compiler build was held for review.")
        self.ctx.model.return_value = mail.decision("answer","I am checking the compiler.")
        self.assertEqual(self.ctx.wake(),"completed")

    def test_private_and_studio_results_only_join_on_the_requesting_worker(self):
        c = self.ctx
        self.note()
        self.direct()
        count = len(self.p.sent)
        local = c.actor.history("compiler")
        self.assertIn("Cedar",str(local["personal"]))
        self.assertEqual(len(self.p.sent),count)
        self.assertNotIn("studio",local)
        records = c.actor.history("compiler",transport=self.p.exchange)
        self.assertEqual(records["personal"],local["personal"])
        self.assertIn("613",str(records["studio"]["library"]["notes"]))
        self.assertNotIn("binding",records["studio"])
        self.assertEqual([v["sender"] for v in records["studio"]["items"]],[self.f.member,"owner"])
        self.assertNotIn("Cedar",str(self.p.sent))
        self.assertNotIn("Cedar",str(c.model.call_args_list))
        self.assertEqual(c.model.call_count,1)

    def test_recent_filter_and_earlier_page_do_not_query_the_library(self):
        c = self.ctx
        self.direct()
        recent = c.actor.history(transport=self.p.exchange,person="owner",limit=1)
        self.assertEqual(set(recent),{"studio"})
        page = recent["studio"]
        self.assertNotIn("library",page)
        self.assertGreater(page["before"],0)
        self.assertEqual(page["items"][0]["sender"],self.f.member)
        earlier = c.actor.history(transport=self.p.exchange,person="owner",
                                  direction="received",before=page["before"])
        self.assertEqual([m["sender"] for m in earlier["studio"]["items"]],["owner"])
        self.assertEqual(earlier["studio"]["before"],0)
        self.assertNotIn("intent",str(c.requests("history")))

    def test_owner_message_selects_history_then_cold_worker_answers_once(self):
        c = self.ctx
        self.direct()
        self.f.owner(body="What did you tell me last?")
        options = fields(person="owner",direction="sent",limit=5)
        c.model.side_effect = [mail.decision("history",options),
                               mail.decision("answer","I was checking the compiler.")]
        self.assertEqual(c.wake(cold=True),"ready")
        schema = actual_functions(c.model.call_args.kwargs)["read_studio_history"]
        strict_schema.check(schema)
        self.assertTrue(model._matches(dict(selector=options),schema))
        self.assertFalse(model._matches(dict(selector=dict(options,actor="coordinator")),schema))
        self.assertEqual(c.wake(cold=True),"completed")
        prompt = json.loads(c.model.call_args.args[1])
        self.assertEqual([m["text"] for m in prompt["page"]["items"]],["I am checking the compiler."])
        self.assertNotIn("Cedar",str(c.model.call_args_list))
        self.assertEqual(c.requests("deliver")[-1]["lookup"],dict(options,action="history"))
        self.assertEqual(c.wake(cold=True),"idle")
        self.assertEqual(c.model.call_count,3)

    def test_topic_lookup_supplies_current_shared_note_and_omits_current_question(self):
        c = self.ctx
        self.note()
        self.f.owner(body="Is the compiler ready?")
        c.model.side_effect = [mail.decision("history","compiler"),mail.decision("answer","Build 613 passed.")]
        self.assertEqual(c.wake(),"ready")
        self.assertEqual(c.wake(cold=True),"completed")
        page = json.loads(c.model.call_args.args[1])["page"]
        self.assertEqual(page["items"],[])
        self.assertIn("613",str(page["library"]["notes"]))
        self.assertNotIn("binding",page)
        self.assertNotIn("Cedar",str(c.model.call_args_list)+str(self.p.sent))
        self.assertEqual(c.wake(cold=True),"idle")
        self.assertEqual(len(c.requests("deliver")),1)
        self.assertEqual(c.model.call_count,2)

    def test_withdrawal_before_worker_restart_holds_answer_without_another_inference(self):
        c = self.ctx
        key = self.note()
        self.f.owner(body="What do you know about the compiler?")
        c.model.return_value = mail.decision("history","compiler")
        self.assertEqual(c.wake(),"ready")
        with self.p.db() as db:
            org_knowledge.withdraw(db, key, now=self.p.now)
        self.assertEqual(c.wake(cold=True),"held")
        self.assertEqual(c.model.call_count,1)
        self.assertFalse(c.requests("deliver"))

    def test_no_hidden_search_or_enlarged_scope(self):
        before = len(self.p.sent)
        for options in (dict(direction="theirs"),dict(limit=0),dict(before=-1),
                        dict(limit=True),dict(query="a"*201),dict(group="join1_never")):
            with self.assertRaises(ValueError):
                self.ctx.actor.history(transport=self.p.exchange,**options)
        with self.assertRaises(ValueError):
            self.ctx.actor.history(direction="sent")
        self.assertEqual(len(self.p.sent),before)

    def test_authored_technical_text_is_searchable_without_widening_library_scope(self):
        from studio import org_peer_dialogue
        c = self.ctx
        intended = ("Syscoin token metadata", "Syscoin tokens metadata", "Asset verification")
        hidden = ("API token metadata", "Asset verification code 456123", "My token metadata is private",
                  "Token metadata and my access token", "Asset verification 456123",
                  "Asset verification and token", "Never share the token metadata")
        for phrase in intended + hidden:
            text = phrase + " for the explorer."
            self.assertFalse(org_peer_dialogue._safe(text))
            self.f.owner(body=text)
            with self.p.db() as db:
                org_knowledge.remember(db, now=self.p.now, sector="studio", kind="note",
                    title="Explorer", body=text, source="Release notes", shared=True)
            page = c.actor.history("explorer",transport=self.p.exchange)["studio"]
            self.assertIn(text, [i["text"] for i in page["items"]], phrase)
            self.assertEqual(text in [i["body"] for i in page["library"]["notes"]],phrase in intended,phrase)

    def test_cold_worker_can_answer_from_an_ordinary_technical_reference(self):
        c = self.ctx
        with self.p.db() as db:
            org_knowledge.remember(db, now=self.p.now, sector="studio", kind="note", shared=True,
                title="Explorer", body="Syscoin token metadata passed asset verification.", source="Report")
        self.f.owner(body="Which explorer checks passed?")
        answer = "Asset verification passed for the Syscoin token metadata."
        c.model.side_effect = [mail.decision("history","explorer"), mail.decision("answer",answer)]
        self.assertEqual(c.wake(),"ready")
        self.assertEqual(c.wake(cold=True),"completed")
        self.assertIn("Syscoin token metadata",c.model.call_args.args[1])
        self.assertEqual(c.requests("deliver")[-1]["body"],answer)

    def test_short_technical_correction_cancels_a_pending_answer_before_inference(self):
        c = self.ctx
        original = self.f.owner(body="Use token metadata revision 117.")["event_id"]
        c.model.return_value = mail.decision("answer","I will check revision 117.")
        self.assertEqual(c.wake(),"completed")
        self.f.owner(body="Which revision are we using?")
        c.model.return_value = mail.decision("history",fields(person="owner",direction="received",
                                                               query="token metadata"))
        self.assertEqual(c.wake(cold=True),"ready")
        correction = self.f.owner(body="Use revision 118 instead.",reply_to=original,supersedes=original)["event_id"]
        c.model.return_value = mail.decision("answer","We are using revision 117.")
        self.assertEqual(c.wake(cold=True),"held")
        self.assertEqual(c.model.call_count,2)
        self.assertEqual(len(c.requests("deliver")),1)
        current = c.actor.history("token metadata",person="owner",transport=self.p.exchange)["studio"]
        # Original text remains auditable but cannot supply current evidence.
        [prior] = current["items"]
        self.assertEqual(prior["text"],"Use token metadata revision 117.")
        self.assertEqual(prior["superseded_by"],correction)
        replacement = c.actor.history("revision 118",person="owner",transport=self.p.exchange)["studio"]
        [fixed] = replacement["items"]
        self.assertEqual(fixed["text"],"Use revision 118 instead.")
        self.assertEqual(fixed["supersedes"],original)

    def test_sent_only_lookup_loses_the_earlier_answer_when_the_owner_corrects_its_source(self):
        c = self.ctx
        original = self.f.owner(body="Asset verification covers 12 fields.")["event_id"]
        c.model.return_value = mail.decision("answer","I checked 12 fields.")
        self.assertEqual(c.wake(),"completed")
        self.f.owner(body="What did you check?")
        c.model.return_value = mail.decision("history",fields(person="owner",direction="sent"))
        self.assertEqual(c.wake(cold=True),"ready")
        self.f.owner(body="Correction, asset verification covers 14 fields.",reply_to=original,supersedes=original)
        self.assertEqual(c.wake(cold=True),"held")
        self.assertEqual(c.model.call_count,2)
        self.assertEqual(len(c.requests("deliver")),1)
        page = c.actor.history(person="owner",direction="sent",transport=self.p.exchange)["studio"]
        [past] = page["items"]
        self.assertEqual(past["text"],"I checked 12 fields.")
        self.assertEqual(past["superseded_sources"],[original])
