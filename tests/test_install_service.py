"""Exercise the installer in a disposable home. Never contact launchd or a server."""
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from scripts import install_login_service as install
from studio import __main__ as server
from studio import attention, triage
from studio.swarm import INVESTIGATION, Swarm


REVISION = "a" * 40


class LoginService(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / "checkout"
        for folder in install.FOLDERS:
            (self.root / folder).mkdir(parents=True)
        (self.root / "studio/__main__.py").write_text("new")
        self.support = self.home / "Library/Application Support/Syscoin Education Studio"
        self.path = self.home / "Library/LaunchAgents" / (install.LABEL + ".plist")
        self.marker = self.root / ".studio/service-data-path"
        self.data = self.home / "custom data #1"
        self.versions = self.support / "versions"
        self.previous = self.versions / REVISION
        self.enterContext(patch.object(install, "ROOT", self.root))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(install.sys, "platform", "darwin"))
        self.enterContext(patch.dict(os.environ, {"PATH": "/shell/bin", "UNRELATED": "unrelated"}, clear=True))
        self.enterContext(patch.object(install.subprocess, "check_output", return_value=REVISION + "\n"))
        self.command = self.enterContext(patch.object(install.subprocess, "run"))
        self.command.return_value.returncode = 113
        self.socket = self.enterContext(patch.object(install.socket, "socket"))
        self.http = self.enterContext(patch.object(install, "HTTPConnection"))
        self.response = self.http.return_value.getresponse.return_value
        self.response.status = 200
        self.preflight = json.dumps({"ready": False, "preflight_ready": True, "revision": REVISION}).encode()
        self.ready = json.dumps({"ready": True, "revision": REVISION}).encode()
        self.response.read.side_effect = self.health
        self.sleep = self.enterContext(patch.object(install.time, "sleep"))
        self.stdout = self.enterContext(redirect_stdout(StringIO()))
        self.stderr = self.enterContext(redirect_stderr(StringIO()))

    def health(self, size):
        runtime = Path(plistlib.loads(self.path.read_bytes())["WorkingDirectory"])
        gate = runtime / install.INSTALL_GATE
        return self.preflight if gate.is_file() and not gate.read_bytes() else self.ready

    def existing(self):
        self.data.mkdir()
        self.db = self.data / "studio.sqlite"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE tasks(status TEXT, lease_until REAL)")
        attention.init(self.db)
        self.private = triage._file(self.db)
        self.path.parent.mkdir(parents=True)
        self.previous.mkdir(parents=True)
        self.marker.parent.mkdir()
        self.marker.write_text("old pointer\n")
        (self.previous / "previous.py").write_text("old")
        binary = self.home / "bin/codex"
        binary.parent.mkdir()
        binary.touch(mode=0o700)
        self.python = self.home / "bin/python"
        self.python.touch(mode=0o700)
        spec = {"Label": install.LABEL, "WorkingDirectory": str(self.previous),
                "ProgramArguments": [str(self.python), "-m", "studio", "--port", "9999", "--data", str(self.data)],
                "StandardErrorPath": str(self.home / "custom.log"),
                "EnvironmentVariables": {"STUDIO_MODEL_PROVIDER": "codex", "STUDIO_CODEX_BIN": str(binary),
                    "STUDIO_CODEX_MODEL": "pinned", "PATH": "/installed/bin", "FFMPEG_PATH": "/pinned/ffmpeg",
                    "STUDIO_PERSONA_LIMIT": "42", "STUDIO_MONITOR": "0", "STUDIO_SYNC_DOCS": "0"}}
        self.prior = plistlib.dumps(spec, fmt=plistlib.FMT_BINARY)
        self.path.write_bytes(self.prior)
        self.command.return_value.returncode = 0
        return spec

    def commands(self):
        return [args[0][1] for args, kwargs in self.command.call_args_list]

    def test_first_install_confirms_readiness_and_defaults(self):
        self.command.side_effect = [self.status(113), self.status(0)]
        self.response.read.side_effect = [b'{"ready":false}', self.ready, self.preflight, self.ready]
        install.main([])
        spec = plistlib.loads(self.path.read_bytes())
        env = spec["EnvironmentVariables"]
        self.assertEqual((env["STUDIO_SYNC_DOCS"], env["STUDIO_MONITOR"], env["STUDIO_MODEL_PROVIDER"]), ("1", "1", "api"))
        self.assertNotIn("UNRELATED", env)
        self.assertEqual(env["STUDIO_REVISION"], REVISION)
        self.assertEqual(self.marker.read_text().strip(), str(self.support / ".studio"))
        self.assertEqual(self.commands(), ["print", "bootstrap"])
        self.assertEqual(self.http.call_args, call("127.0.0.1", 8765, timeout=1))
        self.assertEqual(self.http.return_value.request.call_args_list, [call("GET", "/api/health")] * 4)
        self.assertFalse((Path(spec["WorkingDirectory"]) / install.INSTALL_GATE).exists())
        self.assertFalse((self.root / install.INSTALL_GATE).exists())

    def test_warm_update_preserves_deployment_and_blocks_new_claims_until_bootout(self):
        old = self.existing()

        def launchctl(args, **kwargs):
            if args[1] == "bootout":
                self.assert_claims_blocked()
            return self.status(0)

        self.command.side_effect = launchctl
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executemany("INSERT INTO tasks VALUES (?,?)", [("queued", None), ("running", time.time() - 60)])
        install.main([])
        spec = plistlib.loads(self.path.read_bytes())
        for key in ("ProgramArguments", "StandardErrorPath"):
            self.assertEqual(spec[key], old[key])
        env = spec["EnvironmentVariables"]
        self.assertEqual(env, {**old["EnvironmentVariables"], "STUDIO_REVISION": REVISION, "PYTHONUNBUFFERED": "1",
                               "STUDIO_WORKERS": "1", "STUDIO_SEMANTIC_RECALL": "0"})
        self.assertEqual(self.marker.read_text().strip(), str(self.data))
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap"])
        self.assertEqual(self.http.call_args, call("127.0.0.1", 9999, timeout=1))
        self.assertEqual((Path(spec["WorkingDirectory"]) / "studio/__main__.py").read_text(), "new")
        self.assertEqual(list(self.previous.iterdir()), [self.previous / "previous.py"])

    def test_explicit_overrides_and_transient_launchd_registration(self):
        self.existing()
        self.command.side_effect = [self.status(code) for code in (0, 0, 5, 0)]
        with patch.dict(os.environ, {"STUDIO_SYNC_DOCS": "1", "STUDIO_MONITOR": "1"}):
            install.main(["--provider", "api", "--port", "8888"])
        env = plistlib.loads(self.path.read_bytes())["EnvironmentVariables"]
        self.assertEqual((env["STUDIO_SYNC_DOCS"], env["STUDIO_MONITOR"], env["STUDIO_MODEL_PROVIDER"]), ("1", "1", "api"))
        self.assertEqual(env["STUDIO_SEMANTIC_RECALL"], "1")
        self.assertNotIn("STUDIO_WORKERS", env)
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap", "bootstrap"])
        self.assertEqual(self.http.call_args, call("127.0.0.1", 8888, timeout=1))

    @staticmethod
    def status(code):
        return install.subprocess.CompletedProcess([], code)

    def assert_unchanged(self):
        self.assertEqual(self.path.read_bytes(), self.prior)
        self.assertEqual(self.marker.read_text(), "old pointer\n")
        self.assertEqual(list(self.versions.iterdir()), [self.previous])
        self.assertNotIn("Installed", self.stdout.getvalue())

    def assert_claims_blocked(self):
        for path in (self.db, self.private):
            with closing(sqlite3.connect(path, timeout=0)) as db, self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                db.execute("BEGIN IMMEDIATE")

    def test_active_work_stops_update_before_bootout(self):
        self.existing()
        for table, state, clock in [
                ("tasks", "running", "lease_until"), ("personas", "", "lease_until"),
                ("manager_turns", "responding", "deadline"), ("manager_commissions", "launching", "deadline"),
                ("editorial_votes", "running", "deadline"), ("media_jobs", "rendering", "updated_at"),
                ("research_activity", "", "lease_until"),
                ("community_feeds", "", "lease_until"), ("studio_docs", "", "lease_until"),
                ("operations_poll", "", "lease_until"), ("outreach_campaigns", "claimed", "deadline")]:
            with self.subTest(table=table), closing(sqlite3.connect(self.db)) as db:
                label = "token" if table == "outreach_campaigns" else "status"
                db.execute(f"CREATE TABLE IF NOT EXISTS {table}({label} TEXT, {clock} REAL)")
                db.execute(f"INSERT INTO {table} VALUES (?,?)", (state, time.time() + 100))
                db.commit()
                self.command.reset_mock()
                self.stderr.seek(0)
                self.stderr.truncate()
                with self.assertRaises(SystemExit):
                    install.main([])
                self.assertIn("Studio is busy", self.stderr.getvalue())
                self.assertEqual(self.commands(), ["print"])
                self.assert_unchanged()
                db.execute(f"DELETE FROM {table}")
                db.commit()

    def test_failed_bootstrap_restores_and_checks_pre_health_version(self):
        self.existing()
        self.command.side_effect = [self.status(code) for code in (0, 0, 1, 113, 0)]
        self.response.getheader.return_value = "SyscoinStudio/1"
        with self.assertRaises(SystemExit):
            install.main(["--port", "8888"])
        self.assert_unchanged()
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap", "print", "bootstrap"])
        self.http.assert_called_once_with("127.0.0.1", 9999, timeout=1)
        self.http.return_value.request.assert_called_once_with("GET", "/")
        self.assertIn("previous Studio is running again", self.stderr.getvalue())

    def test_cancelled_request_revokes_results_but_waits_for_usage_or_original_expiry(self):
        self.existing()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE tasks")
        swarm = Swarm(self.db, server.ROOT / "sources")
        swarm.model_configured = swarm.model_available = lambda: True
        ident = swarm.create_run("How does Syscoin merge mining work?", 2, "openai", presentation_format=INVESTIGATION)
        task = swarm._claim()
        with closing(sqlite3.connect(self.db)) as db:
            deadline, = db.execute("SELECT lease_until FROM tasks").fetchone()
            swarm.stop_investigation(ident)
            swarm._finish({**task, "lease": "wrong"}, {}, (10, 10), None)
            fields = "status,lease,cancelled_lease,lease_until,input_tokens,output_tokens,result"
            self.assertEqual(db.execute(f"SELECT {fields} FROM tasks").fetchone(),
                             ("cancelled", None, task["lease"], deadline, 0, 0, None))
            with self.assertRaises(SystemExit):
                install.main([])
            self.assertEqual(self.commands(), ["print"])
            self.assertIn("usage receipt", self.stderr.getvalue())
            self.assert_unchanged()
            with patch.object(time, "time", return_value=deadline + 1), install._idle(self.data):
                pass
            for _ in range(2):
                swarm._finish(task, {"late": "discard"}, (42, 9), None)
            self.assertEqual(db.execute(f"SELECT {fields} FROM tasks").fetchall(),
                             [("cancelled", None, None, None, 42, 9, None)])
            self.assertEqual(db.execute("SELECT status FROM runs").fetchone(), ("cancelled",))
            with install._idle(self.data):
                pass

    def test_legacy_cancellation_tokens_and_pending_outreach_receipts_are_bounded(self):
        self.existing()
        now = time.time()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("ALTER TABLE tasks ADD COLUMN cancelled_lease TEXT")
            db.execute("ALTER TABLE tasks ADD COLUMN updated_at REAL")
            db.execute("CREATE TABLE outreach_campaigns(status TEXT, token TEXT, deadline REAL, cancelled_token TEXT, updated_at REAL)")
            db.execute("CREATE TABLE outreach_pending_usage(campaign_id TEXT, token TEXT PRIMARY KEY, deadline REAL)")
            for table, values, limit in [
                    ("tasks", ("cancelled", None, "receipt", now), 240),
                    ("outreach_campaigns", ("cancelled", None, 0, "receipt", now), 210),
                    ("outreach_pending_usage", ("campaign", "receipt", now + 30), 30)]:
                with self.subTest(table=table):
                    db.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in values)})", values)
                    db.commit()
                    with self.assertRaisesRegex(RuntimeError, "usage receipt"), install._idle(self.data):
                        pass
                    with patch.object(time, "time", return_value=now + limit + 1), install._idle(self.data):
                        pass
                    db.execute(f"DELETE FROM {table}")
                    db.commit()
                    with install._idle(self.data):
                        pass

    def test_wrong_revision_restores_previous_launch_agent(self):
        spec = self.existing()
        spec["EnvironmentVariables"]["STUDIO_REVISION"] = "b" * 40
        self.prior = plistlib.dumps(spec)
        self.path.write_bytes(self.prior)
        self.response.read.side_effect = [json.dumps({"ready": flag, "preflight_ready": not flag, "revision": "b"*40}).encode()
                                          for flag in (False, True)]
        with patch.object(install.time, "monotonic", side_effect=[0, 31, 32]), self.assertRaises(SystemExit):
            install.main([])
        self.assert_unchanged()
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap", "print", "bootout", "bootstrap"])
        self.assertIn("previous Studio is running again", self.stderr.getvalue())

    def staged_service(self, revision):
        """Start real Studio threads with local stand-ins and no listening socket."""
        self.existing()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE tasks")
        self.case = triage.flag(self.db, "Local fixture", "This item must survive an unsuccessful handoff.")
        shutil.copytree(server.ROOT / "sources", self.root / "sources", dirs_exist_ok=True)
        self.enterContext(patch.dict(os.environ, {"STUDIO_REVISION": revision, "STUDIO_MONITOR": "1", "STUDIO_SYNC_DOCS": "1"}))
        self.jobs = []
        all_started = threading.Event()

        def job(*args):
            self.jobs.append(threading.current_thread().name)
            if len(self.jobs) == len(self.candidate.threads):
                all_started.set()
            self.candidate.stop.wait(5)

        def review():
            triage._claim(self.db, self.case)
            job()

        def stop():
            self.candidate.stop.set()
            for worker in self.candidate.threads:
                worker.join(1)

        def launchctl(args, **kwargs):
            if args[1] == "bootstrap" and self.path.read_bytes() != self.prior:
                self.staged = Path(plistlib.loads(self.path.read_bytes())["WorkingDirectory"])
                with patch.object(server, "ROOT", self.staged):
                    self.candidate = server.Studio(self.data, 1)
                self.addCleanup(stop)
                def stand_in(name):
                    def target(*args):
                        job(*args)
                    target.__name__ = name
                    return target

                for name in ("_attention", "_community", "_board", "_dispatch", "_manage", "_outreach",
                             "_render", "_worker", "_documents", "_periodic", "_organization", "_inboxes"):
                    setattr(self.candidate, name, stand_in(name))
                self.candidate._private_reviews = review
                self.candidate.start(9999)
            return self.status(0)

        def health(size):
            handler = server.Handler.__new__(server.Handler)
            handler.server = Mock(app=self.candidate)
            handler.allowed = Mock(return_value=True)
            handler.json = lambda status, value: (status, value)
            if (self.staged / install.INSTALL_GATE).read_bytes():
                self.assertTrue(all_started.wait(2))
            else:
                self.assertFalse(self.candidate.accepting.wait(0.3))
                self.assertEqual(self.jobs, [])
                self.assertEqual(triage.get_item(self.db, self.case)["status"], "queued")
                handler.path = "/api/private/items"
                self.assertEqual(handler.do_GET()[0], 503)
                self.assertEqual(handler.do_POST()[0], 503)
            handler.path = "/api/health"
            code, state = handler.do_GET()
            self.assertEqual(code, 200)
            self.assertEqual(state["ready"], self.candidate.accepting.is_set())
            if not state["ready"]:
                self.assertTrue(state["preflight_ready"])
            return json.dumps(state).encode()

        self.command.side_effect = launchctl
        self.response.read.side_effect = health
        self.response.getheader.return_value = "SyscoinStudio/1"

    def test_failed_preflight_never_claims_queued_private_work_even_during_cleanup(self):
        self.staged_service("b" * 40)
        with patch.object(install.time, "monotonic", side_effect=[0, 31, 32]), self.assertRaises(SystemExit):
            install.main(["--provider", "api"])
        self.assert_unchanged()
        self.assertIn("previous Studio is running again", self.stderr.getvalue())
        self.assertFalse(self.staged.exists())
        for worker in self.candidate.threads:
            worker.join(1)
            self.assertFalse(worker.is_alive())
        self.assertFalse(self.candidate.accepting.is_set())
        self.assertEqual(self.jobs, [])
        self.assertEqual(triage.get_item(self.db, self.case)["status"], "queued")

    def test_preflight_releases_the_same_threads_and_leaves_no_gate_for_next_login(self):
        self.staged_service(REVISION)
        install.main(["--provider", "api"])
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap"])
        self.assertEqual(self.response.read.call_count, 2)
        self.assertTrue(self.candidate.health()["ready"])
        # Full Studio owns three member slots and one foreground voice slot.
        self.assertEqual(self.candidate.swarm.org_parallelism, 3)
        self.assertEqual(len(self.jobs), 17)
        self.assertCountEqual(self.jobs, [t.name for t in self.candidate.threads])
        self.assertEqual(self.jobs.count("studio-organization"), 4)
        self.assertIn("studio-inboxes",self.jobs)
        self.assertEqual(triage.get_item(self.db, self.case)["status"], "reviewing")
        self.assertFalse((self.staged / install.INSTALL_GATE).exists())
        with patch.object(server, "ROOT", self.staged):
            self.assertTrue(server.Studio(self.data, 1).accepting.is_set())

    def test_lost_final_reply_cannot_interrupt_a_new_private_review(self):
        self.staged_service(REVISION)
        health = self.response.read.side_effect

        def lost_reply(size):
            response = health(size)
            if json.loads(response)["ready"]:
                raise ConnectionResetError()
            return response

        self.response.read.side_effect = lost_reply
        with patch.object(install.time, "monotonic", side_effect=[0, 1, 32]), self.assertRaises(SystemExit):
            install.main(["--provider", "api"])
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap"])
        self.assertIn("remains installed", self.stderr.getvalue())
        self.assertEqual(plistlib.loads(self.path.read_bytes())["WorkingDirectory"], str(self.staged))
        self.assertEqual((self.staged / install.INSTALL_GATE).read_text(), REVISION)
        self.assertEqual(triage.get_item(self.db, self.case)["status"], "reviewing")
        self.assertEqual(self.marker.read_text(), "old pointer\n")

    def test_lost_final_reply_rolls_back_idle_service_with_claims_blocked(self):
        self.existing()
        self.response.read.side_effect = [self.preflight, ConnectionResetError()]
        self.response.getheader.return_value = "SyscoinStudio/1"

        def launchctl(args, **kwargs):
            if args[1] == "bootout":
                self.assert_claims_blocked()
            return self.status(0)

        self.command.side_effect = launchctl
        with patch.object(install.time, "monotonic", side_effect=[0, 1, 32, 33]), self.assertRaises(SystemExit):
            install.main([])
        self.assert_unchanged()
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap", "print", "bootout", "bootstrap"])
        self.assertIn("previous Studio is running again", self.stderr.getvalue())

    def test_failed_first_start_removes_broken_autostart(self):
        self.command.side_effect = [self.status(code) for code in (113, 0, 0, 0)]
        self.http.side_effect = ConnectionRefusedError
        with patch.object(install.time, "monotonic", side_effect=[0, 31]), self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.commands(), ["print", "bootstrap", "print", "bootout"])
        self.assertFalse(self.path.exists())
        self.assertFalse(self.marker.exists())

    def test_occupied_new_port_keeps_running_agent(self):
        self.existing()
        self.socket.return_value.__enter__.return_value.bind.side_effect = OSError()
        with self.assertRaises(SystemExit):
            install.main(["--port", "8888"])
        self.assertEqual(self.commands(), ["print"])
        self.assert_unchanged()

    def test_health_rejects_bad_json_truthy_values_and_redirects(self):
        self.response.read.side_effect = None
        for invalid in (b"not json", b"[]", json.dumps({"ready": "true", "revision": REVISION}).encode()):
            self.response.read.return_value = invalid
            self.assertFalse(install._ready(1234, REVISION))
        self.response.status = 302
        self.assertFalse(install._ready(1234, REVISION))

    def test_same_revision_waits_for_the_previous_listener_to_release_port(self):
        self.existing()
        bind = self.socket.return_value.__enter__.return_value.bind
        def probe(address):
            self.assert_claims_blocked()
            if bind.call_count == 1:
                raise OSError()
        bind.side_effect = probe
        install.main([])
        self.assertEqual(bind.call_args_list, [call(("127.0.0.1", 9999))] * 2)
        self.sleep.assert_called_once_with(0.1)
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap"])

    def test_missing_state_never_creates_a_replacement_database(self):
        self.existing()
        self.db.unlink()
        with self.assertRaises(SystemExit):
            install.main([])
        self.assertFalse(self.db.exists())
        self.assertIn("Could not check Studio's active work", self.stderr.getvalue())
        self.assertEqual(self.commands(), ["print"])
        self.assert_unchanged()

    def test_failed_stop_does_not_overwrite_a_running_service(self):
        self.existing()
        self.command.side_effect = [self.status(0), self.status(1)]
        with self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.commands(), ["print", "bootout"])
        self.assert_unchanged()

    def test_failure_with_an_unloaded_agent_leaves_it_stopped(self):
        self.existing()
        self.command.side_effect = [self.status(code) for code in (113, 1, 113)]
        with self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.commands(), ["print", "bootstrap", "print"])
        self.assert_unchanged()

    def test_recovery_failure_retains_plist_and_does_not_claim_success(self):
        self.existing()
        self.command.side_effect = [self.status(code) for code in (0, 0, 0, 0, 1)]
        self.response.status = 503
        with patch.object(install.time, "monotonic", side_effect=[0, 31]), self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.path.read_bytes(), self.prior)
        self.assertEqual(self.marker.read_text(), "old pointer\n")
        self.assertEqual(len(list(self.versions.iterdir())), 2)
        self.assertIn("Automatic recovery failed", self.stderr.getvalue())
        self.assertNotIn("running again", self.stderr.getvalue())
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap", "print", "bootout"])

    def test_preserves_existing_tool_and_copies_a_first_install_encoder(self):
        encoder = self.root / ".studio/tools/imageio_ffmpeg/binaries/ffmpeg-local"
        encoder.parent.mkdir(parents=True)
        encoder.write_text("original tool")
        encoder.chmod(0o700)
        self.command.side_effect = [self.status(code) for code in (113, 0, 113, 0)]
        install.main([])
        encoder.write_text("changed tool")
        install.main([])
        installed = Path(plistlib.loads(self.path.read_bytes())["EnvironmentVariables"]["FFMPEG_PATH"])
        self.assertEqual(installed, self.support / "bin/ffmpeg")
        self.assertEqual(installed.read_text(), "original tool")

    def test_concurrent_install_never_touches_launchd(self):
        import fcntl
        self.existing()
        with (self.support / "install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(SystemExit):
                install.main([])
        self.assertIn("already in progress", self.stderr.getvalue())
        self.command.assert_not_called()
        self.assert_unchanged()

    def test_interrupted_startup_verifies_the_restored_agent(self):
        self.existing()
        with patch.object(install, "_ready", side_effect=[KeyboardInterrupt, True]) as ready, self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(ready.call_args_list, [call(9999, REVISION, preflight=True), call(9999, None, preflight=False)])
        self.assertIn("previous Studio is running again", self.stderr.getvalue())
        self.assert_unchanged()

    def test_live_private_review_blocks_upgrade_in_separate_database(self):
        self.existing()
        case = triage.flag(self.db, "Local fixture", "Owner-only fixture body")
        _, nonce = triage._claim(self.db, case)
        self.assertIsNotNone(nonce)
        with self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.commands(), ["print"])
        self.assertIn("private review", self.stderr.getvalue())
        self.assertNotIn("Owner-only fixture", self.stderr.getvalue())
        self.assert_unchanged()

    def test_inbox_and_reference_work_block_upgrade_in_separate_database(self):
        self.existing()
        item = attention.enqueue(self.db, event_key="fixture", title="Local fixture", body="Owner-only fixture body")
        with triage._connection(self.db) as db:
            for field, timer in (("status", "deadline"), ("code_state", "code_deadline")):
                with self.subTest(job=field):
                    db.execute(f"UPDATE owner_attention SET {field}='processing',{timer}=? WHERE id=?", (time.time()+90, item))
                    db.commit()
                    self.command.reset_mock()
                    with self.assertRaises(SystemExit):
                        install.main([])
                    self.assertEqual(self.commands(), ["print"])
                    self.assert_unchanged()
                    db.execute(f"UPDATE owner_attention SET {timer}=0 WHERE id=?", (item,))
                    db.commit()
        self.command.reset_mock()
        install.main([])
        self.assertEqual(self.commands(), ["print", "bootout", "bootstrap"])

    def test_missing_legacy_private_database_is_never_created_by_upgrade_check(self):
        self.existing()
        self.private.unlink()
        with install._idle(self.data):
            self.assertFalse(self.private.exists())

    def test_invalid_private_database_mode_stops_before_bootout(self):
        self.existing()
        self.private.chmod(0o644)
        with self.assertRaises(SystemExit):
            install.main([])
        self.assertEqual(self.commands(), ["print"])
        self.assert_unchanged()

    def test_removed_or_disabled_python_does_not_stop_the_working_service(self):
        self.existing()
        for problem in ("disabled", "missing"):
            with self.subTest(problem=problem):
                if problem == "missing":
                    self.python.unlink()
                else:
                    self.python.chmod(0o600)
                self.command.reset_mock()
                self.stderr.seek(0)
                self.stderr.truncate()
                with self.assertRaises(SystemExit):
                    install.main([])
                self.assertIn("Python", self.stderr.getvalue())
                self.assertEqual(self.commands(), ["print"])
                self.http.assert_not_called()
                self.assert_unchanged()

    def test_handoff_stages_before_bootout_and_updates_marker_only_after_verified_revision(self):
        old = self.existing()
        (self.previous / install.INSTALL_GATE).write_text("")
        sequence = []
        def command(args, **kwargs):
            sequence.append(args[1])
            if args[1] == "bootout":
                self.assertEqual(self.path.read_bytes(), self.prior)
                staged, = (p for p in self.versions.iterdir() if p != self.previous)
                self.assertEqual((staged / "studio/__main__.py").read_text(), "new")
                self.assertEqual((staged / install.INSTALL_GATE).read_bytes(), b"")
                self.assert_claims_blocked()
            if args[1] == "bootstrap":
                active = plistlib.loads(self.path.read_bytes())
                self.assertEqual(active["ProgramArguments"], old["ProgramArguments"])
                self.assertEqual(active["EnvironmentVariables"]["STUDIO_REVISION"], REVISION)
            return self.status(0)
        def response():
            self.assertEqual(self.marker.read_text(), "old pointer\n")
            sequence.append("health")
            return self.response
        self.command.side_effect = command
        self.http.return_value.getresponse.side_effect = response
        self.response.read.side_effect = [self.preflight.replace(REVISION.encode(), b"b"*40), self.preflight, self.ready]
        install.main([])
        self.assertEqual(sequence, ["print", "bootout", "bootstrap", "health", "health", "health"])
        self.assertEqual(self.marker.read_text().strip(), str(self.data))
        self.assertEqual((self.previous / install.INSTALL_GATE).read_bytes(), b"")
        self.assertFalse((Path(plistlib.loads(self.path.read_bytes())["WorkingDirectory"]) / install.INSTALL_GATE).exists())
