"""An optional Studio service bound to one *authenticated* member.

Construct on the trusted side of the workspace boundary. A portable ID,
archive, operation key or model response never authenticates a member.
No vendor credential is passed to a client or stored in a transfer.
"""
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import json
import re
import time
from uuid import uuid4

from . import org_portable_tools as agent_tools, org_expenses
from .client_connector import Unavailable, WorkspaceOffline, operation_key
from .agent_store import digest, encode, identifier, text


_KINDS = {"memory", "result", "tool", "read", "use", "publication", "relay", "review", "tool_signoff"}
_METHOD_ACCESS = frozenset(("read", "use"))
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_portable_space (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), id TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_portable_access (
        actor TEXT PRIMARY KEY REFERENCES org_members(id), identity TEXT UNIQUE NOT NULL,
        revision BIGINT NOT NULL, kinds TEXT NOT NULL, expires BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_portable_operations (
        operation TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES org_members(id), identity TEXT NOT NULL,
        kind TEXT NOT NULL, digest TEXT NOT NULL, revision BIGINT NOT NULL, objective TEXT NOT NULL,
        state TEXT NOT NULL, material TEXT NOT NULL, receipt TEXT NOT NULL, created BIGINT NOT NULL, ordinal BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE NOT NULL)"""
)


def install(db):
    for statement in _SCHEMA:
        db.execute(statement)
    db.execute("INSERT INTO org_portable_space VALUES(1,%s) ON CONFLICT(singleton) DO NOTHING", (uuid4().hex,))
    return db.execute("SELECT id FROM org_portable_space").fetchone()[0]


def _present(db):
    return db.table_exists("org_portable_access")


@dataclass(frozen=True, slots=True)
class Binding:
    workspace: str
    actor: str
    identity: str
    revision: int
    relay: bool = field(default=False, compare=False)
    peers: tuple = field(default=(), compare=False)
    _current: Callable[[object], bool] | None = field(default=None, compare=False, repr=False)

    # A hint for planning only. The transaction always checks the live grant.
    can_use_methods: bool = field(default=False, compare=False)

    def during(self, assigned):
        """Restrict one call on the trusted host. Never change the connected session."""
        return replace(self, _current=assigned)


def _live(db, actor, identity, now):
    return db.execute("""SELECT a.* FROM org_portable_access a JOIN org_members m ON m.id=a.actor
        WHERE a.actor=%s AND a.identity=%s AND a.expires>%s AND m.active=1 AND NOT EXISTS(
            SELECT 1 FROM org_reading r WHERE r.member_id=m.id)""", (actor, identity, now)).fetchone()


@contextmanager
def _hosted_database(workspace, write):
    # The base personal wheel and local adapters need no PostgreSQL driver.
    try:
        from psycopg import OperationalError
    except ImportError:
        with workspace.org_database(write=write) as db:
            yield db
        return
    opened = False
    try:
        with workspace.org_database(write=write) as db:
            opened = True
            yield db
    except OperationalError:
        if write and opened:
            raise OSError("The Studio commit is unconfirmed. Check the original operation.") from None
        raise WorkspaceOffline("Studio is offline. Reconnect to the original workspace.") from None


def workspace_database(workspace, *, write=False):
    """Use the authorized shared workspace, including across reconnects."""
    if not hasattr(workspace, "org_database"):
        raise WorkspaceOffline("Reconnect to the original Studio workspace.")
    return _hosted_database(workspace, write)


class Studio:
    def __init__(self, workspace, actor, *, transport=None, verify_outcome=None, clock=time.time):
        self.workspace, self.actor = workspace, identifier(actor)
        self.transport, self.clock = transport, clock
        self.verify_outcome = verify_outcome

    def _db(self, write=False):
        return workspace_database(self.workspace, write=write)

    def _now(self):
        return int(self.clock())

    def authorize(self, agent, *, kinds, expires, peers=(), hosted_peers=()):
        """Owner operation only. This never grants a role or provider access."""
        kinds = sorted(set(kinds))
        if (not kinds or not set(kinds) <= _KINDS or type(expires) is not int or expires <= self._now()):
            raise ValueError("Specify the allowed operations and an expiration time.")
        with self._db(write=True) as db:
            prior = db.execute("SELECT * FROM org_portable_access WHERE actor=%s", (self.actor,)).fetchone()
            revision = 1
            if prior:
                if prior["identity"] != agent.identity and prior["expires"] > self._now():
                    raise Unavailable("Revoke the earlier association before switching agents.")
                revision = prior["revision"] + 1
            if not db.execute("SELECT 1 FROM org_members WHERE id=%s AND active=1", (self.actor,)).fetchone():
                raise Unavailable("Choose an active Studio member.")
            db.execute("""INSERT INTO org_portable_access VALUES(%s,%s,%s,%s,%s)
                ON CONFLICT(actor) DO UPDATE SET identity=excluded.identity, revision=excluded.revision,
                kinds=excluded.kinds, expires=excluded.expires""",
                (self.actor, agent.identity, revision, encode(kinds), expires))
            from . import org_agent_relay
            org_agent_relay.configure(db, self.actor, kinds, peers, hosted_peers)
            return self._check(db, agent.identity)

    def revoke(self, agent):
        with self._db(write=True) as db:
            if not _present(db):
                return False
            return bool(db.execute("""UPDATE org_portable_access SET revision=revision+1,expires=0,kinds='[]'
                WHERE actor=%s AND identity=%s AND expires>0""", (self.actor, agent.identity)).rowcount)

    def bump(self, agent):
        """Invalidate offline selections after a change to scope or destination."""
        with self._db(write=True) as db:
            self._check(db, agent.identity)
            db.execute("UPDATE org_portable_access SET revision=revision+1 WHERE actor=%s", (self.actor,))
            return self._check(db, agent.identity)

    def _check(self, db, identity, *kinds, expected=None):
        row = _present(db) and _live(db, self.actor, identity, self._now())
        allowed = set(json.loads(row["kinds"])) if row else set()
        if not row or not set(kinds) <= allowed:
            raise Unavailable("Reconnect with current Studio permission for this operation.")
        space = db.execute("SELECT id FROM org_portable_space").fetchone()[0]
        binding = Binding(space, self.actor, identity, row["revision"], "relay" in allowed,
                          can_use_methods=_METHOD_ACCESS <= allowed)
        if expected and binding != expected:
            raise Unavailable("The Studio revision changed. Reconnect and review this selection.")
        # Recheck after acquiring the workspace transaction. A queued write
        # can outlive the assignment that initiated it.
        if expected and expected._current is not None and not expected._current(db):
            raise Unavailable("The assignment was withdrawn.")
        return binding

    def session(self, identity):
        with self._db() as db:
            binding = self._check(db, identity)
            if binding.relay:
                from . import org_agent_relay
                binding = replace(binding, peers=org_agent_relay.contacts(db, self.actor, self._now()))
            return binding

    def relay_send(self, binding, item):
        from . import org_agent_relay
        return org_agent_relay.send(self, binding, item)

    def relay_read(self, binding):
        from . import org_agent_relay
        return org_agent_relay.read(self, binding)

    def relay_acknowledge(self, binding, operations):
        from . import org_agent_relay
        return org_agent_relay.acknowledge(self, binding, operations)

    def check_reply(self, binding, proof):
        """Validate one current reply without returning any dialogue."""
        with self._db() as db:
            self._check_reply(db, binding, proof)

    def _check_reply(self, db, binding, proof):
        from . import org_agent_relay
        from .agent_relay import _content, _key
        self._check(db, binding.identity, "relay", expected=binding)
        operation, question, reply = proof
        now = self._now()
        sender = org_agent_relay._stamp(self.actor, binding.identity, binding.revision)
        final = _key(binding.workspace, "", "", operation, "reply")
        previous = None
        for op, checksum, kind in ((operation, question, "question"), (final, reply, "reply")):
            row = db.execute("""SELECT x.*,e.title,e.body FROM org_portable_relay x JOIN org_events e
                ON e.id=x.event AND e.member_id=x.sender AND e.peer_id=x.recipient AND e.kind='handoff'
                WHERE x.operation=%s AND x.kind=%s AND x.checksum=%s""", (op, kind, checksum)).fetchone()
            if (not row or _content(row["sender"], row["recipient"], kind, row["parent"],
                                    row["title"], row["body"]) != checksum):
                raise Unavailable("The original peer reply is no longer available.")
            if previous is None:
                if (row["sender"] != self.actor or row["source"] != sender or row["parent"] or
                        row["target"] != org_agent_relay._target(db, self.actor, row["recipient"], now)):
                    raise Unavailable("The original peer permission changed.")
                previous = row
            elif (row["parent"] != operation or row["recipient"] != self.actor or row["target"] != sender
                    or row["sender"] != previous["recipient"] or row["source"] != previous["target"]):
                raise Unavailable("The peer reply is not for this question.")
        org_agent_relay._visible(db, now, row["event"], operation)

    def directory(self, binding):
        """Return roles for live relay contacts only, keyed by their authorized destinations."""
        from . import org_agent_relay
        with self._db() as db:
            self._check(db, binding.identity, "relay", expected=binding)
            return {peer: (target, db.execute("SELECT role FROM org_members WHERE id=%s", (peer,)).fetchone()[0])
                    for peer, target in org_agent_relay.contacts(db, self.actor, self._now())}

    def _entries(self, db, binding, *, operation="", tools_only=False):
        self._check(db, binding.identity, "read", expected=binding)
        tools = {}
        for card in agent_tools.discover(db, self.actor, shared_only=True, now=self._now()):
            tools[(card["author"], card["id"], card["version"], card["digest"])] = card
        for row in db.execute("""SELECT * FROM org_portable_operations
            WHERE state='shared' AND (%s='' OR operation=%s) AND (NOT %s OR kind='tool')
            ORDER BY ordinal DESC""", (operation, operation, tools_only)):
            grant = _live(db, row["actor"], row["identity"], self._now())
            if (not grant or grant["revision"] != row["revision"]
                    or row["kind"] not in json.loads(grant["kinds"])):
                continue
            base = dict(operation=row["operation"], actor=row["actor"], kind=row["kind"],
                        digest=row["digest"], revision=row["revision"])
            if row["kind"] == "tool":
                ref = json.loads(row["receipt"])
                card = tools.pop((row["actor"], ref["id"], ref["version"], ref["digest"]), None)
                if card:
                    yield dict(base, **card)
            elif row["kind"] in ("memory", "result"):
                yield dict(base, text=row["material"])
        # A tool authored in Studio has no transfer operation. Give that exact
        # release a stable reference. A transfer must always pass the grant
        # checks above, even on a lookup restricted to a single operation.
        for card in tools.values():
            source = "studio:" + digest([binding.workspace, card["id"], card["version"], card["digest"]])
            if operation and source != operation:
                continue
            origin, = db.execute("SELECT origin FROM agent_tool_versions WHERE tool=%s AND version=%s",
                                 (card["id"], card["version"])).fetchone()
            if origin != "transfer":
                yield dict(card, operation=source, actor=card["author"], kind="tool", revision=card["version"])

    def tool_reviews(self, binding):
        """Return just the versions waiting for this manager, without private cases."""
        with self._db() as db:
            self._check(db, binding.identity, "tool_signoff", expected=binding)
            return agent_tools.versions(db, self.actor, review=True, now=self._now())

    def _pending_tool(self, db, binding, card):
        self._check(db, binding.identity, "tool_signoff", expected=binding)
        now = self._now()
        for current in agent_tools.versions(db, self.actor, review=True, now=now):
            if current == card:
                return current["id"], current["version"], now
        raise Unavailable("Refresh the review before deciding this version.")

    def review_source(self, binding, card):
        """Inspect the exact submitted program. This neither runs it nor grants access."""
        with self._db() as db:
            key, version, now = self._pending_tool(db, binding, card)
            return agent_tools.implementation(db, self.actor, key, version, now=now)

    def evaluate_tool(self, binding, card, *, cases, operation, objective):
        """Run the submitted and independent cases under the first reviewer's authority."""
        with self._db(write=True) as db:
            key, version, now = self._pending_tool(db, binding, card)
            self._check(db, binding.identity, "review", expected=binding)
            return agent_tools.evaluate(db, self.actor, key, version, cases,
                                        objective=objective, request_id=identifier(operation), now=now)

    def decide_tool(self, binding, card, *, decision, reason):
        """Sign the reviewed version or return it to its author for revision."""
        with self._db(write=True) as db:
            key, version, now = self._pending_tool(db, binding, card)
            if decision == "reject":
                agent_tools.reject(db, self.actor, key, version, now=now, reason=reason)
                return "rejected"
            if decision != "approve":
                raise ValueError("Choose approve or reject.")
            released = agent_tools.approve(db, self.actor, key, version, now=now, reason=reason)
            return "published" if released else "endorsed"

    def tool_decision(self, binding, key, version):
        """Recover this manager's receipt after a lost reply, even after the queue moves on."""
        with self._db() as db:
            self._check(db, binding.identity, "tool_signoff", expected=binding)
            if not agent_tools.installed(db):
                return None
            row = db.execute("""SELECT tool, version, digest, actor, decision, created
                FROM agent_tool_decisions WHERE actor=%s AND tool=%s AND version=%s
                AND decision IN ('checked','rejected','endorse','approve','reject') ORDER BY id DESC LIMIT 1""",
                (self.actor, key, version)).fetchone()
            return dict(row) if row else None

    def _check_method_access(self, db, binding):
        self._check(db, binding.identity, *_METHOD_ACCESS, expected=binding)

    def methods(self, binding):
        """Fetch approved, executable descriptions without sending any personal query or input."""
        with self._db() as db:
            self._check_method_access(db, binding)
            return list(self._entries(db, binding, tools_only=True))

    def search(self, binding, query):
        query = text(query, 512).casefold()
        with self._db() as db:
            found = []
            for item in self._entries(db, binding):
                topic = " ".join(item.get(k, "") for k in ("text", "name", "purpose"))
                if query in topic.casefold():
                    found.append({k: v for k, v in item.items() if k != "text"})
            return found

    def _resolve(self, db, binding, entry):
        if not isinstance(entry, dict) or not entry.get("operation"):
            raise ValueError("Select a specific search result.")
        item = next(self._entries(db, binding, operation=entry["operation"]), None)
        if not item or any(item.get(k) != entry.get(k) for k in ("actor", "kind", "digest", "revision", "id", "version")):
            raise Unavailable("That contribution is no longer current. Search again.")
        return item

    def retrieve(self, binding, entry):
        with self._db() as db:
            return self._resolve(db, binding, entry)

    def use_shared(self, binding, entry, value, *, operation, objective=None, objective_ref=None, reply=None):
        # The normal worker sends only a stable cost reference, never its private objective.
        if isinstance(objective, str) and objective_ref is None:
            objective_ref = org_expenses.objective_id(objective)
        elif objective is not None or not isinstance(objective_ref, str) or not re.fullmatch(
                r"goal:[0-9a-f]{32}", objective_ref):
            raise ValueError("Choose one objective or its accounting reference.")
        with self._db(write=True) as db:
            self._check_method_access(db, binding)
            if reply is not None:
                # Validate the wake and the tool under the same workspace lock.
                self._check_reply(db, binding, reply)
            item = self._resolve(db, binding, entry)
            if item["kind"] != "tool":
                raise ValueError("Select an independently approved tool.")
            return agent_tools.execute(db, self.actor, item["id"], item["version"], value,
                    objective=objective_ref,
                    request_id=digest([binding.identity, identifier(operation)]),
                    now=self._now(), shared_only=True)

    def withdrawn(self, binding, operation):
        """Check for cancellation before a restored queue sends any content."""
        with self._db() as db:
            self._check(db, binding.identity, expected=binding)
            return bool(db.execute("""SELECT 1 FROM org_portable_operations
                WHERE operation=%s AND actor=%s AND identity=%s AND state='withdrawn'""",
                (operation, self.actor, binding.identity)).fetchone())

    def withdraw(self, binding, operation, selection=None):
        """Retire one author's selection, even if its transfer is still in flight."""
        with self._db(write=True) as db:
            self._check(db, binding.identity, expected=binding)
            row = db.execute("""SELECT kind,state,receipt FROM org_portable_operations
                WHERE operation=%s AND actor=%s AND identity=%s""",
                (operation, self.actor, binding.identity)).fetchone()
            if not row:
                if selection is None:
                    return False
                kind = selection["kind"]
                if (kind not in ("memory", "result", "tool") or selection["workspace"] != binding.workspace
                        or operation != operation_key(binding, kind, selection["ref"], selection["version"])):
                    raise Unavailable("Reconnect to the original workspace to withdraw this selection.")
                self._check(db, binding.identity, kind, expected=binding)
                # A delayed sender or an older personal archive can still hold the
                # original selection. Fence it before accepting any material.
                db.execute("INSERT INTO org_portable_operations(operation,actor,identity,kind,digest,revision,objective,state,material,receipt,created) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (operation, self.actor, binding.identity, kind, selection["digest"], binding.revision,
                     "", "withdrawn", "", "{}", self._now()))
                return True
            if row["state"] != "shared":
                return row["state"] in ("withdrawn", "failed")
            if row["kind"] == "tool":
                details = json.loads(row["receipt"])
                agent_tools.withdraw(db, self.actor, details["id"], details["version"],
                                     now=self._now(), reason="The contributor withdrew this version.")
            db.execute("UPDATE org_portable_operations SET state='withdrawn',material='' WHERE operation=%s",
                       (operation,))
            return True

    def _prior(self, db, binding, item):
        self._check(db, binding.identity, item["kind"], expected=binding)
        row = db.execute("SELECT * FROM org_portable_operations WHERE operation=%s",
                         (item["operation"],)).fetchone()
        if row and (row["actor"], row["identity"], row["kind"], row["digest"]) != (
                self.actor, binding.identity, item["kind"], item["digest"]):
            raise Unavailable("This operation is already bound to different material.")
        return row

    def receipt(self, binding, item):
        """Observe the original transfer without submitting it or refreshing a grant."""
        if (binding.workspace != item["workspace"] or item["operation"] !=
                operation_key(binding, item["kind"], item["ref"], item["version"])):
            raise Unavailable("Reconnect to the original workspace for this selection.")
        with self._db() as db:
            row = self._prior(db, binding, item)
            if row and row["state"] != "unknown" and row["revision"] == item["revision"] == binding.revision:
                return _receipt(row)

    def send(self, binding, item, payload):
        """Publish a selected item once. Only approved external writes leave the transaction."""
        operation, kind = item["operation"], item["kind"]
        if (kind not in ("result", "memory", "tool", "publication")
                or binding.workspace != item["workspace"] or digest(payload) != item["digest"]
                or operation != operation_key(binding, kind, item["ref"], item["version"])):
            raise Unavailable("The selected item or workspace changed. Review the selection.")
        with self._db(write=True) as db:
            prior = self._prior(db, binding, item)
            if prior:
                if prior["state"] != "unknown":
                    if prior["state"] == "withdrawn":
                        return dict(operation=operation, state="withdrawn")
                    if prior["state"] == "shared" and prior["revision"] != binding.revision:
                        if binding.revision != item["revision"]:
                            raise Unavailable("Reselect this item for the new workspace revision.")
                        # Only a new, explicit and byte-identical selection can
                        # refresh visibility. Retain the prior review and receipt.
                        db.execute("UPDATE org_portable_operations SET revision=%s WHERE operation=%s",
                                   (binding.revision, operation))
                    return _receipt(prior)
                # A process might have died at any instruction after reserving
                # this operation. Even the first subsequent caller can only look.
                dispatch = False
                metadata = json.loads(prior["receipt"])
                approval = metadata["approval"]
            else:
                if binding.revision != item["revision"]:
                    raise Unavailable("The Studio revision changed. Reselect the item before sharing.")
                now = self._now()
                metadata, material, state = {}, "", "shared"
                objective = payload.get("objective") or org_expenses.current(db)
                if kind == "tool":
                    result = agent_tools.import_candidate(db, self.actor, payload["tool"],
                                      objective=objective, request_id=operation, now=now)
                    metadata = {k: result[k] for k in ("id", "version", "digest")}
                    if result.get("deferred") or result["ok"]:
                        metadata["review"] = "pending"
                        metadata["reviewer"] = agent_tools.submit(db, self.actor, result["id"],
                                                                  result["version"], now=now)
                    else:
                        state, metadata["reason"] = "failed", "The receiving workspace could not validate this version."
                elif kind == "publication":
                    # The operator adapter checks the existing provider grant
                    # and the precise approved content. A connector permission
                    # alone can never authorize publication.
                    if self.transport is None:
                        raise Unavailable("Attach the authorized publication service and its receipt reader.")
                    approval = self.transport.authorize(db, self.actor, item["digest"], now)
                    if not approval:
                        raise Unavailable("The destination needs approval for this exact publication.")
                    metadata["approval"] = identifier(approval)
                    dispatch, state = True, "unknown"
                    metadata["native"] = getattr(self.transport, "accounted_by_grant", False) is True
                    if not metadata["native"]:
                        org_expenses.record(db, now, objective=objective, kind="publication", actor=self.actor,
                                            usage_ref="publication:" + operation, state="pending")
                else:
                    material = text(payload["text"], 64000)
                db.execute("INSERT INTO org_portable_operations(operation,actor,identity,kind,digest,revision,objective,state,material,receipt,created) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (operation, self.actor, binding.identity, kind, item["digest"], binding.revision,
                     objective, state, material, encode(metadata), now))
                if kind != "publication":
                    return dict(metadata, operation=operation, state=state)
        try:
            return self._settle(operation, item["digest"], approval, metadata["native"],
                                payload["text"] if dispatch else None)
        except WorkspaceOffline:
            # A submission or readback may already have reached its destination.
            # Only a confirmed Studio receipt can settle the reservation.
            return dict(operation=operation, state="unknown",
                        reason="Reconnect to reconcile the original provider receipt.")

    def _settle(self, operation, checksum, approval, native, body):
        """Only definitive receipts settle. A missing result is never proof of absence."""
        unknown = dict(operation=operation, state="unknown",
                       reason="Awaiting the original provider receipt. Reconnect to check again.")
        if self.transport is None or native != (getattr(self.transport, "accounted_by_grant", False) is True):
            return unknown
        args = dict(operation=operation, actor=self.actor, digest=checksum, approval=approval)
        try:
            receipt = (self.transport.lookup(**args) if body is None
                       else self.transport.submit(text=body, **args))
        except OSError:
            return unknown
        if receipt is None:
            return unknown
        with self._db(write=True) as db:
            old = db.execute("SELECT * FROM org_portable_operations WHERE operation=%s", (operation,)).fetchone()
            if old["state"] != "unknown":
                return _receipt(old)
            if (not isinstance(receipt, dict) or any(receipt.get(k) != value for k, value in args.items())
                    or self.transport.verify(db, receipt) is not True):
                return unknown
            # Verification is a trusted service operation. A public ID alone
            # never constitutes a successful independent outcome.
            if receipt.get("state") not in ("accepted", "refused"):
                return unknown
            accepted = receipt["state"] == "accepted"
            try:
                details = {"reference": identifier(receipt.get("reference"))}
                if native and (accepted or receipt.get("usage_ref")):
                    # Native operators already account through their grant.
                    details["usage_ref"] = identifier(receipt.get("usage_ref"))
            except ValueError:
                return unknown
            now = self._now()
            if not native:
                org_expenses.record(db, now, actor=self.actor, objective=old["objective"],
                    kind="publication", usage_ref="publication:" + operation,
                    state="completed" if accepted else "failed", cost_micros=receipt.get("cost_micros"))
            if accepted and self.verify_outcome:
                evidence = self.verify_outcome(db, old["objective"], receipt)
                if evidence:
                    org_expenses.outcome(db, now, objective=old["objective"], evidence_ref=identifier(evidence))
            db.execute("UPDATE org_portable_operations SET state=%s,receipt=%s WHERE operation=%s",
                       (receipt["state"], encode(details), operation))
            return dict(details, operation=operation, state=receipt["state"])


def _receipt(row):
    return dict(json.loads(row["receipt"]), operation=row["operation"], state=row["state"])
