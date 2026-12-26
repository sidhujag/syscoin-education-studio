"""Signed managed Apps changes refresh the owner's live catalog, not other grants."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_updates, cloud_view
from tests.native_pg_fixture import interrupt_write
from tests import test_app_directory as fixtures

_CATALOG = fixtures._CATALOG


class InstallationUpdates(TestCase):
    def exercise(self):
        f = fixtures.SharedApps()
        self.addCleanup(f.doCleanups)
        f.setUp()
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
            with interrupt_write():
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

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Disposable PostgreSQL")
    def test_postgres(self):
        self.exercise()
