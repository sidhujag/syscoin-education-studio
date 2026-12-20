"""Browser and independent worker entry points for the same Apps actions."""
from contextlib import contextmanager
from dataclasses import dataclass
import time

from . import app_discovery, app_native, org_app_chat, org_app_results, org_arrivals, org_store as store
from .org_apps import owner_preferences_stamp, placement, require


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
            page = hub.catalog(db, now, session.actor, self.data, semantic=scores)
            if progress:
                page.update(progress)
            return page


def _listings(hub):
    ctx = hub.context
    return hub.listings(ctx.db, ctx.now, ctx.actor, {"action": "catalog"}, describe=True)


@dataclass(frozen=True)
class _Find:
    plan: object

    def resolve(self, session):
        progress = {}
        scores = self.plan.score(session.index(), progress=progress) if self.plan.metadata is not None else None
        with session.transaction(write=bool(self.plan.intent)) as (_, _, hub):
            page = self.plan.finish(hub.context, _listings(hub), scores)
            if not self.plan.cursor:
                page.update(progress)
            return page


def _action(db, now, hub, actor, data, session=None):
    if hub.unavailable and not hub.native:
        raise store.Conflict("Check the Apps connection.")
    action = data.get("action")
    if action in ("managed", "install_preview", "install_change"):
        from . import app_directory
        return app_directory.dispatch(db, now, hub, actor, data, session)
    if action == "discover" and hub.context:
        from . import app_search
        plan = app_search.prepare(hub.context, data, _listings(hub), intent=session.intent)
        return _Find(plan)
    if action in ("changes", "acknowledge") and hub.context:
        return app_native.changes(hub.context, hub, data)
    if action == "catalog":
        if data.get("query"):
            app_discovery.search([], data["query"], data.get("cursor", 0))
            return _Lookup(data, list(hub.listings(db, now, actor, data)))
        return hub.catalog(db, now, actor, data)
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
            page = org_app_chat.dispatch(db, now, hub, actor, data)
        if action == "updates" and any(hub.following(db, now, actor)):
            page["following"] = True
        return page
    return org_app_results.prepare(db, hub.target(db, now, actor, data), data, session=session)


class _Session:
    """Pin the original caller from admission to dispatch and disclosure."""
    def __init__(self, service, actor, authorize, *, fresh=None, fields=None):
        if not actor or not getattr(service, "apps", None):
            raise PermissionError()
        self.service, self.actor, self.authorize = service, actor, authorize
        self.fresh, self.fields, self.intent = fresh, fields, None
        self.controls = False
        self.identity = None

    def attach(self, db, now, hub):
        if not self.service.apps.native:
            return hub.principal(db, now, self.actor)[0]
        row = None
        if self.fields:
            row = placement(db, self.actor)
            if (not row or row["reference"] != self.fields["reference"]
                    or org_arrivals._state(db, row) != "placed"):
                return None
        ctx = app_native.Context(db, now, self.actor, self.service, row,
                                 getattr(self.service.config, "deployment", ""))
        return hub.attach(ctx, self.service.apps.native)

    def begin(self, db, data):
        now, hub = int(time.time()), self.service.apps.read()
        self.identity = self.attach(db, now, hub)
        if not self.identity:
            raise PermissionError()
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
            yield db, now, hub

    def resolve(self, result):
        return result.resolve(self) if isinstance(result, (_Lookup, _Find, org_app_results.Remote)) else result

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


@contextmanager
def _controls(session, app):
    if not app or not app.controls or session.actor != "owner":
        yield
        return
    with session.service.pool.connection() as pg:
        pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_controls'))")
        session.controls = True
        yield


def portal(service, token, user, data):
    from . import cloud_people
    actor = "owner" if user.role == "owner" else cloud_people.actor(user, service)
    def active():
        return service.identity.validate(token) == user and int(time.time()) < user.expires_at
    def fresh():
        return service.identity.validate(token, fresh=True) == user and int(time.time()) < user.expires_at
    session = _Session(service, actor, active, fresh=fresh)
    call = None
    if data.get("action") == "call" and isinstance(data.get("app"), str):
        call = service.apps.native.get(data["app"])
    write = bool(call) or data.get("action") in (
        "preferences", "share", "vote", "acknowledge", "install_change", "cancel_pending")
    with _controls(session, call), store.database(service.swarm.db_path, write=write) as db:
        if not active():
            raise PermissionError()
        result = session.begin(db, data)
        # Bind a private view to the same settings snapshot as the read.
        # A poll can first observe a previous change after the view opens.
        if call and actor == "owner" and not service.apps.path:
            if stamp := owner_preferences_stamp(db):
                result["app_revision"] = stamp
    return session.resolve(result)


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
        result = session.begin(db, data)
        require(session.identity[0] == "agent:" + row["public_key"])
        db.execute("UPDATE org_arrivals SET serial=? WHERE id=?", (fields["serial"], row["id"]))
    return org_arrivals.reply(row, "placed", request_id, signer, session.resolve(result))
