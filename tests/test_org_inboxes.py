"""Exercise notification ordering and wakeups with an offline provider."""
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import org_directory, org_inboxes as inbox, org_store as store
from tests import test_org_runtime as scripted


def item(name, at, *, invite=False, hidden=False):
    return dict(id=name, source=sha256(name.encode()).hexdigest(), at=at, redacted=hidden,
                sender="sender@example.invalid", title=name, text="Private notes",
                url="https://meet.google.com/abc-defg-hij" if invite else "")


class InboxTests(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0", self.f.now+store.DAY)
        self.read = self.enterContext(patch.object(inbox, "_read", return_value=[]))
        self.link()

    def link(self, ref="demo.token"):
        inbox.connect(self.f.path,"rpc","botsinbox","stub","office@example.invalid",ref,
                      clock=lambda:self.f.now)

    def deliver(self, items):
        self.read.return_value = items
        self.assertTrue(inbox.refresh(self.f.path,actor="rpc",clock=lambda:self.f.now))

    def unread(self):
        return self.f.one("SELECT count(*) FROM org_notifications WHERE member_id='rpc' AND seen_at IS NULL")[0]

    def test_manual_check_does_not_enable_background_work(self):
        self.f.stop()
        self.deliver([item("Meeting",self.f.now,invite=True)])
        self.f.restart()
        self.assertFalse(self.f.tick())
        self.assertFalse(inbox.refresh(self.f.path, clock=lambda:self.f.now+3600))
        self.assertEqual(self.read.call_count,2)
        self.assertEqual(self.f.usage()["calls"],0)
        with store.database(self.f.path) as db:
            self.assertTrue(inbox.pending_invite(db,"rpc",self.f.now))

    def test_new_invitation_precedes_ordinary_backlog(self):
        self.deliver([item(str(i),self.f.now-1) for i in range(20)]+[item("Meet",self.f.now,invite=True)])
        self.assertTrue(self.f.tick())
        packet = self.f.sent[-1]["inbox"]["notifications"]
        self.assertEqual((len(packet),packet[0]["kind"]),(20,"calendar invitation"))
        self.assertEqual(set(packet[0]),{"id","kind","channel","at"})
        self.assertEqual(self.unread(),1)
        self.assertFalse(self.f.tick(after=10))

    def test_delivery_during_turn_keeps_wake_and_new_unread_identity(self):
        f = self.f
        self.deliver([item("Old",f.now-30*store.DAY+1)])
        f.ask("rpc")
        def late():
            f.now += 2
            self.deliver([])
            self.deliver([item("New",f.now,invite=True)])
        self.assertTrue(f.tick(during=late,revisit_minutes=1440))
        f.restart()
        self.assertEqual(self.unread(),1)
        self.assertTrue(f.tick(after=6))
        self.assertEqual(f.sent[-1]["inbox"]["notifications"][0]["kind"],"calendar invitation")

    def test_failed_batch_is_atomic_and_releases_lease(self):
        self.deliver([item("First",self.f.now),item("Later",self.f.now+301)])
        self.assertTrue(self.f.one("SELECT issue FROM org_accounts")[0])
        self.assertEqual(self.f.rows("SELECT id FROM org_notifications"),[])
        self.deliver([item("Fast clock",self.f.now+240)])
        self.assertEqual(self.f.one("SELECT cursor FROM org_accounts")[0],self.f.now)
        self.assertEqual(self.f.one("SELECT issue FROM org_accounts")[0],"")

    def test_stale_check_releases_only_its_own_lease(self):
        def stop(*_,**kwargs):
            self.f.stop()
            return [item("Obsolete",self.f.now)]
        self.read.side_effect = stop
        with self.assertRaises(store.Conflict):
            self.deliver([])
        self.read.side_effect = None
        self.deliver([item("Current",self.f.now)])
        self.assertEqual(self.f.one("SELECT title FROM org_notifications")[0],"Current")

    def test_late_reconnect_does_not_replace_new_assignment(self):
        def reconnect(*_):
            self.read.side_effect = None
            self.link("new.token")
            return [item("Obsolete",self.f.now)]
        self.read.side_effect = reconnect
        with self.assertRaises(store.Conflict):
            self.link("slow.token")
        self.assertEqual(self.f.one("SELECT key_ref FROM org_accounts")[0],"new.token")
        self.assertEqual(self.unread(),0)

    def test_failed_reconnect_releases_attempt_and_keeps_account(self):
        self.read.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            self.link("other.token")
        self.assertFalse(self.f.rows("SELECT * FROM org_connections"))
        self.assertEqual(self.f.one("SELECT key_ref FROM org_accounts")[0], "demo.token")

    def test_recovered_manual_check_only_clears_abandoned_connections(self):
        for attempt, active in (("legacy", False), (f"{self.f.now-1}:stale", False),
                                (f"{self.f.now+90}:active", True)):
            self.f.update("INSERT INTO org_connections VALUES('rpc','email',?)", attempt)
            self.f.restart()
            self.deliver([])
            self.assertEqual(bool(self.f.rows("SELECT * FROM org_connections")), active)

    def test_failed_reconnect_cannot_clear_newer_attempt(self):
        def fail(*_):
            self.f.update("UPDATE org_connections SET attempt='newer'")
            raise OSError("offline")
        self.read.side_effect = fail
        with self.assertRaises(OSError):
            self.link("other.token")
        self.assertEqual(self.f.one("SELECT attempt FROM org_connections")[0],"newer")

    def test_screening_revokes_preview_without_adding_a_duplicate(self):
        event = item("First",self.f.now)
        self.deliver([event])
        self.f.restart()
        self.deliver([{**event,"redacted":True,"id":"mail-"+event["source"]}])
        self.deliver([event])
        remaining = self.f.one("SELECT redacted,body,sender,url FROM org_notifications")
        self.assertTrue(remaining["redacted"])
        self.assertEqual((remaining["body"],remaining["sender"],remaining["url"]),("","",""))

    def test_real_provider_id_resembling_an_alias_stays_distinct_on_upgrade(self):
        first = item("alpha",self.f.now)
        other = item("mail-"+first["source"],self.f.now)
        self.deliver([first,other])
        self.f.update("UPDATE org_notifications SET source=substr(source,4),seen_at=?",self.f.now)
        self.f.restart()
        self.deliver([first,other])
        self.assertEqual(self.unread(),0)
        sources = self.f.rows("SELECT source FROM org_notifications")
        self.assertEqual(len(sources),2)
        self.assertEqual(len({r["source"] for r in sources}),2)

    def test_onboarding_remains_enabled_with_no_outstanding_assignment(self):
        self.f.update("INSERT INTO org_mail_pool VALUES('botsinbox',1,1,0)")
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
            SELECT id,'email','botsinbox',id,id||'@example.invalid','demo.token'
            FROM org_members WHERE id!='rpc'""")
        self.assertEqual(inbox.onboard(self.f.path,self.f.now),0)
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            child = store.hire(db,self.f.now,store.member(db,"protocol"),"staff",role="Protocol editor",owner=True)
            self.assertEqual(org_directory.email(db,child)["setup"],"choosing")
