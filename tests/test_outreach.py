from concurrent.futures import ThreadPoolExecutor
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from studio import attention, editorial, outreach, triage
from studio.swarm import StepError, Swarm

ROOT = Path(__file__).resolve().parents[1]
BODY = "Syscoin tests the parent header against its own target. How could you check whether Bitcoin accepted the parent?"
CHECK = {"decision": "pass", "supported_ids": ["E1"], "reason": "The cited passage supports this check."}


def draft(channel):
    return {"title": "" if channel == "x" else "Which target applies?", "body": BODY, "evidence_ids": ["E1"],
            "slides": [{"title": title, "body": detail, "evidence_ids": ["E1"]} for title, detail in (
                ("One header", "Imagine a pool working on a parent header."),
                ("Two tests", "Syscoin tests that header against its own target."),
                ("Check the claim", "Check Bitcoin’s active chain to verify Bitcoin inclusion.")
            )] if channel == "instagram" else []}


class OutreachTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "studio.sqlite"
        self.swarm = Swarm(self.path, ROOT / "sources")
        self.swarm.model_available = Mock(return_value=True)
        self.swarm.model_configured = Mock(return_value=True)
        self.swarm._request = Mock(side_effect=self.infer)
        editorial.init(self.path)
        outreach.init(self.path)
        self.source = self.swarm.catalog["auxpow-core"]
        self.source_ref = {k: self.source[k] for k in ("id", "title", "url", "status", "source_pin")}
        excerpt = self.source["excerpt"]
        start = excerpt.index("Core checks the proofs")
        self.answer = {
            "reviewed": True, "outcome": "supported", "answer": "Check the target for each network separately.",
            "steps": [{"kind": "fact", "text": "Syscoin checks its own target.", "evidence_ids": ["E1"]},
                      {"kind": "inference", "text": "Check Bitcoin inclusion separately.", "evidence_ids": ["E1"]}],
            "counterpoint": "A parent may satisfy both.", "limit": "Inclusion needs evidence.",
            "next_check": "Match the header to Bitcoin’s active chain.",
            "sources": [self.source_ref],
            "evidence": [{"id": "E1", "source_id": "auxpow-core", "quote": excerpt[start:start + 190],
                          "finding": "Excluded interpretation", "passage": "Unverified passage"}],
            "reviews": [{"note": "Excluded reviewer note"}],
        }
        self.run = self.seed()

    def seed(self, mode="openai", status="answered", result=None, topic="How do the two targets differ?",
             presentation="investigation", parent=None):
        key = uuid4().hex
        with self.swarm._connection(write=True) as db:
            db.execute("""INSERT INTO runs(id,topic,mode,status,research_count,catalog,models,result,created_at,
                          updated_at,model_provider,presentation_format,editorial_parent,persona)
                          VALUES(?,?,?,?,1,?,'{}',?,1,1,?,?,?,?)""",
                       (key, topic, mode, status, json.dumps({"auxpow-core": self.source}),
                        json.dumps(result or self.answer), self.swarm.model_provider, presentation, parent,
                        json.dumps({"name": "Excluded persona"})))
        return key

    def infer(self, name, model, context, schema, instructions, **kwargs):
        self.assertIn(name, ("outreach_draft", "outreach_check"))
        self.assertIn("untrusted", instructions)
        self.assertFalse(schema["additionalProperties"])
        self.assertLessEqual(kwargs["output_tokens"], 3600)
        self.assertLess(kwargs["timeout"], outreach.LEASE)
        if name == "outreach_check":
            return copy.deepcopy(CHECK), (110, 43)
        return draft(context["channel"]), (150, 67)

    def submit(self, *channels, run=None):
        return outreach.submit(self.swarm, {"run_id": run or self.run, "channels": list(channels or ("x",))})["id"]

    def current(self, run=None):
        return outreach.state(self.swarm, run or self.run)["campaigns"][0]

    def update(self, key, action, **fields):
        return outreach.update(self.swarm, {"id": key, "action": action, **fields})

    def settle(self):
        for _ in range(20):
            if not outreach.process_one(self.swarm):
                return
        self.fail("Unexpected repeated model calls.")

    def test_investigation_to_draft_uses_only_cited_passages(self):
        # Exercise the real planner, hand-off, source lookup, two reviews and
        # persisted answer. Only inference is replaced.
        def research(name, model, context, schema, instructions, **kwargs):
            if name == "coordinator":
                return {"mission": {"decision": "proceed", "reason": "Syscoin education."},
                        "objective": self.answer["answer"],
                        "lenses": [{"title": title, "question": title, "source_ids": ["auxpow-core"],
                                    "tool": "source_lookup", "model_tier": "worker", "model_reason": "One source."}
                                   for title in ("Which target applies?", "Can we establish inclusion?")]}, (2, 3)
            if name == "researcher":
                spans = context["evidence_spans"]
                key = next(k for k, v in spans.items() if "Core checks the proofs" in v)
                return {"finding": self.answer["answer"], "evidence_id": key, "caveat": self.answer["limit"],
                        "source_ids": ["auxpow-core"], "followup": None, "needs_private_review": False,
                        "owner_handoff": None}, (2, 3)
            if name == "analyst":
                return self.answer, (2, 3)
            if name == "reviewer":
                return {"verdict": "approve", "note": "Both networks are clearly distinguished."}, (2, 3)
            return self.infer(name, model, context, schema, instructions, **kwargs)

        self.swarm._request.side_effect = research
        ident = self.swarm.create_run("How does Syscoin AuxPoW check Bitcoin targets?", 2, "openai",
                                      presentation_format="investigation")
        for _ in range(12):
            if not self.swarm.tick():
                break
        with self.swarm._connection() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (ident,)).fetchone()
            self.assertEqual(row["status"], "answered", row["error"])
            self.assertEqual([item["id"] for item in json.loads(row["result"])["evidence"]], ["E1"])
            self.assertEqual(db.execute("SELECT count(*) FROM tasks WHERE run_id=? AND role='researcher' AND status='done'",
                                        (ident,)).fetchone()[0], 2)
        self.submit("instagram", run=ident)
        self.settle()
        current = self.current(ident)
        self.assertEqual(current["status"], "review")
        self.assertEqual([e["id"] for e in current["evidence"]], ["E1"])

    def test_all_channels_check_then_approve_with_no_external_submission(self):
        key = self.submit(*outreach.CHANNELS)
        self.assertEqual(key, self.submit(*reversed(outreach.CHANNELS)))
        state = outreach.state(self.swarm)
        self.assertEqual(len(state["channels"]), 8)
        self.assertEqual(state["campaigns"][0]["status"], "queued")
        with self.swarm._connection() as db:
            self.assertEqual(outreach.counts(db, set()), {"active": 1, "review": 0})
            self.assertEqual(outreach.counts(db, [self.run]), {"active": 0, "review": 0})
        original = self.source_ref["url"]
        self.swarm.catalog = {}
        models = self.swarm.models.copy()
        self.swarm.models["lead"] = "different-model"
        with patch("urllib.request.urlopen", side_effect=AssertionError("No external delivery")):
            self.settle()
            current = self.current()
            self.assertEqual(current["status"], "review")
            self.assertEqual(current["calls"], 16)
            self.assertEqual(current["input_tokens"], 8 * 260)
            self.assertEqual(current["output_tokens"], 8 * 110)
            self.assertEqual(len(current["pieces"]), 8)
            self.assertEqual(len(current["pieces"][1]["slides"]), 3)
            with self.swarm._connection() as db:
                self.assertEqual(outreach.counts(db, "[]"), {"active": 0, "review": 1})
            for p in current["pieces"]:
                self.assertEqual(p["status"], "review")
                self.assertEqual(p["review"], CHECK["reason"])
                self.assertIn(original, p["text"])
                self.assertIn(outreach.ATTRIBUTION, p["text"])
                self.update(key, "approve", channel=p["channel"], revision=1)
            self.assertEqual(self.current()["status"], "approved")
        self.assertEqual(self.swarm._request.call_count, 16)
        writer = self.swarm._request.call_args_list[0].args
        reviewer = self.swarm._request.call_args_list[8].args
        self.assertEqual((writer[1], reviewer[1]), (models["lead"], models["analyst"]))
        self.assertNotIn("material", reviewer[2])
        self.assertIn("Core checks the proofs", reviewer[2]["evidence"][0]["passage"])
        self.assertIn("source_pin", current["sources"][0])
        for call in self.swarm._request.call_args_list:
            self.assertNotIn("Excluded", str(call))
            self.assertNotIn("Unverified passage", str(call))

    def test_edit_resets_approval_and_requires_a_new_check_of_the_exact_revision(self):
        key = self.submit()
        self.settle()
        self.update(key, "approve", channel="x", revision=1)
        self.update(key, "edit", channel="x", revision=1, **{**draft("x"), "body": BODY + " Check the chain."})
        self.assertEqual(self.current()["pieces"][0]["status"], "checking")
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=2)
        self.settle()
        self.assertEqual(self.swarm._request.call_count, 3)
        self.assertIn("Check the chain.", self.swarm._request.call_args.args[2]["copy"]["body"])
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)
        self.update(key, "approve", channel="x", revision=2)
        self.assertEqual(self.current()["pieces"][0]["status"], "approved")

    def test_restart_resumes_the_next_channel_only_on_the_same_provider(self):
        key = self.submit("telegram", "media")
        self.assertTrue(outreach.process_one(self.swarm))
        self.assertEqual([p["channel"] for p in self.current()["pieces"]], ["telegram"])
        provider = self.swarm.model_provider
        self.swarm = Swarm(self.path, ROOT / "sources")
        outreach.init(self.path)
        self.swarm.model_configured = Mock(return_value=True)
        self.swarm.model_available = Mock(return_value=True)
        self.swarm._request = Mock(side_effect=self.infer)
        self.swarm.model_provider = "codex" if provider == "api" else "api"
        self.assertFalse(outreach.process_one(self.swarm))
        self.swarm._request.assert_not_called()
        self.swarm.model_provider = provider
        self.settle()
        self.assertEqual(self.swarm._request.call_count, 3)
        self.assertEqual(self.swarm._request.call_args_list[0].args[2]["channel"], "media")
        self.assertEqual(self.current()["id"], key)
        self.assertEqual(self.current()["status"], "review")
        for _ in range(35):
            self.seed()
        state = outreach.state(self.swarm)
        self.assertIn(self.run, [r["id"] for r in state["runs"]])
        self.assertEqual(len(state["runs"]), 30)

    def test_explicit_retry_cannot_skip_the_provider_wait(self):
        self.swarm.model_configured.return_value = False
        with self.assertRaises(ValueError):
            self.submit()
        self.swarm.model_configured.return_value = True
        key = self.submit()
        self.swarm._request.side_effect = StepError("Provider throttled", retryable=True, wait=60)
        self.settle()
        self.assertEqual(self.current()["status"], "failed")
        self.update(key, "retry")
        self.assertFalse(outreach.process_one(self.swarm))
        self.assertEqual(self.swarm._request.call_count, 1)
        self.assertIn("Waiting", self.current()["progress"])

    def test_actionable_and_explicit_sets_survive_the_archive_limit(self):
        approved = self.submit("telegram")
        review = self.submit("x")
        self.settle()
        self.update(approved, "approve", channel="telegram", revision=1)
        failed = self.submit("media")
        self.swarm._request.side_effect = StepError("Unavailable")
        self.settle()
        queued = self.submit("discord")
        for _ in range(22):
            self.update(self.submit("instagram"), "cancel")
        self.assertEqual(self.submit("x"), review)
        state = outreach.state(self.swarm, self.run)
        self.assertEqual(state["runs"][0]["outreach_status"], "review")
        found = {c["id"]: c["status"] for c in state["campaigns"]}
        self.assertEqual((found[review], found[failed], found[queued]), ("review", "failed", "queued"))
        self.assertNotIn(approved, found)
        selected = outreach.state(self.swarm, set_id=approved)
        self.assertIn(approved, {c["id"] for c in selected["campaigns"]})
        self.assertIn(self.run, {r["id"] for r in selected["runs"]})
        other = self.seed()
        self.assertFalse(outreach.state(self.swarm, other, approved)["campaigns"])
        self.update(review, "approve", channel="x", revision=1)
        self.assertEqual(outreach.state(self.swarm, self.run)["runs"][0]["outreach_status"], "active")
        self.update(queued, "cancel")
        self.assertEqual(outreach.state(self.swarm, self.run)["runs"][0]["outreach_status"], "failed")
        for _ in range(31):
            self.seed()
        self.assertIn(self.run, {r["id"] for r in outreach.state(self.swarm, other)["runs"]})
        triage.flag(self.path, "Hold", "Local report.", self.run)
        hidden = outreach.state(self.swarm, self.run, approved)
        self.assertTrue(all(c["status"] == "blocked" and not c["pieces"] for c in hidden["campaigns"]))
        self.assertFalse(hidden["runs"][0]["outreach_status"])

    def test_manager_eligibility_has_no_inference_or_provider_checks(self):
        self.assertTrue(outreach.eligible(self.path, self.run))
        self.assertFalse(outreach.eligible(self.path, self.seed(mode="demo")))
        self.assertFalse(outreach.eligible(self.path, self.seed(status="unresolved")))
        self.assertFalse(outreach.eligible(self.path, self.seed(result={**self.answer, "sources": []})))
        triage.flag(self.path, "Hold", "Local report.", self.run)
        self.assertFalse(outreach.eligible(self.path, self.run))
        self.swarm.model_available.assert_not_called()
        self.swarm.model_configured.assert_not_called()
        self.swarm._request.assert_not_called()

    def test_concurrent_retries_edits_and_new_jobs_share_slots_by_provider(self):
        review = self.submit()
        self.settle()
        self.swarm._request.side_effect = StepError("Unavailable")
        failed = []
        for _ in range(7):
            failed.append(self.submit(run=self.seed()))
            self.settle()

        def retry(key):
            try:
                self.update(key, "retry")
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(7) as pool:
            self.assertEqual(sum(pool.map(retry, failed)), 4)
        with self.assertRaisesRegex(ValueError, "Four campaigns"):
            self.update(review, "edit", channel="x", revision=1, **draft("x"))
        self.assertEqual(self.current()["pieces"][0]["revision"], 1)
        other = self.seed()
        with self.assertRaisesRegex(ValueError, "Four campaigns"):
            self.submit(run=other)
        self.swarm.model_provider = "codex" if self.swarm.model_provider == "api" else "api"
        self.swarm._request.side_effect = self.infer
        self.assertFalse(outreach.process_one(self.swarm))
        self.submit(run=other)
        self.settle()
        self.assertEqual(self.current(other)["status"], "review")

    def test_failed_channel_does_not_strand_approved_or_checked_siblings(self):
        key = self.submit("x", "discord", "reddit")
        self.settle()
        self.update(key, "approve", channel="x", revision=1)
        self.update(key, "edit", channel="reddit", revision=1, **draft("reddit"))
        self.swarm._request.side_effect = StepError("Interrupted")
        self.settle()
        self.update(key, "approve", channel="discord", revision=1)
        failed = self.current()
        self.assertEqual(failed["status"], "failed")
        self.assertIn("Reddit check", failed["error"])
        self.assertTrue(failed["can_retry"])
        self.assertEqual([p["status"] for p in failed["pieces"]], ["approved", "approved", "checking"])
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="reddit", revision=2)
        self.swarm._request.side_effect = self.infer
        self.update(key, "retry")
        self.settle()
        self.assertEqual([p["status"] for p in self.current()["pieces"]], ["approved", "approved", "review"])
        self.update(key, "approve", channel="reddit", revision=2)
        self.assertEqual(self.current()["status"], "approved")

    def test_failing_or_partial_editor_check_needs_revision(self):
        key = self.submit()
        self.assertTrue(outreach.process_one(self.swarm))
        self.swarm._request.side_effect = [({**CHECK, "supported_ids": []}, (1, 2))]
        self.settle()
        self.assertEqual(self.current()["pieces"][0]["status"], "revise")
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)
        self.update(key, "edit", channel="x", revision=1, **draft("x"))
        self.swarm._request.side_effect = [({**CHECK, "decision": "revise"}, (1, 2))]
        self.settle()
        self.assertEqual(self.current()["pieces"][0]["status"], "revise")

    def test_ineligible_runs_changed_catalog_and_conflicting_sources(self):
        for ident in (self.seed(mode="demo"), self.seed(status="unresolved"), self.seed(status="running"),
                      self.seed(status="done"), self.seed(presentation=None),
                      self.seed(result={**self.answer, "reviewed": False}),
                      self.seed(result={**self.answer, "outcome": "open"}),
                      self.seed(result={**self.answer, "sources": [{**self.source_ref, "url": "https://example.com"}]}),
                      self.seed(result={**self.answer, "evidence": [{**self.answer["evidence"][0], "quote": "Invented quote"}]})):
            with self.assertRaises(ValueError):
                self.submit(run=ident)
            self.assertFalse(outreach.state(self.swarm, ident)["runs"][0]["eligible"])
        other = self.seed(topic="Syscoin " * 100)
        self.assertTrue(self.submit(run=other))
        self.submit()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET catalog='{}' WHERE id=?", (self.run,))
        self.assertEqual(self.current()["status"], "blocked")
        self.settle()
        self.assertEqual(self.swarm._request.call_count, 2)  # only the other run
        self.assertNotIn("Core checks", json.dumps(self.current()))

    def test_episode_needs_exact_board_release_and_respects_parent_hold(self):
        result = {"slides": [{"headline": "Work targets", "explanation": BODY, "source_ids": ["auxpow-core"]}],
                  "sources": [self.source_ref]}
        episode = self.seed(status="done", presentation=None, result=result, parent=self.run)
        with self.assertRaises(ValueError):
            self.submit(run=episode)
        with self.swarm._connection(write=True) as db:
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,
                created_at,status,decision) VALUES(?,?,'openai','delivery',?,1,1,'complete','release')""",
                (episode, editorial.version_of(result), json.dumps(result)))
        self.submit(run=episode)
        self.settle()
        for receipt in self.current(episode)["evidence"]:
            self.assertIn(receipt["quote"], self.source["excerpt"])
        triage.flag(self.path, "Hold the original", "Private evidence must stay out.", self.run)
        self.assertEqual(self.current(episode)["status"], "blocked")
        with self.assertRaises(ValueError):
            self.submit(run=episode)

    def test_owner_attention_and_private_holds_block_pending_and_completed_material(self):
        self.submit()
        attention.enqueue(self.path, event_key="special", title="Owner needed", body="Confidential owner text.",
                          category="release_authority", run_id=self.run, mode="openai", require_owner=True)
        self.settle()
        self.swarm._request.assert_not_called()
        self.assertEqual(self.current()["status"], "blocked")
        with self.assertRaises(ValueError):
            self.submit()
        self.assertNotIn("Confidential", json.dumps(outreach.state(self.swarm)))
        other = self.seed()
        key = self.submit(run=other)
        self.settle()
        triage.flag(self.path, "Local only", "Private text.", other)
        self.assertEqual(self.current(other)["pieces"], [])
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)

    def test_one_known_length_error_allows_one_rewrite_then_independent_review(self):
        self.swarm._request.side_effect = [
            ({**draft("x"), "body": "x" * 242}, (11, 9)), (draft("x"), (11, 8)), (CHECK, (8, 7))]
        self.submit("x")
        self.settle()
        current = self.current()
        self.assertEqual((current["status"], current["calls"]), ("review", 3))
        self.assertEqual((current["input_tokens"], current["output_tokens"]), (30, 24))
        self.assertEqual(current["pieces"][0]["body"], BODY)
        self.assertIn("too long", self.swarm._request.call_args_list[1].args[4])

    def test_writer_gets_one_fix_then_a_new_blind_check_and_exact_receipt(self):
        rejected = {"decision": "revise", "supported_ids": [], "reason": "State which target is being tested."}
        correction = {**draft("x"), "body": "Syscoin checks whether the parent hash meets the Syscoin target."}
        self.swarm._request.side_effect = [
            (draft("x"), (11, 9)), (rejected, (8, 7)), (correction, (4, 9)), (CHECK, (8, 7))]
        key = self.submit()
        self.settle()
        self.assertEqual([a.args[0] for a in self.swarm._request.call_args_list],
                         ["outreach_draft", "outreach_check", "outreach_draft", "outreach_check"])
        rewrite, check = (a.args[2] for a in self.swarm._request.call_args_list[2:])
        self.assertEqual(rewrite["first_draft"], draft("x"))
        self.assertEqual(rewrite["editor_note"], rejected["reason"])
        self.assertEqual(check["copy"], correction)
        self.assertNotIn("editor_note", check)
        self.assertNotIn("first_draft", check)
        current = self.current()
        self.assertEqual((current["calls"], current["input_tokens"], current["output_tokens"]), (4, 31, 32))
        self.assertEqual(current["pieces"][0]["status"], "review")
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=1)
        self.update(key, "approve", channel="x", revision=2)
        self.assertEqual(self.current()["status"], "approved")

    def test_unchanged_copy_does_not_shop_for_another_verdict(self):
        rejected = {**CHECK, "decision": "revise", "reason": "Use an example that matches E1."}
        self.swarm._request.side_effect = [
            (draft("x"), (10, 1)), (rejected, (1, 2)), (draft("x"), (4, 5))]
        key = self.submit()
        self.settle()
        piece = self.current()["pieces"][0]
        self.assertEqual((piece["status"], piece["review"]), ("revise", rejected["reason"]))
        self.update(key, "edit", channel="x", revision=1, **draft("x"))
        self.swarm._request.side_effect = [(rejected, (5, 3))]
        self.settle()
        self.assertEqual(self.current()["calls"], 4)
        self.assertEqual(self.current()["pieces"][0]["status"], "revise")

    def test_other_checks_finish_before_bounded_rewrite(self):
        rejected = {**CHECK, "decision": "revise", "reason": "Check the chain independently."}
        self.swarm._request.side_effect = [
            (draft("x"), (1, 1)), (draft("telegram"), (2, 2)), (rejected, (3, 3)), (CHECK, (4, 4)),
            ({**draft("x"), "body": "A revised statement about Bitcoin."}, (5, 5)), (rejected, (6, 6))]
        key = self.submit("x", "telegram")
        for _ in range(4):
            self.assertTrue(outreach.process_one(self.swarm))
        self.assertIn("Revising X", self.current()["progress"])
        self.assertEqual(self.current()["pieces"][1]["status"], "review")
        self.settle()
        self.assertEqual(self.current()["calls"], 6)
        self.assertEqual(self.current()["pieces"][0]["status"], "revise")
        self.update(key, "approve", channel="telegram", revision=1)
        with self.assertRaises(ValueError):
            self.update(key, "approve", channel="x", revision=2)

    def test_rewrite_compares_citations_by_content_not_order_or_researcher(self):
        quote = {"source_id": "core", "quote": "The original evidence."}
        packet = {"evidence": [{"id": "E1", **quote}, {"id": "E2", **quote},
                               {"id": "E3", **quote, "quote": "A different passage."}]}
        before = {**draft("telegram"), "evidence_ids": ["E1", "E3"]}
        self.assertTrue(outreach._same_copy(before, {**before, "evidence_ids": ["E3", "E2"]}, packet))
        self.assertFalse(outreach._same_copy(before, {**before, "evidence_ids": ["E3"]}, packet))

    def test_editor_cannot_discard_approval_on_a_different_provider(self):
        key = self.submit()
        self.settle()
        self.update(key, "approve", channel="x", revision=1)
        self.swarm.model_provider = "api" if self.swarm.model_provider == "codex" else "codex"
        with self.assertRaisesRegex(ValueError, "provider"):
            self.update(key, "edit", channel="x", revision=1, **draft("x"))
        self.assertEqual(self.current()["pieces"][0]["status"], "approved")

    def test_manual_edits_start_with_a_fresh_recheck_budget(self):
        key = self.submit()
        self.settle()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE outreach_campaigns SET retries=? WHERE id=?", (outreach.MAX_RETRIES, key))
        self.update(key, "edit", channel="x", revision=1, **draft("x"))
        self.swarm._request.side_effect = StepError("Interrupted")
        self.settle()
        self.assertTrue(self.current()["can_retry"])

    def test_cancelling_or_expiring_a_prepared_job_does_not_use_a_model_call(self):
        prepare = outreach._assignment
        for channel, stop in (("x", True), ("telegram", False)):
            key = self.submit(channel)
            def interrupt(*args):
                job = prepare(*args)
                if stop:
                    self.update(key, "cancel")
                else:
                    with self.swarm._connection(write=True) as db:
                        db.execute("UPDATE outreach_campaigns SET deadline=1 WHERE id=?", (key,))
                return job
            with patch.object(outreach, "_assignment", side_effect=interrupt):
                self.assertTrue(outreach.process_one(self.swarm))
            self.assertEqual(self.current()["calls"], 0)
            self.assertEqual(self.current()["status"], "cancelled" if stop else "failed")
            self.swarm._request.assert_not_called()

    def test_expired_worker_can_settle_usage_once_even_after_manual_retry(self):
        key = self.submit()
        reported = []
        def late(*args, **kwargs):
            with self.swarm._connection(write=True) as db:
                reported.append(db.execute("SELECT token FROM outreach_pending_usage").fetchone()[0])
                db.execute("UPDATE outreach_campaigns SET deadline=1 WHERE id=?", (key,))
            self.assertTrue(outreach.process_one(self.swarm))
            self.update(key, "retry")
            return draft("x"), (50, 20)
        self.swarm._request.side_effect = late
        self.assertTrue(outreach.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            outreach._settle_usage(db, key, reported[0], (50, 20), False)
            self.assertEqual(db.execute("SELECT count(*) FROM outreach_pending_usage").fetchone()[0], 0)
        current = self.current()
        self.assertEqual((current["status"], current["pieces"]), ("queued", []))
        self.assertEqual((current["calls"],current["input_tokens"],current["output_tokens"]), (1, 50, 20))

    def test_hold_and_cancel_during_call_suppress_late_output(self):
        key = self.submit()

        def cancel(*args, **kwargs):
            self.assertFalse(outreach.process_one(self.swarm))
            self.update(key, "cancel")
            return draft("x"), (10, 3)

        self.swarm._request.side_effect = cancel
        self.settle()
        self.assertEqual(self.current()["status"], "cancelled")
        self.assertEqual(self.current()["pieces"], [])
        self.assertNotEqual(key, self.submit())

        def hold(*args, **kwargs):
            triage.flag(self.path, "Hold the draft", "Private report.", self.run)
            return draft("x"), (10, 4)

        self.swarm._request.side_effect = hold
        self.settle()
        self.assertEqual(self.current()["status"], "blocked")
        with self.swarm._connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT pieces FROM outreach_campaigns")], ["[]", "[]"])

    def test_capacity_lease_recovery_and_manual_retry(self):
        key = self.submit()
        self.swarm.model_available.return_value = False
        self.assertFalse(outreach.process_one(self.swarm))
        self.swarm._request.assert_not_called()
        self.swarm.model_available.return_value = True
        self.swarm._request.side_effect = StepError("Sensitive provider payload", retryable=True, unspent=True, wait=90)
        self.assertTrue(outreach.process_one(self.swarm))
        self.assertFalse(outreach.process_one(self.swarm))
        self.assertEqual(self.current()["calls"], 0)
        self.assertNotIn("Sensitive", json.dumps(self.current()))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE outreach_campaigns SET available_at=0")
        self.swarm._request.side_effect = StepError("Sensitive provider payload", retryable=True, usage=(5, 3))
        self.settle()
        self.assertEqual(self.current()["status"], "failed")
        self.assertEqual(self.current()["input_tokens"], 5)
        self.assertNotIn("Sensitive", json.dumps(self.current()))
        self.update(key, "retry")
        self.assertTrue(outreach._reserve(self.swarm))
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE outreach_campaigns SET deadline=1")
        self.settle()
        self.assertEqual(self.swarm._request.call_count, 2)
        self.assertEqual(self.current()["status"], "failed")
        self.update(key, "retry")
        self.swarm._request.side_effect = self.infer
        self.settle()
        self.assertEqual(self.current()["status"], "review")

    def test_local_only_request_and_output_validation(self):
        for channels in ([], ["instagram", "instagram"], ["post"], [[]], "x"):
            with self.assertRaises(ValueError):
                outreach.submit(self.swarm, {"run_id": self.run, "channels": channels})
        with self.assertRaises(ValueError):
            outreach.submit(self.swarm, {"run_id": self.run, "channels": ["x"], "recipient": "anyone"})
        key = self.submit("instagram")
        self.settle()
        raw = draft("instagram")
        for change in ({"evidence_ids": ["invented"]}, {"evidence_ids": []}, {"evidence_ids": ["E1", "E1"]},
                       {"slides": []}, {"slides": raw["slides"] * 2}, {"slides": [{**s, "body": "x" * 171} for s in raw["slides"]]},
                       {"slides": [{**s, "evidence_ids": ["E3"]} for s in raw["slides"]]},
                       {"body": "Go see https://example.com"}, {"body": "Please contact @example"},
                       {"body": "The feature is live on mainnet."}, {"body": "This is a paid promotion."},
                       {"body": "My API key is sk-" + "x" * 30}, {"body": "Open /Users/person/file"},
                       {"body": "b" * 1401}, {"text": "No attribution"}, {"approved": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.update(key, "edit", channel="instagram", revision=1, **{**raw, **change})
        with self.assertRaises(ValueError):
            self.update(key, "publish")
        self.assertEqual(self.current()["pieces"][0]["revision"], 1)
        self.swarm._request.side_effect = [({**draft("x"), "body": "🌕" * 200}, (8, 5))] * 2
        self.submit("x")
        self.settle()
        self.assertEqual(self.current()["status"], "failed")
        self.assertEqual(self.current()["pieces"], [])


if __name__ == "__main__":
    unittest.main()
