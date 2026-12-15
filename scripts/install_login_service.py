"""Install or update the loopback dashboard as a per-user macOS LaunchAgent."""
import argparse
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

LABEL = "io.sidhujag.syscoin-education-studio"
ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("studio", "web", "episodes", "sources", "adapters", "scripts")
INSTALL_GATE = ".install-pending"  # Read by studio.__main__ in this runtime only.


class RecoveryError(RuntimeError):
    """The new runtime may still be in use. Leave its files in place."""


def _atomic_write(path, content):
    pending = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with pending:
            pending.write(content)
        os.replace(pending.name, path)
    finally:
        Path(pending.name).unlink(missing_ok=True)


def _environment(previous, provider, revision):
    # Keep installed tools, model choices and limits. Never import the shell's entire environment.
    env = previous.copy()
    env.setdefault("PATH", os.environ.get("PATH", "/usr/bin:/bin"))
    env.setdefault("PYTHONUNBUFFERED", "1")
    provider = provider or previous.get("STUDIO_MODEL_PROVIDER", "api")
    if provider not in ("api", "codex"):
        raise ValueError("Choose --provider api or --provider codex.")
    env["STUDIO_MODEL_PROVIDER"] = provider
    env["STUDIO_REVISION"] = revision
    for key in ("STUDIO_SYNC_DOCS", "STUDIO_MONITOR"):
        env[key] = os.getenv(key, previous.get(key, "1"))
    limit = os.getenv("STUDIO_PERSONA_LIMIT", previous.get("STUDIO_PERSONA_LIMIT"))
    if limit is not None:
        if not limit.isascii() or not limit.isdigit() or not 2 <= int(limit) <= 256:
            raise ValueError("STUDIO_PERSONA_LIMIT must be a whole number from 2 to 256.")
        env["STUDIO_PERSONA_LIMIT"] = limit
    if provider == "codex":
        binary = previous.get("STUDIO_CODEX_BIN") or shutil.which("codex")
        if not binary or not Path(binary).is_absolute() or not Path(binary).is_file() or not os.access(binary, os.X_OK):
            raise ValueError("The Codex CLI must be installed to use your ChatGPT sign-in.")
        env.update(STUDIO_CODEX_BIN=binary, STUDIO_WORKERS="1", STUDIO_SEMANTIC_RECALL="0")
        for key in ("STUDIO_CODEX_MODEL", "STUDIO_CODEX_ANALYST_MODEL", "STUDIO_CODEX_LEAD_MODEL", "STUDIO_CODEX_WORKER_MODEL"):
            if os.environ.get(key):
                env[key] = os.environ[key]
    elif previous.get("STUDIO_MODEL_PROVIDER") == "codex":
        env.pop("STUDIO_WORKERS", None)
        env["STUDIO_SEMANTIC_RECALL"] = "1"
    else:
        env.setdefault("STUDIO_SEMANTIC_RECALL", "1")
    return env


def _launchctl(*args):
    # launchctl print can include the entire service environment.
    return subprocess.run(["launchctl", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def _registered(service):
    code = _launchctl("print", service)
    if code not in (0, 3, 113):  # ESRCH or launchd's service-not-found result.
        raise RuntimeError("Cannot determine whether Studio is running. Check its LaunchAgent and retry.")
    return code == 0


def _port_free(port):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def _wait_for_release(port):
    # A same-revision reinstall must not accept the retiring listener's health reply.
    for _ in range(20):
        if _port_free(port):
            return
        time.sleep(0.1)
    raise RuntimeError(f"The listener did not release port {port}.")


def _bootstrap(domain, path):
    for attempt in range(3):
        code = _launchctl("bootstrap", domain, str(path))
        if code == 0:
            return
        if code != 5 or attempt == 2:
            raise RuntimeError(f"launchctl bootstrap failed (exit {code}).")
        # launchd can briefly retain the former job's registration after bootout.
        time.sleep(0.4 * (attempt + 1))


@contextmanager
def _idle(data):
    # Hold the same writer lock used by the workers until bootout so a new claim
    # cannot slip between the check and shutdown. No rows are written.
    checks = (
        ("tasks", "status='running' AND (lease_until IS NULL OR lease_until>:now)", "worker assignment"),
        # Earlier builds cleared the deadline on cancellation. Give the receipt at most one lease.
        ("tasks", "status='cancelled' AND cancelled_lease IS NOT NULL AND COALESCE(lease_until,updated_at+240)>:now",
         "cancelled investigation's usage receipt"),
        ("org_turns", "finished_at IS NULL AND sent_at IS NOT NULL AND deadline>:now", "organization usage receipt"),
        ("org_coding", "lease!='' AND deadline>:now", "engineering workspace"),
        ("personas", "lease_until>:now", "desk check-in"),
        ("manager_turns", "status='responding' AND deadline>:now", "manager reply"),
        ("manager_commissions", "status='launching' AND deadline>:now", "commission launch"),
        ("editorial_votes", "status='running' AND deadline>:now", "editorial review"),
        ("media_jobs", "status='rendering' AND updated_at>=:now-1900", "video render"),
        ("research_activity", "lease_until>:now", "development feed refresh"),
        ("community_feeds", "lease_until>:now", "discussion import"),
        ("studio_docs", "lease_until>:now", "documentation refresh"),
        ("operations_poll", "lease_until>:now", "operations check"),
        ("outreach_campaigns", "token IS NOT NULL AND deadline>:now", "outreach assignment"),
        ("outreach_campaigns", "status='cancelled' AND cancelled_token IS NOT NULL AND updated_at+210>:now",
         "cancelled outreach assignment's usage receipt"),
        ("outreach_pending_usage", "deadline>:now", "outreach usage receipt"),
    )
    private_checks = (
        ("owner_attention", "status='processing' AND deadline>:now", "inbox update"),
        ("owner_attention", "code_state='processing' AND code_deadline>:now", "reference check"),
        ("private_triage", "status='reviewing' AND lease_until>:now", "private review"),
    )
    private = data / "studio.triage.sqlite3"
    try:
        with ExitStack() as locks:
            for path, work in ((data / "studio.sqlite", checks), (private, private_checks)):
                if path == private:
                    # Mirror studio.triage's owner-only file rule without creating a missing DB.
                    try:
                        info = path.lstat()
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                        raise RuntimeError("The private triage database must be a local owner-only file.")
                db = locks.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2)))
                db.execute("BEGIN IMMEDIATE")
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                now = time.time()
                for table, condition, job in work:
                    if table not in tables:
                        continue
                    # Older installed schemas predate receipt tracking. Keep their active-work checks.
                    marker = {"tasks": "cancelled_lease", "outreach_campaigns": "cancelled_token"}.get(table)
                    if marker and marker in condition and marker not in {r[1] for r in db.execute(f"PRAGMA table_info({table})")}:
                        continue
                    if db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1", {"now": now}).fetchone():
                        raise RuntimeError(f"Studio is busy. Let the {job} finish, then rerun this installer. "
                                           "The service is unchanged.")
            yield
    except sqlite3.Error as exc:
        raise RuntimeError("Could not check Studio's active work. Check the service data folder and retry. The service is unchanged.") from exc


def _ready(port, revision, *, preflight=False):
    # Use loopback directly, without proxies, redirects, owner credentials or model calls.
    try:
        with closing(HTTPConnection("127.0.0.1", port, timeout=1)) as client:
            client.request("GET", "/api/health" if revision else "/")
            response = client.getresponse()
            if response.status != 200:
                return False
            if not revision:  # Pre-health-endpoint version restored during rollback.
                return response.getheader("Server", "").startswith("SyscoinStudio/")
            state = json.loads(response.read(65536))
            if not isinstance(state, dict) or state.get("revision") != revision:
                return False
            if preflight:
                return state.get("preflight_ready") is True and state.get("ready") is False
            return state.get("ready") is True
    except (HTTPException, OSError, ValueError):
        return False


def _wait_ready(port, revision, *, preflight=False):
    deadline = time.monotonic() + 30
    while not _ready(port, revision, preflight=preflight):
        if time.monotonic() >= deadline:
            name = f"Studio {revision[:12]}" if revision else "Studio"
            raise RuntimeError(f"{name} did not confirm startup on http://127.0.0.1:{port}/.")
        time.sleep(0.25)


def _activate(path, spec, previous, loaded, old_port, data, port, *, before_stop=None):
    if before_stop is not None and not loaded:
        raise RuntimeError("The reviewed update requires the current Studio service to be running.")
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    content = plistlib.dumps(spec)
    stopped = switched = approved = False
    try:
        if loaded:
            with _idle(data):
                if before_stop is not None:
                    before_stop(data, Path(spec["WorkingDirectory"]))
                if _launchctl("bootout", service):
                    raise RuntimeError("Could not stop the previous login service. Its configuration is unchanged.")
                stopped = True
                _wait_for_release(old_port)
        _atomic_write(path, content)
        switched = True
        _bootstrap(domain, path)
        revision = spec["EnvironmentVariables"]["STUDIO_REVISION"]
        gate = Path(spec["WorkingDirectory"]) / INSTALL_GATE
        _wait_ready(port, revision, preflight=True)
        # Positive approval only. Removing a failed staging directory cannot release waiting workers.
        approved = True
        _atomic_write(gate, revision.encode("ascii"))
        _wait_ready(port, revision)
    except (Exception, KeyboardInterrupt) as error:
        if loaded and not stopped:
            raise
        hint = f"Check {spec['StandardErrorPath']}."
        try:
            if switched:
                with ExitStack() as locks:
                    if approved:
                        # The final health response can be lost after a new job was claimed.
                        try:
                            locks.enter_context(_idle(data))
                        except RuntimeError as busy:
                            raise RuntimeError("The verified replacement may be processing work. It remains installed. "
                                               "Rerun the installer after the work finishes.") from busy
                    if previous is None:
                        path.unlink(missing_ok=True)
                    else:
                        _atomic_write(path, previous)
                    if _registered(service):
                        if _launchctl("bootout", service):
                            raise RuntimeError("Could not stop the replacement service.")
                        _wait_for_release(port)
            message = "The previous login settings are unchanged."
            if loaded:
                _bootstrap(domain, path)
                revision = plistlib.loads(previous).get("EnvironmentVariables", {}).get("STUDIO_REVISION")
                _wait_ready(old_port, revision)
                message = f"The previous Studio is running again on http://127.0.0.1:{old_port}/."
        except (OSError, RuntimeError, KeyboardInterrupt) as recovery:
            raise RecoveryError(f"Studio startup failed. {error} Automatic recovery failed. {recovery} "
                                f"Check {path} before retrying. {hint}") from recovery
        raise RuntimeError(f"Studio startup failed. {error} {message} {hint}") from error


def _install(args, support, *, before_stop=None):
    path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    previous = path.read_bytes() if path.exists() else None
    old = plistlib.loads(previous) if previous is not None else {}
    versions = support / "versions"
    working = Path(old.get("WorkingDirectory", "/")).resolve()
    if previous is not None and (old.get("Label") != LABEL or (working != ROOT and not working.is_relative_to(versions.resolve()))):
        raise ValueError("An existing service uses this label in another checkout.")
    loaded = _registered(f"gui/{os.getuid()}/{LABEL}")
    if loaded and previous is None:
        raise RuntimeError("The Studio service is loaded but its LaunchAgent file is missing. Restore it before updating.")

    program = old.get("ProgramArguments", [sys.executable, "-m", "studio"])
    if program[1:3] != ["-m", "studio"]:
        raise ValueError("The installed LaunchAgent does not start Studio.")
    if loaded:
        # The running process can outlive its interpreter after a Python update.
        # Both the replacement and rollback need to launch the installed path.
        python = Path(old.get("Program", program[0]))
        if not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
            raise RuntimeError(f"Restore the installed Python executable at {python} before updating. "
                               "The running service is unchanged.")
    installed = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    installed.add_argument("--port", type=int, default=8765)
    installed.add_argument("--data", type=Path, default=(working if old else support) / ".studio")
    settings, extra = installed.parse_known_args(program[3:])
    data = working / settings.data
    port = settings.port if args.port is None else args.port
    if not 1 <= port <= 65535:
        raise ValueError("Choose a port from 1 to 65535.")
    if (not loaded or port != settings.port) and not _port_free(port):
        raise RuntimeError(f"Studio cannot use port {port}. Free the port or choose another with --port.")

    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    env = _environment(old.get("EnvironmentVariables", {}), args.provider, revision)
    local = ROOT / ".studio"
    local.mkdir(exist_ok=True, mode=0o700)
    if not loaded:
        data.mkdir(exist_ok=True, mode=0o700)
    path.parent.mkdir(parents=True, exist_ok=True)
    versions.mkdir(exist_ok=True)
    # A reinstall of the same commit must leave the previous copy usable for rollback.
    runtime = Path(tempfile.mkdtemp(prefix=revision + "-", dir=versions))
    try:
        (runtime / INSTALL_GATE).touch(mode=0o600, exist_ok=False)
        for folder in FOLDERS:
            shutil.copytree(ROOT / folder, runtime / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if not env.get("FFMPEG_PATH"):
            encoder = support / "bin/ffmpeg"
            if not encoder.exists():
                binaries = (local / "tools/imageio_ffmpeg/binaries").glob("ffmpeg-*")
                source = next((p for p in binaries if p.is_file() and os.access(p, os.X_OK)), None)
                if source:
                    encoder.parent.mkdir(exist_ok=True)
                    shutil.copy2(source, encoder)
            if encoder.is_file() and os.access(encoder, os.X_OK):
                env["FFMPEG_PATH"] = str(encoder)
        spec = {"RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 15,
                "StandardOutPath": str(data / "service.log"), "StandardErrorPath": str(data / "service-errors.log"),
                **old, "Label": LABEL, "WorkingDirectory": str(runtime), "EnvironmentVariables": env,
                "ProgramArguments": [*program[:3], "--port", str(port), "--data", str(data), *extra]}
        _activate(path, spec, previous, loaded, settings.port, data, port,
                  **({"before_stop":before_stop} if before_stop is not None else {}))
    except RecoveryError:
        raise
    except (Exception, KeyboardInterrupt):
        shutil.rmtree(runtime)
        raise
    try:
        (runtime / INSTALL_GATE).unlink(missing_ok=True)
    except OSError:
        # A retained approval for this unique runtime also works on later logins.
        print("Studio is running. Could not remove its completed startup marker.", file=sys.stderr)
    try:
        _atomic_write(local / "service-data-path", (str(data) + "\n").encode())
    except OSError as exc:
        raise RuntimeError(f"Studio is running on port {port}, but this checkout could not record its data folder. "
                           f"Check write access to {local} before using checkout commands.") from exc
    print(f"Installed {LABEL} ({revision[:12]}) on http://127.0.0.1:{port}/")
    if data not in (support / ".studio", local):
        print(f"Preserved the custom data folder at {data}. Checkout commands use their default data folder.", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="Defaults to the installed port or 8765.")
    parser.add_argument("--provider", choices=("api", "codex"), help="Updates preserve the installed provider.")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        parser.error("launchd is macOS-specific. Start the studio with python3 -m studio.")
    import fcntl
    support = Path.home() / "Library/Application Support/Syscoin Education Studio"
    try:
        support.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (support / "install.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.error("Another Studio install is already in progress.")
            _install(args, support)
    except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
