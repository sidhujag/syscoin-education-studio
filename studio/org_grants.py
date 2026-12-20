"""Standing permissions for one operation on one named integration target.

The caller authenticates the owner, checks deployment/Stop and owns the database
transaction. Reserve before dispatch, recheck before writing and settle even
after revocation. No network operation belongs in this module.
"""
from hashlib import sha256

from . import org_roster, org_store as store


SERVICE_ACTIONS = ("service_read", "service_write", "service_compute")
MANAGED_SERVICES = ("service_read", "service_compute")
EMAIL_ACTIONS = ("email_reply", "email_send")
ACTIONS = ("draft_pr", "social_read", "publish", "correct", "rpc_rollout", *SERVICE_ACTIONS, *EMAIL_ACTIONS)
MAX_DURATION = 90*store.DAY
_MAX = 2**53-1  # Integer USD micros must survive a browser round trip.
_FIELDS = {"action", "operation", "actor", "team", "target", "day_limit", "expires_at",
           "limit_micros", "max_micros", "evidence", "remedy", "confirm"}


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_grants'").fetchone() is not None


def managed(db):
    """Earlier permissions and earlier clients never opted in to managed tasks."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_managed_grants'").fetchone():
        return set()
    return {r[0] for r in db.execute("SELECT grant_id FROM org_managed_grants")}


def install(db):
    for ddl in (
        """CREATE TABLE IF NOT EXISTS org_grants(
            id INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 1,
            actor TEXT NOT NULL REFERENCES org_members(id), team INTEGER NOT NULL,
            action TEXT NOT NULL, target TEXT NOT NULL,
            created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
            day_limit INTEGER NOT NULL, limit_micros INTEGER NOT NULL, max_micros INTEGER NOT NULL,
            evidence TEXT NOT NULL, remedy TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active')""",
        """CREATE TABLE IF NOT EXISTS org_grant_members(
            grant_id INTEGER NOT NULL REFERENCES org_grants(id), member TEXT NOT NULL REFERENCES org_members(id),
            path TEXT NOT NULL, PRIMARY KEY(member, grant_id)) WITHOUT ROWID""",
        """CREATE TABLE IF NOT EXISTS org_grant_claims(
            id INTEGER PRIMARY KEY, grant_id INTEGER NOT NULL REFERENCES org_grants(id), revision INTEGER NOT NULL,
            actor TEXT NOT NULL REFERENCES org_members(id), action TEXT NOT NULL, target TEXT NOT NULL,
            request_id TEXT NOT NULL, evidence TEXT NOT NULL, started INTEGER NOT NULL, max_micros INTEGER NOT NULL,
            outcome TEXT NOT NULL DEFAULT 'pending', spent_micros INTEGER, receipt TEXT NOT NULL DEFAULT '',
            reported INTEGER, UNIQUE(action,target,request_id))""",
        """CREATE UNIQUE INDEX IF NOT EXISTS org_grant_unresolved
            ON org_grant_claims(action,target,evidence) WHERE outcome IN ('pending','unknown')""",
        "CREATE INDEX IF NOT EXISTS org_grant_usage ON org_grant_claims(grant_id,started)"):
        db.execute(ddl)


def _path(db, actor):
    return store.compact([r["id"] for r in org_roster._lineage(db, actor)])


def _scope(db, actor, team):
    """Snapshot identities and reporting paths. A future hire never inherits access."""
    chain = org_roster._lineage(db, actor)
    if type(team) is not bool or (team and chain[0]["rank"] == "staff"):
        raise ValueError("Only managers can include their team.")
    paths = {actor: store.compact([r["id"] for r in chain])}
    if team:
        people = db.execute("""WITH RECURSIVE branch(id) AS (
            SELECT ? UNION SELECT m.id FROM org_members m JOIN branch b ON m.parent_id=b.id WHERE m.active)
            SELECT id FROM branch WHERE id!=?""", (actor, actor))
        paths.update((key, _path(db, key)) for key, in people)
    return paths


def manage(db, now, data, targets):
    """Apply one fresh owner decision. Owner request receipts are handled by the route."""
    if not isinstance(data, dict) or type(now) is not int:
        raise ValueError("Choose a permission change.")
    action = data.get("action")
    fields = set(data) - {"request_id"}
    if action in ("pause", "revoke") and fields == {"action", "id", "revision"}:
        key = store.integer(data["id"], 1, _MAX, "permission")
        revision = store.integer(data["revision"], 1, _MAX, "revision")
        status = "paused" if action == "pause" else "revoked"
        if not installed(db) or not db.execute("""UPDATE org_grants SET status=?,revision=revision+1
                WHERE id=? AND revision=? AND expires_at>? AND
                (status='active' OR (status='paused' AND ?='revoked'))""",
                (status, key, revision, now, status)).rowcount:
            raise store.Conflict("Permission changed. Refresh and review it again.")
        return {"id": key, "revision": revision+1}

    mail = data.get("operation") in EMAIL_ACTIONS
    if mail:
        fields.discard("included")
    if data.get("operation") in MANAGED_SERVICES and data.get("managed") is True:
        fields.discard("managed")
    if action != "grant" or fields != _FIELDS or data["confirm"] is not True:
        raise ValueError("Confirm the exact permission to grant.")
    operation, target = data["operation"], data["target"]
    if (operation not in ACTIONS or store.clean(target, 240, "target") != target or
            not any(t["action"] == operation and t["target"] == target for t in targets)):
        raise ValueError("Choose an available action and target.")
    actor, team = data["actor"], data["team"]
    paths = _scope(db, actor, team)
    expires = store.integer(data["expires_at"], now+3600, now+MAX_DURATION, "expiry")
    daily = store.integer(data["day_limit"], 1, 1000, "actions per day")
    total = store.integer(data["limit_micros"], 0, _MAX, "total budget in USD micros")
    maximum = store.integer(data["max_micros"], 0, total, "per-action limit in USD micros")
    if mail:
        # Zero is an explicit assertion of included pricing. Never infer a free operation.
        if data.get("included", False) is not (maximum == 0):
            raise ValueError("Confirm included email pricing or set a positive upper bound.")
        from . import org_correspondence
        operator = next((t["operator"] for t,_ in org_correspondence.targets(db,now)
                         if t["action"]==operation and t["target"]==target),None)
        if operator not in paths:
            raise ValueError("Choose the currently verified inbox and its operator.")
        # A manager may authorize a team inbox. Only the pinned member may use it.
        paths = {operator: paths[operator]}
    evidence = store.clean(data["evidence"], 240, "evidence required")
    remedy = store.clean(data["remedy"], 240, "correction plan")
    install(db)
    # Never stack budgets or silently fall back to a broader team permission.
    prior = db.execute("""SELECT m.member,m.path FROM org_grants g JOIN org_grant_members m ON m.grant_id=g.id
        WHERE g.action=? AND g.target=? AND g.status!='revoked' AND g.expires_at>?""", (operation, target, now))
    if any(paths.get(member) == path for member, path in prior):
        raise store.Conflict("This scope already has a permission. Review or revoke it first.")
    key = db.execute("""INSERT INTO org_grants(actor,team,action,target,created_at,expires_at,day_limit,
        limit_micros,max_micros,evidence,remedy) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (actor, team, operation, target, now, expires, daily, total, maximum, evidence, remedy)).lastrowid
    db.executemany("INSERT INTO org_grant_members VALUES(?,?,?)",
                   ((key, member, path) for member, path in paths.items()))
    if data.get("managed") is True:
        db.execute("CREATE TABLE IF NOT EXISTS org_managed_grants(grant_id INTEGER PRIMARY KEY REFERENCES org_grants(id))")
        db.execute("INSERT INTO org_managed_grants VALUES(?)",(key,))
    return {"id": key, "revision": 1}


def find(db, now, actor, action, target):
    """Return authority even at the ceiling, so existing read-only checks can continue."""
    if not installed(db) or type(now) is not int or action not in ACTIONS or not isinstance(target, str):
        return None
    try:
        path = _path(db, actor)
    except ValueError:
        return None
    row = db.execute("""SELECT g.* FROM org_grant_members m JOIN org_grants g ON m.grant_id=g.id
        WHERE m.member=? AND m.path=? AND g.action=? AND g.target=? AND g.status='active'
        AND g.created_at<=? AND ?<g.expires_at""", (actor, path, action, target, now, now)).fetchone()
    if row and action in EMAIL_ACTIONS:
        from . import org_correspondence
        if not org_correspondence.bound(db, now, actor, action, target):
            return None
    return dict(row) if row else None


def _usage(db, now, key):
    # A missing price retains the ceiling, including on a failed operation.
    # A missing disposition holds the remainder even if partial spend was reported.
    return db.execute("""SELECT coalesce(sum(spent_micros),0),
        coalesce(sum(CASE WHEN spent_micros IS NULL THEN max_micros
                          WHEN outcome='unknown' THEN max(max_micros-spent_micros,0) ELSE 0 END),0),
        count(*) FILTER (WHERE started>? OR outcome IN ('pending','unknown'))
        FROM org_grant_claims WHERE grant_id=?""", (now-store.DAY, key)).fetchone()


def view(db, now):
    if not installed(db):
        return []
    result = []
    opted=managed(db)
    pauses={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_grant_pauses'").fetchone():
        pauses={r["grant_id"]:dict(actor=r["actor"],at=r["at"],cause=r["cause"])
                for r in db.execute("SELECT * FROM org_grant_pauses")}
    for row in db.execute("SELECT * FROM org_grants ORDER BY id DESC"):
        item = dict(row)
        if row["id"] in pauses:
            item["pause"]=pauses[row["id"]]
        if row["id"] in opted:
            item["managed"]=True
        item["team"] = bool(item["team"])
        if item["action"] in EMAIL_ACTIONS:
            item["included"] = item["max_micros"] == 0
        if item["status"] != "revoked" and item["expires_at"] <= now:
            item["status"] = "expired"
        elif item["status"] == "active":
            operator = item["actor"]
            if item["action"] in EMAIL_ACTIONS:
                member = db.execute("SELECT member FROM org_grant_members WHERE grant_id=?", (item["id"],)).fetchone()
                if member:
                    operator = member[0]
            valid = find(db, now, operator, item["action"], item["target"])
            if not valid or valid["id"] != item["id"]:
                item["status"] = "paused"
        item["spent_micros"], item["held_micros"], _ = _usage(db, now, item["id"])
        result.append(item)
    return result


def _digest(value):
    # The operation's own ledger holds its evidence and receipts. Keep only matching keys here.
    return sha256(value.encode()).hexdigest()


def claim(db, now, actor, action, target, request_id, *, max_micros=0, evidence, grant_id=None):
    """In the caller's write transaction reserve a single attempt, never replay a send."""
    grant = find(db, now, actor, action, target)
    if not grant or (grant_id is not None and (type(grant_id) is not int or grant_id != grant["id"])):
        return None
    if type(max_micros) is not int or not 0 <= max_micros <= grant["max_micros"]:
        return None
    if action in EMAIL_ACTIONS and max_micros != grant["max_micros"]:
        return None
    try:
        request = _digest(store.clean(request_id, 240, "request ID"))
        proof = _digest(store.clean(evidence, 240, "evidence reference"))
    except ValueError:
        return None
    spent, held, used = _usage(db, now, grant["id"])
    if used >= grant["day_limit"] or spent+held+max_micros > grant["limit_micros"]:
        return None
    row = db.execute("""INSERT INTO org_grant_claims(grant_id,revision,actor,action,target,
        request_id,evidence,started,max_micros) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (grant["id"], grant["revision"], actor, action, target, request, proof, now, max_micros))
    if row.rowcount:
        from . import org_expenses
        org_expenses.bind(db,now,f"operation:{row.lastrowid}",action,actor)
        return row.lastrowid


def current(db, now, claim_id):
    if not installed(db) or type(claim_id) is not int:
        return False
    row = db.execute("SELECT * FROM org_grant_claims WHERE id=? AND outcome='pending'", (claim_id,)).fetchone()
    if not row:
        return False
    grant = find(db, now, row["actor"], row["action"], row["target"])
    if not grant or grant["id"] != row["grant_id"] or grant["revision"] != row["revision"] or now < row["started"]:
        return False
    spent, held, _ = _usage(db, now, grant["id"])
    return spent + held <= grant["limit_micros"]


def finish(db, now, claim_id, outcome, *, spent_micros=None, receipt=""):
    """A late receipt may resolve uncertainty, never reopen or rebill a settled claim."""
    if outcome not in ("succeeded", "failed", "unknown") or type(now) is not int:
        raise ValueError("Choose a supported outcome.")
    if spent_micros is not None:
        store.integer(spent_micros, 0, _MAX, "reported spend in USD micros")
    if not installed(db) or type(claim_id) is not int:
        return False
    token = _digest(receipt) if receipt else ""
    # Reports are cumulative. No late or partial receipt can erase a known charge.
    return bool(db.execute("""UPDATE org_grant_claims SET outcome=?,reported=?,
        spent_micros=coalesce(max(spent_micros,?),spent_micros,?),
        receipt=CASE WHEN ?='' THEN receipt ELSE ? END
        WHERE id=? AND (outcome IN ('pending','unknown')
            OR (outcome=? AND spent_micros IS NULL AND ? IS NOT NULL))""",
        (outcome, now, spent_micros, spent_micros, token, token, claim_id, outcome, spent_micros)).rowcount)
