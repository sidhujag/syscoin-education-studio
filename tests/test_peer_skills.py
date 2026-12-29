"""Signed skill review and continued access through the existing peer board."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_skill, agent_wasm, org_expenses, org_peer_methods
from studio.agent_peers import Client
from tests import peer_reviews
from tests.peer_workspace import peer_workspace
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import HTTPStatusError, need, recipe, records


def skill(*parts):
    return agent_skill.compose(name="Double check", purpose="Verify a value",
                               instructions="Confirm the selected value against the original.", components=parts)


class PeerSkills(TestCase):
    def setUp(self):
        self.w = self.enterContext(peer_workspace())
        self.a, self.b = (Client(agent,self.w.transport) for agent in self.w.agents)
        self.manager, self.head = self.w.leads["engineering"].work, self.w.founder.work
        self.ga, self.gb = self.a.sync()["grant"], self.b.sync()["grant"]
        self.root = self.a.publish(need(),grant=self.ga,operation="root")["id"]

    def submit(self, artifact, operation, *, root=None, **fields):
        item = dict(recipe(root or self.root),format="tool",artifact=artifact,**fields)
        return self.a.publish(item,grant=self.ga,operation=operation)

    def review(self, client, entry, operation, cases=None):
        page = client.sync()
        return client.review_tool(records(page)[entry],grant=page["grant"],operation=operation,
                                  decision="evaluate" if cases else "approve",cases=cases,
                                  reason="Checked the examples and current version.")

    def receipt(self, entry):
        with self.w.db() as db:
            row, = db.execute("SELECT result FROM agent_tool_runs WHERE tool=%s AND phase='peer_review'",
                              (org_peer_methods.key(entry),)).fetchall()
            return json.loads(row[0])

    def test_guidance_requires_independent_worked_examples_and_final_approval(self):
        public = skill()
        team = self.a.publish(need(audience="team"),grant=self.ga,operation="team")["id"]
        with self.assertRaises(HTTPStatusError):
            self.submit(public,"skip",root=team)
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Guidance is never executed")):
            draft = self.submit(public,"share")
            entry = draft["id"]
            self.assertEqual(draft["state"],"pending")
            self.assertNotIn(entry,records(self.b.sync()))
            with self.assertRaises(HTTPStatusError):
                self.b.fetch(entry,grant=self.gb)
            worked = [dict(c, observed=c["output"]) for c in peer_reviews.COPY]
            for i, bad in enumerate([peer_reviews.COPY,worked[:1],worked[:1]*2]):
                with self.assertRaises(HTTPStatusError):
                    self.review(self.manager,entry,f"invalid-{i}",bad)
            with patch.object(org_expenses,"record",side_effect=AssertionError("No runner charge")):
                self.assertEqual(self.review(self.manager,entry,"check",worked)["state"],"checked")
            result = self.receipt(entry)
            self.assertEqual((result["assessment"],result["passed"],result["fuel"],result["elapsed_ns"]),
                             ("examples",2,0,0))
            self.assertEqual((result["calls"],result["executions"]),(0,0))
            self.assertNotIn("module_sha256",result)
            self.assertEqual(self.review(self.manager,entry,"endorse")["state"],"checked")
            self.assertNotIn(entry,records(self.b.sync()))
            card = records(self.head.sync())[entry]["review"]
            self.assertTrue(card["skill"])
            self.assertEqual(card["evaluation"]["assessment"],"examples")
            self.assertEqual(self.review(self.head,entry,"approve")["state"],"active")
            shared = self.b.fetch(entry,grant=self.gb)
            self.assertTrue(shared["record"]["skill"])
            self.assertEqual(shared["artifact"],public)

    def test_pinned_public_chain_and_withdrawal_during_another_review(self):
        root = self.b.publish(need(),grant=self.gb,operation="other-root")["id"]
        key = self.submit(echo(),"tool",root=root)["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db,self.w.now,key)
        part = self.a.fetch(key,grant=self.ga)
        self.assertNotIn("skill",part["record"])
        chain = skill(part,part)
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Inspection is read only")):
            entry = self.submit(chain,"share")["id"]
            page = self.manager.sync()
            card = records(page)[entry]
            self.assertEqual(self.manager.review_source(card,grant=page["grant"])["artifact"],chain)
            self.assertNotIn(entry,records(self.b.sync()))
        self.assertEqual(self.review(self.manager,entry,"check",peer_reviews.COPY)["state"],"checked")
        result = self.receipt(entry)
        self.assertEqual((result["calls"],result["executions"],result["passed"]),(2,4,2))
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Only explicit checks run")):
            self.review(self.manager,entry,"endorse")
            self.review(self.head,entry,"approve")
            shared = self.b.fetch(entry,grant=self.gb)
            self.assertEqual(shared["artifact"],chain)
            self.assertNotIn("source",shared["artifact"])
            nested = {k:shared["record"][k] for k in ("id","version","fingerprint")}
            with self.assertRaises(HTTPStatusError):
                self.submit(dict(chain,steps=[nested]),"nested")
            other = self.submit(skill(part),"other")["id"]
            page = self.manager.sync()
            offer = records(page)[other]
            self.a.withdraw(key,grant=self.ga,operation="retire")
            self.assertEqual(records(self.b.sync())[entry]["state"],"held")
            self.assertNotIn(other,records(self.manager.sync()))
            self.assertEqual(records(self.a.sync())[other]["state"],"held")
            with self.assertRaises(HTTPStatusError):
                self.b.fetch(entry,grant=self.gb)
            with self.assertRaises(HTTPStatusError):
                self.manager.review_tool(offer,grant=page["grant"],operation="late",
                                         decision="evaluate",cases=peer_reviews.COPY)
            with self.assertRaises(HTTPStatusError):
                self.submit(skill(part),"stale")

    def test_only_current_reviewed_public_versions_can_be_steps(self):
        team = self.a.publish(need(audience="team"),grant=self.ga,operation="team")["id"]
        private = self.submit(echo(),"private",root=team)
        self.assertEqual(private["state"],"active")
        key = self.submit(echo(),"tool")["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db,self.w.now,key)
        part = self.a.fetch(key,grant=self.ga)
        chain = skill(part)
        pin, = chain["steps"]
        for i, change in enumerate([dict(id=private["id"]),dict(version=2),dict(fingerprint="0"*64)]):
            with self.assertRaises(HTTPStatusError):
                self.submit(dict(chain,steps=[dict(pin,**change)]),f"invalid-{i}")
        with self.assertRaises(HTTPStatusError):
            self.submit(chain,"self-retire",replaces=key)
        pending = self.submit(chain,"share")["id"]
        self.review(self.manager,pending,"check",peer_reviews.COPY)
        self.review(self.manager,pending,"endorse")
        page = self.head.sync()
        offer = records(page)[pending]
        revised = dict(echo(),source=echo()["source"].replace("(module","(module\n ",1))
        newer = self.submit(revised,"replace",replaces=key)["id"]
        self.assertEqual(self.head.review_source(offer,grant=page["grant"])["artifact"],chain)
        with self.w.db(write=True) as db:
            peer_reviews.review(db,self.w.now,newer)
        with self.assertRaises(HTTPStatusError):
            self.head.review_tool(offer,grant=page["grant"],operation="late",
                                  decision="approve",reason="The old tool was replaced.")
        self.assertEqual(records(self.a.sync())[pending]["state"],"held")
        fresh = self.a.fetch(newer,grant=self.ga)
        self.assertEqual(fresh["record"]["version"],2)
        self.assertEqual(self.submit(skill(fresh),"updated")["state"],"pending")

    def test_restricted_maker_cannot_reuse_prior_tool_access(self):
        key = self.submit(echo(),"tool")["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db,self.w.now,key)
        part = self.a.fetch(key,grant=self.ga)
        event, = self.manager.overview()["events"]
        self.manager.restrict(event["id"],operation="hold",reason="Review the current method.")
        with self.assertRaises(HTTPStatusError):
            self.submit(skill(part),"after-hold")
        self.assertNotIn("skill",records(self.a.sync())[key])
