"""No central engineering executor is available through current permissions."""
from studio import org_store as store, org_grants, cloud_learning
from tests.test_org_grants import payload
from unittest import TestCase
from tests.native_pg_fixture import native_workspace


class CurrentNoCentralInitiative(TestCase):
    def test_current_permission_catalog_cannot_admit_a_retired_patch_executor(self):
        now=1800000000
        workspace=self.enterContext(native_workspace("demo",now=now))
        with store.database(workspace,write=True) as db:
            # A retained explicit standing grant is not proof of a current
            # integration offer, and cannot create a proposal or a job.
            target="historical-engineering-scope"
            grant=org_grants.manage(db,now,payload(actor="rpc",team=False,target=target),
                                    [dict(action="draft_pr",target=target)])
            self.assertFalse(db.table_exists("org_coding"))
        with store.database(workspace) as db:
            row,=[r for r in cloud_learning._permissions(db,now,[]) if r["id"]==grant["id"]]
            self.assertFalse(row["available"])
            self.assertNotIn("initiative",row)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.table_exists("org_patch_scopes"))
            self.assertFalse(db.table_exists("org_patch_proposals"))
