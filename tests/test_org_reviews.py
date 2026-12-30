"""No centrally hosted expert role on a fresh Studio workspace."""
from unittest import TestCase
from studio import org_store as store
from tests import seeded_roster

NOW=1_800_000_000


class RetiredHostedHiring(TestCase):
    def test_retired_expert_hire_no_longer_creates_a_hosted_role(self):
        workspace=seeded_roster.init(self,now=NOW-30)
        with store.database(workspace,write=True) as db:
            before=db.execute("SELECT count(*) FROM org_members").fetchone()[0]
            with self.assertRaises(ValueError):
                store.hire(db,NOW,store.member(db,"engineering-team"),"expert",
                           role="Dev toolchain compiler reviewer")
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0],before)
            self.assertFalse(db.table_exists("org_assessments"))
