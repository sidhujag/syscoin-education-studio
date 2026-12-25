"""Signed managed Apps changes refresh the owner's live catalog, not other grants."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_updates, cloud_view, pg_workspace
from tests.independent_fixtures import _Pool, _Workspace
from tests import test_app_directory as fixtures

_CATALOG = fixtures._CATALOG


class InstallationUpdates(TestCase):
    def exercise(self, postgres):
        f = fixtures.SharedApps()
        self.addCleanup(f.doCleanups)
        f.setUp()
        if postgres:
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace, "_initial_image", return_value=f.p.path.read_bytes()):
                f.p.path = f.service.swarm.db_path = pg_workspace.Workspace(pool,None)
        else:
            pool = _Pool(workspace_image=f.p.path.read_bytes())
            self.addCleanup(pool.db.close)
            f.p.path = f.service.swarm.db_path = _Workspace(pool)
        self.assertEqual(f.api(_CATALOG)["items"], [])
        self.assertEqual(f.api(_CATALOG,"coordinator")["items"], [])
        def stamp():
            return cloud_view.snapshot(f.service.swarm, owner=True)["app_revision"]
        old = stamp()
        with patch.object(cloud_updates, "publish") as publish:
            def check(label, expected):
                hints = [c.args[2:] for c in publish.call_args_list]
                publish.reset_mock()
                with self.subTest(stage=label):
                    self.assertEqual(hints, expected)
            install = f.plan(actor="coordinator",request="managed-install-001")
            check("preview",[])
            with patch.object(pg_workspace, "_persist", side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    f.api(install,"coordinator")
            self.assertEqual(f.api(_CATALOG)["items"],[])
            self.assertEqual(stamp(),old)
            check("failed commit",[])
            receipt = f.api(install,"coordinator")["receipt"]
            first = stamp()
            self.assertNotEqual(first,old)
            item, = f.api(_CATALOG)["items"]
            self.assertFalse(item["enabled"] or item["subscribed"])
            self.assertEqual(f.api(_CATALOG,"coordinator")["items"],[])
            self.assertEqual(f.api(_CATALOG,"guest")["items"][0]["revision"],item["revision"])
            self.assertEqual(f.api(_CATALOG,"member")["items"][0]["revision"],item["revision"])
            check("install",[("work",{})])
            self.assertEqual(f.api(install,"coordinator")["receipt"],receipt)
            self.assertEqual(stamp(),first)
            check("install replay",[])
            with self.assertRaises(ValueError):
                f.api(dict(install,request_id="managed-duplicate-001"),"coordinator")
            self.assertEqual(stamp(),first)
            check("already installed",[])
            target = f.open(actor="member")
            profile = f.api(_CATALOG,"member")["items"][0]
            self.assertTrue(profile["enabled"] and profile["subscribed"])
            check("private preference",[])
            remove = f.plan(False,actor="coordinator",request="managed-remove-001")
            check("remove preview",[])
            removed = f.api(remove,"coordinator")["receipt"]
            second = stamp()
            self.assertNotEqual(second,first)
            for actor in ("owner","guest","member","coordinator"):
                self.assertEqual(f.api(_CATALOG,actor)["items"],[])
            check("remove",[("work",{})])
            self.assertEqual(f.api(remove,"coordinator")["receipt"],removed)
            self.assertEqual(f.api(install,"coordinator")["receipt"],receipt)
            self.assertEqual(stamp(),second)
            check("historical receipts",[])
            reinstall = f.plan(actor="coordinator",request="managed-reinstall-001")
            f.api(reinstall,"coordinator")
            self.assertNotEqual(stamp(),second)
            restored,=f.api(_CATALOG,"member")["items"]
            self.assertNotEqual(restored["revision"],target["revision"])
            self.assertFalse(restored["enabled"] or restored["subscribed"])
            check("reinstall",[("work",{})])
        f.t.discovery.assert_not_called()
        f.t.transport.assert_not_called()

    def test_sqlite(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Disposable PostgreSQL")
    def test_postgres(self):
        self.exercise(True)
