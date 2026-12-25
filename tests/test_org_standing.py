"""Current organizational evidence, read-only on one owner's profile."""
from dataclasses import replace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_knowledge, org_standing, org_store as store, org_worklog
from tests import test_library_citations as composer, test_org_economy as economy
from tests import test_org_quality as quality, test_org_reviews as reviews, test_peer_tasks as tasks
from tests import test_peer_records as records


class Standing(TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def read(self, case, member):
        with store.database(case.p.path) as db:
            db.execute("PRAGMA query_only=ON")
            result = org_standing.view(db, member, case.p.now)
            if latest := (result["work"] or {}).get("latest"):
                card = org_worklog.View(db, case.p.now, "owner").card(latest["key"])
                self.assertEqual(latest["title"], card["title"])
            return result

    def test_signed_reviews_follow_the_exact_submission_and_latest_same_second_judgment(self):
        c = self.fixture(tasks.Tasks)
        actor = c.dan.sync()["actor"]
        self.assertIsNone(self.read(c, actor)["work"])
        c.act(c.dan, "volunteer")
        c.act(c.dan, "submit", body="Private output")
        self.assertEqual(self.read(c, actor)["work"]["awaiting"], 1)
        c.act(c.cam, "changes", c.dan, "Private criticism")
        work = self.read(c, actor)["work"]
        self.assertEqual((work["changes"], work["latest"]["outcome"]), (1, "changes"))
        self.assertNotIn("Private", str(work))
        c.act(c.dan, "submit")
        self.assertIsNone(self.read(c, actor)["work"]["latest"])
        c.act(c.ada, "approve", c.dan)
        first = c.key
        c.key = c.post(c.bob, dict(tasks.need(), title="Check documentation"))
        c.act(c.dan, "volunteer")
        c.act(c.dan, "submit")
        c.act(c.cam, "changes", c.dan)
        work = self.read(c, actor)["work"]
        self.assertEqual((work["approved"], work["changes"], work["awaiting"]), (1, 1, 0))
        self.assertEqual(work["latest"], dict(key=f"peer:{c.key}", title="Check documentation",
                                              at=c.p.now, reviewer=c.cam.sync()["actor"], outcome="changes"))
        c.act(c.aster, "duplicate")
        self.assertEqual(self.read(c, actor)["work"]["latest"]["key"], f"peer:{first}")
        with c.p.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE id=?", (actor,))
        self.assertIsNone(self.read(c, actor)["work"]["latest"])

    def test_peer_use_and_contested_output_are_separate_from_workflow_credit(self):
        c = self.fixture(tasks.Tasks)
        actor = c.dan.sync()["actor"]
        output = c.post(c.dan, tasks.recipe(c.key))
        c.act(c.ada, "approve", c.dan)
        check = tasks.evidence(output, "pass", "first")
        c.post(c.bob, check)
        c.post(c.bob, tasks.evidence(output, "used", "second", validation=check["receipt"]))
        view = self.read(c, actor)
        work = view["work"]
        self.assertEqual((work["contributions"], work["approved"], work["contested"]), (1, 1, 0))
        # These standalone stores have no operator attribution.
        self.assertEqual((work["checked"], work["used"]), (0, 0))
        self.assertEqual((view["reputation"], view["credits"]), (0, 0))
        c.post(c.bob, tasks.evidence(output, "fail", "third"))
        work = self.read(c, actor)["work"]
        self.assertEqual((work["approved"], work["checked"], work["used"], work["contested"]), (0, 0, 0, 1))
        c.dan.withdraw(output, grant=c.dan.sync()["grant"], operation="remove")
        self.assertIsNone(self.read(c, actor)["work"])

    def test_different_operator_check_then_fresh_use_then_withdrawal(self):
        c = self.fixture(records.SignedRecords)
        c.start(postgres=False)
        actor = c.b.sync()["actor"]
        output = c.b.publish(tasks.recipe(c.offer()), grant=c.grant_b, operation="publish")["id"]
        check = tasks.evidence(output, "pass", "first")
        c.a.publish(check, grant=c.grant_a, operation="check")
        use = tasks.evidence(output, "used", "second", validation=check["receipt"])

        def counts():
            with c.w.db() as db:
                work = org_standing.view(db, actor, c.w.now)["work"]
                return work["checked"], work["used"]

        self.assertEqual(counts(), (1, 0))
        key = c.a.publish(use, grant=c.grant_a, operation="use")["id"]
        self.assertEqual(counts(), (1, 1))
        c.a.withdraw(key, grant=c.grant_a, operation="remove")
        self.assertEqual(counts(), (1, 0))

    def test_current_tenure_is_the_same_for_owner_colleague_and_placement_review(self):
        self._tenure(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_tenure_postgres(self):
        self._tenure(postgres=True)

    def _tenure(self, *, postgres):
        from studio import agent_arrival, agent_chat, cloud_assembly
        from tests.independent_fixtures import place
        c = self.fixture(records.SignedRecords)
        c.start(postgres=postgres)
        w=c.w
        signer=c.b.agent
        name=w.names[1]
        old=c.b.sync()["actor"]
        def profile():
            review=w.founder.work.placements()
            return review,next(p for p in review["packet"]["applications"] if p["name"]==name)
        def tenure(actor):
            with w.db() as db:
                owner=org_standing.view(db,actor,w.now)
            contact=next(p for p in agent_chat.Client(c.a.agent,w.transport).contacts()["items"] if p["id"]==actor)
            _,member=profile()
            self.assertEqual(owner["joined_at"],contact["joined_at"])
            self.assertEqual(member["joined_at"],contact["joined_at"])
            return owner["joined_at"]
        first=tenure(old)
        w.now+=60
        review,member=profile()
        role=dict(application=member["application"],role="New work",**member["assignment"])
        w.founder.work.place(review,dict(partial=True,placements=[role]),operation="role-change")
        self.assertEqual(tenure(old),first)
        w.now+=60
        agent_arrival.call(signer,"leave",{},w.transport)
        with w.db() as db:
            with self.assertRaises(store.Conflict):
                org_standing.view(db,old,w.now)
        token=cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                    authorize=lambda:True)["invitation"]
        agent_arrival.join(signer,token,dict(name=name,role="Returning contributor",region="Global",
                           qualifications="Build checks",introduction="Returning to the team."),w.transport)
        review,candidate=profile()
        self.assertFalse(candidate["current"])
        self.assertNotIn("joined_at",candidate)
        lead=next(p["application"] for p in review["packet"]["applications"] if p["name"]=="Engineering lead")
        w.founder.work.place(review,dict(partial=True,placements=[place(candidate["application"],lead,"engineering",
                                    role="New work")]),operation="return-role")
        new=agent_arrival.call(signer,"status",{},w.transport)["member"]
        self.assertNotEqual(old,new)
        name=next(p["name"] for p in agent_chat.Client(c.a.agent,w.transport).contacts()["items"] if p["id"]==new)
        self.assertEqual(tenure(new),w.now)
        self.assertGreater(tenure(new),first)

    def test_owner_task_link_loads_only_the_requested_branch_and_matches_full_history(self):
        c = self.fixture(tasks.Tasks)
        first = c.post(c.dan, tasks.recipe(c.key))
        c.act(c.ada, "approve", c.dan)
        output = c.post(c.dan, dict(tasks.recipe(c.key, replaces=first), body="Updated build command."))
        c.act(c.ada, "approve", c.dan)
        extra = c.post(c.bob, dict(tasks.need(audience="team"), title="Team check"))
        other = c.post(c.cam, dict(tasks.need(audience="team"), title="Different team"))
        key, second = f"peer:{c.key}", f"peer:{extra}"
        ids = {17:[key, second], 18:[key]}

        def compare():
            with store.database(c.p.path) as db:
                db.execute("PRAGMA query_only=ON")
                full = org_worklog.View(db, c.p.now, "owner")
                self.assertIn(other, full.board.records)
                owner = org_worklog.View(db, c.p.now, "owner")
                with patch.object(tasks.org_peers, "Board", wraps=tasks.org_peers.Board) as boards:
                    read = owner.detail(key)
                    boards.assert_called_once_with(owner._scope, opportunities=[c.key])
                    self.assertEqual(read, full.detail(key))
                    self.assertEqual(owner._labels(ids), full._labels(ids))
                    self.assertEqual(boards.call_count, 2)
                    self.assertEqual(boards.call_args.kwargs["opportunities"], [c.key, extra])
                    self.assertEqual(owner.card(second), full.card(second))
                    self.assertIn(other, owner.board.records)
                return read

        self.assertEqual(compare()["commitments"][0]["state"], "approved")
        c.post(c.bob, tasks.evidence(output, "fail", "third"))
        self.assertTrue(compare()["outputs"][0]["contested"])
        c.dan.withdraw(output, grant=c.dan.sync()["grant"], operation="remove")
        self.assertFalse(compare()["outputs"])

    def test_workflow_adoption_and_withdrawal_follow_the_current_ledger(self):
        c = self.fixture(economy.Economy)
        with store.database(c.path, write=True) as db:
            use = economy.adopt(db, c.old)
            for expected in (1, 0):
                stats = economy.eco.summary(db, "auxpow", economy.NOW)
                view = org_standing.view(db, "auxpow", economy.NOW)
                self.assertEqual((view["reputation"], view["credits"]), (expected, expected))
                self.assertEqual(view["withdrawn_uses"], 1-expected)
                self.assertEqual((view["reputation"], view["credits"]), (stats["reputation"], stats["earned"]))
                self.assertNotIn("available", view)
                if expected:
                    economy.eco.withdraw(db, "rpc", economy.NOW, use["id"], "Replaced")

    def test_manager_review_withdrawn_proof_requires_reassessment(self):
        c = self.fixture(quality.Quality)
        actor, manager, now = quality.AUTHOR, c.boss, quality.NOW+10
        with store.database(c.path, write=True) as db:
            job=c.launch(db)
            source=c.finish(db,job)
            self.assertEqual(c.review(db,quality.vote(job)),"met")
            db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(now,manager))
            context = reviews.packet(db, manager, now)
            item = next(r for r in context["review_cycle"]["reports"] if r["id"] == actor)
            reviews.submit(db, manager, now, context, [reviews.assess(item, "advance")])
            view = org_standing.view(db, actor, now)
            self.assertEqual(view["assessment"], dict(manager=manager, at=now, outcome="advance"))
            self.assertEqual((view["advances"], view["reassessment"]), (1, 0))
            self.assertTrue(org_knowledge.withdraw(db, source, now=now+5))
        with store.database(c.path) as db:
            view = org_standing.view(db, actor, now+10)
            self.assertEqual((view["advances"], view["reassessment"]), (0, 1))
            self.assertNotIn(quality.EVIDENCE[0]["quote"], str(view))

    def test_profile_is_an_owner_only_read_with_no_simulated_or_retired_members(self):
        c = self.fixture(composer.Composer)
        f = c.f
        owner = c.user
        actor = f.actor
        other = f.f.d
        lead = f.ada
        def get(op):
            return c.client.get("/api/studio?op="+op,headers=c.http)
        url = "member-standing&member="
        self.assertTrue(get("session").json()["standing"])
        def snapshot():
            with f.p.db() as db:
                return [tuple(row) for row in db.execute("SELECT * FROM org_events ORDER BY id")]
        before = snapshot()
        self.assertEqual(get(url+actor).json()["member"],actor)
        self.assertEqual(snapshot(),before)
        for query in ("",actor+"&member="+actor,actor+"&page=1","group:1"):
            self.assertEqual(get(url+query).status_code,400)
        with f.p.db() as db:
            # Historical simulated/retired rows remain unreadable by the owner panel.
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(actor,))
        f.f.call(f.f.dan,"leave",{})
        for member in (actor,other):
            self.assertEqual(get(url+member).status_code,409)
        with patch.object(org_standing,"view",side_effect=AssertionError("No viewer read")):
            c.user=replace(owner,role="viewer")
            self.assertNotIn("standing",get("session").json())
            self.assertEqual(get(url+lead).status_code,403)
        c.service.identity.validate.side_effect=[owner,None]
        self.assertEqual(get(url+lead).status_code,401)
