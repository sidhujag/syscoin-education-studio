"""Current local projections of signed resource reads, including after a lost response."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import app_native, org_peer_compute as cpu, org_peer_resources, org_store
from studio.agent_store import digest
from tests import test_app_resources as apps, test_peer_compute as sample


class Sources(TestCase):
    def fixture(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        return case

    def read(self, invoke, *args, **kwargs):
        # Capture the actual reply while the original signed test also compares
        # its data with the unwrapped domain request on a separate workspace.
        saved = []
        execute = app_native.Offered.execute
        def observe(offer, data, session):
            reply = execute(offer, data, session)
            proof = digest(reply.data) if reply.sources is None else reply.sources
            saved.append((offer.app.id + "." + data["tool"], json.loads(json.dumps(proof))))
            return reply
        with patch.object(app_native.Offered, "execute", observe):
            invoke(*args, **kwargs)
        record, = saved
        return record

    def check(self, workspace, now, agent, records, *, deployment="fixture"):
        path=workspace.workspace if hasattr(workspace,"workspace") else workspace.path
        with org_store.database(path) as db, patch.object(cpu, "expire", side_effect=AssertionError("No sweep")):
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            ctx = apps.member(db, now, deployment, agent)
            menu = apps.menu(ctx)
            for (name, proof), expected in records:
                with self.subTest(name=name):
                    self.assertIs(menu[name].recheck(ctx, proof), expected)

    def test_service_quota_changes_affect_list_but_only_withdrawal_hides_result(self):
        f = self.fixture(apps.Services())
        s, plan = f.s, f.plan()
        f.call("request", **plan)
        args = dict(grant=plan["grant"], operation=plan["key"])
        queued = self.read(f.call, "result", **args)
        self.assertTrue(s.tick())
        completed = self.read(f.call, "result", **args)
        _, (key, stamp) = completed
        self.assertIs(type(key), int)
        self.assertRegex(stamp, "^[0-9a-f]{64}$")
        listing = self.read(f.call, "list")
        self.check(s.w, s.w.now, s.w.reopen(0), [(queued, False), (completed, True), (listing, True)],
                   deployment=s.deployment)
        f.call("request", **dict(plan, key="a-different-operation"))
        self.check(s.w, s.w.now, s.w.reopen(0), [(completed, True), (listing, False)], deployment=s.deployment)
        s.revoke()
        self.check(s.w, s.w.now, s.w.reopen(0), [(completed, False)], deployment=s.deployment)
        s.transport.assert_called_once()

    def test_expired_listing_does_not_retract_an_existing_host_outcome(self):
        f = self.fixture(apps.Hosts())
        h = f.h
        host, = f.call("list")["hosts"]
        listing = self.read(f.call, "list")
        ref = dict(grant=host["grant"], host=host["host"])
        key = "review-capacity-01"
        f.call("request", **ref, key=key, method="capacity", arguments={}, purpose="Check space")
        self.assertEqual(h.sweep(), "completed")
        done = self.read(f.call, "result", **ref, operation=key)
        self.check(h.f, apps.NOW+181, h.f.agent, [(listing, False), (done, True)])
        with h.f.db() as db:
            event, = org_peer_resources.overview(db, None, apps.NOW)["events"]
            org_peer_resources.restrict(db, None, apps.NOW, event["id"], "hold", "Review access")
            org_peer_resources.restrict(db, None, apps.NOW, event["id"], "clear", "Reviewed", restore=True)
        self.check(h.f, apps.NOW, h.f.agent, [(done, False)])

    def test_cpu_status_and_job_checks_do_not_expire_or_start_work(self):
        f = self.fixture(apps.Resources())
        w = f.f
        grant = f.allow_cpu()
        status = self.read(f.run_as, f.agent, "compute.status")
        queued = f.run_as(f.agent, "compute.submit", grant=grant["grant"], key="sample-request-01",
                          program=sample.PROGRAM, purpose=sample.PURPOSE)
        job = self.read(f.run_as, f.agent, "compute.pull", grant=grant["grant"], id=queued["id"])
        supervisor = self.read(f.run_as, w.agent, "compute.inspect", id=queued["id"])
        deployment = w.service.config.deployment
        self.check(w, w.now, f.agent, [(status, False), (job, True)], deployment=deployment)
        self.check(w, w.now, w.agent, [(supervisor, True)], deployment=deployment)
        with w.db(True) as db:
            self.assertTrue(cpu.claim(db, w.now, sample.SLOT, 1, sample.IMAGE, deployment=deployment))
        self.check(w, w.now, f.agent, [(job, False)], deployment=deployment)
        self.check(w, w.now, w.agent, [(supervisor, False)], deployment=deployment)

    def test_catalog_and_supervision_follow_the_affected_use(self):
        f = self.fixture(apps.Resources())
        w = f.f
        use = f.read()["use"]
        catalog = self.read(f.run_as, f.agent, "resources.catalog")
        detail = self.read(f.run_as, w.agent, "resources.inspect", id=use)
        page = self.read(f.run_as, w.agent, "resources.uses")
        review = self.read(f.run_as, w.agent, "resources.review", grant=f.manager.catalog()["grant"])
        for allowed in (True, False):
            self.check(w, w.now, f.agent, [(catalog, allowed)])
            self.check(w, w.now, w.agent, [(detail, allowed), (page, allowed), (review, allowed)])
            if allowed:
                f.manager.restrict(use, operation="pause", reason="Check sources")

    def test_empty_latest_page_changes_after_first_use_but_empty_older_page_remains_valid(self):
        f = self.fixture(apps.Resources())
        w = f.f
        latest = self.read(f.run_as, w.agent, "resources.uses")
        event = f.read()["use"]
        older = self.read(f.run_as, w.agent, "resources.uses", before=event)
        self.check(w, w.now, w.agent, [(latest, False), (older, True)])
