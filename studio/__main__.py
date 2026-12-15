"""Run the personal education studio on loopback."""
import argparse
from . import channel_profiles, keypool, operations, research_feed, outreach, runtime, organization, org_runtime, org_standalone, org_voice, org_transcribe
from contextlib import closing
import getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import hmac
import mimetypes
import os
from pathlib import Path
import re
import threading
from urllib.parse import unquote, urlsplit, parse_qs

from . import capabilities, learning, personas, credentials, media, editorial, triage, owner, interjections, attention, community, owner_alerts, manager, manager_admin, local_session
from .swarm import INVESTIGATION, SCROLL_STORY, Swarm, model_provider

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("studio")
RUN_ROUTE = re.compile(r"/(?:api/)?runs/([0-9a-f]{32})/(packet|episode/|story/)")
ORG_ROUTE = re.compile(r"/api/private/organization(?:/(member|events|work|notes|people|projects|replay|room|stage|voice|chats?))?")
ORG_ASSET = re.compile(r"/(?:organization|org-(?:tree|inspector|memory|work|portraits|stories|projects|room|stage|listen|chat|huddle))\.(?:js|css)")


def _contributor_response(handler, *, private=False, data=None):
    from . import contributor_desk
    try:
        if data is None:
            query = parse_qs(urlsplit(handler.path).query, keep_blank_values=True)
            if set(query) != {"contributor"} or len(query["contributor"]) != 1:
                raise ValueError("Choose one contributor.")
            result = contributor_desk.state(handler.app.swarm, query["contributor"][0], private=private)
        else:
            if not private and data.get("action") != "channel":
                return handler.json(403, {"error": "Open Ideas with owner access."})
            result = contributor_desk.update(handler.app.swarm, data, private=private)
    except channel_profiles.Conflict as error:
        return handler.json(409, {"error": str(error)})
    except ValueError as error:
        return handler.json(400, {"error": str(error)[:240]})
    if private and not handler.is_owner():
        token, _ = handler.browser_cookies(local_session.OWNER_SCOPE)
        expiry = handler.app.owner_sessions.expiry(token, handler.local_origin())
        if not expiry:
            return handler.json(403, {"error": "Unlock owner access to continue."})
        result["expires_at"] = expiry
    return handler.json(200, result)


def _organization_response(handler, page="", data=None):
    try:
        if data is None:
            fields = parse_qs(urlsplit(handler.path).query,keep_blank_values=True,max_num_fields=6)
            if any(len(v)!=1 for v in fields.values()):
                raise ValueError("Choose each filter once.")
            query = {k:v[0] for k,v in fields.items()}
            if page=="edition":
                from . import org_editions
                result = org_editions.preview(handler.app.swarm,query)
            else:
                result = organization.read(handler.app.swarm, page, query)
            if page == "room" and getattr(handler.app.swarm,"meet",None):
                result["connector"] = handler.app.swarm.meet.state()
        elif page == "edition":
            from . import org_editions
            result = org_editions.decide(handler.app.swarm,data)
        elif page == "meet":
            result = handler.app.swarm.meet.action(data)
        elif page == "transcribe":
            if set(data) != {"pcm"}:
                raise ValueError("Provide one short question.")
            result = {"text":org_transcribe.transcribe(data["pcm"])}
        elif page == "inbox":
            from . import org_inboxes
            result = org_inboxes.check(handler.app.swarm.db_path, organization._id(data.get("member_id")))
        else:
            result = organization.act(handler.app.swarm,data)
            if data.get("action") != "chat_seen":
                handler.app.org_wake.set()
    except (org_voice.VoiceUnavailable, org_transcribe.TranscriptionUnavailable) as exc:
        return handler.json(503, {"error":str(exc)})
    except organization.Conflict as exc:
        return handler.json(409, {"error":str(exc)})
    except (ValueError,TypeError,KeyError) as exc:
        return handler.json(400, {"error":str(exc)[:220]})
    if not handler.can_access_private("/api/private/organization"):
        return handler.json(403, {"error":"Unlock owner access to continue."})
    if page == "voice":
        return handler.send(200, result, "audio/wav")
    return handler.json(200, result)


class Studio:
    def __init__(self, data, workers, *, organization_only=False):
        self.organization_only = organization_only
        self.data = data.expanduser().absolute() if organization_only else data
        if organization_only:
            self.swarm = org_standalone.workspace(self.data, ROOT / "sources")
            self.workers = 0
        else:
            self._init_studio(workers)
        organization.init(self.swarm.db_path)
        if not organization_only:
            from . import org_meet_console, org_web
            self.swarm.public_search = org_web.lookup
            self.swarm.meet = org_meet_console.Controller(self.swarm)
            self.swarm.org_parallelism = 3
        self.org_wake = threading.Event()
        self.owner_token = owner.token(self.data)
        if organization_only and not re.fullmatch(r"[a-zA-Z0-9_-]{48}",self.owner_token):
            raise ValueError("The Organization workspace owner credential is invalid.")
        owner_scope = org_standalone.OWNER_SCOPE if organization_only else local_session.OWNER_SCOPE
        self.owner_sessions = local_session.BrowserSessions(scope=owner_scope)
        self.stop = threading.Event()
        self.swarm.org_shutdown = self.stop
        self.wake = threading.Event()
        self.dispatch = threading.Event()
        self._install_gate = ROOT / ".install-pending"
        self.accepting = threading.Event()
        if organization_only or not self._install_gate.exists():
            self.accepting.set()
        self.threads = []
        self.started = False

    def _init_studio(self, workers):
        data = self.data
        self._pool_file()
        if model_provider() == "api":
            credentials.load_key(data)
        credentials.load_postmill(data)
        self.swarm = Swarm(data / "studio.sqlite", ROOT / "sources")
        self.workers = min(workers, self.swarm.worker_cap)
        capabilities.init(self.swarm.db_path)
        personas.init(self.swarm.db_path)
        media.init(self.swarm.db_path)
        editorial.init(self.swarm.db_path)
        interjections.init(self.swarm.db_path)
        triage.init(self.swarm.db_path)
        attention.init(self.swarm.db_path)
        manager.init(self.swarm.db_path)
        manager_admin.init(self.swarm.db_path)
        runtime.init(self.swarm.db_path)
        self.manager_token = owner.manager_token(data)
        self.manager_sessions = local_session.ManagerSessions()
        self.sync_docs = os.getenv("STUDIO_SYNC_DOCS") == "1"

    def health(self):
        if self.organization_only:
            return {"ready":self.accepting.is_set(), "organization_only":True}
        state = runtime.readiness(self)
        if not self.accepting.is_set():
            return {**state, "preflight_ready": state["ready"], "ready": False}
        return state

    def start(self, port):
        if self.started:
            return

        def run(target, *args):
            # A staged install must be approved before any loop can claim work.
            # Only the installer writes the revision. Rollback deletes the file.
            while not self.accepting.wait(0.25):
                if self.stop.is_set():
                    return
                try:
                    revision = os.getenv("STUDIO_REVISION")
                    if revision and self._install_gate.read_text() == revision:
                        self.accepting.set()
                except FileNotFoundError:
                    if not self.accepting.is_set():
                        return
            if not self.stop.is_set():
                target(*args)

        def launch(target, *args):
            thread = threading.Thread(target=run, args=(target, *args), daemon=True, name="studio-" + target.__name__.lstrip("_"))
            self.threads.append(thread)
            thread.start()

        index = getattr(self.swarm, "org_index", None)
        if index is not None:
            launch(index.run, self.swarm.db_path, self.stop)
        # The owner can connect the first address after startup. The idle
        # poll checks local state only and makes no provider call while stopped.
        launch(self._inboxes)
        if self.organization_only:
            launch(self._organization)
            self.started = True
            return
        for action in (self._attention, self._community, self._private_reviews, self._board, self._dispatch,
                       self._manage, self._outreach):
            launch(action)
        # A foreground reply can be claimed while every background slot is busy.
        for _ in range(self.swarm.org_parallelism + 1):
            launch(self._organization)
        launch(self._render, port)
        for _ in range(self.workers):
            launch(self._worker)
        if self.sync_docs:
            launch(self._documents)
        if os.getenv("STUDIO_MONITOR") == "1":
            launch(self._periodic, runtime.monitor, 10)
            launch(self._periodic, research_feed.poll, 5)
        self.started = True

    def _inboxes(self):
        from . import org_inboxes
        while not self.stop.is_set():
            try:
                active = org_inboxes.refresh(self.swarm.db_path)
            except Exception as error:
                LOG.warning("Inbox check delayed (%s).",type(error).__name__)
                active = False
            self.stop.wait(2 if active else 20)

    def _organization(self):
        while not self.stop.is_set():
            self.org_wake.clear()
            try:
                org_runtime.process_one(self.swarm)
            except Exception:
                LOG.exception("Organization turn interrupted.")
            self.org_wake.wait(5)

    def _periodic(self, action, interval):
        while not self.stop.is_set():
            try:
                action(self.swarm)
            except Exception:
                LOG.exception("Could not refresh %s.", action.__name__)
            self.stop.wait(interval)

    def _outreach(self):
        while not self.stop.is_set():
            try:
                if outreach.process_one(self.swarm):
                    continue
            except Exception:
                LOG.exception("Outreach work interrupted.")
            self.stop.wait(2)

    def _documents(self):
        from . import documents
        while not self.stop.is_set():
            try:
                documents.refresh(self.swarm)
            except Exception:
                LOG.exception("Could not refresh the documentation cache.")
            self.stop.wait(300)

    def _dispatch(self):
        # Owner work must not sit behind scheduled checks or network I/O.
        while not self.stop.is_set():
            self.dispatch.clear()
            try:
                if manager.process_one(self.swarm):
                    self.wake.set()
                    continue
            except Exception:
                LOG.exception("Commission dispatch interrupted.")
            self.dispatch.wait(2)

    def _board(self):
        while not self.stop.is_set():
            try:
                if editorial.process_one(self.swarm):
                    continue
            except Exception:
                LOG.exception("Editorial board interrupted.")
            self.stop.wait(1)

    def _render(self, port):
        while not self.stop.is_set():
            try:
                from .preview_review import process_pending
                if process_pending(self.swarm):
                    continue
                if media.process_one(self, port):
                    continue
            except Exception:
                LOG.exception("Media worker interrupted.")
            self.stop.wait(20)

    def _worker(self):
        while not self.stop.is_set():
            try:
                if self.swarm.tick():
                    self.wake.set()
                    continue
            except Exception:
                LOG.exception("Worker interrupted; queue lease will recover pending work.")
            self.wake.wait(0.5)
            self.wake.clear()

    def _private_reviews(self):
        while not self.stop.is_set():
            try:
                if keypool.available("daybreak"):
                    item = next((r for r in reversed(triage.list_items(self.swarm.db_path)) if r["status"]=="queued"), None)
                    if item and attention.prepare_security(self.swarm.db_path,item["id"]):
                        triage.review(self.swarm,item["id"])
            except Exception:
                LOG.warning("Private review delayed.")
            self.stop.wait(30)

    def _attention(self):
        while not self.stop.is_set():
            try:
                worked = attention.process_one(self.swarm)
                owner_alerts.notify(self.swarm.db_path,attention.summary(self.swarm.db_path))
                if worked:
                    continue
            except Exception:
                LOG.warning("Owner attention update delayed.")
            self.stop.wait(10)

    def _community(self):
        while not self.stop.is_set():
            try:
                credentials.load_x_mentions(self.data)
                community.poll_due(self.swarm)
            except Exception:
                LOG.warning("Discussion source update delayed.")
            self.stop.wait(60)

    def _pool_file(self):
        profiles=self.data/"openai-profiles.json"
        if profiles.is_file():
            os.environ.setdefault("STUDIO_OPENAI_PROFILES_FILE",str(profiles))

    def _manage(self):
        while not self.stop.is_set():
            try:
                self._pool_file()
                if self.swarm.model_provider == "api":
                    credentials.load_key(self.data)
                credentials.load_postmill(self.data)
                personas.check_due(self.swarm)
                capabilities.sync_audience(self.swarm.db_path,automatic=True)
                if learning.launch_followup(self.swarm):
                    self.wake.set()
            except Exception:
                LOG.exception("Could not start a follow-up campaign.")
            self.stop.wait(30)

    def packet(self, ident):
        if editorial._held(self.swarm.db_path,ident): return None
        with closing(capabilities.connect(self.swarm.db_path)) as db:
            row = db.execute("SELECT id,topic,mode,status,result,model_provider,presentation_format FROM runs WHERE id=?", (ident,)).fetchone()
        if not row or not row["result"] or row["presentation_format"] == INVESTIGATION:
            return None
        decision=editorial.records(self.swarm.db_path,ident).get(ident)
        if decision and decision.get("decision")=="release" and not editorial.can_release(self.swarm.db_path,ident):
            decision={**decision,"decision":"withheld","reason":"Release awaits owner review."}
        return {**dict(row), "result":json.loads(row["result"]), "editorial":decision}


class Handler(BaseHTTPRequestHandler):
    server_version = "SyscoinStudio/1"

    @property
    def app(self):
        return self.server.app

    def send(self, status, body, kind, headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json(self, status, data, headers=()):
        self.send(status, data, "application/json; charset=utf-8", headers)

    def allowed(self, mutating=False):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        incoming = self.headers.get_all("Host", [])
        if len(incoming) != 1 or incoming[0] not in hosts:
            self.json(403, {"error": "Open the local dashboard on localhost."})
            return False
        origin = self.headers.get("Origin")
        if mutating and (origin and origin not in {"http://" + h for h in hosts} or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.json(403, {"error": "Cross-origin changes are disabled."})
            return False
        return True

    def file(self, base, name):
        path = (base / name).resolve()
        if not path.is_relative_to(base.resolve()) or not path.is_file():
            return self.json(404, {"error": "File not found."})
        self.send(200, path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    def do_GET(self):
        if not self.allowed():
            return
        path = unquote(urlsplit(self.path).path)
        if path == "/api/health":
            return self.json(200, self.app.health())
        if not self.app.accepting.is_set():
            return self.json(503, {"error": "Studio is starting. Retry shortly."})
        if self.app.organization_only is True:
            if path in ("/", "/organization/"):
                return self.send(200, org_standalone.page(ROOT / "web"), "text/html; charset=utf-8")
            if not (ORG_ROUTE.fullmatch(path) or ORG_ASSET.fullmatch(path) or path == "/organization/stage/" or
                    path in ("/api/private/owner/session","/attention.js","/syscoin-mark.svg")):
                return self.json(404, {"error":"Unknown organization route."})
        for scope in (local_session.MANAGER_SCOPE, local_session.OWNER_SCOPE):
            if path == scope.path + "/session":
                return self.browser_session_status(scope)
        if path.startswith("/api/private/"):
            if not self.can_access_private(path):
                return self.json(403, {"error":"Open the private inbox with the local owner command."})
            if match := ORG_ROUTE.fullmatch(path):
                return _organization_response(self,match[1] or "")
            if path in ("/api/private/organization/studio", "/api/private/organization/sources",
                        "/api/private/organization/handoff","/api/private/organization/edition"):
                return _organization_response(self,path.rsplit("/",1)[1])
            if path == "/api/private/contributor-desk":
                return _contributor_response(self, private=True)
            if path == "/api/private/manager":
                return self.json(200, manager.state(self.app.swarm.db_path, catalog=self.app.swarm.research_sources()))
            if path == "/api/private/manager/inbox":
                return self.json(200, {"items": attention.peek(self.app.swarm.db_path)})
            if match := re.fullmatch(r"/api/private/manager/requests/(message|commission|admin)/([A-Za-z0-9_.:-]{1,128})", path):
                receipt = manager.request_status(self.app.swarm.db_path, match[1], match[2])
                return self.json(200, receipt) if receipt is not None else self.json(404, {"error":"Unknown manager request."})
            if match := re.fullmatch(r"/api/private/manager/inbox/([1-9][0-9]{0,15})", path):
                item = attention.peek(self.app.swarm.db_path, int(match[1]))
                return self.json(200, item) if item is not None else self.json(404, {"error":"Unknown inbox item."})
            if match := re.fullmatch(r"/api/private/manager/(runs|desks)/([A-Za-z0-9_-]{1,100})", path):
                read_detail = manager.run_details if match[1] == "runs" else manager.desk_details
                detail = read_detail(self.app.swarm.db_path, match[2])
                if detail is None:
                    return self.json(404, {"error": "No matching studio record."})
                return self.json(200, detail)
            if path=="/api/private/attention":
                db_path = self.app.swarm.db_path
                try:
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=5)
                    inbox = attention.inbox_page(db_path, query) if query else {"items": attention.list_items(db_path)}
                except attention.InboxChanged as exc:
                    return self.json(409, {"error": str(exc)})
                except ValueError as exc:
                    return self.json(400, {"error": str(exc)[:200]})
                return self.json(200, {**inbox, "summary": attention.summary(db_path),
                                      "sources": community.state(db_path), "daybreak": keypool.configured("daybreak")})
            if path=="/api/private/voice":
                return self.json(200,attention.get_voice(self.app.swarm.db_path))
            attention_item=re.fullmatch(r"/api/private/attention/([0-9]+)",path)
            if attention_item:
                try: return self.json(200,attention.get_item(self.app.swarm.db_path,int(attention_item[1])))
                except ValueError: return self.json(404,{"error":"Unknown attention item."})
            if path=="/api/private/items":
                return self.json(200,{"items":triage.list_items(self.app.swarm.db_path),"available":keypool.available("daybreak")})
            match=re.fullmatch(r"/api/private/items/([0-9]+)",path)
            if match:
                try: return self.json(200,triage.get_item(self.app.swarm.db_path,match[1]))
                except ValueError: return self.json(404,{"error":"Unknown private observation."})
            return self.json(404,{"error":"Unknown private route."})
        if path == "/organization/stage/":
            return self.file(ROOT / "web","org-stage.html")
        if path == "/organization/":
            return self.file(ROOT / "web","organization.html")
        if ORG_ASSET.fullmatch(path) or re.fullmatch(r"/org-(?:studio|meet|cases|weekly)\.(?:js|css)",path):
            return self.file(ROOT / "web",path[1:])
        if path=="/attention/":
            return self.file(ROOT/"web","attention.html")
        if path == "/contributors/":
            return self.file(ROOT / "web", "contributors.html")
        if path in ("/contributors.css", "/contributors.js"):
            return self.file(ROOT / "web", path[1:])
        if path == "/api/contributor-desk":
            return _contributor_response(self)
        if path == "/columns/":
            return self.file(ROOT / "web", "columns.html")
        if path in ("/columns.css", "/columns.js"):
            return self.file(ROOT / "web", path[1:])
        if path == "/audience/":
            return self.file(ROOT / "web", "audience.html")
        if path in ("/audience.css", "/audience.js"):
            return self.file(ROOT / "web", path[1:])
        if path == "/api/audience":
            from . import audience
            return self.json(200, audience.state(self.app.swarm))
        if path == "/profiles/":
            return self.file(ROOT / "web", "profiles.html")
        if path in ("/profiles.css", "/profiles.js"):
            return self.file(ROOT / "web", path[1:])
        if path == "/api/profiles":
            return self.json(200, channel_profiles.state(self.app.swarm))
        if path == "/outreach/":
            return self.file(ROOT / "web", "outreach.html")
        if path in ("/outreach.css", "/outreach.js", "/media-art.css", "/media-art.js",
                    "/syscoin-mark.svg", "/zksys-mark.svg"):
            return self.file(ROOT / "web", path[1:])
        if path == "/api/outreach":
            query = parse_qs(urlsplit(self.path).query)
            run = query.get("run", [None])[0]
            try:
                return self.json(200, outreach.state(self.app.swarm, run, query.get("set", [None])[0]))
            except ValueError as error:
                return self.json(400, {"error": str(error)[:240]})
        if path == "/manager/":
            return self.file(ROOT / "web", "manager.html")
        if path in ("/manager.js", "/manager.css"):
            return self.file(ROOT / "web", path[1:])
        if path in ("/attention.js","/attention.css"):
            return self.file(ROOT/"web",path[1:])
        if path=="/private-review/":
            return self.file(ROOT/"web","triage.html")
        if path=="/triage.js":
            return self.file(ROOT/"web","triage.js")
        if path == "/api/state":
            picked = parse_qs(urlsplit(self.path).query).get("run", [""])[0]
            state = self.app.swarm.snapshot(run_id=picked) if re.fullmatch(r"[0-9a-f]{32}", picked) else self.app.swarm.snapshot()
            with closing(capabilities.connect(self.app.swarm.db_path)) as db:
                hidden=set(editorial._held_ids(self.app.swarm.db_path,db))
                state["health"] = runtime.overview(self.app, db, hidden)
            state["operations"] = operations.state(self.app.swarm.db_path)
            state["research_feed"] = research_feed.state(self.app.swarm.db_path, catalog=self.app.swarm.research_sources())
            for collection in ("runs","tasks","events"):
                state[collection]=[r for r in state[collection] if r.get("run_id",r["id"]) not in hidden]
            state["attention"] = attention.summary(self.app.swarm.db_path)
            rendered = media.receipts(self.app.swarm.db_path)
            board=editorial.records(self.app.swarm.db_path)
            if picked and picked not in board:
                board.update(editorial.records(self.app.swarm.db_path,picked))
            for run in state["runs"]:
                run["editorial"] = board.get(run["id"])
                if run["editorial"] and run["editorial"].get("decision")=="release" and not editorial.can_release(self.app.swarm.db_path,run["id"]):
                    run["editorial"]={**run["editorial"],"decision":"withheld","reason":"Release awaits owner review."}
                run["outreach_eligible"] = bool(
                    run["mode"] == "openai" and run["result"]
                    and (run["status"] == "answered" or (run["editorial"] or {}).get("decision") == "release")
                    and outreach.eligible(self.app.swarm.db_path, run["id"]))
                run["directions"] = interjections.for_run(self.app.swarm.db_path,run["id"])
                run["media"] = rendered.get(run["id"])
            state["config"] = {"openai_available": state["openai_configured"], "models": state["models"],
                               "model_provider":state["model_provider"], "provider_status":state["provider_status"],
                               "pool":keypool.status(), "workers": self.app.workers, "max_assignments": state["max_research_tasks"]}
            return self.json(200, state)
        if path == "/api/personas":
            return self.json(200, personas.state(self.app.swarm.db_path, self.app.swarm))
        if path == "/api/learning":
            state = capabilities.learning_state(self.app.swarm.db_path)
            provider = self.app.swarm.model_status()
            state.update(openai_available=provider["configured"],model_provider=provider["provider"],provider_status=provider)
            state["postmill_available"] = bool(os.environ.get("POSTMILL_URL") and os.environ.get("POSTMILL_API_KEY"))
            return self.json(200, state)
        if match := re.fullmatch(r"/runs/([0-9a-f]{32})/video.mp4", path):
            video = self.app.data/"renders"/(match[1]+".mp4")
            if not media.available(self.app.swarm.db_path, match[1], video):
                return self.json(404,{"error":"A release video is unavailable."})
            return self.file(self.app.data/"renders", match[1]+".mp4")
        if match := RUN_ROUTE.fullmatch(path):
            packet = self.app.packet(match[1])
            if not packet:
                return self.json(404, {"error": "A reviewed episode is not available for that run."})
            if match[2] == "packet":
                return self.json(200, packet)
            result = packet["result"]
            story = (packet["presentation_format"] == SCROLL_STORY and isinstance(result, dict)
                     and result.get("presentation_format") == SCROLL_STORY)
            if match[2] == "story/" and not story:
                return self.json(404, {"error": "A scroll presentation is unavailable for that run."})
            social = match[2] == "episode/" and parse_qs(urlsplit(self.path).query).get("render") == ["social"]
            return self.file(ROOT / "web", "story-player.html" if story and not social else "reader.html")
        if path.startswith("/episodes/one-hash/"):
            return self.file(ROOT / "episodes/one-hash", path.removeprefix("/episodes/one-hash/") or "index.html")
        if path.startswith("/episodes/one-proof/"):
            asset = path.removeprefix("/episodes/one-proof/") or "index.html"
            if asset in {"index.html", "film.css", "film.js", "plate.js", "first-cut.mp4"}:
                return self.file(ROOT / "episodes/one-proof", asset)
        if path.startswith("/episodes/proof-in-motion/"):
            asset = path.removeprefix("/episodes/proof-in-motion/") or "index.html"
            if asset in {"index.html", "stage.css", "stage.js", "art.js", "screening.mp4"}:
                return self.file(ROOT / "episodes/proof-in-motion", asset)
        if path.startswith("/episodes/syscoin-stack/"):
            asset = path.removeprefix("/episodes/syscoin-stack/") or "index.html"
            if asset in {"index.html", "stage.css", "stage.js", "atlas.js", "screening.mp4"}:
                return self.file(ROOT / "episodes/syscoin-stack", asset)
        if path.startswith("/episodes/syscoin-story/"):
            asset = path.removeprefix("/episodes/syscoin-story/") or "index.html"
            if asset in {"index.html", "story.css", "story.js", "world.js", "sound.js", "score.m4a", "screening.mp4"}:
                return self.file(ROOT / "episodes/syscoin-story", asset)
        if path == "/personas/":
            return self.file(ROOT / "web", "personas.html")
        if path == "/learning/":
            return self.file(ROOT / "web", "learning.html")
        if path == "/":
            return self.file(ROOT / "web", "index.html")
        if path in {"/dashboard.js","/dashboard.css","/learning.js","/learning.css","/reader.js","/reader.css",
                    "/personas.js","/personas.css","/story-player.js","/story-player.css"}:
            return self.file(ROOT / "web", path[1:])
        self.json(404, {"error": "Unknown route."})

    def is_owner(self):
        auth = self.headers.get_all("Authorization", [])
        return len(auth)==1 and hmac.compare_digest(auth[0].encode(),("Bearer "+self.app.owner_token).encode())

    def is_manager_bearer(self):
        if self.app.organization_only is True:
            return False
        auth = self.headers.get_all("Authorization", [])
        return len(auth)==1 and hmac.compare_digest(auth[0].encode(), ("Bearer " + self.app.manager_token).encode())

    def local_origin(self):
        return "http://" + self.headers["Host"]

    def same_local_browser(self):
        origins = self.headers.get_all("Origin", [])
        sites = self.headers.get_all("Sec-Fetch-Site", [])
        if origins:
            return origins == [self.local_origin()] and sites in ([], ["same-origin"])
        return self.command == "GET" and sites == ["same-origin"]

    def browser_cookies(self, scope):
        return (local_session.cookie_value(self.headers, scope.session_cookie),
                local_session.cookie_value(self.headers, scope.pairing_cookie))

    def browser_sessions(self, scope):
        return self.app.owner_sessions if scope is local_session.OWNER_SCOPE else self.app.manager_sessions

    def cookie_scope(self, scope):
        return org_standalone.cookie_scope(self.server.server_port) if self.app.organization_only is True else scope

    def can_access_private(self, path):
        if self.is_owner():
            return True
        manager_path = path == local_session.MANAGER_PATH or path.startswith(local_session.MANAGER_PATH + "/")
        if self.is_manager_bearer():
            return manager_path
        scope = local_session.MANAGER_SCOPE if manager_path else local_session.OWNER_SCOPE
        token, _ = self.browser_cookies(self.cookie_scope(scope))
        return self.same_local_browser() and bool(self.browser_sessions(scope).expiry(token, self.local_origin()))

    def browser_session_payload(self, expiry=None, code=None):
        result = {"authenticated": expiry is not None, "expires_at": expiry,
                  "can_unlock": local_session.can_unlock(), "unlock_code": code}
        if code and self.app.organization_only is True:
            result["approval_command"] = org_standalone.approval_command(code,self.server.server_port,self.app.data)
        return result

    def send_browser_session(self, scope, session):
        token, expiry = session
        return self.json(200, self.browser_session_payload(expiry), (
            local_session.cookie_header(scope.session_cookie, token, local_session.SESSION_TTL, path=scope.cookie_path),
            local_session.cookie_header(scope.pairing_cookie, path=scope.cookie_path),
        ))

    def browser_session_status(self, scope):
        if not self.same_local_browser():
            return self.json(403, {"error":"Use the same local Studio browser origin."})
        sessions = self.browser_sessions(scope)
        scope = self.cookie_scope(scope)
        origin = self.local_origin()
        token, pending = self.browser_cookies(scope)
        expiry = sessions.expiry(token, origin)
        if expiry:
            return self.json(200, self.browser_session_payload(expiry))
        if session := sessions.claim(pending, origin):
            return self.send_browser_session(scope, session)
        try:
            nonce, code, seconds = sessions.pairing(pending, origin)
        except local_session.PairingBusy:
            return self.json(429, {"error":"Local browser pairing is busy. Try again in a few minutes."})
        return self.json(200, self.browser_session_payload(code=code), (
            local_session.cookie_header(scope.pairing_cookie, nonce, seconds, path=scope.cookie_path),
        ))

    def browser_session_action(self, scope, action, data):
        sessions = self.browser_sessions(scope)
        allowed_bearer = self.is_owner() or (scope is local_session.MANAGER_SCOPE and self.is_manager_bearer())
        scope = self.cookie_scope(scope)
        if action == "approve":
            if (self.headers.get_all("Origin", []) or self.headers.get_all("Sec-Fetch-Site", [])) and not self.same_local_browser():
                return self.json(403, {"error":"Use the same local Studio browser origin."})
            if not allowed_bearer:
                return self.json(403, {"error":"Use the local owner launcher to approve pairing."})
            if set(data) != {"code"} or not sessions.approve(data["code"]):
                return self.json(404, {"error":"No matching pending browser pairing."})
            return self.json(200, {"approved":True})
        if not self.same_local_browser():
            return self.json(403, {"error":"Use the same local Studio browser origin."})
        origin = self.local_origin()
        token, pending = self.browser_cookies(scope)
        if action == "session":
            if data or not allowed_bearer:
                return self.json(403, {"error":f"Use the local {scope.label} launcher to exchange its credential."})
            return self.send_browser_session(scope, sessions.issue(origin, token, pending))
        if action == "logout":
            if data:
                return self.json(400, {"error":"Unexpected logout arguments."})
            sessions.revoke(origin, token, pending)
            return self.json(200, self.browser_session_payload(), (
                local_session.cookie_header(scope.session_cookie, path=scope.cookie_path),
                local_session.cookie_header(scope.pairing_cookie, path=scope.cookie_path),
            ))
        if set(data) != {"code"} or not isinstance(data["code"], str):
            return self.json(400, {"error":"Provide the current browser pairing code."})
        try:
            if not sessions.confirm_on_mac(pending, origin, data["code"]):
                return self.json(403, {"error":"Unlock was not approved on this Mac."})
        except ValueError as exc:
            return self.json(409, {"error":str(exc)})
        except local_session.PairingBusy:
            return self.json(429, {"error":"Another local Mac confirmation is already open."})
        except local_session.UnlockUnavailable:
            return self.json(503, {"error":"Mac confirmation is unavailable. Approve this browser's code with the local launcher."})
        if session := sessions.claim(pending, origin):
            return self.send_browser_session(scope, session)
        return self.json(409, {"error":f"This pairing request expired. Refresh the local {scope.label}."})

    def do_POST(self):
        if not self.allowed(mutating=True):
            return
        if not self.app.accepting.is_set():
            return self.json(503, {"error": "Studio is starting. Retry shortly."})
        if self.headers.get_content_type() != "application/json":
            return self.json(415, {"error": "Expected application/json."})
        path = urlsplit(self.path).path
        organization_action = path in ("/api/private/organization","/api/private/organization/transcribe",
                                       "/api/private/organization/inbox")
        if path in ("/api/private/organization/meet","/api/private/organization/edition") and self.app.organization_only is not True:
            organization_action = True
        if self.app.organization_only is True and not organization_action and not re.fullmatch(
                r"/api/private/owner/(session|approve|unlock|logout)",path):
            return self.json(404, {"error":"Unknown organization route."})
        try:
            size = int(self.headers.get("Content-Length", 0))
            max_size = 32_768 if path in ("/api/private/manager/admin", "/api/outreach/update") else 8_192
            if path == "/api/private/organization/transcribe":
                if not self.can_access_private(path):
                    return self.json(403,{"error":"Owner credential required."})
                max_size = 1_280_128
            if path == "/api/private/organization" and self.can_access_private(path):
                # Up to 5,000 selected roster IDs for an explicit chat audience.
                max_size = 550_000
            if not 2 <= size <= max_size:
                return self.json(413, {"error": "Invalid request size."})
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Expected an object.")
            prefix, _, action = path.rpartition("/")
            if action in ("session", "approve", "unlock", "logout"):
                for scope in (local_session.MANAGER_SCOPE, local_session.OWNER_SCOPE):
                    if prefix == scope.path:
                        return self.browser_session_action(scope, action, data)
            db_path = self.app.swarm.db_path
            if path.startswith("/api/private/"):
                if not self.can_access_private(path):
                    return self.json(403,{"error":"Owner credential required."})
                if organization_action:
                    return _organization_response(self,path.removeprefix("/api/private/organization/") if
                                                  path != "/api/private/organization" else "",data=data)
                if path == "/api/private/contributor-desk":
                    return _contributor_response(self, private=True, data=data)
                if path == "/api/private/manager/message":
                    investigate = data.get("investigate", False)
                    if type(investigate) is not bool:
                        raise ValueError("Choose a message or an investigation.")
                    reply = manager.respond(self.app.swarm, data["text"], data["request_id"], investigate=investigate)
                    self.app.dispatch.set()
                    return self.json(200, reply)
                if path == "/api/private/manager/commission":
                    receipt = manager.dispatch(self.app.swarm, desk_id=data["desk_id"], topic=data["topic"],
                        count=data.get("count", 4), mode=data.get("mode", "openai"), request_id=data["request_id"])
                    self.app.dispatch.set()
                    return self.json(200, receipt)
                if path == "/api/private/manager/admin":
                    receipt = manager_admin.execute(self.app.swarm, data["action"], data["arguments"], data["request_id"])
                    self.app.dispatch.set()
                    return self.json(200, receipt)
                if path == "/api/private/attention/action":
                    return self.json(200,attention.act(db_path,data["id"],data["action"],note=data.get("note",""),save_voice=data.get("save_voice") is True))
                if path == "/api/private/attention/add":
                    import uuid
                    ident=attention.enqueue(db_path,event_key="owner:"+uuid.uuid4().hex,title=data["title"],
                        body=data["body"], origin="operator",speaker=data.get("speaker") or "Operator-supplied discussion",
                        refs=[data["ref"]] if data.get("ref") else [],mode="openai")
                    return self.json(201,{"id":ident})
                if path == "/api/private/voice":
                    return self.json(200,attention.set_voice(db_path,data["guide"]))
                if path == "/api/private/followup":
                    child=triage.follow_up(db_path,data["id"],data["question"])
                    attention.mirror_triage(db_path)
                    return self.json(201,{"id":child})
                if path == "/api/private/flag":
                    origin=data.get("origin") or None
                    ident=triage.flag(db_path,data["title"],data["evidence"],origin)
                    if origin:
                        self.app.swarm.quarantine(origin)
                    return self.json(201,{"id":ident})
                if path == "/api/private/review":
                    if not attention.prepare_security(db_path,data["id"]):
                        return self.json(202,{"status":"checking_source_references"})
                    return self.json(200,triage.review(self.app.swarm,data["id"]))
                return self.json(404,{"error":"Unknown private route."})
            if path == "/api/contributor-desk":
                return _contributor_response(self, data=data)
            if path in ("/api/profiles", "/api/contributors"):
                save = channel_profiles.save if path == "/api/profiles" else channel_profiles.save_contributor
                try:
                    return self.json(200, save(self.app.swarm, data))
                except channel_profiles.Conflict as exc:
                    return self.json(409, {"error": str(exc)})
            if path == "/api/outreach":
                try:
                    return self.json(201, outreach.submit(self.app.swarm, data))
                except channel_profiles.Conflict as exc:
                    return self.json(409, {"error": str(exc)})
            if path == "/api/outreach/update":
                return self.json(200, outreach.update(self.app.swarm, data))
            if path == "/api/ask":
                topic = data.get("topic")
                if not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 2000:
                    raise ValueError("Enter a question of up to 2,000 characters.")
                # This route can only read locally collected information. Starting
                # an investigation is a separate, explicitly identified request.
                topic = topic.strip()
                answer = operations.answer(db_path, topic)
                if answer:
                    return self.json(200, {"answer": answer, "source": "operations"})
                answer = research_feed.answer(self.app.swarm, topic)
                return self.json(200, {"answer": answer, "source": "research" if answer else None})
            if path == "/api/runs/stop":
                self.app.swarm.stop_investigation(data["id"])
                return self.json(200, {"stopped": True})
            if path == "/api/runs/steer":
                interjections.add(db_path,data["id"],data["body"])
                return self.json(201,{"saved": True})
            if path == "/api/runs":
                ident = self.app.swarm.create_run(data["topic"], data["count"], data["mode"],
                    presentation_format=data.get("presentation_format"), client_request=data.get("request_id"))
                self.app.wake.set()
                return self.json(201, {"id": ident})
            if path == "/api/personas/check":
                result = personas.check(self.app.swarm, data["id"], data["mode"])
                self.app.wake.set()
                return self.json(200, result)
            if path == "/api/personas/note":
                personas.add_note(db_path, data["id"], data["body"], data.get("mode"),
                                  request_id=data.get("request_id"))
                return self.json(201, {"saved": True})
            if path == "/api/personas/config":
                personas.configure(db_path, data["id"], data)
                return self.json(200, {"saved": True})
            if path == "/api/learning/notes":
                capabilities.add_note(db_path, "operator", data.get("topic"), data["body"], data.get("run_id"))
                return self.json(201, {"saved": True})
            if path == "/api/learning/discover":
                if not isinstance(data["query"], str) or len(data["query"]) > 160:
                    raise ValueError("Enter a short GitHub capability query.")
                return self.json(200, {"results": capabilities.record_scout(db_path, data["query"])})
            if path == "/api/learning/schedule":
                learning.configure(db_path, data["enabled"], data["hours"], data["mode"])
                return self.json(200, {"saved": True})
            if path == "/api/postmill/sync":
                from .postmill import PostmillError
                try:
                    capabilities.sync_audience(db_path)
                except PostmillError as exc:
                    return self.json(502, {"error": str(exc)[:200]})
                return self.json(200, {"saved": True})
            self.json(404, {"error": "Unknown route."})
        except (KeyError, ValueError, TypeError, RuntimeError) as exc:
            self.json(400, {"error": str(exc)[:240]})
        except OSError:
            self.json(503, {"error": "Upstream unavailable. Try again later."})

    def log_message(self, fmt, *args):
        if args and len(args) > 1 and str(args[1]).startswith(("4","5")):
            LOG.warning("Local Studio request returned %s", args[1])


class StudioServer(ThreadingHTTPServer):
    # Several tabs can refresh at once after wake. A larger listen backlog
    # lets those short bursts queue without raising the model worker limit.
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-only",action="store_true",
                        help="Open the separate owner-only organization on port 8766. New teams start stopped.")
    parser.add_argument("--port", type=int)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--ask-key", action="store_true", help="Prompt privately for an OpenAI key for this process.")
    args = parser.parse_args()
    port = args.port if args.port is not None else (org_standalone.PORT if args.organization_only else 8765)
    if args.organization_only:
        if args.ask_key:
            parser.error("The standalone organization uses Codex only. Omit --ask-key.")
        # The standalone runner must use the same provider as its visible plan.
        os.environ["STUDIO_MODEL_PROVIDER"] = "codex"
        try:
            app = Studio(args.data or org_standalone.default_data(), 0, organization_only=True)
        except (ValueError,OSError) as exc:
            parser.error(str(exc))
    else:
        workers = args.workers if args.workers is not None else int(os.getenv("STUDIO_WORKERS", "4"))
        if not 1 <= workers <= 16:
            parser.error("Choose 1–16 workers.")
        if args.ask_key and model_provider() == "api" and not keypool.configured("general"):
            os.environ["OPENAI_API_KEY"] = getpass.getpass("OpenAI API key: ").strip()
        app = Studio(args.data or credentials.default_data(), workers)
    with StudioServer(("127.0.0.1", port), Handler) as server:
        server.app = app
        from . import org_semantic
        app.swarm.org_index = org_semantic.local_index()
        app.start(server.server_port)
        name = "Syscoin Organization · separate workspace" if args.organization_only else "Syscoin Education Studio"
        print(f"{name}  http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            app.stop.set()
            if getattr(app.swarm, "meet", None):
                app.swarm.meet.close()
            app.wake.set()
            app.org_wake.set()


if __name__ == "__main__":
    main()
