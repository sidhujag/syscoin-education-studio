"""A fresh Studio coordinates membership without provisioning agent mail."""
from unittest import TestCase

from studio import cloud_calendar, org_store as store
from tests.native_pg_fixture import native_workspace


class InboxTests(TestCase):
    def test_hiring_never_creates_a_shared_inbox(self):
        workspace = self.enterContext(native_workspace("founder", now=100))
        with workspace.org_database(write=True) as db:
            child = store.hire(db,101,store.member(db,"coordinator"),"staff",
                               name="Nia",role="Protocol editor",owner=True)
        with workspace.org_database() as db:
            self.assertTrue(store.member(db,child)["active"])
            self.assertFalse(cloud_calendar.contacts(db))
            for table in ("org_enrollment", "org_enrollment_policy", "org_mail_pool",
                          "org_mail_requests", "org_connections", "org_notifications", "org_accounts", "org_invited"):
                with self.subTest(table=table):
                    self.assertFalse(db.table_exists(table))
