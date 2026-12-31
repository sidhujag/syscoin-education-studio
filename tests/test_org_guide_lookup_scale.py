"""An exact guide lookup still rechecks its evidence, not every other guide's."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_resources, guide_sources, org_guides, org_learning as studies
from studio import org_library_view, org_lineage, org_store as store
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_metrics import measure_reads
from tests import independent_fixtures as cards, test_org_learning as learning, test_peer_placement as placement


class GuideLookupScale(TestCase):
    count = 64

    def setUp(self):
        self.enterContext(patch.object(guide_sources, "OFFICIAL", ()))
        self.f = f = placement.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.agents = [f.submit(name) for name in ("Writer", "Volunteer", "Reviewer")]
        f.call(f.decision())
        self.writer, self.reader, self.reviewer = [agent_arrival.call(a, "status", {}, f.exchange)["member"]
                                                   for a in self.agents]
        self.now = f.now
        self.trials = []
        self.make_guides()

    def share(self, db, index, *, action="share_studio", revision=0, **extra):
        item = dict(cards.CARD, title=f"Build guide {index}", action=action, id=index if revision else 0,
                    revision=revision, source_note=0, **extra)
        result = org_guides.apply(db, store.member(db, self.writer), {}, {"guide": item}, self.now)
        self.assertIsInstance(result, str, result)

    def act(self, db, row, action, actor=None, **extra):
        return studies.act(db, self.now, actor or self.reader, dict(action=action, id=row["id"],
                           revision=row["revision"], **extra))

    def measure(self, db, design, **sample):
        row = studies.act(db, self.now, self.reader, dict(design, action="propose", end=self.now+store.DAY))
        running = self.act(db, row, "start")
        return self.act(db, running, "observe", "owner", **dict(learning.SAMPLE, **sample))

    def make_guides(self):
        designs = [dict(learning.DESIGN, subject=f"Build check {n}") for n in range(1, self.count+1)]
        with self.f.db() as db:
            pilots = []
            for index, design in enumerate(designs, 1):
                self.share(db, index, action="share" if index==self.count else "share_studio")
                pilots.append(self.measure(db, dict(design, baseline_ref="unpaired", minimum=1),
                                           source_ref="current measurement"))
            self.now += store.DAY
            studies.tick(db, self.now)
            running = []
            for index, (design, pilot) in enumerate(zip(designs, pilots), 1):
                baseline = {k: learning.SAMPLE[k] for k in ("numerator", "denominator", "cost_micros")}
                item = dict(design, baseline=baseline, baseline_ref=f"study:{pilot['id']}", artifact=f"guide:{index}/v:1")
                # An 8/10 trial against its pilot's measured 6/10 is kept.
                running.append(self.measure(db, item, numerator=8, source_ref="next measurement"))
            self.now += store.DAY
            for row in running:
                due = studies.get(db, self.now, row["id"])
                reviewed = self.act(db, due, "review", self.reviewer, decision="verify", receipt=due["receipt"],
                                    evidence_ref="independent replay", reason="Compared both measurements.")
                kept = self.act(db, reviewed, "decide", **learning.LEARN)
                self.assertTrue(kept["shared"] and kept["verified"])
                self.trials.append(kept)
        self.f.now = self.now

    def guide(self, db, key, revision=1):
        query = f"guide:{key}:{revision}"
        return org_guides.references(db, self.now, self.reader, query, citation=query)

    def point(self, db, key, revision=1):
        return org_library_view.page(db, self.now, item=f"guide:{key}:{revision}")["item"]

    def bounded(self, db, fn):
        with measure_reads() as work:
            result=fn()
        return result,work.blocks

    def check(self):
        with store.database(self.f.path) as db:
            who = store.member(db, self.reader)
            before = self.f.path.revision()
            # Broad browsing is the full, current verdict oracle.
            rows = {c["id"]: c for c in org_guides._visible(db, who, self.now)}
            self.assertEqual(len(rows), self.count)
            for index in (1, 10, self.count-1):
                row, = self.guide(db, index)
                self.assertEqual(row, rows[index])
                detail = self.point(db, index)
                self.assertEqual((detail["title"], detail["revision"], detail["body"]),
                                 (row["title"], row["revision"], row["summary"]))
            self.assertFalse(self.guide(db, self.count))  # Team-only card, not public.
            self.assertFalse(org_guides.references(db, self.now, self.reader, f"@guides:{self.count}"))
            self.assertEqual(org_guides.discover(db, who, f"@guides:{self.count}", org_lineage.Inputs(),
                                                self.now)["guides"], [rows[self.count]])
            for invalid in ("@guides:01", "@guides:１", "@guides:9223372036854775808"):
                self.assertFalse(org_guides.references(db, self.now, self.reader, invalid))
                self.assertFalse(org_guides.discover(db, who, invalid, org_lineage.Inputs(), self.now).get("guides"))
            self.assertFalse(self.guide(db, self.count+1))
            self.assertFalse(self.guide(db, 1, 2))
            expect = rows[1]
            result, work = self.bounded(db, lambda: self.guide(db, 1))
            self.assertEqual(result, [expect])
            self.assertLess(work, 300)
            result, work = self.bounded(db, lambda: self.point(db, 1))
            self.assertEqual(result["key"], "guide:1:1")
            self.assertLess(work, 500)
            result, work = self.bounded(db, lambda: org_guides.references(db, self.now, self.reader, "@guides:1"))
            self.assertEqual(result, [expect])
            self.assertLess(work, 350)
            result, work = self.bounded(db, lambda: org_guides.discover(db, who, "@guides:1", org_lineage.Inputs(), self.now))
            self.assertEqual(result["guides"], [expect])
            self.assertLess(work, 350)
            self.assertEqual(self.f.path.revision(),before)

        # Signed lookup sees the identical published card. A staged revision
        # leaves its approved fallback current until evidence promotes it.
        client = agent_resources.Client(self.agents[1], self.f.exchange)
        grant = client.catalog()["resources"]["knowledge"]
        def signed(revision, op):
            return client.guides(grant=grant, query=f"guide:1:{revision}", purpose="Check the build guide.", operation=op)
        def recheck(receipt):
            return client.resource(dict(action="guide_check", reference=receipt["reference"]))
        first = signed(1, "initial")
        self.assertEqual(first["cards"], [expect])
        self.assertEqual(recheck(first)["cards"], [expect])
        self.assertEqual(client._send(agent_history.selector("guide:1:1"), channel="history")["library"]["guides"], [expect])
        with self.f.db() as db:
            self.share(db, 1, action="trial_revision", revision=1, summary="Updated candidate.")
        with store.database(self.f.path) as db:
            fallback, = self.guide(db, 1)
            self.assertEqual(fallback["verified_study"], expect["verified_study"])
            self.assertEqual(fallback["trial_revision"], 2)
            self.assertFalse(self.guide(db, 1, 2))
            self.assertEqual(self.point(db, 1)["revision"], 1)
            with self.assertRaises(store.Conflict):
                self.point(db, 1, 2)
        self.assertEqual(recheck(first), {"current": False})
        staged = signed(1, "fallback")
        self.assertEqual(staged["cards"], [fallback])
        self.assertEqual(recheck(staged)["cards"], [fallback])
        self.assertFalse(signed(2, "candidate")["cards"])
        with self.f.db() as db:
            old = studies.get(db, self.now, self.trials[0]["id"])
            self.act(db, old, "stop_study", "owner", reason="Recheck the original evidence.")
        with store.database(self.f.path) as db:
            self.assertFalse(self.guide(db, 1))
            with self.assertRaises(store.Conflict):
                self.point(db, 1)
        self.assertEqual(recheck(staged), {"current": False})
        self.assertFalse(signed(1, "stopped")["cards"])
        with self.f.db() as db:
            self.share(db, 1, action="withdraw", revision=2)
        with store.database(self.f.path) as db:
            self.assertFalse(self.guide(db, 1))
            self.assertFalse(self.guide(db, 1, 2))
            self.assertEqual(self.guide(db, 10), [rows[10]])

    def test_exact_current_public_guide_ignores_unrelated_trials(self):
        self.check()

    def test_exact_current_public_guide_after_native_workspace_reopen(self):
        previous=self.f.path
        self.f.path=self.f.service.swarm.db_path=reopen_workspace(self,previous)
        previous.pool.close()
        self.check()


class PublicGuideProjection(TestCase):
    def test_owner_browse_only_reprojects_public_verdicts(self):
        f = GuideLookupScale()
        f.count = 12
        share = f.share
        def subset(db, index, *, action="share_studio", revision=0, **extra):
            if not revision and index > 2:
                action = "share"
            return share(db, index, action=action, revision=revision, **extra)
        f.share = subset
        self.addCleanup(f.doCleanups)
        f.setUp()
        with f.f.db() as db:
            f.share(db, 1, action="trial_revision", revision=1, summary="Public candidate")
            f.share(db, 3, action="trial_revision", revision=1, summary="Team candidate")
        with store.database(f.f.path) as db:
            before = f.f.path.revision()
            who = store.member(db, f.reader)
            with patch.object(studies, "_report", wraps=studies._report) as report:
                page = org_library_view.page(db, f.now, kind="guide")
            owner_reports = report.call_count
            self.assertEqual(page["total"], 2)
            self.assertEqual({row["key"] for row in page["items"]}, {"guide:1:1", "guide:2:1"})
            self.assertEqual(f.point(db, 1)["revision"], 1)
            with self.assertRaises(store.Conflict):
                f.point(db, 1, 2)
            with patch.object(studies, "_report", wraps=studies._report) as report:
                with self.assertRaises(store.Conflict):
                    f.point(db, 3)
            private_reports = report.call_count
            team = list(org_guides._visible(db, who, f.now, explicit=True, key=3))
            self.assertEqual([row["revision"] for row in team], [1, 2])
            self.assertEqual(team[0]["verified_study"]["id"], f.trials[2]["id"])
            public, = f.guide(db, 1)
            self.assertEqual(public["verified_study"]["id"], f.trials[0]["id"])
            self.assertEqual(public["trial_revision"], 2)
            self.assertFalse(f.guide(db, 3))
            self.assertEqual(f.f.path.revision(), before)
            # Each of the two visible public verdicts reopens its own pilot.
            # Unrelated team-only trials cannot add another report projection.
            self.assertEqual((owner_reports, private_reports), (4, 0))
