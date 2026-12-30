"""Trusted Studio adapters. Describing a tool never runs it."""
from dataclasses import dataclass, field, replace
from functools import cached_property
from secrets import token_hex

from . import agent_apps, agent_arrival, app_mcp
from .agent_store import digest, encode
from .org_apps import require


def registry():
    """The only Studio-owned app imports. Outside services use MCP."""
    from . import app_knowledge, app_meet, app_resources
    return app_knowledge.APP, app_meet.APP, *app_resources.APPS


@dataclass(frozen=True)
class Context:
    db: object
    now: int
    actor: str
    service: object = field(default=None, repr=False)
    row: object = field(default=None, repr=False)
    deployment: str = ""
    request_id: str = ""
    signed: dict | None = field(default=None, repr=False)

    @property
    def owner(self):
        return self.actor == "owner"

    @property
    def human(self):
        return self.actor.startswith("human-")

    @property
    def agent(self):
        return self.row is not None and not self.owner and not self.human

    @cached_property
    def placed(self):
        from . import org_arrivals
        return (self.agent and not self.row["sponsor"] and self.actor == self.row["member"]
                and org_arrivals._state(self.db, self.row) == "placed")

    def same_placement(self):
        """Check the saved identity again at a private Meet read."""
        from .org_apps import placement
        current = self.placed and placement(self.db, self.actor)
        return bool(current and current["id"] == self.row["id"] and current["reference"] == self.row["reference"])

    @cached_property
    def shared(self):
        # An Apps context lasts one transaction. Never carry roster or grant
        # decisions over a provider call, a new request, or an answer check.
        from . import org_peer_resources
        return org_peer_resources._scope(self.db, self.now, self.actor) if self.placed else None


@dataclass(frozen=True)
class Action:
    """An optional route from a current private answer to another operation."""
    tool: str
    label: str
    target: str
    arguments: dict
    row: int | None = field(default=None, kw_only=True)
    group: str = field(default="items", kw_only=True)


@dataclass(frozen=True)
class Reply:
    summary: str
    data: dict
    actions: tuple = field(default=(), kw_only=True)
    timestamps: tuple = field(default=(), kw_only=True)
    # Only for a guided reply. Supply opaque row references and hashes, never
    # inputs or private content. The default binds the whole data projection.
    sources: tuple | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    handler: object
    inputs: dict = field(default_factory=dict, kw_only=True)
    required: tuple = field(default=(), kw_only=True)
    write: bool = field(default=False, kw_only=True)
    fresh: bool = field(default=False, kw_only=True)
    controls: bool = field(default=False, kw_only=True)
    channel: str = field(default="", kw_only=True)
    command: str = field(default="", kw_only=True)
    operation: bool = field(default=False, kw_only=True)
    revision: str = field(default="1", kw_only=True)
    scope: str = field(default="", kw_only=True)
    # Optional read-only projection over the current transaction. Describing
    # this tool never calls it. No service or model work during revalidation.
    recheck: object = field(default=None, kw_only=True)

    @property
    def readable(self):
        return not (self.write or self.fresh or self.operation)

    def describe(self):
        schema = dict(type="object", properties=self.inputs, required=list(self.required),
                      additionalProperties=False)
        row = dict(name=self.name, title=self.title, description=self.description, inputSchema=schema,
                   native=True, present=False, fresh=self.fresh, effect="change" if self.write else "read")
        if self.channel:
            row["protocol"] = dict(channel=self.channel, command=self.command, operation=self.operation)
        # Presentation-only member picker hints must not invalidate a saved
        # native operation receipt. Everything else remains version-bound.
        semantic = dict(row, inputSchema=dict(schema, properties={
            name: {key: value for key, value in field.items() if key != "x-studio-picker"}
            for name, field in self.inputs.items()
        }))
        return dict(row, version=digest([semantic, self.revision, self.scope]))


@dataclass(frozen=True)
class App:
    id: str
    name: str
    description: str
    offer: object
    revision: str = field(default="1", kw_only=True)
    changes: object = field(default=None, kw_only=True)
    controls: bool = field(default=False, kw_only=True)
    off_notice: object = field(default=None, kw_only=True)

    def profile(self, ctx=None):
        item = dict(id=self.id, name=self.name, provider="Studio", description=self.description,
                    native=True, revision=digest([self.id, self.revision]))
        if ctx and self.off_notice and (notice := self.off_notice(ctx)):
            item["off_label"], item["off_notice"] = notice
        return item


@dataclass(frozen=True)
class Offered:
    """A projection for a single authenticated caller in the current transaction."""
    app: App
    context: Context
    tools: dict

    @classmethod
    def current(cls, app, ctx):
        choices = {tool.name: tool for tool in app.offer(ctx)}
        if choices:
            return cls(app, ctx, choices)

    def listings(self):
        return [tool.describe() for tool in self.tools.values()]

    def private_view(self, reply):
        """Return navigation only on the immediate answer. The next call rechecks access."""
        result = dict(summary=reply.summary, data=reply.data)
        if reply.timestamps:
            result["timestamps"] = list(reply.timestamps)
        tools, choices = {}, []
        for action in reply.actions[:64]:
            tool = self.tools.get(action.tool)
            if not tool or "confirm" in action.arguments or action.arguments.keys() - tool.inputs.keys():
                continue
            if tool.name not in tools:
                description = tool.describe()
                tools[tool.name] = {k: value for k, value in description.items()
                                    if k in ("name", "title", "version", "effect", "fresh", "protocol")}
            choice = dict(tool=tools[tool.name], label=action.label, target=action.target,
                          arguments=action.arguments)
            if action.row is not None:
                rows = reply.data.get(action.group)
                if not isinstance(rows, list) or not 0 <= action.row < len(rows):
                    continue
                choice.update(row=action.row, group=action.group)
            choices.append(choice)
        if choices and len(encode(choices).encode()) <= 40 * 1024:
            result["actions"] = choices
        return result

    def selected(self, data):
        tool = self.tools.get(data["tool"])
        description = tool and tool.describe()
        require(description and description["version"] == data["version"])
        return description

    def execute(self, data, session):
        description = self.selected(data)
        tool = self.tools[data["tool"]]
        require(not tool.controls or session.controls)
        ctx = replace(self.context, request_id=data["request_id"])
        if tool.fresh:
            require(ctx.owner)
            if not session.fresh():
                raise ConfirmAccount()
            session.requires_fresh = True
        args = data["arguments"]
        app_mcp._validate(description, args)
        if tool.channel:
            require(ctx.agent and description["protocol"] == data.get("protocol"))
            # Keep the original signed domain proof for its actual consumer.
            # Never let the server manufacture a worker operation or store a query.
            fields = agent_apps.domain(session.fields)
            packet = dict(fields, signature=data.get("proof"))
            agent_arrival._verify(ctx.row["public_key"], b"request", packet)
            ctx = replace(ctx, signed=packet)
        else:
            require(not {"protocol", "proof", "operator"}.intersection(data))
        result = tool.handler(ctx, args)
        if (not isinstance(result, Reply) or not isinstance(result.data, dict)
                or not isinstance(result.summary, str) or not result.summary.strip()
                or len(encode([result.summary, result.data]).encode()) > 32768):
            raise ValueError("Choose a smaller result page.")
        return result


class ConfirmAccount(PermissionError):
    """Require the same fresh owner session as the original action."""


def _stamp(access, subscription):
    adapter = access.native
    current = adapter.app.changes(adapter.context)
    if current is not None:
        return digest([access.authority, subscription, current])


def install(db):
    db.execute("""CREATE TABLE org_app_follows(
        actor TEXT, app TEXT, subscription TEXT NOT NULL, stamp TEXT NOT NULL,
        PRIMARY KEY(actor,app))""")


def follow(db, access, subscribe):
    """Baseline a view. Retain a worker's change token even after an unfollow."""
    worker = access.actor != "owner" and not access.actor.startswith("human-")
    if not access.native and not worker:
        return
    key = (access.actor, access.install.profile["id"])
    if subscribe and access.native:
        # Acknowledgements for a former subscription must not clear a new
        # notice even if its source has returned to the exact same value.
        subscription = token_hex(16)
        stamp = _stamp(access, subscription)
        require(stamp, "Reconnect the app to follow its updates.")
        db.execute("INSERT INTO org_app_follows VALUES(%s,%s,%s,%s) ON CONFLICT(actor,app) DO UPDATE SET subscription=excluded.subscription,stamp=excluded.stamp", (*key, subscription, stamp))
    elif worker:
        # Replacing a subscription must invalidate an older model decision in
        # either direction. An empty stamp is never a followed native notice.
        db.execute("INSERT INTO org_app_follows VALUES(%s,%s,%s,%s) ON CONFLICT(actor,app) DO UPDATE SET subscription=excluded.subscription,stamp=excluded.stamp", (*key, token_hex(16), ""))
    else:
        db.execute("DELETE FROM org_app_follows WHERE actor=%s AND app=%s", key)


def subscriptions(db, actor):
    from . import org_peer_access
    if not org_peer_access.installed(db, "org_app_follows"):
        return {}
    return {row["app"]: row for row in db.execute(
        "SELECT app,subscription,stamp FROM org_app_follows WHERE actor=%s", (actor,))}


def changes(ctx, hub, data):
    """A hint to read the source again. Showing a hint never acknowledges it."""
    from .org_apps import fields
    db, actor = ctx.db, ctx.actor
    ack = data["action"] == "acknowledge"
    fields(data, "app revision stamp" if ack else "")
    saved = subscriptions(db, actor)
    result = []
    for access in hub.following(db, ctx.now, actor):
        profile = access.install.profile
        app = profile["id"]
        if app not in saved or ack and data["app"] != app:
            continue
        stamp = _stamp(access, saved[app]["subscription"])
        if ack:
            require(stamp and data["revision"] == profile["revision"] and data["stamp"] == stamp,
                    "This update has changed. Refresh your updates.")
            if saved[app]["stamp"] != stamp:
                db.execute("UPDATE org_app_follows SET stamp=%s WHERE actor=%s AND app=%s", (stamp, actor, app))
            return dict(acknowledged=True)
        if stamp and saved[app]["stamp"] != stamp:
            result.append(dict(app=app, name=profile["name"], revision=profile["revision"], stamp=stamp))
    require(not ack)
    return dict(items=result)
