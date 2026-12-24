"""Credit for useful local workflows. A credit can improve scheduling order only.

The existing worker chooses eligible actors and owns all permission, capacity,
pace and billing checks. This module cannot launch work or increase a limit.
"""

from . import org_roster
import json

from . import org_skill_ops as ops, org_skill_comparison as checks, org_skills as skills, org_store as store

_RECEIPTS = """CREATE TABLE IF NOT EXISTS org_contributions(
        id INTEGER PRIMARY KEY, trial INTEGER UNIQUE NOT NULL, consumer TEXT NOT NULL,
        author TEXT NOT NULL, reviewer TEXT NOT NULL, sector TEXT NOT NULL,
        skill INTEGER NOT NULL, revision INTEGER NOT NULL, name TEXT NOT NULL,
        field TEXT NOT NULL, code TEXT NOT NULL, artifact TEXT NOT NULL,
        task TEXT NOT NULL, baseline INTEGER, measurement TEXT NOT NULL, proof TEXT NOT NULL,
        created INTEGER NOT NULL, withdrawn INTEGER)"""
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_economy(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL)""",
    "INSERT OR IGNORE INTO org_economy VALUES(1,0)",
    _RECEIPTS,
    "CREATE INDEX IF NOT EXISTS org_contributions_use ON org_contributions(consumer,code,id)",
    "CREATE INDEX IF NOT EXISTS org_contributions_task ON org_contributions(task,id)",
    """CREATE TABLE IF NOT EXISTS org_priority_grants(
        id INTEGER PRIMARY KEY, contribution INTEGER NOT NULL, task TEXT NOT NULL,
        recipient TEXT NOT NULL, epoch INTEGER NOT NULL, created INTEGER NOT NULL,
        expires INTEGER NOT NULL, closed INTEGER)""",
    """CREATE TABLE IF NOT EXISTS org_priority_debits(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id), grant_id INTEGER NOT NULL,
        task TEXT NOT NULL, created INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS org_priority_debits_task ON org_priority_debits(task)",
    """CREATE TABLE IF NOT EXISTS org_economy_history(
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
        ref INTEGER NOT NULL, reason TEXT NOT NULL, created INTEGER NOT NULL)"""
)
_WIN = ("adopted","improved","baseline_failed")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_economy'").fetchone())


def install(db):
    # An earlier workspace allowed only one receipt per adopter and digest.
    # Rebuild that exact layout under the workspace write transaction. Trial
    # IDs stay unique and existing references, signatures and debits survive.
    old=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='org_contributions'").fetchone()
    if old and "UNIQUE(consumer,code)" in old[0]:
        db.execute("ALTER TABLE org_contributions RENAME TO org_prior_receipts")
        db.execute(_RECEIPTS)
        db.execute("INSERT INTO org_contributions SELECT * FROM org_prior_receipts")
        db.execute("DROP TABLE org_prior_receipts")
    for sql in _SCHEMA:
        db.execute(sql)


def revision(db):
    return db.execute("SELECT revision FROM org_economy WHERE id=1").fetchone()[0] if installed(db) else 0


def _log(db,actor,now,action,ref,reason):
    db.execute("INSERT INTO org_economy_history(actor,action,ref,reason,created) VALUES(?,?,?,?,?)",
               (actor,action,ref,reason,now))
    db.execute("UPDATE org_economy SET revision=revision+1 WHERE id=1")


def _approval(db,row):
    decision = db.execute("""SELECT actor FROM org_skill_decisions WHERE skill=? AND revision=?
                           AND digest=? AND decision IN ('promote','promote_studio') ORDER BY id DESC LIMIT 1""",
                          (row["id"],row["revision"],row["digest"])).fetchone()
    tester = skills._reviewer(db,row) if row["studio"] else decision and decision[0]
    if not decision or not skills._verified(db,row,reviewer=tester):
        raise ValueError("This skill lacks its independent approval.")
    return skills._member(db,decision[0])["id"]


def _use(db,actor,trial_id):
    """Use a real third-party run, never a proposal, review example or author self-report."""
    trial = skills.trial(db,actor,trial_id)
    if not trial or trial["phase"]!="run" or not trial["active"]:
        raise ValueError("Choose your current independent use of an approved skill.")
    version = skills._executable(db,actor,trial["id"],trial["revision"])
    reviewer = _approval(db,version)
    if actor in (version["author"],reviewer) or db.execute("""SELECT 1 FROM org_skill_decisions
            WHERE skill=? AND revision=? AND decision='endorse' AND actor=?""",
            (version["id"],version["revision"],actor)).fetchone() or db.execute("""SELECT 1 FROM org_skill_trials
            WHERE skill=? AND revision=? AND phase='review' AND actor=?""",
            (version["id"],version["revision"],actor)).fetchone():
        raise ValueError("The author and approving reviewer cannot endorse their own work.")
    if skills._member(db,version["author"])["sector"]!=version["sector"]:
        raise ValueError("The author's active team changed.")
    return trial,version,reviewer


def _proof(trial,author,reviewer,task,baseline,measurement):
    return ops.digest([trial["trial_id"],trial["artifact_sha256"],trial["digest"],trial["actor"],
                       author,reviewer,task,baseline,measurement])


def _controls(trial,goal):
    # A largest adjacent gap can equal the overall spread on every random case.
    # These fixed controls distinguish the goals, including on binary pass data.
    cases = ([[1,1],[0,1,0],[0,1,1],[1,0]] if trial["field"]=="lookup_pass"
             else [[1,7,11,4],[11,1,7,4]])
    if goal!="largest_gap":
        cases.append([1])
    return checks._quality(trial["steps"],goal,cases),len(cases)


def _valid(db,row,measurement):
    if row["withdrawn"] is not None:
        return False
    try:
        trial,version,reviewer = _use(db,row["consumer"],row["trial"])
        goal = measurement.get("objective")
        if goal not in checks.OBJECTIVES:
            return False
        if measurement.get("outcome") in _WIN:
            # Also qualify legacy winners without rewriting their signed evidence.
            passed,total = _controls(trial,goal)
            if passed!=total:
                return False
        return (row["code"]==trial["digest"] and row["artifact"]==trial["artifact_sha256"]
                and (row["skill"],row["revision"])==(version["id"],version["revision"])
                and (row["name"],row["field"],row["sector"])==(trial["name"],version["field"],version["sector"])
                and row["author"]==version["author"] and row["reviewer"]==reviewer
                and row["proof"]==_proof(trial,row["author"],reviewer,row["task"],row["baseline"],measurement))
    except ValueError:
        return False


def _winners(db, *, tasks=None):
    """One live contributor per adopter, field and objective. Rollback restores eligible history."""
    if not installed(db) or tasks is not None and not tasks:
        return {}
    where = " AND task IN (SELECT value FROM json_each(?))" if tasks is not None else ""
    params = (store.compact(sorted(tasks)),) if tasks is not None else ()
    winners = {}
    for row in db.execute("SELECT * FROM org_contributions WHERE withdrawn IS NULL"+where+" ORDER BY id DESC",params):
        if row["task"] in winners:
            continue
        measurement = json.loads(row["measurement"])
        if measurement.get("outcome") in _WIN and _valid(db,row,measurement):
            winners[row["task"]] = row
    return winners


def _spent(db,now):
    # A reservation temporarily holds the credit. An uncharged terminal turn
    # releases it. Once charged the task identity remains spent across epochs,
    # transfers and rollbacks. Never infer a refund from a lost response.
    if not installed(db):
        return {}
    return {r["task"]:r for r in db.execute("""SELECT d.task,d.grant_id,d.turn,
         coalesce(t.sent_at,d.created) AS created,t.charged,t.member_id
         FROM org_priority_debits d JOIN org_turns t ON t.id=d.turn
         WHERE t.charged=1 OR (t.status='preparing' AND t.deadline>? AND t.finished_at IS NULL
         AND t.epoch=(SELECT epoch FROM org_control WHERE id=1))""",(now,))}


def _card(row,active,spent,*,valid=True,detail=False,allocated=False):
    measured = json.loads(row["measurement"])
    state = ("withdrawn" if row["withdrawn"] is not None else "invalidated" if not valid else
             "active" if active else "superseded" if measured["outcome"] in _WIN else "negative")
    result = dict(id=row["id"],author=row["author"],user=row["consumer"],reviewer=row["reviewer"],
                  team=row["sector"],skill=row["skill"],revision=row["revision"],name=row["name"],
                  trial_id=row["trial"],field=row["field"],at=row["created"],status=state,
                  baseline=row["baseline"],spent=spent,objective=measured["objective"],
                  outcome=measured["outcome"],earned=bool(active),allocated=allocated,
                  available=bool(active and not spent and not allocated),
                  cents=None,saved_cents=None)
    if valid:
        result.update({k:v for k,v in measured.items() if k not in ("pairs","input_digest")})
        if detail:
            result.update(pairs_ns=measured["pairs"],input_digest=measured["input_digest"],
                          proof=row["proof"],artifact_sha256=row["artifact"])
    return result


def receipt(db,now,ident):
    """Owner-visible proof and paired samples without raw excerpts or individual private inputs."""
    store.integer(ident,1,2**63-1,"contribution")
    row = installed(db) and db.execute("SELECT * FROM org_contributions WHERE id=?",(ident,)).fetchone()
    if not row:
        return None
    leader = _winners(db,tasks={row["task"]}).get(row["task"])
    valid = _valid(db,row,json.loads(row["measurement"]))
    spent = _spent(db,now)
    return _card(row,bool(leader and row["id"]==leader["id"]),row["task"] in spent,
                 valid=valid,detail=True,allocated=any(r["contribution"]==ident for r in _active(db,now,spent)))


def _prior(db,trial,objective=None):
    """A new proof may replace lost inputs, never an active or withdrawn endorsement."""
    if not installed(db):
        return None
    # A rollback can reactivate a revision older than the latest receipt.
    previous = db.execute("""SELECT * FROM org_contributions WHERE consumer=? AND code=?
                     ORDER BY withdrawn IS NOT NULL DESC,revision=? DESC,id DESC LIMIT 1""",
                     (trial["actor"],trial["digest"],trial["revision"])).fetchone()
    if not previous:
        return None
    measured = json.loads(previous["measurement"])
    if objective is not None and measured["objective"]!=objective:
        raise ValueError("This use was already evaluated for a different objective.")
    if (previous["withdrawn"] is not None or previous["trial"]>=trial["trial_id"]
            or previous["skill"]!=trial["id"] or previous["revision"]>trial["revision"]
            or previous["created"]>trial["at"] or previous["field"]!=trial["field"]
            or measured["outcome"] not in _WIN):
        return previous
    old = db.execute("SELECT * FROM org_skill_trials WHERE id=?",(previous["trial"],)).fetchone()
    if not old or old["artifact"]!=previous["artifact"] or not skills._intact(old,dict(digest=previous["code"])):
        return previous
    refs = json.loads(old["inputs"])[0]
    if set(refs)==set(trial["refs"]):
        return previous
    # A separately approved successor with the same calculation still
    # needs a new independent use. A clone under another name never counts.
    if previous["revision"]<trial["revision"]:
        return None
    if not trial["field"].startswith("lookup_"):
        return previous
    # For the same revision require a retired benchmark and newly started
    # executions. Retrying another old sample cannot restore the credit.
    retired = db.execute("""SELECT max(coalesce(n.withdrawn_at,s.created_at))
          FROM org_compute j JOIN org_notes n ON n.id=j.note
          LEFT JOIN org_notes s ON s.id=n.superseded_by
          WHERE j.id IN (SELECT value FROM json_each(?))""",(store.compact(refs),)).fetchone()[0]
    if retired is None:
        return previous
    fresh = db.execute("""SELECT count(*) FROM org_compute WHERE started>=?
           AND id IN (SELECT value FROM json_each(?))""",(retired,store.compact(trial["refs"]))).fetchone()[0]
    return None if fresh==len(trial["refs"]) else previous


def adopt(db,actor,now,trial_id,objective,reason):
    """Endorse one completed use. All quality and performance claims are derived locally."""
    if not store.settings(db)["enabled"]:
        raise ValueError("Studio is stopped.")
    if objective not in checks.OBJECTIVES:
        raise ValueError("Use a supported outcome check.")
    reason = store.clean(reason,180,"adoption reason")
    trial,version,reviewer = _use(db,actor,trial_id)
    if trial["at"]>now:
        raise ValueError("The trial is not available yet.")
    install(db)
    prior = _prior(db,trial,objective)
    if prior:
        return receipt(db,now,prior["id"])
    task = ops.digest([actor,version["field"],objective])
    leader = _winners(db,tasks={task}).get(task)
    baseline = leader["id"] if leader else None
    previous = skills.trial(db,actor,leader["trial"]) if leader else None
    excluded = {tuple(sorted(json.loads(r[0]))) for r in db.execute(
        """SELECT inputs FROM org_skill_trials WHERE skill=? AND revision=? AND phase!='run'""",
        (version["id"],version["revision"]))}
    excluded.add(tuple(sorted(trial["inputs"])))
    passed,total = _controls(trial,objective)
    measurement = checks.compare(trial,previous if passed==total else None,objective,task,excluded)
    measurement.update(control_passed=passed,control_checks=total)
    if passed!=total:
        measurement.update(quality=False,outcome="quality_failed")
    proof = _proof(trial,version["author"],reviewer,task,baseline,measurement)
    ident = db.execute("""INSERT INTO org_contributions(trial,consumer,author,reviewer,sector,skill,revision,
                       name,field,code,artifact,task,baseline,measurement,proof,created)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (trial_id,actor,version["author"],reviewer,version["sector"],trial["id"],trial["revision"],
                        trial["name"],trial["field"],trial["digest"],trial["artifact_sha256"],task,baseline,
                        store.compact(measurement),proof,now)).lastrowid
    if measurement["outcome"] in _WIN:
        # A restored tool needs a fresh Aster decision for a displaced grant.
        db.execute("UPDATE org_priority_grants SET closed=? WHERE task=? AND closed IS NULL",(now,task))
    _log(db,actor,now,"evaluate",ident,reason)
    return receipt(db,now,ident)


def withdraw(db,actor,now,ident,reason):
    store.integer(ident,1,2**63-1,"contribution")
    reason = store.clean(reason,180,"withdrawal reason")
    skills._member(db,actor)
    if not installed(db) or not db.execute("""UPDATE org_contributions SET withdrawn=? WHERE id=? AND consumer=?
              AND withdrawn IS NULL""",(now,ident,actor)).rowcount:
        raise ValueError("Only the original adopter can withdraw this use.")
    db.execute("UPDATE org_priority_grants SET closed=? WHERE contribution=? AND closed IS NULL",(now,ident))
    _log(db,actor,now,"withdraw",ident,reason)
    return receipt(db,now,ident)


def retire_version(db,actor,now,skill,revision):
    """Restoring a tool can restore its evidence, never a prior allocation."""
    if revision and installed(db):
        closed=db.execute("""UPDATE org_priority_grants SET closed=?
             WHERE closed IS NULL AND contribution IN
               (SELECT id FROM org_contributions WHERE skill=? AND revision=?)""",
             (now,skill,revision)).rowcount
        if closed:
            _log(db,actor,now,"retire_version",skill,"The approved tool revision changed.")


def _limit(ctl):
    # These are tie-breaks within an existing budget. Leave most routine
    # opportunities unweighted and never touch the owner's reserve.
    return min(4,max(0,ctl["budget"]-ctl["reserve"])//4) if ctl["enabled"] else 0


def _active(db,now,spent=None):
    ctl = store.settings(db)
    if not _limit(ctl) or not installed(db):
        return []
    spent = _spent(db,now) if spent is None else spent
    items = list(db.execute("""SELECT * FROM org_priority_grants WHERE epoch=? AND created<=?
                               AND expires>? AND closed IS NULL ORDER BY id""",(ctl["epoch"],now,now)))
    live = _winners(db,tasks={r["task"] for r in items if r["task"] not in spent})
    # A restored tool can become eligible after another grant was issued.
    # Keep the newest allocations within both current ceilings.
    remaining = _capacity(db,now,spent,[])["free"]
    counts = {}
    for row in spent.values():
        if row["created"]>now-store.DAY:
            counts[row["member_id"]] = counts.get(row["member_id"],0)+1
    active = []
    for row in reversed(items):
        recipient = row["recipient"]
        winner = live.get(row["task"])
        if (not winner or winner["id"]!=row["contribution"] or winner["author"]!=recipient
                or counts.get(recipient,0)>=2 or len(active)>=remaining):
            continue
        active.append(dict(id=row["id"],recipient=recipient,contribution=row["contribution"],expires=row["expires"]))
        counts[recipient] = counts.get(recipient,0)+1
    return active[::-1]


def _capacity(db,now,spent,active):
    used = sum(r["created"]>now-store.DAY for r in spent.values())
    cap = _limit(store.settings(db))
    return dict(limit=cap,used=used,allocated=len(active),free=max(0,cap-used-len(active)))


def _authorize(db,actor,expected):
    if actor!=org_roster.coordinator(db) or skills._member(db,actor)["rank"]!="coordinator":
        raise ValueError("Only the coordinator can allocate priority.")
    if (not installed(db) or type(expected) is not int or expected!=revision(db)
            or not store.settings(db)["enabled"]):
        raise ValueError("The available priorities changed. Refresh before choosing.")


def allocate(db,actor,now,ident,reason,*,revision,replace=0):
    """Assign one expiring preference to a proven author. No authority passes to the grantee."""
    _authorize(db,actor,revision)
    store.integer(ident,1,2**63-1,"contribution")
    store.integer(replace,0,2**63-1,"priority")
    reason = store.clean(reason,180,"allocation reason")
    target = db.execute("SELECT * FROM org_contributions WHERE id=?",(ident,)).fetchone()
    spent = _spent(db,now)
    if (not target or target["author"]==actor or target["task"] in spent
            or target["task"] not in (winners:=_winners(db,tasks={target["task"]}))
            or winners[target["task"]]["id"]!=ident):
        raise ValueError("Choose another member's active, unspent contribution.")
    original = _active(db,now,spent)
    active = [item for item in original if item["id"]!=replace]
    if replace and len(active)==len(original):
        raise ValueError("The priority to replace is no longer live.")
    if (not _capacity(db,now,spent,active)["free"] or any(r["contribution"]==ident for r in original)
            or sum(r["recipient"]==target["author"] for r in active)
            +sum(r["member_id"]==target["author"] and r["created"]>now-store.DAY for r in spent.values())>=2):
        raise ValueError("No free priority for this member under the existing ceiling.")
    db.execute("UPDATE org_priority_grants SET closed=? WHERE closed IS NULL AND (id=? OR task=?)",
               (now,replace,target["task"]))
    grant = db.execute("""INSERT INTO org_priority_grants(contribution,task,recipient,epoch,created,expires)
                       VALUES(?,?,?,?,?,?)""",(ident,target["task"],target["author"],store.settings(db)["epoch"],
                                                now,now+store.DAY)).lastrowid
    if replace:
        _log(db,actor,now,"release",replace,reason)
    _log(db,actor,now,"allocate",grant,reason)
    return grant


def release(db,actor,now,grant,reason,*,revision):
    _authorize(db,actor,revision)
    store.integer(grant,1,2**63-1,"priority")
    reason = store.clean(reason,180,"release reason")
    if not any(item["id"]==grant for item in _active(db,now)):
        raise ValueError("That priority is not available.")
    db.execute("UPDATE org_priority_grants SET closed=? WHERE id=?",(now,grant))
    _log(db,actor,now,"release",grant,reason)


def _headroom(db,now,turn=None):
    """Defend the routine ceiling even if a caller passed an old availability count."""
    from . import org_capacity
    ctl = store.settings(db)
    if not _limit(ctl):
        return False
    used = db.execute("""SELECT count(*) FROM org_turns WHERE (charged=1 AND sent_at>?)
                      OR (epoch=? AND status='preparing' AND deadline>? AND charged=0
                      AND id!=coalesce(?,0))""",(now-store.DAY,ctl["epoch"],now,turn)).fetchone()[0]
    return used+org_capacity.reserved_calls(db,now=now)<ctl["budget"]-ctl["reserve"]


def preferred(db,now,candidates,available):
    """Only compare already eligible ordinary candidates. Never create or expand capacity."""
    if type(available) is not int or available<=0 or not installed(db):
        return None
    candidates = list(dict.fromkeys(candidates))
    if len(candidates)<2 or not _headroom(db,now):
        return None
    spent = _spent(db,now)
    active = _active(db,now,spent)
    cap = _capacity(db,now,spent,active)
    if cap["used"]>=cap["limit"]:
        return None
    best = next((r["recipient"] for r in active if r["recipient"] in candidates),None)
    return best if best!=candidates[0] else None


def consume(db,actor,now,turn_id):
    """Bind once to the scheduler's existing ordinary reservation in its writer transaction."""
    store.integer(turn_id,1,2**63-1,"turn")
    if not installed(db):
        return False
    spent = _spent(db,now)
    active = _active(db,now,spent)
    cap = _capacity(db,now,spent,active)
    grant = next((r for r in active if r["recipient"]==actor),None)
    if (not grant or not _headroom(db,now,turn_id) or cap["used"]>=cap["limit"] or db.execute(
            "SELECT 1 FROM org_priority_debits WHERE turn=?",(turn_id,)).fetchone()):
        return False
    live = db.execute("""SELECT 1 FROM org_turns t JOIN org_control c ON c.epoch=t.epoch
                    WHERE c.enabled=1 AND t.id=? AND t.member_id=? AND t.status='preparing'
                    AND t.started_at<=? AND t.deadline>? AND t.charged=0 AND t.finished_at IS NULL""",
                    (turn_id,actor,now,now)).fetchone()
    if not live:
        return False
    db.execute("""INSERT INTO org_priority_debits(turn,grant_id,task,created)
                  SELECT ?,id,task,? FROM org_priority_grants WHERE id=?""",(turn_id,now,grant["id"]))
    _log(db,actor,now,"reserve",turn_id,"Ordinary turn reservation.")
    return True


def _adopters(db,now,winners):
    """Each current user counts once across calculations and guides."""
    from . import org_guides
    people = {}
    for entry in winners.values():
        people.setdefault(entry["author"],set()).add(entry["consumer"])
    for author,adopters in org_guides.adopters(db,now):
        people.setdefault(author,set()).update(adopters)
    return people


def _members(db,now,winners,spent,active):
    rows = {r["id"]:dict(member=r["id"],team=r["sector"],reputation=0,earned=0,unspent=0,allocated=0,
                         available=0,used=0,improvements=0)
            for r in db.execute("SELECT id,sector FROM org_members WHERE active=1 ORDER BY sector,id")}
    people = _adopters(db,now,winners)
    for task,entry in winners.items():
        score = rows[entry["author"]]
        score["earned"] += 1
        score["unspent"] += task not in spent
        score["improvements"] += json.loads(entry["measurement"])["outcome"]=="improved"
    for allocation in active:
        rows[allocation["recipient"]]["allocated"]+=1
    for item in spent.values():
        if item["member_id"] in rows:
            rows[item["member_id"]]["used"]+=1
    for actor,score in rows.items():
        # Reputation is a count of distinct current adopters, never speed, cost or calls.
        score["reputation"] = len(people.get(actor,()))
        score["available"] = score["unspent"]-score["allocated"]
    return rows


def summary(db,actor,now):
    store.member(db,actor)
    spent = _spent(db,now)
    tasks = ({r[0] for r in db.execute("SELECT task FROM org_contributions WHERE author=?",(actor,))}
             if installed(db) else set())
    active = [r for r in _active(db,now,spent) if r["recipient"]==actor] if tasks else []
    return _members(db,now,_winners(db,tasks=tasks),spent,active)[actor]


def _teams(rows):
    groups = {}
    for r in rows:
        team = groups.setdefault(r["team"],dict(team=r["team"],members=0,contributors=0,earned=0,
                                                 available=0,allocated=0,used=0,improvements=0))
        team["members"]+=1
        team["contributors"]+=bool(r["reputation"])
        for key in ("earned","available","allocated","used","improvements"):
            team[key]+=r[key]
    return groups


def team(db,now,sector=None):
    spent = _spent(db,now)
    rows = _members(db,now,_winners(db),spent,_active(db,now,spent))
    totals = _teams(rows.values())
    return totals.get(sector) if sector else list(totals.values())


def evidence(db,now,actor=None,limit=20,*,before=None):
    """Bounded newest-first cards. Use 'before' for paging and receipt for exact pairs."""
    store.integer(limit,1,50,"evidence limit")
    if not installed(db) or not skills.installed(db):
        return []
    end = store.integer(before,1,2**63-1,"cursor") if before is not None else 2**63-1
    # Authors see aggregate credit for Studio use, never another team's trial details.
    rows = list(db.execute("""SELECT * FROM org_contributions c WHERE id<? AND
            (? IS NULL OR consumer=? OR (author=? AND NOT EXISTS (
                SELECT 1 FROM org_skill_decisions d WHERE d.skill=c.skill AND d.revision=c.revision
                AND d.decision='propose_studio'))) ORDER BY id DESC LIMIT ?""",(end,actor,actor,actor,limit)))
    winners = {r["id"] for r in _winners(db,tasks={r["task"] for r in rows}).values()}
    spent = _spent(db,now)
    allocated = {r["contribution"] for r in _active(db,now,spent)}
    return [_card(r,r["id"] in winners,r["task"] in spent,allocated=r["id"] in allocated,
                  valid=r["id"] in winners or
                  _valid(db,r,json.loads(r["measurement"]))) for r in rows]


def recent(db,actor,now):
    skills._member(db,actor)
    return [r for r in evidence(db,now,actor,limit=12) if r["status"] not in ("withdrawn","invalidated")][:4]


def overview(db,now):
    spent = _spent(db,now)
    active = _active(db,now,spent)
    members = _members(db,now,_winners(db),spent,active)
    return dict(members=list(members.values()),teams=list(_teams(members.values()).values()),
                revision=revision(db),capacity=_capacity(db,now,spent,active),allocations=active,
                evidence=evidence(db,now),cents=None)


def _uses(db,actor):
    if not skills.installed(db):
        return []
    seen = """AND NOT EXISTS(SELECT 1 FROM org_contributions c WHERE c.consumer=t.actor
              AND c.code=t.digest AND (c.trial>=t.id OR c.withdrawn IS NOT NULL OR c.skill!=t.skill
                OR (c.revision>=t.revision AND c.field NOT LIKE 'lookup_%')))""" if installed(db) else ""
    candidates = db.execute(f"""SELECT max(t.id) FROM org_skill_trials t JOIN org_skills s ON s.id=t.skill
         WHERE s.active=t.revision AND t.actor=? AND t.phase='run' AND s.author!=t.actor {seen}
         GROUP BY t.digest ORDER BY max(t.id) DESC LIMIT 12""",(actor,))
    uses = []
    for row in candidates:
        try:
            trial,_,_ = _use(db,actor,row[0])
        except ValueError:
            continue
        if _prior(db,trial):
            continue
        uses.append(dict(trial_id=row[0],skill=trial["id"],revision=trial["revision"],name=trial["name"],
                         field=trial["field"],steps=trial["steps"],ok=trial["ok"],observed=trial["observed"]))
        if len(uses)>=3:
            break
    return uses


def offer(db,who,context,schema,now):
    from . import org_readers
    if context.get("simulation") or org_readers.reading(who) or not skills.installed(db):
        return ""
    actor = who["id"]
    account = summary(db,actor,now)
    recent_uses = _uses(db,actor)
    prior = recent(db,actor,now)
    info = dict(revision=revision(db),account=account,uses=recent_uses,recent=prior)
    actions = [""]
    if recent_uses:
        actions.append("adopt")
    if any(item["user"]==actor and item["status"]=="active" for item in prior):
        actions.append("withdraw")
    if actor==org_roster.coordinator(db) and installed(db):
        spent = _spent(db,now)
        grants = _active(db,now,spent)
        held = {g["contribution"] for g in grants}
        options = []
        for key,r in _winners(db).items():
            if key in spent or r["id"] in held or r["author"]==actor:
                continue
            shared = skills._version(db,r["skill"],r["revision"])["studio"]
            options.append(dict(id=r["id"],author=r["author"],team=r["sector"],revision=r["revision"],
                   name=f"Skill #{r['skill']}" if shared else r["name"],
                   outcome="verified" if shared else json.loads(r["measurement"])["outcome"]))
        capacity = _capacity(db,now,spent,grants)
        if len(options)>8:
            start = 8*(who["turns"] or 0)%len(options)
            options = options[start:]+options[:start]
        info.update(capacity=capacity,priorities=grants,candidates=options[:8])
        if options and (capacity["free"] or grants):
            actions.append("allocate")
        if grants:
            actions.append("release")
    if not (len(actions)>1 or prior or account["earned"] or account["used"]):
        return ""
    context["economy"] = info
    if len(actions)>1:
        props = dict(action={"type":"string","enum":actions},id={"type":"integer"},replace={"type":"integer"},
                     objective={"type":"string","enum":["",*checks.OBJECTIVES]},reason={"type":"string"})
        schema["properties"]["economy"] = dict(type="object",properties=props,required=list(props),
                                              additionalProperties=False)
    return ("\nCredit is for verified independent use. To adopt a useful calculation, supply its trial_id as id, "
        "the intended objective and why it helped. largest_gap means the largest absolute adjacent change. "
        "Studio compares quality and local computation time. Monetary savings remain unknown. "
        "Withdraw your own contribution by its id if the use no longer applies. "
        "Only the coordinator can allocate one earned queue preference by candidate id. Use replace to transfer an "
        "existing priority by priority id, or release one by id. Respect urgency, time and spending limits. "
        "Do not award for activity alone. Use empty strings and zeroes when taking no action.")


def apply(db,who,context,result,now):
    item = result.get("economy") or {}
    if not isinstance(item,dict) or not item.get("action"):
        return None
    actor = who["id"]
    try:
        if (context.get("simulation") or not store.settings(db)["enabled"]
                or set(item)!={"action","id","replace","objective","reason"}):
            raise ValueError("That credit decision is unavailable.")
        info = context.get("economy",{})
        ident = store.integer(item["id"],1,2**63-1,"choice")
        action, reason = item["action"],item["reason"]
        if action=="adopt" and any(r["trial_id"]==ident for r in info.get("uses",())):
            recorded = adopt(db,actor,now,ident,item["objective"],reason)
            if recorded["trial_id"]!=ident or recorded["status"] in ("invalidated","withdrawn","superseded"):
                raise ValueError("This calculation was already evaluated. No new credit.")
            status = recorded["outcome"].replace("_"," ").capitalize()
            return f"Contribution #{recorded['id']} recorded. {status}."
        if action=="withdraw" and any(r["id"]==ident and r["user"]==actor for r in info.get("recent",())):
            withdraw(db,actor,now,ident,reason)
            return f"Contribution #{ident} withdrawn."
        if action=="allocate" and any(r["id"]==ident for r in info.get("candidates",())):
            if item["replace"] and not any(r["id"]==item["replace"] for r in info.get("priorities",())):
                raise ValueError("Choose a listed priority.")
            grant = allocate(db,actor,now,ident,reason,revision=info["revision"],replace=item["replace"])
            return f"Priority #{grant} allocated within the current allowance."
        if action=="release" and any(r["id"]==ident for r in info.get("priorities",())):
            release(db,actor,now,ident,reason,revision=info["revision"])
            return f"Priority #{ident} released."
        raise ValueError("Choose current evidence or an offered priority.")
    except ValueError as error:
        return store.Held("Credit held. "+str(error))
