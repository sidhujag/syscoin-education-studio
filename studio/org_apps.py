"""Workspace Apps directory. A listing, a grant and personal consent are separate."""
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import chain
import json
import os
from pathlib import Path
import re

from . import app_discovery, app_mcp, org_peer_access as seats, org_peer_resources, org_store as store
from .agent_store import digest
from .app_mcp import ConfigError

CHANGED = "Check the app, its current version and your access."
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
_PRINCIPAL = re.compile(r"owner|human-[a-f0-9]{32}|agent:[a-f0-9]{64}")
_REQUEST = re.compile(r"[a-zA-Z0-9_-]{16,80}")


def require(condition, message=CHANGED):
    if not condition:
        raise store.Conflict(message)


def request_id(data):
    value = data.get("request_id")
    if not isinstance(value, str) or not _REQUEST.fullmatch(value):
        raise ValueError("Choose a stable request ID.")
    return value


def fields(data, required="", optional=""):
    allowed = {"action", *required.split()}
    if not allowed <= data.keys() <= allowed.union(optional.split()):
        raise ValueError("Check the fields for this action.")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ConfigError("Remove repeated keys from the Apps file.")
    return result


@dataclass(frozen=True)
class Installation:
    profile: dict
    server: dict
    access: dict
    managed: bool = False
    coordinator: bool = False
    views: dict = field(default_factory=dict, repr=False)

    @classmethod
    def configured(cls, entry):
        if (not isinstance(entry, dict) or set(entry) - {"managed", "coordinator"} != {
                "id", "name", "provider", "description", "revision", "server", "access"}):
            raise ConfigError("entry must contain id, name, provider, description, revision, server and access.")
        managed, coordinator = entry.get("managed", False), entry.get("coordinator", False)
        if type(managed) is not bool or type(coordinator) is not bool or coordinator and not managed:
            raise ConfigError("managed and coordinator must be booleans. Delegate only managed apps.")
        profile = {k: entry[k] for k in ("id", "name", "provider", "description", "revision")}
        for key, value in profile.items():
            if (not isinstance(value, str) or not value.isprintable() or not value.strip()
                    or len(value) > (600 if key == "description" else 128)):
                raise ConfigError(f"{key} needs nonempty printable text within the field limit.")
        server, grants = entry["server"], entry["access"]
        if not _ID.fullmatch(entry["id"]):
            raise ConfigError("id must be a short identifier starting with a letter or digit.")
        if not isinstance(server, dict) or not isinstance(grants, dict):
            raise ConfigError("server and access must be objects.")
        try:
            app_mcp.resource_map(server)
        except ValueError:
            raise ConfigError("server.resources needs short aliases and unique fixed URIs.") from None
        views = app_mcp.view_map(server)
        for index, (principal, grant) in enumerate(grants.items()):
            if (not _PRINCIPAL.fullmatch(principal) or not isinstance(grant, dict)
                    or grant.keys() - {"invoke", "present", "subscribe", "revision"}
                    or type(grant.get("subscribe", False)) is not bool
                    or not isinstance(grant.get("revision", ""), str)):
                raise ConfigError(f"access[{index}] needs a valid principal and grant fields.")
            for op in ("invoke", "present"):
                names = grant.get(op, [])
                if not isinstance(names, list) or not all(isinstance(v, str) and 0 < len(v) <= 128 for v in names):
                    raise ConfigError(f"access[{index}].{op} needs a list of operation names.")
            if set(grant.get("present", [])) - set(grant.get("invoke", [])):
                raise ConfigError(f"access[{index}].present must include only operations listed in invoke.")
        # Curation authority can change independently of installed access.
        profile["revision"] = digest([profile, server, grants] if managed else [profile, server])
        return cls(profile, server, grants, managed, coordinator, views)


class Hub:
    """Only deployment configuration can name a process, endpoint or credential."""
    def __init__(self, path="", *, owner="", native=()):
        self.path = Path(path) if path else None
        if self.path and not self.path.is_absolute():
            raise ValueError("Use an absolute Apps configuration path.")
        self.owner = digest(["owner", owner])
        self.native = {app.id: app for app in native}
        self._cache = None, None

    def parse(self, source, *, preflight=False):
        """One parser for the live directory and the local configuration check."""
        raw = json.load(source, object_pairs_hook=_unique)
        if (not isinstance(raw, dict) or set(raw) != {"installations"}
                or not isinstance(raw["installations"], list)):
            raise ConfigError("Use one object containing an installations array.")
        items, visible = {}, {}
        for index, row in enumerate(raw["installations"]):
            try:
                app = Installation.configured(row)
                name = app.profile["id"]
                if name in items or name in self.native:
                    raise ConfigError("id duplicates an installation or built-in.")
                if preflight:
                    app_mcp.endpoint(app.server, preflight=True)
            except ConfigError as error:
                raise ConfigError(f"installations[{index}].{error}") from None
            items[name] = app
            for principal in app.access:
                visible.setdefault(principal, []).append(name)
        return items, visible, digest(raw)

    def read(self):
        # Cache the parsed file, never a viewer's access. Re-open at each
        # authority boundary so an atomic replacement takes effect at once.
        if not self.path:
            return Directory(self.owner, {}, {}, "")
        try:
            with self.path.open("rb") as source:
                st = os.fstat(source.fileno())
                stamp = (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)
                previous, saved = self._cache
                if stamp == previous:
                    return Directory(self.owner, *saved)
                saved = self.parse(source)
            self._cache = stamp, saved
            return Directory(self.owner, *saved)
        except (ValueError, TypeError, OSError, RecursionError, OverflowError):
            # Missing or broken config must never break ordinary chat or retain
            # a stale installation. The client can retry after operator repair.
            return Directory(self.owner, {}, {}, "", unavailable=True)


@dataclass(frozen=True)
class Access:
    install: Installation
    actor: str
    scope: tuple
    allowed: dict
    prefs: dict
    native: object = None

    def permits(self, kind, tool=None):
        names = self.allowed.get(kind, [])
        return bool(names) if tool is None else tool in names

    @cached_property
    def presentable(self):
        """Operations eligible to supply evidence for an owner reply."""
        if self.native:
            return {name for name, tool in self.native.tools.items() if tool.readable}
        return set(self.allowed.get("present", ()))

    @cached_property
    def binding(self):
        # A directory can contain thousands of unused listings. Hash the
        # binding only to check a saved preference, grant or receipt.
        return digest(self.scope)

    @cached_property
    def preference_stamp(self):
        # A personal choice belongs to this exact caller, installation and
        # grant. Keep the shared installation revision independent of it.
        return digest(["app-preferences-v1", self.binding])

    @property
    def enabled(self):
        return bool(self.prefs["enabled"])

    @property
    def authority(self):
        return self.binding, self.prefs["epoch"]

    @cached_property
    def view_stamp(self):
        # A private result can stay on screen through a Pin or Follow. A new
        # grant, even after a quick off/on cycle, is a different view.
        tools = [(name, tool.revision, tool.scope) for name, tool in self.native.tools.items()]
        return digest([self.authority, tools])

    def profile(self, tool=None, *, preference=True):
        item = dict(self.install.profile, enabled=self.enabled, pinned=bool(self.prefs["pinned"]),
                    subscribed=bool(self.prefs["subscribed"]),
                    permissions=dict(invoke=self.permits("invoke", tool),
                                     present=self.permits("present", tool),
                                     subscribe=self.permits("subscribe")))
        if self.native and self.enabled and self.actor == "owner":
            item["view_stamp"] = self.view_stamp
        if preference and not self.native and tool is None:
            item["preference_stamp"] = self.preference_stamp
        return item


def placement(db, actor):
    return db.execute("""SELECT * FROM org_arrivals
        WHERE member=%s AND state='placed' AND sponsor='' ORDER BY id DESC LIMIT 1""", (actor,)).fetchone()


def _identity(db, now, actor, owner, *, local=False, ctx=None, shared=None):
    if actor == "owner":
        return actor, owner
    if actor.startswith("human-"):
        if seats.installed(db, "org_people_channels"):
            row = db.execute("""SELECT id,address FROM org_people WHERE id=%s AND EXISTS
                (SELECT 1 FROM org_people_channels WHERE person=org_people.id)""", (actor,)).fetchone()
            if row:
                return actor, digest(tuple(row))
        return None
    # The signed ingress already read the current placement under this lock.
    # Card readers and background jobs have no authenticated Apps context.
    if ctx:
        row = ctx.row if ctx.placed else None
    else:
        row = placement(db, actor) if seats.installed(db, "org_arrivals") else None
    if not row:
        return None
    binding = [actor, row["reference"]]
    if not local:
        # An installation preview may already hold the current roster in the
        # same transaction. It still binds each actor's exact service grant.
        if shared is not None and (ctx or shared.db is not db or shared.now!=now
                                  or not shared.owner or not db.in_transaction):
            raise ValueError("Use the current installation audience.")
        scope = shared if shared is not None else ctx.shared if ctx else org_peer_resources._scope(db, now, actor)
        grant = org_peer_resources._token(db, scope, "services", actor=actor)
        if not grant:
            return None
        binding.append(grant)
    return "agent:" + row["public_key"], digest(binding)


def install(db):
    db.execute("""CREATE TABLE org_app_preferences(
        actor TEXT NOT NULL, app TEXT NOT NULL, binding TEXT NOT NULL, epoch BIGINT NOT NULL,
        enabled INTEGER NOT NULL, pinned INTEGER NOT NULL, subscribed INTEGER NOT NULL, floor BIGINT NOT NULL,
        PRIMARY KEY(actor,app))""")


_DEFAULT = dict(epoch=0, enabled=0, pinned=0, subscribed=0, floor=0)


def availability(db, actor, name):
    """Built-in background work also checks its original grant and identity."""
    if seats.installed(db, "org_app_preferences"):
        row = db.execute("SELECT enabled,epoch FROM org_app_preferences WHERE actor=%s AND app=%s",
                         (actor, name)).fetchone()
        if row:
            return row["epoch"] if row["enabled"] else None
    return 0


def _preferences(db, actor):
    return {r["app"]: dict(r) for r in db.execute(
        "SELECT * FROM org_app_preferences WHERE actor=%s", (actor,))}


def owner_preferences_stamp(db):
    """Built-in-only workspaces have no external catalog or cards to scan."""
    if seats.installed(db, "org_app_preferences") and (rows := _preferences(db, "owner")):
        return digest(rows)


class Directory:
    """One transaction's view, with one lookup per principal, not per card."""
    def __init__(self, owner, items, visible, stamp, *, unavailable=False):
        self.owner, self.items, self.unavailable = owner, items, unavailable
        self.visible, self._stamp = visible, stamp
        self._principals = {}
        self.view_sources = {}
        self.context = None
        self.native = {}
        self._offers = {}
        self._installations = None

    def installations(self, db):
        if self._installations is None:
            from . import app_directory
            self._installations = app_directory.Installations(db, self)
        return self._installations

    def card_revisions(self, db):
        """Current installations that can still back a published app card."""
        return {app: item.profile["revision"] for app, item in self.installations(db).active.items()}

    def attach(self, ctx, registry):
        # Only the authenticated Apps endpoint can resolve built-in handlers.
        # Rendering chat cards never constructs a tool or checks a provider.
        self.context, self.native = ctx, registry
        self._subject = _identity(ctx.db, ctx.now, ctx.actor, self.owner, local=True, ctx=ctx)
        return self._subject

    def local(self, actor):
        return self.context is not None and self.context.actor == actor

    def principal(self, db, now, actor):
        if actor not in self._principals:
            ctx = self.context if self.local(actor) else None
            identity = _identity(db, now, actor, self.owner, ctx=ctx)
            rows = {}
            if (identity or self.local(actor)) and self.installations(db).preferences:
                rows = _preferences(db, actor)
            self._principals[actor] = identity, rows
        return self._principals[actor]

    def access(self, db, now, actor, app):
        if not isinstance(app, str):
            return None
        identity, prefs = self.principal(db, now, actor)
        offer = None
        if app in self.native:
            if not self.local(actor) or not self._subject:
                return None
            from .app_native import Offered
            if app not in self._offers:
                self._offers[app] = Offered.current(self.native[app], self.context)
            offer = self._offers[app]
            if not offer:
                return None
            item = Installation(offer.app.profile(self.context), {}, {})
            scope = (self._subject, app, item.profile["revision"])
            grant = dict(invoke=tuple(offer.tools), subscribe=bool(offer.app.changes))
        else:
            item = self.installations(db).active.get(app)
            if not item:
                return None
            if not identity or identity[0] not in item.access:
                return None
            grant = item.access[identity[0]]
            scope = (identity, item.profile["revision"], grant)
        row = prefs.get(app)
        if not row or row["binding"] != digest(scope):
            # Native opt-out survives a revision. Pins and subscriptions do not.
            opt_in = row["enabled"] if row else 1
            row = dict(_DEFAULT, enabled=opt_in) if offer else _DEFAULT
        return Access(item, actor, scope, grant, row, offer)

    def target(self, db, now, actor, data):
        access = self.access(db, now, actor, data.get("app"))
        require(access and access.install.profile["revision"] == data.get("revision"))
        return access

    def viewer(self, db, now, actor, app, *, tool=None):
        if access := self.access(db, now, actor, app):
            return access.profile(tool)

    def policy(self, db, now, actor):
        identity, prefs = self.principal(db, now, actor)
        stamp = self.installations(db).stamp
        return digest([self._stamp, identity, prefs] + ([stamp] if stamp else []))

    def subscriptions(self, db, now, actor):
        _, prefs = self.principal(db, now, actor)
        return {app: r["floor"] for app, r in prefs.items()
                if r["subscribed"] and (item := self.access(db, now, actor, app))
                and item.enabled and item.permits("subscribe")}

    def listings(self, db, now, actor, data, *, describe=False, guided=False):
        fields(data, optional="query filter cursor")
        kind = data.get("filter", "all")
        if kind not in ("all", "pinned", "enabled", "subscribed"):
            raise ValueError("Choose an Apps filter.")
        identity, prefs = self.principal(db, now, actor)
        require(identity or self.local(actor))
        names = self.visible.get(identity[0], ()) if identity else ()
        for name in chain(names, self.native if self.local(actor) else ()):
            # A built-in can be enabled before its first personal preference.
            default = kind == "enabled" and name in self.native
            if kind != "all" and not prefs.get(name, {}).get(kind, default):
                continue
            access = self.access(db, now, actor, name)
            if not access:
                continue
            # Ranking needs public text and flags, not every candidate's
            # personal preference witness. Stamp only the returned page.
            profile = access.profile(preference=False)
            if kind != "all" and not profile[kind]:
                continue
            operations = () if access.native and not access.enabled else access.allowed.get("invoke", ())
            if guided:
                if not access.enabled or not (access.presentable or access.permits("subscribe")):
                    continue
                operations = tuple(name for name in operations if name in access.presentable)
            if describe and access.native and access.enabled:
                profile["_tools"] = [access.native.tools[name].describe() for name in operations]
            yield dict(profile, _operations=operations)

    def following(self, db, now, actor):
        _, prefs = self.principal(db, now, actor)
        for name, row in prefs.items():
            if name in self.native and row["subscribed"]:
                item = self.access(db, now, actor, name)
                if item and item.enabled and item.permits("subscribe") and item.prefs["subscribed"]:
                    yield item

    def preference_stamps(self, db, now, actor, apps):
        """Enrich only the exact current actor's selected app metadata."""
        stamps = {}
        for profile in apps:
            if profile.get("native"):
                continue
            name = profile["id"]
            if name not in stamps and (access := self.access(db, now, actor, name)):
                stamps[name] = access.preference_stamp
            if name in stamps:
                profile["preference_stamp"] = stamps[name]

    def catalog(self, db, now, actor, data, *, semantic=None, guided=False):
        page = app_discovery.search(self.listings(db, now, actor, data, guided=guided), data.get("query", ""),
                                    data.get("cursor", 0), semantic=semantic)
        # The full list remains searchable and paginated via filter=pinned.
        identity, prefs = self.principal(db, now, actor)
        pins = [item.profile(preference=False) for app, row in prefs.items() if row["pinned"]
                and (item := self.access(db, now, actor, app)) and item.prefs["pinned"]][:12]
        # A pin can also appear on this page. Compute one witness per
        # returned installation, after both bounded projections are chosen.
        self.preference_stamps(db, now, actor, chain(page["items"], pins))
        if self.local(actor) and (self.native or (identity and self.visible.get(identity[0]))):
            page["discover"] = True
            if any(self.following(db, now, actor)):
                page["following"] = True
        from . import app_directory
        if app_directory.eligible(db, self, actor):
            page["manage"] = True
        return dict(page, pins=pins)

    def preferences(self, db, now, actor, data):
        fields(data, "app revision", "enabled pinned subscribed from_event preference_stamp")
        item = self.target(db, now, actor, data)
        patch = {k: data[k] for k in ("enabled", "pinned", "subscribed") if k in data}
        if not patch or not all(type(v) is bool for v in patch.values()):
            raise ValueError("Choose which personal setting to change.")
        if item.native:
            require("preference_stamp" not in data)
        else:
            # Every personal choice belongs to the exact reviewed grant.
            require(data.get("preference_stamp") == item.preference_stamp,
                    "App access changed. Refresh Apps before changing this setting.")
        if "from_event" in data:
            from . import org_app_chat
            require(patch == {"enabled": True})
            org_app_chat.check_enable(db, now, self, actor, data)
        old = item.prefs
        state = dict(old, **patch)
        if not state["enabled"]:
            require(not patch.get("pinned") and not patch.get("subscribed"), "Enable this app first.")
            state.update(pinned=False, subscribed=False)
        if state["subscribed"]:
            require(item.permits("subscribe"))
        if state["subscribed"] and not old["subscribed"] and seats.installed(db, "org_app_cards"):
            state["floor"] = db.execute("SELECT coalesce(max(seq),0) FROM org_app_cards").fetchone()[0]
        prior = self._principals[actor][1].get(data["app"], _DEFAULT)
        rebound = "binding" in prior and prior["binding"] != item.binding
        epoch = prior["epoch"] + int(rebound or item.enabled != bool(state["enabled"]))
        if state["subscribed"] != old["subscribed"]:
            from . import app_native
            app_native.follow(db, replace(item, prefs=dict(state, epoch=epoch)), state["subscribed"])
        db.execute("""INSERT INTO org_app_preferences VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(actor,app) DO UPDATE SET binding=excluded.binding,epoch=excluded.epoch,
                   enabled=excluded.enabled,pinned=excluded.pinned,subscribed=excluded.subscribed,floor=excluded.floor""",
                   (actor, data["app"], item.binding, epoch, int(state["enabled"]), int(state["pinned"]),
                    int(state["subscribed"]), state["floor"]))
        self.installations(db).preferences = True
        del self._principals[actor]
        return dict(item=self.viewer(db, now, actor, data["app"]))

    def card_source(self, db, now, actor, app, revision, source, *, published=False):
        from . import org_app_forms, org_app_results
        access = self.access(db, now, actor, app)
        if not access or access.install.profile["revision"] != revision or not (published or access.enabled):
            return None
        if source.startswith("form:"):
            # A blank form points at an exact operation. No provider read,
            # inputs, private receipt or capability travels with it.
            if access.native or not access.enabled:
                return None
            match = org_app_forms.parse(db, access, source, published)
            if not match:
                return None
            version, tool, title = match
            if (not tool.isprintable() or not tool.strip() or not access.permits("invoke", tool)
                    or not access.permits("present", tool)):
                return None
            profile = access.install.profile
            return dict(form=True, name=profile["name"], provider=profile["provider"], tool=tool,
                        version=version, summary=title or "Form · " + tool, authority=access.authority)
        row = org_app_results.saved(db, actor, source)
        if (row and row["binding"] == access.binding and row["app"] == app and row["state"] == "succeeded"
                and access.permits("present", row["tool"])):
            # Retain the checked receipt version for this read only. Neither the
            # render permission nor the provider resource belongs in the published result.
            if published and access.enabled and row["tool"] in access.install.views:
                self.view_sources[actor, source] = (access.authority, row["version"])
            profile = access.install.profile
            return dict(name=profile["name"], provider=profile["provider"], tool=row["tool"],
                        summary=row["summary"], data=json.loads(row["data"]), updated=row["updated"])
        return None
