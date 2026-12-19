"""Only aggregate evidence of method use travels to an active team's review."""
from unittest import TestCase

from studio import org_assembly_review, org_economy, org_formation, org_grants, org_guides
from studio import org_peer_access as access, org_store as store
from tests import test_org_assembly_review as assembly, test_org_economy as economy
from tests import test_org_grants as grants, test_org_guides as guides, test_org_learning as learning
from tests.test_org_formation import current, place


class Standing(TestCase):
    def setUp(self):
        self.team = assembly.TeamReview()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()
        self.worker = self.team.worker
        self.now = self.worker.now

    def packet(self, db):
        return org_formation.packet(db, "launch", self.now, reorganize=True)

    def facts(self, packet, name="Bina Voss"):
        return next(row["evidence"] for row in packet["applications"] if row["name"]==name)

    def outsiders(self, db, **people):
        access.install(db)
        for name, tag in people.items():
            self.team.join(db, name)
            row = db.execute("SELECT * FROM org_arrivals WHERE name=?", (name,)).fetchone()
            if tag:
                access.register(db, row, tag*64)
        packet = self.packet(db)
        old = current(packet)
        lead = old["Flint Ochoa"]["application"]
        fresh = [place(item["application"], lead, "engineering")
                 for item in packet["applications"] if not item["current"]]
        org_formation.apply(db, "launch", self.now, dict(placements=[*old.values(), *fresh]), reorganize=True)
        return dict(db.execute("SELECT name,member FROM org_arrivals WHERE sponsor='' AND state='placed'"))

    def test_hosted_use_in_review_preserves_local_credit_without_independent_evidence(self):
        with self.team.write() as db:
            tool = economy.tool(db, "auxpow", "counter", ["max"])
            use = economy.adopt(db, tool)
            self.assertEqual(economy.adopt(db, tool), use)
            self.assertTrue(org_assembly_review.request(db, self.now))
        self.assertTrue(self.worker.tick())
        packet = self.worker.sent[-1]
        self.assertIn("independent validation", packet["rules"]["method_use"])
        facts = self.facts(packet)
        self.assertEqual((facts["reputation"], facts["credits"], facts["verified"]), (1, {"source_words":1}, {}))
        self.assertEqual(facts["method_use"], dict(same_operator_adopters=1, unattributed_adopters=0,
                                                   other_operators=0))
        self.worker.restart()
        with self.team.write() as db:
            self.assertEqual(org_economy.summary(db, "auxpow", self.now)["available"], 1)
            self.assertEqual(store.member(db, "auxpow")["rank"], "staff")
            self.assertFalse(db.execute("SELECT 1 FROM org_milestones").fetchone())
            db.execute("UPDATE org_assembly SET state='held'")
            old = self.packet(db)
            self.assertNotIn("method_use", self.facts(old))
            self.assertNotIn("method_use", old["rules"])

    def test_distinct_known_operators_and_unattributed_use_survive_restart(self):
        with self.team.write() as db:
            people = self.outsiders(db, Avery="a", Belle="a", Carlo="b", Dana="", Ellen="0")
            tool = economy.tool(db, "auxpow", "counter", ["max"])
            for actor in people.values():
                economy.adopt(db, tool, actor)
        self.worker.restart()
        with self.team.write() as db:
            db.execute("PRAGMA query_only=ON")
            packet = self.packet(db)
            facts = self.facts(packet)
            self.assertEqual(facts["reputation"], 5)
            self.assertEqual(facts["method_use"], dict(same_operator_adopters=0, unattributed_adopters=2,
                                                       other_operators=2))
            for secret in ("a"*64,"b"*64, *people.values(), *(c.identity for c in self.team.people)):
                self.assertNotIn(secret, store.compact(packet))

    def test_external_author_and_sibling_share_an_operator(self):
        with self.team.write() as db:
            people = self.outsiders(db, Avery="a", Belle="a", Carlo="b")
            tool = economy.tool(db, people["Avery"], "counter", ["max"])
            for actor in (people["Belle"], people["Carlo"], "rpc", "engineering"):
                economy.adopt(db, tool, actor)
            facts = self.facts(self.packet(db), "Avery")
            self.assertEqual(facts["reputation"], 4)
            self.assertEqual(facts["method_use"], dict(same_operator_adopters=1, unattributed_adopters=0,
                                                       other_operators=2))

    def test_guide_and_skill_consumer_counts_once_and_review_remains_separate(self):
        with self.team.write() as db:
            reviewer = self.outsiders(db, Avery="a")["Avery"]
            item = dict(guides.CARD, action="share", id=0, revision=0, source_note=0)
            self.assertIn("Shared", org_guides.apply(db, store.member(db,"auxpow"), {}, dict(guide=item), self.now))
            t = learning.Learning()
            t.db, t.now = db, self.now
            design = learning.with_control(db, self.now, learning.DESIGN)
            proposal = t.propose(**dict(design, artifact="guide:1/v:1"))
            running = t.call(proposal, "start", reviewers=[reviewer])
            t.observe(running)
            t.now = self.now = running["end"]
            verified = t.verify(t.read(running), reviewer)
            self.assertNotIn("method_use", self.facts(self.packet(db)))
            t.call(verified, "decide", **learning.LEARN)
            first = self.facts(self.packet(db))
            self.assertEqual(first["method_use"]["same_operator_adopters"], 1)
            self.assertEqual(first["method_use"]["other_operators"], 0)
            tool = economy.tool(db, "auxpow", "counter", ["max"])
            economy.adopt(db, tool, now=self.now)
            packet = self.packet(db)
            result = self.facts(packet)
            self.assertEqual(result["reputation"], 1)
            self.assertEqual(result["method_use"], first["method_use"])
            self.assertEqual(self.facts(packet, "Nyx Feld")["studies"], {"onboarding_completion":dict(met=1,missed=0)})

    def test_operator_change_invalidates_prior_offer_even_when_usage_is_unchanged(self):
        with self.team.write() as db:
            user = self.outsiders(db, Avery="")["Avery"]
            tool = economy.tool(db, "auxpow", "counter", ["max"])
            economy.adopt(db, tool, user)
            self.assertTrue(org_assembly_review.request(db, self.now))
        def bind():
            with self.team.write() as db:
                applicant = db.execute("SELECT * FROM org_arrivals WHERE member=?", (user,)).fetchone()
                access.register(db, applicant, "b"*64)
        self.worker.tick(during=bind)
        self.assertEqual(self.worker.one("SELECT status FROM org_turns")[0], "interrupted")
        before = self.worker.sent[-1]
        with self.team.write() as db:
            applicant = db.execute("SELECT * FROM org_arrivals WHERE member=?", (user,)).fetchone()
            with self.assertRaises(store.Conflict):
                access.register(db, applicant, "c"*64)
            after = self.packet(db)
            self.assertEqual(self.facts(before)["reputation"], self.facts(after)["reputation"])
            self.assertEqual(self.facts(before)["method_use"]["other_operators"], 0)
            self.assertEqual(self.facts(after)["method_use"]["other_operators"], 1)
            with self.assertRaises(ValueError):
                org_formation.apply(db, "launch", self.now, dict(placements=list(current(before).values())),
                                    reorganize=True)

    def test_reassignment_removes_use_and_cannot_restore_old_grant(self):
        with self.team.write() as db:
            actor = self.outsiders(db, Avery="a")["Avery"]
            tool = economy.tool(db, "auxpow", "counter", ["max"])
            economy.adopt(db, tool, actor)
            grants.issue(db)
            prior = access.Scope(db, self.now, actor).grant
            plan = current(self.packet(db))
            plan["Avery"].update(manager="founder", sector="studio")
            org_formation.apply(db, "launch", self.now, dict(placements=list(plan.values())), reorganize=True)
            self.assertNotEqual(prior, access.Scope(db, self.now, actor).grant)
            self.assertIsNone(org_grants.find(db, self.now, actor, "draft_pr", grants.REPO))
            packet = self.packet(db)
            self.assertNotIn("method_use", self.facts(packet))
            plan = current(packet)
            plan["Avery"].update(manager=plan["Flint Ochoa"]["application"], sector="engineering")
            with self.assertRaisesRegex(store.Conflict, "permission"):
                org_formation.apply(db, "launch", self.now, dict(placements=list(plan.values())), reorganize=True)
