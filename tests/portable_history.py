"""Historical transfers for disposable test rosters.

Run the existing worker on its own SQLite store, then seed the saved receipts
that predate signed worker review. No production code imports this fixture.
"""
from contextlib import closing, contextmanager
from dataclasses import replace
import json
import sqlite3
from unittest.mock import patch
from uuid import uuid4

from studio import agent_local, agent_tools, agent_wasm as wasm, client_expenses, org_expenses, org_skills
from studio import agent_connector, org_portable_tools as registry
from studio.agent_connector import Unavailable, operation_key
from studio.agent_store import digest, encode, identifier


def select(agent, ref, *, version):
    """Recreate an existing private selection, then exercise normal reselection."""
    binding = agent._binding
    operation = operation_key(binding, "tool", ref, version)
    with agent.store(write=True) as db:
        checksum = digest(agent._selected(db, "tool", ref, version))
        db.execute("INSERT OR IGNORE INTO selected VALUES(?, 'tool', ?, ?, ?, ?, ?, 'queued', '', ?)",
                   (operation, ref, version, checksum, binding.workspace, binding.revision, agent_local.now()))
    return agent.share("tool", ref, version=version)


@contextmanager
def _worker(db, key):
    """Copy one synthetic history. Only newly measured worker runs flow back."""
    with closing(sqlite3.connect(":memory:")) as worker:
        worker.row_factory = sqlite3.Row
        agent_tools.install(worker)
        client_expenses.install(worker)
        for table, selector in (
            ("agent_tools", "id=%s"),
            ("agent_tool_versions", "tool=%s"),
            ("agent_tool_runs", "tool=%s"),
            ("agent_tool_holdouts", "ref IN (SELECT ref FROM agent_tool_runs WHERE tool=%s)"),
        ):
            for row in db.execute(f"SELECT * FROM {table} WHERE {selector}", (key,)):
                worker.execute(f"INSERT INTO {table} VALUES({','.join('?' for _ in row)})", tuple(row))
        # A standalone store expects the checker to be the final signer.
        # Use the real roster and native approvals instead of inventing a vote.
        approved = agent_tools._approved

        def current(source, row, now):
            return registry._approved(db, row, now) if source is worker else approved(source, row, now)

        with patch.object(agent_tools, "_approved", current):
            yield worker
        for row in worker.execute("""SELECT r.*, u.objective, u.state FROM agent_tool_runs r
                                   JOIN org_cost_usage u ON u.usage_ref=r.ref ORDER BY r.rowid"""):
            org_expenses.record(db, row["created"], actor=row["actor"], objective=row["objective"],
                                kind="tools", usage_ref=row["ref"], state=row["state"])
            db.execute("INSERT INTO agent_tool_runs VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", tuple(row)[:-2])
            if row["phase"] in ("review", "transfer"):
                version = worker.execute("""SELECT validation,state,evidence FROM agent_tool_versions
                    WHERE tool=? AND version=?""", (key, row["version"])).fetchone()
                db.execute("""UPDATE agent_tool_versions SET validation=%s,state=%s,evidence=%s
                           WHERE tool=%s AND version=%s""", (*version, key, row["version"]))
                if version["evidence"] == row["ref"]:
                    holdout = worker.execute("SELECT cases FROM agent_tool_holdouts WHERE ref=?", (row["ref"],)).fetchone()
                    if holdout:
                        db.execute("INSERT INTO agent_tool_holdouts VALUES(%s,%s)", (row["ref"], holdout[0]))
                    result = json.loads(row["result"])
                    registry._log(db, result, row["actor"], row["created"], version["state"],
                                  result["error"] or "All unseen cases matched.", evidence=row["proof"],
                                  fallback=registry._version(db, key, row["version"])[0]["fallback"])


def evaluate(db, actor, tool_id, version, cases, *, objective, request_id, now):
    registry._actor(db, actor)
    row, _ = registry._version(db, tool_id, version)
    request = agent_tools._request(actor, objective, request_id, "review", [tool_id, version, row["digest"], cases])
    if old := registry._cached(db, request):
        return old
    registry._independent(db, row, actor, now)
    with _worker(db, tool_id) as worker:
        return agent_tools.evaluate(worker, actor, tool_id, version, cases, objective=objective,
                                    request_id=request_id, now=now)


def execute(db, actor, tool_id, version, value, *, now, **request):
    registry._actor(db, actor)
    row, _ = registry._version(db, tool_id, version)
    if not registry._available(db, actor, row, request.get("shared_only", False), now):
        raise ValueError("This tool is unavailable or no longer approved.")
    with _worker(db, tool_id) as worker:
        return agent_tools.execute(worker, actor, tool_id, version, value, now=now, **request)


def import_candidate(db, actor, data, *, now):
    """Stage an explicitly selected manifest for independent review, not execution."""
    registry._actor(db, actor)
    if type(data) is not dict or set(data) != {"manifest", "digest"}:
        raise ValueError("Only a selected artifact may be transferred.")
    manifest = agent_tools._verified(data["manifest"], data["digest"])
    checksum = wasm.digest(manifest)
    name = manifest["name"]
    tool = db.execute("SELECT * FROM agent_tools WHERE author=%s AND name=%s", (actor,name)).fetchone()
    ident = tool["id"] if tool else uuid4().hex
    parent = (tool["shared"] or tool["personal"]) if tool else 0
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM agent_tool_versions WHERE tool=%s",
                         (ident,)).fetchone()[0]
    check = dict(ok=None, total=None, passed=None, draft_for=tool["shared"] if tool else 0)
    if not tool:
        db.execute("INSERT INTO agent_tools(id,author,name) VALUES(%s,%s,%s)", (ident,actor,name))
    db.execute("""INSERT INTO agent_tool_versions
        (tool,version,parent,manifest,digest,origin,created,validation,state)
        VALUES(%s,%s,%s,%s,%s,'transfer',%s,%s,'private')""",
        (ident,version,parent,wasm.canonical(manifest),checksum,now,wasm.canonical(check)))
    return dict(id=ident, version=version, digest=checksum)


def submit(db, actor, tool_id, version, *, now, reviewer=None):
    """Share a candidate for checking. No other agent can run it yet."""
    registry._actor(db, actor)
    row, _ = registry._version(db, tool_id, version)
    current = registry._reviewer(db, row)
    target = current if reviewer is None else reviewer
    if (row["author"] != actor or not registry._current_proposal(db, row, now) or row["state"] != "private"
            or not target or actor == target or target != current):
        raise ValueError("Submit your current private version to an independent reviewer.")
    registry._actor(db, target)
    org_skills.submit_portable(db, row)
    db.execute("""UPDATE agent_tool_versions SET reviewer=%s,state='pending',fallback=%s
                  WHERE tool=%s AND version=%s""", (target, row["shared"], tool_id, version))
    registry._log(db, row, actor, now, "submit", "Independent review requested.", fallback=row["shared"])
    return target


class Studio(agent_connector.Studio):
    """Exercise the old client handoffs against historical fixture data."""

    def session(self, identity):
        binding = super().session(identity)
        with self._db() as db:
            try:
                self._check_method_access(db, binding)
            except Unavailable:
                return binding
        return replace(binding, can_use_methods=True)

    def send(self, binding, item, payload):
        if item["kind"] != "tool":
            return super().send(binding, item, payload)
        operation = item["operation"]
        if (binding.workspace != item["workspace"] or digest(payload) != item["digest"]
                or operation != operation_key(binding, "tool", item["ref"], item["version"])):
            raise Unavailable("The selected item or workspace changed. Review the selection.")
        with self._db(write=True) as db:
            if not self._prior(db, binding, item):
                if binding.revision != item["revision"]:
                    raise Unavailable("The Studio revision changed. Reselect the item before sharing.")
                now, goal = self._now(), org_expenses.current(db)
                data = import_candidate(db, self.actor, payload["tool"], now=now)
                reviewer = submit(db, self.actor, data["id"], data["version"], now=now)
                receipt = dict(id=data["id"], version=data["version"], digest=data["digest"],
                               reviewer=reviewer, review="pending")
                db.execute("""INSERT INTO org_portable_operations
                    (operation,actor,identity,kind,digest,revision,objective,state,material,receipt,created)
                    VALUES(%s,%s,%s,'tool',%s,%s,%s,'shared','',%s,%s)""",
                    (operation, self.actor, binding.identity, item["digest"], binding.revision, goal, encode(receipt), now))
                return dict(receipt, operation=operation, state="shared")
        return super().send(binding, item, payload)

    def evaluate_tool(self, binding, card, *, cases, operation, objective):
        """Run the submitted and independent cases under the first reviewer's authority."""
        with self._db(write=True) as db:
            key, version, now = self._pending_tool(db, binding, card)
            self._check(db, binding.identity, "review", expected=binding)
            return evaluate(db, self.actor, key, version, cases,
                                        objective=objective, request_id=identifier(operation), now=now)

    def use_shared(self, binding, entry, value, *, operation, objective=None, objective_ref=None, reply=None):
        with self._db(write=True) as db:
            key, request = self._run_request(db, binding, entry, operation, objective, objective_ref, reply)
            return execute(db, self.actor, *key, value, shared_only=True, **request)
