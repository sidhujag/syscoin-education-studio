"""Actual hosted request parameters and current support for measured route choices."""
from dataclasses import replace
import subprocess
from unittest import TestCase

from tests.tool_signatures import sign_release
from studio import agent_tools, org_primary, org_store as store
from tests import test_agent_tools as examples, test_generated_tool_turn as generated
from tests import test_org_primary as hosted


class Receipts(TestCase):
    def setUp(self):
        popen = subprocess.Popen
        self.h = hosted.Primary()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        generated.allow_engine(self, popen)

    def continuation(self, helper="", *, effort="low", restricted=False):
        h, api = self.h, hosted.worker
        selected = hosted.BASE
        if restricted:
            route = replace(hosted.ALT, provider="openai", model="limited", efforts=("low",))
            h.s.org_routes = route, replace(hosted.ALT, initial=False)
            selected = route.id
        h.j.start(*h.s.org_routes, budget=6)
        h.prefer(selected, effort=effort, lookup=True, delegate=bool(helper))
        if helper:
            alternate = helper == "alternate"
            call = dict(api.PROMPT, route=hosted.ALT.id if alternate else "",
                        effort="medium" if alternate else "low")
            h.f.replies = [api.invocation(call)]
            if not alternate:
                h.f.replies.append(api.answer())
        else:
            h.f.replies = [api.invocation(dict(query="@tools:mine"), name="search_studio")]
        h.f.replies.append(api.http.response(api.END))
        rows = h.f.send(6)
        store.init(h.f.path, h.f.f.now)
        sent = [("openai:"+r["model"], r["reasoning"]["effort"]) for r in h.f.wire()]
        for child in h.j.local:
            sent.insert(1, ("lab:"+child["model"], child["effort"]))
        self.assertEqual(len(sent), 2 + bool(helper))
        self.assertEqual(sent[0], (selected, effort))
        self.assertEqual(sent[-1], sent[0])
        self.assertTrue(all(r["status"] == "completed" and r["charged"] for r in rows))
        history = [(r["route"], r["effort"]) for r in reversed(h.inspect()["recent"])]
        self.assertEqual(history, sent)

    def test_lookup_low(self):
        self.continuation()

    def test_lookup_default(self):
        self.continuation(effort="high")

    def test_lookup_xhigh(self):
        self.continuation(effort="xhigh")

    def test_lookup_low_only(self):
        self.continuation(restricted=True)

    def test_helper_other_provider(self):
        self.continuation("alternate")

    def test_helper_same_model_different_effort(self):
        self.continuation("inherited", effort="xhigh")

    def test_helper_other_provider_low_only_parent(self):
        self.continuation("alternate", restricted=True)

    def test_helper_same_model_low_only(self):
        self.continuation("inherited", restricted=True)

    def check(self, source):
        h, api = self.h, hosted.worker
        h.j.start(hosted.ALT, budget=6)
        checked, previous = hosted.ALT.id, hosted.BASE
        with h.open(True) as db:
            now = h.f.f.now
            def request(key):
                return dict(objective="test", now=now, request_id=key)
            key = agent_tools.synthesize(db, "auxpow", "debug-tools", examples.TRAIN,
                                         purpose="Locate diagnostics", **request("release"))["id"]
            agent_tools.submit(db, "auxpow", key, 1, now=now)
            agent_tools.evaluate(db, "protocol", key, 1, examples.BLIND, **request("evaluate"))
            sign_release(db, "protocol", key, 1, now=now, reason="Verified on independent inputs.")
            answer = api.END["report"]
            if source == "run":
                h.answer = dict(api.END, agent_tool=generated.action(
                    "run", id=key, version=1, value="first{new value}"))
                answer = 'Local tool result "new value"'
            elif source == "read":
                checked, previous = previous, checked
                ref = agent_tools.execute(db, "coordinator", key, 1, "first{"+"a"*1400+"}",
                                          **request("earlier"))["usage_ref"]
                answer = "There are 1400 letters."
                lookup = api.invocation(dict(query="@tools:result:"+ref), name="search_studio")
                h.f.replies = [lookup, api.http.response(dict(api.END, report=answer))]
            question = store.event(db, now, "owner", "message", "Check", "Use debug-tools to locate diagnostics",
                                   peer="coordinator", notify=True)
            org_primary.benchmark(db, "coordinator", question, expected=answer)
        h.prefer(previous)
        h.prefer(checked, scope="next", lookup=source=="read")
        self.assertEqual(h.f.send(6, urgent=False)[-1]["status"], "completed")
        self.assertEqual(h.inspect()["route"], previous)
        h.prefer(checked, scope="measured")
        self.assertEqual(h.inspect()["route"], checked)
        self.assertEqual(sum(c["passed"] for c in h.inspect()["measurements"]), 1)
        with h.open() as db:
            report, pins = db.execute("""SELECT report,receipts FROM org_primary_checks
                    JOIN org_primary_sources USING(question) WHERE question=?""", (question,)).fetchone()
            if source == "catalogue":
                self.assertIn(key, h.calls[0]["prompt"])
                self.assertEqual(pins, "[]")
            else:
                self.assertIn("wasm:", pins)
            self.assertNotIn(answer, pins)
        return key, report, answer

    def revoke(self, key):
        with self.h.open(True) as db:
            agent_tools.withdraw(db, "protocol", key, 1, now=self.h.f.f.now, reason="Recheck parser.")

    def withdrawn(self, source):
        h = self.h
        key, report, answer = self.check(source)
        self.revoke(key)
        store.init(h.f.path, h.f.f.now)
        self.assertEqual(h.inspect()["route"], hosted.ALT.id if source=="read" else hosted.BASE)
        self.assertFalse(any(row["checked"] for row in h.inspect()["measurements"]))
        with h.open() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?", (report,)).fetchone()[0], answer)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0], 1)
        with self.assertRaises(ValueError):
            h.prefer(hosted.BASE if source=="read" else hosted.ALT.id, scope="measured")

    def test_direct_execution_without_current_evidence_is_historical(self):
        self.withdrawn("run")

    def test_charges_include_new_tool_execution_even_after_withdrawal(self):
        from studio import org_expenses
        key, _, _ = self.check("run")
        stats, = self.h.inspect()["measurements"]
        self.assertEqual((stats["charges"], stats["charged_calls"], stats["missing_prices"]), (2, 1, 2))
        with self.h.open(True) as db:
            refs = list(db.execute("SELECT charge_ref,kind FROM org_cost_usage WHERE actor='coordinator'"))
            self.assertEqual(len(refs), 2)
            for ref, kind in refs:
                org_expenses.settle(db, self.h.f.f.now, ref, 75 if kind == "tools" else 25)
        self.revoke(key)
        store.init(self.h.f.path, self.h.f.f.now)
        stats, = self.h.inspect()["measurements"]
        self.assertEqual((stats["checked"], stats["per_delivery_micros"]), (0, 100))

    def test_recalled_result_does_not_charge_an_old_tool_execution_again(self):
        self.check("read")
        stats, = self.h.inspect()["measurements"]
        self.assertEqual((stats["charges"], stats["charged_calls"]), (2, 2))

    def test_explicit_result_lookup_loses_support_after_withdrawal(self):
        self.withdrawn("read")

    def test_independent_answer_survives_withdrawal_of_an_unused_tool(self):
        key, _, _ = self.check("catalogue")
        self.revoke(key)
        store.init(self.h.f.path, self.h.f.f.now)
        self.assertEqual(self.h.inspect()["route"], hosted.ALT.id)

    def test_previously_unpinned_results_cannot_prove_current_support(self):
        self.check("run")
        with self.h.open(True) as db:
            db.execute("DROP TABLE org_primary_sources")
        store.init(self.h.f.path, self.h.f.f.now)
        self.assertEqual(self.h.inspect()["route"], hosted.BASE)
        with self.h.open() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_primary_checks").fetchone()[0], 1)

    def test_missing_or_malformed_provenance_never_counts_as_an_independent_answer(self):
        h = self.h
        self.check("run")
        with h.open(True) as db:
            db.execute("DELETE FROM agent_tool_runs WHERE phase='run'")
        self.assertEqual(h.inspect()["route"], hosted.BASE)
        for value in ("{}", "null", "[[]]", "broken"):
            with h.open(True) as db:
                db.execute("UPDATE org_primary_sources SET receipts=?", (value,))
            self.assertEqual(h.inspect()["route"], hosted.BASE)

    def test_measured_route_changes_while_the_next_request_is_in_flight(self):
        h = self.h
        key, _, _ = self.check("run")
        h.answer = hosted.worker.END
        h.change = lambda: self.revoke(key)
        row = h.send()
        self.assertEqual((row["status"],row["charged"]), ("interrupted",1))
        self.assertEqual(h.inspect()["route"], hosted.BASE)
