import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from studio import attention, manager, manager_dispatch, operations, outreach, preview_review, triage
from studio.__main__ import Studio
from tests.test_outreach import draft


QUESTION = "Does a Syscoin merge-mining proof establish Bitcoin chain inclusion?"
ANSWER = {
    "reviewed": True,
    "answer": "The work check alone does not establish inclusion.",
    "limit": "This is a statement about the proof on its own.",
    "next_check": "Compare the parent hash against a Bitcoin chain record.",
    "counterpoint": "A matching block may also be on the Bitcoin chain.",
    "steps": [{"text": "The verifier checks the hash against a target.", "kind": "fact", "evidence_ids": ["E1"]}],
    "evidence": [{"id": "E1", "source_id": "auxpow-core", "quote": "raw fixture passage"},
                 {"id": "E2", "source_id": "uncited", "quote": "unrelated passage"}],
    "sources": [{"id": "auxpow-core", "title": "AuxPoW implementation", "url": "https://example.org/fixture"},
                {"id": "uncited", "title": "Unused source"}],
}


class ManagerInvestigationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "OPENAI_API_KEY":"test-placeholder"})
        env.start()
        self.addCleanup(env.stop)
        self.swarm = Studio(Path(folder.name), 1).swarm
        self.path = self.swarm.db_path
        no_model = patch.object(self.swarm, "_request", side_effect=AssertionError("Local manager routing spent a model call"))
        no_model.start()
        self.addCleanup(no_model.stop)

    def ask(self, text, key, **kwargs):
        return manager.respond(self.swarm, text, "investigation-chat-" + key, **kwargs)

    def launch(self, key="start"):
        initial = self.ask("Investigate " + QUESTION, key)
        self.assertTrue(manager.process_one(self.swarm))
        receipt = manager.request_status(self.path, "commission", initial["request_id"])["result"]
        self.assertIsNotNone(receipt["run_id"])
        return receipt

    def settle(self, ident, status, result=ANSWER):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status=?,result=?,updated_at=? WHERE id=?",
                       (status, json.dumps(result), time.time(), ident))

    def answered(self):
        ident = self.swarm.create_run(QUESTION,2,"openai",presentation_format="investigation")
        source = self.swarm.catalog["auxpow-core"]
        self.settle(ident,"answered",{**ANSWER,"sources":[{key:source[key] for key in ("id","url","title","status")}],
                    "evidence":[{"id":"E1","source_id":"auxpow-core","quote":source["excerpt"].strip()[:150]}]})
        self.assertTrue(outreach.eligible(self.path,ident))
        return ident

    def draft_sets(self):
        with self.swarm._connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM outreach_campaigns ORDER BY rowid")]

    def test_local_outreach_uses_the_confirmed_result_and_replays_one_exact_set(self):
        first,other = self.answered(),self.answered()
        self.ask(f"What happened to {first}?","first-answer")
        text = "Draft this for X and Instagram"
        result = self.ask(text,"draft")
        self.assertEqual(result,self.ask(text,"draft"))
        self.assertFalse(result["commissions"])
        self.assertIn("queued",result["reply"]["text"])
        self.assertIn("Nothing was sent",result["reply"]["text"])
        row, = self.draft_sets()
        self.assertEqual((row["run_id"],json.loads(row["channels"]),row["calls"]),(first,["x","instagram"],0))
        self.assertNotIn(text,row["packet"])
        link, = result["reply"]["links"]
        self.assertEqual((link["kind"],link["id"],link["run_id"],link["set_id"]),("outreach",first,first,row["id"]))
        for index,prompt in enumerate(("Is my draft for X ready?","Where we at?",f"Show me the draft set {row['id']}")):
            status = self.ask(prompt,f"set-status-{index}")["reply"]
            self.assertIn("queued",status["text"])
            self.assertEqual(status["links"],[{**link,"channel":"x"} if index<2 else link])
            self.assertEqual(self.draft_sets(),[row])
        reordered = self.ask(f"Please draft {first} for Instagram, X.","reorder")
        self.assertEqual(reordered["reply"]["links"],[link])
        self.ask(f"Draft {other} for Discord and Telegram","other-set")
        self.ask(f"Draft {first} for Reddit","other-channels")
        self.assertEqual(len(self.draft_sets()),3)
        self.assertEqual(manager.request_status(self.path,"message",result["request_id"])["result"],result)
        triage.flag(self.path,"Hold source","Do not share the previous version.",first)
        self.assertNotIn(link["set_id"],json.dumps(self.ask(text,"draft")))

    def test_legacy_bridge_answer_remains_historical_on_followup_without_model_or_outreach_reuse(self):
        ident = self.launch()["run_id"]
        old = {**ANSWER, "answer": "At the old deployment USDC was paused.", "limit": "Outdated limit",
               "sources": [{"id": "observation-bridge-reverse", "title": "Tanenbaum to Sepolia pause flags"}]}
        self.settle(ident, "answered", old)
        for i, text in enumerate(("What did you find?", "Explain that more simply.", "Show me the evidence",
                                  f"Show me {ident}")):
            reply = self.ask(text, f"archived-{i}")["reply"]
            self.assertIn("older bridge controls", reply["text"])
            self.assertNotIn(old["answer"], reply["text"])
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_turns SET reply=? WHERE request_id=?",
                       (old["answer"], "investigation-chat-archived-3"))
            run = db.execute("SELECT * FROM runs WHERE id=?", (ident,)).fetchone()
            self.assertEqual(manager.investigation.prior_work(db, self.path, run), [])
        self.assertNotIn(old["answer"], json.dumps(manager._owner_history(self.path)))
        saved = next(r for r in self.swarm.snapshot()["runs"] if r["id"] == ident)
        self.assertEqual(saved["result"], old)
        self.assertIn("older bridge controls", saved["archive_notice"])
        self.assertFalse(outreach.eligible(self.path, ident))
        with self.assertRaisesRegex(ValueError, "older bridge controls"):
            outreach.submit(self.swarm, {"run_id": ident, "channels": ["x"]})
        self.assertFalse(self.draft_sets())

    def test_no_implicit_draft_for_stale_competing_unconfirmed_or_held_results(self):
        first,other = self.answered(),self.answered()
        def request(key):
            result = self.ask("Draft this for X and Instagram",key)
            self.assertFalse(result["commissions"])
            self.assertFalse(self.draft_sets())
        request("no-prior")
        self.ask(f"Show me {first}","confirm")
        self.ask("Thanks","interruption")
        request("unrelated")
        self.ask(f"Check status of {first} and {other}","conflict")
        request("ambiguous")
        for i,prompt in enumerate((f"Show me {first} and {other}",f"Is {first} better than {other}?",
                                   f"Draft {first} and {other} for X and Instagram")):
            ambiguous = self.ask(prompt,f"two-ids-{i}")
            self.assertFalse(ambiguous["reply"]["links"])
            self.assertFalse(ambiguous["commissions"])
            request(f"two-implicit-{i}")
        self.ask(f"Show me {first}","confirmed")
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET updated_at=? WHERE id=?",(time.time(),first))
        request("changed")
        self.ask(f"Show me {other}","picked")
        attention.enqueue(self.path,event_key="release-review",title="Review",body="Wait for owner review.",
                          category="release_authority",run_id=other,mode="openai",require_owner=True)
        request("held-approval")
        triage.flag(self.path,"Hold result","A private report applies to this source.",first)
        self.ask(f"Draft {first} for X","held-direct")
        self.assertFalse(self.draft_sets())

    def test_draft_receipt_and_set_commit_together_across_interruptions(self):
        ident = self.answered()
        prompt = f"Draft {ident} for X and Instagram"
        with self.swarm._connection(write=True) as db:
            db.execute("""CREATE TRIGGER lost_receipt BEFORE UPDATE ON manager_turns
                          WHEN NEW.status='done' BEGIN SELECT RAISE(ABORT,'interruption'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError,"interruption"):
            self.ask(prompt,"failed-write")
        self.assertFalse(self.draft_sets())
        with self.swarm._connection(write=True) as db:
            db.execute("DROP TRIGGER lost_receipt")
        with patch.object(manager,"_complete_turn",side_effect=RuntimeError("lost reply")),self.assertRaises(RuntimeError):
            self.ask(prompt,"lost-reply")
        committed, = self.draft_sets()
        with patch("time.time",return_value=time.time()+manager.LEASE+1):
            recovered = self.ask(prompt,"lost-reply")
        self.assertEqual(recovered["reply"]["links"][0]["set_id"],committed["id"])
        self.assertEqual(self.draft_sets(),[committed])

    def test_channel_status_survives_acknowledgements_and_another_channel(self):
        ident = self.answered()
        canceled = self.ask(f"Draft {ident} for X","channel-x")["reply"]["links"][0]
        outreach.update(self.swarm,{"id":canceled["set_id"],"action":"cancel"})
        queued = self.ask(f"Draft {ident} for Instagram","channel-instagram")["reply"]["links"][0]
        before = self.draft_sets()
        with patch.object(self.swarm,"model_available",side_effect=AssertionError("Status probed a provider")):
            for i,prompt in enumerate(("What is the status of the X draft?","Review my X draft",
                                       "Explain whether my X draft has been approved","Has my Twitter post been approved?")):
                if i:
                    self.ask("Thanks",f"channel-ack-{i}")
                turn = self.ask(prompt,f"channel-{i}")
                self.assertEqual(turn["reply"]["links"],[canceled])
                self.assertIn("cancelled",turn["reply"]["text"])
            self.assertEqual(self.ask("Check my Instagram draft","ig-status")["reply"]["links"],[queued])
            for i,prompt in enumerate((f"Show me the X draft set {queued['set_id']}",
                                       "Review my X and Instagram drafts","Review my LinkedIn draft",
                                       "Where is my Discord draft?")):
                turn = self.ask(prompt,f"mixed-channel-{i}")
                self.assertFalse(any(link.get("set_id") for link in turn["reply"]["links"]))
        self.assertFalse(manager.state(self.path,include_provider=False)["commissions"])
        self.assertEqual(self.draft_sets(),before)

    def test_draft_status_requires_one_matching_source_and_uses_each_pieces_review(self):
        first,second = self.answered(),self.answered()
        chosen = self.ask(f"Draft {first} for X and Instagram","pair")["reply"]["links"][0]
        self.ask(f"Draft {second} for X","second")
        with self.swarm._connection(write=True) as db:
            pieces = [dict(draft("x"),channel="x",status="approved"),
                      dict(draft("instagram"),channel="instagram",status="revise")]
            db.execute("UPDATE outreach_campaigns SET status='review',pieces=? WHERE id=?",
                       (json.dumps(pieces),chosen["set_id"]))
        before = self.draft_sets()
        unclear = self.ask("Is my X draft ready?","which-set")["reply"]
        self.assertIn("More than one draft set",unclear["text"])
        self.assertFalse(any(link.get("set_id") for link in unclear["links"]))
        for i,(prompt,status,channel) in enumerate(((f"Review my X draft for run {first}","approved locally","x"),
                                                    (f"Check the Instagram draft set {chosen['set_id']}","needs changes","instagram"))):
            answer = self.ask(prompt,f"piece-{i}")["reply"]
            self.assertEqual(answer["links"],[{**chosen,"channel":channel}])
            self.assertIn(status,answer["text"])
        self.assertEqual(self.draft_sets(),before)
        triage.flag(self.path,"Hold source","Do not show this source.",first)
        blocked = self.ask(f"Show me draft set {chosen['set_id']}","blocked-status")["reply"]
        self.assertFalse(blocked["links"])
        self.assertNotIn(first,json.dumps(blocked))

    def test_partial_outreach_failure_keeps_approved_piece_and_opens_requested_channel(self):
        ident = self.answered()
        link = self.ask(f"Draft {ident} for X and Reddit","partial")["reply"]["links"][0]
        with self.swarm._connection(write=True) as db:
            pieces = [dict(draft("x"),channel="x",status="approved"),
                      dict(draft("reddit"),channel="reddit",status="checking")]
            db.execute("UPDATE outreach_campaigns SET status='failed',pieces=? WHERE id=?",
                       (json.dumps(pieces),link["set_id"]))
        both = self.ask("Check my X and Reddit posts","partial-both")["reply"]
        self.assertIn("X draft is approved locally",both["text"])
        self.assertIn("Reddit draft is paused",both["text"])
        self.assertEqual(both["links"],[link])
        piece = self.ask(f"Check my Reddit draft for run {ident}","partial-piece")["reply"]
        self.assertEqual(piece["links"],[{**link,"channel":"reddit"}])
        self.assertIn("paused",piece["text"])
        before = self.draft_sets()
        edit = self.ask("Edit the Reddit post to mention syscoin/syscoin#99991.","edit-reddit")["reply"]
        self.assertEqual(edit["links"],piece["links"])
        self.assertIn("edit",edit["text"].lower())
        self.assertEqual(self.draft_sets(),before)
        mixed = self.ask("Review my X and Pinterest drafts","partial-unsupported")["reply"]
        self.assertIn("Pinterest",mixed["text"])
        self.assertFalse(mixed["links"])

    def test_channel_profiles_and_social_requests_are_local_and_cannot_reconfigure_a_desk(self):
        def desks():
            with self.swarm._connection() as db:
                return [tuple(row) for row in db.execute("SELECT id,enabled,mode,hours,next_due,voice FROM personas ORDER BY id")]
        before = desks()
        requests = (("Can you create a Twitter account for the Syscoin newsroom?","profiles","x"),
                    ("Have the swarm create an X account for Syscoin.","profiles","x"),
                    ("Create an account for Syscoin","profiles",None),
                    ("Check if the account was created","profiles",None),
                    ("Write a Reddit profile bio for Syscoin","profiles","reddit"),
                    ("Check whether you created the Reddit profile","profiles","reddit"),
                    ("Create an avatar for our X account","profiles","x"),
                    ("Connect my Instagram channel","profiles","instagram"),
                    ("Set Core Watch voice on Reddit only to Explain each term.","profiles","reddit"),
                    ("Set Core Watch to post every 2 hours only after I approve the calendar.","outreach",None),
                    ("Schedule Core Watch to post on X every 2 hours","outreach","x"),
                    ("Set Core Watch to check every 8 hours on Reddit only","outreach","reddit"),
                    ("Check if the content calendar is approved","outreach",None),
                    ("Check the calendar","outreach",None),
                    ("Have the swarm build a Telegram bot","outreach","telegram"),
                    ("Create an Instagram story for Pali","outreach","instagram"),
                    ("Can you create a mass-posting campaign on Twitter?","outreach","x"),
                    ("Build our audience slowly on X and Reddit","outreach",None),
                    ("Contact influencers and negotiate a rate","outreach",None))
        with patch.object(self.swarm,"model_available",side_effect=AssertionError("Settings probed a provider")):
            for i,(prompt,kind,channel) in enumerate(requests):
                with self.subTest(prompt=prompt):
                    turn = self.ask(prompt,f"advice-{i}")
                    self.assertFalse(turn["admin_receipts"] or turn["commissions"])
                    link, = turn["reply"]["links"]
                    self.assertEqual((link["kind"],link.get("channel")),(kind,channel))
            note = self.ask("Add this to my inbox: Create a Reddit profile after I approve the calendar.","profile-note")
            self.assertEqual([r["action"] for r in note["admin_receipts"]],["add_owner_item"])
        self.assertEqual(before,desks())
        self.assertFalse(self.draft_sets())
        self.assertTrue(self.ask("Investigate how Pali distinguishes wallet accounts.","wallet")["commission"])

    def test_desk_formation_retains_explicit_demo_and_schedule(self):
        details = manager.state(self.path,include_provider=False)
        text = "Create a demo desk called Evidence Review checking every 24 hours"
        for args in ({"hours":24},{"hours":24,"mode":"openai"},{"hours":3,"mode":"demo"}):
            plan = {"operations":[{"action":"form_desk","owner_phrase":text,"arguments_json":json.dumps(args)}]}
            with self.assertRaisesRegex(ValueError,"mode and schedule"):
                manager._admin_modeled(plan,text,details)

    def test_pr_chat_stays_out_of_monitoring_and_social_drafts_and_never_claims_a_handoff(self):
        pr = "syscoin/syscoin#990011"
        with patch.object(self.swarm,"model_available",side_effect=AssertionError("PR chat probed a provider")):
            for i,prompt in enumerate((f"Check the CI status of {pr}",f"Is {pr} a draft PR?",
                                       f"Write a regression test for {pr}",f"Review the tests in {pr}",
                                       "Send the failed test notes to the coding chat",
                                       "Can you check whether the formatting tests passed?")):
                turn = self.ask(prompt,f"pr-chat-{i}")
                self.assertFalse(turn["commissions"] or turn["admin_receipts"])
                self.assertFalse(any(link.get("scope")=="operations" or link["kind"]=="outreach"
                                     for link in turn["reply"]["links"]))
            order = self.ask(f"Investigate whether draft PR {pr} adds tests?","pr-check")["commission"]
            self.assertEqual(order["presentation_format"],"investigation")
            self.assertIn(pr,order["topic"])
            order = self.ask(f"Commission Core Watch to investigate the tests in {pr}","pr-desk")["commission"]
            self.assertEqual((order["desk_id"],order["presentation_format"]),("core-watch","investigation"))
            self.assertFalse(self.ask(f"Investigate {pr} and syscoin/syscoin#990012","pr-two")["commissions"])
        self.assertFalse(self.draft_sets())

    def test_changed_result_or_expired_request_aborts_the_draft_transaction(self):
        ident = self.answered()
        original = outreach.submit
        def submit(swarm,data,**kwargs):
            with self.swarm._connection(write=True) as db:
                if expire:
                    db.execute("UPDATE manager_turns SET deadline=0 WHERE status='responding'")
                else:
                    db.execute("UPDATE runs SET updated_at=? WHERE id=?",(time.time(),ident))
            return original(swarm,data,**kwargs)
        with patch.object(outreach,"submit",side_effect=submit) as attempted:
            for expire in (True,False):
                self.ask(f"Show me {ident}",f"prior-{expire}")
                self.ask("Draft this for X",f"race-{expire}")
                self.assertFalse(self.draft_sets())
            self.assertEqual(attempted.call_count,2)

    def test_draft_questions_compound_requests_and_missing_provider_do_not_queue(self):
        ident = self.answered()
        with patch.object(self.swarm,"model_configured",return_value=False):
            result = self.ask(f"Draft {ident} for Instagram","no-provider")
            self.assertIn("No drafts were queued",result["reply"]["text"])
            self.assertFalse(self.draft_sets())
        for i,text in enumerate(("Can you draft this for X?", "Draft this for X?", "Don't draft this for X",
                                 "Draft this on X, but don't start","Draft this on X?","Draft it on X or LinkedIn",
                                 "Draft this once I approve it","Draft the report only if I agree",
                                 "Draft this for X and publish it","Draft this for X or Instagram",
                                 "Draft this for X and X","Draft this for LinkedIn","Draft this for X using private notes",
                                 "Draft this for X and pause Core Watch","Prepare outreach","Publish this on X",
                                 f"Draft {ident} for X and use my wording",f"Draft {ident} for X but don't start yet",
                                 "Draft "+"0"*32+" for Instagram")):
            with self.subTest(text=text):
                self.ask(f"Show me {ident}",f"confirmed-{i}")
                result = self.ask(text,f"unsupported-{i}")
                self.assertFalse(result["commissions"])
                self.assertFalse(result["admin_receipts"])
                self.assertFalse(self.draft_sets())
        self.ask(f"Show me {ident}","confirm-channel")
        reply = self.ask("Draft this for X and LinkedIn","unsupported-mix")["reply"]
        self.assertIn("supported channels",reply["text"])
        self.assertEqual(reply["links"][0]["run_id"],ident)
        self.assertFalse(self.draft_sets())

    def test_explicit_investigation_is_local_and_preserves_regular_research_commands(self):
        commands = ("Please investigate", "/investigate", "Solve", "Can you spin up a swarm to solve",
                    "Have the swarm investigate", "Use our swarm to check")
        with patch.object(self.swarm, "model_available", side_effect=AssertionError("Routing probed a provider")):
            for index, command in enumerate(commands):
                with self.subTest(command=command):
                    message = self.ask(f"{command} {QUESTION}", str(index))
                    order = message["commission"]
                    self.assertEqual((order["presentation_format"],order["count"],order["status"]), ("investigation",6,"queued"))
                    self.assertIn(QUESTION, order["topic"])
                    self.assertEqual(message, self.ask(f"{command} {QUESTION}", str(index)))
            normal = self.ask("Research Syscoin AuxPoW.\nCompare finality evidence.","normal")["commission"]
            named = self.ask("Have Core Watch investigate Syscoin finality.","named")["commission"]
        self.assertEqual(normal["topic"], "Research Syscoin AuxPoW. Compare finality evidence.")
        self.assertIsNone(normal["presentation_format"])
        self.assertIsNone(named["presentation_format"])
        explicit = self.ask("Have Tanenbaum Lab investigate Syscoin finality.","scope",investigate=True)["commission"]
        self.assertEqual((explicit["desk_id"],explicit["presentation_format"]),("tanenbaum-lab","investigation"))
        for index,prompt in enumerate(("Explain the work check in Syscoin AuxPoW",
                                       "Explain the queue for zkSYS transactions",
                                       "Have Tanenbaum Lab explain the work required in AuxPoW")):
            self.assertTrue(self.ask(prompt,f"domain-{index}")["commission"])

    def test_long_question_budget_replay_and_launch_recovery(self):
        question = (QUESTION + "\n" + "Explain both cases. " * 110)[:1999] + "?"
        initial = self.ask(question, "long", investigate=True)
        order = initial["commission"]
        self.assertEqual(order["topic"], question.replace("\n"," "))
        self.assertEqual(len(order["topic"]), 2000)
        self.assertEqual(initial, self.ask(question, "long", investigate=True))
        with self.assertRaisesRegex(ValueError, "different message"):
            self.ask(question, "long")
        with self.assertRaises(ValueError):
            self.ask(question, "flag", investigate="true")
        with self.assertRaisesRegex(ValueError, "2–12"):
            manager_dispatch.dispatch_owner_commission(self.swarm,order["desk_id"],question,1,"openai",order["id"],
                                                       presentation_format="investigation")
        run_id = manager_dispatch.dispatch_owner_commission(self.swarm,order["desk_id"],question,6,"openai",order["id"],
                                                           presentation_format="investigation")
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_commissions SET status='launching',deadline=0 WHERE id=?", (order["id"],))
        self.assertTrue(manager.process_one(self.swarm))
        self.assertFalse(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT id,topic,presentation_format,research_count FROM runs")],
                             [(run_id,order["topic"],"investigation",6)])

    def test_overloaded_provider_defers_same_job_and_local_chat_tracks_its_real_state(self):
        with patch.object(self.swarm, "model_available", return_value=False):
            suggestion = self.ask(QUESTION, "plain")
            self.assertFalse(suggestion["commissions"])
            order = self.ask("Investigate that", "confirm")["commission"]
            self.assertEqual(order["topic"], QUESTION)
            self.assertTrue(manager.process_one(self.swarm))
            self.assertIn("provider", self.ask("where we at", "waiting")["reply"]["text"])
            self.assertIn("no reliable time", self.ask("how long?", "eta")["reply"]["text"])
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_commissions SET next_due=0")
        self.assertTrue(manager.process_one(self.swarm))
        current = self.ask("where are we at?", "launched")
        self.assertEqual(current["commission"]["id"], order["id"])
        self.assertEqual(current["reply"]["links"][0]["label"], "View progress")

    def test_busy_codex_enqueues_before_background_work_without_spending_a_call(self):
        with patch.object(self.swarm,"model_provider","codex"), patch.object(self.swarm,"model_configured",return_value=True), \
                patch.object(self.swarm,"model_available",return_value=False) as available:
            self.swarm.create_run("Background Syscoin assignment", 120, "openai")
            order = self.launch()
            self.assertIsNone(self.swarm._claim())
            with self.swarm._connection() as db:
                self.assertEqual(db.execute("SELECT SUM(api_calls) FROM runs").fetchone()[0],0)
            available.return_value = True
            self.assertEqual(self.swarm._claim()["run_id"], order["run_id"])

    def test_live_followups_reveal_only_settled_results_and_point_to_local_evidence(self):
        order = self.launch()
        ident = order["run_id"]
        self.swarm.create_run("An unrelated active assignment", 1, "openai")
        self.settle(ident, "running")
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET status='running',role='reviewer' WHERE run_id=?", (ident,))
        active = self.ask("Where we at?", "active")
        self.assertEqual(active["commission"]["progress"]["stage"], "Reviewing the answer")
        self.assertNotIn(ANSWER["answer"], json.dumps(active))
        self.assertNotIn(ANSWER["answer"], json.dumps(manager.state(self.path, include_provider=False)))
        self.ask("Daily standup","daily")
        self.assertIn("no reviewed answer", self.ask("Any results?", "working")["reply"]["text"])
        self.settle(ident, "answered")
        totals = manager.state(self.path,include_provider=False)["standup"]["counts"]
        self.assertEqual((totals["investigations_answered"], totals["campaigns_completed"]), (1,1))
        answer = self.ask("What did you find?", "answer")
        self.assertIn(ANSWER["answer"], answer["reply"]["text"])
        self.assertEqual(answer["reply"]["links"], [{"kind":"run","id":ident,"label":"View answer"}])
        self.assertIn(ANSWER["counterpoint"], self.ask("Why?", "reason")["reply"]["text"])
        self.assertIn(ANSWER["next_check"], self.ask("What’s needed?", "next")["reply"]["text"])
        sources = self.ask("Which sources?", "sources")
        self.assertIn("AuxPoW implementation", sources["reply"]["text"])
        self.assertNotIn("Unused source",json.dumps(sources))
        self.assertNotIn("raw fixture passage", json.dumps(sources))
        self.assertNotIn("example.org", json.dumps(sources))
        self.assertEqual(sources["commission"]["id"], order["id"])
        self.assertEqual(self.ask(f"What happened to {ident}?", "explicit")["reply"]["links"],answer["reply"]["links"])
        attention.enqueue(self.path,event_key="needs-opinion",title="Private decision",body="Owner-only words.",
                          category="owner_question",run_id=ident,mode="openai",require_owner=True)
        needs = self.ask("What do you need from me?", "owner")
        self.assertIn("owner inbox", needs["reply"]["text"])
        self.assertNotIn("Owner-only words",json.dumps(needs))
        triage.flag(self.path, "Private review", "Check this work in private.", ident)
        for view in (manager.state(self.path,include_provider=False),
                     manager.request_status(self.path,"message",answer["request_id"]), self.ask("Where we at?", "held")):
            self.assertNotIn(ident, json.dumps(view))
            self.assertNotIn(ANSWER["answer"], json.dumps(view))
            self.assertNotIn(QUESTION, json.dumps(view))

    def test_hold_before_launch_receipt_hides_both_the_turn_and_commission(self):
        order = self.ask("Investigate " + QUESTION,"lost")["commission"]
        ident = manager_dispatch.dispatch_owner_commission(self.swarm,order["desk_id"],order["topic"],order["count"],
                                                           "openai",order["id"],presentation_format="investigation")
        triage.flag(self.path, "Private review", "A hold while dispatch is finishing.",ident)
        view = manager.state(self.path,include_provider=False)
        self.assertEqual(view["commissions"][0]["status"],"withheld")
        self.assertNotIn(QUESTION,json.dumps(view))
        self.assertNotIn(ident,json.dumps(view))
        self.assertNotIn(QUESTION,json.dumps(manager.request_status(self.path,"message",order["request_id"])))

    def test_conversational_clarification_has_reviewed_context_without_new_assignment(self):
        order = self.launch()
        self.settle(order["run_id"],"answered")
        simplified = "You can confirm a work check without knowing which chain contains the block."
        response = {"action":"reply","topic":"","desk_id":"","reply":simplified}
        with patch.object(self.swarm,"_request",return_value=(response,(4,4))) as model:
            turn = self.ask("Explain that more simply for a newcomer.","simplify")
        self.assertEqual(turn["reply"]["text"],simplified)
        self.assertEqual(turn["reply"]["links"][0]["id"],order["run_id"])
        context = model.call_args.args[2]["answered_investigation"]
        self.assertIn(ANSWER["answer"],context["answer"])
        self.assertIn(ANSWER["limit"],context["answer"])
        self.assertEqual(context["question"],QUESTION)
        with patch.object(self.swarm,"model_available",return_value=False):
            busy = self.ask("What does that mean for a user?","clarify")
        self.assertIn(ANSWER["answer"],busy["reply"]["text"])
        self.assertEqual(len(manager.state(self.path,include_provider=False)["commissions"]),1)
        triage.flag(self.path,"Owner review","Withhold the full thread.",order["run_id"])
        self.assertNotIn(simplified,json.dumps(manager.state(self.path,include_provider=False)))

    def test_unresolved_and_stopped_investigations_are_never_reported_as_solved(self):
        ident = self.launch()["run_id"]
        self.settle(ident, "unresolved")
        self.ask("What can you do?", "different")
        result = self.ask("Show me the latest investigation", "unresolved")
        self.assertIn("unresolved", result["reply"]["text"])
        self.assertIn(ANSWER["next_check"], result["reply"]["text"])
        objection = "Both reviewers still disagree about the scope."
        self.settle(ident,"unresolved",{**ANSWER,"reviewed":False,"limit":objection})
        for i, prompt in enumerate(("What is the answer?", "Why?", "Which sources?")):
            rejected = self.ask(prompt, f"rejected-{i}")
            self.assertIn(objection,rejected["reply"]["text"])
            self.assertIn(ANSWER["next_check"],rejected["reply"]["text"])
            self.assertNotIn(ANSWER["answer"],json.dumps(rejected))
            self.assertNotIn(ANSWER["steps"][0]["text"],json.dumps(rejected))
        for status in ("closed","cancelled","failed"):
            self.settle(ident, status)
            reply = self.ask("What’s the answer?", status)
            self.assertNotIn(ANSWER["answer"], json.dumps(reply))
            self.assertEqual(reply["commission"]["status"], status)
            self.assertNotEqual(reply["reply"]["links"][0]["label"], "View answer")

    def test_private_paths_external_actions_and_missing_topics_do_not_launch(self):
        for index, prompt in enumerate(("Research /Users/example/notes", "Investigate my private notes",
                                        "Investigate /private/tmp/owner", "Research C:\\Users\\example\\private",
                                        "Investigate https://example.org/private", "Have the swarm scrape Reddit",
                                        "Spin up a swarm", "Have the swarm post to X", "Solve this and publish it")):
            result = self.ask(prompt, f"invalid-{index}")
            self.assertEqual(result["commissions"],[])
        self.assertFalse(manager.process_one(self.swarm))

    def test_operations_feed_and_outreach_are_local_read_only_and_explicit_mode_takes_precedence(self):
        with patch.object(self.swarm, "model_available", side_effect=AssertionError("Local view probed provider")):
            for index, (text,kind) in enumerate((("Is zkSYS sequencing?", "pulse"), ("What's new upstream?", "pulse"),
                                                ("Have the swarm write a post for X", "outreach"),
                                                ("Prepare a community post for X", "outreach"))):
                result = self.ask(text, f"view-{index}")
                self.assertEqual(result["reply"]["links"][0]["kind"], kind)
                self.assertFalse(result["commissions"])
                self.assertFalse(result["admin_receipts"])
            order = self.ask("Is zkSYS sequencing?", "explicit-mode", investigate=True)["commission"]
            self.assertEqual(order["presentation_format"], "investigation")
            self.ask("hey whats going on in sys","news")
            follow = self.ask("Investigate that","news-followup")["commission"]
            self.assertEqual(follow["topic"],"hey whats going on in sys")

    def test_status_checks_and_dashboard_clarifications_cannot_dispatch(self):
        ident = self.swarm.create_run(QUESTION,4,"openai",presentation_format="investigation",client_request="dashboard-check-01")
        self.settle(ident,"answered")
        with patch.object(self.swarm,"model_available",return_value=False):
            for i,prompt in enumerate(("Check progress on my latest investigation",
                                       "Could you explain why my last investigation failed?",
                                       "Check how the investigation is going",
                                       "Check if the investigation has started",
                                       "Review the latest investigation",
                                       "Could you explain what you found in my last investigation?",
                                       "Have Core Watch check progress on the latest investigation",
                                       "Have the swarm review my previous investigation",
                                       "Have the swarm check the status of my latest investigation",
                                       f"Check the status of campaign {ident}",
                                       "Show me the latest investigation","Explain that more simply for a newcomer.")):
                with self.subTest(prompt=prompt):
                    result = self.ask(prompt,f"lookup-{i}")
                    self.assertFalse(result["commissions"])
                    self.assertIn(ident,[item["id"] for item in result["reply"]["links"]])
            desk = self.ask("Check on Core Watch","desk-check")
            self.assertEqual(desk["reply"]["links"][0]["id"],"core-watch")
            self.assertFalse(desk["commissions"])
        self.assertFalse(manager.process_one(self.swarm))

    def test_latest_assignment_steering_never_falls_back_to_an_earlier_run(self):
        earlier = self.launch()
        self.ask(f"Show me {earlier['run_id']}","inspect")
        newest = self.ask("Have Tanenbaum Lab research Pali wallet balances","new")["commission"]
        pending = self.ask("Steer that campaign to focus on Pali","before")
        self.assertIn("No direction was saved",pending["reply"]["text"])
        self.assertTrue(manager.process_one(self.swarm))
        # Refresh focus after the pending message and check the normal desk-only receipt path.
        self.ask("Have Core Watch research finality","another")
        self.assertTrue(manager.process_one(self.swarm))
        final = self.ask("Steer that assignment: Compare network scope.","after")
        with self.swarm._connection() as db:
            actual = [r[0] for r in db.execute("SELECT run_id FROM run_interjections")]
            target = db.execute("SELECT run_id FROM manager_commissions WHERE request_id='investigation-chat-another'").fetchone()[0]
        self.assertEqual(actual,[target])
        self.assertEqual(final["reply"]["links"][0]["id"],target)
        self.assertNotEqual(target,earlier["run_id"])
        self.assertNotEqual(target,manager.request_status(self.path,"commission",newest["request_id"])["result"]["run_id"])

    def test_ambiguous_changes_are_atomic_and_note_contents_are_literal(self):
        for index,prompt in enumerate(("Pause all desks except Unknown Lab","Pause Core Watch and Unknown Lab",
                                       "Pause Core Watch if we miss the date","Pause Core Watch?",
                                       "Could you pause Core Watch?","Pause Core Watch: if nothing is running",
                                       "Set Core Watch to check every 2 hours once approved",
                                       "Set Core Watch to check every 2 hours only after I approve",
                                       "Set Core Watch and Unknown Lab to check every 8 hours",
                                       "Set Core Watch to check every 7 hours and every 8 hours",
                                       "Investigate zkSYS finality and pause Core Watch",
                                       "Pause Core Watch and check the status of my latest investigation")):
            turn = self.ask(prompt,f"ambiguous-{index}")
            self.assertFalse(turn["admin_receipts"])
            self.assertFalse(turn["commissions"])
        body = "Confirm the new migration date and pause Core Watch if we miss it"
        note = self.ask("Add this to my inbox: "+body,"literal")
        self.assertEqual([item["action"] for item in note["admin_receipts"]],["add_owner_item"])
        with triage._connection(self.path) as db:
            self.assertEqual(db.execute("SELECT body FROM owner_attention").fetchone()[0],body)
        with self.swarm._connection() as db:
            self.assertTrue(all(row[0] for row in db.execute("SELECT enabled FROM personas")))
        self.ask("Pause all desks except Core Watch","exclude")
        with self.swarm._connection() as db:
            flags = dict(db.execute("SELECT id,enabled FROM personas"))
        self.assertEqual(flags["core-watch"],1)
        self.assertEqual(flags["tanenbaum-lab"],0)

    def test_deliverables_use_their_desk_and_review_path(self):
        for i,brief in enumerate(("Draft five tweets about zkSYS", "Have the swarm draft Instagram captions for Pali",
                                  "Draft a Telegram post about Pali","Draft an Instagram carousel about Pali",
                                  "Draft a developer review brief about Pali","Draft a partnership conversation about Pali",
                                  "Draft a media briefing about Pali")):
            result = self.ask(brief,f"outreach-{i}")
            self.assertEqual(result["reply"]["links"][0]["kind"],"outreach")
            self.assertFalse(result["commissions"])
        video = self.ask("Have the swarm create a video explaining Syscoin merge mining","video")["commission"]
        self.assertIsNone(video["presentation_format"])
        self.assertIn("video",video["topic"])
        prompt = "Have Tanenbaum Lab draft a Syscoin presentation about Pali.\nShow wallet balances and let me review it first."
        preview = self.ask(prompt,"preview")["commission"]
        self.assertEqual(preview["desk_id"],"tanenbaum-lab")
        self.assertIn("Show wallet balances",preview["topic"])
        with self.swarm._connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT commission_id FROM manager_preview_jobs")],[preview["id"]])

    def test_pending_commission_and_open_preview_survive_the_history_window(self):
        order = self.ask("Investigate "+QUESTION,"oldest")["commission"]
        for index in range(21):
            self.ask(f"Investigate zkSYS wallet balances example {index}",f"newer-{index}")
        self.assertIn(order["id"],{item["id"] for item in manager.state(self.path,include_provider=False)["commissions"]})
        root = self.path.parent
        deck = root/"episodes"/"one-proof"
        deck.mkdir(parents=True)
        (deck/"index.html").write_text("<title>Review</title>")
        with patch.object(preview_review,"ROOT",root):
            for index in range(51):
                item = preview_review.queue_preview(self.swarm,preview_path=preview_review.DECK,profile=preview_review.PROFILE,
                                                     request_id=f"older-review-{index}",title=f"Test review {index}")
                if index:
                    attention.act(self.path,item["attention_id"],"resolve")
            active = self.ask("Which preview needs my review?","open")
            self.assertIn("older-review-0",[link["id"] for link in active["reply"]["links"]])
            change = self.ask("Revise preview [older-review-0]: Clarify the opening.","revise")
            self.assertEqual(change["commission"]["status"],"queued")

    def test_network_followup_asks_for_scope_and_keeps_reports_out_of_model_history(self):
        with patch.object(operations,"answer",return_value="USDC paused. Operator-only fixture observation."):
            self.ask("Is the bridge paused?","observation")
        next_turn = self.ask("Investigate that","observation-followup")
        self.assertFalse(next_turn["commissions"])
        self.assertIn("bridge direction",next_turn["reply"]["text"])
        self.assertNotIn("Operator-only fixture",json.dumps(manager._owner_history(self.path)))
        with patch.object(self.swarm,"model_available",return_value=False):
            capacity = self.ask("What is the current Syscoin network capacity?","network-capacity")
        self.assertIn("Investigate",capacity["reply"]["text"])
        self.assertNotIn("model provider",capacity["reply"]["text"])
        self.assertFalse(capacity["commissions"])
