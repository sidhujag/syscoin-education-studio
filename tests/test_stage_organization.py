"""Only temporary synthetic backups. No Studio instance, listener, model or service."""

from contextlib import closing, redirect_stderr, redirect_stdout
from email.message import Message
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from scripts import stage_organization as staging
from studio import (__main__, attention, capabilities, editorial, interjections, local_session,
                    manager, manager_admin, media, organization, org_coordination, org_inboxes, org_knowledge,
                    org_projects, org_standalone, org_store, org_work, personas, postmill,
                    runtime, triage)
from studio.swarm import Swarm


SOURCES = Path(__file__).resolve().parents[1] / "sources"
RUN = "a" * 32
NOW = 1798000000


def run_sql(path, statement, args=()):
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(statement, args).fetchall()


def fingerprint(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes())
            for p in root.rglob("*") if p.is_file()}


class OfflineMerge(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root)}, clear=True))
        for name in ("socket.socket.connect", "subprocess.Popen", "studio.owner.token",
                     "studio.credentials.load_key", "studio.org_inboxes._credential",
                     "studio.codex_runner.request", "studio.org_runtime.process_one"):
            self.enterContext(patch(name, side_effect=AssertionError(f"Unexpected operation {name}")))
        self.enterContext(patch("studio.org_transcribe.available", return_value=False))
        self.studio = self.root / "Studio backup #1"
        self.studio.mkdir(mode=0o700)
        self.team = self.studio / "Organization"
        self.dest = self.root / "Candidate ? #1"
        self.main = self.studio / staging.MAIN
        self.private = self.studio / staging.PRIVATE
        self.org = self.team / staging.TEAM
        self.target = self.dest / staging.MAIN

        # Same initializers as Studio before the shared Organization store.
        Swarm(self.main, SOURCES)
        self.main.chmod(0o600)
        for module in (capabilities, personas, media, editorial, interjections, triage,
                       attention, manager, manager_admin, runtime):
            module.init(self.main)
        run_sql(self.main, """INSERT INTO runs(id,topic,mode,status,research_count,catalog,models,created_at,updated_at)
                             VALUES(?,'Synthetic history','demo','closed',4,'[]','{}',1,1)""", (RUN,))
        run_sql(self.main, "INSERT INTO events(id,run_id,message,created_at) VALUES(30,?,'Archived',1)", (RUN,))
        run_sql(self.main, "UPDATE learning_schedule SET enabled=1,hours=7")
        run_sql(self.private, """INSERT INTO private_triage(title,evidence,origin,status,created_at,updated_at)
                                 VALUES('Local hold','Private note',?,'reviewed',1,1)""", (RUN,))
        self.swarm = org_standalone.workspace(self.team, SOURCES)
        org_store.init(self.org, NOW)

    def stage(self):
        return staging.stage(self.studio, self.team, self.dest)

    def populate(self):
        self.ask = dict(action="ask", request_id="original-ask", version=1,
                        member_id="protocol", body="What changed?")
        self.receipt = organization.act(self.swarm, self.ask, now=NOW)
        with org_store.database(self.org, write=True) as db:
            db.execute("UPDATE org_control SET budget=9,epoch=7,stopped_at=?", (NOW,))
            db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status,
                sent_at,finished_at,charged,input_tokens,output_tokens)
                VALUES(31,'protocol',7,1,60,'test','completed',2,3,1,21,9)""")
            db.execute("INSERT INTO org_reasoning VALUES(31,'high','Synthetic fixture')")
            db.execute("UPDATE org_questions SET status='answered',answer='Two edits.',turn_id=31,ended_at=3")
            db.execute("""INSERT INTO org_traits(id,member_id,kind,text,why,at)
                          VALUES(31,'protocol','habit','Read','Testing',2)""")
            db.execute("UPDATE org_members SET rowid=300,name='Ari Q' WHERE id='protocol'")
            db.execute("UPDATE org_minds SET focus='Counters',turns=1 WHERE id='protocol'")
            who = org_store.member(db, "protocol")
            note = org_store.remember(db, NOW, "protocol", "team", who, "lesson", "Matching", "Two edits", "Owner")
            db.execute("INSERT INTO org_vectors VALUES('note',?,'title','local',?)", (note, b'\x00\x01'))
            revision = 0
            for title in ("Design", "Revision"):
                draft = org_work.prepare(dict(kind="brief", revision_of=revision, title=title,
                                             body="Two edits", code=""), None)
                revision = org_work.save(db, NOW, who, draft, [])
            org_projects.apply(db, who, NOW, dict(action="create", id=0, lead_id="auxpow", title="Counters",
                                                   body="Review two edits", status="active"), revision)
            msg = org_store.event(db, NOW, "owner", "message", "Review", "Two edits", peer="auxpow", notify=True)
            db.execute("INSERT INTO org_delivery VALUES(?,1,'Partial')", (msg,))
            db.execute("INSERT INTO org_agenda VALUES(31,'protocol','Next review',?,0)", (NOW + 3600,))
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                          VALUES('protocol','email','agentmail','sample','example.invalid','example.token')""")
            db.execute("""INSERT INTO org_notifications(member_id,channel,source,at,received_at,sender,title,
                          body,url,redacted,calendar) VALUES('protocol','email','first',?,?,'','Invite','','',1,0)""",
                       (NOW, NOW))
            db.execute("UPDATE sqlite_sequence SET seq=77 WHERE name='org_notifications'")
        org_store.init(self.org, NOW)

    def test_preserves_history_holds_sequences_and_only_reference_files(self):
        self.populate()
        with closing(postmill._ledger(self.studio / staging.LEDGER)) as db, db:
            db.execute("INSERT INTO postmill_drafts VALUES('delivered','{}')")
        private = org_inboxes.vault(self.org)
        private.mkdir()
        for path in (self.studio / "owner.token", self.team / "owner.token", self.studio / "openai.key",
                     self.studio / "manager-client.token", private / "example.token"):
            path.write_text("synthetic-do-not-copy")
        before = fingerprint(self.studio)
        counts = self.stage()
        self.assertEqual(before, fingerprint(self.studio))
        self.assertEqual(counts["org_work"], 2)
        self.assertEqual(counts["org_members"], 42)
        self.assertEqual(self.dest.stat().st_mode & 0o777, 0o700)
        self.assertEqual({p.name for p in self.dest.iterdir()}, {staging.MAIN, staging.PRIVATE, staging.LEDGER})
        for path in self.dest.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.stat().st_nlink, 1)
            self.assertNotIn(b"synthetic-do-not-copy", path.read_bytes())
        self.assertFalse(org_inboxes.vault(self.target).exists())
        self.assertTrue(triage.held(self.target, RUN))
        self.assertEqual(run_sql(self.target, "SELECT id,message FROM events"), [(30, "Archived")])
        self.assertEqual(run_sql(self.target, "SELECT max(enabled) FROM personas"), [(0,)])
        self.assertEqual(run_sql(self.target, "SELECT enabled,hours FROM learning_schedule"), [(0, 7)])
        self.assertEqual(run_sql(self.target, "PRAGMA application_id"), [(0,)])
        self.assertEqual(run_sql(self.dest / staging.LEDGER, "SELECT * FROM postmill_drafts"), [("delivered", "{}")])
        self.assertEqual(run_sql(self.target, "SELECT seq FROM sqlite_sequence WHERE name='org_notifications'"), [(77,)])
        self.assertEqual(run_sql(self.target, "SELECT seq FROM sqlite_sequence WHERE name='events'"), [(30,)])
        for name in counts:
            query = f"SELECT * FROM {name}"
            self.assertCountEqual(run_sql(self.org, query), run_sql(self.target, query), name)
        self.assertEqual(run_sql(self.target, "SELECT rowid FROM org_members WHERE id='protocol'"), [(300,)])

    def test_finished_call_with_unknown_usage_is_preserved_without_holding_staging(self):
        run_sql(self.main, "INSERT INTO outreach_pending_usage VALUES('example','completed',0)")
        self.stage()
        with closing(sqlite3.connect(self.dest / staging.MAIN)) as db:
            self.assertEqual(db.execute("SELECT * FROM outreach_pending_usage").fetchall(),
                             [("example","completed",0)])

    def test_existing_projects_do_not_become_coordination_work(self):
        self.populate()
        with org_store.database(self.org) as db:
            self.assertFalse(org_coordination.integrated(db))
            self.assertFalse(staging.INTEGRATED & staging._tables(db))
        self.stage()
        organization.init(self.target)
        with org_store.database(self.target, write=True) as db:
            self.assertTrue(org_coordination.integrated(db))
            for table in staging.INTEGRATED:
                self.assertIsNone(db.execute(f"SELECT 1 FROM {table}").fetchone())
            old = db.execute("SELECT * FROM org_projects").fetchone()
            result = org_coordination.create(db, NOW + 1, dict(track="joint", title="New local brief",
                                                               body="Check the timeline against the drawing."))
            self.assertGreater(result["project_id"], old["id"])
            self.assertEqual(db.execute("SELECT * FROM org_projects WHERE id=?", (old["id"],)).fetchone(), old)
            self.assertEqual(org_store.settings(db)["enabled"], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM tasks").fetchone())
        self.assertTrue(triage.held(self.target, RUN))

    def test_missing_or_prepopulated_integrated_tables_block_publication(self):
        self.populate()
        initialize = org_store.init
        for sql in ("DROP TABLE org_held_events", "INSERT INTO org_held_events SELECT id,1 FROM org_events LIMIT 1"):
            with self.subTest(sql=sql):
                def incomplete(path):
                    initialize(path)
                    run_sql(path, sql)

                with patch.object(org_store, "init", side_effect=incomplete), self.assertRaisesRegex(ValueError, "workflow"):
                    self.stage()
                self.assertFalse(self.dest.exists())

    def test_private_standup_history_and_fresh_one_shot_after_reopen(self):
        self.populate()
        self.stage()
        organization.init(self.target)
        app = SimpleNamespace(organization_only=False, owner_token="new-owner", manager_token="manager",
                              owner_sessions=local_session.BrowserSessions(scope=local_session.OWNER_SCOPE),
                              swarm=SimpleNamespace(db_path=self.target, model_provider="codex"), accepting=Event())
        app.accepting.set()

        def room(credential):
            handler = __main__.Handler.__new__(__main__.Handler)
            handler.server = SimpleNamespace(app=app, server_port=8765)
            handler.path, handler.command, handler.headers = "/api/private/organization/room", "GET", Message()
            handler.headers["Host"] = "127.0.0.1:8765"
            handler.headers["Authorization"] = "Bearer " + credential
            handler.json = lambda status, data: (status, data)
            return handler.do_GET()

        self.assertEqual(room("manager")[0], 403)
        self.assertEqual(room("old-workspace-owner")[0], 403)
        self.assertEqual(room("new-owner")[1]["items"][0]["answer"], "Two edits.")
        self.assertEqual(organization.act(app.swarm, self.ask), self.receipt)
        request = dict(self.ask, request_id="fresh", body="And next?")
        fresh = organization.act(app.swarm, request)
        self.assertGreater(fresh["item_id"], self.receipt["item_id"])
        self.assertEqual(organization.act(app.swarm, request), fresh)
        organization.act(app.swarm, dict(action="cancel_ask", item_id=fresh["item_id"], version=1, request_id="cancel"))
        organization.init(self.target)
        status, result = room("new-owner")
        self.assertEqual(status, 200)
        self.assertEqual([q["status"] for q in result["items"]], ["cancelled", "answered"])
        self.assertFalse(result["enabled"])
        self.assertEqual(run_sql(self.target, "SELECT count(*) FROM org_turns"), [(1,)])

    def test_normal_additive_backfills_are_run_only_on_candidate(self):
        with org_store.database(self.org, write=True) as db:
            who = org_store.member(db, "protocol")
            first = org_store.remember(db, NOW, "protocol", "team", who, "lesson", "Old", "First", "Fixture")
            last = org_knowledge.supersede(db, first, title="New", body="Second", source="Fixture", now=NOW)
            db.execute("DELETE FROM org_authors WHERE note_id=?", (last,))
            db.execute("INSERT INTO org_enrollment(member_id,issued_at) VALUES('protocol',1)")
            db.execute("DROP TABLE org_reserved_names")
            db.execute("DROP TABLE org_enrollment_policy")
        before = fingerprint(self.studio)
        counts = self.stage()
        self.assertEqual(before, fingerprint(self.studio))
        self.assertEqual(counts["org_reserved_names"], counts["org_members"])
        self.assertEqual(counts["org_enrollment_policy"], 1)
        self.assertEqual(run_sql(self.target, "SELECT author FROM org_authors WHERE note_id=?", (last,)), [("protocol",)])

    def test_legacy_notification_ids_gain_an_autoincrement_sequence(self):
        self.populate()
        # The older notification table stopped at INTEGER PRIMARY KEY.
        with closing(sqlite3.connect(self.org)) as db, db:
            db.execute("ALTER TABLE org_notifications RENAME TO old_inbox")
            db.executescript(org_inboxes.SCHEMA.replace(" AUTOINCREMENT", ""))
            db.execute("INSERT INTO org_notifications SELECT * FROM old_inbox")
            db.execute("DROP TABLE old_inbox")
        self.stage()
        self.assertEqual(run_sql(self.target, "SELECT id,source FROM org_notifications"), [(1, "first")])
        self.assertEqual(run_sql(self.target, "SELECT seq FROM sqlite_sequence WHERE name='org_notifications'"), [(1,)])

    def test_discovery_cannot_reopen_work_but_private_holds_stay_in_force(self):
        run_sql(self.main, "UPDATE runs SET mode='openai',status='done',result='{}'")
        self.stage()
        self.assertTrue(editorial._held(self.target, RUN))
        self.dest = self.root / "second"
        run_sql(self.private, "DELETE FROM private_triage")
        with self.assertRaisesRegex(ValueError, "editorial review"):
            self.stage()
        run_sql(self.main, """INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,
            created_at,status,decision) VALUES(?,?,'openai','delivery','{}',1,1,'complete','release')""",
            (RUN, editorial.version_of({})))
        with self.assertRaisesRegex(ValueError, "waiting to render"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_missing_receipts_or_mismatched_hold_block_publication(self):
        run_sql(self.private, "UPDATE private_triage SET origin=?", ("b" * 32,))
        with self.assertRaisesRegex(ValueError, "no matching Studio run"):
            self.stage()
        run_sql(self.private, "UPDATE private_triage SET origin=?", (RUN,))
        with closing(postmill._ledger(self.studio / staging.LEDGER)) as db, db:
            db.execute("INSERT INTO postmill_drafts VALUES('in-flight',NULL)")
        with self.assertRaisesRegex(ValueError, "postmill_drafts"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_refuses_unfinished_work_even_while_stopped(self):
        for path, sql in (
            (self.org, "UPDATE org_control SET enabled=1"),
            (self.org, "INSERT INTO org_questions(member_id,at,question,status) VALUES('protocol',1,'?','pending')"),
            (self.org, """INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,sent_at)
                          VALUES('protocol',1,1,100,'test','interrupted',2)"""),
            (self.org, "INSERT INTO org_connections VALUES('protocol','email','connecting')"),
            (self.main, "UPDATE runs SET status='queued'"),
            (self.main, "UPDATE personas SET lease='busy'"),
            (self.main, "INSERT INTO manager_admin_receipts VALUES('draft','inbox','fixture',1,NULL)"),
            (self.main, """INSERT INTO tasks(id,run_id,role,title,status,ordinal,model,payload,created_at,
                           updated_at,cancelled_lease) SELECT 'id',id,'analyst','Title','cancelled',1,
                           'test','{}',1,1,'unsettled' FROM runs"""),
            (self.main, "INSERT INTO outreach_pending_usage VALUES('id','receipt',1)"),
            (self.main, "INSERT INTO media_jobs(run_id,status,updated_at) VALUES('run','rendering',1)"),
            (self.private, "UPDATE private_triage SET status='queued'"),
        ):
            with self.subTest(sql=sql):
                original = path.read_bytes()
                run_sql(path, sql)
                with self.assertRaises(ValueError):
                    self.stage()
                self.assertFalse(self.dest.exists())
                path.write_bytes(original)

    def test_rejects_missing_or_unsafe_siblings_and_sidecars(self):
        for suffix in ("-shm", "-wal", "-journal"):
            marker = Path(str(self.main) + suffix)
            marker.touch()
            with self.assertRaisesRegex(ValueError, "sidecars"):
                self.stage()
            marker.unlink()
        self.private.chmod(0o644)
        with self.assertRaises(ValueError):
            self.stage()
        saved = self.private.rename(self.studio / "saved")
        saved.chmod(0o600)
        with self.assertRaises(FileNotFoundError):
            self.stage()
        self.private.symlink_to(saved)
        with self.assertRaises(ValueError):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_open_wal_is_neither_ignored_nor_checkpointed(self):
        with closing(sqlite3.connect(self.main)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("UPDATE learning_schedule SET hours=11")
            writer.commit()
            self.assertGreater(Path(str(self.main) + "-wal").stat().st_size, 0)
            before = fingerprint(self.studio)
            with self.assertRaisesRegex(ValueError, "sidecars"):
                self.stage()
            self.assertEqual(fingerprint(self.studio), before)
            self.assertFalse(self.dest.exists())
        self.stage()
        self.assertEqual(run_sql(self.target, "SELECT enabled,hours FROM learning_schedule"), [(0, 11)])

    def test_rejects_wrong_schemas_reference_and_orphans(self):
        self.populate()
        for path, sql in (
            (self.main, "CREATE TABLE OrG_accounts(anything)"),
            (self.org, "PRAGMA application_id=0"),
            (self.org, "UPDATE org_accounts SET key_ref='../other.token'"),
            (self.org, "UPDATE org_accounts SET key_ref='raw-value'"),
            (self.org, "UPDATE org_accounts SET lease='checking'"),
            (self.org, "ALTER TABLE org_accounts ADD COLUMN api_key TEXT"),
            (self.org, "DROP TABLE org_delivery"),
            (self.org, "CREATE TABLE org_briefs_workflow(id INTEGER PRIMARY KEY)"),
            (self.org, "UPDATE org_work SET member_id='missing'"),
            (self.private, "INSERT INTO owner_actions(item_id,action,created_at) VALUES(100,'reply',1)"),
        ):
            with self.subTest(sql=sql):
                original = path.read_bytes()
                run_sql(path, sql)
                with self.assertRaises(ValueError):
                    self.stage()
                self.assertFalse(self.dest.exists())
                path.write_bytes(original)

    def test_interrupted_publish_rolls_back_and_retry_never_overwrites(self):
        original = os.link
        before = fingerprint(self.studio)

        def interrupt(src, dst):
            if dst.name == staging.MAIN:
                self.assertTrue((self.dest / staging.PRIVATE).is_file())
                raise KeyboardInterrupt()
            original(src, dst)

        with patch("os.link", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            self.stage()
        self.assertFalse(self.dest.exists())
        self.assertEqual(before, fingerprint(self.studio))
        self.assertEqual(list(self.root.glob(".studio-stage-*")), [])
        self.stage()
        result = fingerprint(self.dest)
        with self.assertRaises(ValueError):
            self.stage()
        self.assertEqual(result, fingerprint(self.dest))
        self.assertEqual(before, fingerprint(self.studio))

    def test_changed_input_or_unsafe_output_cannot_publish(self):
        source_vault = org_inboxes.vault(self.main)
        source_vault.mkdir(mode=0o700)
        for dest in (self.studio, self.team / "candidate", self.studio / "candidate", source_vault / "candidate"):
            with self.assertRaises(ValueError):
                staging.stage(self.studio, self.team, dest)
        vault = org_inboxes.vault(self.target)
        vault.mkdir()
        with self.assertRaises(ValueError):
            self.stage()
        vault.rmdir()
        original = staging._merge

        def drift(*args):
            counts = original(*args)
            run_sql(self.main, "UPDATE personas SET enabled=0")
            return counts

        with patch.object(staging, "_merge", side_effect=drift), self.assertRaisesRegex(ValueError, "changed"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_cli_only_reports_counts_and_does_not_require_a_ledger(self):
        self.populate()
        out = StringIO()
        flags = ["stage_organization.py", "--studio", str(self.studio), "--organization", str(self.team),
                 "--output", str(self.dest)]
        with patch("sys.argv", flags), redirect_stdout(out):
            staging.main()
        self.assertIn("42 members, 2 work records, 1 saved owner request", out.getvalue())
        self.assertNotIn("example.token", out.getvalue())
        self.assertNotIn("Two edits", out.getvalue())
        self.assertFalse((self.dest / staging.LEDGER).exists())

    def preflight_cli(self, code):
        return self.aggregate_cli("--preflight", code)

    def aggregate_cli(self, action, code):
        args = ["stage_organization.py", "--studio", str(self.studio), "--organization", str(self.team),
                action]
        output, errors = StringIO(), StringIO()
        with patch("sys.argv", args), redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(staging.main(), code)
        self.assertEqual(errors.getvalue(), "")
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertNotIn("owner-only-example", output.getvalue())
        self.assertNotIn("example.token", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(set(report), {"counts", "blockers"})
        for group in report.values():
            self.assertTrue(all(type(n) is int and n >= 0 for n in group.values()))
        return report

    def test_preflight_five_unclaimed_reports_are_blockers_without_private_reads(self):
        self.populate()
        with closing(sqlite3.connect(self.private)) as db, db:
            db.executemany("""INSERT INTO private_triage(title,evidence,status,created_at,updated_at)
                           VALUES('owner-only-example',?,'queued',1,1)""", [(f"owner-only-example-{n}",) for n in range(5)])
        original = sqlite3.connect
        connections = []

        def observe(database, **kwargs):
            self.assertTrue(kwargs.get("uri"))
            self.assertIn("?mode=ro", database)
            connections.append(database)
            db = original(database, **kwargs)

            def allow(action, table, column, *args):
                if action == sqlite3.SQLITE_READ and column in {
                        "evidence", "title", "body", "key_ref", "handle", "answer", "response", "question", "sender"}:
                    return sqlite3.SQLITE_DENY
                if action in (sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_DELETE,
                              sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_CREATE_TABLE):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(allow)
            return db

        before = fingerprint(self.studio)
        with patch.object(sqlite3, "connect", side_effect=observe), \
                patch.object(staging, "TemporaryDirectory", side_effect=AssertionError("No staging")), \
                patch.object(org_store, "init", side_effect=AssertionError("No migrations")):
            report = self.preflight_cli(1)
        self.assertEqual(len(connections), 3)
        self.assertEqual(report["blockers"], {"private_reports_queued_unclaimed": 5})
        self.assertEqual(report["counts"]["private_reports_claimed"], 0)
        self.assertEqual(report["counts"]["organization_enabled"], 0)
        self.assertEqual(report["counts"]["process_state_checked"], 0)
        self.assertEqual(fingerprint(self.studio), before)
        with self.assertRaisesRegex(ValueError, "private_triage"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_preflight_reports_all_categories_with_pending_standup_and_claimed_reviews(self):
        run_sql(self.org, "UPDATE org_control SET enabled=1")
        run_sql(self.org, "INSERT INTO org_questions(member_id,at,question,status) VALUES('protocol',1,'?','pending')")
        run_sql(self.main, "INSERT INTO outreach_pending_usage VALUES('item','owner-only-example',1)")
        with closing(sqlite3.connect(self.private)) as db, db:
            db.executemany("""INSERT INTO private_triage(title,evidence,status,created_at,updated_at,nonce,lease_until)
                VALUES('owner-only-example','owner-only-example',?,1,1,?,?)""",
                [("queued", None, 0), ("reviewing", "owner-only-example", 2**50), ("reviewing", "stale", 1)])
        with closing(postmill._ledger(self.studio / staging.LEDGER)) as db, db:
            db.execute("INSERT INTO postmill_drafts VALUES('owner-only-example',NULL)")
        report = self.preflight_cli(1)
        self.assertEqual(report["counts"]["databases_read"], 4)
        self.assertEqual(report["blockers"], {"private_reports_claimed": 1, "private_reports_queued_unclaimed": 1,
            "private_reports_unsettled": 1, "organization_enabled": 1, "org_questions": 1,
            "outreach_pending_usage": 1, "postmill_drafts": 1})

    def test_preflight_includes_live_wal_without_checkpoint_or_new_files(self):
        with closing(sqlite3.connect(self.main)) as db:
            db.execute("UPDATE runs SET status='queued'")
            db.commit()
            before = fingerprint(self.studio)
            report = self.preflight_cli(1)
            self.assertEqual(report["blockers"], {"studio_sidecars": 2, "runs": 1})
            after = fingerprint(self.studio)
            self.assertEqual(set(before), set(after))
            for path in before:
                if not path.name.endswith("-shm"):  # Ordinary SQLite reader marks.
                    self.assertEqual(before[path], after[path])
            with self.assertRaisesRegex(ValueError, "sidecars"):
                self.stage()
        run_sql(self.main, "UPDATE runs SET status='closed'")
        before = fingerprint(self.studio)
        report = self.preflight_cli(0)
        self.assertEqual(report["blockers"], {})
        self.assertEqual(report["counts"]["offline_validation_completed"], 0)
        self.assertEqual(report["counts"]["process_state_checked"], 0)
        self.assertEqual(fingerprint(self.studio), before)

    def test_preflight_counts_five_unclaimed_reports_across_open_databases(self):
        with closing(sqlite3.connect(self.main)) as main, closing(sqlite3.connect(self.private)) as private:
            main.execute("SELECT count(*) FROM runs").fetchone()
            private.execute("PRAGMA journal_mode=WAL")
            private.executemany("""INSERT INTO private_triage(title,evidence,status,created_at,updated_at)
                VALUES('owner-only-example',?,'queued',1,1)""", [(str(n),) for n in range(5)])
            private.commit()
            self.assertGreater(Path(str(self.private) + "-wal").stat().st_size, 0)
            report = self.preflight_cli(1)
            self.assertEqual(report["counts"]["databases_read"], 3)
            self.assertEqual(report["counts"]["organization_enabled"], 0)
            self.assertEqual(report["counts"]["process_state_checked"], 0)
            self.assertEqual(report["counts"]["private_reports_claimed"], 0)
            self.assertEqual(report["blockers"], {"studio_sidecars": 2, "private_sidecars": 2,
                                                  "private_reports_queued_unclaimed": 5})
            self.assertEqual(private.execute("SELECT count(*) FROM private_triage WHERE status='queued' AND nonce IS NULL")
                             .fetchone()[0], 5)
        self.assertEqual(self.preflight_cli(1)["blockers"], {"private_reports_queued_unclaimed": 5})

    def test_preflight_ignores_only_ctime_changes_on_the_wal(self):
        with closing(sqlite3.connect(self.main)) as writer:
            writer.execute("UPDATE runs SET status='queued'")
            writer.commit()
            wal = Path(str(self.main.resolve()) + "-wal")
            original = staging._stamp
            before = original(wal, staging.MAIN)
            for index, field in enumerate(("device", "inode", "size", "mtime", "ctime")):
                with self.subTest(field=field):
                    after = list(before)
                    after[index] += 1
                    stamps = iter((before, tuple(after)))

                    def observe(path, name):
                        return next(stamps) if path == wal else original(path, name)

                    with patch.object(staging, "_stamp", observe):
                        report = self.preflight_cli(1)
                    expected = "runs" if field == "ctime" else "studio_changed"
                    self.assertEqual(report["blockers"], {"studio_sidecars": 2, expected: 1})

    def test_preflight_discards_counts_after_a_concurrent_wal_commit(self):
        count = staging._count_work
        with closing(sqlite3.connect(self.main)) as writer:
            writer.execute("UPDATE runs SET status='queued'")
            writer.commit()

            def changed(db, name):
                result = count(db, name)
                if name == staging.MAIN:
                    writer.execute("UPDATE runs SET status='closed'")
                    writer.commit()
                return result

            with patch.object(staging, "_count_work", changed):
                report = self.preflight_cli(1)
            self.assertEqual(report["blockers"], {"studio_sidecars": 2, "studio_changed": 1})
            self.assertNotIn("personas_enabled", report["counts"])

    def test_preflight_skips_incomplete_sidecars_and_rejects_unsafe_private_input(self):
        Path(str(self.main) + "-wal").touch()
        self.private.chmod(0o644)
        before = fingerprint(self.studio)
        report = self.preflight_cli(1)
        self.assertEqual(report["blockers"], {"private_unavailable": 1, "studio_sidecars": 1, "studio_unavailable": 1})
        self.assertEqual(report["counts"]["databases_read"], 1)
        self.assertNotIn("private_reports_claimed", report["counts"])
        self.assertEqual(fingerprint(self.studio), before)

    def test_preflight_marks_a_changed_source_and_redacts_database_errors(self):
        count = staging._count_work

        def changed(db, name):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            if name == staging.PRIVATE:
                raise sqlite3.DatabaseError("owner-only-example")
            result = count(db, name)
            if name == staging.MAIN:
                run_sql(self.main, "UPDATE personas SET enabled=0")
            return result
        with patch.object(staging, "_count_work", side_effect=changed):
            report = self.preflight_cli(1)
        self.assertEqual(report["blockers"], {"studio_changed": 1, "private_unavailable": 1})
        self.assertNotIn("personas_enabled", report["counts"])
        self.assertFalse(self.dest.exists())

    def test_preflight_cannot_be_combined_with_a_destination(self):
        args = ["stage_organization.py", "--preflight", "--studio", str(self.studio),
                "--organization", str(self.team), "--output", str(self.dest)]
        with patch("sys.argv", args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stop:
            staging.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertFalse(self.dest.exists())

    def waiting_queues(self):
        run_sql(self.private, "UPDATE private_triage SET status='queued'")
        with closing(sqlite3.connect(self.private)) as db, db:
            db.executemany("""INSERT INTO private_triage(title,evidence,status,created_at,updated_at)
                VALUES('owner-only-example',?,'queued',1,1)""", [(str(n),) for n in range(4)])
        run_sql(self.main, "UPDATE runs SET mode='openai',status='done',result='{}'")
        with closing(sqlite3.connect(self.main)) as db, db:
            db.executemany("""INSERT INTO persona_messages(sender,recipient,pair_key,mode,subject,reason,
                syscoin_value,sources,fingerprint,status,created_at,updated_at)
                VALUES('core-watch','tanenbaum-lab','pair','openai','owner-only-example','r','v','[]',?,?,1,1)""",
                [("a","pending"), ("b","deferred")])

    def test_rehearsal_of_fresh_backups_opens_a_read_only_board_without_publishing(self):
        before = fingerprint(self.root)
        board = org_coordination.board

        def inspect(db, now):
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            candidate = Path(db.execute("PRAGMA database_list").fetchone()["file"])
            self.assertEqual(candidate.parent.stat().st_mode & 0o777, 0o700)
            self.assertTrue(candidate.parent.name.startswith(".studio-rehearse-"))
            self.assertFalse(candidate.is_relative_to(self.studio))
            self.assertEqual(org_store.settings(db)["enabled"], 0)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("UPDATE org_control SET enabled=1")
            return board(db, now)

        with patch.object(staging, "gettempdir", return_value=str(self.root)), \
                patch.object(staging, "_publish", side_effect=AssertionError("No output")), \
                patch.object(org_coordination, "board", side_effect=inspect) as check:
            report = self.aggregate_cli("--rehearse", 0)
            check.assert_called_once()
        self.assertEqual(report["blockers"], {})
        self.assertEqual(report["counts"]["org_members"], 42)
        self.assertEqual(report["counts"]["candidate_published"], 0)
        self.assertEqual(report["counts"]["integrated_board_checked"], 1)
        self.assertEqual(report["counts"]["organization_enabled"], 0)
        self.assertEqual(fingerprint(self.root), before)
        self.assertEqual(list(self.root.iterdir()), [self.studio])

    def test_rehearsal_keeps_exact_waiting_rows_and_holds_but_output_refuses_both(self):
        self.populate()
        self.waiting_queues()
        saved = {"inbox.private_triage": run_sql(self.private, "SELECT * FROM private_triage ORDER BY id"),
                 "main.persona_messages": run_sql(self.main, "SELECT * FROM persona_messages ORDER BY id")}
        before = fingerprint(self.root)
        board = org_coordination.board

        def inspect(db, now):
            for relation, expected in saved.items():
                actual = db.execute(f"SELECT * FROM {relation} ORDER BY id")
                self.assertEqual([tuple(row) for row in actual], expected)
            result = board(db, now)
            self.assertEqual(result["signals"]["holds"]["runs"], 1)
            return result

        with patch.object(staging, "gettempdir", return_value=str(self.root)), \
                patch.object(staging, "_publish", side_effect=AssertionError("No output")), \
                patch.object(org_coordination, "board", side_effect=inspect):
            report = self.aggregate_cli("--rehearse", 1)
            self.assertEqual(report, staging.rehearse(self.studio, self.team))
        self.assertEqual(report["blockers"], {"private_reports_queued_unclaimed": 5, "persona_messages": 2})
        for key, value in (("org_members",42), ("org_work",2), ("org_projects",1), ("org_receipts",1),
                           ("org_questions",1), ("private_hold_origins",1), ("runs",1),
                           ("private_reports_queued_unclaimed",5), ("persona_messages_waiting",2)):
            self.assertEqual(report["counts"][key], value)
        self.assertEqual(fingerprint(self.root), before)
        self.assertEqual(list(self.root.iterdir()), [self.studio])
        with self.assertRaisesRegex(ValueError, "persona_messages"):
            self.stage()
        run_sql(self.main, "UPDATE persona_messages SET status='declined'")
        with self.assertRaisesRegex(ValueError, "private_triage"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_rehearsal_missing_optional_table_and_unknown_schema(self):
        run_sql(self.main, "DROP TABLE persona_messages")
        self.assertEqual(self.aggregate_cli("--rehearse", 0)["counts"]["persona_messages_waiting"], 0)
        run_sql(self.main, 'CREATE TABLE "owner-only-example"(id INTEGER PRIMARY KEY)')
        output, errors = StringIO(), StringIO()
        args = ["stage_organization.py", "--rehearse", "--studio", str(self.studio), "--organization", str(self.team)]
        with patch("sys.argv", args), redirect_stderr(errors), redirect_stdout(output), self.assertRaises(SystemExit) as stop:
            staging.main()
        self.assertEqual(stop.exception.code, 2)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("Unrecognized or incomplete studio.sqlite schema", errors.getvalue())
        self.assertNotIn("owner-only-example", errors.getvalue())
        self.assertNotIn(str(self.root), errors.getvalue())
        self.assertEqual(list(self.root.iterdir()), [self.studio])

    def test_rehearsal_refuses_claims_stale_leases_other_work_and_mismatched_holds(self):
        self.waiting_queues()
        with patch.object(staging, "gettempdir", return_value=str(self.root)):
            for path, sql in (
                (self.private, "UPDATE private_triage SET status='reviewing',nonce='busy',lease_until=9999999999"),
                (self.private, "UPDATE private_triage SET status='reviewing'"),
                (self.private, "UPDATE private_triage SET nonce='stale'"),
                (self.private, "UPDATE private_triage SET lease_until=1"),
                (self.private, "UPDATE private_triage SET origin='absent'"),
                (self.main, "UPDATE persona_messages SET lease='busy' WHERE status='pending'"),
                (self.main, "UPDATE persona_messages SET lease='busy' WHERE status='deferred'"),
                (self.main, "UPDATE persona_messages SET status='processing'"),
                (self.main, "UPDATE runs SET status='queued'"),
                (self.org, "UPDATE org_control SET enabled=1"),
                (self.org, "INSERT INTO org_questions(member_id,at,question,status) VALUES('protocol',1,'?','pending')"),
            ):
                with self.subTest(sql=sql):
                    original = path.read_bytes()
                    run_sql(path, sql)
                    with self.assertRaises(ValueError):
                        staging.rehearse(self.studio, self.team)
                    self.assertEqual(list(self.root.iterdir()), [self.studio])
                    path.write_bytes(original)

    def test_rehearsal_requires_closed_backups_and_cleans_up_interruptions_and_drift(self):
        self.waiting_queues()
        self.enterContext(patch.object(staging, "gettempdir", return_value=str(self.root)))
        with closing(sqlite3.connect(self.main)) as writer:
            writer.execute("SELECT count(*) FROM runs").fetchone()
            with self.assertRaisesRegex(ValueError, "sidecars"):
                staging.rehearse(self.studio, self.team)
        before = fingerprint(self.studio)
        with patch.object(org_coordination, "board", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            staging.rehearse(self.studio, self.team)
        merge = staging._merge

        def lost_hold(target, source):
            counts = merge(target, source)
            run_sql(target.with_name(staging.PRIVATE), "UPDATE private_triage SET origin=NULL")
            return counts

        with patch.object(staging, "_merge", side_effect=lost_hold), self.assertRaisesRegex(ValueError, "private_triage"):
            staging.rehearse(self.studio, self.team)
        empty = {"items": [], "counts": {}, "signals": {"holds": {"runs": 0, "outreach": 0}}}
        with patch.object(org_coordination, "board", return_value=empty), self.assertRaisesRegex(ValueError, "holds"):
            staging.rehearse(self.studio, self.team)
        self.assertEqual(list(self.root.iterdir()), [self.studio])
        self.assertEqual(fingerprint(self.studio), before)
        with patch.object(staging, "gettempdir", return_value=str(self.studio)), self.assertRaises(ValueError):
            staging.rehearse(self.studio, self.team)

    def test_rehearsal_rejects_preflight_or_output_flags(self):
        for other in (["--output", str(self.dest)], ["--preflight"]):
            args = ["stage_organization.py", "--rehearse", "--studio", str(self.studio),
                    "--organization", str(self.team), *other]
            with patch("sys.argv", args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as stop:
                staging.main()
            self.assertEqual(stop.exception.code, 2)
            self.assertFalse(self.dest.exists())
