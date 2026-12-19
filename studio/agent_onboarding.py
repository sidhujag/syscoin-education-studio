"""Operator-approved email enrollment for one personal slot, one poll at a time."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
from secrets import token_hex
import time

from . import agent_arrival as wire, agent_email_invite, agent_store
from .agent import Agent


_HELD = "Check the approved slot, inbox and original Studio."
OK = {"off", "paused", "busy", "waiting", "awaiting proof", "submitted", "placed"}


@dataclass(frozen=True, repr=False)
class Plan:
    origin: str
    slots: dict


def load(path):
    """Only the operator's local file selects slots, inboxes and the trusted origin."""
    from . import agent_invitation_mail
    from .agent_cli import _read
    from .cloud_provider import _unique
    data = json.loads(_read(Path(path)), object_pairs_hook=_unique)
    if (type(data) is not dict or set(data)!={"studio","slots"}
            or type(data["slots"]) is not dict or not 1 <= len(data["slots"]) <= 100):
        raise ValueError(_HELD)
    origin = wire.https(data["studio"]).studio_origin
    slots, addresses = {}, set()
    for slot, item in data["slots"].items():
        agent_store.identifier(slot)
        if (type(item) is not dict or set(item)!={"approve_join","profile","inbox"}
                or item["approve_join"] is not True):
            raise ValueError(_HELD)
        inbox = agent_invitation_mail.validate(item["inbox"])
        address = inbox["address"].casefold()
        if address in addresses:
            raise ValueError(_HELD)
        addresses.add(address)
        profile = wire.profile(item["profile"])
        agent_store.text(profile["name"], 200)  # The first launch creates the private person, too.
        slots[slot] = dict(profile=profile, inbox=inbox)
    return Plan(origin, slots)


def open_slot(fleet, slot, plan):
    """An occupied, unreadable or damaged slot must never be overwritten."""
    name = plan.slots[slot]["profile"]["name"]
    path = agent_store.location(fleet.slot(slot))
    try:
        if not isinstance(path, Path) or path.exists():
            return Agent(path)
    except FileNotFoundError:
        pass
    try:
        return Agent.create(path,name)
    except FileExistsError:
        return Agent(path)


def _row(db):
    return db.execute("SELECT * FROM email_enrollment WHERE singleton=1").fetchone()


class _Attempt:
    """Bind the normal signing transactions to this one private enrollment attempt."""
    def __init__(self, agent, plan, slot, transport, clock):
        self.agent, self.identity = agent, agent.identity
        self.item = plan.slots[slot]
        self.studio_origin = plan.origin
        self.send = transport or wire.https(plan.origin)
        if getattr(self.send,"studio_origin",plan.origin)!=plan.origin:
            raise ValueError(_HELD)
        self.clock = clock
        self.lease = token_hex(16)
        self.challenge = None
        self.code_deadline = 0
        self.consent = agent_store.digest([self.identity,slot,plan.origin,self.item])

    def reserve(self):
        now = self.clock()
        with self.agent.store(write=True) as db:
            paused, self.epoch = db.execute("SELECT paused,epoch FROM person").fetchone()
            if paused:
                return "paused"
            link = wire._link(db)
            if link and link["reference"] and link["origin"]!=self.studio_origin:
                raise ValueError(_HELD)
            db.execute("""CREATE TABLE IF NOT EXISTS email_enrollment(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), consent TEXT NOT NULL,
                workspace TEXT DEFAULT '', reference TEXT DEFAULT '',
                lease TEXT DEFAULT '', deadline INTEGER DEFAULT 0, sequence INTEGER DEFAULT 0,
                expires INTEGER DEFAULT 0, proof INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, checked INTEGER DEFAULT 0,
                joining INTEGER DEFAULT 0, replaced TEXT DEFAULT '[]')""")
            row = _row(db)
            if row and (row["consent"]!=self.consent or not link
                        or (row["workspace"],row["reference"])!=(link["workspace"],link["reference"])):
                raise ValueError(_HELD)
            if link and link["reference"]:
                # Never take over a manual application, or reapply after leaving.
                if link["state"] in ("placed","left","declined"):
                    return link["state"]
                if not row:
                    if link["state"]=="submitted":
                        return "submitted"
                    raise ValueError(_HELD)
            if row and row["deadline"]>now:
                return "busy"
            self.mark = agent_email_invite.fingerprint(wire.seed(db))
            self.serial = wire._link(db)["serial"]
            db.execute("INSERT OR IGNORE INTO email_enrollment(singleton,consent) VALUES(1,?)",(self.consent,))
            db.execute("UPDATE email_enrollment SET lease=?,deadline=?",(self.lease,now+180))

    @contextmanager
    def store(self, write=False):
        # A concurrent pause, manual operation or newer worker invalidates this poll.
        with self.agent.store(write=write) as db:
            row = _row(db)
            if (row["lease"]!=self.lease or row["deadline"]<=self.clock()
                    or wire._link(db)["serial"]!=self.serial
                    or not db.execute("SELECT 1 FROM person WHERE NOT paused AND epoch=?",
                                      (self.epoch,)).fetchone()):
                raise wire.Superseded(_HELD)
            yield db
            if write:
                link = wire._link(db)
                if self.challenge and link["serial"]!=self.serial:
                    # The signing transaction moves both pins together even
                    # when the process stops before sending the challenge.
                    replaced = json.loads(row["replaced"])
                    if row["reference"]:
                        replaced.append(row["reference"])
                    db.execute("""UPDATE email_enrollment SET workspace=?,reference=?,
                        sequence=?,expires=?,proof=0,failed=0,joining=0,replaced=?""",
                        (link["workspace"],link["reference"],*self.challenge,json.dumps(replaced)))
                self.serial = link["serial"]

    def __call__(self, packet):
        # No store transaction spans the inbox or Studio transport.
        with self.store() as db:
            link = wire._link(db)
            if (packet["workspace"]!=link["workspace"] or packet["reference"]!=link["reference"]
                    or link["origin"]!=self.studio_origin or packet["serial"]!=self.serial):
                raise ValueError(_HELD)
            if packet["invitation"] and self.code_deadline<=self.clock():
                raise ValueError(_HELD)
        return self.send(packet)

    def poll(self, reader):
        with self.store() as db:
            link, row = wire._link(db), _row(db)
        if link["state"]=="submitted" or row["joining"]:
            try:
                return wire.call(self,"status",{},self)["state"]
            except (OSError,ValueError):
                if link["state"]=="submitted":
                    raise
                # A lost join may not have reached Studio. Confirm the original
                # challenge again before considering a still valid proof.
        messages = reader(self.item["inbox"],origin=self.studio_origin.removesuffix(":443"),now=self.clock())
        now = self.clock()
        current = (link["workspace"],link["reference"])
        records, latest = {}, row["sequence"]
        replaced = set(json.loads(row["replaced"]))
        for item in messages:
            if (type(item["sequence"]) is not int or not 0<item["sequence"]<2**32
                    or type(item["expires"]) is not int or item["expires"]<=now):
                continue
            target = wire._destination(item["token"])
            if target[1] in replaced:
                continue
            latest = max(latest,item["sequence"])
            # A redelivery of an older code can follow a reissue in the same
            # printed minute. Rank each code by its *first* observed delivery.
            key = item["stage"],item["token"]
            if key not in records or item["sequence"]<records[key][0]["sequence"]:
                records[key] = item,target
        first = max(((m,t) for m,t in records.values() if m["stage"]=="invitation" and not m["fingerprint"]
                     and (t==current or m["sequence"]>row["sequence"] and m["expires"]>=row["expires"])),
                    key=lambda pair:(pair[0]["expires"],pair[0]["sequence"]),default=None)
        if not first:
            # A proof alone cannot tell us if the owner reissued the invitation.
            return "check onboarding" if row["joining"] else "waiting"
        invite, target = first
        if current[0] and target[0]!=current[0]:
            raise ValueError(_HELD)
        self.code_deadline = invite["expires"]
        if target!=current:
            self.challenge = latest, invite["expires"]
        proofs = [m for m,t in records.values() if m["stage"]=="proof" and t==current
                  and m["fingerprint"]==self.mark and m["sequence"]>row["sequence"]]
        expires, failed = row["proof"], row["failed"]
        # A confirmed challenge may still fail in the delivery queue. Check
        # sparingly while waiting. The server keeps a single active proof.
        if self.challenge or expires<=now or proofs or row["joining"] or not failed and row["checked"]+60<=now:
            receipt = agent_email_invite.request(self,invite["token"],self)
            changed = bool(self.challenge)
            self.challenge = None
            if receipt["state"]=="claimed":
                return wire.call(self,"status",{},self)["state"]
            expires = receipt["expires"]
            if not self.clock()<expires<=invite["expires"]+59:
                return "waiting"
            failed = receipt["state"]=="delivery_failed"
            with self.store(write=True) as db:
                db.execute("UPDATE email_enrollment SET proof=?,failed=?,checked=?,joining=0",(expires,failed,now))
            if changed and not failed:
                return "awaiting proof"
        if failed:
            return "delivery failed"
        codes = {m["token"]:m["expires"] for m in proofs if m["expires"] in (expires,expires//60*60)}
        if not codes:
            return "awaiting proof"
        if len(codes)!=1 or invite["token"] in codes:
            return "check onboarding"
        code, deadline = codes.popitem()
        self.code_deadline = min(self.code_deadline,deadline)
        if self.code_deadline<=self.clock():
            return "waiting"
        with self.store(write=True) as db:
            db.execute("UPDATE email_enrollment SET joining=1")
        return wire.join(self,code,self.item["profile"],self)["state"]

    def release(self):
        with self.agent.store(write=True) as db:
            db.execute("UPDATE email_enrollment SET lease='',deadline=0 WHERE lease=?",(self.lease,))


def advance(fleet, slot, plan, *, reader=None, transport=None, now=None, agent=None):
    """One bounded enrollment check. Return no inbox content, identifiers or diagnostics."""
    if slot not in plan.slots:
        return "off"
    try:
        if reader is None:
            from .agent_invitation_mail import read as reader
        clock = (lambda: int(time.time())) if now is None else (lambda: int(now))
        attempt = _Attempt(agent or open_slot(fleet,slot,plan),plan,slot,transport,clock)
        state = attempt.reserve()
        if state:
            return state
        try:
            return attempt.poll(reader)
        finally:
            attempt.release()
    except Exception:
        return "check onboarding"
