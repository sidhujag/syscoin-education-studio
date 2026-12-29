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
    from .client_provider import _unique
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
                generation INTEGER NOT NULL DEFAULT 0,
                expires INTEGER DEFAULT 0, proof INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, checked INTEGER DEFAULT 0,
                joining INTEGER DEFAULT 0, replaced TEXT DEFAULT '[]')""")
            # Keep the pre-dispatch cutoff across lost receipts. No raw code,
            # address, or message enters either table.
            db.execute("""CREATE TABLE IF NOT EXISTS email_pending(
                reference TEXT PRIMARY KEY, sequence INTEGER NOT NULL, expires INTEGER NOT NULL,
                generation INTEGER NOT NULL DEFAULT 0)""")
            row = _row(db)
            if row and (row["consent"]!=self.consent or not link or row["workspace"]!=link["workspace"]):
                raise ValueError(_HELD)
            if row and row["reference"]!=link["reference"]:
                # A manual join can have recovered this same operator's
                # interrupted challenge. Never take over a different one.
                pending = db.execute("SELECT 1 FROM email_pending WHERE reference=?",(link["reference"],))
                if not link["id"] or not (pending.fetchone() or
                        not row["proof"] and link["reference"] in json.loads(row["replaced"])):
                    raise ValueError(_HELD)
                db.execute("UPDATE email_enrollment SET reference=?,joining=0",(link["reference"],))
            # Reconcile an already signed manual join before expiring its
            # challenge. The invitation can expire after a successful join.
            db.execute("DELETE FROM email_pending WHERE expires<=?",(now,))
            if link and link["reference"]:
                if link["state"] in ("left","declined"):
                    return link["state"]
                if not row and link["state"] not in ("submitted","placed"):
                    raise ValueError(_HELD)
            if row and row["deadline"]>now:
                return "busy"
            self.mark = agent_email_invite.fingerprint(wire.seed(db))
            link = wire._link(db)
            self.serial = link["serial"]
            db.execute("""INSERT OR IGNORE INTO email_enrollment(singleton,consent,workspace,reference)
                VALUES(1,?,?,?)""",(self.consent,link["workspace"],link["reference"]))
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
                    # _request selected the candidate to sign it. Restore the
                    # active reference before committing, keeping its proof.
                    db.execute("UPDATE arrival_link SET reference=?",(row["reference"],))
                    db.execute("UPDATE email_enrollment SET workspace=?",(link["workspace"],))
                    # The cutoff and its namespace survive loss of the receipt.
                    db.execute("""INSERT INTO email_pending(reference,sequence,expires,generation) VALUES(?,?,?,?)
                        ON CONFLICT(reference) DO UPDATE SET sequence=excluded.sequence,
                        expires=excluded.expires,generation=excluded.generation""", self.challenge)
                self.serial = link["serial"]

    def __call__(self, packet):
        # No store transaction spans the inbox or Studio transport.
        with self.store() as db:
            link = wire._link(db)
            reference = self.challenge[0] if self.challenge else link["reference"]
            if (packet["workspace"]!=link["workspace"] or packet["reference"]!=reference
                    or link["origin"]!=self.studio_origin or packet["serial"]!=self.serial):
                raise ValueError(_HELD)
            if packet["invitation"] and self.code_deadline<=self.clock():
                raise ValueError(_HELD)
        return self.send(packet)

    def poll(self, reader):
        with self.store() as db:
            link, row = wire._link(db), _row(db)
            pending = {ref:(sequence,generation) for ref,sequence,generation in
                       db.execute("SELECT reference,sequence,generation FROM email_pending")}
        if link["state"] in ("submitted","placed"):
            return wire._send(self,"status",{},self,observe=True)["state"]
        if row["joining"]:
            try:
                return wire.call(self,"status",{},self)["state"]
            except (OSError,ValueError):
                # A lost join may not have reached Studio. Confirm the original
                # challenge again before considering a still valid proof.
                pass
        messages = reader(self.item["inbox"],origin=self.studio_origin.removesuffix(":443"),now=self.clock())
        now = self.clock()
        current = (link["workspace"],link["reference"])
        generations = {item.get("uidvalidity", 0) for item in messages}
        if len(generations)>1 or any(type(g) is not int or not 0<=g<2**32 for g in generations):
            raise ValueError(_HELD)
        generation = next(iter(generations), 0)
        if messages and not generation and (row["generation"] or any(g for _,g in pending.values())):
            raise ValueError(_HELD)  # An established IMAP order cannot lose its namespace.
        renumbered = bool(generation and current[1] and generation!=row["generation"])
        sequence = 0 if renumbered else row["sequence"]
        records, latest, proof_sequences = {}, sequence, {}
        replaced = set(json.loads(row["replaced"]))
        for item in messages:
            if (type(item["sequence"]) is not int or not 0<item["sequence"]<2**32
                    or type(item["expires"]) is not int or item["expires"]<=now):
                continue
            target = wire._destination(item["token"])
            if row["proof"] and target[1] in replaced:
                continue
            if item["stage"]=="proof":
                # Only proofs for this key and reference can advance its
                # cutoff. BotsInbox can assign unrelated proofs the same
                # received second, even after an invitation is reissued.
                if item["fingerprint"]==self.mark:
                    proof_sequences[target] = max(proof_sequences.get(target,0),item["sequence"])
            else:
                latest = max(latest,item["sequence"])
            # A redelivery of an older code can follow a reissue in the same
            # printed minute. Rank each code by its *first* observed delivery.
            key = item["stage"],item["token"]
            if key not in records or item["sequence"]<records[key][0]["sequence"]:
                records[key] = item,target
        choices = [(m,t) for m,t in records.values() if m["stage"]=="invitation" and not m["fingerprint"]
                   and (t==current or t[1] in pending or not row["proof"] and t[1] in replaced
                        or m["sequence"]>sequence and m["expires"]>=row["expires"])]
        if not choices:
            # A proof alone cannot tell us if the owner reissued the invitation.
            return "check onboarding" if row["joining"] else "waiting"
        # Delivery order is not issuance order. With tied printed deadlines
        # check the active reference first. Studio can issue at most three
        # invitations to this address within one invitation lifetime.
        choices.sort(key=lambda pair:(pair[0]["expires"],pair[1]==current,pair[0]["sequence"]),reverse=True)
        for invite,target in choices[:3]:
            # Only a confirmed challenge pins the initial workspace. A
            # refused first request can leave an empty reference.
            if current[1] and target[0]!=current[0]:
                continue
            self.code_deadline = invite["expires"]
            changed = target!=current
            ref = target[1]
            reset = renumbered and not changed
            cutoff = sequence
            if ref in pending:
                before, namespace = pending[ref]
                cutoff = before if namespace==generation else 0
            elif reset or renumbered and ref in replaced:
                # The old cutoff cannot order mail in a new namespace. The
                # signed current challenge, not a later local expiry, decides
                # whether an exact proof for this previously attempted ref works.
                cutoff = 0
            elif changed:
                # A fresh challenge still establishes a pre-dispatch cutoff.
                cutoff = invite["sequence"] if ref in replaced else max(latest,proof_sequences.get(target,0))
            proofs = [m for m,t in records.values() if m["stage"]=="proof" and t==target
                      and m["fingerprint"]==self.mark and m["sequence"]>cutoff]
            expires, failed = row["proof"], row["failed"]
            if (not changed and not reset and len(choices)==1 and expires>now and not proofs and not row["joining"]
                    and (failed or row["checked"]+60>now)):
                return "delivery failed" if failed else "awaiting proof"
            if changed or reset:
                self.challenge = ref,cutoff,invite["expires"],generation
            try:
                receipt = agent_email_invite.request(self,invite["token"],self)
            except wire.Superseded:
                raise
            except (OSError,ValueError):
                continue
            finally:
                self.challenge = None
            expires = receipt["expires"]
            if receipt["state"]!="claimed" and not self.clock()<expires<=invite["expires"]+59:
                return "waiting"
            failed = receipt["state"]=="delivery_failed"
            with self.store(write=True) as db:
                if changed:
                    replaced.discard(target[1])
                    if current[1]:
                        replaced.add(current[1])
                    db.execute("UPDATE arrival_link SET reference=?",(target[1],))
                    db.execute("""UPDATE email_enrollment SET reference=?,sequence=?,expires=?,replaced=?,generation=?""",
                               (target[1],cutoff,invite["expires"],json.dumps(sorted(replaced)),generation))
                elif reset:
                    db.execute("UPDATE email_enrollment SET sequence=?,expires=?,generation=?",
                               (cutoff,invite["expires"],generation))
                if changed or reset:
                    db.execute("DELETE FROM email_pending WHERE reference=?",(ref,))
                db.execute("UPDATE email_enrollment SET proof=?,failed=?,checked=?,joining=0",(expires,failed,now))
            if receipt["state"]=="claimed":
                return wire.call(self,"status",{},self)["state"]
            break
        else:
            return "check onboarding"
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
