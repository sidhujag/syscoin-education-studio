"""Credit follows the exact deliverable a colleague cites and its original sources."""

from unittest import TestCase

from studio import org_delivery, org_growth, org_store as store, org_work
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


NOW = 1_800_000_000
FACT = "A sample of ten requests returned eight results."


class WorkSources(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, NOW - 30)

    def handoff(self, db):
        author = store.member(db, "rpc")
        recipient = store.member(db, "operations")
        spec = org_work.prepare(dict(kind="brief", title=FACT, body="Review summary.",
                                     code="private implementation", revision_of=0), None)
        work = org_work.save(db, NOW+1, author, spec, [])
        reply = org_work.prepare(dict(kind="brief", title="Follow-up", body=f"Based on work #{work}.",
                                      code="", revision_of=0), None)
        citation = org_work.save(db, NOW+2, recipient, reply, [])
        messages = [dict(kind="handoff", sender="rpc", work_id=work)]
        org_growth.capture(db, recipient, NOW+2, dict(messages=messages), citation, None, None, None)
        return work

    def credited(self, db):
        return {row[0] for row in db.execute(f"""SELECT work_id FROM org_milestones
            WHERE member_id='rpc' AND kind='handoff' AND {org_growth.current(db)}""")}

    def test_distinct_cited_deliverables_keep_current_credit_after_reopen(self):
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
            work = self.handoff(db)
            self.assertEqual(org_delivery._item(db, "rpc", work)["code"], "private implementation")
            self.assertNotIn("code", org_delivery._item(db, "operations", work))
