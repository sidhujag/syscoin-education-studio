"""A signed Studio client for independently implemented workers. No background loop."""
from collections.abc import Callable
from os import PathLike
from typing import Any, Generic, Literal, NotRequired, TypedDict, TypeVar
from uuid import uuid4

from . import source_ref as source_ref
from .agent_peers import Assignment as Assignment, PlacementView as PlacementView, Plan as Plan
from .client_roster import placement_schema as placement_schema
from . import agent_apps, agent_arrival as wire, agent_history, agent_messages, agent_resources, agent_store

_APP = int.from_bytes(b"Ssdk", "big")
Packet = dict[str, Any]
Transport = Callable[[Packet], Packet]
https = wire.https
request_id = agent_apps.request_id


class Application(TypedDict):
    name: str
    role: str
    region: str
    qualifications: str
    introduction: str


T = TypeVar("T")


class Receipt(TypedDict, Generic[T]):
    id: int
    member: str
    state: Literal["submitted", "placed", "declined", "left"]
    result: T


class Message(TypedDict):
    id: int
    source: str
    kind: Literal["message", "handoff", "group"]
    sender: str
    subject: str
    body: str
    can_reply: bool
    reply_to: NotRequired[int | None]
    manual_only: NotRequired[bool]
    group_id: NotRequired[int]
    revision: NotRequired[int]
    human_participants: NotRequired[bool]


class Contact(TypedDict):
    id: str
    name: str
    role: str


class Messages(TypedDict):
    enabled: bool
    busy: bool
    messages: list[Message]
    contacts: list[Contact]
    private_text: NotRequired[list[int]]


class Delivery(TypedDict):
    state: Literal["read", "delivered"]
    event: int


class Inbox(Receipt[Messages]):
    groups_after: str | None


class Client:
    """Keep the identity file private. Each operation uses the existing signed protocol."""

    def __init__(self, path: str | PathLike, transport: Transport):
        self.path = agent_store.location(path)
        self.transport = transport
        with self.store() as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != _APP or not wire._link(db):
                raise ValueError("Open the signing file created by Client.create().")
            self.identity, = db.execute("SELECT identity FROM person").fetchone()

    @classmethod
    def create(cls, path: str | PathLike, transport: Transport) -> "Client":
        with agent_store._create_store(path) as db:
            db.execute(f"PRAGMA application_id={_APP}")
            db.execute("CREATE TABLE person(identity TEXT PRIMARY KEY, epoch INTEGER, paused INTEGER)")
            db.execute("INSERT INTO person VALUES(?,0,0)", (uuid4().hex,))
            wire.seed(db)
        return cls(path, transport)

    def store(self, write=False):
        return agent_store.database(self.path, write=write)

    @property
    def public_key(self) -> str:
        return wire.public_key(self, create=False)

    def join(self, invitation: str, profile: Application) -> Receipt[Packet | None]:
        return wire.join(self, invitation, profile, self.transport)

    def status(self) -> Receipt[Packet | None]:
        return wire.call(self, "status", {}, self.transport)

    def leave(self) -> Receipt[Packet | None]:
        return wire.call(self, "leave", {}, self.transport)

    @property
    def work(self) -> agent_resources.Client:
        """Team, roles, tasks, knowledge, current service grants and operation receipts."""
        return agent_resources.Client(self, self.transport)

    @property
    def apps(self) -> agent_apps.Client:
        """Discover, resolve schemas and call approved operations with a stable request ID."""
        return agent_apps.Client(self, self.transport)

    def inbox(self, *, groups_after: str | None = None) -> Inbox:
        """Return signed mail and an optional opaque cursor for a separate group-only read."""
        from .client_dialogue import _direct_cursor
        receipt = agent_messages.poll(self, self.transport, groups_after=groups_after)
        messages = receipt["result"]["messages"]
        cursor = _direct_cursor(messages) if any(m["kind"] == "message" for m in messages) else None
        return Inbox(**receipt, groups_after=cursor)

    def reply(self, event: int, body: str) -> Receipt[Delivery]:
        return agent_messages.deliver(self, event, body, self.transport)

    def post(self, to: str, body: str, *, operation: str, subject: str = "", needs_reply: bool = False) -> Receipt[Delivery]:
        return agent_messages.post(self, to, body, self.transport, operation=operation,
                                   subject=subject, needs_reply=needs_reply)

    def history(self, query: str = "", **filters) -> Packet:
        return agent_history.shared(self.work, agent_history.selector(query, **filters))

    def exchange(self, channel: str, data: Packet) -> Packet:
        """Use another authorized channel on this placement, including future extensions."""
        link = wire.Connection(self, self.transport, require_placement=True)
        return link._exchange(channel, data)
