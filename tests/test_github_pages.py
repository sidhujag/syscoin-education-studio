"""A large check suite must be complete before Studio can certify it or spend on repair."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import cloud_github as github
from studio.cloud_github import Client
from studio.org_engineering import Refused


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

    def observe(self, *, change=None, conclusion="failure", deny=False, timeout=False):
        """A retained draft read adapter, not a scheduler or publisher."""
        repo, base, branch = "synthetic/fixture", "b"*40, "codex/studio-1-"+"c"*16
        policy = {repo:dict(branch="main",checks={"test":"actions"})}
        import json
        with patch.dict("os.environ",CLOUD_DRAFT_REPOSITORIES=json.dumps(policy)):
            task=dict(repo=repo,base=base,head=HEAD,branch=branch,number=25,scope=github.fingerprint(repo))
            pr=dict(number=25,state="open",draft=True,
                    base=dict(sha=base,ref="main",repo=dict(full_name=repo)),
                    head=dict(sha=HEAD,ref=branch,repo=dict(full_name=repo)))
            checks=suite(215,conclusion,required=214)
            calls=[]
            allowed=True
            def guard(write):
                self.assertFalse(write)
                if not allowed:
                    raise PermissionError("revoked")
            def transport(method,path,data,check):
                nonlocal allowed
                self.assertEqual(method,"GET")
                self.assertIsNone(data)
                calls.append(path)
                if path.endswith("/pulls/25"):
                    if timeout and len(calls)==5:
                        raise TimeoutError()
                    return deepcopy(pr)
                i=int(parse_qs(urlsplit(path).query).get("page",["1"])[0])
                if i==1 and change:
                    field,value=change
                    if field in ("head","base"):
                        pr[field]["sha"]=value
                    elif field=="repo":
                        pr["head"]["repo"]["full_name"]=value
                    else:
                        pr[field]=value
                if i==3 and deny:
                    allowed=False
                return dict(total_count=len(checks),check_runs=checks[(i-1)*100:i*100])
            if change or deny or timeout:
                with self.assertRaises(PermissionError if deny else TimeoutError if timeout else Refused):
                    Client(transport).observe(task,guard)
                self.assertEqual(len(calls),4 if deny else 5)
            else:
                result=Client(transport).observe(task,guard)
                self.assertEqual(result["ci"],"passed" if conclusion=="success" else "failed")
                self.assertEqual(result.get("_failed_base"),None if conclusion=="success" else base)
                self.assertEqual(calls[0],calls[-1])
                self.assertEqual(len(calls),5)
            return calls

    def test_exact_draft_rechecked_after_multipage_evidence(self):
        for change in (("head","d"*40),("base","d"*40),("repo","other/project"),
                       ("state","closed"),("draft",False),("number",26)):
            with self.subTest(change=change):
                self.observe(change=change)
        self.observe(change=("head","d"*40),conclusion="success")

    def test_final_read_obeys_permission_revoked_on_last_page(self):
        self.observe(deny=True)

    def test_missing_final_read_rechecks_entire_suite_on_explicit_read(self):
        self.assertEqual(self.observe(timeout=True),self.observe())

    def test_unchanged_exact_draft_accepts_final_page_evidence(self):
        self.observe()
        self.observe(conclusion="success")
