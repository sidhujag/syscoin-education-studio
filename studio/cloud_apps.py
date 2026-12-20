"""Browser and independent worker entry points for the same Apps actions."""
from contextlib import contextmanager
from dataclasses import dataclass
import time

from . import app_discovery, org_app_chat, org_app_results, org_arrivals, org_store as store
from .org_apps import placement, require


@dataclass(frozen=True)
class _Lookup:
    data: dict
    listings: list

    def resolve(self, session):
        # Only public, authorized descriptions leave the original transaction.
        # Rebuild the visible list after encoding, even when the model is offline.
        scores = session.scores(self.listings, self.data["query"])
        with session.transaction() as (db, now, hub):
            require(not hub.unavailable, "Check the Apps connection.")
            return hub.catalog(db, now, session.actor, self.data, semantic=scores)


def _action(db, now, hub, actor, data):
    if hub.unavailable:
        raise store.Conflict("Check the Apps connection.")
    action = data.get("action")
    if action == "catalog":
        if data.get("query"):
            app_discovery.search([], data["query"], data.get("cursor", 0))
            return _Lookup(data, list(hub.listings(db, now, actor, data)))
        return hub.catalog(db, now, actor, data)
    if action == "preferences":
        return hub.preferences(db, now, actor, data)
    if action in ("preview", "shared", "share", "vote", "updates"):
        return org_app_chat.dispatch(db, now, hub, actor, data)
    return org_app_results.prepare(db, hub.target(db, now, actor, data), data)


class _Session:
    """Pin the original caller from admission to dispatch and disclosure."""
    def __init__(self, service, actor, authorize):
        if not actor or not getattr(service, "apps", None):
            raise PermissionError()
        self.service, self.actor, self.authorize = service, actor, authorize
        self.identity = None

    def begin(self, db, data):
        now, hub = int(time.time()), self.service.apps.read()
        self.identity, _ = hub.principal(db, now, self.actor)
        if not self.identity:
            raise PermissionError()
        return _action(db, now, hub, self.actor, data)

    @contextmanager
    def transaction(self, *, write=False, settlement=False):
        with store.database(self.service.swarm.db_path, write=write) as db:
            # A busy writer can outlast the session or a logout. Check under
            # the same lock as the reservation, before any tool is called.
            active = self.authorize()
            now, hub = int(time.time()), self.service.apps.read()
            if not active or hub.principal(db, now, self.actor)[0] != self.identity:
                if not settlement:
                    raise PermissionError()
                # Only a terminal disposition may still be saved.
                hub = None
            yield db, now, hub

    def resolve(self, result):
        return result.resolve(self) if isinstance(result, (_Lookup, org_app_results.Remote)) else result

    def scores(self, listings, query):
        if not listings or not query.strip() or app_discovery.exact(listings, query):
            return None
        # Reuse the local knowledge model and its loading lock. A text lookup
        # remains available if there's no encoder on this installation.
        try:
            from . import app_semantics
            index = getattr(self.service.swarm, "org_index", None)
            if index is None:
                from . import cloud_voice
                index = cloud_voice._voice_index()
            if index is not None:
                keys = ("id", "name", "provider", "title", "description", "revision", "version")
                public = [{k: row[k] for k in keys if k in row} for row in listings]
                return app_semantics.prepare(public, query, index)
        except Exception:
            return None


def portal(service, token, user, data):
    from . import cloud_people
    actor = "owner" if user.role == "owner" else cloud_people.actor(user, service)
    def active():
        return service.identity.validate(token) == user and int(time.time()) < user.expires_at
    session = _Session(service, actor, active)
    write = data.get("action") in ("preferences", "share", "vote")
    with store.database(service.swarm.db_path, write=write) as db:
        if not active():
            raise PermissionError()
        result = session.begin(db, data)
    return session.resolve(result)


def signed(service, request):
    """Consume the signed serial once. An app's own receipt governs an exact retry."""
    with store.database(service.swarm.db_path, write=True) as db:
        row, fields, request_id, signer = org_arrivals.application(db, request)
        require(fields["action"] == "apps" and row["identity"] and not row["sponsor"]
                and org_arrivals._state(db, row) == "placed")
        latest = placement(db, row["member"])
        require(latest and latest["id"] == row["id"])
        session = _Session(service, row["member"], lambda: True)
        result = session.begin(db, fields["data"])
        require(session.identity[0] == "agent:" + row["public_key"])
        db.execute("UPDATE org_arrivals SET serial=? WHERE id=?", (fields["serial"], row["id"]))
    return org_arrivals.reply(row, "placed", request_id, signer, session.resolve(result))
