"""A signed review by the designated external founder. The caller owns the transaction."""
import json

from . import cloud_assembly, org_formation, org_founder, org_grants, org_peer_access
from . import org_peers, org_shared_work, org_store as store
from .agent_store import digest, encode, identifier


def _founder(db, row, state):
    assembly = cloud_assembly.current(db)
    if (state != "placed" or row["member"] != "coordinator" or row["sponsor"]
            or not org_founder.independent(db) or not assembly or assembly["state"] != "active"
            or assembly["batch"] != row["batch"] or not db.execute(
                """SELECT 1 FROM org_founder WHERE singleton=1 AND claimed=? AND batch=? AND reference=?""",
                (row["id"], row["batch"], row["reference"])).fetchone()):
        raise store.Conflict("Only this Studio’s external founder can place applicants.")


def _signals(scope, offer):
    """Count visible contributions, not messages. Never send posts or operator identities."""
    counts, evidence = {}, []
    for record in org_peers.Board(scope).records.values():
        if record["kind"] == "evidence":
            evidence.append((record["id"], record["state"], record["independent"]))
        if record["kind"] != "contribution" or record["state"] != "active":
            continue
        evidence.append((record["id"], record["checks"], record["uses"], record["contested"]))
        facts = counts.setdefault(record["actor"], dict(contributions=0, checked=0, used=0, contested=0))
        facts["contributions"] += 1
        facts["checked"] += int(bool(record["checks"]))
        facts["used"] += int(bool(record["uses"]))
        facts["contested"] += int(record["contested"])
    for item in offer.packet["applications"]:
        actor = offer.members.get(item["application"])
        if actor in counts:
            item["evidence"]["peer_work"] = counts[actor]
    return evidence


def _brief(packet):
    """Fit long intake prose without dropping a person, role, relationship or observation."""
    if len(encode(packet).encode()) <= 64000:
        return packet
    people=packet["applications"]
    # The full original remains available by the same stamped reference.
    # Share the space fairly across long fields, including multibyte names.
    def excerpt(item, n):
        if item["current"]:
            return item
        brief=item.copy()
        for field in ("qualifications","introduction"):
            value=item[field]
            if len(value)>n:
                brief[field]=value[:n//2]+" … "+value[-(n-n//2):]
                brief["excerpt"]=True
        return brief
    lo,hi=1,1200
    bounded=None
    while lo<=hi:
        n=(lo+hi)//2
        trial=dict(packet,applications=[excerpt(p,n) for p in people])
        if len(encode(trial).encode())<=64000:
            bounded=trial
            lo=n+1
        else:
            hi=n-1
    return bounded or packet


def _preview(db, now, row):
    ctl = store.settings(db)
    sharing = org_shared_work.access(db, ctl)
    if not (sharing["explicit"] and sharing["enabled"] and ctl["staffing"]):
        raise store.Conflict("Open shared work and staffing to review placements.")
    org_peer_access.install(db)
    scope = org_peer_access.Scope(db, now, "coordinator")
    # Keep the same chart and opaque references as the hosted review. Only
    # the server-side mapping can associate an entry with its current author.
    offer = org_formation._snapshot(db, row["batch"], now, True)
    evidence = _signals(scope, offer)
    grants = [list(r) for r in db.execute("""SELECT id,revision,status,expires_at,expires_at>?
        FROM org_grants ORDER BY id""", (now,))] if org_grants.installed(db) else []
    stamp = digest([row["batch"], scope.grant, ctl["version"], scope._changes,
                    offer.packet, evidence, grants])
    return dict(goal=scope.goal, grant=scope.grant, stamp=stamp, packet=offer.packet)


def exchange(db, now, row, data, state):
    """Called only after verification of the signed arrival and its fresh serial."""
    _founder(db, row, state)
    action = data.get("action")
    if action == "preview":
        org_peers._only(data, ("action",))
        view=_preview(db,now,row)
        return dict(view,packet=_brief(view["packet"]))
    if action == "profile":
        org_peers._only(data, ("action","stamp","application"))
        view=_preview(db,now,row)
        if view["stamp"]==data["stamp"]:
            for person in view["packet"]["applications"]:
                if person["application"]==data["application"]:
                    return person
        raise store.Conflict("Read the current placement review first.")
    if action == "receipt":
        org_peers._only(data, ("action", "operation", "checksum"))
        checksum = org_peers._hash(data["checksum"])
    elif action == "apply":
        org_peers._only(data, ("action", "operation", "grant", "stamp", "plan"))
        checksum = digest(data)
    else:
        raise ValueError("Choose a placement review, decision or receipt.")
    key = row["id"], identifier(data["operation"])
    db.execute("""CREATE TABLE IF NOT EXISTS org_placement_receipts(
        applicant INTEGER REFERENCES org_arrivals(id), operation TEXT, checksum TEXT NOT NULL,
        result TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(applicant,operation))""")
    prior = db.execute("""SELECT checksum,result FROM org_placement_receipts
        WHERE applicant=? AND operation=?""", key).fetchone()
    if prior and prior["checksum"] != checksum:
        raise store.Conflict("This placement operation already has different contents.")
    # A receipt has only historical counts. It cannot open a chart or renew access.
    if action == "receipt":
        return dict(committed=bool(prior), result=json.loads(prior["result"]) if prior else {})
    if prior:
        return json.loads(prior["result"])
    try:
        current = _preview(db, now, row)
        if any(data[field] != current[field] for field in ("grant", "stamp")):
            raise store.Conflict("The review changed. Request fresh placements.")
        outcome = org_formation.apply(db, row["batch"], now, data["plan"], reorganize=True)
    except ValueError:
        # The same operation cannot turn into a new placement if access is
        # reopened or an applicant later returns to the reviewed role.
        result = dict(held=True)
    else:
        result = dict(placed=outcome["placed"], declined=outcome["declined"],
                      changed=len(outcome["changed"]), active=outcome["active"])
        store.event(db, now, "coordinator", "progress", "Team review",
                    f"Placed {result['placed']}. Deferred {result['declined']}. "
                    f"Changed assignments or reporting lines for {result['changed']}.")
    db.execute("INSERT INTO org_placement_receipts VALUES(?,?,?,?,?)",
               (*key, checksum, encode(result), now))
    return result
