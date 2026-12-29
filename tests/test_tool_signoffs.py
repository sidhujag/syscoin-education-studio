"""Review decisions come from the actual roster. No live services or providers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import portable_history
from studio import agent_tools, org_portable_tools as tools, org_skills as skills, org_store as store, org_tool_review
from studio.agent import Agent
from tests.portable_history import Studio
from tests import numeric_history as history
from tests.test_agent_tools import NOW, TRAIN, BLIND
from tests.test_org_skills import apply, PROPOSE
from tests import seeded_roster


class Signatures(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = seeded_roster.init(self, NOW)
        with self.write() as db:
            one = store.hire(db, NOW, store.member(db, "protocol"), "manager")
            two = store.hire(db, NOW, store.member(db, one), "manager")
            self.author = store.hire(db, NOW, store.member(db, two), "staff")
        self.route = (two, one, "protocol", "engineering", "coordinator")
        self.local = Agent.create(self.root/"author.db", "Local author", actor=self.author)
        self.host = Studio(self.path, self.author, clock=lambda:NOW)
        self.host.authorize(self.local, kinds=["tool"], expires=NOW+500)
        self.local.connect(self.host)

    def write(self):
        return store.database(self.path, write=True)

    def prepare(self, revision=1, *, evaluate=True):
        # Author and private implementation remain on a distinct local store.
        # The trusted Studio adapter receives only the exact selected tool,
        # then exposes its own independent review on the current roster.
        v = self.local.synthesize("Sensor", TRAIN, purpose="Read a typed entry",
                                  objective="measurement", request_id="make-"+str(revision))
        self.assertTrue(v["ok"])
        self.assertEqual(v["version"], revision)
        operation = portable_history.select(self.local, v["id"],version=revision)
        receipt, = self.local.sync(only=operation)
        self.assertEqual((receipt["state"],receipt["review"],receipt["reviewer"]),("shared","pending",self.route[0]))
        self.assertEqual(receipt["version"],revision)
        key = receipt["id"]
        with self.write() as db:
            # Transfer merely stages the submitted source; no receiving
            # execution or independently signed approval exists beforehand.
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE tool=%s AND version=%s",
                                        (key,revision)).fetchone())
            if evaluate:
                tests = [dict(row, input=str(revision)+row["input"]) for row in BLIND]
                checked = portable_history.evaluate(db, self.route[0], key, revision, tests,
                                         objective="measurement", request_id="check-"+str(revision), now=NOW)
                self.assertTrue(checked["ok"])
        return key

    def shared(self, db):
        return tools.discover(db, "marketing", "Sensor", now=NOW, shared_only=True)

    def test_all_levels_review_in_order_and_last_decision_alone_publishes(self):
        key = self.prepare()
        for n,actor in enumerate(self.route):
            with self.write() as db:
                self.assertFalse(self.shared(db))
                card, = tools.versions(db, actor, review=True, now=NOW)
                self.assertEqual(card["awaiting"], actor)
                self.assertNotIn("gamma", str(card))
                for other in (self.author, "marketing", *self.route):
                    if other == actor:
                        continue
                    self.assertFalse(tools.versions(db, other, review=True, now=NOW))
                    with self.assertRaises(ValueError):
                        tools.approve(db, other, key, 1, now=NOW, reason="Out of order")
                tools.approve(db, actor, key, 1, now=NOW, reason="Reviewed the candidate")
                with self.assertRaises(ValueError):
                    tools.approve(db, actor, key, 1, now=NOW, reason="Late retry")
                self.assertEqual(bool(self.shared(db)), n == len(self.route)-1)
        with self.write() as db:
            receipt = portable_history.execute(db, "marketing", key, 1, "t|first{blue}!",
                                    objective="read", request_id="sample", now=NOW)
            self.assertEqual(receipt["value"], "blue")
            self.assertEqual([r[0] for r in db.execute("""SELECT actor FROM agent_tool_decisions
                    WHERE tool=%s AND decision IN ('endorse','approve') ORDER BY id""",(key,))],
                             list(self.route))

    def test_request_changes_preserves_last_release_and_restarts_at_first_reviewer(self):
        key = self.prepare()
        with self.write() as db:
            for actor in self.route:
                tools.approve(db, actor, key, 1, now=NOW, reason="Reviewed examples and scope")
        self.assertEqual(self.prepare(2),key)
        with self.write() as db:
            tools.approve(db, self.route[0], key, 2, now=NOW, reason="Verified the correction")
            tools.reject(db, self.route[1], key, 2, now=NOW, reason="Clarify units")
            self.assertEqual(self.shared(db)[0]["version"], 1)
            self.assertEqual(tools.versions(db, self.author, now=NOW)[0]["revision_request"],"Clarify units")
        self.assertEqual(self.prepare(3),key)
        with self.write() as db:
            self.assertEqual(self.shared(db)[0]["version"], 1)
            with self.assertRaises(ValueError):
                tools.approve(db, self.route[1], key, 3, now=NOW, reason="Missing new sign-off")

    def test_author_and_reviewer_agree_which_version_can_be_signed(self):
        key = self.prepare()
        with self.write() as db:
            tools.approve(db, self.route[0], key, 1, now=NOW, reason="Verified")
        self.assertEqual(self.prepare(2),key)
        with self.write() as db:
            newest, old = tools.versions(db, self.author, now=NOW)
            self.assertNotIn("awaiting",old)
            self.assertTrue(old["review_closed"])
            self.assertNotIn("review_changed", old)
            self.assertEqual(newest["awaiting"],self.route[0])
            self.assertFalse(tools.versions(db, self.route[1], review=True, now=NOW))
            self.assertEqual([v["version"] for v in tools.versions(
                db, self.route[0], review=True, now=NOW)], [2])

    def test_an_ancestor_change_holds_approval_and_use_even_if_tester_unchanged(self):
        for completed in (False,True):
            with self.subTest(completed=completed):
                key = self.prepare(2 if completed else 1)
                with self.write() as db:
                    self._ancestor_change(db,key,completed)

    def _ancestor_change(self,db,key,completed):
        for actor in self.route if completed else self.route[:1]:
            tools.approve(db, actor, key, 2 if completed else 1, now=NOW, reason="Reviewed")
        db.execute("UPDATE org_members SET parent_id='engineering' WHERE id=%s", (self.route[1],))
        self.assertFalse(self.shared(db))
        if not completed:
            self.assertTrue(tools.versions(db, self.author, now=NOW)[0]["review_changed"])
            with self.assertRaises(ValueError):
                tools.approve(db,self.route[1],key,1,now=NOW,reason="Stale")
            tools.withdraw(db,self.author,key,1,now=NOW,reason="Replacement")
        db.execute("UPDATE org_members SET parent_id='protocol' WHERE id=%s", (self.route[1],))

    def test_studio_calculations_follow_same_chain_and_never_expose_private_examples(self):
        with self.write() as db:
            self.assertIn("awaits", apply(db,self.author,**dict(PROPOSE,action="propose_studio")))
            self.assertIn("passed", apply(db,self.route[0],action="test",id=1,revision=1,
                                         example=[3,10,7],expected=7))
        for i,actor in enumerate(self.route):
            with self.write() as db:
                self.assertIn(actor,skills.due(db,NOW))
                self.assertFalse(skills.discover(db, "marketing", PROPOSE["intent"], NOW))
                if i:
                    with self.assertRaises(ValueError):
                        history.adopt(db,self.route[0],NOW,1,1,"promote_studio","Replay")
                if actor!="coordinator":
                    with self.assertRaises(ValueError):
                        history.adopt(db,"coordinator",NOW,1,1,"promote_studio","Skip")
                history.adopt(db,actor,NOW,1,1,"promote_studio","Reviewed")
        with self.write() as db:
            self.assertTrue(skills.discover(db, "marketing", PROPOSE["intent"], NOW))

    def test_rollback_restores_a_team_calculation_without_restoring_wider_access(self):
        with self.write() as db:
            author = "engineering"
            manager, = org_tool_review.path(db, author)
            for revision, scope in ((1, "_studio"), (2, "")):
                proposal = dict(PROPOSE, action="propose"+scope, id=revision-1, revision=revision-1)
                self.assertIn("awaits", apply(db,author,**proposal))
                self.assertIn("passed", apply(db,manager,action="test",id=1,revision=revision,
                                             example=[3,10,7],expected=7))
                history.adopt(db,manager,NOW,1,revision,"promote"+scope,"Verified")
                if revision == 1:
                    history.adopt(db,author,NOW,1,1,"withdraw_studio","Keep for our team.")
            reply = history.adopt(db,manager,NOW,1,2,"rollback","Use the original method.")
            self.assertIn("rolled back to v1", reply)
            self.assertTrue(skills.discover(db,"rpc",PROPOSE["intent"],NOW))
            self.assertFalse(skills.discover(db,"marketing",PROPOSE["intent"],NOW))

    def test_rollback_cannot_reactivate_a_calculation_missing_a_signature(self):
        with self.write() as db:
            for revision in (1, 2):
                if revision == 2:
                    db.execute("UPDATE org_members SET parent_id='engineering' WHERE id=%s", (self.route[1],))
                proposal = dict(PROPOSE,action="propose_studio",id=revision-1,revision=revision-1)
                self.assertIn("awaits", apply(db,self.author,**proposal))
                self.assertIn("passed", apply(db,self.route[0],action="test",id=1,revision=revision,
                                             example=[3,10,7],expected=7))
                for manager in org_tool_review.path(db, self.author):
                    history.adopt(db,manager,NOW,1,revision,"promote_studio","Verified")
                self.assertTrue(skills.discover(db,"marketing",PROPOSE["intent"],NOW))
            reply = history.adopt(db,self.route[0],NOW,1,2,"rollback","Review again")
            self.assertIn("disabled",reply)
        with self.write() as db:
            self.assertEqual(db.execute("SELECT active FROM org_skills WHERE id=1").fetchone()[0], 0)

    def connect(self, actor, *rights):
        local = Agent.create(self.root / (actor + ".db"), actor, actor=actor)
        host = Studio(self.path, actor, clock=lambda: NOW)
        host.authorize(local, kinds=rights, expires=NOW+500)
        return host, local, host.session(local.identity)

    def test_a_review_grant_cannot_publish_and_only_the_current_manager_can_inspect(self):
        from studio.client_connector import Unavailable
        key = self.prepare(evaluate=False)
        checker, person, binding = self.connect(self.route[0], "review")
        with self.assertRaises(Unavailable):
            checker.tool_reviews(binding)
        checker.authorize(person, kinds=["tool_signoff"], expires=NOW+500)
        with self.assertRaises(Unavailable):
            checker.tool_reviews(binding)
        refreshed = checker.session(person.identity)
        card, = checker.tool_reviews(refreshed)
        entry = checker.review_source(refreshed, card)
        self.assertEqual(entry["digest"], card["digest"])
        self.assertIn("source", entry["manifest"])
        self.assertNotIn("tests", entry["manifest"])
        self.assertNotIn("gamma", str(entry))
        tests=[dict(row,input="1"+row["input"]) for row in BLIND]
        with self.assertRaises(Unavailable):
            checker.evaluate_tool(refreshed,card,cases=tests,operation="check-1",objective="measurement")
        with self.assertRaises(ValueError):
            checker.decide_tool(refreshed,card,decision="approve",reason="Missing independent result")
        checker.authorize(person,kinds=["review","tool_signoff"],expires=NOW+500)
        tested=checker.session(person.identity)
        self.assertTrue(checker.evaluate_tool(tested,card,cases=tests,operation="check-1",
                                              objective="measurement")["ok"])
        checker.authorize(person,kinds=["tool_signoff"],expires=NOW+500)
        refreshed=checker.session(person.identity)
        card,=checker.tool_reviews(refreshed)
        last, _, later = self.connect("coordinator", "tool_signoff")
        self.assertFalse(last.tool_reviews(later))
        with self.assertRaises(Unavailable):
            last.review_source(later, card)
        with self.assertRaises(Unavailable):
            last.decide_tool(later, card, decision="approve", reason="Skip managers")
        with self.assertRaises(Unavailable):
            checker.decide_tool(refreshed, dict(card,digest="x"), decision="approve", reason="Changed")
        self.assertEqual(checker.decide_tool(refreshed, card, decision="approve",
                                           reason="Holdouts matched"), "endorsed")
        with self.assertRaises(Unavailable):
            checker.decide_tool(refreshed, card, decision="approve", reason="Late delivery")
        with self.assertRaises(Unavailable):
            checker.review_source(refreshed, card)
        receipt = checker.tool_decision(refreshed, key, 1)
        self.assertEqual((receipt["decision"], receipt["digest"]), ("endorse", card["digest"]))
        self.assertIsNone(last.tool_decision(later, key, 1))
        with self.write() as db:
            self.assertFalse(self.shared(db))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agent_tool_decisions WHERE decision='endorse'").fetchone()[0],1)
        manager, person, binding = self.connect(self.route[1], "tool_signoff")
        pending, = manager.tool_reviews(binding)
        manager.revoke(person)
        with self.assertRaises(Unavailable):
            manager.decide_tool(binding, pending, decision="approve", reason="Old permission")
        manager.authorize(person, kinds=["tool_signoff"], expires=NOW+500)
        new = manager.session(person.identity)
        self.assertEqual(manager.decide_tool(new, pending, decision="reject",
                                           reason="Document the output units"), "rejected")
        with self.write() as db:
            self.assertFalse(self.shared(db))
            version, = tools.versions(db, self.author, now=NOW)
            self.assertEqual((version["id"], version["revision_request"]), (key, "Document the output units"))

    def test_coordinator_cannot_be_their_own_final_reviewer(self):
        local=Agent.create(self.root/"coordinator-author.db","Coordinator",actor="coordinator")
        host=Studio(self.path,"coordinator",clock=lambda:NOW)
        host.authorize(local,kinds=["tool"],expires=NOW+500)
        local.connect(host)
        own=local.synthesize("Private",TRAIN,purpose="Check a value",objective="read",request_id="own")
        self.assertTrue(own["ok"])
        operation=portable_history.select(local, own["id"],version=1)
        held,=local.sync(only=operation)
        self.assertEqual(held["state"],"held")
        with local.store() as private:
            self.assertEqual(agent_tools.versions(private,"coordinator")[0]["state"],"private")
        with self.write() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_tools WHERE author='coordinator'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_portable_operations WHERE operation=%s",(operation,)).fetchone())
            self.assertIn("held", apply(db, "coordinator", **dict(PROPOSE,action="propose_studio")))
            self.assertFalse(skills.installed(db) and db.execute("SELECT 1 FROM org_skills").fetchone())

    def test_missing_current_review_fails_closed_and_keeps_receipts_until_new_review(self):
        key=self.prepare()
        with self.write() as db:
            for actor in self.route:
                tools.approve(db,actor,key,1,now=NOW,reason="Reviewed")
            self.assertTrue(self.shared(db))
            before=list(map(tuple,db.execute("SELECT * FROM agent_tool_runs ORDER BY ref")))
            db.execute("DELETE FROM org_tool_reviews WHERE kind='wasm' AND tool=%s AND version=1",(key,))
            self.assertFalse(self.shared(db))
            with self.assertRaises(ValueError):
                portable_history.execute(db,"marketing",key,1,"t|first{blue}!",objective="read",request_id="held",now=NOW)
            self.assertFalse(db.execute("SELECT 1 FROM org_tool_reviews WHERE kind='wasm' AND tool=%s AND version=1",(key,)).fetchone())
            tools.withdraw(db,self.author,key,1,now=NOW,reason="Original review proof is unavailable.")
        self.assertEqual(self.prepare(2),key)
        with self.write() as db:
            for manager in self.route:
                tools.approve(db,manager,key,2,now=NOW,reason="Reviewed new candidate")
            self.assertEqual(self.shared(db)[0]["version"],2)
            for row in before:
                self.assertEqual(row,tuple(db.execute("SELECT * FROM agent_tool_runs WHERE ref=%s",(row[0],)).fetchone()))
            self.assertFalse(db.execute("SELECT 1 FROM org_tool_reviews WHERE kind='wasm' AND tool=%s AND version=1",(key,)).fetchone())

    def test_rejected_before_evaluation_stays_closed(self):
        key=self.prepare(evaluate=False)
        with self.write() as db:
            tools.reject(db, self.route[0], key, 1, now=NOW, reason="State assumptions")
            with self.assertRaises(ValueError):
                portable_history.evaluate(db, self.route[0], key, 1, BLIND, objective="read",
                               request_id="blocked",now=NOW)
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='review'").fetchone())
            self.assertFalse(self.shared(db))
