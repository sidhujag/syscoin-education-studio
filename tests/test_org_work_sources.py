"""Read exact recorded handoff evidence and current ordinary Work fields."""

from unittest import TestCase

from studio import org_delivery, org_growth, org_store as store, org_work
from tests import seeded_roster, historical_work_receipts
from tests.native_pg_fixture import reopen_workspace


NOW = 1_800_000_000
FACT = "A sample of ten requests returned eight results."


class WorkSources(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, NOW - 30)

    def work(self, db):
        author = store.member(db, "rpc")
        spec = org_work.prepare(dict(kind="brief", title=FACT, body="Review summary.",
                                     code="private implementation", revision_of=0), None)
        return org_work.save(db, NOW+1, author, spec, [])

    def handoff(self, db):
        work=self.work(db)
        # Seed an exact recorded historical handoff; never interpret prose.
        self.assertTrue(historical_work_receipts.record_milestone(db,NOW+2,"rpc","handoff",work,
            "A colleague cited this work","Historical exact handoff evidence.",work))
        return work

    def credited(self, db):
        return {row[0] for row in db.execute(f"""SELECT work_id FROM org_milestones
            WHERE member_id='rpc' AND kind='handoff' AND {org_growth.current(db)}""")}

    def test_distinct_recorded_handoffs_keep_current_credit_after_reopen(self):
        with store.database(self.path, write=True) as db:
            first=self.handoff(db)
            second=self.handoff(db)
            self.assertEqual(self.credited(db), {first, second})
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()
        with store.database(self.path) as db:
            self.assertEqual(self.credited(db), {first,second})
            for linked in (first,second):
                self.assertTrue(db.execute("SELECT 1 FROM org_milestones WHERE work_id=%s",(linked,)).fetchone())

    def test_fresh_work_has_only_private_code_and_ordinary_document_fields(self):
        with store.database(self.path, write=True) as db:
            self.assertFalse(db.existing_tables("org_calculation_checks", "org_calculation_replays"))
            columns = {r[0] for r in db.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_work'""")}
            self.assertIn("source_code", columns)
            self.assertFalse(columns & {"input_data", "output", "chart"})
            work = self.work(db)
            self.assertEqual(org_delivery._item(db, "rpc", work)["code"], "private implementation")
            self.assertNotIn("code", org_delivery._item(db, "operations", work))
