"""Aster chooses a reporting tree. Studio owns identities, permissions and the transaction."""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import re
from uuid import uuid4

from . import model, org_arrivals, org_grants, org_roster as roster, org_store as store, org_team_plan
from .client_roster import placement_schema as _schema


_MAX_ACTIVE = 100
_PROFILE = ("name", "role", "region", "qualifications", "introduction")
_RANK = re.compile(r"\b(?:(?:team )?(?:lead(?:er)?|manager)|director|coordinator|staff|supervisor|head)\b", re.I)


def _method_use(scope, author, adopters):
    """Group current use without sending operator identities to the reviewer."""
    from .org_peer_access import UNQUALIFIED_OPERATORS
    origin = scope.seat(author)
    if not origin or origin.reader:
        return
    local = unknown = 0
    others = set()
    for member in adopters:
        seat = scope.seat(member)
        if not seat or seat.reader:
            continue
        if scope.independent(author, member):
            others.add(seat.operator)
        elif UNQUALIFIED_OPERATORS.intersection((origin.operator, seat.operator)):
            unknown += 1
        else:
            local += 1
    return dict(same_operator_adopters=local, unattributed_adopters=unknown, other_operators=len(others))


def _evidence(db, now, active):
    """Aggregate current proofs only, without titles, endorsements, private results or raw samples."""
    founder_id = roster.coordinator(db)
    from . import org_economy, org_growth, org_learning, org_peer_access, org_shared_work
    winners = org_economy._winners(db)
    adopters = org_economy._adopters(db, now, winners)
    facts = {key: dict(reputation=len(adopters.get(key, ())), credits={}, verified={}, studies={})
             for key in active}
    if adopters and org_peer_access.active(db) and org_shared_work.access(db)["enabled"]:
        scope = org_peer_access.Scope(db, now, founder_id)
        for actor, users in adopters.items():
            if actor in facts and users and (use := _method_use(scope, actor, users)):
                facts[actor]["method_use"] = use
    for row in winners.values():
        fields = facts[row["author"]]["credits"]
        fields[row["field"]] = fields.get(row["field"], 0) + 1
    for actor, kind, count in db.execute(f"""SELECT member_id,kind,count(*) FROM org_milestones
            WHERE kind IN ('verified','repair','accepted') AND {org_growth.current(db)}
            GROUP BY member_id,kind"""):
        if actor in facts:
            facts[actor]["verified"][{"verified":"research","repair":"calculation_repairs",
                                      "accepted":"accepted_work"}[kind]] = count
    if org_learning.installed(db):
        evidence = org_learning._evidence(db, now)
        for row in db.execute("SELECT * FROM org_studies WHERE receipt!='' ORDER BY id"):
            if row["author"] not in facts:
                continue
            report = org_learning._report(db, now, row, evidence, founder_id)
            if (report["verified"] and not report["withdrawn"] and report["decision"] != "stop"
                    and report["meets_threshold"] is not None):
                studies = facts[row["author"]]["studies"]
                metric = studies.setdefault(row["metric"], dict(met=0, missed=0))
                metric["met" if report["meets_threshold"] else "missed"] += 1
    return facts


@dataclass
class _Round:
    packet: dict
    active: dict
    paths: dict
    members: dict
    arrivals: dict


def _snapshot(db, batch, now, reorganize, *, bounded=False):
    founder_id = roster.coordinator(db)
    if not isinstance(batch, str) or type(reorganize) is not bool:
        raise ValueError("Choose an application batch.")
    control = store.settings(db)
    if not control["staffing"]:
        raise store.Conflict("Staffing is paused.")
    active = {r["id"]:dict(r) for r in db.execute("""SELECT id,parent_id,sector,rank,name,role,region,created_at
        FROM org_members WHERE active=1 ORDER BY id""")}
    founder = active.get(founder_id)
    if not founder or (founder["parent_id"], founder["sector"], founder["rank"]) != (None, "studio", "coordinator"):
        raise store.Conflict("The founder changed. Review the roster.")
    paths = {key:[m["id"] for m in roster._lineage(db, key)] for key in active}
    installed = db.execute("SELECT 1 FROM sqlite_master WHERE name='org_arrivals'").fetchone()
    rows = []
    if installed and (batch or not reorganize):
        rows = list(db.execute("""SELECT id,sponsor,identity,public_key,name,role,region,
            qualifications,introduction,member FROM org_arrivals
            WHERE batch=? AND state='submitted' ORDER BY id""", (batch,)))
    if not rows and not reorganize:
        raise store.Conflict("No submitted applications remain in this batch.")
    sponsors = [r["sponsor"] for r in rows if r["sponsor"]]
    formation = bool(sponsors)
    # The clean image retains simulated readers as inactive accounting rows.
    # They are never candidates and cannot change the offer at publication.
    readers = {r[0] for r in db.execute("SELECT member_id FROM org_reading")} if formation else set()
    eligible = {k:v for k,v in active.items() if k not in readers}
    if (formation and (reorganize or founder_id not in sponsors or len(sponsors) != len(set(sponsors))
                       or not set(sponsors) <= eligible.keys())):
        raise store.Conflict("Refresh the sponsored applications and the founder.")
    if (any(r["member"] or not r["identity"] or not r["public_key"] for r in rows)
            or any(len({r[k] for r in rows}) != len(rows) for k in ("identity", "public_key"))):
        raise store.Conflict("Check the submitted identities.")
    linked = []
    if installed:
        linked = [list(r) for r in db.execute("""SELECT id,member,identity,public_key FROM org_arrivals
            WHERE state='placed' ORDER BY id""")]
    if formation and any(row[1] in active for row in linked):
        raise store.Conflict("Use a reorganization for an existing team.")

    # Bind short references to this complete offer. Replacing or removing an
    # application cannot select another person by shifting list positions.
    facts = _evidence(db, now, active) if reorganize else {}
    planned = org_team_plan.planned(db)
    basis = [batch, reorganize, control["version"], control["goal"],
             eligible, linked, [list(r) for r in rows], facts]
    if planned:
        basis.append(planned)
    stamp = sha256(store.compact(basis).encode()).digest()
    remaining = 0
    if bounded and not formation:
        # A current chart counts toward the review size. Pending applications
        # outside this chronological window stay submitted, never declined.
        # At capacity the founder can still review a pending application.
        limit = max(1, _MAX_ACTIVE - len(active))
        remaining = max(0, len(rows) - limit)
        rows = rows[:limit]
    def ref(kind, key):
        return kind + sha256(stamp + str(key).encode()).hexdigest()[:12]

    current = {key:ref("m", key) for key in active}
    current[founder_id] = "founder"
    if len(set(current.values())) != len(current):
        raise store.Conflict("Refresh the roster before choosing managers.")
    members = {current[k]:k for k in active if not formation or k == founder_id}
    arrivals, applications, leads = {}, [], []
    for row in rows:
        key = "founder" if row["sponsor"] == founder_id else ref("a", row["id"])
        if key in arrivals:
            raise store.Conflict("Refresh the applications.")
        arrivals[key] = row
        if row["sponsor"]:
            members[key] = row["sponsor"]
        if key != "founder":
            profile = org_arrivals.profile({field:row[field] for field in _PROFILE})
            if row["sponsor"]:
                focus = " ".join(_RANK.sub("", profile["role"]).split()).strip(" -,:/")
                profile["role"] = focus or "General contributor"
            applications.append(dict(application=key, current=False, **profile))
    reports = Counter(r["parent_id"] for r in active.values())
    for actor, row in active.items():
        if actor != founder_id and formation:
            continue
        if actor != founder_id and reorganize:
            assignment = dict(rank=row["rank"], sector=row["sector"], manager=current[row["parent_id"]])
            applications.append(dict(application=current[actor], current=True, name=row["name"],
                role=row["role"], region=row["region"], assignment=assignment, evidence=facts[actor]))
        elif row["rank"] != "staff":
            leads.append(dict(manager=current[actor], name=row["name"], role=row["role"], sector=row["sector"],
                              depth=len(paths[actor])-1, reports=0 if formation or reorganize else reports[actor]))
    applications.sort(key=lambda r:r["application"])
    from . import org_arrival_mail
    outside = org_arrival_mail.external(db,members.values())
    text_only = [key for key, row in arrivals.items() if not row["sponsor"]]
    text_only.extend(key for key, member in members.items() if member in outside)
    # A fresh formation keeps only the founder's position from the old chart.
    departments = {r["sector"] for r in active.values()
                   if not formation and r["parent_id"] == founder_id and r["sector"] != "studio"}
    departments.update(d["name"] for d in planned)
    rules = dict(sectors=["studio", *sorted(departments, key=roster._name_key)],
                 max_reports=roster.MAX_REPORTS, max_depth=roster.MAX_DEPTH,
                 max_active=_MAX_ACTIVE, available_places=_MAX_ACTIVE-(1 if formation else len(active)),
                 text_only=sorted(text_only))
    if bounded and not formation:
        rules.update(partial=True, remaining_applications=remaining)
    if planned:
        rules["planned_departments"] = planned
    if any("method_use" in item for item in facts.values()):
        rules["method_use"] = ("Reputation and credits describe use. Operator hints group adopters. "
                               "Shared or unknown operators add no cross-operator evidence. Each other "
                               "operator counts once. Use alone cannot establish independent validation "
                               "or justify promotion.")
    data = dict(objective=control["goal"], formation=formation, reorganize=reorganize, rules=rules,
                leads=leads, applications=applications)
    return _Round(data, active, paths, members, arrivals)


def packet(db, batch, now, *, reorganize=False):
    """An empty batch during reorganization considers existing members alone."""
    return _snapshot(db, batch, now, reorganize).packet


def schema(db, batch, now, *, reorganize=False):
    return _schema(packet(db, batch, now, reorganize=reorganize))


def _validate(db, offer, now, plan):
    founder_id = roster.coordinator(db)
    partial = isinstance(plan,dict) and plan.get("partial") is True
    rules = offer.packet["rules"]
    if (partial and not rules.get("partial") or not partial and rules.get("remaining_applications")
            or not model._matches(plan, _schema(offer.packet))):
        raise ValueError("Use only applications and reporting choices from this offer.")
    expected = {r["application"] for r in offer.packet["applications"]}
    choices = {r["application"]:r for r in plan["placements"]}
    if len(plan["placements"]) != len(choices) or not choices.keys() <= expected:
        raise ValueError("Decide on each application at most once.")
    if partial:
        if offer.arrivals and not choices.keys() & offer.arrivals.keys():
            raise ValueError("Decide at least one reviewed pending applicant.")
        # Omitted current members keep their exact original positions.
        # Feed those unchanged positions into the same full graph validator:
        # a move cannot strand existing reports or revive old permissions.
        for person in offer.packet["applications"]:
            if person["current"]:
                choices.setdefault(person["application"],dict(application=person["application"],
                    role=person["role"],**person["assignment"]))
    elif choices.keys() != expected:
        raise ValueError("Decide on each application exactly once.")
    deferred, assignments = [], {}
    for key, item in choices.items():
        if item["rank"] == "defer":
            if key not in offer.arrivals or any(item[k] for k in ("role", "manager", "sector")):
                raise ValueError("Only new applicants may be deferred. Leave placement details empty.")
            deferred.append(item)
            continue
        role = roster._label(item["role"], "role", 100)
        if not role or not item["manager"]:
            raise ValueError("Choose a manager and short role for each placement.")
        assignments[key] = dict(item, role=role, sector=roster.department(item["sector"]))

    # Start with the founder alone for a whole-team plan. Later admissions
    # count existing reports, sector leads and depth before adding anyone.
    fixed = {k:v for k,v in offer.members.items() if k == "founder" or
             not (offer.packet["formation"] or offer.packet["reorganize"])}
    if len(fixed) + len(assignments) > _MAX_ACTIVE:
        raise ValueError("Defer applicants to keep the roster within its limit.")
    paths = {k:offer.paths[v] for k,v in fixed.items()}
    placed = {k:offer.active[v] for k,v in fixed.items()}
    reports = Counter(row["parent_id"] for row in placed.values())
    leads = {r["sector"] for r in placed.values() if r["parent_id"] == founder_id}
    # Resolve spelling in reporting order. A new lead names the department
    # even if someone listed a report first in the proposed chart.
    departments = {roster._name_key(name):name for name in offer.packet["rules"]["sectors"]}
    ordered = []
    while assignments:
        ready = [k for k,r in assignments.items() if r["manager"] in placed]
        if not ready:
            raise ValueError("Every reporting line must reach the founder.")
        for key in ready:
            row = assignments.pop(key)
            parent, rank = row["manager"], row["rank"]
            sector = departments.setdefault(roster._name_key(row["sector"]), row["sector"])
            row["sector"] = sector
            if parent == "founder":
                if sector != "studio" and (rank != "manager" or sector in leads):
                    raise ValueError("Use one manager under the founder for each department outside studio.")
                leads.add(sector)
            elif placed[parent]["rank"] != "manager" or placed[parent]["sector"] != sector:
                raise ValueError("Choose a manager in the same department.")
            depth = len(paths[parent])
            if depth > roster.MAX_DEPTH or (rank == "manager" and depth == roster.MAX_DEPTH):
                raise ValueError("The reporting chain is too deep.")
            manager = offer.members.get(parent, parent)
            reports[manager] += 1
            if reports[manager] > roster.MAX_REPORTS:
                raise ValueError("A manager has too many direct reports.")
            paths[key] = [offer.members.get(key), *paths[parent]]
            placed[key] = row
            ordered.append(row)

    # A previous target permission may still carry an obsolete path. Moving
    # back onto it must not silently restore access to that target.
    if org_grants.installed(db):
        proposed = {offer.members[k]:p for k,p in paths.items() if k in offer.members}
        for member, pinned in db.execute("""SELECT m.member,m.path FROM org_grant_members m
                JOIN org_grants g ON g.id=m.grant_id WHERE g.status='active' AND g.expires_at>?""", (now,)):
            if (member in proposed and proposed[member] != offer.paths[member]
                    and store.compact(proposed[member]) == pinned):
                raise store.Conflict("Review the previous target permission before restoring that reporting line.")
    return dict(placements=ordered+deferred)


def validate(db, batch, now, plan, *, reorganize=False):
    return _validate(db, _snapshot(db, batch, now, reorganize), now, plan)


def _join(db, now, profile, row, parent):
    # Display aliases never select an old member, even after retirement.
    name = roster._label(profile["name"], "name", 60)
    key = roster._name_key(name)
    if key in ("", "owner", "studio") or db.execute(
            "SELECT 1 FROM org_reserved_names WHERE name_key=?", (key,)).fetchone():
        name = ""
    alias = roster._identity(db, name)
    ident = "member-" + uuid4().hex
    region = roster._label(profile["region"], "audience focus", 80)
    db.execute(roster._INSERT, (ident, parent, row["sector"], row["rank"], alias, row["role"], region,
                                "", "", now))
    db.execute("INSERT INTO org_minds(id) VALUES(?)", (ident,))
    return ident


def _write(db, offer, now, placements):
    founder_id = roster.coordinator(db)
    accepted = [p for p in placements if p["rank"] != "defer"]
    members = offer.members.copy()
    kept = {"founder", *(p["application"] for p in accepted)}
    retired = []
    if offer.packet["formation"]:
        retained = {members[k] for k in kept if k in members}
        retired = sorted(offer.active.keys()-retained)
        if retired:
            from . import org_portraits
            org_portraits.preserve(db)
        db.executemany("""UPDATE org_members SET active=0,retired_at=?,reason='Not placed during formation.'
            WHERE id=? AND active=1""", ((now, actor) for actor in retired))
    # Release only displaced top-level seats before a swap. No history,
    # account, permission, review or funding data moves with a seat.
    for item in accepted:
        actor = members.get(item["application"])
        old = offer.active.get(actor)
        if (old and old["parent_id"] == founder_id and old["sector"] != "studio"
                and (item["sector"] != old["sector"] or item["manager"] != "founder")):
            db.execute("UPDATE org_members SET sector='studio' WHERE id=?", (actor,))
    targets = {}
    for item in accepted:
        key = item["application"]
        parent = members[item["manager"]]
        values = (parent, item["sector"], item["rank"], item["role"])
        if key not in members:
            members[key] = _join(db, now, offer.arrivals[key], item, parent)
        elif values != _position(offer.active[members[key]]):
            db.execute("""UPDATE org_members SET parent_id=?,sector=?,rank=?,role=?
                        WHERE id=? AND active=1""", (*values, members[key]))
        targets[members[key]] = values
    joined = []
    decided = {p["application"] for p in placements}
    if offer.packet["formation"]:
        decided.add("founder")  # the full formation's implicit retained root
    for key, row in offer.arrivals.items():
        if key not in decided:
            continue  # explicitly unreviewed in a partial placement
        actor = members[key] if key in kept else ""
        if not db.execute("""UPDATE org_arrivals SET state=?,member=?,placed=?
            WHERE id=? AND state='submitted' AND member=''""",
            ("placed" if actor else "declined", actor, now if actor else 0, row["id"])).rowcount:
            raise store.Conflict("The submitted application changed.")
        if actor:
            joined.append(dict(application=key, member=actor))
    final = {r["id"]:_position(r) for r in db.execute("""SELECT id,parent_id,sector,rank,role
        FROM org_members WHERE active=1""")}
    original = {k:_position(v) for k,v in offer.active.items() if k not in retired}
    if final != original | targets:
        raise store.Conflict("The active roster changed.")
    changed = [k for k in original if final[k] != original[k] or
               [r["id"] for r in roster._lineage(db, k)] != offer.paths[k]]
    db.execute("UPDATE org_control SET version=version+1 WHERE id=1")
    return dict(formation=offer.packet["formation"], placed=len(joined), declined=len(decided.intersection(offer.arrivals))-len(joined),
                active=len(final), members=joined, retired=retired, changed=changed)


def _position(row):
    return row["parent_id"], row["sector"], row["rank"], row["role"]


def apply(db, batch, now, plan, *, reorganize=False, bounded=False):
    """Recheck the offer inside the caller's write transaction, including after a model round trip."""
    if not db.in_transaction:
        raise ValueError("Apply the placement plan in a workspace transaction.")
    now = roster._timestamp(now)
    offer = _snapshot(db, batch, now, reorganize, bounded=bounded)
    normalized = _validate(db, offer, now, plan)
    db.execute("SAVEPOINT org_formation")
    try:
        return _write(db, offer, now, normalized["placements"])
    except BaseException:
        db.execute("ROLLBACK TO org_formation")
        raise
    finally:
        db.execute("RELEASE org_formation")
