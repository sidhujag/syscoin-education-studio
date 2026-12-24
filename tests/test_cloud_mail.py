"""Real independently signed state, synthetic mail and no external traffic."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.independent_pg_fixture import IndependentService
from studio import cloud_calendar, cloud_mail, org_botsinbox, org_mail, org_store as store


class Mail(TestCase):
    def setUp(self):
        self.f=IndependentService()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.now=self.f.now
        self.path=self.f.owner.swarm.db_path
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))
        self.key="example_key_for_mail_tests"
        self.created=[]
        self.enterContext(patch.object(org_mail,"_request",side_effect=self.request))
        self.enterContext(patch.object(org_mail,"read",return_value=dict(
            account_id="one",handle="name@example.invalid",items=[])))

    def request(self,host,key,path,*,params=None,body=None):
        self.assertEqual(key,self.key)
        self.assertEqual(host,org_mail.HOST)
        if body:
            self.assertEqual(path,"/v0/inboxes")
            self.created.append(dict(body))
        return dict(inbox_id="one",email="name@example.invalid",client_id=self.created[-1]["client_id"])

    def contacts(self):
        with store.database(self.f.cold().swarm.db_path) as db:
            return cloud_calendar.contacts(db)

    def recovery(self):
        with store.database(self.path) as db:
            rows=[dict(member_id=m,name=store.member(db,m)["name"],account_id="inbox-"+m,
                       address=m+"@botsinbox.com")
                  for m in self.f.members.values()]
        tenant={row["account_id"]:row["address"] for row in rows}
        listing=self.enterContext(patch.object(org_botsinbox,"_inboxes",return_value=(tenant,set())))
        def connect(selected=rows,rev=0):
            return self.f.action("resource",action="save",slot="botsinbox",revision=rev,
                                 value=self.key,reconnect=json.dumps(selected))
        return rows,tenant,listing,connect

    def test_calendar_status_requires_a_recent_check_on_this_deployment(self):
        service=self.f.owner
        self.assertEqual(service.settings()["calendar"],dict(seen=None,state="unknown"))
        service.calendar_checked(False)
        self.assertEqual(self.f.cold().settings()["calendar"]["state"],"failed")
        service.calendar_checked(True)
        self.assertEqual(service.settings()["calendar"]["state"],"checked")
        with service.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET deployment='older'")
        self.assertEqual(service.settings()["calendar"]["state"],"different build")
        with service.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET seen=seen-interval '65 seconds'")
        self.assertEqual(service.settings()["calendar"]["state"],"stale")

    def test_restore_verified_inboxes_without_provisioning_or_importing_mail(self):
        rows,_,listing,connect=self.recovery()
        result=connect()
        listing.assert_called_once_with(self.key)
        self.assertEqual(result["reconnected"],3)
        self.assertTrue(result["providers"]["botsinbox"]["existing_only"])
        self.assertEqual(self.f.owner.settings()["mail"],dict(linked=3,attention=0,recent=0))
        self.assertNotIn(self.key,str(result))
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})
        with store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_enrollment").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_notifications").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_accounts WHERE cursor=checked_at+1 AND cursor>0").fetchone()[0],3)
            db.execute("UPDATE org_accounts SET cursor=1234 WHERE member_id='coordinator'")
        connect(rev=1)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT cursor FROM org_accounts WHERE member_id='coordinator'").fetchone()[0],1234)
            self.assertFalse(db.execute("SELECT 1 FROM org_mail_requests").fetchone())
        self.assertFalse(cloud_mail.tick(self.f.worker,clock=lambda:self.now+1000))
        self.assertFalse(self.created)

    def test_subset_reconnect_does_not_refresh_omitted_inboxes(self):
        rows,_,_,connect=self.recovery()
        connect()
        connect(selected=rows[:1],rev=1)
        with store.database(self.path) as db:
            self.assertEqual([r[0] for r in db.execute(
                "SELECT member_id FROM org_accounts WHERE key_ref!=''")],["coordinator"])
        self.assertEqual(self.contacts(),{"coordinator":rows[0]["address"]})
        connect(rev=2)
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})

    def test_reconnect_rejects_incomplete_or_conflicting_links_atomically(self):
        rows,tenant,listing,connect=self.recovery()
        for bad in ([],[*rows,rows[0]],[dict(rows[0],credential="no")]):
            with self.assertRaises(ValueError):
                connect(bad)
        listing.assert_not_called()
        for wrong in (None,"different@botsinbox.com"):
            tenant[rows[-1]["account_id"]]=wrong
            with self.assertRaises(ValueError):
                connect()
        tenant[rows[-1]["account_id"]]=rows[-1]["address"]
        with self.assertRaises(store.Conflict):
            connect([*rows[:-1],dict(rows[-1],name="Earlier member")])
        self.assertEqual(self.contacts(),{})
        self.assertFalse(self.f.action("resources")["providers"]["botsinbox"]["configured"])
        connect()
        with self.assertRaises(store.Conflict):
            connect([dict(rows[1],account_id=rows[0]["account_id"],address=rows[0]["address"])],1)
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})
        self.assertEqual(self.f.action("resources")["providers"]["botsinbox"]["revision"],1)
