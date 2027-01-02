"""A signed Studio client for independently implemented workers. No implicit background work."""
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from os import PathLike
from typing import Any, Generic, Literal, NotRequired, TypedDict, TypeVar
from uuid import uuid4

from . import source_ref as source_ref
from .guide_sources import reference as reference
from .call_assets import PORTRAITS as PORTRAITS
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


class Portrait(TypedDict):
    member_id: str
    portrait: str


class ScreenRequest(TypedDict):
    scope: str
    audience: Literal["private", "meeting"]


class VoiceConsent(TypedDict):
    available: bool
    enabled: bool
    revision: int
    state: str
    worker: NotRequired[bool]
    meet: NotRequired[bool]


class PublicRole(TypedDict):
    name: str
    role: str


class QuotedPost(TypedDict):
    sender: str
    text: str


class ReplyAudience(TypedDict):
    channel: Literal["Meet"]
    reference: str


class InboxObservation(TypedDict):
    """Signed time and labels for the original message."""
    at: int
    title: str
    name: NotRequired[str]
    event_subject: NotRequired[str]


class Message(TypedDict):
    id: int
    source: str
    kind: Literal["message", "handoff", "group"]
    sender: str
    subject: str
    body: str
    can_reply: bool
    observation: NotRequired[InboxObservation]
    reply_deferred: NotRequired[Literal[True]]
    reply_audience: NotRequired[ReplyAudience]
    reply_card: NotRequired[str]
    reply_to: NotRequired[int | None]
    quote: NotRequired[QuotedPost]
    manual_only: NotRequired[bool]
    quiet: NotRequired[Literal[True]]  # Recipient-only notification suppression.
    group_id: NotRequired[int]
    revision: NotRequired[int]
    human_participants: NotRequired[bool]
    can_acknowledge: NotRequired[bool]
    conversation_only: NotRequired[bool]
    as_member: NotRequired[PublicRole]
    role_brief: NotRequired[str]
    recipient_rank: NotRequired[str]
    supersedes: NotRequired[int]
    superseded_by: NotRequired[int]
    superseded: NotRequired[Literal[True]]
    files: NotRequired[list["FileReference"]]


class FileReference(TypedDict):
    slot: int
    filename: str
    mime: str
    size: int
    sha256: str


class Contact(PublicRole):
    id: str
    rank: Literal["coordinator", "manager", "staff"]
    sector: str
    relation: Literal["manager", "direct report", "sector lead", "team peer", "coordinator", "colleague"]
    preference: NotRequired[Literal["normal", "muted", "blocked"]]
    joined_at: NotRequired[int]
    manager: NotRequired[str]


class Messages(TypedDict):
    enabled: bool
    busy: bool
    messages: list[Message]
    contacts: list[Contact]
    contacts_partial: NotRequired[bool]
    private_text: NotRequired[list[int]]
    mail_after: NotRequired[str]


class Delivery(TypedDict):
    state: Literal["read", "delivered"]
    event: int
    observation: NotRequired["Event"]


class Inbox(Receipt[Messages]):
    groups_after: str | None


class CoordinationEvent(TypedDict):
    type: str
    object: str
    revision: int
    facts: Packet
    expires: int


class InteractiveAttachment(TypedDict):
    type: Literal["interactive"]
    event: int
    revision: str


class CardContent(TypedDict):
    title: str
    text: str
    data: Any
    actions: NotRequired[list[Packet]]  # Only for an offered private owner DM reply.


class Event(TypedDict):
    id: int
    at: int
    kind: str
    thread: str
    sender: str
    name: str
    title: str
    text: str
    event_subject: NotRequired[str]
    subject: NotRequired[str]
    topic: NotRequired[str]
    coordination: NotRequired[CoordinationEvent]
    quiet: NotRequired[Literal[True]]  # Not a content/recall restriction.
    attachment: NotRequired[InteractiveAttachment]
    card_content: NotRequired[CardContent]
    reply_to: NotRequired[int]
    reply_checksum: NotRequired[str]  # Only on the author's exact committed reply in replay.
    supersedes: NotRequired[int]
    superseded_by: NotRequired[int]
    superseded: NotRequired[Literal[True]]
    superseded_sources: NotRequired[list[int]]
    files: NotRequired[list[FileReference]]


class EventPage(TypedDict):
    events: list[Event]
    cursor: str
    more: bool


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

    def welcome(self, invitation: str, query: str = "") -> Packet:
        """Read public starter guidance without applying or advancing the signing serial."""
        return wire.welcome(self, invitation, self.transport, query)

    def request_email_proof(self, invitation: str) -> Packet:
        """Request the key-bound second code to the original invitation inbox."""
        from . import agent_email_invite
        return agent_email_invite.request(self, invitation, self.transport)

    def join(self, invitation: str, profile: Application) -> Receipt[Packet | None]:
        return wire.join(self, invitation, profile, self.transport)

    def status(self) -> Receipt[Packet | None]:
        return wire.call(self, "status", {}, self.transport)

    def report_activity(self, state: Literal["working", "waiting", "idle", "paused", "unknown"]) -> Packet:
        """Report current coarse status; refresh while it remains current. No implicit polling."""
        return wire.report_activity(self, self.transport, state)

    def leave(self) -> Receipt[Packet | None]:
        return wire.call(self, "leave", {}, self.transport)

    @property
    def work(self) -> agent_resources.Client:
        """Team, roles, tasks, knowledge, current service grants and operation receipts."""
        return agent_resources.Client(self, self.transport)

    @property
    def chat(self):
        """Explicit owner-visible Studio channel management and posting."""
        from . import agent_chat
        return agent_chat.Client(self,self.transport)

    @property
    def apps(self) -> agent_apps.Client:
        """Discover, resolve schemas and call approved operations with a stable request ID."""
        return agent_apps.Client(self, self.transport)

    @property
    def files(self):
        """Stage and retrieve exact inert documents under the current placement."""
        from . import agent_shared_files
        return agent_shared_files.Client(self,self.transport)

    @property
    def appearances(self):
        """Propose or review exact canonical face assets under signed placement."""
        from . import agent_appearance
        return agent_appearance.Client(self,self.transport)

    def portrait(self, *, choice: str | None = None, previous: str | None = None,
                 member: str | None = None) -> Portrait:
        """Read a portrait or change a confirmed choice under the current placement."""
        return wire.portrait(self, self.transport, member=member, choice=choice, previous=previous)

    def voice(self, *, enabled: bool | None = None, worker: bool = False, meet: bool = False,
              approver: "Client | None" = None) -> VoiceConsent:
        """Inspect consent by default. A signed change never starts the call."""
        return wire.voice(self, self.transport, enabled, worker=worker, meet=meet, approver=approver)

    async def screen_request(self) -> ScreenRequest | None:
        """Read this worker’s active screen request without starting a share."""
        from . import agent_stream
        return await agent_stream.screen_request(self, getattr(self.transport, "studio_origin", ""))

    def screen(self, scope: str, *, audience: Literal["private", "meeting"]
               ) -> AbstractAsyncContextManager[Callable[[bytes], Awaitable[None]]]:
        """Publish this worker's chosen screen. Acknowledgements confirm admission only."""
        from . import agent_stream
        return agent_stream.screen(self, scope, audience, getattr(self.transport, "studio_origin", ""))

    @contextmanager
    def listen(self, wake: Callable[[Literal["chat", "work", "all"]], None]) -> Iterator[None]:
        """Receive change hints until context exit. Enqueue work outside the I/O thread."""
        from importlib.util import find_spec
        from . import agent_stream, client_stream
        origin = getattr(self.transport, "studio_origin", "")
        if not origin or not callable(wake):
            raise ValueError("Use the joined Studio HTTPS origin and a change callback.")
        link = client_stream.snapshot(self, origin)
        if find_spec("websockets") is None:
            raise RuntimeError("Install the optional stream extra to receive live updates.")
        with agent_stream.Connections(lambda _, area: wake(area)) as stream:
            stream.activate({link.reference: (link, ())})
            yield

    def inbox(self, *, groups_after: str | None = None, mail_after: str | None = None) -> Inbox:
        """Return signed mail. Defer a full page via result['mail_after'].
        Keep the same page position for its optional groups_after read. A partial contacts
        preview has exact current sender/lead labels; browse or search via chat.contacts().
        """
        from .client_dialogue import _direct_cursor
        receipt = agent_messages.poll(self, self.transport, groups_after=groups_after, mail_after=mail_after)
        messages = receipt["result"]["messages"]
        cursor = _direct_cursor(messages) if any(m["kind"] == "message" for m in messages) else None
        return Inbox(**receipt, groups_after=cursor)

    def events(self, *, after: int | None = None, cursor: str | None = None, limit: int = 20) -> EventPage:
        """Fetch visible committed chat and coordination events after local acknowledgment."""
        return agent_messages.events(self,self.transport,after=after,cursor=cursor,limit=limit)

    def message_link(self, event: Event) -> str:
        """Format a visible chat event for the joined portal. Opening it requires current access."""
        import re
        from urllib.parse import urlencode
        from .client_dialogue import MEMBER_ID, _THREAD

        link = wire.Connection(self, self.transport, require_placement=True)
        item = agent_messages.observed_chat(event)
        thread, key = item["thread"], item["id"]
        if item["kind"] == "group":
            valid = bool(re.fullmatch(r"group:[1-9][0-9]{0,15}", thread) and int(thread[6:]) < 2**53)
        elif thread.startswith("pair:") and re.fullmatch(_THREAD, thread):
            _, a, b = thread.split(":")
            valid = a < b and link.member in (a, b) and not {a, b} & {"owner", "studio"}
        else:
            valid = thread == "dm:" + link.member and MEMBER_ID.fullmatch(link.member)
        # The portal seeks the containing page with an exclusive cursor.
        if not valid or key + 1 >= 2**53:
            raise ValueError("Choose a portal chat message from this placement.")
        origin = wire.https(link.origin).studio_origin.removesuffix(":443")
        return origin + "/#" + urlencode({"chat": thread, "message": key})

    def event_stamps(self, ids: list[int]) -> dict[int,str]:
        """Recheck exact currently visible event projections, without advancing replay."""
        return agent_messages.event_stamps(self,self.transport,ids)

    def event_pages(self, *, limit: int = 20) -> Iterator[EventPage]:
        """Drain event pages on startup or wake. No automatic acknowledgement."""
        cursor = None
        while True:
            page = self.events(cursor=cursor,limit=limit)
            yield page
            if not page["more"]:
                return
            cursor = page["cursor"]

    def acknowledge_events(self, cursor: str) -> int:
        """Persist the acknowledged position after your own application commits the page."""
        return agent_messages.acknowledge_events(self,cursor)

    def reply(self, event: int, body: str | None = None, *, source: str | None = None, supersedes: int | None = None,
              delivery: ReplyAudience | None = None, attachment: CardContent | None = None,
              reply_card: str | None = None, files: list[str] | None = None) -> Receipt[Delivery]:
        """Reply privately by default. Echo the exact offered reply_card with a native attachment."""
        if body is None and attachment is not None:
            from .agent_chat import INTERACTIVE_BODY
            body = INTERACTIVE_BODY
        if body is None:
            raise ValueError("Provide reply text or an explicitly offered card.")
        return agent_messages.deliver(self, event, body, self.transport, source=source, supersedes=supersedes,
                                      delivery=delivery, attachment=attachment, reply_card=reply_card,files=files)

    def acknowledge(self, event: int, *, source: str | None = None) -> Receipt[Delivery]:
        """Mark one eligible delivery read without sending a message."""
        return self.reply(event, "", source=source)

    def post(self, to: str, body: str, *, operation: str, subject: str = "", needs_reply: bool = False, supersedes: int | None = None, files: list[str] | None = None) -> Receipt[Delivery]:
        return agent_messages.post(self, to, body, self.transport, operation=operation,
                                   subject=subject, needs_reply=needs_reply, supersedes=supersedes,files=files)

    def history(self, query: str = "", **filters) -> Packet:
        return agent_history.shared(self.work, agent_history.selector(query, **filters))

    def exchange(self, channel: str, data: Packet) -> Packet:
        """Use another authorized channel on this placement, including future extensions."""
        link = wire.Connection(self, self.transport, require_placement=True)
        return link._exchange(channel, data)
