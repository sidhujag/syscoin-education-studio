"""Only active current roster appearance changes refresh the owner overview."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_updates, cloud_view, org_appearance, pg_workspace
from tests import test_appearance as fixtures
from tests.independent_fixtures import _Pool, _Workspace


class AppearanceUpdates(TestCase):
    def exercise(self, postgres):
        f=fixtures.Appearance()
        self.addCleanup(f.doCleanups)
        f.setUp()
        team=f.team
        if postgres:
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=team.path.read_bytes()):
                team.path=team.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        else:
            pool=_Pool(workspace_image=team.path.read_bytes())
            self.addCleanup(pool.db.close)
            team.path=team.service.swarm.db_path=_Workspace(pool)

        def roster(owner):
            return {row["id"]:row["portrait"] for row in cloud_view.snapshot(team.service.swarm,now=team.now,
                                                                            owner=owner)["members"]}

        with patch.object(cloud_updates,"publish") as publish:
            def observe(label,expected):
                hints=[c.args[2:] for c in publish.call_args_list]
                publish.reset_mock()
                with self.subTest(stage=label):
                    self.assertEqual(hints,expected)

            old=roster(True)
            # An applicant's proposal and acceptance before placement are not
            # active roster imagery and must not wake unrelated agents.
            candidate=f.client.propose(f.first,rights="synthetic",previous=0)
            self.assertEqual(roster(True),old)
            self.assertEqual(roster(False),old)
            observe("private-proposal",[])
            self.assertEqual(f.approve(candidate)["state"],"accepted")
            self.assertEqual(roster(True),old)
            observe("unplaced-accept",[])
            member=f.place()
            publish.reset_mock() # existing roster placement hint
            self.assertEqual(roster(True)[member],"")
            old=roster(True)
            with patch.object(pg_workspace,"_persist",side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    f.aster.activate(candidate,application=f.application)
            self.assertEqual(roster(True),old)
            self.assertEqual(roster(False),old)
            observe("activation-rollback",[])
            active=f.aster.activate(candidate,application=f.application)
            self.assertEqual(active["state"],"active")
            shown=dict(old,**{member:"a"+candidate["asset"]})
            self.assertEqual(roster(True),shown)
            self.assertEqual(roster(False),shown)
            observe("activate",[("work",{})])
            self.assertEqual(f.aster.activate(candidate,application=f.application),active)
            observe("activate-replay",[])
            change=f.client.propose(f.second,rights="synthetic",previous=1)
            self.assertEqual(roster(True),shown)
            observe("replacement-proposal",[])
            self.assertEqual(f.client.propose(f.second,rights="synthetic",previous=1),change)
            observe("proposal-replay",[])
            self.assertEqual(f.aster.review(change,application=f.application,decision="revise",
                                           note="Keep the face recognizable.")["state"],"revision")
            self.assertEqual(roster(True),shown)
            observe("private-revision",[])
            next_face=f.client.propose(f.second,rights="synthetic",previous=2)
            observe("new-proposal",[])
            self.assertEqual(roster(True),shown)
            result=f.approve(next_face)
            self.assertEqual(result["state"],"active")
            updated=dict(shown,**{member:"a"+next_face["asset"]})
            self.assertEqual(roster(True),updated)
            self.assertEqual(roster(False),updated)
            observe("active-replacement",[("work",{})])
            self.assertEqual(f.aster.review(next_face,application=f.application,decision="accept"),result)
            observe("replacement-replay",[])
            with team.db() as db:
                self.assertEqual(org_appearance.visible(db,next_face["asset"]),member)
                self.assertFalse(org_appearance.visible(db,candidate["asset"]))
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_sqlite(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Disposable PostgreSQL")
    def test_postgres(self):
        self.exercise(True)
