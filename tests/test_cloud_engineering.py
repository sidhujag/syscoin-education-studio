"""Hosted owner API with disposable PostgreSQL, scripted sign-in and offline fixtures."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from tests import test_cloud_slots as fixture
from tests import test_cloud_builder as builder, test_cloud_provider as wire
from tests.test_cloud_ci import SimulatedSandbox
from studio import cloud, cloud_engineering, cloud_source, org_engineering, org_runtime, org_store


REPO = "example/ledger"
BASE = "a" * 40
HEAD = "b" * 40
PATCH = "diff --git a/amount.py b/amount.py\n+scale = 8\n"


class HostedEngineering(TestCase):
    def setUp(self):
        # Reuse the real HTTP handler and isolated PG fixture, including network guards.
        self.worker_step = org_runtime.process_one
        f = self.f = fixture.CloudSlots()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path = f.service.swarm.db_path
        self.sandbox = self.enterContext(patch("studio.cloud_ci.configured", return_value=True))
        os.environ["CLOUD_REPOSITORIES"] = REPO + "@" + BASE
        repo, = cloud_source.configure(f.service.swarm)
        f.save("openai", 0)
        f.post("control", f.start(1, budget=2))
        self.assign = dict(action="code_issue", version=2, request_id="assign", repo=REPO, base=BASE,
                           registration=repo["registration"], model=f.config.model, key_revision=1,
                           description="Display amounts with eight decimals.", approved=True,
                           confirm_source=True, confirm_sandbox=True)
        self.cancel = dict(action="cancel_coding", version=2, request_id="cancel",
                           case_id=1, revision=1, job_id=1)
        self.review = dict(self.cancel, action="review_code", request_id="review",
                           decision="accept", approved=True, head=HEAD, note="")

    def get(self, query="", status=200, client=None):
        response = (client or self.f.owner).get(fixture.API+"engineering"+query)
        self.assertEqual(response.status_code, status, response.text[:300])
        self.assertIn("no-store", response.headers["cache-control"])
        self.f.masked(response)
        return response.json()

    def post(self, payload, status=200, client=None):
        return self.f.post("assignment", payload, status, client)

    def run_sql(self, sql, *values):
        with org_store.database(self.path, write=True) as db:
            db.execute(sql, values)

    def _tested(self):
        self.post(self.assign)
        evidence = {"automated": True}
        for kind in org_engineering._LOCAL:
            expected = int(kind=="reproduction")
            evidence[kind] = dict(status="passed", expected=expected, exit=expected, log_sha256="3"*64,
                                  commit=BASE if expected else HEAD)
        with org_store.database(self.path, write=True) as db:
            receipt = db.execute("""INSERT INTO org_engineering_receipts
                (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
                SELECT case_id,revision,lead,?,(SELECT identity FROM org_repositories),base,?,?,?,'tested',? FROM org_coding WHERE id=1""",
                (int(time.time()), HEAD, sha256(PATCH.encode()).hexdigest(),
                 "2"*64, json.dumps(evidence))).lastrowid
            db.execute("""UPDATE org_coding SET status='ready',receipt_id=?,head=?,patch=?,calls=2,
                         summary='Kept trailing zeros.', drafts='["never show this draft"]'""",
                       (receipt, HEAD, PATCH))

    def test_private_assignment_reauthentication_and_cancellation(self):
        reader = self.f.open(self.f.service)
        self.f.login(reader, "reader")
        self.get(status=403, client=reader)
        self.post(self.assign, 403, reader)
        self.assertNotIn("engineering_enabled", reader.get(fixture.API+"session").json())
        self.assertTrue(self.f.owner.get(fixture.API+"session").json()["engineering_enabled"])
        self.post(self.assign)
        with self.f.pool.connection() as pg:
            pg.execute("UPDATE studio_auth_sessions SET fresh_until=0")
        self.post(self.review, 428)
        self.post(dict(self.assign, request_id="second"), 428)
        self.post(self.cancel)
        self.assertEqual(self.get()["jobs"][0]["status"], "cancelled")

    def test_matching_allowlist_online_plan_and_active_deployment(self):
        state = self.get()
        self.assertTrue(state["ready"] and state["enabled"] and state["online"])
        self.assertEqual((state["remaining"], state["max_calls"]), (2,5))
        self.assertEqual(state["repositories"], [dict(name=REPO,base=BASE,registration=self.assign["registration"])])
        self.sandbox.return_value = False
        self.assertFalse(self.get()["ready"])
        self.post(self.assign, 409)
        self.sandbox.return_value = True
        with self.f.pool.connection() as pg:
            pg.execute("UPDATE studio_presence_workers SET deployment='another-build'")
        self.post(self.assign, 409)
        self.f.service.heartbeat()
        self.run_sql("UPDATE org_api_start SET budget=3")
        self.post(self.assign, 409)
        self.run_sql("UPDATE org_api_start SET budget=2")
        for field, wrong, original in (("can_submit",1,0), ("runner","native",""), ("path","/local/repo","cloud")):
            self.run_sql(f"UPDATE org_repositories SET {field}=?", wrong)
            self.assertEqual(self.get()["repositories"], [])
            self.post(self.assign, 409)
            self.run_sql(f"UPDATE org_repositories SET {field}=?", original)
        self.assertEqual(self.get()["jobs"], [])

    def test_overlapping_workers_do_not_hide_or_renew_the_approved_worker(self):
        self.f.post("control",dict(action="stop",request_id="pause",version=2))
        self.f.post("control",self.f.start(1,version=3,request_id="restart",budget=12))
        first=dict(self.assign,version=4)
        self.post(first)
        prior=self.f.service.presence()
        others=[cloud.Service(replace(self.f.config,**change),self.f.pool)
                for change in (dict(deployment="previous"),dict(model="other"),dict(workers=1))]
        for worker in others:
            worker.heartbeat()
            self.assertEqual(self.f.service.presence(),prior)
        cold=self.f.cold()
        self.assertTrue(self.get(client=cold)["ready"])
        self.post(dict(first,request_id="second",description="Show the decimal separator."),client=cold)
        self.assertEqual(len(self.get()["jobs"]),2)
        with self.f.pool.connection() as db:
            expired,=db.execute("""UPDATE studio_presence_workers SET seen=clock_timestamp()-interval '2 minutes'
                WHERE deployment=%s AND model=%s AND capacity=%s RETURNING floor(extract(epoch FROM seen))::bigint""",
                (self.f.config.deployment,self.f.config.model,self.f.config.workers)).fetchone()
        for worker in others:
            worker.heartbeat()
            self.assertEqual(self.f.service.presence(),(expired,False))
        self.assertFalse(self.get(client=cold)["online"])
        self.f.service.heartbeat()
        self.assertTrue(self.get(client=cold)["online"])

    def test_reject_unapproved_destinations_and_stale_assignment(self):
        for extra in (dict(approved=1), dict(confirm_source=False), dict(confirm_sandbox=1), dict(path="x"),
                      dict(submit_pr=True), dict(marketing=True), dict(action="retry_pr"), dict(runner="native"),
                      dict(key_revision=True), dict(previous_job_id=1), dict(description=""), dict(description="a"*4001)):
            self.post(self.assign | extra, 400)
        for extra in (dict(version=1), dict(model="another"), dict(base=HEAD), dict(registration="q"),
                      dict(key_revision=2), dict(repo="other/repo")):
            self.post(self.assign | extra, 409)
        self.assertEqual(self.get()["jobs"], [])

    def test_shared_budget_counts_preparations_and_sent_turns(self):
        now = int(time.time())
        self.run_sql("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,charged,sent_at)
                    VALUES ('engineering',1,?,?,'model','completed',1,?),
                           ('coordinator',1,?,?,'model','preparing',0,NULL)""", now,now,now,now,now+60)
        self.assertEqual(self.get()["remaining"], 0)
        self.post(self.assign, 409)
        self.run_sql("UPDATE org_turns SET deadline=0 WHERE status='preparing'")
        self.assertEqual(self.get()["remaining"], 1)
        self.post(self.assign)
        second = dict(self.assign, request_id="second", description="A second issue")
        for status in ("queued", "working"):
            self.run_sql("UPDATE org_coding SET status=?,deadline=? WHERE id=1", status, now+90)
            self.assertEqual(self.get()["remaining"], 0)
            self.post(second, 409)
        self.post(self.cancel)
        self.assertEqual(self.get()["remaining"], 1)
        self.post(second)

    def test_one_preparing_coding_turn_and_two_requests_for_last_free_call(self):
        self.f.post("control", dict(action="stop", request_id="pause", version=2))
        self.f.post("control", self.f.start(1, version=3, request_id="restart", budget=6))
        first = dict(self.assign, version=4)
        self.post(first)
        self.assertEqual(self.get()["remaining"], 1)
        now = int(time.time())
        self.run_sql("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                      SELECT engineer_id,epoch,?,?,'model','preparing' FROM org_coding""", now, now+90)
        self.run_sql("UPDATE org_coding SET status='working',turn_id=1,deadline=?", now+90)
        self.assertEqual(self.get()["remaining"], 1)
        self.run_sql("UPDATE org_turns SET status='completed', charged=1, sent_at=?, finished_at=?", now, now)
        self.run_sql("UPDATE org_coding SET status='testing', calls=1")
        self.assertEqual(self.get()["remaining"], 1)
        clients = [self.f.cold(), self.f.cold()]
        def assign(i):
            new = dict(first, request_id=f"next-{i}", description=f"Different request {i}")
            return clients[i].post(fixture.API+"assignment", json=new).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(assign, (0,1)), (200,409))
        after = self.get()
        self.assertEqual((len(after["jobs"]), after["remaining"]), (2,0))

    def test_concurrent_replay_and_stop_preserve_one_receipt(self):
        clients = [self.f.cold() for _ in range(3)]
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = list(executor.map(lambda client: self.post(self.assign, client=client), clients))
        self.assertEqual(results, [results[0]]*3)
        self.assertEqual(len(self.get()["jobs"]), 1)
        self.post(dict(self.assign, description="A different request"), 409)
        self.f.post("control", dict(action="stop", version=2, request_id="stop"))
        self.assertEqual(self.post(self.assign), results[0])
        self.post(dict(self.assign, request_id="other", version=3), 409)
        self.assertEqual(self.get()["jobs"][0]["status"], "stale")

    def test_owner_can_cancel_previously_pinned_work_during_reconfiguration(self):
        self.post(self.assign)
        os.environ["CLOUD_REPOSITORIES"] = REPO+"@"+HEAD
        view = self.get("&job=1")
        self.assertFalse(view["ready"] or view["jobs"][0]["current"])
        self.assertNotIn(self.assign["description"], json.dumps(view))
        self.assertTrue(view["jobs"][0]["cancellable"])
        self.post(dict(self.cancel, job_id=2), 409)
        self.post(self.cancel)
        cloud_source.configure(self.f.service.swarm)
        self.assertEqual(self.get()["repositories"][0]["base"], HEAD)

    def test_replaced_and_removed_pins_keep_only_hosted_status_until_restored(self):
        self._tested()
        for value in (REPO+"@"+"c"*40, ""):
            os.environ["CLOUD_REPOSITORIES"] = value
            cloud_source.configure(self.f.service.swarm)
            for query in ("","&job=1"):
                job, = self.get(query, client=self.f.cold())["jobs"]
                self.assertEqual((job["id"], job["status"], job["historical"]), (1, "ready", True))
                self.assertFalse(job["current"] or job["reviewable"] or job["reassignable"] or job["cancellable"])
                self.assertIn("Restore", job["detail"])
                for hidden in (self.assign["description"], self.assign["registration"], REPO, HEAD, BASE,
                               "amount.py", "trailing zeros", "patch_sha256"):
                    self.assertNotIn(hidden, json.dumps(job))
            self.post(self.review, 409)
        os.environ["CLOUD_REPOSITORIES"] = REPO+"@"+BASE
        cloud_source.configure(self.f.service.swarm)
        job, = self.get("&job=1")["jobs"]
        self.assertTrue(job["reviewable"])
        self.assertEqual(job["patch"], PATCH)
        self.post(self.review)

    def test_no_inference_of_hosted_ownership_from_mutable_registry(self):
        self.post(self.assign)
        self.run_sql("UPDATE org_cloud_jobs SET registration='unrelated'")
        self.assertFalse(self.get()["jobs"])
        self.get("&job=1",409)
        self.post(self.cancel,409)
        self.run_sql("DELETE FROM org_cloud_jobs")
        self.assertFalse(self.get()["jobs"])

    def test_review_is_first_in_briefing_without_code_or_draft_contents(self):
        self._tested()
        response=self.f.owner.get(fixture.API+"briefing")
        self.assertEqual(response.status_code,200,response.text[:260])
        job=response.json()["items"][0]
        self.assertTrue(job["review"])
        self.assertEqual((job["category"],job["id"]),("Patch",1))
        self.assertNotIn("never show this draft",response.text)
        self.assertNotIn("diff --git",response.text)
        self.post(self.review)
        brief=self.f.owner.get(fixture.API+"briefing").json()
        self.assertFalse(brief["items"][0]["review"])

    def test_lazy_patch_review_and_exact_receipt(self):
        self._tested()
        self.assertNotIn("patch", self.get()["jobs"][0])
        job, = self.get("&job=1", client=self.f.cold())["jobs"]
        self.assertTrue(job["reviewable"])
        self.assertEqual(job["patch"], PATCH)
        self.assertNotIn("never show", json.dumps(job))
        self.assertFalse({"branch","pr_url","artifacts","drafts","lease"} & job.keys())
        self.assertEqual(job["receipt"]["head"], HEAD)
        for check in org_engineering._LOCAL:
            self.assertEqual(job["receipt"][check], "passed")
        self.post(dict(self.review, head=BASE), 409)
        self.post(dict(self.review, revision=2), 409)
        self.post(self.cancel, 409)
        self.run_sql("UPDATE org_coding SET patch='changed'")
        self.assertFalse(self.get()["jobs"][0]["reviewable"])
        self.post(self.review, 409)
        self.run_sql("UPDATE org_coding SET patch=?", PATCH)
        self.assertEqual(self.post(self.review), self.post(self.review, client=self.f.cold()))
        result, = self.get("&job=1")["jobs"]
        self.assertEqual((result["status"],result["receipt"]["patch_review"]), ("accepted","approved"))
        self.assertFalse(result["reviewable"] or result["reassignable"])

    def test_failed_checks_without_patch_do_not_transfer_to_next_attempt(self):
        self._tested()
        self.run_sql("""UPDATE org_engineering_receipts SET evidence=json_set(evidence,
                        '$.full.status','failed','$.full.exit',1)""")
        self.run_sql("UPDATE org_coding SET head='',patch='',status='failed'")
        first, = self.get("&job=1")["jobs"]
        self.assertEqual(first["receipt"]["full"], "failed")
        self.assertFalse(first["reviewable"] or first["patch"])
        self.post(dict(self.assign, request_id="retry", case_id=1, revision=1, previous_job_id=1, description=""))
        self.run_sql("UPDATE org_coding SET status='failed' WHERE id=2")
        again, = self.get("&job=2")["jobs"]
        self.assertIsNone(again["receipt"])

    def test_revision_is_separate_approval_against_the_same_pin(self):
        self._tested()
        self.post(dict(self.review, decision="revise", note="Keep the example."))
        prior, = self.get("&job=1")["jobs"]
        self.assertEqual(prior["status"], "revision_requested")
        self.assertTrue(prior["reassignable"])
        follow = dict(self.assign, request_id="follow", case_id=1, revision=2, previous_job_id=1, description="")
        self.post(dict(follow, confirm_sandbox=False), 400)
        self.post(dict(follow, revision=1), 409)
        self.post(follow)
        self.assertIn("Keep the example.", self.get("&job=2")["jobs"][0]["description"])
        self.assertFalse(self.get("&job=1")["jobs"][0]["reassignable"])
        self.post(dict(follow, request_id="obsolete"), 409)

    def test_cursor_remains_stable_after_new_jobs(self):
        with patch.object(cloud_engineering, "_PAGE", 2):
            for i in range(4):
                job = self.post(dict(self.assign, request_id=str(i), description=f"Fix {i}"))
                self.post(dict(self.cancel, request_id=f"cancel-{i}", case_id=job["case_id"], job_id=job["job_id"]))
            first = self.get()
            self.post(dict(self.assign,request_id="new",description="One more issue"))
            second = self.get("&before="+str(first["before"]))
            self.assertEqual([j["id"] for j in first["jobs"]+second["jobs"]], [4,3,2,1])
            self.assertIsNone(second["before"])
        self.get("&job=99",409)
        for query in ("&before=0","&job=1&before=2","&job=1&job=2","&job=-1"):
            self.get(query,400)

    def test_owner_to_worker_to_review_through_provider_and_sandbox_adapters(self):
        # Only this fixed toy project and hand-written response enter the local simulator.
        f = self.f
        source = Path(self.enterContext(TemporaryDirectory())).resolve()
        org_engineering._git(source, "init", "--quiet", "--template=")
        (source/"example.py").write_text("def double(n): return n+1\n")
        org_engineering._git(source, "add", "example.py")
        org_engineering._git(source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                             "commit", "-qm", "Original")
        base = org_engineering._head(source)
        os.environ["CLOUD_REPOSITORIES"] = REPO + "@" + base
        f.post("control", dict(action="stop", request_id="pause", version=2))
        f.save("engineering", 1)
        f.post("control", f.start(2, version=3, request_id="restart", budget=2))
        worker = cloud.Service(f.config, f.pool)
        cloud_source.configure(worker.swarm)
        worker.heartbeat()
        sdk = SimulatedSandbox()
        self.enterContext(patch("studio.cloud_ci._sdk", return_value=sdk))
        self.enterContext(patch.object(cloud_source, "checkout", return_value=nullcontext(source)))
        http = self.enterContext(patch("studio.cloud_provider.HTTPSConnection")).return_value
        proposal = dict(title="Correct double", summary="Double the input.", read=[], search=[], drafts=[],
                        changes=[dict(path="example.py", before="n+1", content="n*2"),
                                 dict(path=builder.TEST, before="", content=builder.REGRESSION)],
                        tests=[builder.TEST])
        http.getresponse.return_value = wire.reply(wire.response(proposal))
        state = self.get()
        repo, = state["repositories"]
        data = dict(self.assign, description="Doubling 2 must return 4.", base=base,
                    registration=repo["registration"], version=state["version"], key_revision=state["key_revision"])
        submitted = self.post(data)
        self.assertTrue(self.worker_step(worker.swarm))
        job, = self.get("&job=1", client=f.cold())["jobs"]
        self.assertEqual((job["status"], job["calls"]), ("ready", 1), job["detail"])
        http.request.assert_called_once()
        args, options = http.request.call_args
        self.assertEqual(args, ("POST", "/v1/responses"))
        self.assertTrue(options["headers"]["Authorization"] == "Bearer "+f.keys["engineering"])
        sent = json.loads(options["body"])
        self.assertEqual(sent["text"]["format"]["name"], "engineering_issue")
        self.assertIn(data["description"], sent["input"])
        self.assertIn("example.py", sent["input"])
        self.assertEqual(sdk.commands, list(org_engineering._LOCAL))
        self.assertEqual(sdk.closed, 5)
        self.assertTrue(job["reviewable"])
        self.assertIn("+def double(n): return n*2", job["patch"])
        self.assertEqual(job["receipt"]["patch_sha256"], sha256(job["patch"].encode()).hexdigest())
        self.assertEqual(org_engineering._head(source), base)
        with org_store.database(self.path) as db:
            turn, = db.execute("SELECT charged,input_tokens,output_tokens FROM org_turns")
            self.assertEqual(tuple(turn), (1, 125, 34))
        self.assertEqual(self.post(data, client=f.cold()), submitted)
        self.post(dict(self.review, head=job["head"], version=state["version"]))
        final, = self.get("&job=1", client=f.cold())["jobs"]
        self.assertEqual(final["receipt"]["patch_review"], "approved")
        self.assertEqual(final["patch"], job["patch"])
