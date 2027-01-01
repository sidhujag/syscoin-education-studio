"""Native PostgreSQL full workspace transaction and bootstrap regressions."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from psycopg import errors, sql

from studio import cloud_updates, org_roster, org_store, pg_workspace
from tests.pg_fixture import pg_pool



class NativeWorkspace(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool(shared=True))
        self.bootstrap = self.enterContext(patch.object(pg_workspace, "_bootstrap", wraps=pg_workspace._bootstrap))

    def workspace(self):
        return pg_workspace.Workspace(self.pool)

    def test_concurrent_fresh_seed_is_one_native_schema(self):
        ready = Barrier(4)
        def start(_):
            ready.wait(10)
            return self.workspace()
        with ThreadPoolExecutor(max_workers=4) as workers:
            workspaces = list(workers.map(start, range(4)))
        self.bootstrap.assert_called_once()
        for workspace in workspaces:
            with workspace.org_database() as db:
                row = db.execute("SELECT id,name FROM org_members").fetchone()
                self.assertEqual(tuple(row), ("coordinator", "Awaiting coordinator"))
                self.assertEqual(dict(row), {"id":"coordinator", "name":"Awaiting coordinator"})
                self.assertEqual(row["ID"], row[0])
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 1)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
        with self.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('studio_block')").fetchone()[0])
            self.assertEqual(pg.execute("SELECT count(*) FROM org_control").fetchone()[0], 1)

    def test_fresh_workspace_installs_arrival_and_peer_dependencies_once(self):
        from studio.pg_org import Database
        probes = []
        lookup = Database.table_exists

        def observe(db, name):
            probes.append(name)
            return lookup(db, name)

        with patch.object(Database, "table_exists", observe):
            workspace = self.workspace()
        for table in ("org_arrivals", "org_peer_positions"):
            self.assertLessEqual(probes.count(table), 1, table)
        indexes = ("org_arrival_placed_member", "org_arrival_member_latest", "org_arrival_placed_key")
        with workspace.org_database() as db:
            self.assertEqual(db.relation_kinds(*indexes), dict.fromkeys(indexes, "i"))
            tables = {"org_arrivals", "org_email_invites", "org_peer_positions", "org_peer_entries"}
            self.assertEqual(db.existing_tables(*tables), tables)

    def test_restart_uses_the_existing_schema_without_running_ddl(self):
        from studio import cloud_media, org_guide_catalog
        from tests.native_pg_fixture import reopen_workspace
        from tests.native_pg_metrics import trace_statements
        w = self.workspace()
        def relations():
            with self.pool.connection() as pg:
                return pg.execute("""SELECT relname,oid FROM pg_class
                    WHERE relnamespace=current_schema()::regnamespace ORDER BY relname""").fetchall()
        before = relations()
        revision = w.revision()
        with (patch.object(cloud_media, "install", side_effect=AssertionError("Repeated media setup")),
              patch.object(org_guide_catalog, "install", side_effect=AssertionError("Repeated catalog setup")),
              trace_statements() as statements):
            cold = reopen_workspace(self,w)
            again = reopen_workspace(self,cold)
        self.bootstrap.assert_called_once()
        self.assertFalse([q for q in statements if q.lstrip().upper().startswith(("CREATE ", "ALTER ", "DROP "))])
        self.assertEqual(before, relations())
        for current in (cold, again):
            self.assertEqual(current.record_namespace, w.record_namespace)
            self.assertEqual(current.revision(), revision)

    def service_config(self, **changes):
        from dataclasses import replace
        from secrets import token_urlsafe
        from studio import cloud
        return replace(cloud.Config("https://studio.example.invalid",
            "123-fixture.apps.googleusercontent.com","owner@example.org",(),token_urlsafe(32),"",
            deployment="fixture"),**changes)

    def test_previous_format_is_rejected_before_workspace_and_service_mutation(self):
        from studio import cloud, cloud_identity, cloud_media, cloud_vault
        from tests.native_signed_checks import schema
        # Reproduce the preceding incompatible native schema, not a migration.
        with patch.object(pg_workspace,"FORMAT",6):
            prior=self.workspace()
        with prior.org_database(write=True) as db:
            db.execute("UPDATE org_control SET goal='Preserve preceding work'")
            db.execute("ALTER TABLE org_attendance DROP COLUMN start_event")
            db.execute("ALTER TABLE org_attendance ADD COLUMN after_event BIGINT NOT NULL")
            db.execute("ALTER TABLE org_attendance ADD COLUMN leave_after BIGINT NOT NULL DEFAULT 0")
            db.execute("""INSERT INTO org_attendance(actor,room,binding,expires,cleanup_until,checked,
                state,after_event,ticket) VALUES('coordinator','old-room','old-binding',1800000900,
                1800000960,1800000000,'ready',0,'old-ticket')""")
            db.execute("DROP TABLE studio_calendar_check")  # any startup repair would be observable
        def snapshot(pg):
            return (schema(pg),
                    pg.execute("SELECT * FROM studio_workspace").fetchall(),
                    pg.execute("SELECT goal FROM org_control").fetchall(),
                    pg.execute("""SELECT column_name,is_nullable FROM information_schema.columns
                        WHERE table_schema=current_schema() AND table_name='org_attendance'
                        ORDER BY ordinal_position""").fetchall(),
                    pg.execute("SELECT * FROM org_attendance").fetchall())
        cfg=self.service_config()
        with (patch.object(cloud_media,"install",wraps=cloud_media.install) as media,
              patch.object(cloud_identity,"Identity",wraps=cloud_identity.Identity) as identity,
              patch.object(cloud_vault,"Vault",wraps=cloud_vault.Vault) as vault):
            # Independent cold startup and a caught error inside a caller-owned
            # transaction must both leave the prior format and data untouched.
            with self.pool.connection() as pg:
                before=snapshot(pg)
            self.assertEqual(before[1][0][1],6)
            self.assertIn(("after_event","NO"),before[3])
            self.assertNotIn(("start_event","YES"),before[3])
            self.assertEqual(len(before[4]),1)
            with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                self.workspace()
            with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                cloud.Service(cfg,self.pool)
            with self.pool.connection() as pg:
                self.assertEqual(snapshot(pg),before)
                with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                    cloud.Service(cfg,self.pool)
                self.assertEqual(snapshot(pg),before)
            media.assert_not_called()
            identity.assert_not_called()
            vault.assert_not_called()
        with self.pool.connection() as pg:
            self.assertEqual(snapshot(pg),before)

    def test_format8_relay_shape_is_rejected_without_mutation(self):
        from studio import cloud, cloud_identity, cloud_media, cloud_vault
        from tests.native_signed_checks import schema
        # Reproduce removed format8 shared shapes, not a migration.
        with patch.object(pg_workspace,"FORMAT",8):
            prior=self.workspace()
        with prior.org_database(write=True) as db:
            db.execute("ALTER TABLE org_control ADD COLUMN enabled INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE org_servers ADD COLUMN notice BIGINT DEFAULT 0")
            db.execute("ALTER TABLE org_servers ADD COLUMN missing_notice BIGINT DEFAULT 0")
            db.execute("UPDATE org_control SET goal='Preserve preceding work',enabled=1")
            db.execute("""CREATE TABLE org_minds(
                id TEXT PRIMARY KEY REFERENCES org_members(id), focus TEXT NOT NULL DEFAULT '',
                outlook TEXT NOT NULL DEFAULT '', review_at BIGINT NOT NULL DEFAULT 0,
                last_at BIGINT, turns BIGINT NOT NULL DEFAULT 0, last_change BIGINT NOT NULL DEFAULT 0,
                tool TEXT NOT NULL DEFAULT '')""")
            db.execute("""INSERT INTO org_minds(id,focus,outlook,review_at,last_at,turns,last_change,tool)
                VALUES('coordinator','Old focus','Old outlook',1800000900,1800000000,3,1800000000,'old-tool')""")
            db.execute("""CREATE TABLE org_agenda (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                member_id TEXT NOT NULL REFERENCES org_members(id),
                title TEXT NOT NULL, due_at BIGINT NOT NULL, repeat_minutes BIGINT NOT NULL)""")
            db.execute("CREATE INDEX org_agenda_due ON org_agenda(member_id,due_at,id)")
            db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                VALUES('coordinator','Old hosted reminder',1800000900,0)""")
            db.execute("""CREATE TABLE org_turns(
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                member_id TEXT NOT NULL REFERENCES org_members(id), epoch BIGINT NOT NULL,
                started_at BIGINT NOT NULL, deadline BIGINT NOT NULL, model TEXT NOT NULL,
                status TEXT NOT NULL, sent_at BIGINT, finished_at BIGINT, input_tokens BIGINT,
                output_tokens BIGINT, result TEXT NOT NULL DEFAULT '', charged INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES('coordinator',0,1800000000,1800000300,'fixture','working')""")
            db.execute("ALTER TABLE org_portable_peers ADD COLUMN hosted INTEGER NOT NULL")
            db.execute("ALTER TABLE org_portable_relay ADD COLUMN origin TEXT NOT NULL")
            peer=org_roster.add(db,"coordinator","staff","Previous peer","Developer","Global",101)
            db.execute("INSERT INTO org_portable_peers VALUES('coordinator',%s,1)",(peer,))
            event=org_store.event(db,101,"coordinator","handoff","Old relay","Keep previous work.",
                                  peer=peer,notify=False)
            db.execute("""INSERT INTO org_portable_relay
                (operation,event,sender,recipient,source,target,kind,parent,checksum,received,origin)
                VALUES('old-operation',%s,'coordinator',%s,'old-source','hosted',
                       'question','','old-checksum',NULL,'null')""",(event,peer))
            db.execute("DROP TABLE studio_calendar_check")  # any startup repair would be observable
        def columns(pg,table):
            return pg.execute("""SELECT column_name,is_nullable FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name=%s ORDER BY ordinal_position""",
                (table,)).fetchall()
        def snapshot(pg):
            return (schema(pg),
                    pg.execute("SELECT * FROM studio_workspace").fetchall(),
                    pg.execute("SELECT goal,enabled FROM org_control").fetchall(),
                    columns(pg,"org_portable_peers"),columns(pg,"org_portable_relay"),
                    pg.execute("SELECT * FROM org_portable_peers").fetchall(),
                    pg.execute("SELECT * FROM org_portable_relay").fetchall(),
                    pg.execute("SELECT * FROM org_agenda").fetchall(),
                    pg.execute("SELECT * FROM org_turns").fetchall(),
                    columns(pg,"org_minds"),pg.execute("SELECT * FROM org_minds").fetchall(),
                    columns(pg,"org_servers"))
        cfg=self.service_config()
        with (patch.object(cloud_media,"install",wraps=cloud_media.install) as media,
              patch.object(cloud_identity,"Identity",wraps=cloud_identity.Identity) as identity,
              patch.object(cloud_vault,"Vault",wraps=cloud_vault.Vault) as vault):
            # Independent cold startup and a caught error inside a caller-owned
            # transaction must both leave the prior format and data untouched.
            with self.pool.connection() as pg:
                before=snapshot(pg)
            self.assertEqual(before[1][0][1],8)
            self.assertIn(("hosted","NO"),before[3])
            self.assertIn(("origin","NO"),before[4])
            self.assertEqual(len(before[5]),1)
            self.assertEqual(len(before[6]),1)
            self.assertEqual(before[2],[("Preserve preceding work",1)])
            self.assertEqual(len(before[7]),1)
            self.assertEqual(len(before[8]),1)
            self.assertIn(("focus","NO"),before[9])
            self.assertEqual(len(before[10]),1)
            self.assertIn(("notice","YES"),before[11])
            self.assertIn(("missing_notice","YES"),before[11])
            with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                self.workspace()
            with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                cloud.Service(cfg,self.pool)
            with self.pool.connection() as pg:
                self.assertEqual(snapshot(pg),before)
                with self.assertRaisesRegex(RuntimeError,"fresh native PostgreSQL workspace"):
                    cloud.Service(cfg,self.pool)
                self.assertEqual(snapshot(pg),before)
            media.assert_not_called()
            identity.assert_not_called()
            vault.assert_not_called()
        with self.pool.connection() as pg:
            self.assertEqual(snapshot(pg),before)

    def test_fresh_format_and_current_service_restart_preserve_namespace(self):
        from studio import cloud
        from tests.native_signed_checks import schema
        self.assertEqual(pg_workspace.FORMAT,10)
        cfg=self.service_config()
        service=cloud.Service(cfg,self.pool)
        w=service.swarm.db_path
        with self.pool.connection() as pg:
            marker=pg.execute("SELECT format,revision FROM studio_workspace").fetchone()
            self.assertEqual(marker,(10,1))
            for table in ("org_turns","org_counted_failures","org_reasoning","org_agenda","org_minds"):
                self.assertIsNone(pg.execute("SELECT to_regclass(%s)",(table,)).fetchone()[0],table)
            control={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_control'""")}
            self.assertEqual(control,{"id","version","epoch","goal","staffing"})
            servers={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_servers'""")}
            self.assertFalse(servers & {"notice","missing_notice"})
            for table in ("org_spoken","org_meet_parts","org_meet_names","org_meet_splits","org_voice_pending",
                          "org_voice_followups","org_voice_reminders"):
                self.assertIsNone(pg.execute("SELECT to_regclass(%s)",(table,)).fetchone()[0],table)
            self.assertFalse(pg.execute("""SELECT 1 FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_voice_tools'
                AND column_name='seen_turn'""").fetchone())
            routes={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_chat_routes'""")}
            self.assertEqual(routes,{"event","member","room","question","answer","report"})
            fields={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_service_requests'""")}
            self.assertFalse(fields & {"epoch","question","report"})
            attendance={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_attendance'""")}
            self.assertIn("start_event",attendance)
            self.assertFalse(attendance & {"after_event","leave_after"})
            peer_columns={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_portable_peers'""")}
            self.assertEqual(peer_columns,{"actor","peer"})
            relay_columns={row[0] for row in pg.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='org_portable_relay'""")}
            self.assertEqual(relay_columns,{"operation","event","sender","recipient","source","target",
                                            "kind","parent","checksum","received"})
            before=schema(pg)
        current=cloud.Service(cfg,self.pool)
        self.assertEqual(current.swarm.db_path.record_namespace,w.record_namespace)
        self.bootstrap.assert_called_once()
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT format,revision FROM studio_workspace").fetchone(),marker)
            self.assertEqual(schema(pg),before)
        self.assertTrue(current.settings()["independent"])

    def test_invalid_service_config_cannot_leave_partial_startup(self):
        from studio import cloud
        from tests.native_signed_checks import schema
        # Wrong vault key syntax fails after auth initialization, and an
        # invalid Apps path fails after workspace initialization.
        for change in ({"encryption":"invalid"}, {"apps_file":"relative.json"}):
            with self.subTest(change=change), self.pool.connection() as pg:
                before=schema(pg)
                with self.assertRaises(ValueError):
                    cloud.Service(self.service_config(**change),self.pool)
                self.assertEqual(schema(pg),before)
                self.assertIsNone(pg.execute("SELECT to_regclass('studio_workspace')").fetchone()[0])
        with self.pool.connection() as pg:
            self.assertEqual(schema(pg),())

    def test_actual_native_revision_noop_and_outer_rollback(self):
        w = self.workspace()
        self.assertEqual(w.revision(), 1)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET epoch=%s", (17,))
            key = org_roster.add(db, "coordinator", "staff", "İpek", "Scientist", "Global", 101)
        self.assertEqual(w.revision(), 2)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET epoch=17")
        self.assertEqual(w.revision(), 2)
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with self.pool.connection():
                with w.org_database(write=True) as db:
                    db.execute("UPDATE org_control SET epoch=29")
                    db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)", ("r","d","{}",100))
                with w.org_database() as db:
                    self.assertEqual(org_store.settings(db)["epoch"],29)
                raise RuntimeError("abort")
        self.assertEqual(w.revision(), 2)
        with self.workspace().org_database() as db:
            self.assertEqual(org_store.settings(db)["epoch"], 17)
            self.assertEqual(db.execute("SELECT name FROM org_members WHERE id=%s",(key,)).fetchone()[0], "İpek")
            self.assertIsNone(db.execute("SELECT 1 FROM org_receipts").fetchone())

    def test_read_only_server_rejects_write_even_inside_existing_writer(self):
        w = self.workspace()
        with self.assertRaises(errors.ReadOnlySqlTransaction):
            with w.org_database() as db:
                db.execute("UPDATE org_control SET epoch=9")
        with self.pool.connection() as pg:
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET epoch=8")
                with self.assertRaises(errors.ReadOnlySqlTransaction):
                    with w.org_database() as read:
                        self.assertEqual(read.execute("SHOW transaction_read_only").fetchone()[0], "on")
                        self.assertEqual(org_store.settings(read)["epoch"], 8)
                        read.execute("""WITH edited AS (UPDATE org_control SET epoch=9 RETURNING epoch)
                            SELECT epoch FROM edited""")
                self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "off")
                self.assertEqual(org_store.settings(db)["epoch"], 8)
                db.execute("UPDATE org_control SET epoch=11")
        with w.org_database() as db:
            self.assertEqual(org_store.settings(db)["epoch"], 11)
        self.assertEqual(w.revision(), 2)

    def test_portal_session_checkout_is_already_server_read_only(self):
        w = self.workspace()
        with self.pool.portal_read():
            with self.pool.connection() as pg:
                self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "on")
            with w.org_database() as db:
                self.assertEqual(org_store.settings(db)["epoch"], 0)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "off")

    def test_overlapping_writer_aborts_without_receipt_or_revision(self):
        w = self.workspace()
        with self.assertRaisesRegex(RuntimeError, "Overlapping"):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET epoch=3")
                with w.org_database(write=True):
                    self.fail("A nested writer must be refused")
        self.assertEqual(w.revision(),1)
        with w.org_database() as db:
            self.assertEqual(org_store.settings(db)["epoch"],0)

    def test_read_snapshot_does_not_block_actual_writer(self):
        w=self.workspace()
        def write():
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET epoch=7")
        with ThreadPoolExecutor(max_workers=1) as worker:
            with w.org_database() as db:
                self.assertEqual(org_store.settings(db)["epoch"],0)
                self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
                worker.submit(write).result(timeout=5)
                self.assertEqual(org_store.settings(db)["epoch"],0)
            with w.org_database() as db:
                self.assertEqual(org_store.settings(db)["epoch"],7)

    def test_notification_and_receipt_commit_together(self):
        w = self.workspace()
        topic = cloud_updates._topic(w.record_namespace)
        target = cloud_updates._target(w.record_namespace, None, "work")
        with self.pool.listener() as listener:
            listener.execute(sql.SQL("LISTEN {}").format(sql.Identifier(topic)))
            with self.assertRaisesRegex(RuntimeError, "abort"):
                with self.pool.connection() as pg:
                    with w.org_database(write=True) as db:
                        db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("r","d","{}",100))
                        cloud_updates.publish(pg,w.record_namespace,"work",{})
                    raise RuntimeError("abort")
            self.assertEqual(list(listener.notifies(timeout=.05,stop_after=1)),[])
            with w.org_database() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM org_receipts").fetchone())
            with self.pool.connection() as pg:
                with w.org_database(write=True) as db:
                    db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("r","d","{}",100))
                    cloud_updates.publish(pg,w.record_namespace,"work",{})
            notifications=list(listener.notifies(timeout=2,stop_after=1))
            self.assertEqual([n.payload for n in notifications],[target])
            with w.org_database() as db:
                self.assertEqual(db.execute("SELECT response FROM org_receipts").fetchone()[0],"{}")

    def test_cold_native_reader_across_multiple_commits_and_rollback(self):
        from tests.native_pg_fixture import reopen_workspace
        w=self.workspace()
        cold=reopen_workspace(self,w)
        with w.org_database(write=True) as db:
            db.execute("UPDATE org_control SET epoch=11")
            db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("one","d1","{}",100))
        with self.assertRaises(InterruptedError):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET epoch=99")
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",("aborted","d2","{}",101))
                raise InterruptedError
        self.assertEqual(cold.revision(),2)
        for epoch,key in ((12,"two"),(13,"three")):
            with w.org_database(write=True) as db:
                db.execute("UPDATE org_control SET epoch=%s",(epoch,))
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",(key,key,"{}",102))
        self.assertEqual(w.revision(),4)
        for reader in (cold,reopen_workspace(self,w)):
            with reader.org_database() as db:
                self.assertEqual(org_store.settings(db)["epoch"],13)
                self.assertEqual(list(map(tuple,db.execute(
                    "SELECT request_id,digest FROM org_receipts ORDER BY request_id"))),
                    [("one","d1"),("three","three"),("two","two")])
            self.assertEqual(reader.revision(),4)

    def test_table_exists_uses_only_the_exact_current_schema_and_relation_kind(self):
        from studio.pg_org import Database
        with self.pool.connection() as pg, pg.transaction(force_rollback=True):
            primary=pg.execute("SELECT current_schema()").fetchone()[0]
            mixed=primary+"_Mixed"
            pg.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(mixed)))
            pg.execute(sql.SQL("CREATE TABLE {}.{} (id bigint)").format(
                sql.Identifier(primary),sql.Identifier("OtherOnly")))
            pg.execute(sql.SQL("SET LOCAL search_path TO {},{}").format(
                sql.Identifier(mixed),sql.Identifier(primary)))
            pg.execute('CREATE TABLE "ExactCase"(id bigint)')
            pg.execute('CREATE TABLE "Parent"(id bigint) PARTITION BY RANGE(id)')
            pg.execute('CREATE VIEW "NotTable" AS SELECT 1 AS value')
            pg.execute('CREATE INDEX "NotTableIndex" ON "ExactCase"(id)')
            db=Database(pg,write=True)
            try:
                with patch.object(db,"execute",wraps=db.execute) as queries:
                    self.assertTrue(db.table_exists("ExactCase"))
                    self.assertTrue(db.table_exists("Parent"))
                    for name in ("exactcase","OtherOnly","NotTable","NotTableIndex","Missing"):
                        self.assertFalse(db.table_exists(name))
                    self.assertEqual(queries.call_count,7)
                    self.assertTrue(all(call.args[0].lstrip().startswith("SELECT") for call in queries.call_args_list))
                # No stale schema cache on an explicit current writer.
                pg.execute('DROP TABLE "ExactCase"')
                self.assertFalse(db.table_exists("ExactCase"))
                pg.execute('CREATE TABLE "ExactCase"(id bigint)')
                self.assertTrue(db.table_exists("ExactCase"))
            finally:
                db.close()

    def test_current_revision_poll_reads_only_one_native_revision(self):
        import psycopg
        w=self.workspace()
        execute=psycopg.Connection.execute
        queries=[]
        def observed(pg,query,*args,**kw):
            queries.append(str(query))
            return execute(pg,query,*args,**kw)
        with patch.object(psycopg.Connection,"execute",observed):
            self.assertEqual(w.revision(),1)
        semantic=[q for q in queries if "studio_workspace" in q]
        self.assertEqual(len(semantic),1)
        self.assertIn("revision",semantic[0])
        self.assertFalse(any("org_" in q or "studio_block" in q or
                             q.lstrip().upper().startswith(("INSERT","UPDATE","DELETE","CREATE","ALTER","DROP"))
                             for q in queries),queries)

    def test_independent_pools_keep_both_nonoverlapping_native_commits(self):
        from tests.native_pg_fixture import reopen_workspace
        w=self.workspace()
        other=reopen_workspace(self,w)
        ready=Barrier(2)
        def write(args):
            site,key=args
            ready.wait(10)
            with site.org_database(write=True) as db:
                db.execute("INSERT INTO org_receipts VALUES(%s,%s,%s,%s)",(key,key,"{}",100))
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(write,((w,"first"),(other,"second"))))
        cold=reopen_workspace(self,w)
        self.assertEqual(cold.revision(),3)
        with cold.org_database() as db:
            self.assertEqual(list(map(tuple,db.execute("SELECT request_id,digest FROM org_receipts ORDER BY request_id"))),
                             [("first","first"),("second","second")])
            self.assertFalse(db.table_exists("studio_block"))
