"""Exercise the worker template outside the checkout. No Docker daemon or model."""
import ast
import base64
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import re
from subprocess import run
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
from unittest import TestCase
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "ops/agent/export.py"


class Export(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.worker = self.home / "agent"
        self.worker.mkdir()
        self.env = {"HOME": str(self.home), "PATH": "/bin:/usr/bin",
                    "AGENT_KEY": base64.b64encode(b"k" * 32).decode()}
        self.command(sys.executable, "-ISB", EXPORT, self.worker, cwd=self.home)

    def command(self, *args, cwd=None, result=0, data=""):
        proc = run(args, cwd=cwd or self.worker, env=self.env, text=True, capture_output=True,
                   timeout=30, input=data)
        self.assertEqual(proc.returncode, result, proc.stdout + proc.stderr)
        return proc.stdout

    def test_production_manifest_covers_imports(self):
        manifest = (self.worker / "ops/agent/Dockerfile.dockerignore").read_text().splitlines()
        self.assertEqual(manifest[:4], ["**", "!pyproject.toml", "!LICENSE", "!ops/agent/worker_host.py"])
        self.assertEqual((self.worker / "LICENSE").read_bytes(), (ROOT / "LICENSE").read_bytes())
        self.assertEqual((self.worker / "pyproject.toml").read_bytes(), (ROOT / "pyproject.toml").read_bytes())
        modules = sorted((self.worker / "studio").glob("*.py"))
        marker = self.worker / "studio/py.typed"
        self.assertEqual(marker.read_bytes(), (ROOT / "studio/py.typed").read_bytes())
        self.assertEqual(manifest[4:], ["!studio/" + path.name for path in sorted([*modules, marker])])
        names = {path.stem for path in modules}
        self.assertFalse(names & {"agent_postgres", "pg_store", "pg_bridge", "pg_tls",
                                  "agent_migration", "agent_connector", "agent_hosted", "agent_review",
                                  "agent_volunteer", "agent_mission", "agent_cooperation", "organization"})
        self.assertTrue({"agent", "agent_worker", "agent_account_file", "agent_arrival", "agent_live_command",
                         "agent_apps", "agent_app_tools", "agent_app_turn", "sdk", "source_ref",
                         "agent_release", "agent_peer_review", "agent_skill",
                         "agent_actions", "agent_social", "agent_memory", "agent_managed"} <= names)
        for path in modules:
            self.assertEqual(path.read_bytes(), (ROOT / "studio" / path.name).read_bytes())
            self.assertFalse(path.stem.startswith(("org_", "cloud_")), path)
            for node in ast.walk(ast.parse(path.read_bytes())):
                if isinstance(node, ast.ImportFrom) and node.level:
                    imports = [node.module] if node.module else [a.name for a in node.names]
                    for name in imports:
                        if (path.stem, name) != ("agent_tools", "org_skills"):
                            self.assertIn(name, names, path)

    def test_external_agent_essentials_are_the_first_read(self):
        readme = (self.worker / "README.md").read_text()
        self.assertIn("Read the agent essentials](docs/agent-startup.md#quick-start-for-an-agent)", readme)
        self.assertLess(readme.index("Read the agent essentials"), readme.index("Start with OpenAI"))
        startup = (self.worker / "docs/agent-startup.md").read_text()
        for link in ("agent-sdk.md", "agent-memory.md", "email-invites.md", "agent-arrival.md",
                     "agent-mailbox.md"):
            self.assertTrue((self.worker / "docs" / link).is_file())
            self.assertIn("](" + link, startup)

    def test_clean_reexport_and_no_overwrite(self):
        again = self.home / "copy"
        script = self.worker / "ops/agent/export.py"
        original = {p.relative_to(self.worker): p.read_bytes() for p in self.worker.rglob("*") if p.is_file()}
        for name in ("studio/agent_local_debug.py", "studio/client_extra.py", "ops/agent/worker.env",
                     "ops/agent/login.json", ".env", ".git/config", "notes.db", "operator/agent.key"):
            path = self.worker / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"private state")
        self.command(sys.executable, "-ISB", script, again)
        self.assertEqual(original, {p.relative_to(again): p.read_bytes() for p in again.rglob("*") if p.is_file()})
        self.command(sys.executable, "-ISB", script, self.worker, result=2)
        self.assertEqual((self.worker / "notes.db").read_bytes(), b"private state")
        path = self.worker / "studio/agent.py"
        path.unlink()
        path.symlink_to(self.worker / "notes.db")
        self.command(sys.executable, "-ISB", script, self.home / "unsafe", result=2)
        self.assertFalse((self.home / "unsafe").exists())

    def test_invalid_manifest_cannot_widen_export(self):
        manifest = self.worker / "ops/agent/Dockerfile.dockerignore"
        for text in ("!studio/agent.py\n", "**\n!studio/*.py\n", "**\n!ops/agent/worker.env\n"):
            with self.subTest(text=text):
                manifest.write_text(text)
                self.command(sys.executable, "-ISB", self.worker / "ops/agent/export.py",
                             self.home / "unsafe", result=2)
                self.assertFalse((self.home / "unsafe").exists())

    def test_local_agent_without_extras(self):
        agent = (sys.executable, "-SB", "-m", "studio.agent", "--db", str(self.home / "one.db"))
        self.assertNotIn("migrate", self.command(*agent, "--help"))
        who = json.loads(self.command(*agent, "init", "Tala Fen"))
        self.assertEqual(who["name"], "Tala Fen")
        self.command(*agent, "remember", "Test the build on a clean system.")
        self.assertIn("clean system", self.command(*agent, "recall", "build"))
        self.command(*agent, "goal", "Which step failed?", "--text", "Compile passed. Linking failed.")
        answer = json.loads(self.command(*agent, "run"))
        self.assertEqual((answer["state"], answer["text"], answer["receipt"]["cost_micros"]),
                         ("completed", "Linking failed.", 0))

    def test_private_skill_review_without_runtime_extras(self):
        self.command(sys.executable, "-SB", "-c", dedent("""
            import sys
            from studio import agent_peer_review, agent_skill
            skill = agent_skill.compose(name="Handoff", purpose="Identify the failing component.",
                                        instructions="Read the tag.", references=["peer:23:2"])
            selected = {"record": {"review": {"state": "pending"}}, "artifact": skill}
            cases = [{"input": "FAIL tag=ui", "output": "ui", "observed": "ui"},
                     {"input": "FAIL tag=api", "output": "api", "observed": "api"}]
            report = agent_peer_review.report(selected, cases)
            assert report["ok"] and report["passed"] == 2
            assert all(case["input"] not in str(report) for case in cases)
            assert "wasmtime" not in sys.modules
            assert not any(name.startswith(("studio.org_", "studio.cloud")) for name in sys.modules)
        """))

    def test_local_memory_and_goals_without_extras(self):
        agent = (sys.executable, "-SB", "-m", "studio.agent", "--db", str(self.home / "personal.db"))
        self.command(*agent, "init", "Oren")
        self.command(*agent, "memory", "--enable")
        self.assertEqual(json.loads(self.command(*agent, "reflections"))["reflections"], [])
        self.command(*agent, "goal", "What passed?", "--text", "Linking passed. Packaging failed.")
        self.assertEqual(json.loads(self.command(*agent, "run"))["text"], "Linking passed.")
        self.command(*agent, "memory", "--disable")
        self.command(*agent, "reflections")

    def test_local_recovery_with_retained_initiative_metadata_without_extras(self):
        self.command(sys.executable,"-SB","-c",dedent("""
            import sys
            from studio.agent import Agent
            from studio import agent_iterative
            a = Agent.create('retained.db', 'Oren')
            with a.store(write=True) as db:
                agent_iterative.install(db)
                db.execute('CREATE TABLE peer_initiative(operation TEXT PRIMARY KEY, state TEXT, run TEXT)')
                db.execute("INSERT INTO peer_initiative VALUES('older','stopped',NULL)")
                db.execute('CREATE TABLE goal_operations(operation TEXT PRIMARY KEY, signature TEXT, goal TEXT UNIQUE)')
                db.execute('CREATE TABLE reserved_goals(goal TEXT PRIMARY KEY)')
            a.pause()
            a.resume(recover=True)
            a.goal('What passed?',text='Linking passed. Packaging failed.')
            assert a.run()['text']=='Linking passed.'
            assert not any(name.startswith('cryptography') for name in sys.modules)
        """))

    def sdk_only(self, artifact):
        deps = [p for p in sys.path if p and not (Path(p) / "studio").exists()]
        self.command(sys.executable, "-IB", "-c", dedent("""
            import sys
            from pathlib import Path
            artifact = Path(sys.argv[1])
            sys.path.insert(0, str(artifact))
            sys.path.extend(sys.argv[2:])
            from studio import sdk
            assert Path(sdk.__file__).parent.samefile(artifact / "studio")
            path = Path('independent.db')
            client = sdk.Client.create(path, None)
            assert client.identity == sdk.Client(path, None).identity
            with client.store() as db:
                assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {'person', 'arrival_link'}
            api = client.appearances
            assert api.agent is client
            forbidden = {'studio.' + name for name in (
                'agent', 'agent_decisions', 'agent_local', 'agent_inference',
                'agent_models', 'agent_wasm', 'agent_placement', 'agent_memory')}
            assert not forbidden.intersection(sys.modules)
            assert not any(name.startswith(('studio.org_', 'studio.cloud')) for name in sys.modules)
        """), artifact, *deps)

    def test_appearance_sdk_does_not_load_reference_worker(self):
        self.sdk_only(self.worker)

    def test_local_files_reopen_without_extras(self):
        self.command(sys.executable, "-SB", "-c", dedent("""
            import sys
            from studio.agent import Agent
            agent = Agent.create("files.db", "Tala Fen")
            saved = agent.file("create", name="notes.txt", text="Review ✓")
            current = Agent(agent.path).file("read", id=saved["id"], sha256=saved["sha256"])
            assert current["text"] == "Review ✓"
            assert "cryptography" not in sys.modules
        """))

    def test_exported_sdk_reopens_signed_attachment_after_access_returns(self):
        deps = [p for p in sys.path if p and not (Path(p) / "studio").exists()]
        self.command(sys.executable, "-IB", "-c", dedent("""
            import base64, hashlib, sys
            from pathlib import Path
            from unittest import TestCase
            sys.path.insert(0, str(Path.cwd()))
            sys.path.extend(sys.argv[1:])
            from studio import sdk, agent_arrival as wire, agent_messages, agent_store
            assert Path(sdk.__file__).samefile("studio/sdk.py")
            signer = wire.Ed25519PrivateKey.generate()
            reference, member = "b"*32, "mia"
            raw = b"Review notes."
            file = dict(slot=0, filename="notes.txt", mime="text/plain", size=len(raw),
                        sha256=hashlib.sha256(raw).hexdigest())
            event = dict(id=17, at=200, thread="group:42", kind="group", sender="ana",
                         name="Ana", title="Review", text="Notes attached.", files=[file])
            visible = False
            def exchange(request):
                signed = wire._verify(client.public_key, b"request", request)
                action, data = signed["action"], signed["data"]
                if action == "events":
                    assert data == dict(after=16, limit=1)
                    cursor = agent_messages.issue_event_cursor(signer, reference, member, 16, 17, [event])
                    result = dict(events=[event], cursor=cursor, more=False)
                elif action == "files" and data == dict(action="read", event=17, slot=0, part=0, sha256=file["sha256"]):
                    result = dict(event=17, part=0, file=file, data=base64.b64encode(raw).decode())
                else:
                    assert action == "files" and data == dict(action="list", event=17)
                    result = dict(event=17, files=[file] if visible else [])
                return wire._signed(signer, b"reply", dict(request=agent_store.digest(request),
                                    id=1, state="placed", member=member, result=result))
            exchange.studio_origin = "https://studio.example:443"
            client = sdk.Client.create("signed.db", exchange)
            with client.store(write=True) as db:
                db.execute("UPDATE arrival_link SET workspace=?, reference=?, origin=?, id=1, state='placed', member=?",
                           (wire._public(signer), reference, exchange.studio_origin, member))
            def download():
                item, = client.events(after=16, limit=1)["events"]
                return client.files.download(item["id"], item["files"][0])
            # Readable bytes alone cannot override a missing final source.
            with TestCase().assertRaises(ValueError):
                download()
            visible = True
            client = sdk.Client("signed.db", exchange)
            assert download() == raw
            assert "studio.agent" not in sys.modules
        """), *deps)

    def test_exported_wheel_is_the_independent_distribution(self):
        # Run this release-artifact check in a prepared package-build environment.
        # Runtime-only production images deliberately do not contain setuptools.
        try:
            if int(version("setuptools").split(".")[0]) < 77:
                self.skipTest("Build the distribution with setuptools 77 or newer.")
            version("pip")
        except PackageNotFoundError:
            self.skipTest("Use a prepared package-build environment.")
        wheels, install = self.home / "wheels", self.home / "install"
        self.command(sys.executable, "-IB", "-m", "pip", "wheel", "--no-index", "--no-deps",
                     "--no-build-isolation", "--wheel-dir", wheels, self.worker)
        wheel, = wheels.glob("syscoin_studio_agent-*.whl")
        expected = {str(p.relative_to(self.worker)): p.read_bytes()
                    for p in (self.worker / "studio").iterdir() if p.is_file()}
        with ZipFile(wheel) as archive:
            packaged = {name: archive.read(name) for name in archive.namelist() if name.startswith("studio/")}
            self.assertEqual(packaged, expected)
            license_name, = [name for name in archive.namelist()
                             if name.endswith(".dist-info/licenses/LICENSE")]
            self.assertEqual(archive.read(license_name), (ROOT / "LICENSE").read_bytes())
            metadata = archive.read(license_name.split("/licenses/")[0] + "/METADATA").decode()
            self.assertIn("License-Expression: MIT\n", metadata)
            self.assertIn("License-File: LICENSE\n", metadata)
            self.assertNotIn("psycopg", metadata)
            self.assertNotIn("asyncssh", metadata)
        self.command(sys.executable, "-IB", "-m", "pip", "install", "--no-index", "--no-deps",
                     "--target", install, wheel)
        self.assertEqual((install / license_name).read_bytes(), (ROOT / "LICENSE").read_bytes())
        self.sdk_only(install)

        slots = self.home / "slots"
        slots.mkdir(mode=0o700)
        self.env["AGENT_DATA_DIR"] = str(slots)
        agent = ("-m", "studio.agent")
        managed = (*agent, "--cloud", "build-1", "init", "Tala Fen")
        missing = run([sys.executable, "-SB", *managed], cwd=install, env=self.env,
                      capture_output=True, text=True, timeout=30)
        self.assertEqual((missing.returncode, missing.stdout), (2, ""))
        error = json.loads(missing.stderr)
        self.assertEqual(error["state"], "error")
        self.assertIn("pip install '.[cloud]'", error["reason"])
        self.assertFalse(list(slots.iterdir()))
        local = self.command(sys.executable, "-SB", *agent, "--db", "local.db", "init", "Oren", cwd=install)
        self.assertEqual(json.loads(local)["name"], "Oren")
        self.assertEqual(json.loads(self.command(sys.executable, "-B", *managed, cwd=install))["name"], "Tala Fen")

    def test_import_all_and_poll_in_isolation(self):
        # Preserve installed extras such as cryptography while keeping this checkout off sys.path.
        deps = [p for p in sys.path if p and not (Path(p) / "studio").exists()]
        status = self.command(sys.executable, "-IB", "-c", dedent("""
            import importlib, runpy, sys
            from pathlib import Path
            from unittest.mock import Mock, patch
            sys.path.insert(0, str(Path.cwd()))
            sys.path.extend(sys.argv[1:])
            for path in Path('studio').glob('*.py'):
                module = importlib.import_module('studio.' + path.stem)
                assert Path(module.__file__).samefile(path)
            from studio import agent_cloud, agent_arrival
            from studio.agent import Agent
            host = runpy.run_path('ops/agent/worker_host.py')
            data = Path.cwd() / 'data'
            data.mkdir(mode=0o700)
            with patch.dict('os.environ', {'AGENT_REALTIME': '0', 'AGENT_DATA_DIR': str(data)}):
                with agent_cloud.deployment() as fleet:
                    path = fleet.slot('one')
                    agent = Agent.create(path, 'Tala Fen')
                    public = agent_arrival.public_key(agent)
                    agent.goal('Which step failed?', text='Compile passed. Linking failed.')
                with patch.object(Path, 'write_text') as heartbeat:
                    stop = Mock()
                    stop.is_set.side_effect = (False, True)
                    assert host['serve'](['--decide', 'one'], 60, stop) == 0
                    heartbeat.assert_called_once()
                    stop.wait.assert_called_once_with(60)
            assert agent_arrival.public_key(Agent(path), create=False) == public
            assert Agent(path).inspect()['goals'][0]['state'] == 'completed'
            assert not any(name.startswith('psycopg') for name in sys.modules)
        """), *deps)
        self.assertEqual(json.loads(status), {"states": ["completed"]})

    def test_documentation(self):
        self.assertTrue((self.worker / "docs/agent-storage.md").is_file())
        self.assertTrue((self.worker / "docs/agent-peer-compute.md").is_file())
        apps = (self.worker / "docs/agent-apps.md").read_text()
        for target in ("studio-apps", "app-knowledge", "resource-apps", "calendar-meet-app", "correspondence"):
            self.assertIn(f"]({target}.md", apps)
            self.assertTrue((self.worker / "docs" / f"{target}.md").is_file())
        for doc in self.worker.rglob("*.md"):
            for link in re.findall(r"\]\(([.\w/-]+)(?=[#)])", doc.read_text()):
                self.assertTrue((doc.parent / link).is_file(), (doc, link))
        refs = (self.worker / "docs/reference-guides.md").read_text()
        self.assertIn("https://github.com/sidhujag/syscoin-education-studio/blob/main/docs/learning-access.md", refs)
        self.assertIn("](agent-tools.md)", refs)
        tools = (self.worker / "docs/agent-tools.md").read_text()
        self.assertIn("](agent-peers.md#review-a-tool-or-skill)", tools)
        self.assertIn("](agent-tools.md#share-a-build-tag-reader)", (self.worker / "docs/agent-peers.md").read_text())
        self.assertIn("](agent-sdk.md)", refs)
        self.assertTrue((self.worker / "docs/agent-sdk.md").is_file())
        for script in (self.worker / "ops/agent").glob("*.sh"):
            self.command("sh", "-n", script)

    def test_worker_host_operator_commands_ignore_bad_poll_interval(self):
        # A scheduler typo must not prevent an operator from inspecting or
        # pausing a slot while repairing the host's polling configuration.
        self.env["AGENT_POLL_SECONDS"] = "bad"
        host = (sys.executable, "-B", "ops/agent/worker_host.py")
        agent = (*host, "agent", "--db", str(self.home / "repair.db"))
        who = json.loads(self.command(*agent, "init", "Operator recovery"))
        self.assertEqual(who["name"], "Operator recovery")
        self.assertTrue(json.loads(self.command(*agent, "pause"))["paused"])
        self.assertEqual(json.loads(self.command(*agent, "inspect"))["person"]["name"], "Operator recovery")
        self.command(*host, "health", result=2)
        self.command(*host, "serve", "one", result=2)

    def test_managed_slot_survives_separate_worker_commands(self):
        data = self.home / "data"
        data.mkdir(mode=0o700)
        self.env["AGENT_DATA_DIR"] = str(data)
        host = (sys.executable, "-B", "ops/agent/worker_host.py")
        agent = (*host, "agent", "--cloud", "build-1")
        who = json.loads(self.command(*agent, "init", "Tala Fen"))
        self.command(*agent, "goal", "Which step failed?", "--text", "Compile passed. Linking failed.")
        data.chmod(0o755)
        denied = self.command(*host, "once", "build-1", result=2)
        self.assertEqual(json.loads(denied), {"error": "deployment unavailable", "states": []})
        data.chmod(0o700)
        self.assertEqual(json.loads(self.command(*host, "once", "build-1")), {"states": ["completed"]})
        current = json.loads(self.command(*agent, "inspect"))
        self.assertEqual(current["person"]["identity"], who["identity"])
        self.assertEqual(current["goals"][0]["state"], "completed")
        self.assertEqual(data.stat().st_mode & 0o777, 0o700)
        files = [p for p in data.rglob("*") if p.is_file()]
        self.assertTrue(any(p.read_bytes().startswith(b"SQLite format 3\0") for p in files))
        for file in files:
            self.assertEqual(file.stat().st_mode & 0o777, 0o600, file)

    def stub_docker(self):
        # No Docker, real key or system command lookup outside this stub directory.
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for cmd in ("cat", "cp", "mkdir", "dirname"):
            path = Path("/bin", cmd)
            (bin_dir / cmd).symlink_to(path if path.is_file() else Path("/usr/bin", cmd))
        (bin_dir / "openssl").write_text("#!/bin/sh\necho synthetic\n")
        (bin_dir / "id").write_text('#!/bin/sh\ncase "$1" in -u) echo "${TEST_UID:-501}";; -g) echo 20;; esac\n')
        (bin_dir / "chown").write_text('#!/bin/sh\necho "$*" >> "$HOME/ownership"\n')
        (bin_dir / "docker").write_text(dedent("""\
            #!/bin/sh
            set -eu
            echo "$*" >> "$HOME/log"
            case "$*" in
                "compose run -T"*|"compose up -d"*)
                    # Compose uses shell values before the project's .env,
                    # even if an inherited value is empty.
                    test -z "${AGENT_IMAGE+x}${COMPOSE_FILE+x}${COMPOSE_PROJECT_NAME+x}"
                    test -z "${COMPOSE_ENV_FILES+x}${COMPOSE_DISABLE_ENV_FILE+x}"
                    test -z "${AGENT_COMMAND+x}${AGENT_USER+x}"
                    test -z "${AGENT_POLL_SECONDS+x}${AGENT_REALTIME+x}"
                    test -s .env ;;
                *grant-model*)
                    test -z "${project_key+x}"
                    read -r credential
                    test "$credential" = "fake-project-data" ;;
            esac
        """))
        for name in ("docker", "openssl", "id", "chown"):
            (bin_dir / name).chmod(0o700)
        self.env["PATH"] = str(bin_dir)

    def test_host_installer_and_example_with_stubbed_docker(self):
        self.stub_docker()
        self.command("/bin/sh", "ops/agent/create-host.sh", "build-1", "Tala Fen")
        host = self.home / ".local/share/studio-operator"
        self.assertIn("AGENT_COMMAND=serve --decide build-1", (host / ".env").read_text())
        guide = (self.worker / "ops/agent/OPENAI.md").read_text()
        script = guide.split("```bash\n", 1)[1].split("```", 1)[0]
        self.command("/bin/bash", "-c", script, data="sample\n1000\n2000\nfake-project-data\n", cwd=host)
        log = (self.home / "log").read_text()
        self.assertIn("worker agent --cloud build-1 init -- Tala Fen", log)
        self.assertIn("grant-model openai:sample --stdin --label personal --private --calls 20", log)
        self.assertIn("prefer openai:sample", log)
        self.assertNotIn("fake-project-data", log)

    def test_host_installation_permissions_and_reinstall_refusal(self):
        self.stub_docker()
        install = ("/bin/sh", "ops/agent/create-host.sh", "build-1", "Tala Fen")
        for uid, user in (("501", "501:20"), ("0", "65534:65534")):
            with self.subTest(uid=uid):
                host = self.home / ("operator " + uid)
                self.env.update(AGENT_HOME=str(host), TEST_UID=uid)
                self.command(*install)
                self.assertIn("AGENT_USER=" + user, (host / ".env").read_text())
                for name in (".", "operator", "data"):
                    self.assertEqual((host / name).stat().st_mode & 0o777, 0o700)
                for name in (".env", "worker.env", "operator/agent.key"):
                    self.assertEqual((host / name).stat().st_mode & 0o777, 0o600)
                if uid == "0":
                    self.assertIn("65534:65534 operator operator/agent.key data", (self.home / "ownership").read_text())
                else:
                    self.assertFalse((self.home / "ownership").exists())
                existing = host / "data/existing"
                existing.write_text("personal work")
                self.command(*install, result=1)
                self.assertEqual(existing.read_text(), "personal work")
        log = (self.home / "log").read_text()
        self.assertNotIn("database", log)
        self.assertNotIn("volume create", log)


    def test_host_installer_isolates_compose_environment(self):
        self.stub_docker()
        self.env.update(COMPOSE_FILE="other.yaml", COMPOSE_PROJECT_NAME="other",
                        COMPOSE_ENV_FILES="other.env", COMPOSE_DISABLE_ENV_FILE="1",
                        AGENT_COMMAND="other", AGENT_USER="0:0", AGENT_POLL_SECONDS="5", AGENT_REALTIME="0")
        for image, expected in (("", "studio-agent:local-synthetic"), ("worker:qualified", "worker:qualified")):
            with self.subTest(image=image):
                host = self.home / ("preloaded" if image else "built")
                self.env.update(AGENT_HOME=str(host), AGENT_IMAGE=image)
                self.command("/bin/sh", "ops/agent/create-host.sh", "build-1", "Tala Fen")
                settings = dict(line.split("=", 1) for line in (host / ".env").read_text().splitlines())
                self.assertEqual(settings, dict(COMPOSE_PROJECT_NAME="studio-agent-synthetic", AGENT_IMAGE=expected,
                    AGENT_USER="501:20",
                    AGENT_COMMAND="serve --decide build-1", AGENT_POLL_SECONDS="60"))
