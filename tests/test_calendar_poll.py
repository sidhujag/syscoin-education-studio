"""Current signed Calendar admission, no central mailbox or reply projection."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_calendar, cloud_meet, org_attendance, org_store as store
from tests.calendar_event_fixture import NOW, OWNER, event, guest, when
from tests.meet_fixtures import signed_workspace, verified_guest, withdraw_guest


class CalendarPoll(TestCase):
    def setUp(self):
        self.team,self.actor=signed_workspace(self,child=True,worker=True)
        self.team.now=NOW
        self.service=self.team.service
        self.service.config.owner=OWNER
        self.enterContext(patch("time.time",side_effect=lambda:self.team.now))
        self.path=self.team.path
        self.calendar=object.__new__(cloud_calendar.Calendar)
        self.calendar.owner=OWNER
        self.calendar.workspace=self.path
        self.calendar.config=self.service.config
        self.calendar.session=SimpleNamespace(get=self.request)
        self.requests=[]
        self.response=(dict(items=[]),200,None)
        with self.team.db() as db:
            for actor in (self.actor,"coordinator"):
                verified_guest(db,self.service,actor,guest(actor)["email"])

    def request(self,url,**kwargs):
        self.requests.append((url,kwargs))
        page,status,during=self.response
        if during:
            during()
        return SimpleNamespace(status_code=status,json=lambda:page)

    def item(self,**changes):
        return event(**dict(dict(attendees=[guest(self.actor)]),**changes))

    def poll(self,*items,status=200,during=None,**extra):
        self.response=(dict(items=items,**extra),status,during)
        return cloud_meet._poll(self.service,self.calendar,None,self.team.now,{})

    def checked(self):
        with store.database(self.path) as db:
            return {r["actor"]:r["binding"] for r in db.execute(
                "SELECT actor,binding FROM org_attendance WHERE checked>0")}

    def test_current_verified_offer_and_future_display_are_separate(self):
        first=self.item()
        future=self.item(id="future",start=when(NOW+100),end=when(NOW+200))
        self.assertEqual(self.poll(first,future),{})
        self.assertEqual(set(self.checked()),{self.actor})
        with store.database(self.path) as db:
            view=org_attendance.view(db,self.actor,NOW)
            self.assertEqual(view["state"],"offered")
            self.assertIn("join",view["actions"])
            self.assertIsNone(org_attendance.view(db,"coordinator",NOW))
            self.assertFalse(db.table_exists("org_accounts"))
            self.assertFalse(db.table_exists("org_invited"))
        args=self.requests[0][1]
        self.assertFalse(args["allow_redirects"])
        self.assertEqual(args["params"]["singleEvents"],"true")
        self.assertEqual(args["params"]["orderBy"],"startTime")
        self.assertEqual(args["params"]["timeMax"],when(NOW+1)["dateTime"])
        self.assertNotIn("summary",args["params"]["fields"])
        self.assertEqual(self.poll(future),{})
        self.assertFalse(self.checked())

    def test_duplicate_or_ineligible_occurrence_never_establishes_current_offer(self):
        first=self.item()
        self.assertEqual(self.poll(first),{})
        self.assertTrue(self.checked())
        for items in ((first,dict(id=first["id"],status="cancelled")),
                      (first,self.item(id="same-time")),
                      (dict(first,status="cancelled"),),
                      (dict(first,attendeesOmitted=True),),
                      (dict(first,organizer=dict(email="other@example.invalid")),),
                      (dict(first,attendees=[guest(self.actor,"declined")]),)):
            self.assertEqual(self.poll(*items),{})
            self.assertFalse(self.checked())
            self.assertEqual(self.poll(first),{})
            self.assertTrue(self.checked())

    def test_guest_binding_changes_during_calendar_read_cannot_publish_old_offer(self):
        self.assertEqual(self.poll(self.item()),{})
        self.assertTrue(self.checked())
        def rebind():
            with self.team.db() as db:
                withdraw_guest(db,self.actor)
                verified_guest(db,self.service,"coordinator",guest(self.actor)["email"])
        self.assertEqual(self.poll(self.item(),during=rebind),{})
        self.assertEqual(set(self.checked()),{"coordinator"})
        with store.database(self.path) as db:
            self.assertNotIn("join",(org_attendance.view(db,self.actor,NOW) or {}).get("actions",[]))

    def test_empty_failed_and_late_read_withdraw_current_authority(self):
        for failure in ("empty","failed","late"):
            self.poll(self.item())
            self.assertTrue(self.checked())
            if failure=="empty":
                self.poll()
            elif failure=="failed":
                with self.assertRaises(RuntimeError):
                    self.poll(status=503)
            else:
                with self.assertRaises(store.Conflict):
                    self.poll(self.item(),during=lambda:setattr(self.team,"now",self.team.now+60))
            self.assertFalse(self.checked())

    def test_newer_cancellation_wins_over_older_success(self):
        self.poll(self.item())
        self.assertTrue(self.checked())
        def newer():
            self.poll(self.item(status="cancelled"))
        self.poll(self.item(),during=newer)
        self.assertFalse(self.checked())
        self.poll(self.item(status="cancelled"),during=lambda:self.poll(self.item(id="new")))
        self.assertEqual(set(self.checked()),{self.actor})

    def test_incomplete_current_page_requires_a_future_boundary(self):
        first=self.item()
        future=self.item(id="future",start=when(NOW+7000),end=when(NOW+9000))
        self.assertEqual(self.poll(first,future,nextPageToken="more"),{})
        self.assertTrue(self.checked())
        with self.assertRaises(RuntimeError):
            self.poll(first,nextPageToken="more")
        self.assertFalse(self.checked())
        others=[self.item(id=f"item-{n}",attendees=[guest("unknown")]) for n in range(100)]
        with self.assertRaises(RuntimeError):
            self.poll(first,*others)
        self.assertFalse(self.checked())
        self.assertEqual(self.poll(first,*others[:-1],future,nextPageToken="more"),{})
        self.assertTrue(self.checked())
