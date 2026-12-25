"""Admission of Studio-wide peer programs. Posting and reading never run code."""
import json

from . import agent_peer_tools, agent_tools, agent_wasm, org_peer_tasks, org_tool_review, org_store as store
from .agent_store import digest


def key(entry):
    return "peer-" + str(entry)


def submit(db, entry, author, data):
    agent_tools.install(db)
    # Owner inspection seeks the member's latest typed decisions, not the
    # unrelated review archive. Upgrade on an actual Studio submission.
    db.execute("CREATE INDEX IF NOT EXISTS agent_tool_actor_audit ON agent_tool_decisions(actor)")
    org_tool_review.start(db, "peer", entry, data["version"], author, digest(data))


def published(db, entry, data):
    """Only a recorded final release makes an inactive submission public history."""
    return agent_tools.installed(db) and db.execute("""SELECT 1 FROM agent_tool_decisions
        WHERE tool=? AND version=? AND digest=? AND actor IN (SELECT id FROM org_members WHERE rank='coordinator') AND decision='approve'""",
        (key(entry), data.get("version"), digest(data))).fetchone() is not None


def status(db, entry, author, data, state):
    """A post has a different immutable ID for every version, including forks."""
    if not data.get("artifact_digest") or not agent_tools.installed(db):
        raise ValueError("Submit this version for management review.")
    ident, version, checksum = key(entry), data["version"], digest(data)
    check, proof = None, ""
    if state != "pending":
        trial = db.execute("""SELECT r.result,r.proof,d.actor FROM agent_tool_runs r
            JOIN agent_tool_decisions d ON d.tool=r.tool AND d.version=r.version
            AND d.actor=r.actor AND d.evidence=r.proof AND d.decision='checked'
            WHERE r.tool=? AND r.version=? AND r.phase='peer_review' AND d.digest=?""",
            (ident,version,checksum)).fetchone()
        if not trial:
            raise ValueError("Missing independent check.")
        result, proof = json.loads(trial[0]), trial[1]
        if (agent_wasm.digest(result)!=proof or result["digest"]!=checksum or not result["ok"]
                or result["passed"]!=result["total"] or result["total"]<2
                or trial[2]!=org_tool_review.path(db,author)[0]):
            raise ValueError("The review evidence changed.")
        check = {k:result[k] for k in ("passed","total","module_sha256","ok")}
    votes = db.execute("""SELECT actor,decision FROM agent_tool_decisions
        WHERE tool=? AND version=? AND digest=? AND evidence=?
        AND decision IN ('approve','endorse') ORDER BY id""",
        (ident,version,checksum,proof)).fetchall()
    pending = org_tool_review.remaining(db,"peer",entry,version,author,checksum,votes)
    if state == "active":
        if pending or votes[-1][1]!="approve":
            raise ValueError("Missing final approval.")
        return {}
    if not pending or any(v[1]!="endorse" for v in votes):
        raise ValueError("Check this review.")
    return dict(id=ident, version=version, digest=checksum, author=author, state=state,
                name=data["title"], contract=data["contract"], awaiting=pending[0],
                reviews_left=len(pending), evaluation=check)


def artifact(board, entry):
    row = board.scope.db.execute("SELECT artifact FROM org_peer_artifacts WHERE entry=?", (entry,)).fetchone()
    if not row:
        raise store.Conflict("The submitted implementation is unavailable.")
    value = agent_peer_tools.validate(json.loads(row[0]))
    original = board.details[entry].get("artifact_digest")
    if original and digest(value)!=original:
        raise store.Conflict("The submitted implementation changed.")
    return value


def _review_scope(db, actor, now):
    from . import org_peers, org_peer_resources
    scope = org_peers._current(db,actor,now)
    if scope.direction and not org_peer_resources._token(db,scope,"tools"):
        raise store.Conflict("Current tool access is required for review.")
    return scope



def _selected(db, actor, now, ident):
    from . import org_peers
    scope = _review_scope(db,actor,now)
    entry = int(ident[5:])
    return org_peers._contribution_board(scope,entry),entry


def reviews(db, actor, now, *, reader_metadata=True):
    """One private manager queue for both submission routes."""
    from . import org_expenses, org_peer_access, org_peers, org_roster, org_shared_work
    cards = agent_tools.versions(db,actor,review=True,now=now,reader_metadata=reader_metadata)
    if not org_peer_access.installed(db):
        return cards
    try:
        goal=org_expenses.objective_id(org_shared_work.access(db)["goal"])
        pending=db.execute("""SELECT DISTINCT actor,target FROM org_peer_entries
            WHERE goal=? AND kind='contribution' AND state IN ('pending','checked') AND audience='studio'""",
            (goal,)).fetchall()
        if not pending:
            return cards
        scope=_review_scope(db,actor,now)
        # An awaiting reviewer must be a current strict reporting ancestor.
        # This only selects candidate roots; Board still validates the saved
        # route, current seats, parent, predecessor and ordered evidence.
        authors=set()
        for author in {row[0] for row in pending}:
            try:
                if any(row["id"]==actor for row in org_roster._lineage(db,author,members=scope._members)[1:]):
                    authors.add(author)
            except ValueError:
                continue
        roots=list(dict.fromkeys(target for author,target in pending if author in authors))
        if not roots:
            return cards
        # The complete selected branches retain the parent, predecessor,
        # audience and evidence checks. This queue never displays tasks.
        board=org_peers.Board(scope,opportunities=roots,defer_tasks=True)
    except (store.Conflict,ValueError):
        return cards
    cards.extend(row["review"] for row in board.records.values()
                 if row.get("review",{}).get("awaiting")==actor)
    return cards


def source(db, actor, ident, version, now):
    if not ident.startswith("peer-"):
        return agent_tools.implementation(db,actor,ident,version,now=now)
    board, entry = _selected(db,actor,now,ident)
    card = board.get(entry,kind="contribution",states=("pending","checked")).get("review")
    if not card or card["id"]!=ident or card["version"]!=version or card["awaiting"]!=actor:
        raise store.Conflict("Choose the exact assigned version.")
    return dict(manifest=artifact(board,entry),digest=card["digest"],review=True)


def act(db, actor, card, now, decision, **fields):
    board, entry = _selected(db,actor,now,card["id"])
    return decide(board,entry,digest(card),decision,**fields)


def inspect(board, entry, stamp):
    row = board.get(entry,kind="contribution",states=("pending","checked"))
    card = row.get("review")
    if not card or card["awaiting"]!=board.scope.actor or stamp!=digest(card):
        raise store.Conflict("Refresh the version waiting for your review.")
    return dict(record=row,artifact=artifact(board,entry))


def decide(board, entry, stamp, decision, *, cases=(), reason=""):
    """Perform only the explicitly selected manager action in its own transaction."""
    selected = inspect(board,entry,stamp)
    data, scope = board.details[entry], board.scope
    db, actor, now = scope.db, scope.actor, scope.now
    card = selected["record"]["review"]
    checksum = card["digest"]
    if decision=="evaluate":
        if card["state"]!="pending":
            raise store.Conflict("This program has already been tested.")
        inputs = agent_tools._tests(cases,card["contract"],minimum=2)
        request = agent_tools._request(actor,scope.goal,"peer-review/"+checksum+"/"+str(entry),
                                       "peer_review",[card,cases])
        check = agent_tools._measure(selected["artifact"],cases)
        if check.get("error")==agent_wasm.UNAVAILABLE:
            raise store.Conflict("The isolated runner is unavailable. No approval was recorded.")
        result = agent_tools._record(db,actor,now,request,"peer_review",inputs,
                dict(check,id=card["id"],version=card["version"],digest=checksum))
        state = "checked" if result["ok"] else "rejected"
        decision = state
        proof = agent_wasm.digest(result)
        reason = "Independent examples passed." if result["ok"] else "Independent examples failed."
    else:
        reason = agent_tools._plain(reason,240)
        proof = ""
        if card["evaluation"]:
            proof = db.execute("""SELECT evidence FROM agent_tool_decisions WHERE tool=?
                AND version=? AND digest=? AND decision='checked'""",
                (card["id"],card["version"],checksum)).fetchone()[0]
        if decision=="reject":
            state = "rejected"
        elif decision=="approve" and card["state"]=="checked":
            state = "active" if card["reviews_left"]==1 else "checked"
            if state=="checked":
                decision = "endorse"
        else:
            raise ValueError("Test the candidate before signing it.")
    if state=="active":
        # An older version remains usable throughout review. Publish and retire it together.
        board.get(selected["record"]["target"],
                  kind="opportunity",states=("open","claimed","closed"))
        if "replaces" in data:
            old = board.get(data["replaces"],kind="contribution")
            db.execute("UPDATE org_peer_entries SET state='superseded',changed=? WHERE id=?",(now,old["id"]))
        org_peer_tasks.release(db,entry,now)
    agent_tools._log(db,card,actor,now,decision,reason,evidence=proof)
    db.execute("UPDATE org_peer_entries SET state=?,reason=?,changed=? WHERE id=?",
               (state,reason if state=="rejected" else "",now,entry))
    return dict(id=entry,state=state)
