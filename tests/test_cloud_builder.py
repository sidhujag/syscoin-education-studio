"""Hosted jobs use the shared transaction interface, local Git and scripted I/O."""

from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_ci, cloud_provider, cloud_source, org_builder
from studio import org_engineering as eng, org_runtime, org_store, organization
from studio.swarm import Swarm
from tests.test_cloud_ci import SimulatedSandbox
from tests.test_cloud_provider import reply, response


NOW = 1_800_000_000
SOURCES = Path(__file__).resolve().parents[1]/"sources"
REPO = "example/rounding"
TEST = "tests/test_double.py"
REGRESSION = """import unittest
from example import double

class Double(unittest.TestCase):
    def test_two(self):
        self.assertEqual(double(2), 4)
"""


class BuilderFixture:
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        for target in ("socket.socket.connect", "socket.getaddrinfo", "studio.org_pull.submit",
                       "studio.org_pull.verify_origin", "studio.codex_runner.request",
                       "studio.org_native_ci.run", "studio.org_ci.run"):
            unused = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(unused.assert_not_called)
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.home/"original"
        self.source.mkdir()
        eng._git(self.source, "init", "--quiet", "--template=")
        (self.source/"example.py").write_text("def double(n): return n+1\n")
        eng._git(self.source, "add", "example.py")
        eng._git(self.source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "Base")
        self.base = eng._head(self.source)
        os.environ["CLOUD_REPOSITORIES"] = f"{REPO}@{self.base}"
        self.checkout = self.enterContext(patch.object(cloud_source, "checkout",
                                                      return_value=nullcontext(self.source)))
        self.launch = cloud_ci._launch
        self.check = self.enterContext(patch.object(cloud_ci, "_launch", side_effect=self.sandbox))
        self.ci = self.enterContext(patch.object(cloud_ci, "run", wraps=cloud_ci.run))
        self.http = self.enterContext(patch.object(cloud_provider, "HTTPSConnection")).return_value
        self.http.request.side_effect = self.send
        self.http.getresponse.side_effect = self.answer
        self.before = self.during = self.during_ci = lambda: None
        self.sent = []
        self.fail_first = False
        self.swarm = Swarm(self.home/"state.sqlite", SOURCES)
        self.path = self.swarm.db_path = self.workspace()
        self.swarm.org_api_model = "hosted-issue-model"
        self.swarm.org_api_request = cloud_provider.Provider(self.fail, for_sector=self.load)
        self.swarm.org_cloud_engineering = True
        self.swarm.org_parallelism = 4
        registration, = cloud_source.configure(self.swarm)
        self.control("start", budget=10, concurrency=4)
        self.identity = self.row("SELECT identity FROM org_repositories")[0]
        self.approval = dict(repo=REPO, base=self.base, registration=registration["registration"],
                             approved=True, submit_pr=False, model=self.swarm.org_api_model,
                             confirm_source=True, confirm_sandbox=True)
        self.control("code_issue", description="Fix double and draft one X post.", **self.approval)

    def control(self, action, request_id=None, **fields):
        with org_store.database(self.path) as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.swarm, dict(request_id=request_id or action, action=action, version=version, **fields),
                                now=NOW)

    def row(self, query="SELECT * FROM org_coding"):
        with org_store.database(self.path) as db:
            row, = db.execute(query)
            return row

    def process(self):
        return org_builder.process(self.swarm, lambda: NOW)

    def load(self, sector):
        self.assertEqual(sector, "engineering")
        self.before()
        return "fixture-engineering"

    def send(self, method, endpoint, *, body, headers):
        data = json.loads(body)
        self.assertEqual((method,endpoint), ("POST","/v1/responses"))
        self.assertEqual(headers["Authorization"], "Bearer fixture-engineering")
        self.assertEqual(data["text"]["format"]["name"], "engineering_issue")
        self.assertEqual((data["model"], data["reasoning"]["effort"]), ("hosted-issue-model", "high"))
        self.assertFalse(data["store"])
        context = json.loads(data["input"])
        self.assertTrue(any(item["path"] == "example.py" for item in context["files"]))
        self.sent.append(context)
        self.during()

    def answer(self):
        result = dict(changes=[dict(path="example.py", before="n+1", content="n*2"),
                               dict(path=TEST, before="", content=REGRESSION)],
                      tests=[TEST], title="Fix double", summary="Double the input.",
                      drafts=[dict(channel="X", text="Proposed a correction.")], read=[], search=[])
        return reply(response(result, usage=dict(input_tokens=13, output_tokens=8)))

    def sandbox(self, folder, step, tests, extra, guard, *, on_start, studio=False):
        self.assertEqual((tests,extra), ([TEST],None))
        self.assertIn("n+1" if step=="reproduction" else "n*2", (folder/"src/example.py").read_text())
        self.assertEqual((folder/"src"/TEST).read_text(), REGRESSION)
        on_start(step)
        self.during_ci()
        guard()
        fail = self.fail_first and len(self.sent) == 1 and step == "full"
        return int(fail or step=="reproduction"), b"fixture assertion failed" if fail else b"verified", b"id"

    def check_ready(self):
        self.assertTrue(org_runtime.process_one(self.swarm, clock=lambda: NOW))
        self.assertFalse(self.process())
        self.path = self.swarm.db_path = self.workspace()
        job = self.row()
        self.assertEqual(job["status"], "ready", job["detail"])
        self.assertEqual(job["calls"], 1)
        self.assertIn("+def double(n): return n*2", job["patch"])
        self.assertEqual(json.loads(job["drafts"])[0]["channel"], "X")
        receipt = self.row("SELECT * FROM org_engineering_receipts")
        self.assertEqual(receipt["repo_digest"], self.identity)
        self.assertEqual(receipt["head"], job["head"])
        self.assertEqual(receipt["patch_sha256"], sha256(job["patch"].encode()).hexdigest())
        with org_store.database(self.path) as db:
            report = eng.summary(db, job["case_id"])
            self.assertEqual(report["patch_review"], "pending")
            self.assertTrue(all(report[k] == "passed" for k in eng._LOCAL))
        turn = self.row("SELECT * FROM org_turns")
        self.assertEqual((turn["model"], turn["charged"], turn["input_tokens"], turn["output_tokens"]),
                         ("hosted-issue-model", 1, 13, 8))
        self.assertEqual(self.http.request.call_count, 1)
        self.assertEqual(self.check.call_count, 5)
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 5)
        self.assertFalse(self.ci.call_args.args[5].parent.exists())
        self.assertFalse((self.home/"coding").exists())
        self.assertEqual(eng._head(self.source), self.base)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use a disposable loopback Postgres database")
class PostgresAssignment(BuilderFixture, TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())
        super().setUp()

    def workspace(self):
        from studio.pg_workspace import Workspace
        return Workspace(self.pool, SOURCES)

    def test_tested_patch_and_receipts_survive_reopening_postgres(self):
        self.check_ready()


class HostedAssignments(BuilderFixture, TestCase):
    def workspace(self):
        path = self.home/"state.sqlite"
        org_store.init(path, NOW)
        return SimpleNamespace(org_database=lambda write=False: org_store.database(path, write=write))

    def test_tested_head_and_evidence_survive_disposable_workspace(self):
        self.check_ready()

    def test_one_repair_records_both_attempts_and_cleans_up(self):
        self.fail_first = True
        self.assertTrue(self.process())
        self.assertEqual(self.row()["status"], "ready")
        self.assertEqual(self.row()["calls"], 2)
        self.assertIn("fixture assertion failed", self.sent[1]["feedback"])
        self.assertEqual(self.row("SELECT count(*) FROM org_engineering_receipts")[0], 2)
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 10)
        self.assertTrue(all(not call.args[5].parent.exists() for call in self.ci.call_args_list))

    def test_stop_before_send_prevents_charges(self):
        self.before = lambda: self.control("stop")
        self.assertTrue(self.process())
        self.assertFalse(self.sent)
        self.assertEqual(self.row()["calls"], 0)
        self.assertEqual(self.row("SELECT charged FROM org_turns")[0], 0)
        self.check.assert_not_called()

    def test_revoked_model_after_send_preserves_only_usage(self):
        self.during = lambda: setattr(self.swarm, "org_api_model", "other-model")
        self.assertTrue(self.process())
        self.assertEqual(tuple(self.row("SELECT charged,input_tokens,output_tokens FROM org_turns")), (1,13,8))
        self.assertFalse(self.row()["patch"])
        self.check.assert_not_called()

    def test_stop_during_checks_discards_artifacts_and_late_evidence(self):
        self.during_ci = lambda: self.control("stop")
        self.assertTrue(self.process())
        self.assertFalse(self.ci.call_args.args[5].parent.exists())
        self.assertEqual(self.row("SELECT count(*) FROM org_engineering_receipts")[0], 0)
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 1)
        self.assertFalse(self.row()["patch"])

    def test_vm_transport_error_records_only_the_creation_attempt(self):
        sdk = SimulatedSandbox()
        sdk.failure = "transport"
        self.check.side_effect = self.launch
        with patch.object(cloud_ci, "_sdk", return_value=sdk):
            self.assertTrue(self.process())
        self.assertEqual(self.row()["status"], "failed")
        self.assertEqual((len(sdk.creations),sdk.closed), (1,1))
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 1)
        self.assertEqual(self.row("SELECT count(*) FROM org_engineering_receipts")[0], 0)

    def test_sdk_unavailable_before_creation_does_not_count_an_attempt(self):
        self.check.side_effect = self.launch
        with patch.object(cloud_ci, "_sdk", side_effect=ImportError):
            self.assertTrue(self.process())
        self.assertEqual(self.row()["status"], "failed")
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 0)

    def preflight_rejection(self, limit, size):
        with patch.object(cloud_ci, limit, size):
            self.assertTrue(self.process())
        job = self.row()
        self.assertEqual((job["status"],job["calls"]), ("failed",0))
        self.assertIn("cloud check size limit", job["detail"])
        self.assertEqual(self.row("SELECT count(*) FROM org_turns")[0], 0)
        self.http.request.assert_not_called()
        self.ci.assert_not_called()

    def test_uncompressed_tree_limit_checked_before_inference(self):
        self.preflight_rejection("_MAX_SOURCE", (self.source/"example.py").stat().st_size-1)

    def test_compressed_upload_limit_includes_runner_before_inference(self):
        self.preflight_rejection("_MAX_UPLOAD", 100)

    def test_overlay_rechecked_after_inference_before_sandbox(self):
        self.check.side_effect = self.launch
        with patch.object(cloud_ci, "_MAX_SOURCE", (self.source/"example.py").stat().st_size), \
             patch.object(cloud_ci, "_sdk") as sdk:
            self.assertTrue(self.process())
        self.assertEqual(self.row()["calls"], 1)
        self.assertIn("cloud check size limit", self.row()["detail"])
        self.assertEqual(self.row("SELECT sandbox_starts FROM org_cloud_jobs")[0], 0)
        sdk.assert_not_called()

    def test_shared_backoff_and_missing_authorization_block_checkout(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_api_capacity SET retry_at=?", (NOW+10,))
        self.assertFalse(self.process())
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_api_capacity SET retry_at=0")
            db.execute("DELETE FROM org_api_start")
        self.assertFalse(self.process())
        self.assertEqual(self.row()["status"], "queued")
        self.checkout.assert_not_called()

    def test_opt_in_is_required_before_checkout_and_at_send(self):
        self.swarm.org_cloud_engineering = False
        self.assertFalse(self.process())
        self.checkout.assert_not_called()
        self.swarm.org_cloud_engineering = True
        self.before = lambda: setattr(self.swarm, "org_cloud_engineering", False)
        self.assertTrue(self.process())
        self.http.request.assert_not_called()
        self.assertEqual(self.row()["calls"], 0)
        self.assertEqual(self.row("SELECT charged FROM org_turns")[0], 0)

    def test_sibling_backoff_while_preparing_prevents_send(self):
        def pause():
            with org_store.database(self.path, write=True) as db:
                db.execute("UPDATE org_api_capacity SET retry_at=?", (NOW+90,))
        self.before = pause
        self.assertTrue(self.process())
        self.http.request.assert_not_called()
        self.assertEqual(self.row()["calls"], 0)
        self.assertEqual(self.row("SELECT charged FROM org_turns")[0], 0)

    def test_engineering_rate_limit_holds_shared_capacity_without_reissuing(self):
        self.http.getresponse.side_effect = [reply({"error":{"code":"rate_limit_exceeded"}}, 429,
                                                   **{"Retry-After":"70"})]
        self.assertTrue(self.process())
        self.assertFalse(self.process())
        self.assertEqual(self.http.request.call_count, 1)
        self.assertEqual(tuple(self.row("SELECT effective,retry_at FROM org_api_capacity")), (2,NOW+70))
        self.assertEqual(self.row()["calls"], 1)
        self.assertEqual(tuple(self.row("SELECT charged,status FROM org_turns")), (1,"failed"))
        self.check.assert_not_called()

    def test_revoked_repository_blocks_send(self):
        self.before = lambda: os.environ.pop("CLOUD_REPOSITORIES")
        self.assertTrue(self.process())
        self.assertEqual(self.row()["calls"], 0)
        self.http.request.assert_not_called()
        self.check.assert_not_called()

    def test_source_revoked_during_response_blocks_sandbox(self):
        self.during = lambda: os.environ.pop("CLOUD_REPOSITORIES")
        self.assertTrue(self.process())
        self.assertEqual(self.row()["calls"], 1)
        self.assertEqual(self.row("SELECT output_tokens FROM org_turns")[0], 8)
        self.ci.assert_not_called()

    def test_missing_hosted_assignment_marker_never_loads_source(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("DELETE FROM org_cloud_jobs")
        self.process()
        self.checkout.assert_not_called()
        self.http.request.assert_not_called()

    def competing(self, remaining, preparing=False):
        self.control("code_issue", request_id="second", description="Another issue", **self.approval)
        with org_store.database(self.path, write=True) as db:
            # Usually both jobs pick the same engineer. Put a second engineer
            # on the other case to exercise simultaneous worker admission.
            db.execute("""UPDATE org_coding SET engineer_id=(
                     SELECT id FROM org_members WHERE sector='engineering' AND active
                     AND id!=org_coding.engineer_id ORDER BY id LIMIT 1) WHERE id=2""")
            ctl = org_store.settings(db)
            db.executemany("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,charged,sent_at)
                              VALUES('coordinator',?,?,?,'fixture','completed',1,?)""",
                           [(ctl["epoch"],NOW-100,NOW-50,NOW-100)]*(ctl["budget"]-remaining))
            first, lease = org_builder._claim(db,self.swarm,NOW)
            self.assertEqual(first, 1)
            if preparing:
                engineer, = db.execute("SELECT engineer_id FROM org_coding WHERE id=1").fetchone()
                key,_,_ = org_runtime._reserve(db,ctl,engineer,NOW,slot="Org worker 1",
                                               model=self.swarm.org_api_model)
                db.execute("UPDATE org_coding SET turn_id=? WHERE id=1", (key,))
        return org_builder.Assignment(self.swarm,lambda: NOW,first,lease)

    def test_older_job_keeps_allowance_during_checkout_and_testing(self):
        first = self.competing(5)
        self.assertFalse(self.process())
        self.checkout.assert_not_called()
        observed = []
        def sibling():
            self.during_ci = lambda: None
            observed.append(self.process())
        self.during_ci = sibling
        first.run()
        self.assertEqual(observed, [False])
        self.assertTrue(self.process())
        self.assertEqual(self.row("SELECT count(*) FROM org_coding WHERE status='ready'")[0], 2)

    def test_older_preparation_counts_once_with_six_calls_left(self):
        self.competing(6, preparing=True)
        self.assertTrue(self.process())
        self.assertEqual(self.row("SELECT status FROM org_coding WHERE id=2")[0], "ready")
        self.assertEqual(self.http.request.call_count, 1)

    def test_expired_older_assignment_releases_the_last_call(self):
        self.competing(1)
        self.assertFalse(self.process())
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_coding SET deadline=? WHERE id=1", (NOW,))
        self.assertTrue(self.process())
        self.assertEqual(self.row("SELECT status FROM org_coding WHERE id=2")[0], "ready")
        self.assertEqual(self.http.request.call_count, 1)

    def test_ordinary_tick_cannot_take_the_jobs_slot_during_checkout_or_ci(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_api_capacity SET approved=1,effective=1")
            claim = org_builder._claim(db,self.swarm,NOW)
        self.assertFalse(org_runtime.process_one(self.swarm, clock=lambda: NOW))
        self.http.request.assert_not_called()
        def ordinary_turn():
            self.during_ci = lambda: None
            self.assertFalse(org_runtime.process_one(self.swarm, clock=lambda: NOW))
        self.during_ci = ordinary_turn
        org_builder.Assignment(self.swarm,lambda: NOW,*claim).run()
        self.assertEqual(self.row()["status"], "ready")
        self.assertEqual(self.http.request.call_count, 1)

    def test_native_registration_never_runs(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_repositories SET runner='{}'")
        self.assertTrue(self.process())
        self.assertEqual(self.row()["status"], "failed")
        self.checkout.assert_not_called()

    def test_requeued_local_head_cannot_be_submitted(self):
        with org_store.database(self.path, write=True) as db:
            db.execute("UPDATE org_repositories SET can_submit=1")
            db.execute("UPDATE org_coding SET submit_pr=1,head=?", ("a"*40,))
        self.assertTrue(self.process())
        self.assertFalse(self.sent)
        self.assertEqual(self.row()["status"], "failed")
        self.assertFalse(self.row()["pr_url"])
        self.checkout.assert_not_called()
