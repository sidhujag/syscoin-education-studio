"""Credit follows the exact deliverable a colleague cites and its original sources."""

from unittest import TestCase

from studio import org_delivery, org_growth, org_knowledge, org_review_links, org_store as store, org_work
from tests import historical_hosted_receipts, historical_session_fixture, seeded_roster
from tests.native_pg_fixture import reopen_workspace


NOW = 1_800_000_000
FACT = "A sample of ten requests returned eight results."


class WorkSources(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, NOW - 30)

    def handoff(self, db, context=None):
        author = store.member(db, "rpc")
        recipient = store.member(db, "operations")
        spec = org_work.prepare(dict(kind="brief", title=FACT, body="Review summary.",
                                     code="private implementation", revision_of=0), None)
        work = org_work.save(db, NOW+1, author, spec, [])
        if context:
            org_review_links.bind_work(db, context, work, spec)
        reply = org_work.prepare(dict(kind="brief", title="Follow-up", body=f"Based on work #{work}.",
                                      code="", revision_of=0), None)
        citation = org_work.save(db, NOW+2, recipient, reply, [])
        messages = [dict(kind="handoff", sender="rpc", work_id=work)]
        org_growth.capture(db, recipient, NOW+2, dict(messages=messages), citation, None, None, None)
        return work

    def credited(self, db):
        rows = org_growth.history(db, store.member(db, "rpc"))["milestones"]
        return {row["work_id"] for row in rows}

    def test_review_withdrawal_hides_only_the_cited_source_across_reopen(self):
        with store.database(self.path, write=True) as db:
            job, source = historical_session_fixture.seed_completed(db, NOW, "engineering-tools", FACT)
            event = store.event(db, NOW, "engineering-team", "handoff", "Review the result", FACT,
                                peer="rpc", notify=True)
            org_review_links.bind(db, event, {job})
            packet = dict(you=dict(id="rpc"), messages=[dict(id=event, kind="handoff", body=FACT)])
            linked = self.handoff(db, packet)
            other = self.handoff(db)
            self.assertEqual(self.credited(db), {linked, other})
            self.assertTrue(org_knowledge.withdraw(db, source, now=NOW+5))
            self.assertEqual(self.credited(db), {other})
        previous = self.path
        self.path = reopen_workspace(self, previous)
        previous.pool.close()
        with store.database(self.path) as db:
            self.assertEqual(self.credited(db), {other})
            self.assertTrue(db.execute("SELECT 1 FROM org_milestones WHERE work_id=%s", (linked,)).fetchone())

    def test_archived_or_unavailable_brief_hides_only_its_handoff(self):
        with store.database(self.path, write=True) as db:
            project = historical_hosted_receipts.brief(db, NOW, dict(
                track="joint", title="Outcomes", body="Review the results."))["project_id"]
            linked = self.handoff(db)
            other = self.handoff(db)
            db.execute("INSERT INTO org_brief_links VALUES('work',%s,%s)", (linked, project))
            self.assertEqual(self.credited(db), {linked, other})
            with db.transaction(force_rollback=True):
                db.execute("""UPDATE org_briefs_workflow SET source_id='old',source_version='1'
                              WHERE project_id=%s""", (project,))
                self.assertEqual(self.credited(db), {other})
            self.assertEqual(self.credited(db), {linked, other})
            db.execute("UPDATE org_briefs_workflow SET phase='archived' WHERE project_id=%s", (project,))
            self.assertEqual(self.credited(db), {other})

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
