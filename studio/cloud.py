"""Same-origin Studio API. Background work runs only on the authorized daemon."""
from contextlib import nullcontext
from functools import partial
from decimal import InvalidOperation
from dataclasses import asdict, dataclass, field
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

from . import client_json, cloud_identity, cloud_media, cloud_vault, cloud_view
from . import org_chat, org_people_chat, org_replies, org_store, organization
from .pg_store import Pool, controls
from .worker_readiness import MAX_WORKERS
from .pg_workspace import Workspace, startup

LOG = logging.getLogger(__name__)
SESSION = "__Host-studio"
NONCE = "__Host-nonce"
# Only local projections. Never keep a workspace lock over a provider call
# or fold a mixed read/write operation into session validation.
_PROJECTIONS = {"snapshot","messages","conversation","conversations","inbox","thread_files",
                "worklog","team-board","briefing","knowledge","peers","learning","member-inspection","member-standing",
                "settings"}
READS = {"meet-host","session", "snapshot", "settings", "messages", "resources", "briefing", "conversation", "conversations",
         "channel-list","channel-read","team-board",
         "inbox","cleanup","community","learning","member-inspection","member-standing","assembly","peers","knowledge","worklog","thread_files"}
WRITES = {"channel-people","channel-post","channel-preview","channel-file","channel-upload","set-meet-host", "nonce", "login", "logout",    "message",  "decision",  "seen", "cleanup",
          "resource", "heartbeat", "group", "group-message", "upload", "media", "remove-media",  "voice", "contribute", "learning_action",
           "role-brief", "assembly","task-link","apps","portrait"}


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
        # The empty model is a coordination-plane presence key, not configuration.
        # Agent model selection and accounts never come from the portal environment.
        return cls(env["STUDIO_PORTAL_ORIGIN"],env["CLOUD_GOOGLE_CLIENT_ID"],
                   env["CLOUD_OWNER_EMAIL"],tuple(s.strip() for s in env.get("CLOUD_VIEWERS","").split(",") if s.strip()),
                   env["CLOUD_VAULT_KEY"], "", int(env.get("CLOUD_WORKERS","8")),
                   deployment, alias=env.get("STUDIO_PORTAL_ALIAS", ""),
                   apps_file=env.get("STUDIO_APPS_FILE",""))

    def check(self):
        for origin in (self.origin, self.alias or self.origin):
            if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin):
                raise ValueError("Use the exact HTTPS portal origin without a trailing slash.")
        if self.model:
            raise ValueError("Set model accounts on the independent agent, not Studio.")
        if type(self.workers) is not int or not 1 <= self.workers <= MAX_WORKERS:
            raise ValueError("Use one to eight service workers.")


class Service:
    def __init__(self, config, pool, *, member_cipher=None):
        config.check()
        if not pool.shared_coordination:
            raise ValueError("Use a shared coordination PostgreSQL pool.")
        self.config, self.pool = config,pool
        # Commit the validated local service startup together. A mismatched
        # native format cannot create identity, vault or workspace relations.
        with startup(pool):
            self.identity = cloud_identity.Identity(config.google_id,config.owner,config.viewers,pool=pool)
            self.vault = cloud_vault.Vault(pool,config.encryption)
            self.swarm = SimpleNamespace(
                db_path=Workspace(pool),
                org_community_viewers=lambda:config.viewers,
                org_deployment=config.deployment,org_parallelism=config.workers,
                org_shutdown=threading.Event(),
                org_server_capacity=self.server_capacity)
            from . import cloud_services, org_private_records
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
            self.swarm.org_route_revision=lambda:self.vault.metadata()["revision"]
            from . import cloud_people
            self.identity.participant = cloud_people.resolve(self.swarm.db_path)
            from .app_native import registry
            from .org_apps import Hub
            self.apps = Hub(getattr(config, "apps_file", ""), owner=config.owner, native=registry())
            # The worker checks built-in subscriptions and approvals even on a
            # workspace with no separately configured MCP service.
            self.swarm.org_apps = self.apps
            from . import org_founder
            with org_store.database(self.swarm.db_path) as db:
                if not org_founder.independent(db):
                    raise ValueError("Studio requires an independent signed team.")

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
                FROM studio_presence_workers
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
        from . import cloud_usage, cloud_invitation_reader
        with org_store.database(self.swarm.db_path) as db:
            ctl=org_store.settings(db)
            shared_work=org_shared_work.summary(db,ctl)
            founder_pending=org_founder.pending(db)
            now=int(time.time())
            usage=cloud_usage.summary(db,now)
            reader=getattr(self,"calendar_reader",None)
            invitations=reader.status(db,now) if reader else None
        with self.pool.connection() as pg:
            media=cloud_media.usage(pg)
            calendar=pg.execute(f"""SELECT floor(extract(epoch FROM seen))::bigint,
                 {cloud_invitation_reader.MEET_STATE_SQL}
                 FROM studio_calendar_check WHERE id=1""",(self.config.deployment,)).fetchone()
            last_seen,online=self.presence()
        return dict(media=media,last_seen=last_seen,worker_online=online,usage=usage,
                    **({"invitation_check":invitations} if invitations else {}),
                    calendar=dict(seen=calendar[0],state=calendar[1]) if calendar else dict(seen=None,state="unknown"),
                    version=ctl["version"],goal=ctl["goal"],staffing=bool(ctl["staffing"]),
                    shared_work=shared_work,independent=True,founder_pending=founder_pending)

    def owner_action(self, op, data, member, *, session_end=None, session_scope=None, authorize=None, authorize_commit=None):
        if op=="thread_files":
            from . import cloud_thread_files
            before=organization._cursor(data,"before") or 0
            return response(cloud_thread_files.read(self.swarm,int(time.time()),member,data.get("category"),before))
        if op=="team-board":
            from . import org_team_board
            expanded = {k:v for k,v in data.items() if k not in ("start","end","lane","before")}
            if (member or not {"start","end"} <= data.keys() or ("lane" in data) != ("before" in data)
                    or not all(data.values())
                    or not all(re.fullmatch(r"[1-9][0-9]{0,9}",data[key]) for key in ("start","end"))):
                raise ValueError("Choose a local day or continue a board lane.")
            # Only completed work uses the browser's calendar bounds. Allow
            # clock skew, midnight rollover and daylight-saving transitions.
            start,end=int(data["start"]),int(data["end"])
            if not 22*3600 <= end-start <= 26*3600:
                raise ValueError("Choose one local day.")
            with org_store.database(self.swarm.db_path) as db:
                return response(org_team_board.read(db,int(time.time()),day_start=start,day_end=end,
                    lane=data.get("lane",""),before=data.get("before",""),expanded=expanded))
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
            from . import org_peers, org_team_board
            with org_store.database(self.swarm.db_path) as db:
                before=organization._cursor(data,"before") or 0
                now=int(time.time())
                if data.get("resource")=="uses":
                    from . import app_resources
                    return response(app_resources.owner_uses(db,now,before=before))
                page=org_peers.owner(db,now,before=before,attention=data.get("resource")=="attention",
                                     omit=partial(org_team_board.listed_peer_tool,reviewers={}))
                return response(dict(available=True,**page) if page else dict(available=False,records=[]))
        if op=="decision":
            if set(data)!={"request_id","version","event_id","revision","member_id","work_id","work_version","body"}:
                raise ValueError("Choose a current decision and supply your answer.")
            return response(organization.act(self.swarm,dict(data,action="decision")))
        if op in ("inbox","seen","cleanup"):
            from . import org_chat_cleanup
            writing=op=="seen" or (op=="cleanup" and _cleanup_write(data))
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
                    project_page=organization._cursor(data,"project_page"),
                    thread=org_store.clean(data["thread"],220,"conversation") if "thread" in data else None))
            return response(cloud_briefing.conversation(self.swarm,member,organization._cursor(data,"before"),
                                                        root=organization._cursor(data,"root")))
        if op == "settings":
            return response(self.settings())
        if op in ("resources","resource"):
            from . import cloud_resources
            return response(cloud_resources.read(self) if op=="resources" else
                            cloud_resources.edit(self,data,authorize=authorize,authorize_commit=authorize_commit))
        if op == "messages":
            if not org_chat.ID.fullmatch(member):
                return error(400, "Choose one member.")
            before = organization._cursor(data, "before")
            with org_store.database(self.swarm.db_path) as db:
                now = int(time.time())
                from . import app_meet, cloud_briefing, org_voice_access
                history,items,visible=cloud_briefing.owner_history(db,now,"dm:"+member,before,
                    apps=getattr(self,"apps",None))
                attendance = app_meet.owner_context(db, self, member, now, latest=not before)
                # A busy conversation must not push the latest reports out of view.
                reports = [dict(row) for row in db.execute("""SELECT id,title,kind,created_at
                    FROM org_events WHERE member_id=%s
                    AND kind IN ('progress','blocked','waiting','interruption')
                    ORDER BY id DESC LIMIT 5""", (member,))]
                cloud_media.describe(self.pool,items)
                from . import org_arrival_media, org_role_briefs
                brief=org_role_briefs.profile(db,member)
                # The owner can edit the profile from any page. A fresh read
                # recovers a lost save receipt or a conflict in another tab.
                shared_voice=org_voice_access.funding(db,member,self)
                meet_voice=org_voice_access.funding(db,member,self,meeting=True)=="operator"
                private_transcript=shared_voice=="operator"
                previews=org_arrival_media.available(db,member)
            # Optional call setup must not gate the text conversation.
            try:
                from . import cloud_voice
                media = cloud_voice.media_for(self,member)
                provider = cloud_voice.client_live.provider(media) if media else None
                from . import cloud_ice
                if not cloud_ice.available():
                    provider="unavailable"
            except ValueError:
                provider = "unavailable"
            available=provider!="unavailable" and shared_voice=="operator"
            # The paired Meet connection is independently approved. A private
            # browser relay outage must not close or authorize that route.
            if meet_voice:
                try:
                    cloud_voice.media_for(self,member,meeting=True)
                except ValueError:
                    meet_voice=False
            return response({"member":member, **attendance,
                             **({"names":history["names"]} if "names" in history else {}),
                             "items":[cloud_briefing.owner_post(item,direct=True) for item in items],
                             "before":history["before"], "reports":reports,
                             "voice":available, "meet_voice":meet_voice,
                             **({"voice_transport":"worker_relay"} if available else {}),
                             **({"voice_provider":provider} if provider else {}),
                             **({"voice_camera":True} if available and provider else {}),
                             **({"private_transcript":True} if private_transcript else {}),
                             **({"media_previews":True} if previews else {}),
                             **({"role_brief":brief} if brief else {})})
        with self.pool.connection() as pg:
            if op=="remove-media":
                return response(cloud_media.remove(pg,data))
            if op in ("media","upload"):
                return response(cloud_media.transfer(self,pg,data,upload=op=="upload"))
            fields = {"version","request_id"}
            if op in ("message","group-message") and "citations" in data:
                fields.add("citations")
            if op in ("message","group-message"):
                fields.update(k for k in ("reply_to","media","supersedes") if k in data)
            if op=="message":
                fields.update(k for k in ("meet_reference",) if k in data)
            if op=="message":
                fields |= {"member_id","body"}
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
                fields.update(k for k in ("share_previews", "mentions") if k in data)
            else:
                return error(404, "Unknown action.")
            if set(data) != fields:
                return error(400, "Review the fields and try again.")
            if op=="message":
                data["action"] = op
            elif op=="group-message":
                data["action"] = "group_message"
            # Receipt and preview ownership commit together, including retries.
            if op in ("message","group-message") and "media" in data:
                from . import org_arrival_media
                result=organization.act(self.swarm,data,validate_previews=lambda ids:org_arrival_media.validate(pg,ids),
                                        validate_files=lambda ids:cloud_media.classify(pg,ids))
                cloud_media.bind(pg,data["media"],result["event_id"])
            else:
                result=organization.act(self.swarm,data)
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
        if op in ("channel-list","channel-read","channel-post","channel-preview","channel-file","channel-upload"):
            from . import cloud_people
            try:
                # Ordinary channel posts retain the workspace writer until
                # the exact cookie's final auth fence commits with the edit.
                with self.pool.connection() if op in ("channel-post","channel-upload") and isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                    result=cloud_people.route(self,user,op,data,member,
                                              current=lambda:auth.validate(session)==user)
                    if pg is not None and not auth.confirm_current_commit(session,user,pg):
                        raise PermissionError()
                return response(result)
            except PermissionError:
                return error(403, "This account needs a current channel invitation.")
        if op == "portrait":
            from . import cloud_people, org_portraits
            actor = "owner" if user.role == "owner" else cloud_people.actor(user, self)
            if not actor:
                return error(403, "Choose a portrait for your own profile.")
            try:
                # Keep this ordinary session's workspace edit open until its
                # exact auth row is fenced by the same committing transaction.
                owner=user.role=="owner"
                with ((controls(self.pool) if owner else self.pool.connection())
                      if isinstance(self.swarm.db_path,Workspace) else nullcontext()) as pg:
                    with org_store.database(self.swarm.db_path,write=True) as db:
                        if auth.validate(session)!=user or int(time.time())>=user.expires_at:
                            raise cloud_identity.Denied()
                        result=org_portraits.portal(db,actor,data)
                        if auth.validate(session)!=user or int(time.time())>=user.expires_at:
                            raise cloud_identity.Denied()
                    if pg is not None:
                        confirmed=(auth.confirm_owner_commit(session,user,pg,fresh=False) if owner
                                   else auth.confirm_current_commit(session,user,pg))
                        if not confirmed:
                            raise cloud_identity.Denied()
                return response(result)
            except cloud_identity.Denied:
                return error(401, "Sign in to Studio.")
            except PermissionError:
                return error(403, "Check your current profile or team.")
        if op == "channel-people":
            if user.role != "owner":
                return error(403, "Only the owner can manage channel access.")
            if auth.validate(session, fresh=True) != user:
                return error(428, "Confirm your Google sign-in to change channel access.")
            from . import org_people
            try:
                with controls(self.pool) if isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                    with org_store.database(self.swarm.db_path, write=True) as db:
                        if auth.validate(session,fresh=True)!=user:
                            raise cloud_identity.Denied()
                        result = org_people.change(db,int(time.time()),data,owner=user.email)
                        # A logout or expired freshness cannot commit new access.
                        if auth.validate(session,fresh=True)!=user:
                            raise cloud_identity.Denied()
                    if pg is not None and not auth.confirm_owner_commit(session,user,pg):
                        raise cloud_identity.Denied()
            except cloud_identity.Denied:
                return error(428, "Confirm your Google sign-in to change channel access.")
            return response(result)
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
                info["briefing"] = True
                info["team_board"] = True
                info["conversations"] = True
                info["channel_previews"] = True
                info["standing"] = True
                info["voice"] = True
                info["realtime"] = True
            return response(info)
        if user.role == "participant":
            return error(403, "Open an invited channel.")
        if op == "snapshot":
            return response(cloud_view.snapshot(self.swarm,owner=user.role=="owner"))
        if op in ("community","contribute"):
            from . import org_community
            authorize = None
            owner=user.role=="owner"
            action=data.get("action") if op=="contribute" else None
            if owner and action in ("invite","answer"):
                authorize = lambda: auth.validate(session,fresh=True)==user
            ordinary=(owner and action=="revoke" or user.role=="viewer" and action=="withdraw")
            try:
                if authorize and not authorize():
                    raise cloud_identity.Denied()
                # Commit a changed retirement with its exact current ordinary
                # session. Fresh invitations/replies retain their existing fence.
                with ((controls(self.pool) if owner else self.pool.connection())
                      if (authorize or ordinary) and isinstance(self.swarm.db_path,Workspace) else nullcontext()) as pg:
                    commit=None
                    if pg is not None:
                        if authorize:
                            commit=lambda: auth.confirm_owner_commit(session,user,pg)
                        elif owner:
                            commit=lambda: auth.confirm_owner_commit(session,user,pg,fresh=False)
                        else:
                            commit=lambda: auth.confirm_current_commit(session,user,pg)
                    result = org_community.route(self,user,data if op=="contribute" else None,
                        authorize=authorize,current=lambda: auth.validate(session)==user,authorize_commit=commit)
                return response(result)
            except cloud_identity.Denied:
                if authorize:
                    return error(428, "Confirm your Google sign-in to share this invitation or reply.")
                return error(403, "This action needs an individual invitation and the right role.")
            except PermissionError:
                return error(403, "This action needs an individual invitation and the right role.")
        if user.role != "owner":
            return error(403, "Owner permission required.")
        if op=="role-brief":
            from . import org_role_briefs
            try:
                with controls(self.pool) if isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                    with org_store.database(self.swarm.db_path,write=True) as db:
                        # Keep the ordinary owner session current throughout the edit.
                        if auth.validate(session)!=user:
                            raise cloud_identity.Denied()
                        result=org_role_briefs.save(db,data)
                        if auth.validate(session)!=user:
                            raise cloud_identity.Denied()
                    if pg is not None and not auth.confirm_owner_commit(session,user,pg,fresh=False):
                        raise cloud_identity.Denied()
                return response({"role_brief":result})
            except cloud_identity.Denied:
                return error(401, "Sign in to Studio.")
        if op=="assembly":
            from . import cloud_assembly
            if not data:
                return response(cloud_assembly.status(self))
            def authorize():
                return auth.validate(session,fresh=True)==user
            try:
                if not authorize():
                    raise PermissionError()
                commit = (lambda pg: auth.confirm_owner_commit(session,user,pg)) if isinstance(
                    self.swarm.db_path, Workspace) else None
                return response(cloud_assembly.change(self,data,authorize=authorize,authorize_commit=commit))
            except PermissionError:
                return error(428, "Confirm with Google to manage agent hosting.")
        if op in ("meet-host","set-meet-host"):
            from . import cloud_meet_host as handler
            if op in READS:
                return response(handler.status(self))
            # The owner can always switch off a paid voice host while signed in.
            fresh = not (op == "set-meet-host" and data.get("action") == "disable")
            def authorize():
                return auth.validate(session, fresh=fresh) == user
            try:
                if not authorize():
                    raise PermissionError()
                commit = (lambda pg: auth.confirm_owner_commit(session,user,pg,fresh=fresh)) if isinstance(
                    self.swarm.db_path, Workspace) else None
                return response(handler.change(self, data, authorize=authorize,authorize_commit=commit))
            except PermissionError:
                return error(428, "Confirm with Google and review the current selection.")
        if op in ("member-inspection","member-standing"):
            with org_store.database(self.swarm.db_path) as db:
                if op=="member-standing":
                    from . import org_standing
                    details=org_standing.view(db,member,int(time.time()))
                else:
                    from . import cloud_inspection
                    details=cloud_inspection.view(db,self.swarm,member,int(time.time()))
            # The portal's initial validation and projection share one
            # read-only snapshot. Recheck the exact session after releasing
            # it, so independently committed logout wins before disclosure.
            if auth.validate(session)!=user:
                return error(401, "Sign in to Studio.")
            return response(details)
        if op in ("learning","learning_action"):
            from . import cloud_learning
            receipt={}
            if op=="learning_action":
                try:
                    with controls(self.pool) if isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                        with org_store.database(self.swarm.db_path,write=True) as db:
                            if auth.validate(session,fresh=True)!=user:
                                raise cloud_identity.Denied()
                            receipt=cloud_learning.decide(db,int(time.time()),data,
                                deployment=getattr(self.config,"deployment",""))
                        if pg is not None and not auth.confirm_owner_commit(session,user,pg):
                            raise cloud_identity.Denied()
                except cloud_identity.Denied:
                    return error(428, "You’re signed in. Confirm with Google for this change.")
                except PermissionError:
                    return error(403, "This experiment does not accept owner observations.")
            # A failed dashboard refresh must not roll back a confirmed revocation.
            with org_store.database(self.swarm.db_path) as db:
                if auth.validate(session)!=user:
                    return error(401, "Sign in to Studio.")
                return response({**cloud_learning.view(db,int(time.time()),
                    deployment=getattr(self.config,"deployment",""),study_before=data.get("study_before","") if op=="learning" else ""),**receipt})
        if op=="voice" and data.get("action")=="visuals":
            from . import cloud_voice
            fresh=bool(data.get("camera") or data.get("present"))
            def authorize():
                return auth.validate(session,fresh=fresh)==user
            try:
                if fresh and not authorize():
                    raise PermissionError()
                write = set(data)!={"action","member"}
                with controls(self.pool) if write and isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                    result=cloud_voice.route(self,data,authorize=authorize)
                    if pg is not None and not auth.confirm_owner_commit(session,user,pg,fresh=fresh):
                        raise PermissionError()
                return response(result)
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
        if op=="resource":
            def authorize():
                return auth.validate(session,fresh=True)==user
            try:
                if not authorize():
                    raise PermissionError()
                commit = (lambda pg: auth.confirm_owner_commit(session,user,pg)) if isinstance(
                    self.swarm.db_path, Workspace) else None
                return self.owner_action(op,data,member,authorize=authorize,authorize_commit=commit)
            except PermissionError:
                return error(428, "You’re signed in. Confirm with Google for this change.")
        if op in ("task-link","decision","message","group-message","group","upload","remove-media","seen") or op=="cleanup" and _cleanup_write(data):
            # These are local ordinary owner edits. Retain the same workspace
            # transaction until the exact current session commits with it.
            try:
                with controls(self.pool) if isinstance(self.swarm.db_path,Workspace) else nullcontext() as pg:
                    if auth.validate(session)!=user:
                        raise cloud_identity.Denied()
                    result=self.owner_action(op,data,member)
                    if auth.validate(session)!=user:
                        raise cloud_identity.Denied()
                    if pg is not None and not auth.confirm_owner_commit(session,user,pg,fresh=False):
                        raise cloud_identity.Denied()
                return result
            except cloud_identity.Denied:
                return error(401,"Sign in to Studio.")
        result = self.owner_action(op, data, member)
        if op in ("media", "thread_files", "team-board") and auth.validate(session) != user:
            # Recheck after releasing the projection so an intervening
            # logout cannot disclose private attachments or owner decisions.
            return error(401, "Sign in to Studio.")
        return result


def _cleanup_write(data):
    return bool(data) and set(data)!={"page"}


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
    lists = ({"members","teams","selected"} if op=="group" else {"media"} if op=="message"
             else {"media","mentions"} if op=="group-message" else {"mentions","files"} if op=="channel-post"
             else {"selected"} if op=="cleanup" else set())

    def strings(value):
        return isinstance(value,list) and all(isinstance(i,str) for i in value)

    for key,value in data.items():
        if op in ("message","group-message") and key=="citations":
            from . import org_library_view
            if not org_library_view.valid_citations(value):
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
    pool = Pool(pg_tls.settings(os.environ),shared=True)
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
        if request.query_params.get("op") in ("arrival","arrival-file"):
            from . import cloud_assembly
            return await cloud_assembly.endpoint(request,get_service)
        header = request.headers
        if header.getlist("x-studio-request") != ["1"]:
            return error(403, "Use the Studio portal.")
        query = request.query_params
        op = query.get("op")
        write = request.method == "POST"
        if op not in (WRITES if write else READS):
            return error(404, "Unknown operation.")
        allowed = ({"op","member","before","category"} if op=="thread_files" else
                   {"op","start","end","lane","before","ready","working","attention","review","done","decisions",
                    "tool_reviews","approved_tools"} if op=="team-board" else
                   {"op","member","before","item","thread","events","linked_before","outputs_before","search"} if op=="worklog" else
                   {"op","member","before","root"} if op in ("conversation","channel-read") else
                   {"op","member","before"} if op=="messages" else
                   {"op","search","kind","before","item"} if op=="knowledge" else
                   {"op","study_before"} if op=="learning" else
                   {"op","before","resource"} if op=="peers" else
                   {"op","before"} if op=="channel-list" else
                   {"op","before","search"} if op=="conversations" else
                   {"op","member"} if op in ("member-inspection","member-standing") else
                   {"op","page"} if op=="cleanup" and not write else
                   {"op","kind","page","project_page","item","thread"} if op=="briefing" else {"op"})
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
            limit={"upload":462000,"channel-upload":462000,"resource":24576,"voice":65536,"apps":32768}.get(op,12288)
            async for chunk in request.stream():
                if len(raw)+len(chunk)>limit:
                    return error(413, "Request too large.")
                raw.extend(chunk)
            try:
                number=client_json.number if op=="apps" else float
                data = json.loads(raw.decode("utf-8"), parse_constant=_invalid, object_pairs_hook=_unique,
                                  parse_float=number)
            except (RecursionError,ValueError,InvalidOperation):
                return error(400, "Invalid request.")
            if op=="voice" and len(raw)>12288 and (not isinstance(data,dict) or data.get("action")!="update"):
                return error(413, "Request too large.")
            if not _valid_body(op,data) or (op=="cleanup" and "page" in data) or (op=="assembly" and not data):
                return error(400, "Invalid request.")
        elif op in ("worklog","team-board","thread_files","conversation","channel-read","conversations","knowledge"):
            data = {k:v for k,v in query.items() if k not in ("member","op")}
        elif op=="cleanup" and "page" in query:
            if not re.fullmatch("[1-9][0-9]{0,7}",query["page"]):
                return error(400,"Choose a valid archive page.")
            data={"page":int(query["page"])}
        elif op=="learning" and "study_before" in query:
            data={"study_before":query["study_before"]}
        elif op == "briefing":
            data = {k:query[k] for k in ("kind","page","project_page","item","thread") if k in query}
        elif op in ("messages","member-standing","peers","channel-list"):
            data = {k:query[k] for k in ("before","resource") if k in query}
            if "resource" in data and data["resource"] not in ("uses","attention"):
                return error(400,"Choose the shared activity view.")
        try:
            if op == "heartbeat":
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
        except org_people_chat.AudienceChanged as exc:
            return response({"error":str(exc),"code":"audience_changed"},409)
        except org_replies.ThreadUnavailable:
            return response({"error":org_replies.ThreadUnavailable.message,"code":"thread_unavailable"},409)
        except organization.CitationChanged:
            return response({"error":organization.CitationChanged.message,"code":"citation_changed"},409)
        except organization.OwnerMessageVersionChanged:
            return response({"error":organization.OwnerMessageVersionChanged.message,"code":"owner_message_version_changed"},409)
        except (org_store.Conflict, cloud_vault.Conflict):
            return error(409, "The workspace changed. Refresh before trying again.")
        except (ValueError, TypeError, KeyError):
            return error(400, "Invalid Studio request. Check the fields and limits.")
        except Exception:
            LOG.error("Studio operation could not finish.")
            return error(503, "Service unavailable. Refresh to verify the saved state.")

    return app
