"""Current owner group pages should read the same collaboration controls once."""
from unittest import TestCase

from studio import org_chat, org_groups, org_store as store
from tests import test_agent_chat as fixture
from tests.native_signed_checks import measured as measure_sql, assert_read_only


class GroupStatusScale(TestCase):
    def check(self):
        f = fixture.Channels()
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
            rev = db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(native,)).fetchone()[0]
            org_chat.post(db,p.now,dict(group_id=native,revision=rev,body="@Bob Can you check?"))
        archived = f.ada.chat.create("Archived native",operation="archived")["group_id"]
        f.owner_group(archived,"archive_group")
        current = [legacy,native] + [f.ada.chat.create(
            f"Current channel {i:03d}",operation=f"bulk-{i:03d}")["group_id"] for i in range(128)]
        def measured(read):
            with store.database(p.path) as db:
                sql = []
                with measure_sql(db,sql=sql):
                    result = read(db)
                assert_read_only(sql)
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

    def test_group_index_reuses_current_shared_controls(self):
        self.check()


    def test_exact_room_head_stays_bounded_through_mvcc_versions(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from tests.native_pg_metrics import is_pure_read, measure_reads, plan_blocks
        from tests.peer_workspace import peer_workspace

        with peer_workspace() as w:
            with w.db(write=True) as db:
                room = org_chat.change(db, w.now, dict(action="create_group",
                    title="Room head versions", members=["coordinator", w.members[0]]))["group_id"]
                version = db.execute("SELECT revision FROM org_chat_groups WHERE id=%s", (room,)).fetchone()[0]
                org_chat.post(db,w.now,dict(group_id=room,revision=version,body="Current shared note"))
                empty = org_chat.change(db, w.now, dict(action="create_group",
                    title="Empty next room", members=["coordinator", w.members[0]]))["group_id"]
            with w.db() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
                original_setting = db.execute("SHOW enable_bitmapscan").fetchone()[0]
                expected = org_groups.groups(db,w.now,[room])
                self.assertEqual(db.execute("SHOW enable_bitmapscan").fetchone()[0],original_setting)
                # An absent head must not inherit the lexically preceding room.
                batch = org_groups.groups(db,w.now,[room,empty])
                self.assertLess("group:"+str(room), "group:"+str(empty))
                self.assertIsNone(db.execute("SELECT 1 FROM org_discussion_rooms WHERE thread=%s",
                    ("group:"+str(empty),)).fetchone())
                self.assertEqual(batch[empty]["count"], 0)
                self.assertEqual(org_groups.groups(db,w.now,[empty]), {empty:batch[empty]})
                self.assertEqual(org_groups.groups(db,w.now,[max(room,empty)+10000]),{})
                # The preference is local to the exact SELECT, including if
                # PostgreSQL rejects that SELECT inside an enclosing snapshot.
                from unittest.mock import patch
                execute = db.execute
                def rejected(query, params=None):
                    if "FROM org_chat_groups g" in query and "org_discussion_rooms" in query:
                        return execute("SELECT 1/0")
                    return execute(query,params)
                with patch.object(db,"execute",side_effect=rejected):
                    with self.assertRaises(psycopg.errors.DivisionByZero):
                        org_groups.groups(db,w.now,[room])
                self.assertEqual(db.execute("SHOW enable_bitmapscan").fetchone()[0],original_setting)
                self.assertEqual(org_groups.groups(db,w.now,[room]),expected)
                db.execute("SET LOCAL enable_bitmapscan=off")
                self.assertEqual(org_groups.groups(db,w.now,[room]),expected)
                self.assertEqual(db.execute("SHOW enable_bitmapscan").fetchone()[0],"off")
            self.assertGreater(expected[room]["count"], 0)

            def read():
                with w.db() as db:
                    with measure_reads() as reads:
                        self.assertEqual(org_groups.groups(db,w.now,[room]),expected)
                    plans = [plan for sql,plan in zip(
                        (q for q in reads.statements if is_pure_read(q)),reads.plans)
                        if "FROM org_chat_groups g" in sql and "org_discussion_rooms" in sql]
                    self.assertEqual(len(plans),1)
                    return plan_blocks(plans[0])

            baseline = read()
            # A genuine old read snapshot prevents pruning away the room
            # head versions. No logical room data or actor permissions change.
            dsn = make_conninfo(w.workspace.pool.fixture_dsn,options="-csearch_path="+schema)
            with psycopg.connect(dsn) as held:
                held.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                self.assertIsNotNone(held.execute("SELECT n FROM org_discussion_rooms WHERE thread=%s",
                    ("group:"+str(room),)).fetchone())
                with w.db(write=True) as db:
                    for _ in range(12000):
                        db.execute("UPDATE org_discussion_rooms SET n=n WHERE thread=%s",("group:"+str(room),))
                self.assertLessEqual(read(),baseline+16)
                with w.db(write=True) as db:
                    db.execute("ANALYZE org_discussion_rooms")
                self.assertLessEqual(read(),baseline+16)
                with w.db() as db:
                    self.assertEqual(org_groups.groups(db,w.now)[room],expected[room])
