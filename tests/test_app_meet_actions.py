"""Choose exact Meet actions through the owner and signed Apps routes, offline."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from studio import app_meet, org_apps, org_attendance, org_store as store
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

    def test_next_and_exact_rows_without_voice_approval(self):
        f = self.fixture(pages.Pages)
        members = f.fill(17)
        first = f.call()
        self.assertEqual(first["timestamps"], ["ends"])
        *actions, more = first["actions"]
        self.assertEqual(len(actions), 16)
        for i, choice in enumerate(actions):
            row = first["data"]["items"][i]
            self.assertEqual((choice["row"], choice["tool"]["effect"]), (i, "change"))
            self.assertEqual(choice["arguments"], dict(member=row["member"], reference=row["reference"], intent="leave"))
            self.assertIn(row["name"], choice["target"])
            self.assertIn(row["reference"], choice["target"])
        self.assertEqual((more["label"], more["arguments"]), ("Next page", {"cursor": first["data"]["next"]}))
        self.assertNotIn("row", more)
        last = self.choose(f, more)
        only, = last["actions"]
        self.assertEqual((only["row"], only["arguments"]["member"]), (0, members[-1][0]))
        self.assertEqual(first["data"], f.page())
        f.team.now += org_attendance.FRESH
        self.assertNotIn("actions", self.choose(f, more))

    def test_join_is_a_request_and_only_explicit_leave_changes_the_visit(self):
        f = self.fixture(pages.Pages)
        f.voice.consent(True)
        visit = f.voice.account()
        with f.team.db() as db:
            org_attendance.sync(db, {visit.actor: visit}, f.team.now)
        first = f.call()
        row, = first["data"]["items"]
        leave, join = first["actions"]
        self.assertEqual(join["arguments"], dict(member=visit.actor, reference=row["reference"], intent="join"))
        self.assertIn("paid voice", join["target"])
        result = self.choose(f, join)
        self.assertIn("pending", result["summary"])
        check, = result["actions"]
        self.assertEqual((check["tool"]["effect"], check["arguments"]), ("read", {"member": visit.actor}))
        self.assertEqual(self.choose(f, check)["data"], first["data"])
        with f.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls").fetchone())
        key = uuid4().hex
        self.assertEqual(self.choose(f, leave, key)["data"]["meet"]["state"], "staying out")
        replay = self.choose(f, leave, key)
        self.assertNotIn("actions", replay)
        self.assertNotIn("data", replay)
        with self.assertRaises(store.Conflict):
            self.choose(f, join)

    def test_picker_annotation_preserves_existing_leave_receipt(self):
        f = self.fixture(pages.Pages)
        f.voice.consent(True)
        visit = f.voice.account()
        with f.team.db() as db:
            org_attendance.sync(db, {visit.actor: visit}, f.team.now)
        app = app_meet.APP

        def prior(ctx):
            for tool in app.offer(ctx):
                yield replace(tool, inputs={
                    name: {k: v for k, v in field.items() if k != "x-studio-picker"}
                    for name, field in tool.inputs.items()
                })

        def install(offer):
            f.team.service.apps = org_apps.Hub(owner="owner@example.org", native=(replace(app, offer=offer),))

        install(prior)
        before = f.owner(action="tools", **f.app)["items"]
        attendance = next(t for t in before if t["name"] == "attendance")
        row = f.owner(action="call", **f.app, tool="attendance", version=attendance["version"],
                      arguments={}, request_id=uuid4().hex)["item"]
        leave = row["actions"][0]
        key = uuid4().hex
        self.assertEqual(self.choose(f, leave, key)["data"]["meet"]["state"], "staying out")
        receipt = f.owner(action="receipt", **f.app, request_id=key)["item"]
        self.assertEqual(receipt["state"], "succeeded")
        handler = Mock(side_effect=AssertionError("A receipt must not execute again"))

        def annotated(ctx):
            for tool in app.offer(ctx):
                yield replace(tool, handler=handler) if tool.name == "attend" else tool

        install(annotated)
        after = f.owner(action="tools", **f.app)["items"]
        self.assertEqual({t["name"]: t["version"] for t in before},
                         {t["name"]: t["version"] for t in after})
        target = dict(f.app, tool="attend", version=leave["tool"]["version"])
        described = f.owner(action="describe", **target)["item"]
        self.assertEqual(described["inputSchema"]["properties"]["member"]["x-studio-picker"], "member")
        self.assertEqual(f.owner(action="receipt", **f.app, request_id=key)["item"], receipt)
        self.assertEqual(self.choose(f, leave, key), receipt)
        handler.assert_not_called()

        def changed(ctx):
            for tool in annotated(ctx):
                yield replace(tool, inputs=dict(tool.inputs, member=dict(tool.inputs["member"], maxLength=99))) if tool.name == "attend" else tool

        install(changed)
        self.assertEqual(f.owner(action="receipt", **f.app, request_id=key)["item"]["state"], "withheld")
        handler.assert_not_called()

    def test_rejoin_rechecks_grant_and_visit_after_reapproval(self):
        f = self.fixture(pages.Pages)
        visit, _ = f.voice.admitted()
        before = f.call(member=visit.actor)
        leave, rejoin = before["actions"]
        self.assertEqual(rejoin["arguments"], dict(leave["arguments"], intent="rejoin"))
        self.assertEqual(f.page(), before["data"])
        f.voice.consent(False)
        self.assertNotIn("actions", f.call())
        with self.assertRaises(ValueError):
            self.choose(f, rejoin)
        f.voice.consent(True)
        with self.assertRaises(store.Conflict):
            self.choose(f, rejoin)
        fresh, = f.call()["actions"]
        self.assertEqual(fresh["arguments"]["intent"], "join")
        self.assertNotEqual(fresh["arguments"]["reference"], rejoin["arguments"]["reference"])

    def signed(self, f, tool, args=None):
        f.client.describe(f.app, tool)
        return f.client.call(f.app, tool, args or {}, request_id=uuid4().hex)

    def test_calendar_is_a_read_without_admission_authority(self):
        f = self.fixture(workers.Invitations)
        event = tags.event(f.tag)
        f.f.publish([event])
        status = self.signed(f, f.listed()["voice_status"])
        calendar, = status["actions"]
        self.assertEqual(calendar["tool"]["name"], "my_invitations")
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
        visit = f.f.watch(event)[tags.ACTOR]
        workers.admit(f.t.service, visit)
        current = f.listed()["my_visit"]
        leave, = self.signed(f, current)["actions"]
        f.client.preferences(f.app, enabled=False)
        with self.assertRaises(ValueError):
            f.client.call(f.app, leave["tool"], leave["arguments"], request_id=uuid4().hex)
        f.client.preferences(f.app, enabled=True)
        self.assertEqual(self.signed(f, current)["actions"], [leave])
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
        leave, = reply["actions"]
        self.assertEqual((leave["tool"]["name"], leave["arguments"]), ("leave", {"reference": ref}))
        self.assertEqual(f.held()["state"], "connected")
        self.assertNotIn("actions", f.client.receipt(f.app, reply["request_id"]))
        f.t.now += org_attendance.FRESH
        self.assertNotIn("actions", self.signed(f, check["tool"]))
        self.assertTrue(self.signed(f, leave["tool"], leave["arguments"])["data"]["accepted"])

    def test_signed_leave_cannot_cross_an_approval_change(self):
        f = self.fixture(workers.Visits)
        f.live()
        leave, = self.signed(f, f.listed()["my_visit"])["actions"]
        f.f.fixture.consent(False)
        f.f.fixture.consent(True, worker=True, meet=True)
        self.assertNotIn("actions", self.signed(f, f.listed()["voice_status"]))
        with self.assertRaises(ValueError):
            f.client.call(f.app, leave["tool"], leave["arguments"], request_id=uuid4().hex)
