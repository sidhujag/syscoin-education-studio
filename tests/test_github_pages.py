"""A large check suite must be complete before Studio can certify it or spend on repair."""

from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from studio.cloud_github import Client
from tests import test_org_ci_followup as fixture


HEAD = "a"*40
CHECKS = {"checks": {"test": "actions"}}


def suite(count, result="success", *, required=0, head=HEAD):
    return [dict(name="test" if i == required else f"other{i}", head_sha=head, app=dict(slug="actions"),
                 status="completed", conclusion=result if i == required else "success") for i in range(count)]


class Pages(TestCase):
    def check(self, runs, *, change=None, entry=CHECKS):
        pages = []

        def read(path):
            parts = urlsplit(path)
            self.assertEqual(parts.path, f"/commits/{HEAD}/check-runs")
            query = parse_qs(parts.query)
            self.assertEqual((query["filter"], query["per_page"]), (["latest"], ["100"]))
            page = int(query.get("page", ["1"])[0])
            pages.append(page)
            self.assertEqual(page, len(pages))
            response = dict(total_count=len(runs), check_runs=runs[(page-1)*100:page*100])
            if change:
                change(page, response)
            return response

        result = Client._ci(read, entry, HEAD)
        return result, len(pages)

    def test_original_boundary_and_required_check_on_later_pages(self):
        for n in (100, 101, 200, 215, 1000):
            for i in (0, n-1):
                for outcome in ("success", "failure"):
                    with self.subTest(total=n, required=i, outcome=outcome):
                        expected = ("passed", [], False) if outcome == "success" else ("failed", ["test"], True)
                        self.assertEqual(self.check(suite(n, outcome, required=i)), (expected, (n+99)//100))

    def test_trusted_app_and_every_required_check_must_finish(self):
        runs = suite(101, "failure")
        entry = {"checks": {"test": "actions", "build": "ci"}}
        runs[-1]["name"] = "build"
        self.assertEqual(self.check(runs, entry=entry)[0], ("failed", ["test"], False))
        runs[-1]["app"] = {"slug": "ci"}
        self.assertEqual(self.check(runs, entry=entry)[0], ("failed", ["test"], True))
        for key, value in (("head_sha", "b"*40), ("status", "queued"), ("conclusion", "cancelled")):
            with self.subTest(key=key):
                self.assertFalse(self.check(runs[:-1]+[{**runs[-1], key:value}], entry=entry)[0][2])

    def test_incomplete_or_duplicate_evidence_cannot_pass_or_trigger_repair(self):
        for result in ("success", "failure"):
            runs = [dict(row, id=i+1) for i, row in enumerate(suite(201, result))]
            for fault in ("repeat_run", "repeat_required", "missing_page", "bad_total", "smaller",
                          "too_many", "wrong_head", "missing_id", "inconsistent_ids", "bad_page"):
                def change(page, response):
                    if page != 2:
                        return
                    rows = response["check_runs"]
                    if fault == "repeat_run":
                        rows[-1] = dict(rows[-1], id=2)
                    elif fault == "repeat_required":
                        rows[-1] = dict(rows[-1], name="test")
                    elif fault == "missing_page":
                        response["check_runs"] = []
                    elif fault == "bad_total":
                        response["total_count"] = True
                    elif fault == "smaller":
                        response["total_count"] = 200
                    elif fault == "too_many":
                        rows.append(runs[-1])
                    elif fault == "wrong_head":
                        rows[-1] = dict(rows[-1], head_sha="b"*40)
                    elif fault == "missing_id":
                        rows[-1] = dict(rows[-1], id=None)
                    elif fault == "inconsistent_ids":
                        rows[-1] = {k:v for k,v in rows[-1].items() if k!="id"}
                    elif fault == "bad_page":
                        del response["check_runs"]
                with self.subTest(result=result, fault=fault):
                    (state, _, certified), _ = self.check(runs, change=change)
                    self.assertNotEqual(state, "passed")
                    self.assertFalse(certified)

    def test_bound_and_zero(self):
        self.assertEqual(self.check([]), (("pending", [], False), 1))
        for result in ("success", "failure"):
            (state, _, certified), pages = self.check(suite(1001, result))
            self.assertFalse(certified)
            self.assertNotEqual(state, "passed")
            self.assertLessEqual(pages, 10)

    def draft(self):
        worker = fixture.Followup()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        worker.assign()
        runs = suite(101, "failure", required=100, head=worker.head)
        runs[-1] = worker.check
        worker.checks = dict(total_count=101, check_runs=runs[:100])
        return worker

    def test_draft_holds_on_partial_evidence_then_uses_page_two_after_restart(self):
        worker = self.draft()
        second = dict(total_count=101, check_runs=[])
        original = worker.client.transport

        def transport(method, path, data, guard):
            if path.endswith("&page=2"):
                self.assertEqual(method, "GET")
                return second
            return original(method, path, data, guard)

        worker.client.transport = transport
        self.assertTrue(worker.poll())
        self.assertNotIn("followup", worker.status())
        self.assertIn("Automatic repair held",worker.status()["ci_note"])
        worker.reopen()
        second["check_runs"] = [worker.check]
        self.assertTrue(worker.poll())
        self.assertIn("recorded", worker.status()["followup"])
        self.assertNotIn("ci_note",worker.status())
        self.assertEqual(worker.status()["failed"], ["build"])
        worker.reopen()
        second["check_runs"] = []
        self.assertTrue(worker.poll())
        self.assertIn("stopped", worker.status()["followup"])
        self.assertEqual(worker.f.one("SELECT count(*) FROM org_grant_claims")[0], 1)

    def test_page_two_timeout_leaves_unconfirmed_and_rechecks_same_draft_after_restart(self):
        worker = self.draft()
        original = worker.client.transport
        pages = []

        def transport(method, path, data, guard):
            if path.endswith("&page=2"):
                pages.append((method,path))
                if len(pages)==1:
                    raise TimeoutError()
                return dict(total_count=101, check_runs=[worker.check])
            return original(method, path, data, guard)

        worker.client.transport = transport
        self.assertTrue(worker.poll())
        worker.reopen()
        self.assertTrue(worker.status()["unconfirmed"])
        self.assertNotIn("followup",worker.status())
        self.assertTrue(worker.poll())
        self.assertEqual(len(pages),2)
        self.assertEqual(pages[0],pages[1])
        self.assertEqual(pages[0][0],"GET")
        self.assertIn("recorded",worker.status()["followup"])
        self.assertEqual(worker.f.one("SELECT count(*) FROM org_grant_claims")[0],1)

    def test_withdrawn_permission_between_pages_blocks_next_request(self):
        worker = self.draft()
        original = worker.client.transport
        requested = []

        def transport(method, path, data, guard):
            requested.append(path)
            response = original(method, path, data, guard)
            if "check-runs?" in path:
                worker.setup.decide(dict(action="revoke",id=2,revision=1,request_id="withdraw-draft"))
            return response

        worker.client.transport = transport
        self.assertTrue(worker.poll())
        worker.reopen()
        self.assertEqual(len(requested),2)
        self.assertTrue(requested[-1].endswith("per_page=100"))
        self.assertTrue(worker.status()["unconfirmed"])
        self.assertNotIn("followup",worker.status())
        self.assertEqual(worker.f.one("SELECT count(*) FROM org_grant_claims")[0],1)

    def changing_draft(self, field, *, conclusion="failure"):
        """Capture independent API snapshots around three pages of real watcher reads."""
        from copy import deepcopy
        worker = self.draft()
        original = worker.client.transport
        checks = suite(215, head=worker.head)
        checks[-1] = dict(worker.check, conclusion=conclusion)
        requests = []
        pull = f"/repos/{fixture.REPO}/pulls/25"

        def transport(method, path, data, guard):
            requests.append((method, path))
            if path == pull:
                if field == "timeout" and len(requests) == 5:
                    raise TimeoutError()
                return deepcopy(original(method, path, data, guard))
            page = int(parse_qs(urlsplit(path).query).get("page", ["1"])[0])
            if page == 1 and len(requests) == 2:
                if field in ("head", "base"):
                    worker.pr[field]["sha"] = "b"*40
                elif field == "closed":
                    worker.pr["state"] = "closed"
                elif field == "draft":
                    worker.pr["draft"] = False
                elif field == "number":
                    worker.pr["number"] += 1
                elif field == "repo":
                    worker.pr["head"]["repo"]["full_name"] = "other/project"
            if page == 3 and field == "withdraw":
                worker.setup.decide(dict(action="revoke", id=2, revision=1, request_id="last-page"))
            return dict(total_count=len(checks), check_runs=checks[(page-1)*100:page*100])

        worker.client.transport = transport
        self.assertTrue(worker.poll())
        worker.reopen()
        self.assertTrue(all(method == "GET" for method, _ in requests))
        self.assertEqual(requests[0][1], pull)
        self.assertTrue(requests[3][1].endswith("&page=3"))
        self.assertEqual([path for _, path in requests[4:]], [] if field == "withdraw" else [pull])
        self.assertEqual(worker.f.one("SELECT count(*) FROM org_grant_claims")[0], 1)
        self.assertEqual(worker.setup.job()["id"], 1)
        if field:
            self.assertTrue(worker.status()["unconfirmed"])
            self.assertNotIn("followup", worker.status())
            self.assertNotIn("ci", worker.status())
        return worker

    def test_exact_draft_rechecked_after_multipage_failure(self):
        for field in ("head", "base", "closed", "draft", "number", "repo"):
            with self.subTest(field=field):
                self.changing_draft(field)

    def test_moved_head_cannot_certify_a_multipage_pass(self):
        self.changing_draft("head", conclusion="success")

    def test_final_read_obeys_permission_revoked_on_last_page(self):
        self.changing_draft("withdraw")

    def test_missing_final_read_rechecks_the_whole_suite_after_restart(self):
        worker = self.changing_draft("timeout")
        self.assertTrue(worker.poll())
        worker.reopen()
        self.assertIn("recorded", worker.status()["followup"])
        self.assertEqual(worker.status()["failed"], ["build"])
        self.assertEqual(worker.f.one("SELECT count(*) FROM org_grant_claims")[0], 1)

    def test_unchanged_draft_can_still_use_failure_at_end_of_page_three(self):
        worker = self.changing_draft(None)
        self.assertIn("recorded", worker.status()["followup"])
        self.assertEqual(worker.status()["failed"], ["build"])
