"""Retired numerical choices cannot create an owner receipt or credits."""
from unittest import TestCase

from studio import org_store as store

NOW = 1_800_000_000


class CurrentOwnerReceiptBoundary(TestCase):
    def test_retired_economy_action_cannot_forge_owner_credit_or_receipt(self):
        from studio import cloud_learning, organization
        from tests.native_pg_fixture import native_workspace
        path=self.enterContext(native_workspace("demo",now=NOW))
        with store.database(path,write=True) as db:
            request=dict(action="economy",id=77,objective="max",replace=0,reason="A use.",
                         cents=0,passed=10,saved_percent=100,request_id="forged-credit")
            before=db.execute("SELECT count(*) FROM org_receipts").fetchone()[0]
            with self.assertRaisesRegex(ValueError,"Choose one owner decision"):
                cloud_learning.decide(db,NOW,request)
            with self.assertRaisesRegex(ValueError,"Unknown owner action"):
                organization._modify(db,store.settings(db),request,NOW)
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0],before)
            self.assertFalse(db.existing_tables("org_economy","org_economy_history","org_contributions",
                                                "org_priority_debits","org_priority_grants"))
