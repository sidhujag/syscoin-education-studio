"""A fresh Studio coordinates membership without provisioning agent mail."""
from unittest import TestCase

from studio import cloud_calendar, org_store as store
from tests.native_pg_fixture import native_workspace


class InboxTests(TestCase):
    def test_hiring_never_creates_a_shared_inbox(self):
        workspace = self.enterContext(native_workspace("founder", now=100))
        with workspace.org_database(write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,checked_at)
                VALUES('coordinator','email','invitation','member','contact@example.invalid',100)""")
            child = store.hire(db,101,store.member(db,"coordinator"),"staff",
                               name="Nia",role="Protocol editor",owner=True)
        with workspace.org_database() as db:
            self.assertTrue(store.member(db,child)["active"])
            self.assertEqual(cloud_calendar.contacts(db), {"coordinator":"contact@example.invalid"})
            self.assertEqual(db.execute("SELECT count(*) FROM org_accounts").fetchone()[0], 1)
            for table in ("org_enrollment", "org_enrollment_policy", "org_mail_pool",
                          "org_mail_requests", "org_connections", "org_notifications"):
                with self.subTest(table=table):
                    self.assertFalse(db.table_exists(table))
            columns = set(db.execute("SELECT * FROM org_accounts").fetchone().keys())
            self.assertEqual(columns, {"member_id", "channel", "provider", "account_id",
                                       "handle", "checked_at", "issue"})
