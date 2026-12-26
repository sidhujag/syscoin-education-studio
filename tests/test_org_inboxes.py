"""Historical provider state cannot rearm central onboarding."""
from unittest import TestCase

from studio import org_directory, org_inboxes as inbox, org_store as store
from tests import historical_workspace_fixture as scripted


class InboxTests(TestCase):
    def setUp(self):
        self.f = scripted.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.update("UPDATE org_minds SET next_at=%s,review_at=0", self.f.now+store.DAY)
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
            VALUES('rpc','email','botsinbox','stub','office@example.invalid','historical')""")

    def test_old_provider_pool_never_rearms_onboarding(self):
        self.f.update("INSERT INTO org_mail_pool VALUES('botsinbox',1,1,0)")
        self.f.update("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
            SELECT id,'email','botsinbox',id,id||'@example.invalid','demo.token'
            FROM org_members WHERE id!='rpc'""")
        self.assertFalse(hasattr(inbox,"onboard"))
        self.f.restart()
        with store.database(self.f.path,write=True) as db:
            child = store.hire(db,self.f.now,store.member(db,"protocol"),"staff",role="Protocol editor",owner=True)
            self.assertEqual(org_directory.email(db,child)["connected_providers"],[])
            self.assertFalse(hasattr(inbox,"provisioning"))
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment WHERE member_id=%s",(child,)).fetchone())
