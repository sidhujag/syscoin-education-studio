"""Offline selective sharing and lost provider acknowledgments, with a real Studio store."""
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests import portable_history
from tests.tool_signatures import sign_release
from studio import agent_tools, org_portable_tools, org_expenses, org_store
from studio.agent import Agent
from studio.agent_connector import Studio, Unavailable
from studio.agent_store import digest
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace, native_pool


NOW = 1_800_000_000
QUESTION = "Which package failed?"
EXAMPLES = [dict(input="a crate[zip] @first", output="zip"), dict(input="b crate[second]!next", output="second")]
DRAFT = "Build failed on crate[stdio] source.rs"


class Operator:
    """Synthetic grant, submission and receipt service. Never deduplicates on the caller's behalf."""
    def __init__(self):
        self.posts = []
        self.lookups = 0
        self.approved = None
        self.actual = None
        self.observe = None
        self.interrupt = lambda: None
        self.replies = 0

    def authorize(self, db, actor, checksum, now):
        if actor == "auxpow" and checksum == self.approved:
            return "grant:exact"

    def submit(self, *, text, **binding):
        self.posts.append(text)
        self.actual = dict(binding, state="accepted", reference="published:123", cost_micros=1250000,
                           verified_evidence="self-asserted")
        self.interrupt()
        raise TimeoutError()

    def lookup(self, **binding):
        self.lookups += 1
        return self.observe

    def verify(self, db, receipt):
        return receipt == self.actual

    def verify_outcome(self, db, objective, receipt):
        if objective == org_expenses.objective_id(QUESTION) and receipt == self.actual:
            self.replies += 1
            return "independently-verified:1"


class Connector(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Must stay offline.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = NOW
        self.workspace = seeded_roster.init(self,self.now)
        self.a = Agent.create(self.root / "author", "Bina")
        self.b = Agent.create(self.root / "consumer", "Mika")
        self.operator = Operator()
        self.host = Studio(self.workspace, "auxpow", transport=self.operator,
                           verify_outcome=self.operator.verify_outcome, clock=lambda: self.now)
        self.reader = Studio(self.workspace, "engineering", clock=lambda: self.now)
        self.host.authorize(self.a, kinds=["memory", "result", "publication", "tool"], expires=NOW + 3600)
        self.reader.authorize(self.b, kinds=["read", "use"], expires=NOW + 7200)
        self.a.connect(self.host)
        self.b.connect(self.reader)

    def arm(self):
        goal = self.a.goal(QUESTION, text=DRAFT)
        self.assertEqual(self.a.run(goal=goal)["text"], DRAFT)
        op = self.a.share("publication", goal)
        self.operator.approved = digest({"objective": org_expenses.objective_id(QUESTION), "text": DRAFT})
        return op

    def copies(self):
        archive = self.root / "checkpoint"
        self.a.export(archive)
        return [Agent.restore(self.root / name, archive) for name in ("one", "two")]

    def summary(self):
        with org_store.database(self.workspace) as db:
            return org_expenses.summary(db, org_expenses.objective_id(QUESTION))

    def test_disconnected_queued_writes_and_personal_work_after_restart(self):
        self.a.remember("Do not share other personal notes")
        self.a.disconnect()
        key = self.a.remember("Local crate clue")
        self.a.share("memory", key)
        self.assertEqual(self.a.sync()[0]["state"], "queued")
        goal = self.a.goal(QUESTION, text=DRAFT)
        self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "completed")
        self.assertFalse(self.b.search("crate"))
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.connect(self.host)[0]["state"], "shared")
        self.assertEqual(self.b.retrieve(self.b.search("crate")[0])["text"], "Local crate clue")
        self.assertFalse(self.b.search("other personal"))
        self.assertFalse(self.b.search("stdio"))
        reopened.share("result", goal)
        self.assertEqual(reopened.sync()[0]["state"], "shared")
        self.assertEqual(self.b.retrieve(self.b.search("stdio")[0])["text"], DRAFT)
        self.b.export(self.root / "snapshot")
        self.assertNotIn("Local crate clue", (self.root / "snapshot").read_text())
        self.assertNotIn(DRAFT, (self.root / "snapshot").read_text())

    def test_current_revision_and_explicit_reselection(self):
        key = self.a.remember("Build guidance")
        self.a.share("memory", key)
        self.host.bump(self.a)
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertEqual(self.a.connect(self.host)[0]["state"], "held")
        self.assertFalse(self.b.search("guidance"))
        op = self.a.share("memory", key)
        self.assertEqual(self.a.sync()[0]["state"], "shared")
        item, = self.b.search("guidance")
        self.host.bump(self.a)
        self.assertFalse(self.b.search("guidance"))
        with self.assertRaises(Unavailable):
            self.b.retrieve(item)
        self.a.connect(self.host)
        self.assertEqual(self.a.share("memory", key), op)
        self.assertEqual(self.a.sync()[0]["state"], "shared")
        self.assertEqual(len(self.b.search("guidance")), 1)
        with self.assertRaises(Unavailable):
            self.b.retrieve(item)
        self.assertTrue(self.a.withdraw(op))
        self.a.share("memory", key)
        self.assertEqual(self.a.sync()[0]["state"], "withdrawn")
        self.assertFalse(self.b.search("guidance"))

    def test_expired_or_revoked_session_and_replaced_contributor(self):
        self.a.share("memory", self.a.remember("Kestrel field notes"))
        self.a.sync()
        item, = self.b.search("Kestrel")
        self.now = NOW + 3600
        self.assertFalse(self.b.search("Kestrel"))
        with self.assertRaises(Unavailable):
            self.b.retrieve(item)
        self.now = NOW + 1
        with org_store.database(self.workspace, write=True) as db:
            org_store.retire(db, self.now, org_store.member(db, "auxpow"), "Replacement", True, owner=True)
        self.assertFalse(self.b.search("Kestrel"))
        with self.assertRaises(Unavailable):
            self.a.connect(self.host)
        self.reader.revoke(self.b)
        with self.assertRaises(Unavailable):
            self.b.search("Kestrel")

    def test_owner_grants_are_not_identity_claims(self):
        self.a.export(self.root / "snapshot")
        clone = Agent.restore(self.root / "restored", self.root / "snapshot")
        with self.assertRaises(ValueError):
            clone.share("memory", clone.remember("Private"))
        with self.assertRaises(Unavailable):
            clone.connect(self.reader)
        with self.assertRaises(Unavailable):
            Agent.create(self.root / "impostor", self.a.name, actor=self.a.actor).connect(self.host)
        self.b.share("memory", self.b.remember("Read only"))
        self.assertEqual(self.b.sync()[0]["state"], "held")

    def test_preexisting_archives_do_not_retarget_another_workspace(self):
        self.arm()
        other = seeded_roster.init(self,self.now)
        service = Studio(other, "auxpow", transport=self.operator, clock=lambda: self.now)
        service.authorize(self.a, kinds=["publication"], expires=NOW + 500)
        self.assertEqual(self.a.connect(service)[0]["state"], "held")
        self.assertEqual(self.operator.posts, [])
        self.assertEqual(self.a.connect(self.host)[0]["state"], "unknown")
        self.assertEqual(self.operator.posts, [DRAFT])

    def test_unknown_write_clone_retry_and_receipt_mismatch(self):
        operation = self.arm()
        one, two = self.copies()
        self.assertEqual(one.connect(self.host)[0]["state"], "unknown")
        self.assertEqual(two.connect(self.host)[0]["state"], "unknown")
        self.operator.observe = dict(self.operator.actual, digest="different")
        self.assertEqual(one.sync()[0]["state"], "unknown")
        self.operator.observe = dict(self.operator.actual, cost_micros=0)
        self.assertEqual(two.sync()[0]["state"], "unknown")
        self.assertEqual(self.summary()["outcomes"], 0)
        self.operator.observe = self.operator.actual
        for clone in (one, two, self.a):
            row, = clone.sync()
            self.assertEqual((row["state"], row["operation"]), ("accepted", operation))
            self.assertFalse(clone.sync())
        self.assertEqual(self.operator.posts, [DRAFT])
        self.assertEqual(self.operator.replies, 1)
        summary = self.summary()
        self.assertEqual([summary[k] for k in ("attempts", "charges", "reported_micros", "outcomes")],
                         [1, 1, 1250000, 1])

    def test_process_death_between_delivery_and_commit(self):
        self.arm()
        def interrupted():
            raise SystemExit(31)
        self.operator.interrupt = interrupted
        with self.assertRaises(SystemExit):
            self.a.sync()
        self.assertEqual(self.a.inspect()["selected"][0]["state"], "queued")
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.connect(self.host)[0]["state"], "unknown")
        self.operator.observe = self.operator.actual
        self.assertEqual(reopened.sync()[0]["state"], "accepted")
        self.assertEqual(self.operator.posts, [DRAFT])
        self.assertEqual(self.summary()["outcomes"], 1)

    def test_simultaneous_restores_do_not_dispatch_twice(self):
        self.arm()
        one, two = self.copies()
        claimed, respond = Event(), Event()
        def delay():
            claimed.set()
            respond.wait(5)
        self.operator.interrupt = delay
        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(one.connect, self.host)
            self.assertTrue(claimed.wait(5))
            try:
                self.assertEqual(two.connect(self.host)[0]["state"], "unknown")
            finally:
                respond.set()
            self.assertEqual(first.result(5)[0]["state"], "unknown")
        self.operator.observe = self.operator.actual
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda a: a.sync()[0]["state"], [one, two]))
        self.assertEqual(outcomes, ["accepted", "accepted"])
        self.assertEqual(self.operator.posts, [DRAFT])
        self.assertEqual(self.summary()["attempts"], 1)
        self.assertEqual(self.operator.replies, 1)

    def test_revocation_during_offline_and_after_dispatch(self):
        self.arm()
        self.host.revoke(self.a)
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertEqual(self.operator.posts, [])
        self.host.authorize(self.a, kinds=["publication"], expires=NOW + 3600)
        self.assertEqual(self.a.connect(self.host)[0]["state"], "held")
        self.a.share("publication", self.a.inspect()["goals"][0]["id"])
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.host.revoke(self.a)
        self.operator.observe = self.operator.actual
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertEqual(self.operator.lookups, 0)
        self.host.authorize(self.a, kinds=["publication"], expires=NOW + 3600)
        self.assertEqual(self.a.connect(self.host)[0]["state"], "accepted")
        self.assertEqual(self.operator.posts, [DRAFT])

    def test_publisher_cannot_award_itself_an_outcome(self):
        self.arm()
        self.host.verify_outcome = None
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.operator.observe = self.operator.actual
        self.assertEqual(self.a.sync()[0]["state"], "accepted")
        self.assertEqual(self.summary()["outcomes"], 0)

    def test_content_approval_and_paused_agent(self):
        self.arm()
        self.a.pause()
        self.assertEqual(self.a.sync()[0]["state"], "queued")
        self.a.resume()
        self.operator.approved = "wrong"
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertEqual(self.operator.posts, [])
        self.assertEqual(self.summary()["attempts"], 0)

    def test_withdrawal_during_sync_fences_late_receipt_and_later_selection(self):
        first, later = [self.a.share("memory", self.a.remember(text))
                        for text in ("First crate report", "Later crate report")]
        deliver = self.host.send

        def delayed(*args):
            receipt = deliver(*args)
            self.assertTrue(self.a.withdraw(first))
            self.assertTrue(self.a.withdraw(later))
            return receipt

        with patch.object(self.host, "send", side_effect=delayed) as send:
            reply, = self.a.sync()
            self.assertEqual(send.call_count, 1)
        self.assertEqual(reply["state"], "withdrawn")
        self.assertEqual([r["state"] for r in Agent(self.a.path).inspect()["selected"]],
                         ["withdrawn", "withdrawn"])
        self.assertFalse(self.b.search("crate"))

    def test_offline_cancel_during_receipt_lookup_prevents_send(self):
        key = self.a.share("memory", self.a.remember("Draft crate report"))
        lookup = self.host.withdrawn

        def delayed(*args):
            old = lookup(*args)
            self.assertFalse(Agent(self.a.path).withdraw(key))
            return old

        with patch.object(self.host, "withdrawn", side_effect=delayed), \
                patch.object(self.host, "send", side_effect=AssertionError("Cancelled transfer")):
            self.a.sync()
            self.assertFalse(self.b.search("crate"))
            self.assertEqual(Agent(self.a.path).connect(self.host)[0]["state"], "withdrawn")

    def test_withdrawal_survives_interruption_before_studio_commit(self):
        goal = self.a.goal(QUESTION, text=DRAFT)
        self.a.run(goal=goal)
        key = self.a.share("result", goal)
        self.assertEqual(self.a.sync()[0]["state"], "shared")
        with patch.object(self.host, "withdraw", side_effect=SystemExit(2)):
            with self.assertRaises(SystemExit):
                self.a.withdraw(key)
        self.assertTrue(self.b.search("stdio"))
        self.a = Agent(self.a.path)
        self.assertEqual(self.a.inspect()["selected"][0]["state"], "withdrawing")
        with patch.object(self.host, "withdraw", side_effect=TimeoutError):
            self.assertEqual(self.a.connect(self.host)[0]["state"], "withdrawing")
        self.host.bump(self.a)
        with patch.object(self.host, "send", side_effect=AssertionError("Do not reshare")):
            self.assertEqual(Agent(self.a.path).connect(self.host)[0]["state"], "withdrawn")
        self.assertFalse(self.b.search("stdio"))

    def test_uncertain_publication_cannot_be_cancelled_like_a_share(self):
        key = self.arm()
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.assertFalse(self.a.withdraw(key))
        self.operator.observe = self.operator.actual
        self.assertEqual(Agent(self.a.path).connect(self.host)[0]["state"], "accepted")
        self.assertEqual(self.operator.posts, [DRAFT])

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_studio_fresh_and_restored_queues_cannot_schedule_portable_tests(self):
        tool = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("Studio ran a program")):
            with self.assertRaisesRegex(ValueError, "signed worker"):
                self.a.share("tool", tool["id"], version=tool["version"])
            self.assertFalse(self.a.inspect()["selected"])
            previous = portable_history.select(self.a, tool["id"], version=tool["version"])
            result, = self.a.sync(only=previous)
            self.assertEqual(result["state"], "held")
            self.assertIn("signed worker", result["reason"])
            self.assertFalse(hasattr(self.host, "evaluate_tool"))
            self.assertFalse(self.b._binding.can_use_methods)
            with self.host._db() as db:
                for relation in ("agent_tool_versions", "agent_tool_runs", "agent_tool_decisions", "org_portable_operations"):
                    self.assertEqual(db.execute("SELECT count(*) FROM " + relation).fetchone()[0], 0)
            self.assertTrue(self.a.withdraw(previous))

    def historical_tools(self):
        self.host = portable_history.Studio(self.workspace, "auxpow", clock=lambda: self.now)
        self.reader = portable_history.Studio(self.workspace, "engineering", clock=lambda: self.now)
        self.a.connect(self.host)
        self.b.connect(self.reader)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_offline_withdrawal_prevents_late_or_restored_tool_delivery(self):
        self.historical_tools()
        tool = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        key = portable_history.select(self.a, tool["id"], version=1)
        with patch.object(self.host, "send", side_effect=TimeoutError) as delayed:
            self.assertEqual(self.a.sync()[0]["state"], "unknown")
        old, _ = self.copies()
        reopened = Agent(self.a.path)
        self.assertFalse(reopened.withdraw(key))  # No remote confirmation offline.
        self.assertEqual(reopened.inspect()["selected"][0]["state"], "withdrawing")
        reopened.export(self.root / "cancelled")
        restored = Agent.restore(self.root / "moved", self.root / "cancelled")

        other = seeded_roster.init(self,self.now)
        alternate = Studio(other, "auxpow", clock=lambda: self.now)
        alternate.authorize(restored, kinds=["tool"], expires=NOW + 500)
        self.assertEqual(restored.connect(alternate)[0]["state"], "withdrawing")
        with org_store.database(other) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_portable_operations").fetchone())

        with patch.object(self.host, "send", side_effect=AssertionError("Cancelled transfer")):
            self.assertEqual(restored.connect(self.host), [dict(operation=key, state="withdrawn")])
            self.assertEqual(restored.share("tool", tool["id"], version=1), key)
            self.assertEqual(restored.sync()[0]["state"], "withdrawn")
            self.assertEqual(old.connect(self.host)[0]["state"], "withdrawn")
        self.assertTrue(restored.inspect()["tools"][0]["personal"])
        with patch.object(portable_history, "import_candidate", side_effect=AssertionError("Late delivery")):
            self.assertEqual(self.host.send(*delayed.call_args.args)["state"], "withdrawn")
        with org_store.database(self.workspace) as db:
            record, = db.execute("SELECT state,material,receipt FROM org_portable_operations")
            self.assertEqual(tuple(record), ("withdrawn", "", "{}"))

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_lost_tool_withdrawal_receipt_reconciles_once_for_its_author(self):
        self.historical_tools()
        tool = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        key = portable_history.select(self.a, tool["id"], version=1)
        self.assertEqual(self.a.sync()[0]["review"], "pending")
        withdraw = self.host.withdraw

        def lose(*args):
            self.assertTrue(withdraw(*args))
            raise TimeoutError

        with patch.object(self.host, "withdraw", side_effect=lose):
            with self.assertRaises(TimeoutError):
                self.a.withdraw(key)
        self.assertFalse(self.b.withdraw(key))
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.connect(self.host), [dict(operation=key, state="withdrawn")])
        self.assertTrue(reopened.withdraw(key))
        self.assertFalse(reopened.sync())
        with org_store.database(self.workspace) as db:
            self.assertEqual(db.execute("SELECT state FROM agent_tool_versions").fetchone()[0], "withdrawn")
            self.assertEqual(db.execute(
                "SELECT count(*) FROM agent_tool_decisions WHERE decision='withdraw'").fetchone()[0], 1)

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_transferred_program_needs_an_explicit_check_before_signing(self):
        self.historical_tools()
        created = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        portable_history.select(self.a, created["id"], version=created["version"])
        lead = Agent.create(self.root / "lead", "Mika")
        manager = portable_history.Studio(self.workspace, "protocol", clock=lambda: self.now)
        manager.authorize(lead, kinds=["tool_signoff"], expires=NOW+500)
        session = manager.session(lead.identity)
        cases = [dict(input="b crate[ivy] -", output="ivy"), dict(input="b crate[birch].", output="birch")]
        request = dict(cases=cases, operation="transfer-test", objective=QUESTION)
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("No execution authorized")):
            self.a.sync()
            offered, = manager.tool_reviews(session)
            self.assertEqual(offered["state"], "pending")
            self.assertIsNone(offered["tested"])
            self.assertNotIn("tests", manager.review_source(session, offered)["manifest"])
            with self.assertRaises(Unavailable):
                manager.evaluate_tool(session, offered, **request)
            with self.assertRaises(ValueError):
                manager.decide_tool(session, offered, decision="approve", reason="No independent testing")
        manager.authorize(lead, kinds=["review", "tool_signoff"], expires=NOW+500)
        session = manager.session(lead.identity)
        checked = manager.evaluate_tool(session, offered, **request)
        self.assertTrue(checked["ok"])
        self.assertEqual(manager.tool_decision(session, offered["id"], offered["version"])["decision"], "checked")
        with self.assertRaises(Unavailable):
            manager.evaluate_tool(session, offered, **request)
        with org_store.database(self.workspace) as db:
            runs = db.execute("SELECT actor,phase FROM agent_tool_runs").fetchall()
            self.assertCountEqual([tuple(r) for r in runs], [("protocol","transfer"), ("protocol","review")])
        current, = manager.tool_reviews(session)
        with self.a.store() as private:
            sent = agent_tools.publish(private, self.a.actor, created["id"], created["version"])
        self.assertEqual(current["passed"], len(sent["manifest"]["tests"]))
        self.assertEqual(manager.decide_tool(session,current,decision="reject",reason="Clarify supported input."),
                         "rejected")
        self.assertFalse(manager.tool_reviews(session))
        self.assertFalse(self.b.search("crate"))

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_failed_transfer_stops_before_the_fresh_cases(self):
        self.historical_tools()
        created = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        portable_history.select(self.a, created["id"], version=created["version"])
        self.a.sync()
        lead = Agent.create(self.root / "lead", "Mika")
        manager = portable_history.Studio(self.workspace, "protocol", clock=lambda: self.now)
        manager.authorize(lead, kinds=["review", "tool_signoff"], expires=NOW+500)
        session = manager.session(lead.identity)
        offered, = manager.tool_reviews(session)
        cases = [dict(input="c crate[loam].", output="loam"), dict(input="d crate[sand].", output="sand")]
        real = agent_tools.wasm.run

        def failed_retest(source, contract, values, *, defer_unavailable=False):
            self.assertFalse(defer_unavailable)  # A submitted calibration is an exact attempted review.
            response = real(source, contract, values, defer_unavailable=defer_unavailable)
            response["cases"][0] = {"error": "Submitted example failed."}
            return response

        with patch.object(agent_tools.wasm, "run", side_effect=failed_retest) as ran:
            result = manager.evaluate_tool(session, offered, cases=cases,
                                           operation="failed-retest", objective=QUESTION)
        ran.assert_called_once()
        self.assertFalse(result["ok"])
        self.assertEqual(result["phase"], "transfer")
        self.assertFalse(manager.tool_reviews(session))
        self.assertEqual(manager.tool_decision(session, offered["id"], offered["version"])["decision"], "rejected")
        with org_store.database(self.workspace) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT phase FROM agent_tool_runs")], ["transfer"])
            self.assertIsNone(db.execute("SELECT 1 FROM agent_tool_holdouts").fetchone())
        self.assertFalse(self.b.search("crate"))

    @skipUnless(find_spec("wasmtime"), "Optional tools runtime")
    def test_scoped_tool_review_discovery_and_withdrawal(self):
        self.historical_tools()
        tool = self.a.synthesize("crate", EXAMPLES, objective=QUESTION)
        op = portable_history.select(self.a, tool["id"], version=tool["version"])
        first, second = self.copies()
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("Receipt ran the transfer")):
            receipt, = first.connect(self.host)
            self.assertEqual(second.connect(self.host), [receipt])
        self.assertEqual(receipt["reviewer"], "protocol")
        self.assertEqual(self.b.search("crate"), [])
        tid, version = receipt["id"], receipt["version"]
        with org_store.database(self.workspace, write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0], 0)
            self.assertEqual(org_portable_tools.discover(db, "auxpow", "crate", now=NOW), [])
            reviewed = portable_history.evaluate(db, "protocol", tid, version,
                     [dict(input="c crate[log].rs", output="log"), dict(input="d crate[min] zz", output="min")],
                     objective=QUESTION, request_id="check", now=NOW)
            self.assertTrue(reviewed["ok"])
            sign_release(db, "protocol", tid, version, now=NOW, reason="Verified separately.",registry=org_portable_tools)
        reopened = Agent(self.b.path)
        reopened.connect(self.reader)
        item, = reopened.search("crate")
        observed = reopened.use_shared(item, DRAFT, objective=QUESTION, operation="use:1")
        self.assertEqual(observed["value"], "stdio")
        self.assertEqual(reopened.use_shared(item, DRAFT, objective=QUESTION, operation="use:1"), observed)
        with self.assertRaises(ValueError):
            reopened.use_shared(item, "another input", objective=QUESTION, operation="use:1")
        # The current connector can recover only this exact, authorized receipt.
        current = Agent(self.b.path)
        current.connect(Studio(self.workspace, "engineering", clock=lambda: self.now))
        with patch.object(agent_tools.wasm, "run", side_effect=AssertionError("Studio replayed a program")):
            self.assertEqual(current.use_shared(item, DRAFT, objective=QUESTION, operation="use:1"), observed)
            with self.assertRaisesRegex(ValueError, "No current receipt"):
                current.use_shared(item, DRAFT, objective=QUESTION, operation="fresh")
            with self.assertRaises(ValueError):
                current.use_shared(item, "different", objective=QUESTION, operation="use:1")
        self.assertTrue(first.withdraw(op))
        with self.assertRaises(Unavailable):
            current.use_shared(item, DRAFT, objective=QUESTION, operation="use:1")
        self.assertFalse(reopened.search("crate"))
        with self.assertRaises(Unavailable):
            reopened.use_shared(item, DRAFT, objective=QUESTION, operation="use:2")
        reopened.export(self.root / "consumer-archive")
        self.assertNotIn("stdio", (self.root / "consumer-archive").read_text())


    def test_native_provider_receipt_does_not_duplicate_original_grant_cost(self):
        self.operator.accounted_by_grant = True
        self.arm()
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.operator.observe = self.operator.actual
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        with org_store.database(self.workspace, write=True) as db:
            org_expenses.record(db, NOW, actor="auxpow", kind="publication", usage_ref="operator:1",
                                objective=org_expenses.objective_id(QUESTION), cost_micros=1250000)
        self.operator.actual.update(usage_ref="operator:1")
        receipt, = self.a.sync()
        self.assertEqual([receipt["state"], receipt["usage_ref"]], ["accepted", "operator:1"])
        self.assertEqual(self.operator.posts, [DRAFT])
        summary = self.summary()
        self.assertEqual([summary[k] for k in ("attempts", "charges", "reported_micros", "outcomes")],
                         [1, 1, 1250000, 1])

    def test_refusal_before_native_reservation_needs_no_charge(self):
        self.operator.accounted_by_grant = True
        self.arm()
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.operator.actual.update(state="refused", reference="refused:1")
        self.operator.observe = self.operator.actual
        self.assertEqual(self.a.sync()[0]["state"], "refused")
        self.assertFalse(self.a.sync())
        self.assertEqual(self.summary()["attempts"], 0)
        self.assertEqual(self.summary()["outcomes"], 0)


    def test_workspace_disconnect_midway_preserves_exact_namespace_and_receipt(self):
        op = self.arm()
        replacement = reopen_workspace(self,self.workspace)
        self.assertEqual(replacement.record_namespace,self.workspace.record_namespace)
        self.workspace.pool.close()
        receipt, = self.a.sync()
        self.assertEqual([receipt["operation"], receipt["state"]], [op, "held"])
        self.assertTrue(self.workspace.pool._connections.closed)
        self.assertEqual(self.operator.posts, [])
        goal = self.a.goal(QUESTION, text="Packaging failed on step 3.")
        self.assertEqual(Agent(self.a.path).run(goal=goal)["text"], "Packaging failed on step 3.")
        self.workspace = self.host.workspace = replacement
        self.assertEqual(self.a.connect(self.host)[0]["state"], "unknown")
        self.assertEqual(self.operator.posts, [DRAFT])

    def test_unavailable_workspace_after_a_confirmed_submission_keeps_reconciliation_pending(self):
        operation = self.arm()
        replacement = reopen_workspace(self,self.workspace)
        self.assertEqual(replacement.record_namespace,self.workspace.record_namespace)
        real_submit = self.operator.submit

        def accepted(**params):
            try:
                real_submit(**params)
            except TimeoutError:
                self.workspace.pool.close()
                return self.operator.actual

        with patch.object(self.operator, "submit", side_effect=accepted):
            first, = self.a.sync()
        self.assertEqual((first["operation"], first["state"]), (operation, "unknown"))
        self.assertEqual(self.a.sync()[0]["state"], "unknown")
        self.assertTrue(self.workspace.pool._connections.closed)
        self.workspace = self.host.workspace = replacement
        self.operator.observe = self.operator.actual
        result, = Agent(self.a.path).connect(self.host)
        self.assertEqual((result["operation"], result["state"]), (operation, "accepted"))
        self.assertFalse(self.a.sync())
        self.assertEqual((self.operator.posts, self.operator.lookups), ([DRAFT], 1))
        self.assertEqual(self.summary()["reported_micros"], 1250000)

    def test_failed_destination_switch_never_selects_old_workspace_for_new_material(self):
        with self.assertRaises(Unavailable):
            self.a.connect(self.reader)
        with self.assertRaises(ValueError):
            self.a.share("memory", self.a.remember("For a different audience"))
        self.assertFalse(self.a.connect(self.host))
        self.assertFalse(self.b.search("audience"))


class OfflineWithdrawal(TestCase):
    """The other store can disappear while the independent personal worker stays open."""
    def journey(self, *, postgres):
        root=Path(self.enterContext(TemporaryDirectory()))
        workspace=seeded_roster.init(self,NOW)
        replacement=reopen_workspace(self,workspace)
        self.assertEqual(replacement.record_namespace,workspace.record_namespace)
        if postgres:
            from studio.agent_postgres import Postgres
            from studio.pg_store import Pool
            personal=native_pool(self)
            key=os.urandom(32)
            with personal.connection() as db:
                local_schema=db.execute("SELECT current_schema()").fetchone()[0]
            a=Agent.create(Postgres(personal,"author",key),"Author")
            b=Agent.create(Postgres(personal,"reader",key),"Reader")
            def reopen(agent,slot):
                pool=Pool(personal.fixture_dsn,schema=local_schema)
                self.addCleanup(pool.close)
                return Agent(Postgres(pool,slot,key))
        else:
            a=Agent.create(root/"author","Author")
            b=Agent.create(root/"reader","Reader")
            def reopen(agent,slot):
                return Agent(agent.path)
        offline=workspace.pool.close
        def reconnect():
            return replacement
        def host(space):
            return Studio(space,"auxpow",clock=lambda:NOW)
        def reader(space):
            return Studio(space,"engineering",clock=lambda:NOW)
        source,target=host(workspace),reader(workspace)
        source.authorize(a,kinds=["memory"],expires=NOW+3600)
        target.authorize(b,kinds=["read"],expires=NOW+3600)
        a.connect(source)
        b.connect(target)
        shared=a.share("memory",a.remember("Shared release clue"))
        self.assertEqual(a.sync(),[dict(operation=shared,state="shared")])
        queued=a.share("memory",a.remember("Queued release clue"))
        self.assertEqual(len(b.search("release clue")),1)
        offline()
        for op in (shared,queued):
            self.assertFalse(a.withdraw(op))
        cold=reopen(a,"author")
        self.assertEqual({r["operation"]:r["state"] for r in cold.inspect()["selected"]},
                         {shared:"withdrawing",queued:"withdrawing"})
        goal=cold.goal("Check local work",text="Local work continues.")
        self.assertEqual(cold.run(goal=goal)["state"],"completed")
        workspace=reconnect()
        source,target=host(workspace),reader(workspace)
        with patch.object(source,"send",side_effect=AssertionError("Do not reshare")):
            self.assertEqual(cold.connect(source),[dict(operation=shared,state="withdrawn"),
                                                  dict(operation=queued,state="withdrawn")])
            self.assertFalse(cold.sync())
            self.assertTrue(cold.withdraw(shared))
            self.assertTrue(cold.withdraw(queued))
        b=reopen(b,"reader")
        b.connect(target)
        self.assertFalse(b.search("release clue"))
        with org_store.database(workspace) as db:
            receipts={r[0]:(r[1],r[2]) for r in db.execute("SELECT operation,state,material FROM org_portable_operations")}
            self.assertEqual(receipts,{shared:("withdrawn",""),queued:("withdrawn","")})
        self.assertEqual({r["text"] for r in cold.inspect()["memories"]},
                         {"Shared release clue","Queued release clue"})
        denied=cold.share("memory",cold.remember("New release clue"))
        source.revoke(cold)
        with self.assertRaises(Unavailable):
            cold.withdraw(denied)
        self.assertEqual({r["operation"]:r["state"] for r in cold.inspect()["selected"]}[denied],"withdrawing")

    def test_closed_workspace_pool_leaves_sqlite_actor_withdrawal_pending(self):
        self.journey(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_closed_workspace_pool_leaves_encrypted_actor_withdrawal_pending(self):
        self.journey(postgres=True)
