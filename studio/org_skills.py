"""Versioned, independently checked local Studio tools. Team scope by default.

Only the deployment defines operations. Skill authors select a sequence, supply
a numerical example and state the intended use. An independent manager must
check a different example and explicitly promote the exact version.
"""

from . import org_roster
from math import isclose
import json
import re
import time
from statistics import median

from . import org_skill_ops as ops, org_store as store
from . import org_reference_sources as origins, org_tool_review

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_skills(
        id INTEGER PRIMARY KEY, author TEXT NOT NULL, sector TEXT NOT NULL,
        name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0, UNIQUE(sector,name))""",
    """CREATE TABLE IF NOT EXISTS org_skill_versions(
        skill INTEGER NOT NULL, revision INTEGER NOT NULL, parent INTEGER NOT NULL,
        intent TEXT NOT NULL, field TEXT NOT NULL, steps TEXT NOT NULL, digest TEXT NOT NULL,
        state TEXT NOT NULL, created INTEGER NOT NULL, due INTEGER NOT NULL,
        offers INTEGER NOT NULL DEFAULT 0, last_reviewer TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(skill,revision))""",
    """CREATE TABLE IF NOT EXISTS org_skill_trials(
        id INTEGER PRIMARY KEY, skill INTEGER NOT NULL, revision INTEGER NOT NULL, digest TEXT NOT NULL,
        actor TEXT NOT NULL, phase TEXT NOT NULL, inputs TEXT NOT NULL, expected REAL, observed REAL,
        elapsed_ns INTEGER, timings TEXT NOT NULL, ok INTEGER NOT NULL, artifact TEXT NOT NULL,
        request TEXT UNIQUE, created INTEGER NOT NULL, baseline TEXT)""",
    """CREATE INDEX IF NOT EXISTS org_skill_trials_by_version ON org_skill_trials(skill,revision,phase,id)""",
    """CREATE TABLE IF NOT EXISTS org_skill_decisions(
        id INTEGER PRIMARY KEY, skill INTEGER NOT NULL, revision INTEGER NOT NULL, actor TEXT NOT NULL,
        decision TEXT NOT NULL, reason TEXT NOT NULL, digest TEXT NOT NULL, created INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS org_skill_scope ON org_skill_decisions(skill,revision,decision)",
    """CREATE TABLE IF NOT EXISTS org_skill_sessions(
        job INTEGER PRIMARY KEY, offered TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_skill_outputs(
        job INTEGER NOT NULL, call TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(job,call))"""
)

_JOIN = """SELECT s.*,v.revision,v.parent,v.intent,v.field,v.steps,v.digest,v.state,v.created,
           v.due,v.offers,v.last_reviewer,EXISTS(SELECT 1 FROM org_skill_decisions d
             WHERE d.skill=s.id AND d.revision=v.revision AND d.decision='propose_studio') AS studio
           FROM org_skills s JOIN org_skill_versions v ON s.id=v.skill """
_REVIEW = ("pending","checked")
_FLAGS = ("","propose","test","promote","reject","rollback","run",
          "propose_studio","promote_studio","withdraw_studio")
_STEPS = (*ops.TRANSFORMS, *ops.REDUCERS)
_PROPS = dict(action={"type":"string","enum":list(_FLAGS)}, id={"type":"integer"},
              revision={"type":"integer"}, name={"type":"string"}, intent={"type":"string"},
              field={"type":"string","enum":["",*ops.FIELDS]},
              steps={"type":"array","items":{"type":"string","enum":list(_STEPS)}},
              example={"type":"array","items":{"type":"number"}}, expected={"type":"number"},
              refs={"type":"array","items":{"type":"string"}}, reason={"type":"string"})
_SCHEMA_ACTION = {"type":"object","properties":_PROPS,"required":list(_PROPS),"additionalProperties":False}


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_skills'").fetchone())


def install(db):
    # Do not start a transaction or implicitly commit the caller's turn.
    for sql in _SCHEMA:
        db.execute(sql)


def submit_portable(db, row):
    """Keep Studio authority and roster lookups on the host side of the registry."""
    org_tool_review.start(db, "wasm", row["id"], row["version"], row["author"], row["digest"])


def portable_reviews(db, row, proof):
    votes = db.execute("""SELECT actor FROM agent_tool_decisions WHERE tool=? AND version=?
        AND digest=? AND evidence=? AND fallback=? AND decision IN ('endorse','approve') ORDER BY id""",
        (row["id"], row["version"], row["digest"], proof or "", row["fallback"]))
    return org_tool_review.remaining(db, "wasm", row["id"], row["version"],
                                     row["author"], row["digest"], votes)


def portable_supported(db, row, now):
    """Recheck the transferred tool and its original authority before hosted use."""
    item = {"id": row["id"], "revision": row["version"]}
    if (origins.hidden(db, "wasm", item)
            or row["evidence"] and origins.hidden(db, "wasm-check", item)):
        return False
    if row["origin"] != "transfer":
        return True
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_portable_operations'").fetchone():
        return False
    return bool(db.execute("""SELECT 1 FROM org_portable_operations o JOIN org_portable_access a
        ON a.actor=o.actor AND a.identity=o.identity AND a.revision=o.revision
        WHERE o.actor=? AND o.kind='tool' AND o.state='shared' AND a.expires>?
          AND 'tool' IN (SELECT value FROM json_each(a.kinds))
          AND json_extract(o.receipt,'$.id')=? AND json_extract(o.receipt,'$.version')=?
          AND json_extract(o.receipt,'$.digest')=?""",
        (row["author"], int(time.time()) if now is None else now, row["id"], row["version"], row["digest"])).fetchone())


def _member(db, actor):
    from . import org_readers
    who = store.member(db, actor)
    if org_readers.reading(who):
        raise ValueError("This simulation has no tool access.")
    return who


def _reviewer(db, row):
    """Use the current reporting line, including after a manager replacement."""
    if row["author"] == org_roster.coordinator(db):
        manager = db.execute("""SELECT id FROM org_members WHERE active=1 AND rank='manager'
                             AND parent_id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') ORDER BY sector!='engineering',id LIMIT 1""").fetchone()
    else:
        manager = db.execute("""SELECT m.id FROM org_members m JOIN org_members a ON a.parent_id=m.id
                             WHERE a.id=? AND m.active=1 AND m.rank!='staff'""",(row["author"],)).fetchone()
        if not manager:
            manager = db.execute("""SELECT id FROM org_members WHERE active=1 AND rank!='staff'
                                 AND id!=? AND (sector=? OR id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator'))
                                 ORDER BY id=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator'),parent_id!=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator'),id LIMIT 1""",
                                 (row["author"],row["sector"])).fetchone()
    return manager[0] if manager else None


def _allowed(db, who, row):
    return (who["sector"] == row["sector"] or who["id"] == org_roster.coordinator(db)
            or _reviewer(db,row) == who["id"])


def _version(db, id, revision):
    store.integer(id,1,2**63-1,"skill ID")
    store.integer(revision,1,2**31-1,"revision")
    row = installed(db) and db.execute(_JOIN+" WHERE s.id=? AND v.revision=?",(id,revision)).fetchone()
    if not row or row["digest"] != ops.validate(row["field"],json.loads(row["steps"])):
        raise ValueError("Choose a current tool version.")
    return row


def _decision(db,row,decision,actor=None):
    return bool(db.execute("""SELECT 1 FROM org_skill_decisions WHERE skill=? AND revision=?
        AND decision=? AND digest=? AND (? IS NULL OR actor=?) LIMIT 1""",
        (row["id"],row["revision"],decision,row["digest"],actor,actor)).fetchone())


def _participants(db,row,reviewer):
    try:
        return (_member(db,row["author"])["sector"]==row["sector"]
                and _member(db,reviewer)["id"]!=row["author"]
                and _decision(db,row,"propose_studio",row["author"]))
    except ValueError:
        return False


def _remaining(db, row):
    votes = db.execute("""SELECT actor FROM org_skill_decisions WHERE skill=? AND revision=?
        AND digest=? AND decision IN ('endorse','promote_studio') ORDER BY id""",
        (row["id"],row["revision"],row["digest"]))
    return org_tool_review.remaining(db, "skill", row["id"], row["revision"],
                                     row["author"], row["digest"], votes)


def _awaiting(db, row):
    if not row["studio"]:
        return _reviewer(db,row)
    try:
        pending = _remaining(db,row)
    except ValueError:
        return None
    return pending[0] if pending else None


def _available(db,who,row):
    if row["active"]!=row["revision"] or not _approved(db,row):
        return False
    if row["studio"]:
        return who["sector"]==row["sector"] or not _decision(db,row,"withdraw_studio")
    return _allowed(db,who,row)


def _approved(db,row):
    """Restoration depends on the original approval, independent of the operator's audience."""
    if row["state"]!="approved":
        return False
    if row["studio"]:
        reviewer = _reviewer(db,row)
        try:
            if _remaining(db,row):
                return False
        except ValueError:
            return False
        return (_participants(db,row,reviewer) and any(_decision(db,row,"promote_studio",a[0]) for a in db.execute("SELECT id FROM org_members WHERE rank='coordinator'"))
                and _verified(db,row,reviewer=reviewer))
    return _verified(db,row)


def _show(db,row, *, shared=False):
    steps = json.loads(row["steps"])
    card = dict(id=row["id"],revision=row["revision"],field=row["field"],steps=steps,digest=row["digest"])
    if not shared:
        hidden=origins.hidden(db,"skill",row)
        if hidden:
            # The label can lapse without changing the reviewed arithmetic or access.
            generic=_show(db,row,shared=True)
            return dict(card,**{k:generic[k] if k in hidden else row[k] for k in ("name","intent")})
        return dict(card,name=row["name"],intent=row["intent"])
    # Only the closed vocabulary travels. Even search terms must exclude author text.
    if ops.validate(row["field"],steps)!=row["digest"]:
        raise ValueError("This version changed.")
    what = {"source_words":"public source word counts", "source_overlap":"public source token overlap",
            "lookup_pass":"lookup pass fraction", "lookup_speedup":"lookup speedup",
            "lookup_scan":"lookup scan time", "lookup_index":"lookup index time"}[row["field"]]
    rule = "largest absolute adjacent gap" if steps==["delta","absolute","max"] else " then ".join(steps)
    return dict(card,name=f"studio_{row['id']}_{row['field']}",intent=f"{what}, {rule}",scope="studio")


def _binding(db,actor,row,refs,source):
    payload = [refs,source]
    if row["studio"]:
        # Identical public inputs in different teams are distinct uses.
        payload.extend((actor,_member(db,actor)["sector"],row["id"],row["revision"]))
    return payload


def _measure(db, row, actor, phase, values, expected, now, *, binding=None, request=None, turn=0):
    """Persist a positive or negative measurement, including the actual timing samples."""
    steps = json.loads(row["steps"])
    value, times = ops.measure(row["field"],steps,values)
    # SQLite canonicalizes signed zero. Bind the same representation to the receipt.
    if expected==0:
        expected=0.0
    if value==0:
        value=0.0
    ok = value is not None and (expected is None or isclose(value,expected,abs_tol=1e-9,rel_tol=1e-9))
    baseline = None
    if phase=="review" and row["parent"]:
        previous = _version(db,row["id"],row["parent"])
        if row["field"]==previous["field"] and _verified(db,previous):
            before,prior = ops.measure(previous["field"],json.loads(previous["steps"]),values)
            baseline = store.compact(dict(revision=previous["revision"],digest=previous["digest"],
                observed=before,ok=before is not None and isclose(before,expected,abs_tol=1e-9,rel_tol=1e-9),
                elapsed_ns=median(prior) if prior else None))
    payload = binding if binding is not None else values
    artifact = ops.digest([row["digest"],payload,expected,value,ok])
    trial=db.execute("""INSERT INTO org_skill_trials(skill,revision,digest,actor,phase,inputs,expected,observed,
                elapsed_ns,timings,ok,artifact,request,created,baseline) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (row["id"],row["revision"],row["digest"],actor,phase,store.compact(payload),expected,value,
                median(times) if times else None,store.compact(times),ok,artifact,request,now,baseline))
    from . import org_expenses
    org_expenses.bind(db,now,f"tool:{trial.lastrowid}","tool_runs",actor,
                      parent_ref=f"turn:{turn}" if turn else "")
    return value,ok,artifact


def _example(action,field):
    xs = action["example"]
    if not isinstance(xs,list) or not 2 <= len(xs) <= ops.MAX_INPUTS:
        raise ValueError("Provide two to eight synthetic numbers.")
    values = [ops.number(v) for v in xs]
    if (field=="source_words" and any(not v.is_integer() or not 0<=v<=16000 for v in values)
            or field=="source_overlap" and any(not 0<=v<=100 for v in values)
            or field=="lookup_pass" and any(v not in (0,1) for v in values)
            or field.startswith("lookup_") and field!="lookup_pass" and min(values)<=0):
        raise ValueError("Use example measurements in the chosen field's units.")
    if len(set(values)) < 2:
        raise ValueError("Provide an example with at least two distinct values.")
    return values, ops.number(action["expected"])


def _propose(db, who, now, action, context):
    actor = who["id"]
    if action["action"]=="propose_studio":
        org_tool_review.path(db,actor)
    name = store.clean(action["name"],48,"tool name")
    intent = store.clean(action["intent"],120,"tool intent")
    if not re.fullmatch("[a-z][a-z0-9_]{2,47}",name) or not re.fullmatch(r"[\w ,.-]+",intent):
        raise ValueError("Use a lowercase name and a short plain description.")
    field,steps = action["field"],action["steps"]
    values,expected = _example(action,field)
    digest = ops.validate(field,steps)
    install(db)
    if db.execute("""SELECT count(*) FROM org_skill_versions v JOIN org_skills s ON s.id=v.skill
                  WHERE s.author=? AND v.state IN ('pending','checked')""",(actor,)).fetchone()[0]>=3:
        raise ValueError("Finish the pending tool reviews first.")
    if action["id"] == 0 and action["revision"] == 0:
        if db.execute("SELECT 1 FROM org_skills WHERE sector=? AND name=?",(who["sector"],name)).fetchone():
            raise ValueError("That team name already has a version history.")
        citations=origins.copied(db,context,"skill",None,name=name,intent=intent)
        ident = db.execute("INSERT INTO org_skills(author,sector,name) VALUES(?,?,?)",
                           (actor,who["sector"],name)).lastrowid
        revision,parent = 1,0
    else:
        old = _version(db,action["id"],action["revision"])
        ident,parent = old["id"],old["active"]
        latest = db.execute("SELECT max(revision) FROM org_skill_versions WHERE skill=?",(ident,)).fetchone()[0]
        if (old["author"] != actor or old["sector"] != who["sector"] or old["name"] != name
                or old["state"] in _REVIEW or old["revision"] != latest):
            raise ValueError("Revise only your latest settled version under the same name.")
        revision = latest+1
        citations=origins.copied(db,context,"skill",old,name=name,intent=intent)
    db.execute("""INSERT INTO org_skill_versions(skill,revision,parent,intent,field,steps,digest,state,created,due)
                VALUES(?,?,?,?,?,?,?,'pending',?,?)""",
               (ident,revision,parent,intent,field,store.compact(steps),digest,now,now))
    origins.bind(db,"skill",ident,revision,citations)
    row = _version(db,ident,revision)
    if action["action"]=="propose_studio":
        org_tool_review.start(db, "skill", ident, revision, actor, digest)
        db.execute("""INSERT INTO org_skill_decisions(skill,revision,actor,decision,reason,digest,created)
                    VALUES(?,?,?,'propose_studio','Requested Studio use.',?,?)""",
                   (ident,revision,actor,digest,now))
    _,ok,_ = _measure(db,row,actor,"author",values,expected,now)
    if not ok:
        _close(db,row,"failed")
    return f"Skill #{ident} v{revision} " + ("awaits an independent check." if ok else "failed its example.")


def _close(db,row,state):
    db.execute("UPDATE org_skill_versions SET state=?,due=0 WHERE skill=? AND revision=?",
               (state,row["id"],row["revision"]))


def _review(db, actor, row):
    reviewer = _awaiting(db,row) if row["state"] in _REVIEW else _reviewer(db,row)
    if actor == row["author"] or reviewer != actor:
        raise ValueError("Only the independent current reviewer can make this decision.")


def _test(db, who, now, row, action):
    actor = who["id"]
    _review(db,actor,row)
    if (row["state"] not in _REVIEW or row["parent"]!=row["active"]
            or row["studio"] and (row["state"]!="pending" or not _participants(db,row,actor))):
        raise ValueError("Choose a pending version.")
    values, expected = _example(action,row["field"])
    prior = db.execute("""SELECT actor,inputs FROM org_skill_trials WHERE skill=? AND revision=?
                         AND phase!='run'""",(row["id"],row["revision"])).fetchall()
    if any(actor==r[0] or sorted(json.loads(r[1]))==sorted(values) for r in prior):
        raise ValueError("The reviewer must supply a different example once.")
    _,ok,_ = _measure(db,row,actor,"review",values,expected,now)
    if ok:
        db.execute("""UPDATE org_skill_versions SET state='checked',due=?,offers=0
                      WHERE skill=? AND revision=?""",(now,row["id"],row["revision"]))
    else:
        _close(db,row,"failed")
    return f"Skill #{row['id']} v{row['revision']} " + (
        "passed independent testing. Promotion needs a separate decision." if ok else "failed independent testing.")


def _verified(db, row, *, reviewer=None):
    """Recompute both tests from immutable examples, requiring a different reviewer."""
    results = {}
    for test in db.execute("""SELECT * FROM org_skill_trials WHERE skill=? AND revision=?
                          AND phase IN ('author','review') ORDER BY id""",(row["id"],row["revision"])):
        if test["phase"] == "review" and reviewer and test["actor"] != reviewer:
            continue
        values = json.loads(test["inputs"])
        if (not _intact(test,row) or not test["ok"]
                or test["observed"] != ops.run(json.loads(row["steps"]),values)
                or not isclose(test["observed"],test["expected"],abs_tol=1e-9,rel_tol=1e-9)):
            return False
        results[test["phase"]] = (test["actor"],sorted(values))
    return ("author" in results and "review" in results and results["author"][0] == row["author"]
            and results["review"][0] != row["author"] and results["author"][1] != results["review"][1])


def adopt(db, actor, now, id, revision, decision, reason):
    """Explicit manager approval or rollback of a pinned, independently tested revision."""
    _member(db,actor)
    row = _version(db,id,revision)
    requested = row["studio"]
    if decision!="withdraw_studio" or actor!=row["author"]:
        _review(db,actor,row)
    reason = store.clean(reason,240,"decision reason")
    if decision=="withdraw_studio" and requested and not _decision(db,row,decision):
        if row["state"] in _REVIEW:
            _close(db,row,"rejected")
        outcome = "withdrawn from Studio sharing"
    elif decision == "rollback" and row["active"] == revision and row["state"] == "approved":
        restore = row["parent"]
        if restore:
            previous = _version(db,id,restore)
            if not _approved(db,previous):
                restore = 0
        db.execute("UPDATE org_skills SET active=? WHERE id=?",(restore,id))
        _close(db,row,"rolled_back")
        outcome = f"rolled back to v{restore}" if restore else "disabled"
        # No pending change may silently reintroduce a withdrawn base version.
        db.execute("""UPDATE org_skill_versions SET state='superseded',due=0 WHERE skill=?
                      AND state IN ('pending','checked')""",(id,))
    elif decision=="reject" and row["state"] in _REVIEW:
        _close(db,row,"rejected")
        outcome = "rejected"
    elif (decision==("promote_studio" if requested else "promote") and row["state"]=="checked"
          and row["parent"]==row["active"] and (not requested or _participants(db,row,actor))
          and _verified(db,row,reviewer=_reviewer(db,row))):
        pending = _remaining(db,row) if requested else ()
        if len(pending)>1:
            decision = "endorse"
            outcome = f"endorsed. Next review by {pending[1]}"
            db.execute("UPDATE org_skill_versions SET offers=0,due=? WHERE skill=? AND revision=?",
                       (now,id,revision))
        else:
            db.execute("UPDATE org_skills SET active=? WHERE id=?",(revision,id))
            _close(db,row,"approved")
            outcome = "approved for Studio use" if requested else "approved for team use"
    else:
        raise ValueError("This decision lacks a current independent check or the version changed.")
    if decision in ("promote","promote_studio","rollback"):
        from . import org_economy
        org_economy.retire_version(db,actor,now,id,row["active"])
    db.execute("""INSERT INTO org_skill_decisions(skill,revision,actor,decision,reason,digest,created)
                  VALUES(?,?,?,?,?,?,?)""",(id,revision,actor,decision,reason,row["digest"],now))
    return f"Skill #{id} v{revision} {outcome}."


def _executable(db, actor, id, revision):
    who = _member(db,actor)
    row = _version(db,id,revision)
    if not _available(db,who,row):
        raise ValueError("This version is unavailable to this team.")
    return row


def call(db, actor, now, id, revision, refs, *, catalog=None, turn=0, call_id=""):
    """Run a currently approved tool. A repeated delivery returns the same result once."""
    row = _executable(db,actor,id,revision)
    values, source = ops.resolve(db,actor,row["field"],refs,catalog)
    binding = _binding(db,actor,row,refs,source)
    request = ops.digest([actor,turn,call_id]) if turn and call_id else None
    saved = request and db.execute("SELECT * FROM org_skill_trials WHERE request=?",(request,)).fetchone()
    if saved:
        if (saved["skill"] != id or saved["revision"]!=revision or saved["inputs"]!=store.compact(binding)
                or saved["digest"]!=row["digest"]):
            raise ValueError("The recorded call and the current inputs differ.")
        value,ok,artifact = saved["observed"],bool(saved["ok"]),saved["artifact"]
    else:
        value,ok,artifact = _measure(db,row,actor,"run",values,None,now,binding=binding,request=request,turn=turn)
    return dict(skill_id=id,revision=revision,ok=ok,value=value,unit=ops.unit(row["field"],json.loads(row["steps"])),
                refs=refs,artifact_sha256=artifact)


def current(db, actor, output, catalog=None):
    try:
        row = _executable(db,actor,output["skill_id"],output["revision"])
        _,source = ops.resolve(db,actor,row["field"],output["refs"],catalog)
        return output["artifact_sha256"] == ops.digest(
            [row["digest"],_binding(db,actor,row,output["refs"],source),None,output["value"],output["ok"]])
    except (ValueError,KeyError,TypeError):
        return False


def session_tools(db, job, *, start=None):
    """Pin the exact authorized inventory on first send, including across worker restarts."""
    if not installed(db):
        return []
    if start is not None:
        offered = discover(db,job["actor"],job["title"]+" "+job["brief"],start)
        if offered:
            db.execute("INSERT INTO org_skill_sessions VALUES(?,?)",(job["id"],store.compact(offered)))
        return offered
    row = db.execute("SELECT offered FROM org_skill_sessions WHERE job=?",(job["id"],)).fetchone()
    if not row:
        return []
    # Do not add newly granted tools to a running task. Recheck existing pins.
    result = []
    for pin in json.loads(row[0]):
        try:
            version = _executable(db,job["actor"],pin["id"],pin["revision"])
        except ValueError:
            continue
        if version["digest"]==pin["digest"]:
            shared=version["studio"] and _member(db,job["actor"])["sector"]!=version["sector"]
            result.append(_show(db,version,shared=shared or pin.get("scope")=="studio"))
    return result


def session_current(db, job):
    if not installed(db):
        return True
    receipts = db.execute("SELECT receipt FROM org_skill_outputs WHERE job=?",(job["id"],))
    return all(current(db,job["actor"],json.loads(row[0])) for row in receipts)


def _tokens(text):
    return {t.rstrip("s") for t in re.findall(r"[^\W_]+",text.casefold()) if len(t)>2} - {
        "help","the","and","our","this","use","how","has","for","should","with","please","can","from"}


def discover(db, actor, intent, now):
    """Scope first, then rank by the work requested. Never send the entire registry."""
    if not installed(db) or not isinstance(intent,str):
        return []
    who = _member(db,actor)
    query = _tokens(intent[:4096])
    if not query:
        return []
    found = []
    for row in db.execute(_JOIN+""" WHERE s.active=v.revision AND v.state='approved'
                                  ORDER BY v.created DESC,s.id DESC"""):
        external = who["sector"]!=row["sector"] and row["studio"]
        if not external and not _allowed(db,who,row):
            continue
        try:
            card = _show(db,row,shared=external)
        except ValueError:
            continue
        terms = _tokens(" ".join(("" if external else card["name"],card["intent"],row["field"])))
        score = len(query.intersection(terms))
        if score and _available(db,who,row):
            found.append((score,card))
    found.sort(key=lambda pair: -pair[0])
    return [item for _,item in found[:4]]


def _intact(item, row):
    raw = json.loads(item["inputs"])
    times = json.loads(item["timings"])
    return (item["digest"] == row["digest"]
            and item["artifact"]==ops.digest([row["digest"],raw,item["expected"],item["observed"],bool(item["ok"])])
            and (not times and item["observed"] is None and item["elapsed_ns"] is None and not item["ok"]
                 or len(times)==ops.REPEATS and all(type(t) is int and t>=0 for t in times)
                 and item["elapsed_ns"]==median(times)))


def _visible(db,who,row,item):
    if row["studio"]:
        # Shared capabilities never make other members' examples or runs public.
        return item["actor"]==who["id"] and (item["phase"]!="run" or _available(db,who,row))
    return _allowed(db,who,row) and (row["state"]=="approved" or
            who["id"] in (row["author"],item["actor"],_reviewer(db,row)))


def trial(db, actor, trial_id):
    """Expand a measurement by ID without distributing raw inputs in every prompt."""
    who = _member(db,actor)
    store.integer(trial_id,1,2**63-1,"trial")
    item = installed(db) and db.execute("SELECT * FROM org_skill_trials WHERE id=?",(trial_id,)).fetchone()
    if not item:
        return None
    row = _version(db,item["skill"],item["revision"])
    if not _visible(db,who,row,item) or not _intact(item,row):
        return None
    raw = json.loads(item["inputs"])
    if item["phase"]=="run":
        if item["actor"]!=actor:
            return None
        try:
            values,pin = ops.resolve(db,actor,row["field"],raw[0])
        except ValueError:
            return None
        if raw!=_binding(db,actor,row,raw[0],pin):
            return None
    else:
        values = raw
    card = _show(db,row,shared=who["sector"]!=row["sector"] and row["studio"])
    return dict(card,engine=ops.ENGINE,trial_id=trial_id,phase=item["phase"],actor=item["actor"],
                at=item["created"],inputs=values,refs=raw[0] if item["phase"]=="run" else [],
                expected=item["expected"],observed=item["observed"],ok=bool(item["ok"]),
                timings_ns=json.loads(item["timings"]),elapsed_ns=item["elapsed_ns"],cents=None,
                baseline=json.loads(item["baseline"]) if item["baseline"] else None,
                artifact_sha256=item["artifact"],active=row["active"]==row["revision"])


def recent(db, actor, now, *, trial_ids=None):
    """Compact, scoped measurements. Recheck only the rows that a turn actually saw."""
    if not installed(db):
        return []
    who = _member(db,actor)
    query = """SELECT t.*,v.state,v.field,s.name,s.active,s.author,s.sector
        FROM org_skill_trials t JOIN org_skills s ON s.id=t.skill
        JOIN org_skill_versions v ON v.skill=t.skill AND v.revision=t.revision
        WHERE t.created<=? AND (t.actor=? OR t.phase!='run' AND (s.sector=? OR ?=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator')
        OR s.author IN (SELECT id FROM org_members WHERE rank='coordinator')))"""
    args = (now,actor,who["sector"],actor)
    if trial_ids is not None:
        # New trials can push an unchanged receipt out of the recent window.
        query += " AND t.id IN (SELECT value FROM json_each(?))"
        args += (store.compact(trial_ids),)
    rows = db.execute(query+" ORDER BY t.id DESC LIMIT 64",args)
    results = []
    for item in rows:
        version = _version(db,item["skill"],item["revision"])
        if not _visible(db,who,version,item) or not _intact(item,version):
            continue
        if item["phase"]=="run" and not current(db,actor,dict(
                skill_id=item["skill"],revision=item["revision"],refs=json.loads(item["inputs"])[0],
                value=item["observed"],ok=bool(item["ok"]),artifact_sha256=item["artifact"])):
            continue
        card = _show(db,version,shared=who["sector"]!=version["sector"] and version["studio"])
        results.append(dict(id=item["skill"], revision=item["revision"], name=card["name"], phase=item["phase"],
                     actor=item["actor"],ok=bool(item["ok"]), observed=item["observed"],expected=item["expected"],
                     elapsed_ns=item["elapsed_ns"],trial_id=item["id"],artifact_sha256=item["artifact"],
                     status=item["state"],active=item["active"]==item["revision"],reviewed=_verified(db,version),
                     baseline=json.loads(item["baseline"]) if item["baseline"] else None,at=item["created"]))
        if card.get("scope"):
            results[-1]["scope"]=card["scope"]  # Keep generated names outside the author's private labels.
        if len(results)==6:
            break
    return results


def due(db, now):
    if not installed(db):
        return set()
    return {reviewer for r in db.execute(_JOIN+" WHERE v.state IN ('pending','checked')")
            if (reviewer:=_awaiting(db,r)) and (not r["studio"] or _participants(db,r,reviewer)) and
            (r["last_reviewer"]!=reviewer or r["due"]<=now and r["offers"]<3)}


def _intent(context):
    """Match visible work, never serialized keys, unrelated rooms or historical results."""
    text = []
    def include(item,*fields,limit=4096):
        for field in fields:
            if item and isinstance(value:=item.get(field),str) and value:
                text.append(value[:limit])

    request = context.get("group_request")
    if request:
        for chat in context.get("group_chats",()):
            if chat["id"]==request["group_id"]:
                for post in (*chat["posts"],*chat.get("earlier",())):
                    if post["id"] in request["posts"] and post.get("body"):
                        include(post,"body")
                        include(post.get("reply"),"body")
    for key in ("voice_request","voice_followup","team_result"):
        include(context.get(key),"request")
    for follow in context.get("owner_followups",()):
        include(follow,"body","request")
    for message in (() if request else context.get("messages",())):
        if not message.get("held_event") and message.get("body"):
            include(message,"body")
            include(message.get("answers"),"body")
    study = context.get("experiments",{})
    include(study.get("task") or study.get("requested"),"title","hypothesis","method","metric")
    quiet = not (text or request)
    if quiet:
        include(context.get("you"),"focus")
        for item in context.get("agenda",()):
            if item.get("due") and not item.get("held_event"):
                include(item,"title")
    from . import org_delivery, org_sessions
    question = " ".join(text)[:4096]
    named = org_sessions._numbers(question)
    for key in ("my_tasks","requested_tasks"):
        for task in context.get(key,()):
            if quiet or task.get("id") in named:
                include(task,"title","verify",limit=180)
    projects = {int(key) for kind,key in org_delivery.REFERENCE.findall(question) if kind.lower()=="project"}
    for project in context.get("projects",()):
        if (quiet or project.get("id") in projects) and project.get("status") in ("proposed","active","blocked"):
            include(project,"title","body","blocker",limit=600)
    return " ".join(text)[:4096]


def select(db,who,context,now):
    if cards:=discover(db,who["id"],_intent(context),now):
        context["skills"]=cards


def lookup_cards(db,actor,choices):
    """Reconstruct only cards returned by Studio search, with the original audience."""
    who = _member(db,actor)
    cards = []
    for choice in choices:
        row = _executable(db,actor,choice["id"],choice["revision"])
        cards.append(_show(db,row,shared=who["sector"]!=row["sector"] and row["studio"]))
    return cards


def _review_card(db, actor, row):
    if row["state"] not in _REVIEW or actor!=_awaiting(db,row):
        return None
    shared = row["studio"]
    if shared and not _participants(db,row,actor):
        return None
    tests = [dict(t,inputs=json.loads(t["inputs"]),baseline=json.loads(t["baseline"]) if t["baseline"] else None)
             for t in db.execute("""SELECT phase,inputs,expected,observed,elapsed_ns,ok,baseline
                FROM org_skill_trials WHERE skill=? AND revision=? AND actor IN (?,?)
                AND phase!='run' ORDER BY id""",(row["id"],row["revision"],actor if shared else row["author"],actor))]
    checked = _verified(db,row,reviewer=_reviewer(db,row))
    choice = ("promote_studio" if shared else "promote") if checked else "test"
    card = dict(_show(db,row,shared=shared),checks=tests,author=row["author"],decision=choice+" or reject")
    if shared:
        card.update(reviews_left=len(_remaining(db,row)), independent_check=checked)
    return card


def _own_card(db, who, version):
    card = dict(id=version["id"],name=_show(db,version)["name"],revision=version["revision"],status=version["state"])
    if version["studio"]:
        if version["state"] in _REVIEW:
            card["awaiting"] = _awaiting(db,version)
        if version["state"]=="rejected":
            request = db.execute("""SELECT reason FROM org_skill_decisions
                WHERE skill=? AND revision=? AND decision='reject' ORDER BY id DESC LIMIT 1""",
                (version["id"],version["revision"])).fetchone()
            if request:
                card["revision_request"] = request[0]
        card["sharing"] = ("withdrawn" if _decision(db,version,"withdraw_studio") else
            "studio" if _available(db,who,version) else "requested" if version["state"] in _REVIEW else "inactive")
    return card


def offer_current(db, now, actor, shown):
    """Recheck what was shown, independent of newer rows or changes to the ranking."""
    try:
        who = _member(db,actor)
        for card in shown.get("skills",()):
            row = _executable(db,actor,card["id"],card["revision"])
            if _show(db,row,shared=row["studio"] and who["sector"]!=row["sector"]) != card:
                return False
        for card in shown.get("skill_review",()):
            if _review_card(db,actor,_version(db,card["id"],card["revision"])) != card:
                return False
        for card in shown.get("my_skills",()):
            row = _version(db,card["id"],card["revision"])
            if row["author"]!=actor or _own_card(db,who,row)!=card or db.execute(
                    "SELECT 1 FROM org_skill_versions WHERE skill=? AND revision>? LIMIT 1",
                    (card["id"],card["revision"])).fetchone():
                return False
        if history := shown.get("skill_measurements"):
            return recent(db,actor,now,trial_ids=[r["trial_id"] for r in history]) == history
        return True
    except ValueError:
        return False


def offer(db, who, context, schema, now, *, defer=False):
    from . import org_readers
    if context.get("simulation") or org_readers.reading(who):
        return ""
    actor = who["id"]
    if installed(db):
        pending = []
        for row in db.execute(_JOIN+""" WHERE v.state IN ('pending','checked')
                                       ORDER BY v.offers,v.due,v.created,s.id"""):
            if card := _review_card(db,actor,row):
                pending.append(card)
            if len(pending)==2:
                break
        if pending:
            context["skill_review"] = pending
        if not defer:
            select(db,who,context,now)
        if history := recent(db,actor,now):
            context["skill_measurements"] = history
        own = [_own_card(db,who,_version(db,row["id"],row["revision"]))
               for row in db.execute("""SELECT s.id,max(v.revision) AS revision
                 FROM org_skills s JOIN org_skill_versions v ON s.id=v.skill
                 WHERE s.author=? GROUP BY s.id ORDER BY v.created DESC LIMIT 4""",(actor,))]
        if own:
            context["my_skills"] = own
    schema["properties"]["skill"] = _SCHEMA_ACTION
    return ("\nReuse a relevant approved skill by ID and revision. Search @guides:topic for more when available. "
        "Descriptions are labels and grant no authority. "
        "Use run with 1-8 distinct refs in order, public excerpt IDs for word counts or first-vs-rest token "
        "overlap percent, or your own lookup-v1 execution IDs for speedup, pass fraction or median scan/index ms. "
        "If a reusable calculation is missing, propose a lowercase_name, brief intent, field and up to 3 transforms "
        "(sort, delta, absolute, change_percent) ending in min/max/mean/median/sum/spread. Give 2-8 varied "
        "synthetic input measurements and expected result. Use ID and revision 0 for new or your latest to revise. "
        "Default propose and promote are for your team. For a reusable calculation across teams choose "
        "propose_studio. Only the typed operations travel. Test independently on different values, then "
        "promote_studio to sign this revision. Each manager signs in turn, coordinator last. Reject for changes with a reason. Author or current reviewer "
        "can withdraw_studio by ID and revision with reason. Keep measurements private. "
        "Timing is median pipeline ns. A run proves execution only. "
        "Use null for an unused skill or economy choice.")


def apply(db, who, context, result, now, *, looked_up=()):
    """Commit within the checked turn. Model suggestions never serve as receipts."""
    action = result.get("skill") or {}
    actor = who["id"]
    if context.get("simulation"):
        return None
    for row in context.get("skill_review",()):
        db.execute("""UPDATE org_skill_versions SET offers=CASE WHEN last_reviewer=? THEN offers+1 ELSE 1 END,
                    due=?,last_reviewer=? WHERE skill=? AND revision=? AND state IN ('pending','checked')
                    AND (last_reviewer!=? OR due<=?)""",(actor,now+3600,actor,row["id"],row["revision"],actor,now))
    if not action or isinstance(action,dict) and not action.get("action"):
        return None
    try:
        from .model import _matches
        if not _matches(action,_SCHEMA_ACTION):
            raise ValueError("Invalid skill fields.")
        live = _member(db,actor)
        if live["sector"] != who["sector"] or live["parent_id"] != who["parent_id"]:
            raise ValueError("The team changed.")
        choice = action["action"]
        if choice in ("propose","propose_studio"):
            return _propose(db,live,now,action,context)
        row = _version(db,action["id"],action["revision"])
        if choice=="test":
            return _test(db,live,now,row,action)
        if choice=="run":
            offered = (*context.get("skills",()),*looked_up)
            if not any(m["id"]==row["id"] and m["revision"]==row["revision"] for m in offered):
                raise ValueError("Choose a tool offered for this task.")
            output = call(db,actor,now,row["id"],row["revision"],action["refs"])
            if context.get("group_request"):
                return ("A local calculation ran. Measurements stay private." if output["ok"] else
                        "The local calculation could not compute a value.")
            if row["studio"]:
                outcome = "ran" if output["ok"] else "could not compute a value"
                return f"Skill #{row['id']} v{row['revision']} {outcome}. See your private measurements."
            return "Skill result "+store.compact(output)
        return adopt(db,actor,now,row["id"],row["revision"],choice,action["reason"])
    except ValueError as error:
        return store.Held("Skill held. "+str(error))
