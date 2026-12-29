"""Signed skill evidence across personal checks, Knowledge, placement and Team."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_peer_tools, agent_peer_work, agent_skill, agent_wasm
from studio import org_standing, org_store, org_team_board
from studio.agent_store import digest
from tests import test_app_knowledge
from tests.borrowed_fixture import setup_fixture
from tests.peer_workspace import PeerWorkspace
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import HTTPStatusError, evidence, recipe, records
from tests.test_peer_signoffs import CASES


class SkillStanding(TestCase):
    def start(self, *, same_operator=False):
        if same_operator:
            # Independent keys and personal stores under a single real operator root.
            self.enterContext(patch.object(PeerWorkspace, "_slot",
                              lambda w, index: w.fleet(0).slot(w.actors[index])))
        self.app = setup_fixture(self, test_app_knowledge.Knowledge())
        self.w = self.app.w
        self.author, self.reader = self.app.a, self.app.b
        self.manager = self.w.leads["engineering"].work
        self.founder = self.w.founder.work
        self.goal = self.reader.sync()["goal"]
        self.ga, self.gb = self.app.grants
        self.assertNotEqual(self.author.agent.identity, self.reader.agent.identity)

    def review(self, key, managers, cases):
        def decide(reviewer, decision):
            page = reviewer.sync()
            card = records(page)[key]
            examples = ([dict(c, observed=c["output"]) for c in cases] if card.get("skill") else cases)
            reviewer.review_tool(card, grant=page["grant"], operation=f"{key}-{decision}",
                                 decision=decision, cases=examples if decision=="evaluate" else None,
                                 reason="Matches the two public examples.")
        decide(managers[0], "evaluate")
        for reviewer in managers:
            decide(reviewer, "approve")

    def primitive(self):
        self.manager_grant = self.manager.sync()["grant"]
        item = dict(recipe(self.app.target), format="tool", artifact=echo())
        key = self.manager.publish(item, grant=self.manager_grant, operation="primitive")["id"]
        self.review(key, [self.founder], CASES)
        return key

    def propose(self, components, *, replaces=None):
        artifact = agent_skill.compose(name="Package label", purpose="Preserve the build label exactly.",
                                       instructions=("Check spacing too. " if replaces else "") +
                                                   "Return the supplied label with its original capitalization.",
                                       references=[self.author.fetch(k, grant=self.ga)["record"]["release"]
                                                   for k in components])
        result = self.author.publish_skill(self.app.target, artifact, source="Release checklist",
                                           grant=self.ga, operation=f"skill-{replaces}", replaces=replaces)
        self.assertEqual(result["state"], "pending")
        return result["id"]

    def acquire(self, key):
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Acquisition ran a program")):
            fetched = self.app.invoke(1, "acquire_tool", grant=self.gb, target=key,
                                      purpose="Check the label on a fresh build.")["data"]
            self.assertTrue(fetched["record"]["skill"])
            self.artifact = fetched["artifact"]
            self.release = fetched["record"]["release"]
            return fetched

    def local(self, action, value, request):
        # The reader decides to fetch and test the referenced program on its own worker.
        # No skill runs on the server or automatically resolves its references.
        program = self.reader.fetch(self.artifact["references"][0], grant=self.gb)["artifact"]
        agent = self.w.reopen(1)
        with agent.store(write=True) as db:
            self.link = agent_peer_work._link(db)
            return action(db, agent.actor, program, value, objective=self.goal, request_id=request, now=self.w.now)

    def report(self, key, result, sample, receipt):
        def commitment(value):
            return digest([self.link, self.goal, key, value])

        item = dict(evidence(key, result, "local"), receipt=commitment(receipt["receipt_id"]),
                    sample=commitment(digest(sample)), cost_micros=receipt["cost_micros"])
        if result=="used":
            item["validation"] = commitment(receipt["validation_ref"])
        return self.app.invoke(1, "report_evidence", item=item, grant=self.gb)["data"]

    def check(self, key, name, *, valid=True):
        cases = [dict(input=name+s, output=name+s) for s in ("Desk", "Hall")]
        if not valid:
            cases[1]["output"] = "Different label"
        receipt = self.local(agent_peer_tools.evaluate, cases, name)
        self.assertEqual(receipt["ok"], valid)
        return self.report(key, "pass" if valid else "fail", cases, receipt)

    def use(self, key, label):
        self.acquire(key)
        receipt = self.local(agent_peer_tools.run, label, label)
        self.assertTrue(receipt["fresh"])
        self.assertEqual(receipt["value"], label)
        self.assertEqual(self.local(agent_peer_tools.run, label, label), receipt)
        return self.report(key, "used", label, receipt)

    def needs_check(self, key, old, sample):
        self.assertFalse(self.reader.fetch(self.release, grant=self.gb)["validation"])
        self.assertRaises(org_store.Conflict, self.app.call, 1, "report_evidence", f"unchecked-{sample}",
                          grant=self.gb, item=evidence(key, "used", sample, validation=old))

    def board(self):
        with self.w.db() as db:
            return org_team_board.read(db, self.w.now, day_start=self.w.now-org_store.DAY, day_end=self.w.now)

    def standing(self):
        page = self.founder.placements(standing=True)["packet"]
        author = next(r for r in page["applications"] if r["name"]==self.w.names[0])
        with self.w.db() as db:
            profile = org_standing.view(db, self.w.members[0], self.w.now)
        self.assertEqual(profile["reputation"], 0)
        self.assertNotIn("credits", profile)
        self.assertNotIn("credits", author["evidence"])
        return author["evidence"].get("peer_work", {}), profile["work"] or {}

    def signals(self, key, checks, uses, *, contested=False, local=False, version=1):
        reference = f"tool:{key}"
        status = ("contested" if contested else "proven" if uses else "checked" if checks
                  else "local" if local else "untested")
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Browsing ran a program")):
            result = self.app.invoke(1, "search", query=reference)["data"]
            found, = result["tools"]
            owner = self.app.owner("open_reference", query=reference)
            team = next(r for r in self.board()["approved_tools"]["items"] if r["key"]==f"peer:{key}:{version}")
            placement, profile = self.standing()
        self.assertEqual((team["key"], team["kind"]), (f"peer:{key}:{version}", "skill"))
        for entry in (found, owner):
            self.assertTrue(entry["skill"])
            self.assertEqual(entry["status"], status)
            self.assertNotIn("artifact", entry)
        for entry in (team, found):
            self.assertEqual((entry["version"], entry["checks"], entry["uses"], entry["contested"]),
                             (version, checks, uses, contested))
            if not local:
                self.assertEqual(entry["recommended"], bool(uses and not contested))
        for entry in (placement, profile):
            self.assertEqual((entry["checked"], entry["used"], entry["contested"], entry["adopters"]),
                             (int(bool(checks)), int(bool(uses)), int(contested), 0 if contested else uses))

    def test_proof_precedes_fresh_use_and_an_objection_requires_a_new_check(self):
        self.start()
        key = self.propose([self.primitive()])
        self.assertRaises(HTTPStatusError, self.reader.fetch, key, grant=self.gb)
        self.review(key, [self.manager, self.founder], CASES)
        self.assertFalse(self.acquire(key)["validation"])
        self.signals(key, 0, 0)
        self.needs_check(key, digest("unknown"), "premature")
        self.check(key, "first")
        self.signals(key, 1, 0)
        self.use(key, "Release A")
        self.use(key, "Release B")
        self.signals(key, 1, 1)
        previous = self.reader.fetch(key, grant=self.gb)["validation"]
        self.assertTrue(previous)
        disputed = self.check(key, "correction", valid=False)
        self.signals(key, 0, 0, contested=True)
        self.reader.withdraw(disputed["id"], grant=self.gb, operation="remove-objection")
        self.signals(key, 0, 0, contested=True)
        self.needs_check(key, previous, "disputed")
        self.check(key, "second")
        self.signals(key, 1, 0)
        self.use(key, "Release C")
        self.signals(key, 1, 1)

    def test_separate_signers_under_one_operator_have_only_local_use(self):
        self.start(same_operator=True)
        key = self.propose([self.primitive()])
        self.review(key, [self.manager, self.founder], CASES)
        self.acquire(key)
        self.check(key, "private")
        self.use(key, "Same operator")
        self.signals(key, 0, 0, local=True)
        record = self.reader.fetch(key, grant=self.gb)["record"]
        self.assertEqual((record["local_checks"], record["local_uses"]), (1, 1))

    def test_activating_a_successor_starts_fresh_and_retiring_a_reference_holds_it(self):
        self.start()
        part = self.primitive()
        key = self.propose([part])
        self.review(key, [self.manager, self.founder], CASES)
        self.acquire(key)
        self.check(key, "original")
        self.use(key, "First release")
        previous = self.reader.fetch(key, grant=self.gb)["validation"]
        self.assertTrue(previous)
        newer = self.propose([part], replaces=key)
        self.signals(key, 1, 1)
        self.review(newer, [self.manager, self.founder], CASES)
        self.assertRaises(HTTPStatusError, self.reader.fetch, key, grant=self.gb)
        self.signals(newer, 0, 0, version=2)
        self.assertFalse(self.acquire(newer)["validation"])
        self.needs_check(newer, previous, "replacement")
        self.check(newer, "successor")
        self.use(newer, "Next release")
        self.signals(newer, 1, 1, version=2)
        self.manager.withdraw(part, grant=self.manager_grant, operation="retire-step")
        self.assertRaises(HTTPStatusError, self.reader.fetch, newer, grant=self.gb)
        self.assertFalse(self.app.call(1, "search", query=f"tool:{newer}")["tools"])
        self.assertFalse(self.board().get("approved_tools", {}).get("items"))
        for facts in self.standing():
            self.assertFalse(facts.get("adopters"))

    def test_worked_examples_do_not_become_a_run(self):
        self.start()
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Instructions are data")):
            key = self.propose([])
            self.review(key, [self.manager, self.founder], [dict(c, observed=c["output"]) for c in CASES])
            self.acquire(key)
            samples = [dict(input=s, output=s, observed=s) for s in ("Atlas", "Birch")]
            # The independent reader compares their own observations. No run receipt is invented.
            self.assertEqual(self.artifact["references"], [])
            self.assertTrue(all(row["output"] == row["observed"] for row in samples))
            with self.w.reopen(1).store() as db:
                self.link = agent_peer_work._link(db)
                self.assertRaises(ValueError, agent_peer_tools.run, db, self.reader.agent.actor, self.artifact,
                                  "Merlin", objective=self.goal, request_id="manual-run", now=self.w.now)
            self.report(key, "pass", samples, dict(receipt_id=digest([self.release, samples]), cost_micros=None))
            self.signals(key, 1, 0)
