"""Shared availability for operator-curated services. No grants or provider I/O."""

from . import org_roster
from dataclasses import replace
from secrets import token_hex

from . import org_apps, org_peer_access as seats
from .agent_store import digest, encode
from .org_apps import fields, request_id, require


class Installations:
    """One transaction snapshot for the whole catalog, including chat rendering."""
    def __init__(self, db, hub):
        # Fold the journal check into the existing preferences existence query.
        tables = {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='table'
            AND name IN ('org_app_preferences','org_app_installations')""")}
        self.preferences = "org_app_preferences" in tables
        self.journal = "org_app_installations" in tables
        self.latest = {}
        if hub.items and self.journal:
            # A current configured ID needs only its newest exact journal row.
            # Removed installations retain their original request receipts.
            self.latest = {r["app"]: r for r in db.execute("""
                SELECT i.app,i.policy,i.installed,i.epoch FROM json_each(?) k
                JOIN org_app_installations i ON i.id=(SELECT max(id) FROM org_app_installations WHERE app=k.value)""",
                (encode(list(hub.items)),))}
        self.active = {}
        for app, item in hub.items.items():
            row = self.latest.get(app)
            if row is None:
                if not item.managed:
                    self.active[app] = item
            elif item.managed and row["installed"] and row["policy"] == item.profile["revision"]:
                revision = digest([row["policy"], row["epoch"]])
                self.active[app] = replace(item, profile=dict(item.profile, revision=revision))
            # A previously managed ID cannot bypass its removal by dropping a flag.
        self.stamp = {app: row["epoch"] for app, row in self.latest.items()}


def _curator(db, hub, actor):
    if actor == "owner":
        return hub.owner
    if actor == org_roster.coordinator(db) and hub.local(actor) and hub.context.agent:
        from . import org_peer_dialogue
        row = org_apps.placement(db, actor)
        if (row and row["id"] == hub.context.row["id"] and row["reference"] == hub.context.row["reference"]
                and org_peer_dialogue._coordinator(db, actor)):
            return digest([actor, row["reference"], row["public_key"]])
    return None


def _choices(hub, actor):
    return (item for item in hub.items.values()
            if item.managed and (actor == "owner" or item.coordinator))


def eligible(db, hub, actor):
    return any(_choices(hub, actor)) and bool(_curator(db, hub, actor))


def _summary(item, active):
    # Expose the kinds of permission the installation supports, never per-person settings.
    permissions = {key: any(grant.get(key) for grant in item.access.values())
                   for key in ("invoke", "present", "subscribe")}
    public = {key: item.profile[key] for key in ("id", "name", "description", "provider")}
    return dict(public, installed=public["id"] in active, permissions=permissions)


def _audience(db, now, hub, item):
    # Use the same test as the actual catalog. Never query personal preferences.
    actors = {key for key in item.access if not key.startswith("agent:")}
    keys = [key.removeprefix("agent:") for key in item.access if key.startswith("agent:")]
    shared = None
    if keys and seats.installed(db, "org_arrivals"):
        # Only current members can receive a service grant. Seek configured
        # signing keys in that roster, not all retained placements.
        targets = {r[0] for r in db.execute(f"""SELECT a.member FROM {org_roster.active_source(db,'m')}
            JOIN org_arrivals a ON a.member=m.id WHERE m.active=1 AND a.state='placed' AND a.sponsor=''
            AND a.public_key IN (SELECT value FROM json_each(?))""", (encode(keys),))}
        actors.update(targets)
        if targets and db.in_transaction and seats.active(db):
            shared = seats.Scope(db, now, "owner", owner=True)
    return sorted({who for actor in actors if (who := org_apps._identity(db, now, actor, hub.owner, shared=shared))
                   and who[0] in item.access})


def _receipt(row):
    return dict(receipt=dict(app=row["app"], installed=bool(row["installed"]),
                             request_id=row["request"], updated=row["updated"]))


def dispatch(db, now, hub, actor, data, session):
    """The authenticated Apps entry point holds the workspace writer for install_change."""
    curator = _curator(db, hub, actor)
    allowed = {v.profile["id"]: v for v in _choices(hub, actor)}
    if not curator or not allowed or not session or actor != session.actor:
        raise PermissionError()
    state = hub.installations(db)
    action = data.get("action")
    if action == "managed":
        fields(data)
        return dict(items=[_summary(item, state.active) for item in allowed.values()])

    change = action == "install_change"
    require(change or action == "install_preview")
    fields(data, "app installed preview request_id" if change else "app installed")
    app, desired = data["app"], data["installed"]
    require(isinstance(app, str) and app in allowed and type(desired) is bool)
    item = allowed[app]
    if change:
        request = request_id(data)
        if actor == "owner" and not session.fresh():
            from .app_native import ConfirmAccount
            raise ConfirmAccount()
        if state.journal:
            prior = db.execute("""SELECT * FROM org_app_installations WHERE curator=? AND request=?""",
                               (curator, request)).fetchone()
            if prior:
                require(prior["checksum"] == digest(data), "Choose a new request ID.")
                return _receipt(prior)

    require((app in state.active) != desired, "Refresh the shared app list.")
    policy = item.profile["revision"]
    audience = _audience(db, now, hub, item)
    preview = digest([curator, app, policy, item.coordinator, state.stamp.get(app), desired, audience])
    if not change:
        return dict(item=_summary(item, state.active), installed=desired,
                    affected=len(audience), preview=preview)

    # The deployment file can be replaced while the owner confirms a change.
    current = session.service.apps.read().items.get(app)
    require(data["preview"] == preview and current and current.managed
            and current.coordinator == item.coordinator and current.profile["revision"] == policy,
            "Review the current installation and its audience again.")
    if actor == "owner":
        session.requires_fresh = True
    db.execute("""CREATE TABLE IF NOT EXISTS org_app_installations(
        id INTEGER PRIMARY KEY, app TEXT NOT NULL, policy TEXT NOT NULL, installed INTEGER NOT NULL,
        epoch TEXT NOT NULL, curator TEXT NOT NULL, request TEXT NOT NULL, checksum TEXT NOT NULL,
        updated INTEGER NOT NULL, UNIQUE(curator,request))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_app_latest ON org_app_installations(app,id)")
    db.execute("""INSERT INTO org_app_installations(app,policy,installed,epoch,curator,request,checksum,updated)
        VALUES(?,?,?,?,?,?,?,?)""", (app, policy, desired, token_hex(16), curator, request, digest(data), now))
    hub._installations = None
    return _receipt(dict(app=app, installed=desired, request=request, updated=now))
