"""Managed installation confirmation remains fresh until its exact write commits."""
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from studio import app_native, pg_workspace
from tests.test_app_directory import SharedApps


class FreshLifecycle:
    def workspace(self):
        f = SharedApps("test_owner_fresh_and_no_ambient_parameters")
        self.addCleanup(f.doCleanups)
        f.setUp()
        if self.postgres:
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=f.p.path.read_bytes()):
                f.p.path = f.service.swarm.db_path = pg_workspace.Workspace(pool,None)
        return f

    def expire_during_write(self, f, plan):
        checks = []
        def validate(token, fresh=False):
            if fresh:
                checks.append(token)
                if len(checks) > 1:
                    return None
            # The existing ordinary login stays active even after the
            # specific fresh confirmation expires under the writer.
            return f.t.show.get(token)
        with patch.object(f.service.identity,"validate",side_effect=validate):
            try:
                f.api(plan)
            except app_native.ConfirmAccount:
                pass
            else:
                self.fail(f"Expired confirmation committed with fresh checks {checks!r}: {self.journal(f)!r}")
        self.assertEqual(checks,["owner","owner"])

    def journal(self, f):
        with f.p.db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_app_installations'").fetchone():
                return []
            return [tuple(r) for r in db.execute("SELECT app,installed,request,checksum FROM org_app_installations ORDER BY id")]

    def test_install_is_rolled_back_if_fresh_confirmation_expires(self):
        f = self.workspace()
        plan = f.plan()
        self.expire_during_write(f,plan)
        self.assertFalse(f.api(dict(action="managed"))["items"][0]["installed"])
        self.assertEqual(self.journal(f),[])
        # A renewed confirmation may submit the identical request once.
        result = f.api(plan)
        self.assertTrue(result["receipt"]["installed"])
        self.assertEqual(f.api(plan),result)
        self.assertEqual(len(self.journal(f)),1)
        f.t.transport.assert_not_called()
        f.t.discovery.assert_not_called()

    def test_remove_is_rolled_back_and_old_receipt_keeps_original_disposition(self):
        f = self.workspace()
        install = f.plan()
        saved = f.api(install)
        target = f.open()
        previous = self.journal(f)
        remove = f.plan(False,request="remove-fresh-confirmation")
        self.expire_during_write(f,remove)
        self.assertEqual(self.journal(f),previous)
        item, = f.api(dict(action="catalog"))["items"]
        self.assertEqual(item["revision"],target["revision"])
        self.assertTrue(item["enabled"] and item["pinned"] and item["subscribed"])
        # Returning an exact already-committed historical receipt does not
        # require a second mutation or change the current installation.
        checks = []
        def recover(token,fresh=False):
            if fresh:
                checks.append(token)
                if len(checks)>1:
                    return None
            return f.t.show.get(token)
        with patch.object(f.service.identity,"validate",side_effect=recover):
            self.assertEqual(f.api(install),saved)
        self.assertEqual(checks,["owner"])
        self.assertEqual(self.journal(f),previous)
        self.assertFalse(f.api(remove)["receipt"]["installed"])
        self.assertEqual(f.api(install),saved)
        self.assertEqual(f.api(dict(action="catalog"))["items"],[])
        self.assertEqual(len(self.journal(f)),2)
        f.t.transport.assert_not_called()
        f.t.discovery.assert_not_called()


class LocalFresh(FreshLifecycle,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires disposable loopback PostgreSQL")
class PostgresFresh(FreshLifecycle,TestCase):
    postgres=True
