"""A fresh independent workspace does not install the retired hosted perspective schema."""
from unittest import TestCase

from studio import org_store as store
from tests.native_pg_fixture import native_workspace


class PerspectiveRead(TestCase):
    def test_clean_independent_workspace_has_no_hosted_writer_schema(self):
        workspace=self.enterContext(native_workspace())
        revision=workspace.revision()
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertFalse(db.table_exists("org_perspectives"))
        self.assertEqual(workspace.revision(),revision)
