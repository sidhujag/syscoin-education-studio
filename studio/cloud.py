"""Same-origin Studio API. Background work runs only on the authorized daemon."""
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
import json
import logging
import os
import re
import threading
import time

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import client_json, cloud_identity, cloud_media, cloud_provider, cloud_vault, cloud_view
from . import org_capacity, org_chat, org_replies, org_routes, org_runtime, org_store, organization
from .pg_store import Pool, controls
from .pg_workspace import Workspace
from .catalog import _load_catalog

LOG = logging.getLogger(__name__)
SESSION = "__Host-studio"
NONCE = "__Host-nonce"
ROOT = Path(__file__).resolve().parents[1]
# Only local projections. Never keep a workspace lock over a provider call
# or fold a mixed read/write operation into session validation.
_PROJECTIONS = {"snapshot","messages","conversation","conversations","inbox","thread_files",
                "worklog","briefing","knowledge","peers","learning","member-inspection","member-standing",
                "settings","engineering"}
READS = {"meet-host","personal-profiles","session", "snapshot", "settings", "messages", "engineering", "resources", "briefing", "conversation", "conversations",
         "channel-list","channel-read",
         "inbox","cleanup","community","learning","member-inspection","member-standing","assembly","peers","knowledge","worklog","thread_files"}
WRITES = {"channel-people","channel-post","channel-preview","set-meet-host","prepare-profiles","storyboard", "nonce", "login", "logout", "save-key", "reveal-key", "control", "message", "reply", "decision", "assignment", "seen", "cleanup",
          "resource", "heartbeat", "compute", "batch", "group", "group-message", "upload", "media", "remove-media", "sessions", "voice", "steer", "maintenance", "browser", "contribute", "learning_action","public",
          "member-preferences", "role-brief", "research-scope","research-preview","assembly","task-link","calculation-check","apps","portrait"}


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
    alias: str = ""
    inference_routes: tuple = ()
    apps_file: str = field(default="", repr=False)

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
                   env["CLOUD_VAULT_KEY"], env.get("CLOUD_API_MODEL", ""), int(env.get("CLOUD_WORKERS","8")),
                   deployment, alias=env.get("STUDIO_PORTAL_ALIAS", ""),
                   inference_routes=org_routes.parse(env.get("CLOUD_INFERENCE_ROUTES","[]")),
                   apps_file=env.get("STUDIO_APPS_FILE",""))

    def check(self):
        for origin in (self.origin, self.alias or self.origin):
            if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin):
                raise ValueError("Use the exact HTTPS portal origin without a trailing slash.")
        if type(self.workers) is not int or not 1 <= self.workers <= len(org_capacity.SLOTS):
            raise ValueError("Use one to eight simultaneous turns.")


class Service:
    def __init__(self, config, pool, *, inference_adapters=None, member_cipher=None):
        config.check()
        self.config, self.pool = config,pool
        self.identity = cloud_identity.Identity(config.google_id,config.owner,config.viewers,pool=pool)
        self.vault = cloud_vault.Vault(pool,config.encryption)
        if inference_adapters is None and config.inference_routes:
            from . import cloud_anthropic, org_primary
            inference_adapters={}
            if driver:=cloud_anthropic.adapter(config.inference_routes,os.environ):
                inference_adapters[cloud_anthropic.PROVIDER]=driver
            if driver:=org_primary.llama(config.inference_routes,os.environ):
                inference_adapters["llama"]=driver
        self.swarm = SimpleNamespace(
            db_path=Workspace(pool,ROOT/"sources"), catalog=_load_catalog(ROOT/"sources"),
            model_provider="api",
            org_community_viewers=lambda:config.viewers,
            org_api_request=cloud_provider.Provider(None, for_sector=self.vault.for_sector),
            org_api_model=config.model, org_deployment=config.deployment,
            org_routes=config.inference_routes, org_inference_adapters=dict(inference_adapters or {}),
            org_parallelism=config.workers, org_shutdown=threading.Event(), org_cloud_engineering=True,
            org_server_capacity=self.server_capacity)
        from . import cloud_services, cloud_snapshot, org_private_records
        namespace=self.swarm.db_path.record_namespace
        inventory,hosted=cloud_vault.record_keys(config.encryption,namespace)
        self.private_records=org_private_records.Records(inventory,namespace=namespace,
            adapters=cloud_services.member_adapters(),
            member_cipher=hosted if member_cipher is None else member_cipher)
        from . import cloud_invitation_reader
        self.calendar_reader=cloud_invitation_reader.configured(self,os.environ)
        if self.calendar_reader:
            self.swarm.org_calendar=self.calendar_reader.member
        self.swarm.org_private_records=self.private_records
        self.swarm.org_setup_status=self.setup_status
        self.swarm.org_deployment_source=lambda repo,folder:cloud_snapshot.unpack(self,repo,folder)
        self.swarm.org_route_revision=lambda:self.vault.metadata()["revision"]
        from . import cloud_people
        self.identity.participant = cloud_people.resolve(self.swarm.db_path)
        from .app_native import registry
        from .org_apps import Hub
        self.apps = Hub(getattr(config, "apps_file", ""), owner=config.owner, native=registry())
        # The worker checks built-in subscriptions and approvals even on a
        # workspace with no separately configured MCP service.
        self.swarm.org_apps = self.apps
        if not org_runtime.api_model(self.swarm):
            # The persisted roster determines whether Studio must run a model.
            # A later environment edit cannot convert an existing hosted team.
            from . import org_founder
            with org_store.database(self.swarm.db_path) as db:
                if config.model != "" or not org_founder.independent(db):
                    raise ValueError("Select an API model.")

    def server_capacity(self):
        from . import cloud_resources
        return cloud_resources.capacity(self)

    def heartbeat(self):
        with self.pool.connection() as pg:
            pg.execute("""INSERT INTO studio_presence_workers(deployment,model,capacity,seen)
                VALUES(%s,%s,%s,clock_timestamp())
                ON CONFLICT(deployment,model,capacity) DO UPDATE SET seen=excluded.seen
                WHERE studio_presence_workers.seen<excluded.seen""",
                (self.config.deployment, self.config.model, self.config.workers))

    def presence(self):
        with self.pool.connection() as pg:
            # Prefer the exact worker even after expiry. A different worker's
            # timestamp is diagnostic only when this one has never reported.
            row = pg.execute("""SELECT floor(extract(epoch FROM seen))::bigint,
                seen > clock_timestamp()-interval '90 seconds',
                deployment=%s AND model=%s AND capacity=%s AS compatible
                FROM (SELECT deployment,model,capacity,seen FROM studio_presence_workers
                      UNION ALL SELECT deployment,model,capacity,seen FROM studio_presence WHERE id=1) workers
                ORDER BY compatible DESC,seen DESC LIMIT 1""",
                (self.config.deployment, self.config.model, self.config.workers)).fetchone()
        return (row[0], bool(row[1] and row[2])) if row else (None,False)

    def calendar_checked(self,ok):
        observed=time.time()
        with self.pool.connection() as pg:
            pg.execute("""INSERT INTO studio_calendar_check VALUES(1,to_timestamp(%s),%s,%s)
                ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,deployment=excluded.deployment,ok=excluded.ok
                WHERE studio_calendar_check.seen<=excluded.seen""",(observed,self.config.deployment,ok))

    def settings(self):
        from . import org_shared_work, org_founder
        from . import org_dispatch,org_sessions,cloud_usage,cloud_maintenance,org_inboxes,cloud_events,cloud_invitation_reader
        with org_store.database(self.swarm.db_path) as db:
            ctl = org_store.settings(db)
            running = bool(ctl["enabled"])
            shared_work = org_shared_work.summary(db,ctl)
            independent = org_founder.independent(db)
            founder_pending = independent and org_founder.pending(db)
            authorized = org_runtime.api_authorized(db, self.swarm)
            now = int(time.time())
            active = org_capacity.active(db, now)
            capacity = org_capacity.status(db, now, self.config.workers)
            wait = org_runtime.unspent_status(db,now)
            held_turns = org_dispatch.held(db,now)
            sessions = org_sessions.overview(db,now)
            notifications=cloud_events.status(db)
            usage = cloud_usage.summary(db,now)
            maintenance=cloud_maintenance.view(self,db,now)
            mail=org_inboxes.health(db,now)
            reader=getattr(self,"calendar_reader",None)
            invitations=reader.status(db,now) if reader else None
            choices=org_routes.settings(db,self.swarm)
            from . import cloud_readings
            readings=cloud_readings.status(db,now,running=authorized)
        with self.pool.connection() as pg:
            media=cloud_media.usage(pg)
            calendar=pg.execute(f"""SELECT floor(extract(epoch FROM seen))::bigint,
                 {cloud_invitation_reader.MEET_STATE_SQL}
                 FROM studio_calendar_check WHERE id=1""",(self.config.deployment,)).fetchone()
            last_seen, online = self.presence()
            routes = self.vault.routes()
        return dict(key=routes["openai"],routes=routes,media=media,capacity=capacity,enabled=running,authorized=authorized,
                    last_seen=last_seen,worker_online=online,sessions=sessions,usage=usage,mail=mail,readings=readings,
                    provider_events=notifications,
                    **({"invitation_check":invitations} if invitations else {}),
                    calendar=dict(seen=calendar[0],state=calendar[1]) if calendar else dict(seen=None,state="unknown"),
                    version=ctl["version"], goal=ctl["goal"], budget=ctl["budget"], active=active, held_turns=held_turns,
                    staffing=bool(ctl["staffing"]),maintenance=maintenance,shared_work=shared_work,
                    independent=independent,founder_pending=founder_pending,
                    **({"inference_routes":choices} if choices else {}),
                    failures=ctl["failures"], model=self.config.model, workers=self.config.workers,
                    **({"unspent_wait":wait} if wait else {}),
                    provider_issue=next((s for s in cloud_provider.SAFE_ERRORS if ctl["issue"].startswith(s)), ""))

    def owner_action(self, op, data, member, *, session_end=None, session_scope=None):
        if op=="calculation-check":
            if "action" in data:
                raise ValueError("Choose the calculation to check.")
            return response(organization.act(self.swarm, dict(data, action="calculation_check")))
        if op=="thread_files":
            from . import cloud_thread_files
            before=organization._cursor(data,"before") or 0
            return response(cloud_thread_files.read(self.swarm,int(time.time()),member,data.get("category"),before))
        if op in ("worklog","task-link"):
            from . import org_worklog
            with org_store.database(self.swarm.db_path,write=op=="task-link") as db:
                view=org_worklog.View(db,int(time.time()),"owner")
                if op=="task-link":
                    return response(view.change(data))
                return response(view.read(dict(data,member=member) if member else data))
        if op=="knowledge":
            from . import org_library_view
            with org_store.database(self.swarm.db_path) as db:
                return response(org_library_view.page(db,int(time.time()),**data))
        if op=="peers":
            from . import org_peers
            with org_store.database(self.swarm.db_path) as db:
                before=organization._cursor(data,"before") or 0
                now=int(time.time())
                if data.get("resource")=="uses":
                    from . import app_resources
                    return response(app_resources.owner_uses(db,now,before=before))
                page=org_peers.owner(db,now,before=before,attention=data.get("resource")=="attention")
                return response(dict(available=True,**page) if page else dict(available=False,records=[]))
        if op=="public":
            from . import cloud_public
            return response(cloud_public.edit(self,data))
        if op in ("research-scope","research-preview"):
            from . import org_evidence, org_research
            try:
                # Preserve the wire value until authorization. Reject rounding
                # before computing the request identity or recording a decision.
                rule=data.get("trial_rule")
                if rule and isinstance(rule.get("target"),Decimal):
                    try:
                        value=client_json.number(str(rule["target"]))
                    except ValueError:
                        raise org_evidence.TrialRuleError("Use a target Studio can save without rounding.") from None
                    data=dict(data,trial_rule=dict(rule,target=value))
                if op=="research-preview":
                    with org_store.database(self.swarm.db_path) as db:
                        return response(org_research.preview(db,int(time.time()),data))
                return response(organization.act(self.swarm,dict(data,action="research_scope")))
            except org_evidence.TrialRuleError as exc:
                problem={"code":"trial_rule","error":str(exc)}
                if exc.field:
                    problem["field"]=exc.field
                return response(problem,400)
        if op=="decision":
            if set(data)!={"request_id","version","event_id","revision","member_id","work_id","work_version","body"}:
                raise ValueError("Choose a current decision and supply your answer.")
            return response(organization.act(self.swarm,dict(data,action="decision")))
        if op in ("inbox","seen","cleanup"):
            from . import org_chat_cleanup
            writing=op=="seen" or (op=="cleanup" and bool(data) and set(data)!={"page"})
            with org_store.database(self.swarm.db_path,write=writing) as db:
                now=int(time.time())
                if op=="inbox":
                    return response(org_chat.inbox(db,now))
                if op=="seen":
                    if set(data)!={"thread","through"}:
                        raise ValueError("Choose a conversation and its latest visible message.")
                    return response(org_chat.seen(db,data))
                return response(org_chat_cleanup.move(db,now,data) if writing else
                                org_chat_cleanup.preview(db,now,page=data.get("page",1)))
        if op=="reply":
            from . import cloud_direct
            # The provider call must run outside the save transaction.
            return response(cloud_direct.reply(self,data))
        if op=="storyboard":
            from . import org_storyboard
            return response(org_storyboard.action(self.swarm,data))
        if op=="voice":
            from . import cloud_voice
            return response(cloud_voice.route(self,data,session_end=session_end,**({"session_scope":session_scope} if session_scope else {})))
        if op == "conversations":
            from . import org_conversations
            with org_store.database(self.swarm.db_path) as db:
                return response(org_conversations.page(db, before=data.get("before"),
                                                       search=data.get("search","")))
        if op in ("briefing","conversation"):
            from . import cloud_briefing
            if op=="briefing":
                if "item" in data:
                    if len(data)!=1:
                        raise ValueError("Open a work item or a page separately.")
                    return response(cloud_briefing.details(self.swarm,data["item"]))
                return response(cloud_briefing.read(self.swarm,kind=data.get("kind",""),
                    page=organization._cursor(data,"page") or 1,
                    project_page=organization._cursor(data,"project_page")))
            return response(cloud_briefing.conversation(self.swarm,member,organization._cursor(data,"before"),
                                                        root=organization._cursor(data,"root")))
        if op == "settings":
            return response(self.settings())
        if op == "engineering":
            from . import cloud_engineering
            return response(cloud_engineering.read(self,data))
        if op in ("resources","resource"):
            from . import cloud_resources
            return response(cloud_resources.read(self) if op=="resources" else cloud_resources.edit(self,data))
        if op=="browser":
            from . import cloud_browser
            return response(cloud_browser.respond(self,data))
        if op=="compute":
            from . import cloud_rental
            return response(cloud_rental.change(self,data))
        if op=="member-preferences":
            from . import org_pods
            if set(data)!={"member","revision","voice","recall"}:
                raise ValueError("Submit only the current member's preferences.")
            with org_store.database(self.swarm.db_path,write=True) as db:
                from . import org_arrival_mail
                if data["member"] in org_arrival_mail.external(db):
                    raise org_store.Conflict("This member manages their preferences on their own worker.")
                updated=org_pods.configure(db,data["member"],revision=data["revision"],
                                           voice=data["voice"],recall=data["recall"])
            return response({"preferences":updated.view()})
        if op == "messages":
            if not org_chat.ID.fullmatch(member):
                return error(400, "Choose one member.")
            before = organization._cursor(data, "before")
            with org_store.database(self.swarm.db_path) as db:
                now = int(time.time())
                from . import app_meet, cloud_briefing, cloud_direct, org_voice_access
                history,items,visible=cloud_briefing.owner_history(db,now,"dm:"+member,before,
                    apps=getattr(self,"apps",None))
                attendance = app_meet.owner_context(db, self, member, now, latest=not before)
                direct = cloud_direct.latest(db,member,now) if not before else None
                from . import org_perspective, org_steering
                learning = org_perspective.changes(db, member, now)
                task = org_steering.active(db,now,member)
                steering = org_steering.receipts(db,visible)
                # A busy conversation must not push the latest reports out of view.
                reports = [dict(row) for row in db.execute("""SELECT id,title,kind,created_at
                    FROM org_events WHERE member_id=?
                    AND kind IN ('progress','blocked','waiting','interruption')
                    ORDER BY id DESC LIMIT 5""", (member,))]
                held = org_chat._held(db, now, [r["id"] for r in reports])
                for report in reports:
                    if report["id"] in held:
                        report["title"] = "Source on hold"
                cloud_media.describe(self.pool,items,db=db)
                from . import org_checkins, org_pods, org_arrival_mail, org_arrival_media, org_role_briefs
                brief=org_role_briefs.profile(db,member)
                # The owner can edit the profile from any page. A fresh read
                # recovers a lost save receipt or a conflict in another tab.
                prefs=None if member in org_arrival_mail.external(db) else org_pods.preferences(db,member)
                schedule=org_checkins.schedule(db,member,now) if prefs else None
                shared_voice=org_voice_access.funding(db,member,self) if not prefs else ""
                private_transcript=bool(shared_voice=="operator" and
                    org_voice_access.worker(db,member,self.config.deployment))
                previews=not prefs and org_arrival_media.available(db,member)
            # Vault metadata uses a separate connection. Do not hold the
            # workspace lock while checking actual funding availability.
            from . import client_live
            # Optional call setup must not gate the text conversation.
            try:
                from . import cloud_voice
                provider = "anam" if cloud_voice.media_for(self,member) else None
                if provider=="anam":
                    from . import cloud_ice
                    if not cloud_ice.available():
                        provider="unavailable"
            except ValueError:
                provider = "unavailable"
            available=provider!="unavailable" and (shared_voice=="operator" or shared_voice=="studio" and self.vault.metadata()["configured"])
            keys = ("id","member_id","body","created_at","unread","held","kind","reply","answers","media","simulated",
                    "work","work_unavailable","meet_delivery","tasks","subject","app_card")
            return response({"member":member, **attendance, "items":[{k:item[k] for k in keys if k in item}
                                                       for item in items],
                             "before":history["before"], "reports":reports,**history["owner"],
                             **({"preferences":prefs.view(),"schedule":schedule} if prefs else {"voice":available}),
                             **({"voice_provider":provider} if provider else {}),
                             **({"private_transcript":True} if private_transcript else {}),
                             **({"media_previews":True} if previews else {}),
                             **({"role_brief":brief} if brief else {}),
                             **({"direct":direct} if direct else {}),
                             **({"task":task} if task else {}),**({"directions":steering} if steering else {}),
                             **({"learning":learning} if learning else {})})
        guarded = op in ("control","save-key","reveal-key","assignment","sessions","maintenance")
        with controls(self.pool) if guarded else self.pool.connection() as pg:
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
                if slot not in cloud_vault.SLOTS:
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
            if op=="remove-media":
                return response(cloud_media.remove(pg,data))
            if op in ("media","upload"):
                return response(cloud_media.transfer(self,pg,data,upload=op=="upload"))
            fields = {"version","request_id"}
            if op in ("message","group-message","steer") and "citations" in data:
                fields.add("citations")
            if op in ("message","group-message"):
                fields.update(k for k in ("reply_to","media","analyze") if k in data)
            if op=="message":
                fields.update(k for k in ("direct","meet_reference") if k in data)
            if op in ("message","steer"):
                fields |= {"member_id","body"}
                if op=="steer":
                    fields.add("task_id")
            elif op=="group":
                from . import org_groups
                action = data.get("action")
                if action in org_groups.OWNER_ACTIONS:
                    fields.add("action")
                    fields |= {"selected"} if action=="archive_quiet" else {"group_id","checkpoint"}
                elif action in ("create_group","add_group","remove_group"):
                    fields |= {"action","members","teams"}
                    fields |= {"title"} if action=="create_group" else {"group_id","revision"}
                else:
                    return error(400, "Select a group action.")
            elif op=="group-message":
                fields |= {"group_id","revision","body"}
                if "share_previews" in data:
                    fields.add("share_previews")
            elif op == "control":
                fields.add("action")
                if data.get("action") == "start":
                    fields |= {"budget","goal","model","key_revision","confirm_spend"}
                    if "inference_routes" in data:
                        fields.add("inference_routes")
                    if "staffing" in data:
                        fields.add("staffing")
                        if type(data["staffing"]) is not bool:
                            return error(400,"Choose a staffing preference.")
                    if "concurrency" in data:
                        fields.add("concurrency")
                        if (type(data["concurrency"]) is not int
                                or not 1 <= data["concurrency"] <= self.config.workers):
                            return error(400, "Choose a valid number of simultaneous turns.")
                elif data.get("action") == "resume_turn":
                    fields |= {"turn_id","confirm_spend"}
                    if data.get("confirm_spend") is not True:
                        return error(400, "Confirm that another call may be billed.")
                elif data.get("action") != "stop":
                    return error(400, "Choose a work control.")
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
                    return error(409, "Wait for the Studio worker to connect before starting.")
                key = self.vault.metadata()
                if not key["configured"]:
                    return error(409, "Save your OpenAI key first.")
                rev = data.pop("key_revision")
                if (data.pop("model") != self.config.model or type(rev) is not int or rev != key["revision"]):
                    return error(409, "Provider settings changed. Review them again.")
                if data.pop("confirm_spend") is not True:
                    return error(400, "Confirm paid API calls before starting.")
                data.update(reserve=0, testnet=False)
            # Receipt and file ownership commit together, including when a retry
            # finds the previous event through organization.act.
            if op in ("message","group-message") and "media" in data:
                from . import org_arrival_media
                result = organization.act(self.swarm,data,validate_previews=lambda ids: org_arrival_media.validate(pg,ids))
            else:
                result = organization.act(self.swarm, data)
            if op in ("message","group-message") and "media" in data:
                cloud_media.bind(pg,data["media"],result["event_id"],analyze="analyze" in data)
            return response(result)

    def setup_status(self,db,now):
        from . import org_setup
        return org_setup.service_status(self,db,now)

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
        pool = getattr(self, "pool", None)
        with pool.portal_read() if op in _PROJECTIONS and isinstance(pool, Pool) else nullcontext():
            return Service._authorized(self, op, data, session, member)

    def _authorized(self, op, data, session, member):
        auth = self.identity
        user = auth.validate(session)
        if not user:
            return error(401, "Sign in to Studio.")
        if op == "apps":
            from . import app_native, cloud_apps, org_app_chat
            try:
                return response(cloud_apps.portal(self, session, user, data))
            except app_native.ConfirmAccount:
                return error(428, "Confirm your Google sign-in for this change.")
            except org_app_chat.FormChanged:
                return error(410, "This form changed. Reopen it from the chat.")
            except PermissionError:
                return error(403, "Check your membership and app access.")
        if op in ("channel-list","channel-read","channel-post","channel-preview"):
            from . import cloud_people
            try:
                return response(cloud_people.route(self,user,op,data,member))
            except PermissionError:
                return error(403, "This account needs a current channel invitation.")
        if op == "portrait":
            from . import cloud_people, org_portraits
            actor = "owner" if user.role == "owner" else cloud_people.actor(user, self)
            if not actor:
                return error(403, "Choose a portrait for your own profile.")
            with org_store.database(self.swarm.db_path, write=True) as db:
                if auth.validate(session) != user or int(time.time()) >= user.expires_at:
                    return error(401, "Sign in to Studio.")
                try:
                    return response(org_portraits.portal(db, actor, data))
                except PermissionError:
                    return error(403, "Check your current profile or team.")
        if op == "channel-people":
            if user.role != "owner":
                return error(403, "Only the owner can manage channel access.")
            if auth.validate(session, fresh=True) != user:
                return error(428, "Confirm your Google sign-in to change channel access.")
            from . import org_people
            with org_store.database(self.swarm.db_path, write=True) as db:
                return response(org_people.change(db,int(time.time()),data,owner=user.email))
        if op == "session":
            info = asdict(user)
            if user.role == "owner" and getattr(self, "apps", None):
                info["apps"] = True
            if user.role != "owner":
                from . import cloud_people
                if cloud_people.actor(user,self):
                    info.update(channels=True, realtime=True)
                    if getattr(self, "apps", None):
                        info["apps"] = True
                if user.role == "participant":
                    return response(info)
            # An owner can still remove old invitations after the final viewer is dropped.
            if user.role=="owner" or getattr(self.config, "viewers", ()):
                info["community"] = True
            if user.role=="owner":
                from . import cloud_engineering
                info["engineering_enabled"] = cloud_engineering.enabled()
                info["briefing"] = True
                info["conversations"] = True
                info["channel_previews"] = True
                info["standing"] = True
                info["voice"] = True
                info["realtime"] = True
                info["direct_model"] = self.config.model
            return response(info)
        if user.role == "participant":
            return error(403, "Open an invited channel.")
        if op == "snapshot":
            return response(cloud_view.snapshot(self.swarm,owner=user.role=="owner"))
        if op in ("community","contribute"):
            from . import org_community
            if op=="contribute" and user.role=="owner" and data.get("action") in ("invite","answer","approve_exchange"):
                if not auth.validate(session,fresh=True):
                    return error(428, "Confirm your Google sign-in to share this invitation or reply.")
            try:
                return response(org_community.route(self,user,data if op=="contribute" else None))
            except PermissionError:
                return error(403, "This action needs an individual invitation and the right role.")
        if user.role != "owner":
            return error(403, "Owner permission required.")
        if op=="role-brief":
            from . import org_role_briefs
            with org_store.database(self.swarm.db_path,write=True) as db:
                # The edit may have waited for another workspace writer.
                if auth.validate(session)!=user:
                    return error(401, "Sign in to Studio.")
                return response({"role_brief":org_role_briefs.save(db,data)})
        if op=="assembly":
            from . import cloud_assembly
            if not data:
                return response(cloud_assembly.status(self))
            def authorize():
                return auth.validate(session,fresh=True)==user
            try:
                if not authorize():
                    raise PermissionError()
                return response(cloud_assembly.change(self,data,authorize=authorize))
            except PermissionError:
                return error(428, "Confirm with Google to manage agent hosting.")
        if op in ("meet-host", "set-meet-host", "personal-profiles", "prepare-profiles"):
            from . import cloud_meet_host, cloud_personal_slots
            handler = cloud_meet_host if op in ("meet-host", "set-meet-host") else cloud_personal_slots
            if op in READS:
                return response(handler.status(self))
            # The owner can always switch off a paid voice host while signed in.
            fresh = not (op == "set-meet-host" and data.get("action") == "disable")
            def authorize():
                return auth.validate(session, fresh=fresh) == user
            try:
                if not authorize():
                    raise PermissionError()
                return response(handler.change(self, data, authorize=authorize))
            except PermissionError:
                return error(428, "Confirm with Google and review the current selection.")
        if op in ("member-inspection","member-standing"):
            with org_store.database(self.swarm.db_path) as db:
                if op=="member-standing":
                    from . import org_standing
                    details=org_standing.view(db,member,int(time.time()),before=organization._cursor(data,"before"))
                else:
                    from . import cloud_inspection
                    details=cloud_inspection.view(db,self.swarm,member,int(time.time()))
                if auth.validate(session)!=user:
                    return error(401, "Sign in to Studio.")
                return response(details)
        if op in ("learning","learning_action"):
            from . import cloud_learning
            receipt={}
            if op=="learning_action":
                try:
                    with org_store.database(self.swarm.db_path,write=True) as db:
                        if auth.validate(session,fresh=True)!=user:
                            return error(428, "You’re signed in. Confirm with Google for this change.")
                        receipt=cloud_learning.decide(db,int(time.time()),data,
                            deployment=getattr(self.config,"deployment",""))
                except PermissionError:
                    return error(403, "This study does not accept owner observations.")
            # A failed dashboard refresh must not roll back a confirmed revocation.
            with org_store.database(self.swarm.db_path) as db:
                if auth.validate(session)!=user:
                    return error(401, "Sign in to Studio.")
                return response({**cloud_learning.view(db,int(time.time()),
                    deployment=getattr(self.config,"deployment","")),**receipt})
        if op=="voice" and data.get("action")=="visuals":
            from . import cloud_voice
            fresh=bool(data.get("camera") or data.get("present"))
            def authorize():
                return auth.validate(session,fresh=fresh)==user
            try:
                if fresh and not authorize():
                    raise PermissionError()
                return response(cloud_voice.route(self,data,authorize=authorize))
            except PermissionError:
                return error(428, "Confirm with Google and review the current selection.")
        if op=="voice" and data.get("action") in ("start","prepare"):
            # Leave time for the final WebRTC transcript, usage and end receipts.
            if user.expires_at-int(time.time())<90:
                return error(428, "Your Studio session is ending. Sign in to call again.")
            from hashlib import sha256
            scope=sha256(session.encode()).hexdigest() if data.get("action")=="prepare" or "relay" in data else None
            return self.owner_action(op,data,member,session_end=user.expires_at,
                **({"session_scope":scope} if scope else {}))
        # A private reply or call is confirmed individually in the owner session.
        # Keep the shorter confirmation window for administration and standing grants.
        if (op in ("save-key","reveal-key","resource","browser","public") or (op=="compute" and data.get("action")!="disable")
                or (op=="storyboard" and data.get("action") in ("approve","release"))
                or (op=="sessions" and data.get("daily")!=0)
                or (op=="maintenance" and data.get("enabled") is not False)
                or (op=="control" and data.get("action") in ("start","resume_turn"))
                or (op=="assignment" and data.get("action")!="cancel_coding")):
            if not auth.validate(session, fresh=True):
                return error(428, "You’re signed in. Confirm with Google for this change.")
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


def _valid_body(op, data):
    """Allow only the portal's wire shapes. Handlers check scope, revisions and limits."""
    if not isinstance(data,dict):
        return False
    if op == "apps":
        # The same action validators handle nested arguments on both transports.
        return isinstance(data.get("action"), str)
    lists = ({"members","teams","selected"} if op=="group" else {"media"} if op in ("message","group-message")
             else {"selected"} if op=="cleanup" else {"subjects"} if op=="research-scope" else set())

    def strings(value):
        return isinstance(value,list) and all(isinstance(i,str) for i in value)

    for key,value in data.items():
        if op in ("message","group-message","steer") and key=="citations":
            from . import org_library_view
            if not org_library_view.valid_citations(value):
                return False
        elif op=="sessions" and key=="team_caps":
            if not isinstance(value,dict) or any(type(n) is not int for n in value.values()):
                return False
        elif op in ("research-scope","research-preview") and key=="trial_rule" and value is not None:
            if (not isinstance(value,dict) or value.keys()-{"trial_check","minimum_executions","comparator","target","benchmark_minimums"}
                    or any(type(v) not in (str,int,float) and not (k=="target" and isinstance(v,Decimal))
                           for k,v in value.items() if k!="benchmark_minimums")
                    or not isinstance(value.get("benchmark_minimums",{}),dict)
                    or any(type(n) is not int for n in value.get("benchmark_minimums",{}).values())):
                return False
        elif op=="control" and data.get("action")=="start" and key=="inference_routes":
            if (not isinstance(value,dict) or set(value)!={"revision","routes"}
                    or not isinstance(value["revision"],str) or not strings(value["routes"])):
                return False
        elif op=="browser" and data.get("decision")=="submit" and key=="fields":
            if not isinstance(value,dict) or any(not isinstance(v,str) for v in value.values()):
                return False
        elif type(value) not in (str,int,bool,type(None)) and not (key in lists and strings(value)):
            return False
    return True


def configured_service():
    from . import pg_tls
    remote = os.getenv("STUDIO_REMOTE_WORKER") == "1"
    if remote:
        from . import cloud_worker
        cloud_worker.credentials()
    config = Config.env()
    pool = Pool(pg_tls.settings(os.environ))
    try:
        service = Service(config,pool)
        if remote:
            from . import org_semantic, pg_encoder
            client = pg_encoder.Client(pool, service.swarm.db_path.record_namespace, config.deployment)
            service.swarm.org_index = org_semantic.Index(client, public=True)
            pool.on_close(client.close)
        return service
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

    @app.websocket("/api/studio")
    async def stream(socket: WebSocket):
        query = socket.query_params.multi_items()
        if query == [("op", "stream")]:
            from . import cloud_portal_stream
            await cloud_portal_stream.serve(socket, get_service, handle)
        elif query == [("op", "agent-stream")]:
            from . import cloud_worker_stream
            await cloud_worker_stream.serve(socket, get_service)
        else:
            await socket.close(code=1008)

    @app.api_route("/api/studio", methods=["GET","POST"])
    async def handle(request: Request):
        if request.query_params.get("op")=="appearance-image":
            from . import cloud_appearance
            return await cloud_appearance.endpoint(request,get_service)
        if request.query_params.get("op")=="worker":
            from . import cloud_worker
            return await cloud_worker.endpoint(request, get_service)
        if request.query_params.get("op")=="arrival":
            from . import cloud_assembly
            return await cloud_assembly.endpoint(request,get_service)
        if request.query_params.get("op")=="openai-events":
            from . import cloud_events
            return await cloud_events.endpoint(request,get_service)
        header = request.headers
        if header.getlist("x-studio-request") != ["1"]:
            return error(403, "Use the Studio portal.")
        query = request.query_params
        op = query.get("op")
        write = request.method == "POST"
        if op not in (WRITES if write else READS):
            return error(404, "Unknown operation.")
        allowed = ({"op","member","before","category"} if op=="thread_files" else
                   {"op","member","before","item","thread","events","linked_before","outputs_before"} if op=="worklog" else
                   {"op","member","before","root"} if op in ("conversation","channel-read") else
                   {"op","member","before"} if op in ("messages","member-standing") else
                   {"op","search","kind","before","item"} if op=="knowledge" else
                   {"op","before","resource"} if op=="peers" else
                   {"op","before"} if op=="channel-list" else
                   {"op","before","search"} if op=="conversations" else
                   {"op","member"} if op=="member-inspection" else
                   {"op","job","before"} if op=="engineering" else
                   {"op","page"} if op=="cleanup" and not write else
                   {"op","kind","page","project_page","item"} if op=="briefing" else {"op"})
        if any(k not in allowed or len(query.getlist(k))!=1 for k in query):
            return error(400, "Invalid query.")
        if any(sum(part.split("=",1)[0].strip() == name for line in header.getlist("cookie")
                   for part in line.split(";")) > 1 for name in (NONCE,SESSION)):
            return error(400, "Ambiguous browser session.")
        try:
            current = await run_in_threadpool(get_service)
        except Exception:
            LOG.error("Hosted storage or configuration unavailable.")
            return error(503, "Studio is unavailable. Check the production configuration.")
        # Both addresses serve the same workspace. Each browser request must
        # still come from its own origin, including when both hosts are trusted.
        origin = "https://" + header.get("host", "").lower()
        if (len(header.getlist("host")) != 1 or origin not in (current.config.origin, current.config.alias)
                or (write or "origin" in header) and header.getlist("origin") != [origin]):
            return error(403, "Use the Studio portal.")
        data = {}
        if write:
            if header.get("content-encoding","identity") != "identity":
                return error(415, "Use an uncompressed JSON request.")
            if header.get("content-type","").split(";")[0].strip() != "application/json":
                return error(415, "Use a JSON request.")
            raw = bytearray()
            # Voice updates contain nested JSON. Account for escaped tool
            # arguments and a bounded batch of transcript fragments together.
            limit={"upload":462000,"resource":24576,"voice":65536,"apps":32768}.get(op,12288)
            async for chunk in request.stream():
                if len(raw)+len(chunk)>limit:
                    return error(413, "Request too large.")
                raw.extend(chunk)
            try:
                number=Decimal if op in ("research-preview","research-scope") else client_json.number if op=="apps" else float
                data = json.loads(raw.decode("utf-8"), parse_constant=_invalid, object_pairs_hook=_unique,
                                  parse_float=number)
            except (RecursionError,ValueError,InvalidOperation):
                return error(400, "Invalid request.")
            if op=="voice" and len(raw)>12288 and (not isinstance(data,dict) or data.get("action")!="update"):
                return error(413, "Request too large.")
            if not _valid_body(op,data) or (op=="cleanup" and "page" in data) or (op=="assembly" and not data):
                return error(400, "Invalid request.")
        elif op in ("worklog","thread_files","conversation","channel-read","conversations","knowledge"):
            data = {k:v for k,v in query.items() if k not in ("member","op")}
        elif op=="cleanup" and "page" in query:
            if not re.fullmatch("[1-9][0-9]{0,7}",query["page"]):
                return error(400,"Choose a valid archive page.")
            data={"page":int(query["page"])}
        elif op == "briefing":
            data = {k:query[k] for k in ("kind","page","project_page","item") if k in query}
        elif op == "engineering":
            data = {k:query[k] for k in ("job","before") if k in query}
            if len(data)>1:
                return error(400, "Choose a job or a page.")
        elif op in ("messages","member-standing","peers","channel-list"):
            data = {k:query[k] for k in ("before","resource") if k in query}
            if "resource" in data and data["resource"] not in ("uses","attention"):
                return error(400,"Choose the shared activity view.")
        try:
            if op in ("heartbeat","batch"):
                from . import cloud_resources
                auth = header.getlist("authorization")
                if ("cookie" in header or len(auth)!=1 or not auth[0].startswith("Bearer ")):
                    return error(403,"A paired server is required.")
                try:
                    return response(await run_in_threadpool(cloud_resources.reporter,current,op,auth[0][7:],data))
                except PermissionError:
                    return error(403,"Pair the server again.")
            return await run_in_threadpool(current.handle, op, data, request.cookies.get(SESSION),
                                           request.cookies.get(NONCE), request.query_params.get("member",""))
        except cloud_identity.Denied:
            return error(403, "This account could not be verified for this workspace.")
        except cloud_media.UploadExpired:
            return response({"error":"The temporary upload expired. Send again to restart it.","code":"expired"},400)
        except cloud_media.StorageFull:
            return error(400,"Chat storage is full. Remove an earlier attachment or wait up to a day for unfinished uploads to expire.")
        except org_replies.ThreadUnavailable:
            return response({"error":org_replies.ThreadUnavailable.message,"code":"thread_unavailable"},409)
        except organization.CitationChanged:
            return response({"error":organization.CitationChanged.message,"code":"citation_changed"},409)
        except (org_store.Conflict, cloud_vault.Conflict):
            return error(409, "The workspace changed. Refresh before trying again.")
        except (ValueError, TypeError, KeyError):
            return error(400, "Invalid Studio request. Check the fields and limits.")
        except Exception:
            LOG.error("Studio operation could not finish.")
            return error(503, "Service unavailable. Refresh to verify the saved state.")

    return app
