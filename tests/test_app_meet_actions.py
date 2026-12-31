"""Choose exact Meet actions through the owner and signed Apps routes, offline."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from studio import app_meet, org_apps, org_attendance
from tests import test_app_meet_pages as pages, test_app_meet_worker as workers, test_calendar_tags as tags


class MeetActions(TestCase):
    def fixture(self, kind):
        f = kind()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def choose(self, page, action, key=None):
        tool = action["tool"]
        target = dict(page.app, tool=tool["name"], version=tool["version"])
        description = page.owner(action="describe", **target)["item"]
        self.assertEqual(description["effect"], tool["effect"])
        return page.owner(action="call", **target, arguments=action["arguments"], request_id=key or uuid4().hex)["item"]

    def test_next_and_exact_rows_without_owner_attendance_authority(self):
        f=self.fixture(pages.Pages)
        members=f.fill(17)
        first=f.call()
        self.assertEqual(first["timestamps"],["ends"])
        more,=first["actions"]
        self.assertEqual((more["label"],more["arguments"]),("Next page",{"cursor":first["data"]["next"]}))
        self.assertNotIn("row",more)
        self.assertTrue(all("actions" not in row for row in first["data"]["items"]))
        last=self.choose(f,more)
        only,=last["data"]["items"]
        self.assertEqual(only["member"],members[-1][0])
        self.assertNotIn("actions",last)
        self.assertNotIn("attend",f.tools)
        self.assertEqual(first["data"],f.page())
        f.team.now += org_attendance.FRESH
        self.assertNotIn("actions",self.choose(f,more))

    def test_actor_join_is_a_request_and_owner_cannot_change_the_visit(self):
        f=self.fixture(workers.Invitations)
        event=tags.event(f.tag)
        self.assertFalse(f.f.watch(event))
        app=dict(app=f.app["id"],revision=f.app["revision"])
        owner_tools={t["name"]:t for t in f.owner(action="tools",**app)["items"]}
        self.assertNotIn("attend",owner_tools)
        packet=self.signed(f,f.listed()["my_visit"])
        offered=packet["data"]["meet"]
        join=next(a for a in packet["actions"] if a["arguments"]["intent"]=="join")
        self.assertEqual(join["arguments"],dict(reference=offered["reference"],intent="join"))
        result=self.signed(f,join["tool"],join["arguments"])
        self.assertIn("pending",result["summary"])
        with f.t.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())
        leave=next(a for a in self.signed(f,f.listed()["my_visit"])["actions"] if a["arguments"]["intent"]=="leave")
        key=uuid4().hex
        receipt=f.client.call(f.app,leave["tool"],leave["arguments"],request_id=key)
        self.assertTrue(receipt["data"]["accepted"])
        self.assertEqual(receipt["data"]["status"],"I’ll stay out of this Meet.")
        self.assertEqual(receipt["summary"],receipt["data"]["status"])
        replay=f.client.call(f.app,leave["tool"],leave["arguments"],request_id=key)
        saved=f.client.receipt(f.app,key)
        self.assertEqual(saved,replay)
        self.assertEqual((saved["state"],saved["effect"],saved["summary"]),
                         ("succeeded","change","My Meet attendance"))
        self.assertNotIn("data",saved)
        with self.assertRaisesRegex(ValueError, "Not accepted"):
            self.signed(f,join["tool"],join["arguments"])
        current=self.signed(f,f.listed()["my_visit"])["data"]["meet"]
        self.assertNotEqual(current["reference"],offered["reference"])
        self.assertEqual(current["state"],"staying out")
        with f.t.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())

    def test_own_attendance_receipt_does_not_repeat_or_authorize_other_actor(self):
        f=self.fixture(workers.Visits)
        ref=f.live()
        attend=f.listed()["attend"]
        args=dict(reference=ref,intent="leave")
        with self.assertRaises(ValueError):
            f.client.call(f.app,attend,dict(args,member="other"),request_id=uuid4().hex)
        key=uuid4().hex
        first=f.client.call(f.app,attend,args,request_id=key)
        self.assertTrue(first["data"]["accepted"])
        self.assertEqual(first["data"]["status"],"I’ve requested to leave this Meet.")
        self.assertEqual(first["summary"],first["data"]["status"])
        saved=f.client.receipt(f.app,key)
        self.assertEqual(saved["state"],"succeeded")
        self.assertNotIn("actions",saved)
        self.assertEqual((saved["effect"],saved["summary"]),("change","My Meet attendance"))
        self.assertNotIn("data",saved)
        self.assertEqual(saved,f.client.call(f.app,attend,args,request_id=key))
        self.assertNotEqual(f.held()["reference"],ref)

    def test_rejoin_rechecks_grant_and_visit_after_reapproval(self):
        f=self.fixture(workers.Visits)
        ref=f.live()
        before=self.signed(f,f.listed()["my_visit"])
        rejoin=next(a for a in before["actions"] if a["arguments"]["intent"]=="rejoin")
        self.assertEqual(rejoin["arguments"],dict(reference=ref,intent="rejoin"))
        f.f.fixture.consent(False)
        self.assertNotIn("attend",f.listed())
        with self.assertRaises(ValueError):
            self.signed(f,rejoin["tool"],rejoin["arguments"])
        f.f.fixture.consent(True,worker=True,meet=True)
        with self.assertRaises(ValueError):
            self.signed(f,rejoin["tool"],rejoin["arguments"])

    def signed(self, f, tool, args=None):
        f.client.describe(f.app, tool)
        return f.client.call(f.app, tool, args or {}, request_id=uuid4().hex)

    def test_calendar_is_a_read_without_admission_authority(self):
        f = self.fixture(workers.Invitations)
        event = tags.event(f.tag)
        f.f.publish([event])
        status = self.signed(f, f.listed()["voice_status"])
        calendar=next(a for a in status["actions"] if a["tool"]["name"]=="my_invitations")
        self.assertEqual({a["tool"]["name"] for a in status["actions"]},{"my_invitations","my_visit"})
        mine = self.signed(f, calendar["tool"], calendar["arguments"])
        self.assertNotIn("actions", mine)
        app = dict(app=f.app["id"], revision=f.app["revision"])
        tool = next(t for t in f.owner(action="tools", **app)["items"] if t["name"] == "invitations")
        req = dict(app, action="call", tool=tool["name"], version=tool["version"], arguments={"member": tags.ACTOR})
        owner = f.owner(**req, request_id=uuid4().hex)["item"]
        self.assertEqual(mine["data"], owner["data"])
        read, = owner["actions"]
        self.assertEqual((read["tool"]["name"], read["tool"]["effect"], read["arguments"]),
                         ("attendance", "read", {"member": tags.ACTOR}))
        for hidden in (f.tag, event["hangoutLink"], event["summary"], event["id"]):
            self.assertNotIn(hidden, str([mine, owner]))
        f.f.consent(False)
        self.assertNotIn("actions", f.owner(**req, request_id=uuid4().hex)["item"])
        self.assertNotIn("actions", self.signed(f, f.listed()["voice_status"]))
        with self.assertRaises(ValueError):
            self.signed(f, calendar["tool"])
        f.f.api.assert_not_called()

    def test_disabled_app_and_cancelled_occurrence_each_block_a_prepared_leave(self):
        f = self.fixture(workers.Invitations)
        event = tags.event(f.tag)
        visit = f.f.accept_watch(event)[tags.ACTOR]
        workers.admit(f.t.service, visit)
        current = f.listed()["my_visit"]
        leave = next(a for a in self.signed(f,current)["actions"] if a["arguments"]["intent"]=="leave")
        f.client.preferences(f.app, enabled=False)
        with self.assertRaises(ValueError):
            f.client.call(f.app, leave["tool"], leave["arguments"], request_id=uuid4().hex)
        f.client.preferences(f.app, enabled=True)
        self.assertIn(leave,self.signed(f,current)["actions"])
        f.t.now += 20
        f.f.watch(dict(event, status="cancelled"), running={visit.ticket: visit})
        self.assertNotIn("actions", self.signed(f, current))
        with self.assertRaises(ValueError):
            self.signed(f, leave["tool"], leave["arguments"])

    def test_signed_visit_can_only_request_its_own_departure(self):
        f = self.fixture(workers.Visits)
        ref = f.live()
        check, = self.signed(f, f.listed()["voice_status"])["actions"]
        self.assertEqual(check["tool"]["name"], "my_visit")
        reply = self.signed(f, check["tool"], check["arguments"])
        leave=next(a for a in reply["actions"] if a["arguments"]["intent"]=="leave")
        self.assertEqual((leave["tool"]["name"],leave["arguments"]),("attend",{"reference":ref,"intent":"leave"}))
        self.assertEqual(f.held()["state"], "connected")
        self.assertNotIn("actions", f.client.receipt(f.app, reply["request_id"]))
        f.t.now += org_attendance.FRESH
        self.assertNotIn("actions", self.signed(f, check["tool"]))
        self.assertTrue(self.signed(f, leave["tool"], leave["arguments"])["data"]["accepted"])

    def test_signed_leave_cannot_cross_an_approval_change(self):
        f = self.fixture(workers.Visits)
        f.live()
        leave=next(a for a in self.signed(f,f.listed()["my_visit"])["actions"] if a["arguments"]["intent"]=="leave")
        f.f.fixture.consent(False)
        f.f.fixture.consent(True, worker=True, meet=True)
        status=self.signed(f,f.listed()["voice_status"])
        self.assertEqual([a["tool"]["name"] for a in status["actions"]],["my_visit"])
        self.assertNotEqual(self.signed(f,f.listed()["my_visit"])["data"]["meet"]["reference"],leave["arguments"]["reference"])
        with self.assertRaises(ValueError):
            f.client.call(f.app, leave["tool"], leave["arguments"], request_id=uuid4().hex)
