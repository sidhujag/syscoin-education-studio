"""Cold challenge recovery across the personal, relay and shared tool receipt boundaries."""
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_discovery, agent_inference, agent_models, agent_relay, agent_tools, agent_wasm, org_store, org_portable_tools
from studio.agent import Agent
from studio.agent_connector import Studio
from studio.agent_mission import Mission
from tests.test_agent_cooperation import advance, charter


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class Delivery(TestCase):
    def setUp(self):
        from tests import seeded_roster
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.workspace=seeded_roster.init(self)
        self.reopen(create=True)

    def reopen(self, **kwargs):
        return charter(self.home, workspace=self.workspace, include_update=False, limit=2, caps=(1, 1), **kwargs)

    def assert_recovered(self, held):
        operation = held["active"]["operation"]
        finished = advance(self.reopen)
        self.assertEqual(finished["missing"], [])
        self.assertEqual(sum(job["calls"] for job in finished["jobs"]), 2)
        replayed, = [job for job in finished["jobs"] if job["operation"] == operation]
        self.assertEqual(replayed["state"], "verified")
        self.assertEqual([job["state"] for job in finished["jobs"]].count("verified"), 2)
        self.assertEqual(self.reopen().tick()["state"], "completed")
        self.assertEqual(self.reopen().board.inspect()["jobs"], finished["jobs"])

        workers = self.reopen().people
        author, reader = workers["auxpow"].agent, workers["protocol"].agent
        question, = reader.outbox()
        answer, = author.outbox()
        received, = reader.inbox()
        self.assertEqual(question["state"], "answered")
        # A replay can already see the reader's acknowledgement.
        self.assertIn(answer["state"], ("delivered", "received"))
        self.assertEqual((received["operation"], received["parent"], received["text"]),
                         (answer["operation"], question["operation"], answer["text"]))
        for worker in (author, reader):
            goal, = worker.inspect()["goals"]
            self.assertEqual((goal["state"], goal["result"]), ("completed", "trial"))
            with worker.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        with org_store.database(self.workspace) as db:
            self.assertEqual(list(db.execute("SELECT operation FROM org_portable_relay WHERE received IS NULL")), [])
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_decisions WHERE decision='approve'")
                             .fetchone()[0], 1)
            self.assertCountEqual([tuple(r) for r in db.execute("SELECT actor,phase FROM agent_tool_runs")],
                                  [("protocol", "transfer"), ("protocol", "review"), ("protocol", "run")])
            ref, = db.execute("SELECT ref FROM agent_tool_runs WHERE phase='run'").fetchone()
        with reader.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage WHERE usage_ref=?", (ref,))
                             .fetchone()[0], 1)

    def planning_outage(self, read):
        current = agent_discovery.current
        pins = []

        def interrupt(db, worker, row, selected):
            if worker.actor == "protocol" and row["phase"] == "plan":
                pins.append(selected)
                if len(pins) == read:
                    with patch.object(worker._studio, "methods", side_effect=TimeoutError):
                        return current(db, worker, row, selected)
            return current(db, worker, row, selected)

        with patch.object(agent_discovery, "current", interrupt):
            held = advance(self.reopen, stop="held")
        self.assertEqual(len(pins), read)
        self.assertEqual((held["available"], held["peak_bound"]), (0, 2))
        worker = self.reopen().people["protocol"].agent
        with worker.store() as db:
            runs = list(db.execute("SELECT usage_ref FROM agent_model_runs"))
        self.assertEqual(len(runs), read - 1)
        self.assertEqual(Agent(worker.path).run()["state"], "idle")
        return held, pins[-1], runs[0][0] if runs else None

    def recovered_plan(self, read):
        held, pin, ref = self.planning_outage(read)
        active = held["active"]
        offline = self.reopen()
        with patch.object(offline.people["protocol"].agent._studio, "methods", side_effect=TimeoutError):
            self.assertEqual(offline.tick()["state"], "held")
        self.assertEqual(offline.board.inspect()["active"], active)
        self.assert_recovered(held)
        report = self.reopen().board.inspect()
        job, = (j for j in report["jobs"] if j["operation"] == active["operation"])
        self.assertEqual(report["peak_bound"], held["peak_bound"])
        self.assertEqual(job["goal"], active["goal"])
        call, = job["trace"]["calls"]
        self.assertEqual(f"apply:{call['effort']}:{call['route']}", active["method"])
        self.assertEqual(job["trace"]["tool"]["tool"], pin)
        if ref:
            self.assertEqual(call["usage_ref"], ref)

    def test_catalog_offline_before_planning(self):
        self.recovered_plan(1)

    def test_first_discovery_outage_does_not_spend_the_only_attempt(self):
        reader = self.reopen().people["protocol"].agent
        with reader.store(write=True) as db:
            agent_inference.revoke(db, reader.actor, "bm25:passages")
        original = agent_discovery._shared

        def offline(db, agent, row, value, *, pinned=False):
            if agent and agent.actor == reader.actor and row["phase"] == "plan" and not pinned:
                with patch.object(agent._studio, "methods", side_effect=TimeoutError):
                    return original(db, agent, row, value)
            return original(db, agent, row, value, pinned=pinned)

        with patch.object(agent_discovery, "_shared", offline):
            held = advance(self.reopen, stop="held")
            for _ in range(3):
                trial = self.reopen()
                self.assertEqual(trial.tick()["state"], "held")
                self.assertEqual(trial.board.inspect()["active"], held["active"])
        with reader.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        self.assert_recovered(held)

    def test_catalog_offline_after_the_model_receipt(self):
        self.recovered_plan(2)

    def test_reconnecting_does_not_substitute_a_newly_available_local_tool(self):
        held, pin, _ = self.planning_outage(1)
        trial = self.reopen()
        reader = trial.people["protocol"].agent
        reader.synthesize(trial.objective, trial.people["auxpow"].examples["initial"], objective=trial.objective)
        self.assert_recovered(held)
        job = self.reopen().board.inspect()["jobs"][-1]
        self.assertEqual(job["trace"]["tool"]["tool"], pin)

    def test_new_model_grant_cannot_take_over_the_interrupted_plan(self):
        held, _, _ = self.planning_outage(1)
        agent = self.reopen().people["protocol"].agent
        route = held["active"]["method"].split(":", 2)[2]
        with agent.store(write=True) as db:
            agent_inference.revoke(db, agent.actor, route)
            agent_inference.grant(db, agent.actor, route=route, payer="other")
        for _ in range(3):
            self.assertEqual(self.reopen().tick()["state"], "held")
        self.assertEqual(self.reopen().board.inspect()["active"], held["active"])
        with agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())

    def test_withdrawal_cannot_trigger_an_alternative_after_reconnection(self):
        held, pin, _ = self.planning_outage(1)
        with org_store.database(self.workspace, write=True) as db:
            org_portable_tools.withdraw(db, "auxpow", pin["id"], pin["version"], now=int(time.time()), reason="Obsolete")
        with patch.object(agent_models, "complete", side_effect=AssertionError("Replaced plan")), \
                patch.object(Studio, "use_shared", side_effect=AssertionError("Withdrawn method")):
            for _ in range(3):
                self.assertEqual(self.reopen().tick()["state"], "held")
        self.assertEqual(self.reopen().board.inspect()["active"], held["active"])

    def test_withdrawn_job_cannot_spend_the_reserved_call_on_reconnection(self):
        held, _, _ = self.planning_outage(1)
        self.reopen().board.withdraw(held["active"]["operation"], "Do not continue")
        with patch.object(agent_models, "complete", side_effect=AssertionError("Withdrawn request")) as model:
            self.assertEqual(self.reopen().tick()["state"], "held")
        model.assert_not_called()

    def cancel_during_read(self, tool):
        held, _, _ = self.planning_outage(1)
        if tool:
            self.assertEqual(self.reopen().tick()["state"], "ready")
        trial = self.reopen()
        studio = trial.people["protocol"].agent._studio
        methods = studio.methods

        def cancel(binding):
            cards = methods(binding)
            trial.board.withdraw(held["active"]["operation"], "Do not continue")
            return cards

        with patch.object(studio, "methods", cancel), patch.object(agent_models, "complete") as model, \
                patch.object(studio, "use_shared") as execute:
            self.assertEqual(trial.tick()["state"], "held")
        model.assert_not_called()
        execute.assert_not_called()
        self.assertEqual(self.reopen().tick()["state"], "held")

    def test_withdraw_job_while_rechecking_before_model(self):
        self.cancel_during_read(False)

    def test_withdraw_job_while_rechecking_before_tool(self):
        self.cancel_during_read(True)

    def test_withdrawn_grant_keeps_the_original_receipt_without_using_the_tool(self):
        held, _, ref = self.planning_outage(2)
        agent = self.reopen().people["protocol"].agent
        route = held["active"]["method"].split(":", 2)[2]
        with agent.store(write=True) as db:
            agent_inference.revoke(db, agent.actor, route)
        with patch.object(Studio, "use_shared") as tool:
            for _ in range(3):
                self.assertEqual(self.reopen().tick()["state"], "held")
        tool.assert_not_called()
        with agent.store() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT usage_ref FROM agent_model_runs")], [ref])

    def test_model_outcome_unknown_on_reconnect_does_not_reopen_the_request(self):
        held, _, _ = self.planning_outage(1)
        with patch.object(agent_models, "complete", side_effect=TimeoutError) as model:
            for _ in range(3):
                self.assertEqual(self.reopen().tick()["state"], "unknown")
        model.assert_called_once()
        self.assertEqual(self.reopen().board.inspect()["active"], held["active"])
        with org_store.database(self.workspace) as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())

    def shared_outage(self, accepted):
        invoke = Studio.use_shared
        attempts = []

        def drop(studio, *args, **kwargs):
            attempts.append(kwargs["operation"])
            if accepted:
                invoke(studio, *args, **kwargs)
            raise OSError("Lost the tool request or its receipt")

        with patch.object(Studio, "use_shared", drop):
            held = advance(self.reopen, stop="held")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(held["active"]["member"], "protocol")
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'")
                             .fetchone()[0], int(accepted))
        self.assert_recovered(held)

    def reply_outage(self, accepted):
        send = agent_relay.send
        attempts = []

        def drop(studio, binding, item):
            if item["kind"] != "reply":
                return send(studio, binding, item)
            attempts.append(item["operation"])
            if accepted:
                send(studio, binding, item)
            raise OSError("Lost the peer reply or its receipt")

        with patch.object(agent_relay, "send", drop):
            held = advance(self.reopen, stop="held")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(held["active"]["member"], "auxpow")
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay WHERE operation=%s",
                                        (attempts[0],)).fetchone()[0], int(accepted))
        self.assert_recovered(held)

    def test_lost_request_before_shared_execution(self):
        self.shared_outage(False)

    def test_lost_receipt_after_shared_execution(self):
        self.shared_outage(True)

    def test_lost_reply_before_studio_acceptance(self):
        self.reply_outage(False)

    def test_lost_reply_receipt_after_studio_acceptance(self):
        self.reply_outage(True)

    def independent_draft(self, kind):
        study = self.reopen()
        study.tick()
        author = study.people["auxpow"].agent
        request, = author.inbox()
        draft = "Private draft awaiting separate review."
        operation = getattr(author, kind)(request["operation"], draft)
        before, = author.outbox()
        self.assertEqual((before["operation"], before["state"]), (operation, "queued"))

        # The automatic answer uses the same parent. A different queued body
        # cannot be sent, replaced or counted as the challenge's answer.
        held = advance(self.reopen, stop="held")
        self.assertEqual(held["active"]["member"], "auxpow")
        fresh = self.reopen()
        self.assertEqual(fresh.tick()["state"], "held")
        self.assertEqual(fresh.people["auxpow"].agent.outbox(), [before])
        self.assertEqual(fresh.people["protocol"].agent.inbox(), [])
        self.assertNotIn(draft, str(fresh.board.inspect()))
        with org_store.database(self.workspace) as db:
            rows = [tuple(r) for r in db.execute("SELECT operation,kind FROM org_portable_relay")]
            self.assertEqual(rows, [(request["operation"], "question")])

    def test_do_not_send_a_queued_personal_reply(self):
        self.independent_draft("reply")

    def test_do_not_send_or_replace_a_queued_decline(self):
        self.independent_draft("decline")

    def archive_recovery(self, *, retained):
        reader = self.reopen().people["protocol"].agent
        archive = self.home / "reader.json"
        if not retained:
            reader.export(archive)
        finish = Mission.finish

        def crash_before_commit(board, operation, **receipt):
            if receipt["trace"].get("tool", {}).get("tool", {}).get("shared"):
                raise OSError("The personal result is durable but the coordinator has not recorded it")
            return finish(board, operation, **receipt)

        with patch.object(Mission, "finish", crash_before_commit):
            held = advance(self.reopen, stop="held")
        active = held["active"]
        self.assertEqual((active["member"], held["available"]), ("protocol", 0))
        goal, = reader.inspect()["goals"]
        self.assertEqual((goal["state"], goal["result"]), ("completed", "trial"))
        if retained:
            reader.export(archive)
        replacement = Agent.restore(self.home / "restored.db", archive)
        slots = SimpleNamespace(slot=lambda member: replacement.path if member == "protocol"
                                else self.home / (member + ".db"))

        # A replacement can reconcile the original answer or explicitly hold.
        # Neither the retained answer nor a backup predating the goal buys another attempt.
        with patch.object(agent_models, "complete", side_effect=AssertionError("Extra inference")) as infer, \
                patch.object(agent_wasm, "run", side_effect=AssertionError("Duplicate execution")) as execute:
            for _ in range(4):
                current = self.reopen(slots=slots)
                event = current.tick()
                infer.assert_not_called()
                execute.assert_not_called()
                self.assertIn(event["state"], ("held", "verified", "completed"), event)
                if event["state"] == "held":
                    self.assertTrue(event.get("reason"), event)
            self.assertIn(event["state"], ("held", "completed"))
            self.assertEqual(replacement.run()["state"], "idle")
        report = current.board.inspect()
        self.assertEqual((report["peak_bound"], report["limit"]), (2, 2))
        self.assertEqual(len(report["jobs"]), len(held["jobs"]))
        if event["state"] == "completed":
            recorded, = [r for r in report["jobs"] if r["operation"] == active["operation"]]
            self.assertEqual((recorded["state"], recorded["trace"]["goal"]), ("verified", goal["id"]))
        with replacement.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], int(retained))
        for worker in (reader, current.people["auxpow"].agent):
            with worker.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'")
                             .fetchone()[0], 1)

    def test_transfer_retaining_answer_cannot_repeat_worker_attempt(self):
        self.archive_recovery(retained=True)

    def test_transfer_from_before_assignment_cannot_repeat_worker_attempt(self):
        self.archive_recovery(retained=False)
