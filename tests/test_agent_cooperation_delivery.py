"""Cold challenge recovery across the personal, relay and shared tool receipt boundaries."""
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_models, agent_relay, agent_wasm, org_store
from studio.agent import Agent
from studio.agent_connector import Studio
from studio.agent_mission import Mission
from tests.test_agent_cooperation import advance, charter


@skipUnless(find_spec("wasmtime"), "Install the tools extra")
class Delivery(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.reopen(create=True)

    def reopen(self, **kwargs):
        return charter(self.home, include_update=False, limit=2, caps=(1, 1), **kwargs)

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
        with org_store.database(self.home / "studio.db") as db:
            self.assertEqual(list(db.execute("SELECT operation FROM org_portable_relay WHERE received IS NULL")), [])
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_decisions WHERE decision='approve'")
                             .fetchone()[0], 1)
            self.assertCountEqual([r[0] for r in db.execute("SELECT phase FROM agent_tool_runs")],
                                  ["author", "review", "run"])
            ref, = db.execute("SELECT ref FROM agent_tool_runs WHERE phase='run'").fetchone()
        with reader.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage WHERE usage_ref=?", (ref,))
                             .fetchone()[0], 1)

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
        with org_store.database(self.home / "studio.db") as db:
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
        with org_store.database(self.home / "studio.db") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_portable_relay WHERE operation=?",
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
        with org_store.database(self.home / "studio.db") as db:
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
        with org_store.database(self.home / "studio.db") as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'")
                             .fetchone()[0], 1)

    def test_transfer_retaining_answer_cannot_repeat_worker_attempt(self):
        self.archive_recovery(retained=True)

    def test_transfer_from_before_assignment_cannot_repeat_worker_attempt(self):
        self.archive_recovery(retained=False)
