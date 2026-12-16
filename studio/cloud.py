"""Single-host remote Studio. This service never mounts the desktop HTTP handler."""
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
import fcntl
import hmac
import json
import logging
import os
import re
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import cloud_identity, cloud_provider, cloud_vault, cloud_view
from . import org_chat, org_runtime, org_store, organization
from .swarm import Swarm

LOG = logging.getLogger(__name__)
SESSION = "__Host-studio"
NONCE = "__Host-nonce"
ROOT = Path(__file__).resolve().parents[1]
READS = {"session", "snapshot", "settings", "messages"}
WRITES = {"nonce", "login", "logout", "save-key", "reveal-key", "control", "message"}


@dataclass(frozen=True)
class Config:
    directory: Path
    origin: str
    google_id: str
    owner: str = field(repr=False)
    viewers: tuple = field(repr=False)
    gateway: str = field(repr=False)
    encryption: str = field(repr=False)
    model: str
    workers: int = 2

    @classmethod
    def env(cls):
        env = os.environ
        data = Path(env["CLOUD_DATA_DIR"])
        if not data.is_absolute() or data == Path("/") or data.is_relative_to(ROOT):
            raise ValueError("Use a dedicated absolute data directory outside the application.")
        if "RAILWAY_ENVIRONMENT_ID" in env:
            mount = env.get("RAILWAY_VOLUME_MOUNT_PATH")
            if not mount or not data.resolve().is_relative_to(Path(mount).resolve()):
                raise ValueError("Mount the persistent volume before starting Studio.")
        return cls(data, env["STUDIO_PORTAL_ORIGIN"], env["CLOUD_GOOGLE_CLIENT_ID"],
                   env["CLOUD_OWNER_EMAIL"], tuple(s.strip() for s in env.get("CLOUD_VIEWERS", "").split(",") if s.strip()),
                   env["STUDIO_GATEWAY_KEY"], env["CLOUD_VAULT_KEY"], env["CLOUD_API_MODEL"],
                   int(env.get("CLOUD_WORKERS", "2")))

    def check(self):
        if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", self.origin):
            raise ValueError("Use the exact HTTPS portal origin without a trailing slash.")
        if (not re.fullmatch(r"[A-Za-z0-9_-]{43,}", self.gateway)
                or self.gateway == self.encryption.rstrip("=")):
            raise ValueError("Use independent random gateway and encryption keys.")
        if not 1 <= self.workers <= 3:
            raise ValueError("Use one to three organization workers.")


class Service:
    def __init__(self, config):
        self.config = config
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.threads = []

    def open(self):
        c = self.config
        c.check()
        # Each deployment has one authoritative database and scheduler. A second
        # process, even during a rolling update, must never run on the same store.
        data = c.directory / "studio"
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        if data.is_symlink() or data.stat().st_mode & 0o077:
            raise ValueError("Use a private Studio directory with mode 0700.")
        self.lease = (data / ".worker.lock").open("a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.identity = cloud_identity.Identity(c.google_id, c.owner, c.viewers,
                                                    bindings_path=data / "identity.sqlite")
            self.vault = cloud_vault.Vault(data / "settings.sqlite", c.encryption)
            self.vault.metadata()
            self.swarm = Swarm(data / "studio.sqlite", ROOT / "sources")
            s = self.swarm
            if s.model_provider != "api":
                raise ValueError("Hosted organization requires the API provider.")
            s.org_api_request = cloud_provider.Provider(self.vault.read)
            s.org_api_model = c.model
            s.org_parallelism = c.workers
            s.org_shutdown = self.stop
            if not org_runtime.api_model(s):
                raise ValueError("Select an API model.")
            organization.init(s.db_path)
        except BaseException:
            self.lease.close()
            raise

    def start(self):
        for i in range(self.config.workers):
            thread = threading.Thread(name=f"studio-cloud-{i}", target=self._work, daemon=True)
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        deadline = time.monotonic() + 20
        for thread in self.threads:
            thread.join(max(0, deadline - time.monotonic()))
        # A slow provider response may outlive graceful shutdown. Keep the lock
        # until the process exits and let the persisted lease settle on restart.
        if not any(thread.is_alive() for thread in self.threads):
            self.lease.close()

    def _work(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                org_runtime.process_one(self.swarm)
            except Exception:
                LOG.error("Organization scheduler interrupted. Rechecking saved state.")
            self.wake.wait(5)

    def settings(self):
        with org_store.database(self.swarm.db_path) as db:
            ctl = org_store.settings(db)
            running = bool(ctl["enabled"])
            authorized = org_runtime.api_authorized(db, self.swarm)
            active = db.execute("SELECT count(*) FROM org_turns WHERE finished_at IS NULL AND deadline>?"
                                " AND status IN ('working','preparing','interrupted')",
                                (int(time.time()),)).fetchone()[0]
        return dict(key=self.vault.metadata(), enabled=running, authorized=authorized,
                    version=ctl["version"], goal=ctl["goal"], budget=ctl["budget"], active=active,
                    failures=ctl["failures"], model=self.config.model, workers=self.config.workers,
                    provider_issue=next((s for s in cloud_provider.SAFE_ERRORS if ctl["issue"].startswith(s)), ""))

    def owner_action(self, op, data, member):
        if op == "messages":
            if not re.fullmatch(r"[a-z0-9_-]{1,100}", member):
                return error(400, "Choose one member.")
            before = organization._cursor(data, "before")
            with org_store.database(self.swarm.db_path) as db:
                now = int(time.time())
                history = org_chat.history(db, now, "dm:" + member, before)
                # A busy conversation must not push the latest reports out of view.
                reports = [dict(row) for row in db.execute("""SELECT id,title,kind,created_at
                    FROM org_events WHERE member_id=?
                    AND kind IN ('progress','blocked','waiting','interruption')
                    ORDER BY id DESC LIMIT 5""", (member,))]
                held = org_chat._held(db, now, [r["id"] for r in reports])
                for report in reports:
                    if report["id"] in held:
                        report["title"] = "Source on hold"
            keys = ("id","member_id","body","created_at","unread","held","kind")
            return response({"member":member, "items":[{k:item[k] for k in keys if k in item}
                                                       for item in history["items"]],
                             "before":history["before"], "reports":reports})
        with self.lock:
            if op == "settings":
                return response(self.settings())
            if op == "reveal-key":
                return response({"value":self.vault.read()})
            if op == "save-key":
                if set(data) != {"value","revision"}:
                    return error(400, "Provide a key or explicitly remove it.")
                value = data["value"]
                if value is not None and (not isinstance(value, str) or not value.startswith("sk-") or len(value)<20):
                    return error(400, "Enter an OpenAI API key.")
                state = self.settings()
                if state["enabled"] or state["active"]:
                    return error(409, "Stop the workers and let in-flight calls finish first.")
                return response(self.vault.write(value, data["revision"]))
            fields = {"version","request_id"}
            if op == "message":
                fields |= {"member_id","body"}
            elif op == "control":
                fields.add("action")
                if data.get("action") == "start":
                    fields |= {"budget","goal","model","key_revision","confirm_spend"}
                elif data.get("action") != "stop":
                    return error(400, "Choose Start or Stop.")
            else:
                return error(404, "Unknown action.")
            if set(data) != fields:
                return error(400, "Review the fields and try again.")
            if op == "message":
                data["action"] = "message"
            elif data["action"] == "start":
                key = self.vault.metadata()
                if not key["configured"]:
                    return error(409, "Save your OpenAI key first.")
                rev = data.pop("key_revision")
                if (data.pop("model") != self.config.model or type(rev) is not int or rev != key["revision"]):
                    return error(409, "Provider settings changed. Review them again.")
                if data.pop("confirm_spend") is not True:
                    return error(400, "Confirm paid API calls before starting.")
                data.update(reserve=0, testnet=False)
            result = organization.act(self.swarm, data)
            self.wake.set()
            return response(result)

    def handle(self, op, data, session, nonce, member):
        auth = self.identity
        if op == "nonce":
            challenge = auth.nonce()
            out = response({"nonce":challenge, "client_id":self.config.google_id})
            cookie(out, NONCE, challenge, cloud_identity.NONCE_SECONDS)
            return out
        if op == "login":
            token, user = auth.login(data.get("credential"), nonce, current=session)
            out = response(asdict(user))
            cookie(out, SESSION, token, cloud_identity.SESSION_SECONDS)
            cookie(out, NONCE, "", 0)
            return out
        if op == "logout":
            auth.logout(session)
            out = response({"ok":True})
            cookie(out, SESSION, "", 0)
            cookie(out, NONCE, "", 0)
            return out
        user = auth.validate(session)
        if not user:
            return error(401, "Sign in to Studio.")
        if op == "session":
            return response(asdict(user))
        if op == "snapshot":
            return response(cloud_view.snapshot(self.swarm))
        if user.role != "owner":
            return error(403, "Owner permission required.")
        if op in ("save-key","reveal-key") or (op=="control" and data.get("action")=="start"):
            if not auth.validate(session, fresh=True):
                return error(428, "Sign in again to confirm this change.")
        return self.owner_action(op, data, member)


def cookie(out, name, value, ttl):
    out.set_cookie(name, value, max_age=ttl, httponly=True, secure=True, samesite="strict", path="/")


def response(obj, status=200):
    return JSONResponse(obj, status_code=status, headers={"Cache-Control":"private, no-store",
                        "X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer"})


def error(status, text):
    return response({"error":text}, status)


def _invalid(_):
    raise ValueError("Invalid JSON value.")


def _unique(values):
    obj = dict(values)
    if len(obj) != len(values):
        raise ValueError("Duplicate field.")
    return obj


def routes(service):
    @asynccontextmanager
    async def lifespan(app):
        service.open()
        try:
            service.start()
            yield
        finally:
            service.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)

    @app.get("/healthz")
    def health():
        healthy = len(service.threads)==service.config.workers and all(t.is_alive() for t in service.threads)
        return response({"ready":healthy}, 200 if healthy else 503)

    @app.api_route("/v1/{op}", methods=["GET","POST"])
    async def handle(op: str, request: Request):
        header = request.headers
        if (header.getlist("x-studio-request") != ["1"] or len(header.getlist("x-studio-gateway")) != 1
                or not hmac.compare_digest(header["x-studio-gateway"].encode(),service.config.gateway.encode())):
            return error(403, "Use the Studio portal.")
        write = request.method == "POST"
        if op not in (WRITES if write else READS):
            return error(404, "Unknown operation.")
        data = {}
        if write:
            if header.getlist("origin") != [service.config.origin]:
                return error(403, "Use the Studio portal.")
            if header.get("content-type","").split(";")[0].strip() != "application/json":
                return error(415, "Use a JSON request.")
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw)+len(chunk)>12288:
                    return error(413, "Request too large.")
                raw.extend(chunk)
            try:
                data = json.loads(raw.decode("utf-8"), parse_constant=_invalid, object_pairs_hook=_unique)
            except (RecursionError,ValueError):
                return error(400, "Invalid request.")
            if not isinstance(data,dict) or any(type(v) not in (str, int, bool, type(None)) for v in data.values()):
                return error(400, "Invalid request.")
        elif op == "messages" and "before" in request.query_params:
            cursors = request.query_params.getlist("before")
            data["before"] = cursors[0] if len(cursors) == 1 else ""
        try:
            return await run_in_threadpool(service.handle, op, data, request.cookies.get(SESSION),
                                           request.cookies.get(NONCE), request.query_params.get("member",""))
        except cloud_identity.Denied:
            return error(403, "This account could not be verified for this workspace.")
        except (org_store.Conflict, cloud_vault.Conflict):
            return error(409, "The workspace changed. Refresh before trying again.")
        except (ValueError, TypeError, KeyError):
            return error(400, "Invalid Studio request. Check the fields and limits.")
        except Exception:
            LOG.error("Studio operation could not finish.")
            return error(503, "Service unavailable. Refresh to verify the saved state.")

    return app


def main():
    import uvicorn
    os.umask(0o077)
    service = Service(Config.env())
    uvicorn.run(routes(service), host="0.0.0.0", port=int(os.getenv("PORT","8080")),
                access_log=False, proxy_headers=False, server_header=False)


if __name__ == "__main__":
    main()
