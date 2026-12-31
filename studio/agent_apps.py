"""Opt-in Studio Apps for a placed personal agent. No polling, inference or MCP client."""
import re
from typing import Any, NotRequired, TypedDict
from uuid import uuid4

from . import agent_arrival
from .agent_store import digest, encode


class Tool(TypedDict):
    name: str
    version: str
    inputSchema: dict[str, Any]
    description: NotRequired[str]
    effect: NotRequired[str]


class Results(TypedDict):
    items: list[dict[str, Any]]
    next: int | None


class RestartSearch(ValueError):
    message = "Search order changed. Start again from the first page."


def native_app_profile(app_id,name,description,revision="1"):
    """Pure shared native app descriptor; no local or server authorization."""
    return dict(id=app_id,name=name,provider="Studio",description=description,native=True,
                revision=digest([app_id,revision]))


def native_tool_profile(name,title,description,*,inputs,required=(),write=False,fresh=False,
                        channel="",command="",operation=False,revision="1",scope=""):
    """Canonical native contract shared by the portable client and Studio."""
    schema=dict(type="object",properties=inputs,required=list(required),additionalProperties=False)
    row=dict(name=name,title=title,description=description,inputSchema=schema,native=True,
             present=False,fresh=fresh,effect="change" if write else "read")
    if channel:
        row["protocol"]=dict(channel=channel,command=command,operation=operation)
    # Presentation-only picker hints are not part of a receipt's semantic identity.
    semantic=dict(row,inputSchema=dict(schema,properties={
        name:{key:value for key,value in field.items() if key!="x-studio-picker"}
        for name,field in inputs.items()}))
    return dict(row,version=digest([semantic,revision,scope]))


def request_id():
    """Generate once per chosen effect. Keep this ID before sending the request."""
    return uuid4().hex


def _app(app):
    return dict(app=app["id"], revision=app["revision"])


def _tool(tool):
    ref = dict(form_ref=tool["form_ref"]) if "form_ref" in tool else {}
    return dict(tool=tool["name"], version=tool["version"], **ref)


def domain(fields):
    """The existing domain request, bound to this exact caller and serial."""
    data = fields["data"]
    route = data.get("protocol")
    if (not isinstance(route, dict) or set(route) != {"channel", "command", "operation"}
            or fields["action"] != "apps" or data.get("action") != "call"
            or not isinstance(data.get("app"), str) or not data["app"].startswith("studio.")
            or type(route["operation"]) is not bool or not isinstance(data.get("arguments"), dict)):
        raise ValueError("Choose an installed Studio tool.")
    channel, payload = route["channel"], data["arguments"]
    if channel == "reference-search":
        from . import agent_history
        return agent_history._intent(fields, agent_history.selector(**payload))
    if channel not in ("resource", "compute", "board") or "action" in payload:
        raise ValueError("Use the original tool protocol.")
    request = dict(payload, action=route["command"])
    if channel == "board":
        request["operator"] = data.get("operator")
    if route["operation"]:
        request["operation"] = data["request_id"]
    return dict(fields, action=channel, data=request)


def _destination(target, *, reply=False):
    destination = dict(thread=target["thread"], root=target.get("root", 0))
    if reply and "reply_to" in target:
        destination["reply_to"] = target["reply_to"]
    return destination


class Client:
    """Use one current signed placement. Pass catalog and tool items to pin their versions."""

    def __init__(self, agent, transport, *, before_dispatch=None, owner_dm=None, before_submit=None):
        self._link = agent_arrival.Connection(agent, transport, require_placement=True,
                                              before_dispatch=before_dispatch)
        self._pending = None
        self._before_submit = before_submit
        self._question = (None if owner_dm is None else
                          dict(event=owner_dm["id"], source=owner_dm["source"]))

    @property
    def member(self):
        return self._link.member

    def _send(self, action, **fields):
        if self._question and action in ("discover", "catalog", "resolve", "describe", "call", "receipt", "tools",
                                         "preferences", "acknowledge", "check_answer", "changes", "updates"):
            fields["owner_dm"] = self._question
        if "request_id" in fields and (not isinstance(fields["request_id"], str)
                                      or not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", fields["request_id"])):
            raise ValueError("Use a stable Apps request ID for this action.")
        with self._link.agent.store() as db:
            self._link._guard(db)
        result = self._link._exchange("apps", dict(action=action, **fields),
            before_submit=self._before_submit if action in ("call","preferences","acknowledge") else None)
        if result == {"held": True}:
            raise ValueError("Review this request and its current app permissions.")
        if action in ("catalog", "tools", "discover") and result.get("restart"):
            raise RestartSearch(RestartSearch.message)
        return result

    def catalog(self, query: str = "", *, filter: str = "all", cursor: int = 0) -> Results:
        """One authorized page, including pins. Reading it does not enable anything."""
        return self._send("catalog", query=query, filter=filter, cursor=cursor)

    def discover(self, query: str, *, kinds=None, cursor: int = 0, author: str | None = None) -> Results:
        """Find eligible Studio references and capabilities without running a tool."""
        filters = {} if kinds is None else dict(kinds=list(kinds))
        if author is not None:
            filters["author"] = author
        return self._send("discover", query=query, cursor=cursor, **filters)

    def resolve(self, hit: dict) -> tuple[dict, Tool]:
        """Open one chosen operation from discover(). Fetch its schema without calling it."""
        if hit.get("kind") != "operation" or not hit.get("enabled"):
            raise ValueError("Choose an enabled operation from Studio search.")
        version = {"version": hit["version"]} if "version" in hit else {}
        data = self._send("resolve", app=hit["app"], revision=hit["revision"], reference=hit["id"],
                          tool=hit["operation"], **version)
        app, item = data["app"], data["item"]
        if (app["id"] != hit["app"] or app["revision"] != hit["revision"] or not app["enabled"]
                or bool(app.get("native")) != hit["native"]
                or not app["permissions"]["invoke"] or item["name"] != hit["operation"]
                or not item["version"] or item["version"] != hit.get("version", item["version"])):
            raise ValueError("The selected operation changed. Find it again.")
        return app, item

    def managed(self):
        """List shared installations delegated to the current coordinator."""
        return self._send("managed")

    def install_preview(self, app, *, installed):
        """Review the effect on the current audience without changing access."""
        return self._send("install_preview", app=app["id"], installed=installed)

    def install_change(self, preview, *, request_id):
        """Confirm only the reviewed change. Retry an interruption with this same ID."""
        return self._send("install_change", app=preview["item"]["id"], installed=preview["installed"],
                          preview=preview["preview"], request_id=request_id)["receipt"]

    def preferences(self, app, *, enabled=None, pinned=None, subscribed=None, from_event=None):
        """Use enabled=True and from_event to require access to a particular shared result."""
        changes = dict(enabled=enabled, pinned=pinned, subscribed=subscribed, from_event=from_event)
        if self._question:
            changes["follow_stamp"] = app["follow_stamp"]
        elif "preference_stamp" in app:
            changes["preference_stamp"] = app["preference_stamp"]
        return self._send("preferences", **_app(app),
                          **{k: v for k, v in changes.items() if v is not None})["item"]

    def tools(self, app, query="", *, cursor=0, inputs=None):
        """Optionally rank by input names without sending argument values."""
        if inputs is not None and (
                not isinstance(inputs, (list, tuple)) or len(inputs) > 32
                or any(not isinstance(name, str) or not name.strip() or len(name) > 96 or not name.isprintable()
                       for name in inputs)
                or len(set(inputs)) != len(inputs)):
            raise ValueError("Use up to 32 distinct input names of 1–96 printable characters each.")
        hints = dict(inputs=list(inputs)) if inputs else {}
        return self._send("tools", **_app(app), query=query, cursor=cursor, **hints)

    def describe(self, app, tool, *, source_check=False):
        extra={"source_check":True} if source_check else {}
        if type(source_check) is not bool or source_check and (self._question or not app.get("native")):
            raise ValueError("Choose a signed native read with a checkable source.")
        return self._send("describe", **_app(app), **_tool(tool), **extra)["item"]

    def call(self, app: dict, tool: Tool, arguments: dict, *, request_id: str, source_check=False) -> dict:
        """Make one explicit invocation. Recover a missing reply with receipt()."""
        extra = {}
        if type(source_check) is not bool or source_check and (self._question or not app.get("native") or tool.get("source_check") is not True):
            raise ValueError("Inspect a current signed native read with a checkable source.")
        if source_check:
            extra["source_check"]=True
        if self._question:
            if not tool.get("approval"):
                raise ValueError("Inspect this operation for the current owner message.")
            extra["approval"] = tool["approval"]
        if app.get("native") and tool.get("protocol"):
            extra["protocol"] = tool["protocol"]
            if tool["protocol"]["channel"] == "board":
                extra["operator"] = self._link._tag
        return self._send("call", **_app(app), **_tool(tool), arguments=arguments,
                          request_id=request_id, **extra)["item"]

    def receipt(self, app: dict, request_id: str) -> dict:
        return self._send("receipt", **_app(app), request_id=request_id)["item"]

    def check_source(self, app, request_id, source_stamp, *, query=None):
        """Recheck one native result's original opaque source proof. No data or provider call."""
        if self._question or not app.get("native"):
            raise ValueError("Choose the original signed native result.")
        selector={} if query is None else {"query":query}
        result=self._send("check_source",**_app(app),request_id=request_id,source_stamp=source_stamp,**selector)
        if result!={"current":True}:
            raise ValueError("The original app source changed.")
        return True

    def check_answer(self, evidence):
        """Recheck only the named receipts or update references for this owner DM."""
        if (not self._question or self._send("check_answer", evidence=evidence) != {"current": True}
                or isinstance(evidence, dict) and self.update_position() != evidence["after"]):
            raise ValueError("Review the source of this answer.")

    def update_position(self):
        """Return the last locally acknowledged position for this placement."""
        with self._link.agent.store() as db:
            return self._cursor(db)

    def cancel_pending(self, app, request_id):
        """Block a missing built-in request ID, or recover the effect already committed."""
        return self._send("cancel_pending", **_app(app), request_id=request_id)["item"]

    def results(self, app, query="", *, cursor=0):
        return self._send("results", **_app(app), query=query, cursor=cursor)

    def changes(self):
        """Current private change references for the apps this member follows."""
        return self._send("changes")["items"]

    def acknowledge(self, update):
        """Acknowledge only this version. A later change stays unread."""
        return self._send("acknowledge", **{k:update[k] for k in ("app","revision","stamp")})

    def preview(self, receipt, destination):
        """Check the actual audience without publishing or sending the result back."""
        fields = dict(app=receipt["app"], revision=receipt["revision"], source=receipt["request_id"],
                      destination=_destination(destination, reply=True))
        return {**self._send("preview", **fields), **fields}

    def preview_form(self, app, tool, destination):
        """Review sharing a blank operation. Send no schema, inputs or provider data."""
        name, version = tool["name"], tool["version"]
        if (app.get("native") or not isinstance(name, str) or not name.strip() or len(name) > 128
                or not name.isprintable() or not isinstance(version, str) or not re.fullmatch("[a-f0-9]{64}", version)):
            raise ValueError("Choose a current external app operation.")
        source = tool.get("form_source")
        if source is None:
            source = f"form:{version}:{name}"
        elif (not isinstance(source, str) or not source.startswith("form:label:")
              or source.split(":", 3)[-1] != encode([version, name, tool["title"][:200].strip()])):
            raise ValueError("Refresh the selected form.")
        fields = dict(**_app(app), source=source, destination=_destination(destination, reply=True))
        return {**self._send("preview", **fields), **fields}

    def current_form(self, card):
        """Check this viewer's exact shared form without opening a provider."""
        fields = ("event", "mode", "app", "revision", "tool", "version", "stamp")
        if (isinstance(card, dict) and card.get("mode") == "form" and set(fields) <= card.keys()
                and isinstance(card.get("destination"), dict) and "thread" in card["destination"]):
            items = self.shared(card["destination"], events=[card["event"]])["items"]
            if len(items) == 1 and items[0].get("can_fill") and all(
                    items[0].get(key) == card[key] for key in fields):
                return items[0]
        raise ValueError("Reopen the current form and check your own app access.")

    def form(self, card):
        """Open the viewer's private descriptor. Only a separate call() submits inputs."""
        required = {"event", "stamp", "destination", "app", "revision", "tool", "version"}
        if not isinstance(card, dict) or card.get("mode") != "form" or not required <= card.keys():
            raise ValueError("Choose an app form from a conversation.")
        ref = {key: card[key] for key in ("event", "stamp", "destination")}
        reply = self._send("describe", app=card["app"], revision=card["revision"], tool=card["tool"],
                           version=card["version"], form_ref=ref)
        app, tool = reply["app"], reply["item"]
        if (app["id"] != card["app"] or app["revision"] != card["revision"] or not app["enabled"]
                or tool.get("form_ref") != ref or tool["name"] != card["tool"] or tool["version"] != card["version"]):
            raise ValueError("Check the current operation and its version.")
        return app, tool

    def share(self, preview, *, mode, request_id):
        """Publish the reviewed snapshot, live choice or blank form."""
        return self._send("share", app=preview["app"], revision=preview["revision"], source=preview["source"],
                          destination=_destination(preview["destination"], reply=True), stamp=preview["stamp"],
                          mode=mode, request_id=request_id)["item"]

    def shared(self, destination, query="", *, cursor=0, events=None):
        selected = {} if events is None else dict(events=list(events))
        return self._send("shared", destination=_destination(destination), query=query, cursor=cursor, **selected)

    def vote(self, card, choice, *, request_id):
        """Choose a zero-based option on this live card. None retracts this agent's vote."""
        return self._send("vote", event=card["event"], stamp=card["stamp"], choice=choice,
                          request_id=request_id)["item"]

    def _cursor(self, db):
        self._link._guard(db)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='app_updates'").fetchone():
            return 0
        row = db.execute("SELECT position FROM app_updates WHERE workspace=? AND reference=?",
                         (self._link.workspace, self._link.reference)).fetchone()
        return row[0] if row else 0

    def updates(self, *, after=None):
        """Read one page of followed changes. The durable position moves only on ack()."""
        with self._link.agent.store() as db:
            current = self._cursor(db)
        if after is None:
            after = current
        if type(after) is not int or not 0 <= after < 2**63:
            raise ValueError("Choose a valid Apps update position.")
        page = self._send("updates", after=after)
        end = page.get("after")
        if (type(end) is not int or not after <= end < 2**63 or not isinstance(page.get("items"), list)
                or type(page.get("more")) is not bool or end == after and (page["items"] or page["more"])):
            raise ValueError("Check the Apps update page.")
        self._pending = (after, end, digest(page)) if after == current else None
        return page

    def ack(self, page):
        """Acknowledge the last complete page from this client after durable consumption."""
        pending = self._pending
        if pending is None or pending[2] != digest(page):
            raise ValueError("Read an update page at the saved position before acknowledging it.")
        start, end, _ = pending
        with self._link.agent.store(write=start != end) as db:
            current = self._cursor(db)
            if current == end:
                return
            if current != start:
                raise ValueError("Another consumer changed the position. Read updates again.")
            if (self._link.before_dispatch and not self._link.before_dispatch(db)
                    or self._before_submit and not self._before_submit(db)):
                raise ValueError("Review this worker's current permission to acknowledge updates.")
            db.execute("""CREATE TABLE IF NOT EXISTS app_updates(
                workspace TEXT, reference TEXT, position INTEGER NOT NULL, PRIMARY KEY(workspace,reference))""")
            db.execute("""INSERT INTO app_updates VALUES(?,?,?) ON CONFLICT(workspace,reference)
                          DO UPDATE SET position=excluded.position""", (self._link.workspace, self._link.reference, end))
