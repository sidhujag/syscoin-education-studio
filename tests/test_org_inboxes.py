"""Exercise notification ordering and wakeups with an offline provider."""
from hashlib import sha256
from unittest import TestCase

from studio import org_directory, org_inboxes as inbox, org_store as store
from tests import historical_workspace_fixture as scripted


def item(name, at, *, invite=False, hidden=False):
    return dict(id=name, source=sha256(name.encode()).hexdigest(), at=at, redacted=hidden,
                sender="sender@example.invalid", title=name, text="Private notes",
                url="https://meet.google.com/abc-defg-hij" if invite else "")


class InboxTests(TestCase):
    def setUp(self):
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0", self.f.now+store.DAY)
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
            VALUES('rpc','email','botsinbox','stub','office@example.invalid','historical')""")

    def deliver(self, items):
        # Pure synthetic historical receipt handling; no provider polling.
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_accounts WHERE member_id='rpc' AND channel='email'").fetchone()
            inbox._save(db,row,items,self.f.now)

    def unread(self):
        return self.f.one("SELECT count(*) FROM org_notifications WHERE member_id='rpc' AND seen_at IS NULL")[0]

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

    def test_old_provider_pool_never_rearms_onboarding(self):
        self.f.update("INSERT INTO org_mail_pool VALUES('botsinbox',1,1,0)")
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
            SELECT id,'email','botsinbox',id,id||'@example.invalid','demo.token'
            FROM org_members WHERE id!='rpc'""")
        self.assertEqual(inbox.onboard(self.f.path,self.f.now),0)
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            child = store.hire(db,self.f.now,store.member(db,"protocol"),"staff",role="Protocol editor",owner=True)
            self.assertEqual(org_directory.email(db,child)["connected_providers"],[])
            self.assertFalse(inbox.provisioning(db,child))
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment WHERE member_id=?",(child,)).fetchone())
