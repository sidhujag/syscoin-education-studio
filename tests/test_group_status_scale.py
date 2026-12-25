"""Current owner group pages should read the same collaboration controls once."""
import os
from unittest import TestCase, skipUnless

from studio import org_chat, org_groups
from tests import test_agent_chat as fixture


class GroupStatusScale(TestCase):
    def check(self, postgres):
        f = (fixture.PostgresChannels if postgres else fixture.Channels)()
        self.addCleanup(f.doCleanups)
        f.setUp()
        p = f.team
        with p.db() as db:
            legacy = org_chat.change(db,p.now,dict(action="create_group",title="Legacy owner room",
                members=[f.ids["Ada"],f.ids["Bob"]]))["group_id"]
            org_chat.post(db,p.now,dict(group_id=legacy,revision=1,body="@Bob Can you check?"))
        # A workspace with no native channel table still projects the legacy room.
        with p.db() as db:
            before = org_groups.groups(db,p.now,[legacy])[legacy]["status"]
            self.assertEqual(before["reason"],"Team work is stopped.")

        native = f.ada.chat.create("Native pending",operation="pending")["group_id"]
        f.join(native,f.ada,f.bob,"native-pending")
        with p.db() as db:
            rev = db.execute("SELECT revision FROM org_chat_groups WHERE id=?",(native,)).fetchone()[0]
            org_chat.post(db,p.now,dict(group_id=native,revision=rev,body="@Bob Can you check?"))
        archived = f.ada.chat.create("Archived native",operation="archived")["group_id"]
        f.owner_group(archived,"archive_group")
        current = [legacy,native] + [f.ada.chat.create(
            f"Current channel {i:03d}",operation=f"bulk-{i:03d}")["group_id"] for i in range(128)]
        def measured(read):
            with p.db() as db:
                sql = []
                changes = db.total_changes
                db.set_trace_callback(sql.append)
                try:
                    result = read(db)
                finally:
                    db.set_trace_callback(None)
                self.assertEqual(db.total_changes,changes)
            # The current native IDs and shared switch do not depend on the
            # number of groups in the owner index or selected status read.
            self.assertLessEqual(sum("org_agent_channels" in line for line in sql),2)
            self.assertLessEqual(sum("org_shared_work" in line for line in sql),2)
            return result

        first = measured(lambda db:org_chat.index(db,p.now,kind="group",page=1))
        second = measured(lambda db:org_chat.index(db,p.now,kind="group",page=2))
        self.assertTrue(first["more"])
        self.assertFalse(second["more"])
        self.assertCountEqual([r["id"] for r in first["items"]+second["items"]],current)
        self.assertEqual(first["archived_groups"],1)
        self.assertEqual([r["id"] for r in measured(
            lambda db:org_chat.index(db,p.now,kind="archived"))["items"]],[archived])
        all_groups = measured(lambda db:org_groups.groups(db,p.now))
        exact = measured(lambda db:org_groups.groups(db,p.now,[native,legacy,archived]))
        self.assertEqual(exact,{key:all_groups[key] for key in (native,legacy,archived)})
        self.assertEqual(exact[native]["status"]["reason"],"No reply has arrived yet.")
        self.assertEqual(exact[legacy]["status"],before)
        self.assertTrue(exact[archived]["status"]["restore_required"])

        # No cached switch, archive or membership can survive a new transaction.
        p.share(False)
        paused = measured(lambda db:org_groups.groups(db,p.now))
        self.assertEqual(paused[native]["status"]["reason"],"Team work is stopped.")
        self.assertEqual(paused[legacy]["status"],before)
        self.assertEqual(paused[archived]["status"],exact[archived]["status"])
        f.owner_group(archived,"restore_group")
        self.assertFalse(measured(lambda db:org_groups.groups(db,p.now,[archived]))[archived]["archived"])
        p.share(True)
        f.bob.chat.leave(f.bob.chat.get(native),operation="depart-pending")
        updated = measured(lambda db:org_groups.groups(db,p.now,[native,legacy]))
        self.assertNotIn(f.ids["Bob"],updated[native]["members"])
        self.assertNotIn(f.ids["Bob"],updated[native]["status"]["waiting"])
        self.assertIn(f.ids["Bob"],updated[legacy]["members"])

    def test_local_group_index_reuses_current_shared_controls(self):
        self.check(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_postgres_group_index_reuses_current_shared_controls(self):
        self.check(True)
