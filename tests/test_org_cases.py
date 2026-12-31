"""Synthetic, offline owner workflows for public support and daily assignments."""
from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_cases as cases, org_store as store
from tests import historical_workspace_fixture as turns


ISSUE = "https://github.com/syscoin/syscoin/issues/123"
POST = "https://x.com/dev/status/123"
EVIDENCE = "https://docs.syscoin.org/quickstart"
ANSWER = "Run the documented example on testnet."
BRIEF = dict(approved=True, title="Quickstart failure", lead_id="developers", due_at=turns.NOW+60,
             call_budget=4, criteria="Reproduce the issue.", next_action="Confirm the installed SDK.")


class DailyQueue(TestCase):
    def setUp(self):
        self.r = turns.History()
        self.addCleanup(self.r.doCleanups)
        self.r.setUp()
        self.r.stop()
        self.addCleanup(self.assertEqual,self.r.sent,[])
        self.addCleanup(self.r.request.assert_not_called)

    def send(self, **data):
        with store.database(self.r.path,write=True) as db:
            return cases.act(db,self.r.now,data)

    def create(self, url=ISSUE, **kw):
        return self.send(action="case_create",url=url,**{**BRIEF,**kw})

    def change(self, operation, **kw):
        return self.send(**{"action":"case_update","case_id":1,"revision":self.card()["revision"],
                            "operation":operation,**kw})

    def queue(self):
        with store.database(self.r.path) as db:
            return cases.board(db,self.r.now)

    def card(self):
        card, = self.queue()["cases"]
        return card

    def context(self, who="developers"):
        data = {}
        with store.database(self.r.path) as db:
            cases.attach(db,store.member(db,who),self.r.now,data)
        return data

    def current(self, context):
        with store.database(self.r.path) as db:
            return cases.current(db,context)

    def test_same_issue_and_comment_merge_once_in_parallel_and_keep_the_first_plan(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            answers = list(workers.map(self.create,[ISSUE,ISSUE+"?utm_source=x"]*4))
        self.assertEqual(answers,[{"case_id":1,"revision":1}]*8)
        comment = ISSUE+"#issuecomment-42"
        self.create(comment,lead_id="marketing")
        self.create(comment.replace("issues","pull").replace("syscoin","SYSCOIN"))
        self.assertEqual(self.card()["lead_id"],"developers")
        self.assertEqual(self.card()["revision"],2)
        thread, = self.card()["threads"]
        self.assertEqual([s["url"] for s in thread["sources"]],[ISSUE,comment])
        self.assertEqual(self.card()["status"],"unanswered")
        self.change("plan",criteria=BRIEF["criteria"])
        self.assertEqual(self.card()["revision"],2)
        self.create(POST)
        self.create("https://twitter.com/other/status/123")
        self.assertEqual(self.queue()["counts"]["open"],2)
        with self.assertRaises(store.Conflict):
            self.send(action="case_update",operation="link",case_id=1,revision=2,url=POST,approved=True)

    def test_github_namespace_is_exact_and_not_project_specific(self):
        external="https://github.com/Other-Team/Project/issues/123"
        self.create(external)
        self.create(external.replace("issues","pull")+"#issuecomment-42")
        self.create(ISSUE)
        with store.database(self.r.path) as db:
            threads=dict(db.execute("SELECT thread,url FROM org_case_threads"))
        self.assertEqual(threads,{"github:other-team/project#123":external.lower(),
                                  "github:syscoin/syscoin#123":ISSUE})
        self.assertEqual(cases._public(ISSUE),("github:syscoin/syscoin#123","github:syscoin/syscoin#123",ISSUE))
        self.assertEqual(cases._public(external+"?utm_source=public"),
                         ("github:other-team/project#123","github:other-team/project#123",external.lower()))
        with store.database(self.r.path,write=True) as db:
            cases.act(db,self.r.now,dict(action="case_update",case_id=1,revision=2,operation="draft",draft=ANSWER,evidence=EVIDENCE))
            # The same number and anchor in another namespace cannot verify the reply.
            with self.assertRaises(ValueError):
                cases.act(db,self.r.now,dict(action="case_update",case_id=1,revision=3,operation="verify",
                    url=external,reply_url=ISSUE+"#issuecomment-43",approved=True,observed=ANSWER))
            cases.act(db,self.r.now,dict(action="case_update",case_id=1,revision=3,operation="verify",
                url=external,reply_url=external+"#issuecomment-43",approved=True,observed=ANSWER))
            self.assertEqual(db.execute("SELECT status FROM org_cases WHERE id=1").fetchone()[0],"answered")
            self.assertEqual(db.execute("SELECT status FROM org_cases WHERE id=2").fetchone()[0],"unanswered")

    def test_owner_records_and_checks_nonproject_public_citation(self):
        url="https://docs.python.org/3/library/pathlib.html#methods"
        self.create("https://github.com/Other-Team/Project/issues/123")
        self.change("evidence",note="Compared the public API reference.",evidence=url)
        self.assertEqual(self.card()["evidence"],url)
        self.change("draft",draft=ANSWER,evidence=url)
        self.assertEqual(self.card()["citation"],url)
        reply="https://github.com/other-team/project/issues/123#issuecomment-42"
        self.change("verify",url="https://github.com/other-team/project/issues/123",
                    reply_url=reply,approved=True,observed=ANSWER)
        self.assertEqual(self.card()["status"],"answered")
        self.assertEqual(self.card()["threads"][0]["reply_url"],reply)

    def test_github_raw_path_does_not_alias_ascii_namespace(self):
        valid="https://github.com/Kteam/Krepo/issues/123"
        bad=(
            valid.replace("Kteam","Kteam"),valid.replace("Krepo","Krepo"),
            valid.replace("Kteam","%4Bteam"),valid.replace("Krepo","%E2%84%AArepo"),
            valid.replace("Kteam","Kteam%2Fother"),valid.replace("Krepo",".."),
        )
        for raw in bad:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                self.create(raw)
        self.create(valid)
        self.change("draft",draft=ANSWER,evidence=EVIDENCE)
        for raw in bad:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                self.change("verify",url=valid,reply_url=raw+"#issuecomment-42",approved=True,observed=ANSWER)
        self.assertEqual(self.card()["status"],"drafted")
        self.change("verify",url=valid,reply_url=valid+"#issuecomment-42",approved=True,observed=ANSWER)
        self.assertEqual(self.card()["status"],"answered")
        with store.database(self.r.path) as db:
            self.assertEqual(list(map(tuple,db.execute("SELECT thread,url FROM org_case_threads"))),
                             [("github:kteam/krepo#123",valid.lower())])

    def test_handoff_owner_decision_overdue_restart_and_stale_update(self):
        self.create()
        self.change("evidence",note="Reproduced on a clean checkout.",evidence=EVIDENCE)
        self.change("decision",note="Publish a temporary workaround?")
        old = self.context()
        self.change("plan",lead_id="engineering",remaining_calls=2,request_id="receipt-1")
        self.assertFalse(self.current(old))
        self.r.now += 120
        self.r.restart()
        self.assertEqual(self.queue()["counts"],dict(open=1,decisions=1,overdue=1))
        card = self.card()
        self.assertEqual(card["lead_id"],"engineering")
        self.assertEqual(card["remaining_calls"],2)
        self.assertEqual(card["history"][0]["request_id"],"receipt-1")
        self.assertEqual(card["criteria"],BRIEF["criteria"])
        self.assertEqual(card["evidence"],EVIDENCE)
        self.assertTrue(card["decision"])
        with self.assertRaises(store.Conflict):
            self.change("resolve",revision=3,note="Stale.")
        self.change("resolve",note="Save the workaround for review.")
        self.assertFalse(self.card()["decision"])
        self.assertEqual(self.context(),{})
        self.assertEqual(self.context("engineering")["daily_cases"][0]["pending_decision"],0)
        self.assertEqual(self.card()["call_budget"],BRIEF["call_budget"])
        self.assertEqual(self.card()["remaining_calls"],2)
        self.assertFalse(self.r.rows("SELECT 1 FROM org_shared_work WHERE enabled=1"))

    def test_reconcile_exact_reply_per_thread_reopen_and_retain_history(self):
        self.create()
        self.change("link",url=POST,approved=True)
        self.change("wait",note="Awaiting a tagged release.")
        self.assertEqual(self.card()["status"],"waiting_release")
        reply = dict(url=ISSUE,reply_url=ISSUE+"#issuecomment-17",approved=True,observed=ANSWER)
        with self.assertRaises(store.Conflict):
            self.change("verify",**reply)
        self.change("draft",draft=ANSWER,evidence=EVIDENCE)
        self.assertEqual(self.card()["status"],"drafted")
        for bad in (dict(approved=False),dict(reply_url=ISSUE),dict(reply_url=ISSUE+"9#issuecomment-17"),
                    dict(url=ISSUE+"#issuecomment-53"),dict(observed="X"*1801)):
            with self.assertRaises(ValueError):
                self.change("verify",**{**reply,**bad})
        self.change("verify",**{**reply,"observed":ANSWER+" "})
        self.assertEqual(self.card()["status"],"uncertain")
        self.assertIsNone(self.card()["answered_at"])
        self.change("verify",**reply)
        self.assertEqual(self.queue()["counts"]["open"],1)
        self.change("decision",note="Proceed?")
        x = dict(url=POST,reply_url="https://x.com/syscoin/status/457",approved=True,observed=ANSWER)
        with self.assertRaises(store.Conflict):
            self.change("verify",**x)
        self.change("resolve",note="Owner checked the reply.")
        self.change("verify",**x)
        self.assertEqual(self.card()["answered_at"],self.r.now)
        self.assertEqual(self.queue()["counts"]["open"],0)
        self.assertEqual(self.context(),{})
        self.create(ISSUE)
        self.create(reply["reply_url"])
        self.create(x["reply_url"])
        self.assertEqual(self.card()["status"],"answered")
        self.create(ISSUE+"#issuecomment-18")
        self.assertEqual(self.card()["status"],"reopened")
        self.assertFalse(self.card()["draft"])
        self.assertIsNone(self.card()["answered_at"])
        self.change("draft",draft=ANSWER,evidence=EVIDENCE)
        with self.assertRaises(store.Conflict):
            self.change("verify",**reply)
        self.change("verify",**{**reply,"reply_url":ISSUE+"#issuecomment-19"})
        self.assertEqual(self.card()["status"],"answered")
        self.change("reopen",note="New report after release.",url=POST)
        self.assertEqual([t["status"] for t in self.card()["threads"]],["answered","reopened"])
        self.assertEqual(len(self.card()["history"]),10)
        self.assertEqual(self.r.one("SELECT count(*) FROM org_case_history")[0],self.card()["revision"])

    def test_only_approved_brief_and_structural_facts_in_next_turn(self):
        self.create()
        self.change("decision",note="sensitive-decision")
        self.change("evidence",note="sensitive-comment",evidence=EVIDENCE)
        self.change("draft",draft="sensitive-draft",evidence=EVIDENCE)
        for who in ("developers","coordinator"):
            data = self.context(who)
            self.assertTrue(self.current(data))
            case, = data["daily_cases"]
            for field in ("title","criteria","next_action"):
                self.assertEqual(case[field],BRIEF[field])
            self.assertNotIn("sensitive",json.dumps(data))
            self.assertNotIn(EVIDENCE,json.dumps(data))
            altered = dict(data, daily_cases=[dict(case, revision=case["revision"] + 1)])
            self.assertFalse(self.current(altered))
        self.assertEqual(self.context("marketing"),{})
        self.r.update("UPDATE org_members SET active=0,retired_at=%s WHERE id='developers'",self.r.now)
        self.assertFalse(self.current(data))
        self.assertTrue(self.card()["needs_assignment"])

    def test_unanswered_cases_rotate_behind_urgent_decisions(self):
        for suffix in range(13):
            self.create(ISSUE+str(suffix))
        self.send(action="case_update",case_id=13,revision=1,operation="decision",note="Ready to proceed?")
        seen = set()
        for count in range(5):
            self.r.update("UPDATE org_minds SET turns=%s WHERE id='developers'",count)
            assigned = self.context()["daily_cases"]
            self.assertEqual(assigned[0]["id"],13)
            self.assertLessEqual(len(assigned),6)
            seen.update(item["id"] for item in assigned)
        self.assertEqual(seen,set(range(1,14)))

    def test_private_inputs_invalid_plans_and_simulated_leads_do_not_create_cases(self):
        from tests.test_org_readers import start_panel
        start_panel(self.r.path)
        reader = self.r.rows("SELECT id FROM org_members WHERE sector='community' AND rank='staff'")[0][0]
        for url in ("https://github.com/-other/project/issues/1","http://x.com/i/status/1",
                    "https://user@x.com/i/status/1",ISSUE+"#private","https://github.com.evil.invalid/"+ISSUE):
            with self.assertRaises(ValueError):
                self.create(url)
        for invalid in (dict(lead_id=reader),dict(lead_id="absent"),dict(approved=1),dict(call_budget=10001),
                        dict(due_at=True),dict(remaining_calls=5),dict(title="Z"*121)):
            with self.assertRaises(ValueError):
                self.create(**invalid)
        self.assertEqual(self.queue()["cases"],[])
        self.create()
        for bad in ("https://docs.syscoin.org.invalid/","https://github.com/p/q?private=1","file:///a"):
            with self.assertRaises(ValueError):
                self.change("draft",draft=ANSWER,evidence=bad)
        self.assertFalse(self.card()["draft"])
