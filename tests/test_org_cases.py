"""Synthetic, offline owner workflows for public support and daily assignments."""
from concurrent.futures import ThreadPoolExecutor
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_cases as cases, org_store as store, organization
from tests import test_org_runtime as turns


ISSUE = "https://github.com/syscoin/syscoin/issues/123"
POST = "https://x.com/dev/status/123"
EVIDENCE = "https://docs.syscoin.org/quickstart"
ANSWER = "Run the documented example on testnet."
BRIEF = dict(approved=True, title="Quickstart failure", lead_id="developers", due_at=turns.NOW+60,
             call_budget=4, criteria="Reproduce the issue.", next_action="Confirm the installed SDK.")


class DailyQueue(TestCase):
    def setUp(self):
        self.r = turns.OrganizationRuntime()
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
        self.assertEqual(tuple(self.r.one("SELECT enabled,budget FROM org_control")),(0,96))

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
            with patch("studio.org_engineering.summary",return_value={"current":False}):
                self.assertFalse(self.current(data))
        self.assertEqual(self.context("marketing"),{})
        self.r.update("UPDATE org_members SET active=0,retired_at=? WHERE id='developers'",self.r.now)
        self.assertFalse(self.current(data))
        self.assertTrue(self.card()["needs_assignment"])

    def test_unanswered_cases_rotate_behind_urgent_decisions(self):
        for suffix in range(13):
            self.create(ISSUE+str(suffix))
        self.send(action="case_update",case_id=13,revision=1,operation="decision",note="Ready to proceed?")
        seen = set()
        for count in range(5):
            self.r.update("UPDATE org_minds SET turns=? WHERE id='developers'",count)
            assigned = self.context()["daily_cases"]
            self.assertEqual(assigned[0]["id"],13)
            self.assertLessEqual(len(assigned),6)
            seen.update(item["id"] for item in assigned)
        self.assertEqual(seen,set(range(1,14)))

    def test_private_inputs_invalid_plans_and_simulated_leads_do_not_create_cases(self):
        reader = self.r.rows("SELECT id FROM org_members WHERE sector='community' AND rank='staff'")[0][0]
        for url in ("https://github.com/other/project/issues/1","http://x.com/i/status/1",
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


class OwnerActions(TestCase):
    def setUp(self):
        self.r = turns.OrganizationRuntime()
        self.addCleanup(self.r.doCleanups)
        self.r.setUp()
        self.r.stop()
        self.r.update("UPDATE org_minds SET next_at=?, review_at=?",turns.NOW+86400,turns.NOW+86400)

    def test_retry_same_owner_receipt_after_restart(self):
        r = self.r
        data = dict(action="case_create",version=r.one("SELECT version FROM org_control")[0],
                    request_id="approved-support",url=ISSUE,**BRIEF)
        original = organization.act(r.swarm,data,now=r.now)
        r.restart()
        self.assertEqual(original,organization.act(r.swarm,data,now=r.now))
        with self.assertRaises(store.Conflict):
            organization.act(r.swarm,{**data,"url":POST},now=r.now)
        card, = organization.read(r.swarm,"studio",now=r.now)["cases"]["cases"]
        self.assertEqual(card["history"][0]["request_id"],data["request_id"])
        self.assertEqual(card["revision"],1)
        self.assertFalse(r.process())
        r.request.assert_not_called()

    def test_intervening_standups_do_not_skip_work_pages_after_restart(self):
        r = self.r
        for i in range(8):
            r.owner_action("case_create",url=ISSUE+str(i),**BRIEF)
        def respond(name,model,context,schema,instructions,**kwargs):
            if name=="organization_turn":
                return r.provider(name,model,context,schema,instructions,**kwargs)
            self.assertEqual(name,"organization_reply")
            self.assertNotIn("daily_cases",context)
            kwargs["before_send"]()
            return {"answer":"I will check the queue."},turns.USAGE
        r.request.side_effect = respond
        r.update("UPDATE org_control SET enabled=1")
        for expected in ([5,6],[7,8],[5,6],[7,8]):
            r.ask("developers")
            self.assertTrue(r.tick(after=3601))
            self.assertEqual([c["id"] for c in r.sent[-1]["daily_cases"]],[1,2,3,4,*expected])
            r.owner_action("ask",member_id="developers",body="Any blockers?")
            self.assertTrue(r.tick(after=10))
            r.restart()

    def test_lead_change_before_provider_prevents_stale_charge(self):
        r = self.r
        r.owner_action("case_create",url=ISSUE,**BRIEF)
        r.update("UPDATE org_control SET enabled=1")
        r.ask("developers")
        def transfer():
            r.owner_action("case_update",case_id=1,revision=1,operation="plan",lead_id="engineering")
        self.assertTrue(r.tick(before=transfer))
        self.assertTrue(r.request.called)
        self.assertEqual(r.sent,[])
        self.assertEqual(r.usage()["calls"],0)
        r.ask("engineering")
        r.update("UPDATE org_events SET unread=0 WHERE peer_id='developers'")
        self.assertTrue(r.tick(after=10))
        item, = r.sent[0]["daily_cases"]
        self.assertEqual((item["lead_id"],item["revision"]),("engineering",2))

    def test_handoff_during_inference_preserves_usage_and_discards_late_answer(self):
        r = self.r
        r.owner_action("case_create",url=ISSUE,**BRIEF)
        r.update("UPDATE org_control SET enabled=1")
        r.ask("developers")
        def transfer():
            r.owner_action("case_update",case_id=1,revision=1,operation="plan",lead_id="engineering")
        self.assertTrue(r.tick(during=transfer,deliverable=turns.BRIEF))
        self.assertEqual(r.usage()["calls"],1)
        self.assertEqual(len(r.sent),1)
        self.assertFalse(r.rows("SELECT * FROM org_work"))
        self.assertEqual(r.one("SELECT lead_id FROM org_cases")[0],"engineering")
