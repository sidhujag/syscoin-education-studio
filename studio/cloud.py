"""Same-origin Studio API. Background work runs only on the authorized daemon."""
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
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
from . import org_capacity, org_chat, org_runtime, org_store, organization, pg_identity, pg_vault
from .pg_store import Pool
from .pg_workspace import Workspace
from .swarm import DEFAULT_MODELS, _load_catalog

LOG = logging.getLogger(__name__)
SESSION = "__Host-studio"
NONCE = "__Host-nonce"
ROOT = Path(__file__).resolve().parents[1]
READS = {"session", "snapshot", "settings", "messages", "engineering", "resources", "briefing", "conversation"}
WRITES = {"nonce", "login", "logout", "save-key", "reveal-key", "control", "message", "assignment",
          "resource", "heartbeat", "compute", "batch", "group-message", "sessions", "voice", "steer", "maintenance"}


@dataclass(frozen=True)
class Config:
    origin: str
    google_id: str
    owner: str = field(repr=False)
    viewers: tuple = field(repr=False)
    encryption: str = field(repr=False)
    model: str
    workers: int = 8
    deployment: str = ""

    @classmethod
    def env(cls):
        env = os.environ
        if env.get("VERCEL_ENV") != "production":
            raise ValueError("Studio requires its production environment.")
        # A blank identifier on both sides must never count as a release match.
        deployment = env.get("VERCEL_DEPLOYMENT_ID", "").strip()
        if not deployment:
            raise ValueError("Enable Vercel system environment variables for this deployment.")
        return cls(env["STUDIO_PORTAL_ORIGIN"],env["CLOUD_GOOGLE_CLIENT_ID"],
                   env["CLOUD_OWNER_EMAIL"],tuple(s.strip() for s in env.get("CLOUD_VIEWERS","").split(",") if s.strip()),
                   env["CLOUD_VAULT_KEY"], env["CLOUD_API_MODEL"], int(env.get("CLOUD_WORKERS","8")),
                   deployment)

    def check(self):
        if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", self.origin):
            raise ValueError("Use the exact HTTPS portal origin without a trailing slash.")
        if type(self.workers) is not int or not 1 <= self.workers <= len(org_capacity.SLOTS):
            raise ValueError("Use one to eight simultaneous turns.")


class Service:
    def __init__(self, config, pool):
        config.check()
        self.config, self.pool = config,pool
        self.identity = pg_identity.Identity(config.google_id,config.owner,config.viewers,pool=pool)
        self.vault = pg_vault.Vault(pool,config.encryption)
        self.swarm = SimpleNamespace(
            db_path=Workspace(pool,ROOT/"sources"), catalog=_load_catalog(ROOT/"sources"),
            model_provider="api", models=dict(DEFAULT_MODELS),
            org_api_request=cloud_provider.Provider(self.vault.read, for_sector=self.vault.for_sector),
            org_api_model=config.model, org_deployment=config.deployment,
            org_parallelism=config.workers, org_shutdown=threading.Event(), org_cloud_engineering=True,
            org_server_capacity=self.server_capacity)
        from . import cloud_snapshot
        self.swarm.org_deployment_source=lambda repo,folder:cloud_snapshot.unpack(self,repo,folder)
        self.swarm.org_route_revision=lambda:self.vault.metadata()["revision"]
        if not org_runtime.api_model(self.swarm):
            raise ValueError("Select an API model.")

    def server_capacity(self):
        from . import cloud_resources
        return cloud_resources.capacity(self)

    def heartbeat(self):
        with self.pool.connection() as pg:
            pg.execute("""INSERT INTO studio_presence VALUES(1,clock_timestamp(),%s,%s,%s)
                ON CONFLICT(id) DO UPDATE SET seen=excluded.seen, model=excluded.model,
                deployment=excluded.deployment, capacity=excluded.capacity""",
                (self.config.model, self.config.deployment, self.config.workers))

    def presence(self):
        with self.pool.connection() as pg:
            row = pg.execute("""SELECT floor(extract(epoch FROM seen))::bigint,
                seen > clock_timestamp()-interval '90 seconds' AND model=%s
                AND deployment=%s AND capacity=%s FROM studio_presence WHERE id=1""",
                (self.config.model, self.config.deployment, self.config.workers)).fetchone()
        return row or (None,False)

    def settings(self):
        from . import org_sessions,cloud_usage,cloud_maintenance
        with org_store.database(self.swarm.db_path) as db:
            ctl = org_store.settings(db)
            running = bool(ctl["enabled"])
            authorized = org_runtime.api_authorized(db, self.swarm)
            now = int(time.time())
            active = org_capacity.active(db, now)
            capacity = org_capacity.status(db, now, self.config.workers)
            sessions = org_sessions.overview(db,now)
            usage = cloud_usage.summary(db,now)
            maintenance=cloud_maintenance.view(self,db,now)
        last_seen, online = self.presence()
        routes = self.vault.routes()
        return dict(key=routes["openai"],routes=routes,capacity=capacity,enabled=running,authorized=authorized,
                    last_seen=last_seen,worker_online=online,sessions=sessions,usage=usage,
                    version=ctl["version"], goal=ctl["goal"], budget=ctl["budget"], active=active,
                    staffing=bool(ctl["staffing"]),maintenance=maintenance,
                    failures=ctl["failures"], model=self.config.model, workers=self.config.workers,
                    provider_issue=next((s for s in cloud_provider.SAFE_ERRORS if ctl["issue"].startswith(s)), ""))

    def owner_action(self, op, data, member):
        if op=="voice":
            from . import cloud_voice
            return response(cloud_voice.route(self,data))
        if op in ("briefing","conversation"):
            from . import cloud_briefing
            if op=="briefing":
                return response(cloud_briefing.read(self.swarm))
            return response(cloud_briefing.conversation(self.swarm,member,organization._cursor(data,"before")))
        if op == "settings":
            return response(self.settings())
        if op == "engineering":
            from . import cloud_engineering
            return response(cloud_engineering.read(self,data))
        if op in ("resources","resource"):
            from . import cloud_resources
            return response(cloud_resources.read(self) if op=="resources" else cloud_resources.edit(self,data))
        if op=="compute":
            from . import cloud_rental
            return response(cloud_rental.change(self,data))
        if op == "messages":
            if not re.fullmatch(r"[a-z0-9_-]{1,100}", member):
                return error(400, "Choose one member.")
            before = organization._cursor(data, "before")
            with org_store.database(self.swarm.db_path) as db:
                now = int(time.time())
                history = org_chat.history(db, now, "dm:" + member, before)
                from . import org_perspective, org_steering
                learning = org_perspective.changes(db, member, now)
                task = org_steering.active(db,now,member)
                steering = org_steering.receipts(db,[m["id"] for m in history["items"] if not m.get("held")])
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
                             "before":history["before"], "reports":reports,
                             **({"task":task} if task else {}),**({"directions":steering} if steering else {}),
                             **({"learning":learning} if learning else {})})
        with self.pool.connection() as pg:
            # Serialize key changes with paid starts across function instances.
            if op in ("control","save-key","reveal-key","assignment","sessions","maintenance"):
                pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
            if op=="maintenance":
                from . import cloud_maintenance
                return response(cloud_maintenance.change(self,pg,data))
            if op == "sessions":
                from . import cloud_sessions
                return response(cloud_sessions.configure(self,data))
            if op == "assignment":
                from . import cloud_engineering
                return response(cloud_engineering.act(self,data))
            if op in ("save-key","reveal-key"):
                slot = data.get("slot","openai")
                if slot not in pg_vault.SLOTS:
                    return error(400, "Choose a team or the default.")
            if op == "reveal-key":
                if data:
                    if (set(data) - {"slot","revision"} or type(data.get("revision")) is not int
                            or data["revision"] < 0):
                        return error(400, "Provide the current key revision.")
                    if self.vault.metadata()["revision"] != data["revision"]:
                        return error(409, "The keys changed. Refresh before revealing a key.")
                return response({"value":self.vault.read(slot)})
            if op == "save-key":
                if set(data)-{"slot"} != {"value","revision"} or type(data["revision"]) is not int:
                    return error(400, "Provide a key or explicitly remove it.")
                value = data["value"]
                if value is not None and (not isinstance(value, str) or not value.startswith("sk-") or len(value)<20):
                    return error(400, "Enter an OpenAI API key.")
                state = self.settings()
                if state["enabled"] or state["active"]:
                    return error(409, "Stop the workers and let in-flight calls finish first.")
                result = self.vault.write(value, data["revision"], slot)
                # Standing spending permissions apply to the prior keys only.
                from . import org_sessions, cloud_maintenance
                with org_store.database(self.swarm.db_path, write=True) as db:
                    cloud_maintenance.revoke_for_key_change(db,int(time.time()))
                    grant = org_sessions.policy(db)
                    if grant and grant["daily"]:
                        org_sessions.configure(db,int(time.time()),dict(revision=grant["revision"],daily=0),
                                               model=self.config.model,key_revision=result["revision"])
                return response(result)
            fields = {"version","request_id"}
            if op in ("message","steer"):
                fields |= {"member_id","body"}
                if op=="steer":
                    fields.add("task_id")
            elif op=="group-message":
                fields |= {"group_id","revision","body"}
            elif op == "control":
                fields.add("action")
                if data.get("action") == "start":
                    fields |= {"budget","goal","model","key_revision","confirm_spend"}
                    if "staffing" in data:
                        fields.add("staffing")
                        if type(data["staffing"]) is not bool:
                            return error(400,"Choose a staffing preference.")
                    if "concurrency" in data:
                        fields.add("concurrency")
                        if (type(data["concurrency"]) is not int
                                or not 1 <= data["concurrency"] <= self.config.workers):
                            return error(400, "Choose a valid number of simultaneous turns.")
                elif data.get("action") != "stop":
                    return error(400, "Choose Start or Stop.")
            else:
                return error(404, "Unknown action.")
            if set(data) != fields:
                return error(400, "Review the fields and try again.")
            if op in ("message","steer"):
                data["action"] = op
            elif op=="group-message":
                data["action"] = "group_message"
            elif data["action"] == "start":
                if not self.presence()[1]:
                    return error(409, "Wait for the Vercel worker to connect before starting.")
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
            info = asdict(user)
            if user.role=="owner":
                from . import cloud_engineering
                info["engineering_enabled"] = cloud_engineering.enabled()
                info["briefing"] = True
                info["voice"] = True
            return response(info)
        if op == "snapshot":
            return response(cloud_view.snapshot(self.swarm))
        if user.role != "owner":
            return error(403, "Owner permission required.")
        if (op in ("save-key","reveal-key","resource") or (op=="compute" and data.get("action")!="disable")
                or (op=="voice" and data.get("action")=="start")
                or (op=="sessions" and data.get("daily")!=0)
                or (op=="maintenance" and data.get("enabled") is not False)
                or (op=="control" and data.get("action")=="start")
                or (op=="assignment" and data.get("action")!="cancel_coding")):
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


def configured_service():
    from psycopg.conninfo import conninfo_to_dict
    config = Config.env()
    url = os.environ["DATABASE_URL"]
    if conninfo_to_dict(url).get("sslmode") not in ("require","verify-ca","verify-full"):
        raise ValueError("Use a TLS Postgres connection.")
    pool = Pool(url)
    try:
        return Service(config,pool)
    except BaseException:
        pool.close()
        raise


def routes(service=None):
    app = FastAPI(docs_url=None,redoc_url=None,openapi_url=None,redirect_slashes=False)
    lock = threading.Lock()

    def get_service():
        nonlocal service
        with lock:
            if service is None:
                service = configured_service()
            return service

    @app.api_route("/api/studio", methods=["GET","POST"])
    async def handle(request: Request):
        header = request.headers
        if header.getlist("x-studio-request") != ["1"]:
            return error(403, "Use the Studio portal.")
        query = request.query_params
        op = query.get("op")
        write = request.method == "POST"
        if op not in (WRITES if write else READS):
            return error(404, "Unknown operation.")
        allowed = ({"op","member","before"} if op in ("messages","conversation") else
                   {"op","job","before"} if op=="engineering" else {"op"})
        if any(k not in allowed or len(query.getlist(k))!=1 for k in query):
            return error(400, "Invalid query.")
        if any(sum(part.strip().split("=",1)[0] == name for line in header.getlist("cookie")
                   for part in line.split(";")) > 1 for name in (NONCE,SESSION)):
            return error(400, "Ambiguous browser session.")
        try:
            current = await run_in_threadpool(get_service)
        except Exception:
            LOG.error("Hosted storage or configuration unavailable.")
            return error(503, "Studio is unavailable. Check the production configuration.")
        if (header.get("host","").lower() != urlsplit(current.config.origin).netloc or
                (write or "origin" in header) and header.getlist("origin") != [current.config.origin]):
            return error(403, "Use the Studio portal.")
        data = {}
        if write:
            if header.get("content-encoding","identity") != "identity":
                return error(415, "Use an uncompressed JSON request.")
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
        elif op == "engineering":
            data = {k:query[k] for k in ("job","before") if k in query}
            if len(data)>1:
                return error(400, "Choose a job or a page.")
        elif op in ("messages","conversation") and "before" in request.query_params:
            cursors = request.query_params.getlist("before")
            data["before"] = cursors[0] if len(cursors) == 1 else ""
        try:
            if op in ("heartbeat","batch"):
                from . import cloud_resources
                auth = header.getlist("authorization")
                if ("cookie" in header or len(auth)!=1 or not auth[0].startswith("Bearer ")):
                    return error(403,"A paired server is required.")
                try:
                    token=auth[0][7:]
                    if op=="batch":
                        from . import cloud_rental
                        if token.startswith("sg_"):
                            return response(await run_in_threadpool(cloud_rental.exchange,current,token,data))
                        return response(await run_in_threadpool(cloud_resources.owned_batch,current,token,data))
                    return response(await run_in_threadpool(cloud_resources.heartbeat,current,data,token))
                except PermissionError:
                    return error(403,"Pair the server again.")
            return await run_in_threadpool(current.handle, op, data, request.cookies.get(SESSION),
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
