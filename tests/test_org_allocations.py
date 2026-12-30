"""A removed owner research operation cannot manufacture authority or a receipt."""
from unittest import TestCase
from studio import organization, org_arrival_mail, org_store as store
from tests.native_pg_fixture import reopen_workspace


class Allocation(TestCase):
    def test_direct_removed_research_actions_cannot_create_evidence_after_reopen(self):
        from tests.test_peer_placement import Placement
        f=Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        def state(db):
            for table in ("org_research_scopes","org_session_policy","org_task_provenance","org_compute"):
                self.assertFalse(db.table_exists(table))
            return (store.settings(db)["version"],tuple(db.execute("""SELECT
                (SELECT count(*) FROM org_grant_claims),
                (SELECT count(*) FROM org_turns),
                (SELECT count(*) FROM org_receipts)""").fetchone()))
        with store.database(f.path) as db:
            self.assertIn("coordinator",org_arrival_mail.external(db))
            before=state(db)
        for step in range(2):
            for action in ("assign","verify","amend","decline"):
                data=dict(action="research_scope",version=before[0],request_id=f"removed-{step}-{action}",
                          decision=action,job=1,member_id="coordinator",scope_id=1,scope_revision=1,
                          reason="No hosted research",trial_rule=None)
                with self.subTest(step=step,action=action),self.assertRaises(ValueError):
                    organization.act(f.service.swarm,data,now=f.now)
            with store.database(f.path) as db:
                self.assertEqual(state(db),before)
            if step==0:
                f.path=f.service.swarm.db_path=reopen_workspace(self,f.path)
