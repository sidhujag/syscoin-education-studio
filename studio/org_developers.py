"""Opt-in, witnessed zkSYS exercises. Personal evidence stays in the community ledger."""
from hashlib import sha256
import json
from secrets import token_hex

from . import developer_evidence as proof, org_store as store


KIND = "zksys-build"
METRIC = "developer_retention_7d"
DAY = store.DAY
WEEK = 7 * DAY
RULES = dict(sample=proof.VERSION, source_sha256=proof.SOURCE, chain=proof.GENESIS,
             enroll_days=1, build_until_day=7, return_from_hours=24, return_until_days=7,
             coverage_percent=100, completion_floor_percent=60, minimum_builders=5)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_developer_plans(
       project TEXT PRIMARY KEY REFERENCES org_community_projects(id),
       observer TEXT NOT NULL, policy TEXT NOT NULL, guide TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_developer_consent(
       member BIGINT PRIMARY KEY REFERENCES org_community_members(id),
       viewer TEXT NOT NULL UNIQUE, first TEXT NOT NULL UNIQUE, follow TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS org_developer_receipts(
       member BIGINT NOT NULL REFERENCES org_developer_consent(member) ON DELETE CASCADE,
       phase TEXT NOT NULL, recorded BIGINT NOT NULL, receipt TEXT NOT NULL UNIQUE,
       envelope TEXT NOT NULL, PRIMARY KEY(member,phase))""",
)


def install(db):
    for statement in _SCHEMA:
        db.execute(statement)


def register(db, project, brief, baseline, observer):
    """The owner pins a public verification key and the protocol before anyone joins."""
    proof.observer(observer)
    if baseline and plan(db, baseline)["observer"] != observer:
        raise store.Conflict("Use the same observer and sample protocol as the control.")
    db.execute("INSERT INTO org_developer_plans VALUES(%s,%s,%s,%s)",
               (project, observer, store.compact(RULES), proof.digest(brief.encode())))


def plan(db, project, *, history=False):
    row = db.execute("""SELECT d.*, p.started, p.brief, p.baseline FROM org_developer_plans d
                        JOIN org_community_projects p ON p.id=d.project WHERE p.id=%s AND p.kind=%s""",
                     (project, KIND)).fetchone()
    current = (row and row["policy"] == store.compact(RULES)
               and row["guide"] == proof.digest(row["brief"].encode()))
    if not row or (not history and not current):
        raise store.Conflict("Check the original developer sample and invitation.")
    return dict(row, current=current)


def consent(db, member, email, data):
    if data.get("developer_consent") is not True:
        raise ValueError("Confirm the separate developer exercise and its data use.")
    # Exclude a repeat viewer across the control, trial and replication. No
    # participant label, email or cross-project identifier goes to a worker.
    # After withdrawal only the existing, project-scoped invitation remains.
    from . import org_community
    removed = db.execute("""SELECT m.project,m.identity FROM org_community_members m
        JOIN org_developer_plans p ON p.project=m.project
        WHERE m.state IN ('withdrawn','revoked') AND p.policy::jsonb->>'sample'=%s""",
                         (proof.VERSION,))
    if any(row["identity"]==org_community._hash(row["project"],email) for row in removed):
        raise store.Conflict("One study per participant for this sample version.")
    viewer = sha256(proof.canonical([proof.VERSION, email])).hexdigest()
    if not db.execute("""INSERT INTO org_developer_consent VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                      (member, viewer, token_hex(32), token_hex(32))).rowcount:
        raise store.Conflict("One study per participant for this sample version.")


def forget(db, member):
    if db.table_exists('org_developer_consent'):
        db.execute("DELETE FROM org_developer_receipts WHERE member=%s", (member,))
        db.execute("DELETE FROM org_developer_consent WHERE member=%s", (member,))


def _check(plan, actor, envelope, recorded, first=None):
    challenge = "zk1." + actor["first"]
    if first is None:
        opens, closes = plan["started"] + DAY, plan["started"] + WEEK
    else:
        challenge += "." + actor["follow"]
        opens, closes = first["at"] + DAY, first["at"] + WEEK
    result = proof.verified(plan["observer"], challenge, envelope)
    if (not opens <= result["at"] <= recorded < closes
            or (first and (not first["passed"] or first["artifact"] != result["artifact"]))):
        raise store.Conflict("Use the correct build and the current observation window.")
    return result


def _checked(db, plan, actor, now):
    first = follow = None
    if not (actor and plan["started"] <= actor["joined"] < plan["started"] + DAY):
        raise ValueError("No eligible consent.")
    for row in db.execute("""SELECT * FROM org_developer_receipts WHERE member=%s AND recorded<=%s
                             ORDER BY phase""", (actor["member"], now)):
        event = _check(plan, actor, json.loads(row["envelope"]), row["recorded"], first)
        if row["phase"] != event["action"] or row["receipt"] != event["receipt"]:
            raise ValueError("The stored observation changed.")
        if not first:
            first = event
        else:
            follow = event
    return first, follow


def _open(db, project, now):
    if not project["baseline"]:
        return True  # The original control uses the fixed protocol alone.
    from . import org_learning
    if org_learning.installed(db):
        row = db.execute("""SELECT id FROM org_studies WHERE scope=%s AND source='community'
                 AND metric=%s AND status='running' AND predeclared=1 AND contested=0""",
                         ("live:"+project["project"], METRIC)).fetchone()
        return bool(row and org_learning.get(db, now, row["id"])["status"] == "running")
    return False


def _participant(db, member):
    return db.execute("""SELECT c.*, m.joined FROM org_developer_consent c
         JOIN org_community_members m ON m.id=c.member WHERE m.id=%s AND m.state='active'""",
                      (member,)).fetchone()


def card(db, member, now):
    """Only the signed-in participant gets a challenge. Never issue both steps at enrollment."""
    current = plan(db, member["project"], history=True)
    if not current["current"]:
        return dict(state="closed")
    start = current["started"]
    if now < start + DAY:
        return dict(state="enrolling", opens=start+DAY)
    if now >= start + 2*WEEK or not _open(db, current, now):
        return dict(state="closed")
    actor = _participant(db, member["id"])
    try:
        first, follow = _checked(db, current, actor, now)
    except ValueError:
        return dict(state="unverified")  # Allow withdrawal even if the witness data changed.
    challenge = "zk1." + actor["first"]
    if not first:
        if now < start + WEEK:
            return dict(state="build", challenge=challenge, closes=start+WEEK)
        return dict(state="closed")
    if not first["passed"]:
        return dict(state="wrong-network")
    if follow:
        return dict(state="returned")
    if now < first["at"] + DAY:
        return dict(state="built", opens=first["at"]+DAY, closes=first["at"]+WEEK)
    if now < first["at"] + WEEK:
        return dict(state="diagnose", challenge=challenge+"."+actor["follow"], closes=first["at"]+WEEK)
    return dict(state="closed")


def submit(db, now, member, data):
    if member["state"] != "active" or member["kind"] != KIND:
        raise PermissionError()
    offered = card(db, member, now)
    if "challenge" not in offered:
        raise store.Conflict("No open exercise. Refresh your invitation.")
    current = plan(db, member["project"])
    actor = _participant(db, member["id"])
    first, _ = _checked(db, current, actor, now)
    receipt = data.get("receipt")
    event = _check(current, actor, receipt, now, first)
    if not db.execute("""INSERT INTO org_developer_receipts VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                      (member["id"], event["action"], now, event["receipt"], store.compact(receipt))).rowcount:
        raise store.Conflict("This exercise is already recorded.")
    db.execute("""UPDATE org_community_members SET updated=%s,revision=revision+1 WHERE id=%s""",
               (now, member["id"]))


def observation(db, project, active, withdrawn, now, last):
    """Compute from signed receipts, without copying individual proof or attribution to the team."""
    start = project["started"]
    end = start + 2*WEEK
    current = plan(db, project["id"], history=True)
    participants = len(active)
    reports = builds = returns = invalid = 0
    references = []
    for member in active if current["current"] else ():
        try:
            first, follow = _checked(db, current, _participant(db, member["id"]), now)
        except (TypeError, ValueError):
            invalid += 1
            continue
        if first:
            reports += 1
            references.append(first["receipt"])
            builds += int(first["passed"])
        if follow:
            returns += 1
            references.append(follow["receipt"])
    missing = participants - reports
    final = now >= end
    reason = ""
    if not current["current"]:
        reason = "This sample protocol or invitation changed. Start a new study."
    elif withdrawn:
        reason = "Consent withdrawn. Collect a new cohort."
    elif invalid:
        reason = "An observation could not be independently verified."
    elif not final:
        reason = "Wait for the full first-build and return windows."
    elif missing:
        reason = "Every consenting participant needs an observed first attempt."
    elif builds < RULES["minimum_builders"]:
        reason = "Too few distinct successful first builds to measure retention."
    elif builds*100 < participants*RULES["completion_floor_percent"]:
        reason = "First builds did not reach the predeclared completion floor."
    row = dict(subject=project["id"], metric=METRIC, source="community", simulated=False, cohort=KIND,
               baseline=project["baseline"], enrolled=participants, started_at=start, ended_at=end,
               initial_start=start, initial_end=start+WEEK, followup_end=end,
               observed_at=max(end, last) if final else last, numerator=returns if final else 0,
               denominator=builds if final else 0, people=builds, missing=missing,
               withdrawn=withdrawn, status="inconclusive" if reason else "observed",
               value=None if reason else returns/builds, attempts=reports, recorded=returns,
               builds=builds, reason=reason, guide_digest=current["guide"])
    if not current["current"]:
        row["archived"] = True
    stamp = proof.digest(proof.canonical([row, RULES, current["observer"], sorted(references)]))
    return dict(row, id="developer:"+stamp)


def bind(db, design):
    """Tie optional attribution to the exact approved material shown to this cohort."""
    trial = plan(db, design["subject"])
    design.update(protocol=RULES, guide_digest=trial["guide"], consequential=True)
    artifact = design["artifact"]
    if artifact == "activity":
        return
    if not artifact.startswith("project:") or not design.get("work_pin"):
        raise store.Conflict("Cite the accepted project brief or measure activity only.")
    work = int(artifact.split("/work:")[1].split("/")[0])
    row = db.execute("""SELECT w.member_id,p.manager_id FROM org_work w JOIN org_projects p ON p.work_id=w.id
        WHERE p.id=%s AND w.id=%s AND w.kind='brief' AND w.body=%s""",
                     (int(artifact.split(":")[1].split("/")[0]), work, trial["brief"])).fetchone()
    if not row:
        raise store.Conflict("The participant guide must match the approved brief exactly.")
    design["guide_team"] = list(row)


def panel(db, ident, report, now):
    """Keep the community follow-up metric out of this denominator, even on the owner board."""
    def side(key):
        sample = report[key]
        return {name:sample[name] for name in ("enrolled", "attempts", "builds", "recorded", "reason", "suppressed")
                if name in sample}
    owner_actions = db.execute("SELECT count(*) FROM org_study_history WHERE study=%s AND actor='owner'",
                               (ident,)).fetchone()[0]
    return dict(protocol=report["protocol"], baseline=side("baseline"), observed=side("observed"),
                owner_study_actions=owner_actions,
                elapsed_seconds=max(0, min(now, report["end"])-report["start"]),
                finished=now >= report["end"])
