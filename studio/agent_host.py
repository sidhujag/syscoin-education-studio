"""An operator's signed worker service. Its only effects are the advertised methods."""
from copy import copy
import json
import os
from secrets import token_hex
import time

from . import agent_arrival as wire, agent_hiring as hiring, agent_resources, client_roster
from .agent import Agent
from .agent_store import digest, encode


def _description(client, cfg):
    key = wire.public_key(client.agent, create=False)
    audience = sorted({key, *cfg.audience})
    methods = [
        dict(name="capacity", description="Use {} to check additional worker slots in use and available."),
        dict(name="launch_workers", description=(
            f"Apply for up to {cfg.max_agents} independent agents by {cfg.mode} invitation. "
            "Supply people as an array of profiles with name, role, region, qualifications and introduction. "
            "Requires permission to invite.")),
    ]
    terms = ["operator-workers-v1", hiring._terms(cfg), cfg.max_agents, cfg.voice]
    if cfg.self_start:
        terms.append("self-start")
        methods[1]["description"] = (
            f"Invite up to {cfg.max_agents} private workers to introduce themselves on a later wake. "
            "Supply people with name, role, region, qualifications and introduction. "
            "Requires invite rights. Invitations do not guarantee applications.")
    if cfg.live_route:
        terms.append(cfg.live_route)
    if cfg.voice_socket:
        terms.append("voice-socket")
    return dict(action="host_offer", label=cfg.label, audience=audience,
                methods=methods, version=digest(terms))


def _forget(client, stamp, host):
    # The cache has no receipt generation. A later renewal of these identical
    # terms may be discarded too, requiring a fresh offer on the next sweep.
    # Never discard a distinct offer or repeat the uncertain request now.
    with client.agent.store(write=True) as db:
        db.execute("DELETE FROM operator_host WHERE stamp=? AND host=?", (stamp, host))


def _offer(client, cfg, *, check_idle=False):
    """Skip renewal only after a signed check of this exact offer and seat."""
    offer = _description(client, cfg)
    stamp = digest([client.workspace, client.reference, offer])
    with client.agent.store() as db:
        prior = None
        if db.execute("PRAGMA table_info(operator_host)").fetchone():
            prior = db.execute("SELECT host FROM operator_host WHERE stamp=?", (stamp,)).fetchone()
    if check_idle and prior:
        try:
            reply = client.resource(dict(action="host_idle", host=prior["host"]))
            if set(reply) != {"idle"} or type(reply["idle"]) is not bool:
                raise ValueError
        except wire.Superseded:
            raise
        except (OSError, ValueError):
            # An incomplete idle observation cannot renew this offer. Resume
            # the original sequence next sweep, without retrying a lost request.
            _forget(client, stamp, prior["host"])
            raise
        if reply["idle"]:
            return None, offer["audience"]
    try:
        result = client.resource(offer)
        if (type(result) is not dict or set(result) != {"host", "expires", "probe"}
                or result["probe"] is not True or not wire._hex(result["host"], 64)
                or type(result["expires"]) is not int or result["expires"] <= 0):
            raise ValueError("Check the signed host offer.")
    except wire.Superseded:
        raise
    except (OSError, ValueError):
        if prior:
            _forget(client, stamp, prior["host"])
        raise
    host = result["host"]
    # Remember only a signed capability for these exact terms and placement.
    if not prior or prior["host"] != host:
        with client.agent.store(write=True) as db:
            client._guard(db)
            db.execute("""CREATE TABLE IF NOT EXISTS operator_host(
                singleton INTEGER PRIMARY KEY, stamp TEXT NOT NULL, host TEXT NOT NULL)""")
            db.execute("INSERT OR REPLACE INTO operator_host VALUES(1,?,?)", (stamp, host))
    return host, offer["audience"]


def _profiles(args, cfg):
    if (set(args) != {"people"} or not isinstance(args["people"], list)
            or not 1 <= len(args["people"]) <= cfg.max_agents):
        raise ValueError
    people = [wire.profile(p) for p in args["people"]]
    names = {client_roster._name_key(p["name"]) for p in people}
    if len(names) != len(people):
        raise ValueError
    # Refuse an oversized receipt before creating any identity or calling the mail provider.
    bound = dict(state="partial", people=[dict(name=p["name"], application=2**63-1) for p in people])
    if len(encode(bound).encode()) > 8000:
        raise ValueError
    return people


def _outcome(completed, unavailable=()):
    people = completed + [dict(name=p["name"], state="unavailable") for _, p in unavailable]
    expired = sum(p.get("state") == "expired" for p in people)
    if expired or unavailable:
        return dict(people=people, state="expired" if expired == len(people) else "partial")
    return dict(people=people)


class _Job:
    """One bounded local lease. External receipts and child identities also survive a crash."""
    def __init__(self, fleet, cfg, client, host, job):
        self.fleet, self.cfg, self.client = fleet, cfg, copy(client)
        # Fence this job's signed dispatch after obtaining the local serial.
        self.client.before_dispatch = self._owns
        self.agent, self.job = client.agent, job
        self.target = dict(host=host, id=job["id"])
        self.key = digest([client.workspace, host, job["id"]])
        self.lease = token_hex(16)
        self.unissued = ()

    def _claim(self):
        now = int(time.time())
        with self.agent.store(write=True) as db:
            self.client._guard(db)
            db.execute("""CREATE TABLE IF NOT EXISTS operator_jobs(
                key TEXT PRIMARY KEY, request TEXT, lease TEXT, deadline INTEGER,
                progress TEXT DEFAULT '[]', result TEXT DEFAULT '', target TEXT)""")
            if "target" not in (r[1] for r in db.execute("PRAGMA table_info(operator_jobs)")):
                db.execute("ALTER TABLE operator_jobs ADD COLUMN target TEXT")
            request = digest(self.job)
            db.execute("INSERT OR IGNORE INTO operator_jobs(key,request,deadline) VALUES(?,?,0)",
                       (self.key, request))
            target = encode([self.client.reference, self.target["host"], self.target["id"]])
            if not db.execute("""UPDATE operator_jobs SET lease=?,deadline=?,target=?
                    WHERE key=? AND request=? AND deadline<=?""",
                    (self.lease, now + 180, target, self.key, request, now)).rowcount:
                return None
            return db.execute("SELECT result,progress FROM operator_jobs WHERE key=?", (self.key,)).fetchone()

    def _owns(self, db):
        return db.execute("SELECT 1 FROM operator_jobs WHERE key=? AND lease=? AND deadline>?",
                          (self.key, self.lease, int(time.time()))).fetchone() is not None

    def _held(self):
        with self.agent.store() as db:
            self.client._guard(db)
            return self._owns(db)

    def _current(self):
        return self.client.resource(dict(action="host_check", **self.target))["current"] is True and self._held()

    def _invite(self, action, **params):
        return self.client._send(dict(action=action, **self.target, **params), channel="recruit")

    def _eligible(self, **params):
        return self._invite("eligible", mode=self.cfg.mode, **params)["current"] is True and self._held()

    def _checkpoint(self, db, progress):
        self.client._guard(db)
        if not db.execute("UPDATE operator_jobs SET progress=? WHERE key=? AND lease=? AND deadline>?",
                          (encode(progress), self.key, self.lease, int(time.time()))).rowcount:
            raise ValueError

    def _expired(self, completed, prior, person):
        # No application exists. Retain the identity and free only this
        # reservation, atomically with its original position in the receipt.
        if not self._current():
            raise ValueError
        if self.cfg.self_start:
            # A crash can leave a saved token just before activation.
            child = hiring._child(self.fleet, self.agent, prior)
            with child.store() as db:
                saved = hiring._offer(db, prior["operation"])
            if saved and hiring._conclude(child, prior, "expired", unused=True) != "expired":
                raise ValueError
        with self.agent.store(write=True) as db:
            workspace, reference, _ = hiring._authority(db, self.cfg)
            if not db.execute("""UPDATE operator_hires SET state='expired'
                    WHERE operation=? AND identity=? AND public_key=? AND state IN ('ready','expired')
                    AND workspace=? AND parent_ref=? AND terms=? AND profile=? AND self_start=?""",
                    (prior["operation"], prior["identity"], prior["public_key"], workspace, reference,
                     hiring._terms(self.cfg), encode(person), self.cfg.self_start)).rowcount:
                raise ValueError
            completed.append(dict(name=person["name"], state="expired"))
            self._checkpoint(db, completed)

    def _one(self, completed, operation, person, closed=None):
        index = len(completed)

        def checkpoint(db):
            # A new worker can apply and even leave before the next host sweep.
            # Make its invitation receipt durable as soon as it can run.
            self._checkpoint(db, [*completed, result])

        if closed:
            # Record the original application without activating a withdrawn
            # worker or consulting a later application from the same signer.
            result = dict(name=person["name"], application=closed["application"])
            if not self._current():
                raise ValueError
            hiring._activate(self.agent, self.cfg, operation, self_start=False, checkpoint=checkpoint,
                             closed=closed["state"])
            return result
        if not self._eligible(index=index):
            raise ValueError
        if self.cfg.mode == "email":
            email = hiring.provision(self.agent, self.cfg, operation, person,
                                     current=lambda: self._eligible(index=index))
            reply = self._invite("fulfill", index=index, email=email)
            if reply["state"] != "queued":
                raise ValueError
            result = dict(name=person["name"], state="queued")
        else:
            child = hiring.prepare_private(self.agent, self.cfg, operation, person,
                                            current=self._held, fleet=self.fleet)
            def issue():
                return self._invite("fulfill", index=index, identity=child.identity,
                                    public_key=wire.public_key(child, create=False))
            if self.cfg.self_start:
                result = dict(name=person["name"], state="invited")
                hiring._stage_private(self.agent, self.cfg, operation, child, issue, self._current,
                                      checkpoint=checkpoint)
                return result
            reply = issue()
            if reply["state"] == "invited":
                code = reply["invitation"]
                if wire._destination(code)[0] != self.client.workspace or not self._current():
                    raise ValueError

                def send(packet):
                    if not self._held():
                        raise ValueError
                    return self.client.transport(packet)
                send.studio_origin = self.cfg.origin
                receipt = wire.join(child, code, person, send)
            elif reply["state"] in ("submitted", "placed"):
                # A previous join may have committed just before the host lost its response.
                receipt = wire._send(child, "status", {}, self.client.transport, observe=True)
            else:
                raise ValueError
            if receipt["state"] not in ("submitted", "placed"):
                raise ValueError
            result = dict(name=person["name"], application=receipt["id"])
        if not self._held():
            raise ValueError
        hiring._activate(self.agent, self.cfg, operation, self_start=False, checkpoint=checkpoint)
        return result

    def _release_unused(self, db):
        # Only a fresh signed answer that *none* of the remaining invitations
        # exists can free reservations. Never discard a pending mailbox effect.
        if not self.unissued:
            return
        workspace, reference, _ = hiring._authority(db, self.cfg)
        rows = {r["operation"]: r for r in hiring._slots(db)}
        for operation, person in self.unissued:
            row = rows.get(operation)
            if not row:
                continue
            if (row["workspace"] != workspace or row["parent_ref"] != reference
                    or row["terms"] != hiring._terms(self.cfg) or row["profile"] != encode(person)
                    or bool(row["self_start"]) != self.cfg.self_start or row["inbox"]
                    or row["state"] != "draft" and not (self.cfg.mode == "private" and row["state"] == "ready")):
                raise ValueError
            db.execute("UPDATE operator_hires SET state='unused' WHERE operation=?", (operation,))

    def _execute(self, completed):
        method, args = self.job["method"], self.job["arguments"]
        if method == "capacity" and args == {}:
            status = hiring.summary(self.agent, self.cfg)
            return {k: status[k] for k in ("mode", "max_agents", "used", "remaining")}
        if method != "launch_workers" or not isinstance(args, dict):
            return None
        try:
            people = _profiles(args, self.cfg)
        except ValueError:
            return None
        work = [("job-" + digest([self.key, i]), people[i]) for i in range(len(completed), len(people))]
        # Resolve the first unfinished position under the original identity.
        # Only then ask for capacity for any still unissued batch.
        while work:
            progress = dict(completed=len(completed)) if completed else {}
            if self.cfg.mode == "private":
                with self.agent.store() as db:
                    prior = next((r for r in hiring._slots(db) if r["operation"] == work[0][0]), None)
                    if prior and prior["state"] in ("ready", "expired"):
                        progress["recover"] = digest([prior["identity"], prior["public_key"]])
            check = self._invite("eligible", mode=self.cfg.mode, **progress)
            if not self._held():
                raise ValueError
            if check.get("expired") is True:
                if "recover" not in progress or check["current"] is not False:
                    raise ValueError
                self._expired(completed, prior, work.pop(0)[1])
                continue
            if check["current"] is not True:
                if check.get("unissued") is True:
                    self.unissued = work
                return _outcome(completed, work) if completed else None
            closed = check.get("closed")
            if closed and (self.cfg.self_start or "recover" not in progress
                           or len(people) == 1 and closed["state"] == "left"):
                return None
            if self.cfg.self_start:
                try:
                    if not self.cfg.grants:
                        raise ValueError
                    hiring._pins(self.cfg)
                except ValueError:
                    if completed:
                        return _outcome(completed, work)
                    return dict(people=completed,state="unavailable",
                                reason="The worker host has no usable private inference grant.")
            batch = work[:1] if closed or check.get("resume") is True else work
            try:
                slots = hiring._reserve_many(self.agent, self.cfg, batch, self._current)
            except hiring.Capacity:
                return _outcome(completed, work) if completed else None
            if "recover" in progress and digest([slots[0]["identity"], slots[0]["public_key"]]) != progress["recover"]:
                raise ValueError
            for op, person in batch:
                completed.append(self._one(completed, op, person, closed))
            work = work[len(batch):]
        return _outcome(completed)

    def run(self):
        prior = self._claim()
        if prior is None:
            return "busy"
        try:
            if not self._current():
                return "held"
            if prior["result"]:
                result = json.loads(prior["result"])
            else:
                response = self._execute(json.loads(prior["progress"]))
                result = dict(state="succeeded" if response is not None else "failed", response=response or {})
                # Persist before dispatch. The signed client rechecks the local
                # authority even if it changed while the operation ran.
                with self.agent.store(write=True) as db:
                    self.client._guard(db, settle=True)
                    if not db.execute("UPDATE operator_jobs SET result=? WHERE key=? AND lease=? AND deadline>?",
                                      (encode(result), self.key, self.lease, int(time.time()))).rowcount:
                        return "held"
                    self._release_unused(db)
            receipt = self.client.resource(dict(action="host_finish", **self.target, **result))
            state = receipt["state"]
            if receipt["id"] != self.target["id"] or state not in (result["state"], "withheld"):
                return "held"
            with self.agent.store(write=True) as db:
                db.execute("DELETE FROM operator_jobs WHERE key=? AND lease=?", (self.key, self.lease))
            return "completed" if state == "succeeded" else state
        finally:
            with self.agent.store(write=True) as db:
                db.execute("UPDATE operator_jobs SET deadline=0 WHERE key=? AND lease=?", (self.key, self.lease))


def _pending(db, reference):
    if "target" not in (r[1] for r in db.execute("PRAGMA table_info(operator_jobs)")):
        return []
    return db.execute("""SELECT key,target,result FROM operator_jobs
        WHERE target IS NOT NULL AND result!='' AND deadline<=? AND json_extract(target,'$[0]')=?""",
        (int(time.time()), reference)).fetchall()


def _confirm(client, host, jobs):
    """An accepted finish disappears from the queue even if its reply was lost."""
    with client.agent.store() as db:
        pending = _pending(db, client.reference)
    for key, target, raw in pending:
        reference, original, number = json.loads(target)
        if (reference != client.reference or key != digest([client.workspace, original, number])
                or original == host and any(job["id"] == number for job in jobs)):
            continue
        result = json.loads(raw)
        try:
            receipt = client.resource(dict(action="host_finish", host=original, id=number,
                                          state=result["state"], outcome=digest([result["state"], result["response"]])))
        except (ValueError, OSError):
            yield "held"
            continue
        if receipt.get("id") == number and receipt.get("state") in (result["state"], "withheld"):
            with client.agent.store(write=True) as db:
                db.execute("DELETE FROM operator_jobs WHERE key=? AND result=? AND deadline<=?",
                           (key, raw, int(time.time())))
            yield "completed" if receipt["state"] == "succeeded" else receipt["state"]
        else:
            yield "held"


def serve(fleet, cfg, *, transport=None, wake=False):
    """Publish a short-lived offer and attempt each pending signed job at most once this sweep."""
    try:
        agent = Agent(fleet.slot(cfg.parent))
        hiring._parent(agent, cfg)
        with agent.store() as db:
            if db.execute("SELECT paused FROM person").fetchone()[0]:
                return "paused"
            _, reference, _ = hiring._authority(db, cfg)
            # Allow at least one regular poll and 30 seconds of headroom.
            # Work hints and outstanding receipts go straight to pickup.
            check_idle = (not wake and int(os.environ.get("AGENT_POLL_SECONDS", "60")) <= 60
                          and not _pending(db, reference))
        send = transport or wire.https(cfg.origin)
        if getattr(send, "studio_origin", cfg.origin) != cfg.origin:
            return "held"
        client = agent_resources.Client(agent, send)
        host, audience = _offer(client, cfg, check_idle=check_idle)
        if host is None:
            return "idle"
        jobs = client.resource(dict(action="host_pull", host=host))["jobs"]
        outcomes = set(_confirm(client, host, jobs))
        for job in jobs:
            if job["public_key"] not in audience:
                return "held"
            try:
                outcomes.add(_Job(fleet, cfg, client, host, job).run())
            except Exception:
                outcomes.add("held")
        return next((s for s in ("held", "withheld", "failed", "busy", "completed") if s in outcomes), "idle")
    except Exception:
        # Worker diagnostics must never expose an inbox, identity, provider error or invitation.
        return "check host"
