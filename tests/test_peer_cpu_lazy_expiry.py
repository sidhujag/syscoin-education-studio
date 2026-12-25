"""Signed idle CPU reads settle only the jobs that still need a grant check."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_peer_compute, cloud_updates, org_peer_compute as cpu
from tests import test_peer_compute as sample
from tests.peer_workspace import peer_workspace


class LazyExpiry(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            deployment = w.service.config.deployment
            actor = w.members[0]
            client = agent_peer_compute.Client(w.reopen(0), w.transport)

            def status(expiry_views, *, terminal=False):
                expire = cpu.expire
                with patch.object(cpu,"_View",wraps=cpu._View) as views, \
                     patch.object(cloud_updates,"publish") as publish:
                    def count_expiry(db,now):
                        before=views.call_count
                        result=expire(db,now)
                        self.assertEqual(views.call_count-before,expiry_views)
                        return result
                    with patch.object(cpu,"expire",side_effect=count_expiry) as sweep:
                        value=client.status()
                    sweep.assert_called_once()
                # The signed status has its own deployment-bound view. Only
                # unsettled jobs may build an additional expiry view. A
                # committed terminal receipt independently rechecks its
                # original binding before publishing the recipient hint.
                builds = [call.args[2] if len(call.args)>2 else call.kwargs.get("deployment","")
                          for call in views.call_args_list]
                self.assertEqual(builds,[deployment]+[""]*expiry_views+[""]*int(terminal))
                self.assertEqual([call.args[2:] for call in publish.call_args_list],
                                 [("work",{actor:"work"})] if terminal else [])
                return value

            self.assertEqual(status(0), dict(grants=[], jobs=[]))
            with w.db(write=True) as db:
                sample.sample(db, w.now)
                seat = next(m for m in cpu.owner(db, w.now, deployment=deployment)["actors"]
                            if m["actor"] == actor)
                grant = cpu.decide(db, w.now, dict(action="grant", actor=actor, scope=seat["scope"],
                    slot=sample.SLOT, revision=1, limit=4, minutes=20, operation="owner-grant"),
                    deployment=deployment)["id"]
                expires = cpu._grant(db, grant)["expires"]
            idle = status(0)
            self.assertEqual(idle["jobs"], [])
            token = idle["grants"][0]["grant"]

            def submit(label):
                return client.submit(grant=token, operation=label, purpose=sample.PURPOSE,
                                     program=sample.PROGRAM)

            def claim(job, *, start=False):
                with w.db(write=True) as db:
                    sample.sample(db, w.now)
                    task = cpu.claim(db, w.now, sample.SLOT, 1, sample.IMAGE, deployment=deployment)
                    self.assertEqual(task["job"], job["id"])
                    if start:
                        self.assertTrue(cpu.preflight(db, w.now, sample.SLOT, 1, task,
                                                     deployment=deployment))
                    return cpu._job(db, job["id"])["deadline"]

            first = submit("claimed")
            self.assertEqual(submit("claimed"), first)
            self.assertEqual(status(1)["jobs"], [first])
            w.now = claim(first)
            cancelled = status(0,terminal=True)
            self.assertEqual(cancelled["jobs"][0]["state"], "cancelled")
            cancelled_receipt = client.pull(first["id"], grant=token)
            self.assertEqual(cancelled_receipt["state"], "cancelled")
            self.assertEqual(cancelled_receipt["finished"], w.now)
            self.assertEqual(client.pull(first["id"], grant=token), cancelled_receipt)
            self.assertEqual(status(0), cancelled)

            second = submit("running")
            # Mark preflight only: the runner is never invoked, so the
            # unconfirmed dispatch must later be classified as unknown.
            w.now = claim(second, start=True)
            unknown = status(0,terminal=True)
            self.assertEqual([(j["id"], j["state"]) for j in unknown["jobs"]],
                             [(second["id"], "unknown"), (first["id"], "cancelled")])
            unknown_receipt = client.pull(second["id"], grant=token)
            self.assertEqual(unknown_receipt["state"], "unknown")
            self.assertEqual(unknown_receipt["finished"], w.now)
            self.assertEqual(client.pull(second["id"], grant=token), unknown_receipt)
            self.assertEqual(status(0), unknown)

            with w.db(write=True) as db:
                sample.sample(db, w.now)
            third, fourth = submit("third"), submit("fourth")
            self.assertEqual([j["id"] for j in status(1)["jobs"]],
                             [fourth["id"], third["id"], second["id"], first["id"]])
            # These queued jobs have no deadline and are not yet 30 minutes
            # old. It takes one fresh global authority view to cancel both on
            # exact grant expiry, retaining the existing settlement order.
            w.now = expires
            with w.db() as db:
                pending = list(db.execute("""SELECT id,created,deadline FROM org_peer_cpu_jobs
                    WHERE state IN ('queued','claimed') OR (state='running' AND deadline<=?)""", (w.now,)))
                self.assertEqual({r["id"] for r in pending}, {third["id"], fourth["id"]})
                self.assertTrue(all(not r["deadline"] and r["created"] > w.now-1800 for r in pending))
            with patch.object(cpu, "_end", wraps=cpu._end) as ended:
                self.assertEqual(status(1,terminal=True), dict(grants=[], jobs=[]))
            self.assertEqual([(c.args[1], c.args[3]) for c in ended.call_args_list],
                             [(r["id"], "cancelled") for r in pending])
            with w.db() as db:
                for job, state, operation in ((first, "cancelled", "claimed"),
                                               (second, "unknown", "running"),
                                               (third, "cancelled", "third"),
                                               (fourth, "cancelled", "fourth")):
                    receipt = cpu.inspect(db, w.now, job["id"], deployment=deployment)
                    proof = agent_peer_compute.verify(receipt, workspace=client.workspace, job=job["id"])
                    self.assertEqual((proof["state"], proof["operation"]), (state, operation))
                self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0], 4)
            # The existing upgrade remains in the signed write transaction,
            # even if every job is already settled and no expiry view is due.
            with w.db(write=True) as db:
                db.execute("DROP INDEX org_peer_cpu_current_permissions")
            self.assertEqual(status(0), dict(grants=[], jobs=[]))
            with w.db() as db:
                self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_cpu_current_permissions'").fetchone())
            w.service.swarm.org_api_request.assert_not_called()

    def test_signed_idle_and_terminal_deadlines_skip_unused_expiry_view(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL.")
    def test_signed_idle_and_terminal_deadlines_skip_unused_expiry_view_postgres(self):
        self.exercise(True)
