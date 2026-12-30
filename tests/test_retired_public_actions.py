"""Fresh Studio has no central publication archive or operation."""
from importlib.util import find_spec
from unittest import TestCase

from studio import cloud, org_store as store
from tests import seeded_roster


class RetiredPublicActions(TestCase):
    def test_current_workspace_has_no_central_public_archive_or_route(self):
        workspace=seeded_roster.init(self,now=1800000000)
        self.assertNotIn("public",cloud.WRITES)
        for module in ("cloud_public","org_public","org_distribution","org_public_support","org_social"):
            self.assertIsNone(find_spec("studio."+module))
        with store.database(workspace) as db:
            for table in ("org_public_accounts","org_public_posts","org_public_attempts",
                          "org_public_samples","org_public_questions","org_public_briefs",
                          "org_channels","org_channel_consent","org_channel_jobs"):
                self.assertFalse(db.table_exists(table),table)
