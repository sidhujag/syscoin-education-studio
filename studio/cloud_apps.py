"""Browser and independent worker entry points for the same Apps actions."""
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import time

from . import app_discovery, app_native, org_app_chat, org_app_results, org_app_views, org_arrivals, org_store as store
from .agent_store import digest
from .org_apps import owner_preferences_stamp, placement, request_id, require


@dataclass(frozen=True)
class _Lookup:
    data: dict
    listings: list

    def resolve(self, session):
        # Only public, authorized descriptions leave the original transaction.
        # Rebuild the visible list after encoding, even when the model is offline.
        progress = None if self.data.get("cursor") else {}
        scores = session.scores(self.listings, self.data["query"], progress=progress)
        with session.transaction() as (db, now, hub):
            require(not hub.unavailable or hub.native, "Check the Apps connection.")
            page = hub.catalog(db, now, session.actor, self.data, semantic=scores, guided=bool(session.question))
            if progress:
                page.update(progress)
            return session.menu(db, now, hub, page)


def _listings(hub, session):
    ctx = hub.context
    return hub.listings(ctx.db, ctx.now, ctx.actor, {"action": "catalog"},
                        describe=True, guided=bool(session.question))


@dataclass(frozen=True)
class _Find:
    plan: object

    def resolve(self, session):
        progress = {}
        scores = self.plan.score(session.index(), progress=progress) if self.plan.metadata is not None else None
        with session.transaction(write=bool(self.plan.intent)) as (db, now, hub):
            page = self.plan.finish(hub.context, _listings(hub, session), scores)
            hub.preference_stamps(db, now, session.actor, (row for row in page["items"] if row["kind"] == "app"))
            if not self.plan.cursor:
                page.update(progress)
            return session.menu(db, now, hub, page)


def _action(db, now, hub, actor, data, session=None):
    action = data.get("action")
    if action=="respond":
        return org_app_chat.dispatch(db,now,hub,actor,data,
            on_change=session.mark_local_change if session and actor!="owner" else None)
    if hub.unavailable and not hub.native and action!="shared":
        raise store.Conflict("Check the Apps connection.")
    if action in ("view", "view_check"):
        return org_app_views.prepare(db, now, hub, actor, data, session)
    if action in ("managed", "install_preview", "install_change"):
        from . import app_directory
        return app_directory.dispatch(db, now, hub, actor, data, session)
    if action == "discover" and hub.context:
        from . import app_search
        plan = app_search.prepare(hub.context, data, _listings(hub, session), intent=session.intent,
                                  owner_dm=session.question)
        return _Find(plan)
    if action in ("changes", "acknowledge") and hub.context:
        return app_native.changes(hub.context, hub, data)
    if action == "catalog":
        guided = bool(session and session.question)
        if data.get("query"):
            app_discovery.search([], data["query"], data.get("cursor", 0))
            return _Lookup(data, list(hub.listings(db, now, actor, data, guided=guided)))
        page = hub.catalog(db, now, actor, data, guided=guided)
        return session.menu(db, now, hub, page) if session else page
    if action == "preferences":
        return hub.preferences(db, now, actor, data)
    if action in ("preview", "shared", "share", "vote", "updates"):
        if not hub.principal(db, now, actor)[0]:
            if action != "updates" or not hub.context:
                raise PermissionError()
            from .org_apps import fields
            fields(data, optional="after")
            after = store.integer(data.get("after", 0), 0, 2**63-1, "update position")
            page = dict(items=[], more=False, after=after)
        else:
            page = org_app_chat.dispatch(db, now, hub, actor, data,
                on_change=session.mark_local_change if session and session.confirm_commit and action in ("share", "vote") else None)
        if action == "updates" and any(hub.following(db, now, actor)):
            page["following"] = True
        return page
    result = org_app_results.prepare(db, hub.target(db, now, actor, data), data, session=session)
    if isinstance(result, org_app_results.Remote):
        # Already committed operations can still recover their own receipt.
        org_app_chat.check_form(db, now, hub, actor, data)
    return result


def _pending(db, now, row, question):
    """Only the currently addressed, private text DM can authorize a guided app turn."""
    from . import org_arrival_mail
    if not row or row["sponsor"] or not isinstance(question, dict) or set(question) != {"event", "source"}:
        return False
    event = store.integer(question["event"], 1, 2**63-1, "message")
    inbox = org_arrival_mail.handle(db, now, row, "poll", {}, candidates={event})
    return (event in inbox.get("private_text", ()) and any(
        msg["id"] == event and msg["source"] == question["source"] and msg["can_reply"]
        and not msg.get("manual_only") and not msg.get("media") for msg in inbox["messages"]))


def _follow_stamp(access, subscriptions):
    app = access.install.profile["id"]
    token = subscriptions[app]["subscription"] if app in subscriptions else None
    return digest([access.authority, bool(access.prefs["subscribed"]), token])


def _check(db, now, hub, actor, evidence, event):
    """Verify the current view without reopening a provider or disclosing the data."""
    if isinstance(evidence, dict) and set(evidence) == {"after", "updates"}:
        private = _action(db, now, hub, actor, dict(action="changes"))["items"]
        shared = _action(db, now, hub, actor, dict(action="updates", after=evidence["after"]))
        require(evidence["updates"] == digest([private, shared]))
        return
    require(isinstance(evidence, list) and 1 <= len(evidence) <= 2)
    for item in evidence:
        require(isinstance(item, dict) and set(item) - {"query"} == {"app", "revision", "request_id", "approval"})
        access = hub.target(db, now, actor, item)
        require(access.enabled and digest(access.authority) == item["approval"])
        row = org_app_results.saved(db, actor, request_id(item))
        receipt = org_app_results._receipt(access, row)
        require(receipt["state"] == "succeeded" and
                (receipt.get("effect") == "read" if access.native else receipt["present"]))
        if "query" in item:
            require(access.native and access.native.tools[row["tool"]].channel == "reference-search"
                    and isinstance(item["query"], str))
        if access.native:
            org_app_results.check_sources(db, access, row, event, query=item.get("query"))


def check_delivery(service, db, now, row, msg, evidence):
    """Run under the mail delivery write lock, including on delayed transmissions."""
    from . import org_arrival_mail
    actor = row["member"]
    require(not row["sponsor"] and not msg.get("media") and
            msg["id"] in org_arrival_mail._private_text(db, now, actor, [msg]))
    hub = service.apps.read()
    session = _Session(service, actor, lambda: True, fields=row)
    require(session.attach(db, now, hub))
    _check(db, now, hub, actor, evidence, msg["id"])


class _Session:
    """Pin the original caller from admission to dispatch and disclosure."""
    def __init__(self, service, actor, authorize, *, fresh=None, fields=None, confirm_commit=None):
        if not actor or not getattr(service, "apps", None):
            raise PermissionError()
        self.service, self.actor, self.authorize = service, actor, authorize
        self.fresh, self.fields, self.intent = fresh, fields, None
        self.confirm_commit = confirm_commit
        self.controls = self.requires_fresh = False
        self.local_changed = False
        self.identity = None
        self.question = self.approval = None

    def mark_local_change(self):
        self.local_changed = True

    def attach(self, db, now, hub):
        row = placement(db, self.actor) if self.fields else None
        ctx = app_native.Context(db, now, self.actor, self.service, row,
                                 getattr(self.service.config, "deployment", ""))
        if self.fields and (not ctx.placed or row["reference"] != self.fields["reference"]):
            return None
        # Directory search uses the authenticated context even on installations
        # with only external providers. Keep their existing service grant.
        local = hub.attach(ctx, self.service.apps.native)
        return local if hub.native else hub.principal(db, now, self.actor)[0]

    def menu(self, db, now, hub, page):
        """Attach current follow choices to the bounded, eligible page."""
        if not self.question:
            return page
        subscriptions = app_native.subscriptions(db, self.actor)
        for row in page["items"]:
            access = hub.access(db, now, self.actor, row.get("app", row["id"]))
            require(access)
            if row.get("kind") == "operation":
                row["usable"] = row["operation"] in access.presentable
                continue
            profile = access.profile(preference=False)
            flags = profile["permissions"]
            flags["invoke"] = bool(access.presentable)
            row.update(permissions=flags, subscribed=profile["subscribed"])
            if flags["subscribe"]:
                row["follow_stamp"] = _follow_stamp(access, subscriptions)
        return page

    def begin(self, db, data):
        now, hub = int(time.time()), self.service.apps.read()
        self.identity = self.attach(db, now, hub)
        if not self.identity:
            raise PermissionError()
        if self.fields and "owner_dm" in data:
            data = dict(data)
            self.question = data.pop("owner_dm")
            require(_pending(db, now, placement(db, self.actor), self.question))
            if data["action"] == "check_answer":
                require(set(data) == {"action", "evidence"})
                _check(db, now, hub, self.actor, data["evidence"], self.question["event"])
                return dict(current=True)
            if data["action"] == "preferences":
                stamp = data.pop("follow_stamp", None)
                require(set(data) == {"action", "app", "revision", "subscribed"})
                access = hub.target(db, now, self.actor, data)
                require(access.enabled and access.permits("subscribe") and
                        stamp == _follow_stamp(access, app_native.subscriptions(db, self.actor)))
                # The guided follow choice already checked the actor's exact
                # current grant and subscription. Reuse that checked witness.
                if not access.native:
                    data["preference_stamp"] = access.preference_stamp
            elif data["action"] in ("resolve", "describe", "call"):
                access = hub.target(db, now, self.actor, data)
                approval = digest(access.authority)
                if data["action"] == "call":
                    require(data.pop("approval", None) == approval)
                    require(isinstance(data.get("tool"), str) and data["tool"] in access.presentable)
                    if access.native:
                        access.native.selected(data)
                else:
                    self.approval = approval
            else:
                require(data["action"] in ("discover", "catalog", "changes", "updates", "acknowledge", "receipt",
                                           "tools"))
                if data["action"] == "discover":
                    require(isinstance(data.get("kinds"), list) and
                            all(kind in ("app", "operation") for kind in data["kinds"]))
        return _action(db, now, hub, self.actor, data, self)

    @contextmanager
    def transaction(self, *, write=False, settlement=False):
        with store.database(self.service.swarm.db_path, write=write) as db:
            # A busy writer can outlast the session or a logout. Check under
            # the same lock as the reservation, before any tool is called.
            active = self.authorize()
            now, hub = int(time.time()), self.service.apps.read()
            if not active or self.attach(db, now, hub) != self.identity:
                if not settlement:
                    raise PermissionError()
                # Only a terminal disposition may still be saved.
                hub = None
            if self.question and not settlement:
                require(_pending(db, now, placement(db, self.actor), self.question))
            yield db, now, hub

    def resolve(self, result):
        if isinstance(result, (_Lookup, _Find, org_app_results.Remote, org_app_views.View)):
            result = result.resolve(self)
        if self.approval:
            result["item"] = dict(result["item"], approval=self.approval)
        return result

    def index(self):
        index = getattr(self.service.swarm, "org_index", None)
        if index is not None:
            return index
        try:
            from . import cloud_voice
            return cloud_voice._voice_index()
        except Exception:
            return None

    def scores(self, listings, query, *, progress=None):
        if not listings or not query.strip() or app_discovery.exact(listings, query):
            return None
        # Reuse the local knowledge model and its loading lock. A text lookup
        # remains available if there's no encoder on this installation.
        try:
            from . import app_semantics
            index = self.index()
            if index is not None:
                keys = ("id", "name", "provider", "title", "description", "revision", "version")
                public = [{k: row[k] for k in keys if k in row} for row in listings]
                if progress is not None and app_semantics._local(index):
                    # Mark just these projected, authorized public descriptions.
                    # The encoder never receives a schema, input hint or permission.
                    for row in public:
                        row["_public_listing"] = True
                    return app_semantics.prepare(public, query, index, preload=True, progress=progress)
                return app_semantics.prepare(public, query, index)
        except Exception:
            return None


def portal(service, token, user, data):
    from . import cloud_people
    from .pg_store import controls
    actor = "owner" if user.role == "owner" else cloud_people.actor(user, service)
    def active():
        return service.identity.validate(token) == user and int(time.time()) < user.expires_at
    def fresh():
        return service.identity.validate(token, fresh=True) == user and int(time.time()) < user.expires_at
    def confirm_commit(pg):
        if actor == "owner":
            return service.identity.confirm_owner_commit(token, user, pg, fresh=False)
        return service.identity.confirm_current_commit(token, user, pg)
    session = _Session(service, actor, active, fresh=fresh, confirm_commit=confirm_commit)
    call = None
    if data.get("action") == "call" and isinstance(data.get("app"), str):
        call = service.apps.native.get(data["app"])
    write = bool(call) or data.get("action") in (
        "preferences", "share", "vote", "respond", "acknowledge", "install_change", "cancel_pending")
    session.controls = bool(call and call.controls and actor == "owner")
    owner_install = actor == "owner" and data.get("action") == "install_change"
    owner_publication = actor == "owner" and data.get("action") in ("share", "vote")
    lock = controls(service.pool) if session.controls or owner_install or owner_publication else nullcontext()
    with lock as pg, store.database(service.swarm.db_path, write=write) as db:
        if not active():
            raise PermissionError()
        result = session.begin(db, data)
        # Bind a private view to the same settings snapshot as the read.
        # A poll can first observe a previous change after the view opens.
        if call and actor == "owner" and not service.apps.path:
            if stamp := owner_preferences_stamp(db):
                result["app_revision"] = stamp
        # Local effects and receipts still share this transaction. Retain the
        # original browser authorization through commit and private projection.
        # Deferred provider calls perform their own reservation/settlement.
        if session.requires_fresh:
            if not fresh() or pg is not None and not service.identity.confirm_owner_commit(token, user, pg):
                raise app_native.ConfirmAccount()
        elif not active():
            raise PermissionError()
        if session.local_changed and not confirm_commit(db._pg):
            raise PermissionError()
    return session.resolve(result)


def current_native_sources(db,now,service,applicant,checks):
    """Reuse exact native receipt/source authority in the caller's workspace snapshot."""
    if not checks:
        return []
    try:
        hub=service.apps.read()
        session=_Session(service,applicant["member"],lambda:True,fields=applicant)
        require(session.attach(db,now,hub))
    except (AttributeError,ValueError,PermissionError):
        return []
    valid=[]
    for check in checks:
        try:
            access=hub.target(db,now,applicant["member"],check)
            require(access.native and access.enabled and access.permits("invoke",check["tool"]))
            row=org_app_results.saved(db,access.actor,check["request_id"])
            receipt=org_app_results._receipt(access,row)
            require(receipt["state"]=="succeeded" and receipt.get("effect")=="read"
                    and all(receipt[k]==check[k] for k in ("app","revision","tool","version","request_id")))
            if "source_stamp" in check:
                request={k:v for k,v in check.items() if k not in ("tool","version")}
                org_app_results._check_source(db,access,dict(action="check_source",**request),session)
            valid.append(check["request_id"])
        except (ValueError,PermissionError,KeyError,TypeError):
            continue
    return valid


def signed(service, request):
    """Consume the signed serial once. An app's own receipt governs an exact retry."""
    with store.database(service.swarm.db_path, write=True) as db:
        row, fields, request_id, signer = org_arrivals.application(db, request)
        require(fields["action"] == "apps" and row["identity"] and not row["sponsor"]
                and org_arrivals._state(db, row) == "placed")
        latest = placement(db, row["member"])
        require(latest and latest["id"] == row["id"])
        session = _Session(service, row["member"], lambda: True, fields=fields)
        data = fields["data"]
        if data.get("action") == "discover":
            from . import agent_history
            data, session.intent = agent_history.verify_intent(request)
        # The socket and HTTPS transports deliberately treat unsigned errors
        # as interruptions. Sign a definitive refusal for a bound DM so the
        # worker can retire this selection without starving later questions.
        guided = "owner_dm" in data
        if guided:
            db.execute("SAVEPOINT app_dm")
        try:
            result = session.begin(db, data)
            require(session.identity[0] == "agent:" + row["public_key"])
        except (PermissionError, ValueError):
            if not guided:
                raise
            db.execute("ROLLBACK TO app_dm")
            session.approval = None
            result = dict(held=True)
        if guided:
            db.execute("RELEASE app_dm")
        db.execute("UPDATE org_arrivals SET serial=%s WHERE id=%s", (fields["serial"], row["id"]))
    try:
        result = session.resolve(result)
    except (PermissionError, ValueError):
        if not guided:
            raise
        result = dict(held=True)
    return org_arrivals.reply(row, "placed", request_id, signer, result)
