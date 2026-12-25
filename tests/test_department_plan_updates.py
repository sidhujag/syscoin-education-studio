"""Ordinary signed department planning publishes only owner snapshot hints."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_updates, cloud_view, org_team_plan
from tests.peer_workspace import peer_workspace


class DepartmentPlanUpdates(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            founder = w.founder.work
            grant = founder.placements()["grant"]
            def options():
                return founder._send(dict(action="options", grant=grant), channel="recruit")
            def plan(rows,operation):
                return dict(action="plan",grant=grant,operation=operation,plan=options()["plan"],departments=rows)
            def signed(request):
                return founder._send(request,channel="recruit")
            def shown(owner=True):
                return cloud_view.snapshot(w.service.swarm, w.now, owner=owner).get("departments",[])
            def state():
                with w.db() as db:
                    return tuple(db.execute("SELECT enabled,goal,staffing,version FROM org_control WHERE id=1").fetchone())
            def roles():
                with w.db() as db:
                    return [tuple(r) for r in db.execute("SELECT id,name,parent_id,role,rank,sector FROM org_members ORDER BY id")]
            self.assertEqual(shown(),[])
            self.assertTrue(state()[2])
            before=roles()
            first=[dict(name="Release notes",purpose="Review the release notes.")]
            changed=[dict(name="Release notes",purpose="Review compatibility changes.")]
            with patch.object(cloud_updates,"publish") as publish:
                def check(expected):
                    hints=[c.args[2:] for c in publish.call_args_list]
                    publish.reset_mock()
                    self.assertEqual(hints,expected)
                # The first optional table and plan can both roll back.
                with w.db(write=True) as db:
                    db.execute("SAVEPOINT plan_probe")
                    org_team_plan.replace(db,first)
                    db.execute("ROLLBACK TO plan_probe")
                    db.execute("RELEASE plan_probe")
                self.assertEqual(shown(),[])
                check([])
                request=plan(first,"first-plan")
                check([])
                self.assertEqual(signed(request),{"state":"planned"})
                self.assertEqual(shown(),first)
                self.assertEqual(shown(False),[])
                self.assertEqual(roles(),before)
                check([("work",{})])
                self.assertEqual(signed(request),{"state":"planned"})
                self.assertEqual(shown(),first)
                check([])
                self.assertEqual(signed(plan(first,"same-plan")),{"state":"planned"})
                check([])
                self.assertEqual(signed(plan(changed,"new-purpose")),{"state":"planned"})
                self.assertEqual(shown(),changed)
                check([("work",{})])
                with w.db(write=True) as db:
                    db.execute("SAVEPOINT plan_probe")
                    org_team_plan.replace(db,[])
                    db.execute("ROLLBACK TO plan_probe")
                    db.execute("RELEASE plan_probe")
                self.assertEqual(shown(),changed)
                check([])
                request=plan([],"clear-plan")
                self.assertEqual(signed(request),{"state":"planned"})
                self.assertEqual(shown(),[])
                check([("work",{})])
                self.assertEqual(signed(request),{"state":"planned"})
                check([])
                self.assertEqual(signed(plan([],"same-empty")),{"state":"planned"})
                check([])
                with w.db(write=True) as db:
                    db.execute("UPDATE org_control SET version=version+1 WHERE id=1")
                check([])
                self.assertEqual(roles(),before)
                self.assertEqual(shown(False),[])
                w.service.swarm.org_api_request.assert_not_called()

    def test_sqlite(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Disposable PG")
    def test_postgres(self):
        self.exercise(True)
