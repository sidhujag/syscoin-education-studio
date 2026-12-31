"""Real Calendar, attendance and signed voice policies, no provider or socket."""
from dataclasses import replace
from unittest import TestCase

from studio import app_meet, org_attendance, org_store as store
from studio.app_native import Context, Offered
from tests import test_calendar_tags as tags, test_org_attendance as scenarios
from tests import test_independent_voice as independent


def owner(service, db, now):
    return Context(db, now, "owner", service=service, deployment=service.config.deployment,
                   request_id="meet_test_operation")


def tools(ctx):
    return {tool.name: tool for tool in app_meet.APP.offer(ctx)}


class Calendar(TestCase):
    def setUp(self):
        self.f = f = tags.CalendarTags()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.tag = f.ready()
        self.team = f.team
        self.team.service.calendar_reader = f.reader

    def test_read_latest_changes_and_subscribe_without_waking_or_joining(self):
        t, f = self.team, self.f
        event = tags.event(self.tag)
        snapshot = f.publish([event])
        expected = f.messages()["calendar"]
        f.reader.session.get.reset_mock()
        with t.db() as db:
            c = owner(t.service, db, t.now)
            name = store.member(db, tags.ACTOR)["name"]
            read = tools(c)["invitations"]
            reply = read.handler(c, {"member": name})
            self.assertEqual(reply.data, dict(member=tags.ACTOR, name=name, calendar=expected))
            self.assertEqual(reply, read.handler(c, {"member": tags.ACTOR}))
            for hidden in (self.tag, event["hangoutLink"], event["summary"], event["id"]):
                self.assertNotIn(hidden, repr(reply))
            self.assertFalse(tools(c)["attendance"].handler(c, {}).data["items"])
            stamp = app_meet.changes(c)
            self.assertEqual(stamp, app_meet.changes(replace(c, now=t.now + 1)))
            self.assertIsNone(app_meet.changes(replace(c, now=t.now + 90)))
        f.reader.session.get.assert_not_called()
        t.now += 25
        f.publish([dict(event, status="cancelled")], snapshot)
        with t.db() as db:
            c = owner(t.service, db, t.now)
            self.assertNotEqual(stamp, app_meet.changes(c))
            update = read.handler(c, {"member": name}).data["calendar"]
            self.assertEqual(update["recent_changes"][0]["change"], "cancelled")
            self.assertEqual(update["invitations"], [])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        f.api.assert_not_called()
        t.service.swarm.org_api_request.assert_not_called()

    def test_calendar_follow_uses_connector_health_only_for_current_invitations(self):
        # Real native synthetic connector receipt and projection, no provider.
        t,f=self.team,self.f
        f.publish([tags.event(self.tag)])
        t.service.calendar_checked(True)
        with t.db() as db:
            c=owner(t.service,db,t.now)
            read=tools(c)["invitations"]
            name=store.member(db,tags.ACTOR)["name"]
            checked=app_meet.changes(c)
            self.assertEqual(read.handler(c,{"member":name}).data["calendar"]["meet_connector"],"checked")
        t.service.calendar_checked(False)
        with t.db() as db:
            c=owner(t.service,db,t.now)
            self.assertEqual(read.handler(c,{"member":name}).data["calendar"]["meet_connector"],"failed")
            failed=app_meet.changes(c)
            self.assertNotEqual(failed,checked)
            self.assertEqual(app_meet.changes(c),failed)
            guest=replace(c,actor="human-guest")
            self.assertIsNone(app_meet.changes(guest))
            self.assertFalse(tools(guest))
        f.consent(False)
        with t.db() as db:
            c=owner(t.service,db,t.now)
            self.assertIsNone(read.handler(c,{"member":name}).data["calendar"])
            empty=app_meet.changes(c)
        t.service.calendar_checked(True)
        with t.db() as db:
            c=owner(t.service,db,t.now)
            self.assertEqual(app_meet.changes(c),empty)
        f.api.assert_not_called()

    def test_history_keeps_current_controls_without_another_calendar_read(self):
        from unittest.mock import patch
        f, t = self.f, self.team
        event = tags.event(self.tag)
        f.publish([event])
        f.watch(event)
        first = f.messages()
        with t.db(write=True) as db:
            ctx = owner(t.service, db, t.now)
            self.assertNotIn("attend", tools(ctx))
            result = org_attendance.request(db, tags.ACTOR, t.now, first["meet"]["reference"], "leave")
            self.assertTrue(result["accepted"])
            visit = tools(ctx)["attendance"].handler(ctx, {"member": tags.ACTOR}).data["items"][0]
            visit = {k:v for k,v in visit.items() if k not in ("member","name")}
        self.assertEqual(visit["state"], "staying out")
        with patch.object(t.service.swarm, "org_calendar", side_effect=AssertionError("Older page")):
            past = f.messages(page="&before=42")
        self.assertEqual(past["meet"], visit)
        self.assertEqual(past["calendar_tag"], self.tag)
        self.assertIn("calendar", first)
        self.assertNotIn("calendar", past)
        f.api.assert_not_called()

    def test_private_read_revoked_while_open(self):
        t, f = self.team, self.f
        f.publish([tags.event(self.tag)])
        with t.db() as db:
            c = owner(t.service, db, t.now)
            read = tools(c)["invitations"]
            self.assertTrue(read.handler(c, {"member": tags.ACTOR}).data["calendar"])
        f.consent(False)
        with t.db() as db:
            c = owner(t.service, db, t.now)
            self.assertIsNone(read.handler(c, {"member": tags.ACTOR}).data["calendar"])
            guest = replace(c, actor="human-guest")
            self.assertFalse(tools(guest))
            with self.assertRaises(PermissionError):
                read.handler(guest, {"member": tags.ACTOR})


class Attendance(TestCase):
    def fixture(self):
        f = scenarios.Attendance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def actor(self,f,db,now=None):
        row=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(f.actor,)).fetchone()
        return replace(owner(f.service,db,f.f.now if now is None else now),actor=f.actor,row=row)

    def test_owner_reads_actor_decisions_after_restart_but_cannot_change_them(self):
        f=self.fixture()
        f.join()
        for action in ("rejoin","leave","join"):
            current=f.view()
            with f.db(True) as db:
                c=self.actor(f,db)
                owner_c=owner(f.service,db,f.f.now)
                self.assertNotIn("attend",tools(owner_c))
                self.assertTrue(tools(c)["attend"].write)
                result=tools(c)["attend"].handler(c,dict(reference=current["reference"],intent=action))
                self.assertTrue(result.data["accepted"])
            expected=f.view()
            f.f.restart()
            self.assertEqual(f.view(),expected)
            with f.db() as db:
                c=owner(f.service,db,f.f.now)
                item,=tools(c)["attendance"].handler(c,{"member":f.actor}).data["items"]
                self.assertNotIn("actions",item)
                self.assertEqual(item["reference"],expected["reference"])
        self.assertEqual(len(f.f.rows("SELECT ticket FROM org_calls")),1)

    def test_old_visit_wrong_member_and_guest_cannot_act(self):
        f=self.fixture()
        ref=f.view()["reference"]
        with f.db(True) as db:
            c=self.actor(f,db)
            action=tools(c)["attend"].handler
            self.assertNotIn("attend",tools(owner(f.service,db,f.f.now)))
            with self.assertRaises(PermissionError):
                action(replace(c,actor="human-guest"),dict(reference=ref,intent="leave"))
            with self.assertRaises(store.Conflict):
                action(c,dict(reference=org_attendance.view(db,f.peer,f.f.now)["reference"],intent="leave"))
            self.assertTrue(action(c,dict(reference=ref,intent="leave")).data["accepted"])
        f.f.restart()
        with f.db(True) as db:
            c=self.actor(f,db)
            for intent in ("leave","join"):
                with self.assertRaises(store.Conflict):
                    tools(c)["attend"].handler(c,dict(reference=ref,intent=intent))
        self.assertEqual(f.view()["state"],"staying out")

    def test_stale_invitation_can_leave_but_never_enter_or_outlive_its_expiry(self):
        f=self.fixture()
        ref=f.view()["reference"]
        with f.db(True) as db:
            c=self.actor(f,db,f.f.now+org_attendance.FRESH)
            action=tools(c)["attend"].handler
            with self.assertRaises(store.Conflict):
                action(c,dict(reference=ref,intent="join"))
            self.assertTrue(action(c,dict(reference=ref,intent="leave")).data["accepted"])
            current=org_attendance.view(db,f.actor,f.f.now)
            with self.assertRaises(store.Conflict):
                action(replace(c,now=current["ends"]),dict(reference=current["reference"],intent="leave"))

    def test_common_dispatch_accepts_only_actors_exact_own_arguments(self):
        from studio import app_mcp
        f=self.fixture()
        before=f.view()
        with f.db(True) as db:
            c=self.actor(f,db)
            offered=Offered.current(app_meet.APP,c)
            version=offered.tools["attend"].describe()["version"]
            args=dict(reference=before["reference"],intent="leave")
            request=dict(request_id=c.request_id,tool="attend",arguments=args,version=version)
            for extra in (dict(owner=True),dict(member=f.peer)):
                with self.assertRaises(app_mcp.Rejected):
                    offered.execute(dict(request,arguments=dict(args,**extra)),None)
            self.assertEqual(Offered.current(app_meet.APP,replace(c,actor="human-guest")),None)
            self.assertNotIn("attend",Offered.current(app_meet.APP,owner(f.service,db,f.f.now)).tools)
            self.assertTrue(offered.execute(request,None).data["accepted"])
            self.assertEqual(org_attendance.view(db,f.actor,f.f.now)["state"],"staying out")

    def test_reject_partial_name_and_rollback_uncommitted_intent(self):
        f=self.fixture()
        before=f.view()
        with self.assertRaisesRegex(RuntimeError,"rollback"), f.db(True) as db:
            c=owner(f.service,db,f.f.now)
            partial=store.member(db,f.actor)["name"][:-1]
            with self.assertRaises(ValueError):
                tools(c)["attendance"].handler(c,{"member":partial})
            stamp=app_meet.changes(c)
            own=self.actor(f,db)
            self.assertTrue(tools(own)["attend"].handler(own,dict(reference=before["reference"],intent="leave")).data["accepted"])
            self.assertNotEqual(stamp,app_meet.changes(c))
            raise RuntimeError("rollback")
        self.assertEqual(f.view(),before)


class Voice(TestCase):
    def test_signed_status_only_for_this_placement_and_no_meeting_grant_from_worker_voice(self):
        f = independent.IndependentVoice()
        self.addCleanup(f.doCleanups)
        f.setUp()
        t = f.team
        for options, expected in ((dict(enabled=True), (True, True)),
                                  (dict(enabled=True, worker=True), (True, False)),
                                  (dict(enabled=False), (False, False))):
            f.consent(**options)
            with t.db() as db:
                row = db.execute("SELECT * FROM org_arrivals WHERE state='placed'").fetchone()
                c = replace(owner(f.service, db, t.now), actor=row["member"], row=row)
                self.assertEqual("attend" in tools(c), expected[1])
                self.assertIn("voice_status",tools(c))
                self.assertFalse(tools(replace(c, row=dict(row, sponsor="hosted"))))
                self.assertFalse(tools(replace(c, row=dict(row, state="left"))))
                read = tools(c)["voice_status"]
                self.assertEqual(read.handler(c, {}).data, dict(enabled=expected[0], meet=expected[1]))
                with self.assertRaises(PermissionError):
                    read.handler(replace(c, actor="another"), {})
                self.assertNotIn("attend",tools(owner(f.service,db,t.now)))

    def test_withdrawal_removes_join_without_impairing_departure(self):
        f = independent.IndependentVoice()
        self.addCleanup(f.doCleanups)
        f.setUp()
        visit, _ = f.admitted()
        t = f.team
        f.consent(False)
        with t.db() as db:
            c = owner(f.service, db, t.now)
            offered = tools(c)
            item, = offered["attendance"].handler(c, {}).data["items"]
            self.assertNotIn("actions",item)
            self.assertNotIn("attend",offered)
            row=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(visit.actor,)).fetchone()
            own=replace(c,actor=visit.actor,row=row)
            self.assertNotIn("attend",tools(own))
            self.assertFalse(org_attendance.allowed(db,visit.ticket,t.now))
