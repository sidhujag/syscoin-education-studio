"""Bounded, opt-in personal memory. Only the worker opens these tables.

A model can offer a short lesson, never edit its instructions or promote a
claim to verified evidence. Working notes, held results and ordinary chat
remain in their own stores. Reconstruct detail from the identified source.
"""
from collections import Counter
from dataclasses import dataclass, replace
from itertools import zip_longest
import json
import math
import re
import time

from . import agent_history, agent_recall, client_dialogue, client_terms
from .agent_store import digest, encode, identifier, placement, text

DAY = 86400
CAPACITY = 128
SUMMARY_BYTES = 160
LEVELS = ("low", "normal", "high")
# Keep bounded exact source references, not a second archive of original prose.
OBSERVATION_PAGES = 4
# One private turn can see seven reminders and twelve recent records.
# A single reminder can refer to many more original inputs than that.
RECENT_OBSERVATIONS = 12
ITERATION_CONTEXT_INPUTS = 7 + RECENT_OBSERVATIONS
ITERATION_CONTEXT_REFERENCES = ITERATION_CONTEXT_INPUTS + agent_history.MAX_REFERENCES
# Days of inactivity before rolling up the detail. Neither reading the
# database nor an idle poll is use. Enduring lessons keep a short summary.
INTERVALS = (7, 23, 99)


def _present(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_mind' AND type='table'").fetchone()


def _install(db):
    db.execute("""CREATE TABLE agent_mind(
        id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, profile TEXT, core TEXT,
        owner TEXT, revision INTEGER, note_revision INTEGER NOT NULL)""")
    db.execute("INSERT INTO agent_mind VALUES(1,0,'','[]','',0,0)")
    db.execute("""CREATE TABLE agent_insights(
        id TEXT PRIMARY KEY, scope TEXT, topic TEXT, insight TEXT, summary TEXT,
        importance INTEGER, created INTEGER, last_used INTEGER, uses INTEGER, stage INTEGER,
        origins TEXT, parents TEXT, terms TEXT, prior TEXT,
        revised INTEGER NOT NULL DEFAULT 0 CHECK(revised IN (0,1)), position INTEGER NOT NULL DEFAULT 0)""")
    from .agent_store import install_order
    install_order(db,"agent_insights")
    # These drafts have no public read/share path. Only the matching outcome
    # transaction can turn one into a memory. Dropped sends are reconciled by ID.
    db.execute("""CREATE TABLE agent_pending_insights(
        request TEXT PRIMARY KEY, data TEXT, event INTEGER DEFAULT 0, checksum TEXT DEFAULT '')""")


def owner(db):
    row = placement(db)
    if row and row["state"] == "placed":
        return "owner:" + digest([row[k] for k in ("origin", "workspace", "reference", "member")])
    return ""


def bind_progress(db, goal):
    """No retrospective claim on earlier work, another placement or a portable import."""
    if settings(db) and (scope := owner(db)):
        db.execute("""CREATE TABLE IF NOT EXISTS agent_goal_scope(
            goal TEXT PRIMARY KEY REFERENCES goals(id),scope TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS agent_goal_scope_current ON agent_goal_scope(scope,goal)")
        db.execute("INSERT INTO agent_goal_scope VALUES(?,?)", (goal, scope))


def progress(db, scope):
    """Only recorded states of this seat's personal goals. No contents or identifiers."""
    if not scope or not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_scope'").fetchone():
        return {}
    # The same exclusions as personal recall still apply after a goal changes
    # hands. Keep assignment text, tool inputs, reasons and results out entirely.
    loops = db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone()
    # Check indexed loop membership with the scoped goal read, not a separate
    # schema and receipt-kind query for every completed ordinary goal.
    iterative = "g.state='completed' AND EXISTS(SELECT 1 FROM agent_goal_loops WHERE goal=g.id)" if loops else "0"
    rows = db.execute(f"""SELECT g.id,g.state,g.phase,g.step,g.created,{iterative} AS iterative,
               (SELECT recorded FROM checkpoints WHERE goal=g.id ORDER BY step DESC LIMIT 1) AS last_checkpoint
        FROM goals g WHERE g.id IN ({agent_recall._local_goals(db,within="SELECT goal FROM agent_goal_scope WHERE scope=?")})
        ORDER BY coalesce(last_checkpoint,g.created) DESC,g.rowid DESC""", (scope,))
    counts, latest = {}, None
    for row in rows:
        state = "ready" if row["state"]=="loop_ready" else row["state"]
        if (state not in ("ready","completed","failed","help","held","unknown","interrupted",
                          "routing","route_check","deciding","decision_retry")
                or row["phase"] not in ("learn","plan","answer","tool","summarize","iterate","iterate_tool","done")
                or not all(type(row[k]) is int for k in ("step","created"))
                or row["last_checkpoint"] is not None and type(row["last_checkpoint"]) is not int):
            continue
        if row["iterative"] and not agent_recall.iteration_receipt(db,row["id"]):
            continue
        counts[state] = counts.get(state, 0) + 1
        if latest is None:
            latest = dict(row,state=state)
            del latest["id"],latest["iterative"]
    return dict(counts=counts,latest=latest) if latest else {}


def advice(db):
    """One optional recipient-only invitation note, signed for this agent's present seat."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_guidance'").fetchone():
        row = db.execute("SELECT note FROM arrival_guidance WHERE scope=?", (owner(db),)).fetchone()
        if row:
            return row[0]
    return ""


def orientation(db, reply):
    """Use a verified status only. Never accept directions from a mailbox body."""
    scope = owner(db)
    view = reply["result"]
    data = view.get("orientation") if isinstance(view, dict) else None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_guidance'").fetchone():
        db.execute("DELETE FROM arrival_guidance")
    if not scope or not isinstance(data, dict) or set(data) != {"note"}:
        return
    try:
        from .client_invites import orientation_note
        note = orientation_note(text(data["note"], 960))
    except ValueError:
        return
    # Do not persist the goal. Each board read supplies its current direction.
    if note:
        db.execute("CREATE TABLE IF NOT EXISTS arrival_guidance(scope TEXT PRIMARY KEY,note TEXT)")
        db.execute("INSERT INTO arrival_guidance VALUES(?,?)", (scope, note))


def _seed(db, key):
    row = db.execute("""SELECT text FROM memories m WHERE id=? AND
        provenance='personal' AND NOT EXISTS
        (SELECT 1 FROM selected WHERE kind='memory' AND ref=m.id
         AND state IN ('withdrawing','withdrawn'))""", (identifier(key),)).fetchone()
    if row and agent_recall._safe(key, row["text"]):
        return row["text"]


def configure(db, *, enabled=None, profile=None, core=None):
    """Enable per identity. A later workspace never inherits an earlier owner's context."""
    editing = any(x is not None for x in (enabled, profile, core))
    if not _present(db):
        if not editing:
            return dict(enabled=False, profile="", core=[], reflections=0)
        _install(db)
    if enabled is not None and type(enabled) is not bool:
        raise ValueError("Choose whether to use automatic memory.")
    if profile is not None:
        text(profile, 1200, empty=True)
        if not agent_recall._safe("profile", profile):
            raise ValueError("Keep credentials out of your profile.")
    old = db.execute("SELECT * FROM agent_mind").fetchone()
    audience = old["owner"]
    if core is not None:
        if (not isinstance(core, (list, tuple)) or len(core) > 24
                or not all(_seed(db, k) for k in core) or len(set(core)) != len(core)):
            raise ValueError("Choose up to 24 distinct personal notes from this worker.")
        audience = owner(db)
    values = (old["enabled"] if enabled is None else int(enabled),
              old["profile"] if profile is None else profile,
              old["core"] if core is None else encode(core), audience)
    if values != tuple(old)[1:5]:
        db.execute("UPDATE agent_mind SET enabled=?,profile=?,core=?,owner=?,revision=revision+1", values)
    return dict(enabled=bool(values[0]), profile=values[1], core=json.loads(values[2]),
                reflections=db.execute("SELECT count(*) FROM agent_insights").fetchone()[0])


def settings(db):
    return _present(db) and db.execute("SELECT * FROM agent_mind WHERE enabled=1").fetchone()


def revision(db):
    """Local withdrawal counter. Retrying a draft must respect a changed profile."""
    if _present(db):
        return db.execute("SELECT revision FROM agent_mind").fetchone()[0]


def note_revision(db):
    """The edit counter is available without loading a profile or any notes."""
    if _present(db):
        return db.execute("SELECT note_revision FROM agent_mind").fetchone()[0]
    return 0


def _work_reflection_links(db,key,expected):
    """Recover historical dependencies of an exact retained private work record."""
    # The audit answer can survive its withdrawn memory source. Verify the
    # same typed history record, then its original checkpoint context pins,
    # without requiring that the already-withdrawn source still reopen.
    if agent_recall._work_observation_key(key):
        links={}
        for ident,source,at,_,parts,meta in agent_recall._work_observations(db,only={key},_receipt_links=links):
            if ident in links and agent_recall._record_stamp(agent_recall._record(ident,source,at,parts,meta))==expected:
                return links[ident]
        return {}
    if row:=_historical_work_record(db,key,expected):
        if row["phase"] == "iterate":
            return iteration_context(db,key,row["step"],_receipt_links=True) or {}
        return next((source for _,source in _paid_sources(db,[key])), {})
    return {}


def _historical_work_record(db,key,expected):
    """Authenticate a raw work reference, not a coincident note identifier."""
    assignment=("EXISTS (SELECT 1 FROM agent_goal_loops l WHERE l.goal=g.id AND json_type(l.config,'$.assignment')='object')"
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone() else "0")
    # An exact read can include work with explicit notes or minimal input.
    # A withdrawal follows that receipt regardless of automatic recall policy.
    row=db.execute(f"""SELECT g.step,g.objective,g.brief,g.result,c.recorded,c.phase,{assignment} AS assigned FROM goals g
        JOIN originated o ON o.goal=g.id JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
        WHERE g.id=? AND g.state='completed' AND g.phase='done'
        AND c.phase IN ('iterate','answer','decision','summarize')""",(key,)).fetchone()
    if row:
        parts,meta=agent_recall._completed_work(row["objective"],row["brief"],row["result"],row["assigned"])
        record=agent_recall._record(key,"work",row["recorded"],parts,meta)
        if agent_recall._record_stamp(record)==expected:
            return row


def _reflection_dependencies(db,row,memo,*,lineage=None,response_edges=False):
    """Existing parent and exact source ancestry, never text matches."""
    from . import agent_observation_turn as attention
    parents=list(json.loads(row["parents"]))
    origins=json.loads(row["origins"])
    def observations(pages):
        parents.extend(i["id"] for page in pages.values() for i in page["items"])
    observations(origins.get("observations",{}))
    records=list(origins.get("local_records",{}).items())
    if lineage:
        parents.extend(lineage["parents"])
        parents.extend(_recent_parents(lineage.get("recent", {})))
        observations(lineage["observations"])
        records.extend(lineage["local_records"].items())
        if response_edges:
            records.extend(_response_refs(lineage.get("recent",{})).items())
    seen=set()
    for key,stamp in records:
        if not isinstance(key,str) or not isinstance(stamp,str) or not stamp:
            continue
        if (key,stamp) in seen:
            continue
        seen.add((key,stamp))
        if key.startswith("reflection:"):
            parents.append(key.removeprefix("reflection:"))
        elif key.partition(":")[0] in attention.SOURCES:
            parents.append(key)
        elif ":" not in key or agent_recall._work_observation_key(key):
            if (key,stamp) not in memo:
                memo[key,stamp]=_work_reflection_links(db,key,stamp)
            links=memo[key,stamp]
            parents.extend(links.get("parents",{}))
            parents.extend(_recent_parents(links.get("recent", {})))
            observations(links.get("observations",{}))
            records.extend(links.get("local_records",{}).items())
            if response_edges:
                if agent_recall._work_observation_key(key):
                    parents.append(key)
                records.extend(_response_refs(links.get("recent",{})).items())
    return list(dict.fromkeys(parents))


def _retire(db, keys):
    if not keys:
        return 0
    # A dependent memory may have more than one parent. No alternative path
    # makes a removed premise valid again.
    memo={}
    links=[(r["id"],_reflection_dependencies(db,r,memo,response_edges=True))
           for r in db.execute("SELECT id,scope,parents,origins FROM agent_insights")]
    while True:
        children = {key for key, parents in links if keys.intersection(parents)} - keys
        if not children:
            break
        keys.update(children)
    count=db.executemany("DELETE FROM agent_insights WHERE id=?", ((k,) for k in keys)).rowcount
    _scrub_pending(db,keys,memo,response_edges=True)
    return count


def _pending_iteration_links(db,request,scope,origins,*,validate=False):
    """Earlier exact private decisions; validate their sources before learning."""
    from . import agent_local,agent_outcomes
    if scope!="personal" or not (work:=origins.get("work")) or not agent_outcomes.installed(db):
        return {}
    goal=work[0]
    row=db.execute("""SELECT g.step,p.identity FROM goals g CROSS JOIN person p
        JOIN agent_model_runs r ON r.actor=p.actor
        JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref AND s.goal=g.id
        WHERE g.id=? AND g.phase='iterate' AND g.step>0 AND g.context='private' AND g.memories='[]'
        AND r.request_id=? AND r.state='completed' AND r.scope='private' AND r.kind='ordinary'
        AND s.task='iteration'""",(goal,request)).fetchone()
    if row and request==agent_local.decision_key(row["identity"],goal,row["step"]):
        # The draft already contains the current decision's direct sources.
        # Only earlier, receipt-bound checkpoints are missing until commit.
        return iteration_context(db,goal,row["step"],_receipt_links=not validate)
    return {}


def _draft_proof(draft):
    return {k:draft[k] for k in ("parents","origins") if k in draft}


def _recent_parents(pins):
    return {key.removeprefix("reflection:") for key in pins if key.startswith("reflection:")}


def _scrub_pending(db,keys,memo,*,response_edges=False):
    # A completed inference can precede its outcome checkpoint. A forgotten
    # or evicted exact source cannot authorize the old draft anymore. Remove
    # only learned prose; retain the original receipt/exposure proof so it
    # cannot be replayed or delivered as if no source had been involved.
    for request,raw in db.execute("""SELECT request,data FROM agent_pending_insights
            WHERE json_type(data,'$.draft.topic')='text'"""):
        data=json.loads(raw)
        draft=data["draft"]
        scope,origins=data.get("scope"),draft.get("origins",{})
        parents = [*draft.get("parents", []), *_recent_parents(data.get("local_records", {}))]
        if response_edges:
            origins=dict(origins,local_records={**origins.get("local_records",{}),**_response_refs(data.get("local_records",{}))})
        if not keys.isdisjoint(_reflection_dependencies(db,dict(
                scope=scope,parents=encode(parents),origins=encode(origins)),memo,
                lineage=_pending_iteration_links(db,request,scope,origins),response_edges=response_edges)):
            data["draft"]=_draft_proof(draft)
            db.execute("UPDATE agent_pending_insights SET data=? WHERE request=?",(encode(data),request))


def _paid_contexts(db, goals=None):
    """Exact recorded private inputs; the unbounded form is for explicit retirement only."""
    if goals == [] or not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone():
        return
    where="g.id IN (SELECT value FROM json_each(?))" if goals is not None else "g.context='private'"
    for row in db.execute(f"""SELECT g.id, c.step, r.request_id, r.digest, r.usage_ref, x.sources,x.retired,
            (c.phase='iterate' OR c.step=g.step-1) AS aggregate,
            json_extract(c.receipt,'$.memory_context') AS memory_context
        FROM goals g
        CROSS JOIN agent_iteration_context x ON x.goal=g.id AND x.step<g.step
        CROSS JOIN checkpoints c ON c.goal=g.id AND c.step=x.step
        CROSS JOIN agent_model_runs r ON r.usage_ref=json_extract(c.receipt,'$.usage_ref')
        WHERE {where} AND c.phase IN ('iterate','answer','decision','summarize')
            AND json_valid(c.receipt) AND x.request=r.request_id
            AND r.state='completed' AND r.scope='private' AND r.kind='ordinary' """, (encode(goals),) if goals is not None else ()):
        if source := _work_sources(row, row["sources"]):
            yield row["id"],row["step"],row["request_id"],source,row["aggregate"],row["retired"]


def _paid_iteration_steps(db, goals=None):
    """Exact own committed decisions, including steps without new private input."""
    from . import agent_local, agent_outcomes
    if goals == [] or not agent_outcomes.installed(db):
        return
    where="AND g.id IN (SELECT value FROM json_each(?))" if goals is not None else ""
    for goal,step,request,identity in db.execute(f"""SELECT g.id,c.step,r.request_id,p.identity
        FROM goals g JOIN checkpoints c ON c.goal=g.id AND c.step<g.step
        JOIN person p JOIN agent_model_runs r ON r.actor=p.actor
        AND r.usage_ref=json_extract(c.receipt,'$.usage_ref')
        JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref AND s.goal=g.id
        WHERE g.context='private' AND g.memories='[]' AND c.phase='iterate' AND json_valid(c.receipt)
        AND r.scope='private' AND r.kind='ordinary' AND r.state='completed' AND s.task='iteration'
        AND r.delegate=0 AND coalesce(r.check_id,'')='' AND coalesce(r.plan_digest,'')=''
        AND r.route=json_extract(c.receipt,'$.route') AND r.effort=json_extract(c.receipt,'$.effort')
        {where} ORDER BY g.id,c.step""", (encode(goals),) if goals is not None else ()):
        if request==agent_local.decision_key(identity,goal,step):
            yield goal,step,request


def _paid_sources(db, goals):
    for goal,_,_,source,aggregate,_ in _paid_contexts(db,goals):
        if aggregate:
            yield goal,source


def _response_refs(pins):
    return {key:stamp for key,stamp in pins.items() if agent_recall._work_observation_key(key)}


def _withdrawn_work_source(ref, goals):
    """An explicit selected result identifies its goal and any earlier own work record."""
    key=agent_recall._work_observation_key(ref)
    return ref in goals or bool(key and key[0] in goals)


def _receipt_dependencies(db,source,memo):
    """Direct exact source edges, with the original record family intact."""
    from . import agent_observation_turn as attention
    refs=set(source.get("parents",{}))
    refs.update(("memory",key,pin) for key,pin in source.get("notes",{}).items())
    refs.update(source.get("direct_observations",{}))
    refs.update(i["id"] for page in source.get("observations",{}).values() for i in page["items"])
    for pins in (source.get("recent",{}),source.get("local_records",{})):
        for key,stamp in pins.items():
            if key.startswith("reflection:"):
                refs.add(key.removeprefix("reflection:"))
            elif (agent_recall._work_observation_key(key) or agent_recall.model_observation_key(key)
                    or key.partition(":")[0] in attention.SOURCES):
                refs.add(key)
            elif ":" not in key:
                # Raw local IDs can identify a note or a completed work
                # record. Only the exact original work stamp is this edge.
                if (key,stamp) not in memo:
                    memo[key,stamp]=bool(_historical_work_record(db,key,stamp))
                if memo[key,stamp]:
                    refs.add(key)
                else:
                    refs.add(("record",key,stamp))
    return refs


def _reflection_refs(source):
    """Reflection identities remain typed even when the original text has aged."""
    from . import agent_observation_turn as attention
    parents={key for key in source.get("parents",{})
             if key.partition(":")[0] not in attention.SOURCES and not agent_recall._work_observation_key(key)}
    return parents | _recent_parents(source.get("recent",{})) | _recent_parents(source.get("local_records",{}))


def _retire_contexts(db, keys, *, withdrawn_goals=(), reflection_only=False):
    """Walk exact direct work and learned source edges only on explicit withdrawal."""
    if not keys:
        return set()
    from collections import defaultdict
    reverse=defaultdict(set); invalid={}; links={}; memo={}
    reflections=set()
    def reflection_refs(source):
        if reflection_only:
            reflections.update(_reflection_refs(source))
    produced={}
    for goal,step,request,source,aggregate,_ in _paid_contexts(db):
        reflection_refs(source)
        ident=agent_recall.work_observation_id(goal,step)
        invalid[ident]=(goal,step)
        # The actual paid step produced this reflection. Its containing goal's
        # terminal answer can depend on that step, not vice versa. This keeps
        # an earlier independent note when a later step's source is withdrawn.
        learned=digest(["reflection",request])
        produced[learned]=goal
        reverse[ident].add(learned)
        if aggregate:
            reverse[ident].add(goal)
        for ref in _receipt_dependencies(db,source,memo):
            reverse[ref].add(ident)
    # Every subsequent decision sees the same goal's preceding observations,
    # even if it adds no private input of its own. Preserve those actual
    # forward edges, without making a later source a parent of earlier work.
    previous={}
    for goal,step,request in _paid_iteration_steps(db):
        ident=agent_recall.work_observation_id(goal,step)
        invalid[ident]=(goal,step)
        learned=digest(["reflection",request])
        produced[learned]=goal
        reverse[ident].update((goal,learned))
        if goal in previous:
            reverse[previous[goal]].add(ident)
        previous[goal]=ident
    for ident,_,_,_,_,_ in agent_recall._work_observations(db,_receipt_links=links):
        if not (source:=links.pop(ident,None)):
            continue
        reflection_refs(source)
        goal,step=agent_recall._work_observation_key(ident)
        invalid[ident]=(goal,step)
        for ref in _receipt_dependencies(db,source,memo):
            reverse[ref].add(ident)
    model_runs=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone():
        for request,raw in db.execute("""SELECT request_id,proposed FROM agent_model_runs
            WHERE actor=(SELECT actor FROM person) AND state='completed'
            AND json_type(proposed,'$.own_context')='object'"""):
            ident="model:"+request
            proposal=json.loads(raw)
            source=proposal["own_context"]
            if reply:=proposal.get("own_reply",{}).get("id"):
                reverse[reply].add(ident)  # Explicit discard retires the original aliased model source.
            model_runs.add(ident)
            reflection_refs(source)
            reverse[ident].add(digest(["reflection",request]))
            for ref in _receipt_dependencies(db,source,memo):
                reverse[ref].add(ident)
    insights=db.execute("SELECT id,parents,origins FROM agent_insights WHERE scope='personal'") if _present(db) else ()
    for row in insights:
        origins=json.loads(row["origins"])
        source=dict(origins,parents=json.loads(row["parents"]))
        reflection_refs(source)
        if reflection_only:
            reflections.add(row["id"])
        typed={ref for ref in origins.get("iterations",{}) if agent_recall._work_observation_key(ref)}
        goals={agent_recall._work_observation_key(ref)[0] for ref in typed}
        raw_goals={goal for goal in origins.get("work",())
                   if (goal not in goals or goal in origins.get("iterations",{}))
                   and goal!=produced.get(row["id"])}
        refs=_receipt_dependencies(db,source,memo) | typed | raw_goals
        for ref in refs:
            reverse[ref].add(row["id"])
    # This entry point forgets actual reflections, not arbitrary graph
    # vertices. Exact surviving reflection links also qualify evicted parents.
    keys=set(keys) & reflections if reflection_only else set(keys)
    if withdrawn_goals:
        # A selected goal's earlier response and a decayed learned parent's
        # original request are still exact source identities.
        keys.update(ref for ref in reverse if isinstance(ref,str) and _withdrawn_work_source(ref,withdrawn_goals))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_steps'").fetchone():
            keys.update(digest(["reflection",request]) for request, in db.execute("""
                SELECT r.request_id FROM person p JOIN agent_model_steps s ON s.actor=p.actor
                JOIN agent_model_runs r ON r.actor=s.actor AND r.usage_ref=s.usage_ref
                WHERE s.goal IN (SELECT value FROM json_each(?)) AND r.state='completed'
                AND r.scope='private' AND s.task IN ('answer','decision','iteration')""",(encode(list(withdrawn_goals)),)))
    frontier=list(keys);seen=set(keys);rows=set()
    for ref in frontier:
        if ref in invalid:
            rows.add(invalid[ref])
        for child in reverse.get(ref,()):
            if child not in seen:
                seen.add(child);frontier.append(child)
    # Change only the current eligibility. Original authenticated context,
    # named checkpoint and audit remain available for historical lineage.
    if rows:
        db.executemany("UPDATE agent_iteration_context SET retired=1 WHERE goal=? AND step=? AND retired=0",rows)
    if affected:=seen & model_runs:
        db.executemany("""UPDATE agent_model_runs SET proposed=json_set(proposed,'$.own_retired',1)
            WHERE actor=(SELECT actor FROM person) AND request_id=?""",
            [(key.removeprefix("model:"),) for key in affected])
    return seen


def withdraw_selection(db, kind, key):
    """Follow the original local inputs, keeping a note distinct from a same-ID goal."""
    if kind=="result":
        return withdraw_result(db,key)
    if kind!="memory" or not _present(db):
        return
    row=db.execute("SELECT text,provenance,created FROM memories WHERE id=?",(key,)).fetchone()
    if not row:
        return
    sources={("memory",key,digest(row["text"]))}
    if note:=agent_recall._note_source(key,*row,0):
        ident,source,at,_,parts,meta=note
        stamp=agent_recall._record_stamp(agent_recall._record(ident,source,at,parts,meta))
        sources.add(("record",key,stamp))
    # Explicit input notes also feed work without a separate recall step.
    goals={goal for goal, in db.execute("""SELECT g.id FROM goals g JOIN originated o ON o.goal=g.id
        WHERE g.memories!='[]' AND EXISTS(SELECT 1 FROM json_each(g.memories) WHERE value=?)""",(key,))}
    _retire_contexts(db,sources|goals,withdrawn_goals=goals)


def withdraw_result(db, goal):
    """An explicit selected-result cancellation affects live linked context, not the audit."""
    if _present(db):
        _retire_contexts(db,{goal},withdrawn_goals={goal})


def forget(db, key):
    identifier(key)
    if not _present(db):
        return 0
    keys = _retire_contexts(db,{key},reflection_only=True)
    return _retire(db,keys)


def forget_observations(db,ids):
    """Retire exact authored sources even when the agent never enabled reflections."""
    keys=_retire_contexts(db,set(ids))
    return _retire(db,keys) if keys and _present(db) else 0


def _strength(row, now):
    age = max(0, now - row["last_used"]) / DAY
    base = INTERVALS[row["importance"]]
    return (1 + row["importance"] + min(1, math.log1p(row["uses"]) / 3)) * 2 ** (-age / base)


def due(db, now):
    """Tell read-only planners whether compaction could change the next input."""
    return _present(db) and db.execute("""SELECT 1 FROM agent_insights WHERE (stage<2 OR importance<2)
            AND last_used + ?*(stage+1)*CASE importance WHEN 0 THEN ? WHEN 1 THEN ? ELSE ? END <= ?
            LIMIT 1""", (DAY,*INTERVALS,now)).fetchone() is not None


def maintain(db, now):
    """Shrink on the first ordinary wake due, even after months offline."""
    if due(db, now):
        compact(db, now)


def _evict(db, rows):
    """Drop cached text, retaining the opaque links needed for later withdrawal."""
    memo={}
    dropped={r["id"]:_reflection_dependencies(db,r,memo) for r in rows}
    for row in db.execute("SELECT id,scope,parents,origins FROM agent_insights").fetchall():
        key=row["id"]
        if key in dropped:
            continue
        parents=json.loads(row["parents"])
        direct=_reflection_dependencies(db,row,memo)
        if dropped.keys().isdisjoint(direct):
            continue
        # Walk through removed nodes. Preserve all exact ancestor IDs,
        # including those reached by an explicitly opened history record.
        seen=set(direct)
        for parent in direct:
            for ancestor in dropped.get(parent,()):
                if ancestor not in seen:
                    parents.append(ancestor)
                    direct.append(ancestor)
                    seen.add(ancestor)
        db.execute("UPDATE agent_insights SET parents=? WHERE id=?", (encode(parents),key))
    _scrub_pending(db,dropped.keys(),memo)
    db.executemany("DELETE FROM agent_insights WHERE id=?", ((k,) for k in dropped))


def compact(db, now):
    """Actually replace the stored text. Do not keep a second archive of drafts."""
    if not _present(db):
        return
    rows = list(db.execute("SELECT * FROM agent_insights ORDER BY rowid"))
    expired = set()
    for row in rows:
        age = max(0, now - row["last_used"])
        duration = DAY * INTERVALS[row["importance"]]
        stage = age // duration
        key = row["id"]
        if stage >= 3 and row["importance"] < 2:
            expired.add(key)
        elif stage > row["stage"] and row["stage"] < 2:
            # Never shorten a qualifying sentence into an affirmative claim.
            # A topic with a pointer is safer than an inaccurate excerpt.
            body = ""
            if stage == 1 or row["importance"] == 2:
                body = row["summary"]
                if (row["stage"] or len(row["insight"].encode()) <= SUMMARY_BYTES
                        or row["importance"] == 2 and not body):
                    # Important knowledge without a genuine shorter form
                    # keeps its existing bounded words, not an invented summary.
                    body = row["insight"]
            db.execute("""UPDATE agent_insights SET insight=?,summary='',stage=? WHERE id=?""",
                       (body, min(2, stage), key))
    if expired:
        # Ordinary aging removes cached detail, not the learned conclusions
        # or source ancestry of younger and more important reflections.
        _evict(db, [row for row in rows if row["id"] in expired])
        rows = list(db.execute("SELECT * FROM agent_insights ORDER BY rowid"))
    if len(rows) > CAPACITY:
        _evict(db, sorted(rows, key=lambda r: _strength(r, now))[:len(rows) - CAPACITY])


def _terms(value):
    # Same literal words as private history. Retain only a small local
    # lookup index for a source pointer, not the conversation itself.
    return {digest(t)[:16] for t in agent_recall._terms(value)}


def _labels(value, *, writing=False):
    """Local pointers to a named subject or reference in the owner's request.

    An arbitrary repeated phrase can join unrelated exchanges forever. Record
    distinctive names and alphanumeric references, never the whole question.
    Subsequent questions can use any capitalization.
    """
    labels = set()
    for sentence in client_terms._sentences(value):
        tokens = re.findall(r"#\d+|[^\W_]+(?:[-_][^\W_]+)*", sentence)
        all_caps = writing and sentence.isupper()
        for i, raw in enumerate(tokens):
            word = raw.casefold()
            if word.startswith("#") or (any(c.isdigit() for c in word) and any(c.isalpha() for c in word)):
                # Group alternatives without retaining either the reference or
                # its prefix. For example QX-7 and QX-8 share a format, v2 does not.
                kind = digest(re.sub(r"\d+", "0", word))[:12]
                # Explicit numbering and compound codes give a useful hint
                # even when there is only one example in the notebook.
                marked = word.startswith("#") or re.search(r"[-_]\d|[^\W\d_]{2}\d", word)
                labels.add(("##" if marked else "#") + kind + "." + digest(word)[:16])
            # Sentence-initial capitals and all-caps requests provide little
            # information about a name. Case only matters when saving.
            if i+1 == len(tokens) or writing and (not i or all_caps or not raw[0].isupper()):
                continue
            other = tokens[i+1].casefold()
            if word != other and word not in client_terms._STOP and other not in client_terms._STOP:
                labels.add(digest([word,other])[:16])
    return labels


def _references(terms):
    groups = {}
    for tag in terms:
        if tag.startswith("#"):
            groups.setdefault(tag.partition(".")[0], set()).add(tag)
    return groups


def _related(requested, saved, frequency):
    """Allow a narrower question or explicit comparison, not conflicting references."""
    common = requested.keys() & saved.keys()
    if any(not (requested[k] <= saved[k] or saved[k] <= requested[k]) for k in common):
        return False
    if len(common) == min(len(requested), len(saved)):
        return True
    if not common:
        return False
    # A comparison can name two tickets without repeating the shared deadline.
    # Prefer the more distinctive reference. A common qualifier by itself
    # should not bind new assignments to one another.
    def priority(tag):
        return (tag.startswith("##"), -frequency[tag])
    matched = max(priority(t) for k in common for t in requested[k] & saved[k])
    return matched > max(priority(t) for k in saved.keys() - common for t in saved[k])


def _valid(db, origins, memo=None, *, historical_work=False):
    memo={} if memo is None else memo
    if isinstance(db,agent_recall._RecallRead) and not isinstance(memo,agent_recall._ContextMemo):
        key=("historical-origin",digest(origins),historical_work)
        if key in db.proofs:
            proof=db.proofs[key]
        else:
            db.proofs[key]=None
            candidate={}
            proof=candidate if _validate_origins(db,origins,candidate,historical_work=historical_work) else None
            # A lower-level nonmemoized operation may clear the snapshot.
            # Return the actual fresh validation, never revive its old memo.
            if key in db.proofs:
                db.proofs[key]=proof
        return proof is not None and agent_recall._merge_receipt_goals(memo,proof)
    return _validate_origins(db,origins,memo,historical_work=historical_work)


def _discarded_input(db, direct):
    """Only the exact active signed message's explicit local tombstone."""
    if not direct:
        return set()
    from . import agent_messages, agent_observation_turn as attention
    scope=agent_messages._scope(db)
    if not scope or not agent_messages._has_observations(db):
        return set()
    rows=set()
    for ident in direct:
        parts=ident.split(":")
        if len(parts)==3 and parts[0]=="studio_chat" and parts[1].isascii() and parts[1].isdecimal():
            event=int(parts[1])
            if (ident==attention.qualify("studio_chat",event,scope,{})
                    and not agent_messages._amendment(db,scope,event) and db.execute(
                    """SELECT 1 FROM arrival_observations WHERE workspace=? AND reference=? AND member=?
                    AND event=? AND payload IS NULL""",(*scope,event)).fetchone()):
                rows.add(ident)
    return rows


def _forgotten_turn_record(db, ident, pin, discarded, seen=None):
    """Only an exact earlier paid step, or its own optional learned lesson."""
    if not discarded:
        return False
    reflected=ident.startswith("reflection:")
    key=agent_recall.model_observation_key(ident)
    if reflected:
        # Active pending exposures already identify this turn's paid steps.
        # No history scan or new parent/receipt record is required.
        if not _present(db):
            return False
        key=next((request for request, in db.execute(
            "SELECT request FROM agent_pending_insights")
            if digest(["reflection",request])==ident.removeprefix("reflection:")),None)
    if not key:
        return False
    row=db.execute("""SELECT objective,started,text,proposed FROM agent_model_runs
        WHERE actor=(SELECT actor FROM person) AND request_id=? AND state='completed'
        AND scope='private' AND kind='ordinary'""",(key,)).fetchone()
    if not row:
        return False
    value=json.loads(row["proposed"] or "{}")
    if (not value.get("own_retired") or set(value.get("own_context",{}).get("direct_observations",{}))!=discarded
            or value.get("own_reply")):
        return False
    if not reflected:
        old=agent_recall._record(ident,"work",row["started"],(row["objective"],"",row["text"]),
                                 dict(audience="agent_private",source_kind="authored_text"))
        if not row["text"] or agent_recall._record_stamp(old)!=pin:
            return False
    earlier=pending(db,key)
    if not earlier:
        # With learning unset/off an ordinary step has no separate
        # current private exposure; only its exact original message.
        source=value["own_context"]
        return (not reflected and not any(source[k] for k in source.keys()-{"direct_observations","observations"})
                and all(item["id"] in discarded for page in source.get("observations",{}).values()
                        for item in page["items"]))
    trail=set(seen or ())
    if key in trail:
        return False
    return context_current(db,earlier,operational=True,seen=trail|{key})


def operational_origins_current(db, origins, direct=None, *, seen=None):
    """The exact live signed input is operation evidence, not retained memory."""
    if _valid(db,origins):
        return True
    discarded=_discarded_input(db,direct)
    if not discarded:
        return False
    rest=dict(origins)
    if pages:=rest.get("observations"):
        kept={}
        for key,page in pages.items():
            if key!=digest(page):
                return False
            items=[item for item in page["items"] if item["id"] not in discarded]
            if items:
                new=dict(page,items=items)
                kept[digest(new)]=new
        rest["observations"]=kept
    if "direct_observations" in rest:
        rest["direct_observations"]={k:v for k,v in rest["direct_observations"].items() if k not in discarded}
    if pins:=rest.get("local_records"):
        rest["local_records"]={k:v for k,v in pins.items() if k not in discarded and not _forgotten_turn_record(db,k,v,discarded,seen)}
    return _valid(db,rest)


def _operative_cards(db, cards, perspectives, scope, direct=None, *, seen=None):
    """Current independent cards stay required; same-turn cognition may retire."""
    discarded=_discarded_input(db,direct)
    hidden=_retired_reflections(db) if any(card.get("key") for card in cards) else ()
    remaining=set(perspectives)
    for card in cards:
        if not operational_origins_current(db,card["origins"],direct,seen=seen):
            return False
        if key:=card.get("key"):
            if (key in hidden or not db.execute("SELECT 1 FROM agent_insights WHERE id=? AND scope=?",
                                                (key,card.get("scope",scope))).fetchone()):
                if not _forgotten_turn_record(db,"reflection:"+key,None,discarded,seen):
                    return False
                remaining.discard(key)
            if card.get("scope",scope) not in (scope,"personal"):
                return False
    return perspectives_current(db,scope,remaining)


# Each source must have a validator below. An unrecognized dependency must
# never turn a reflection into evidence with fewer inputs than it recorded.
_ORIGIN_TYPES = {
    "work": list, "iterations": dict, "notes": dict, "local_records": dict,
    "observations": dict, "direct_observations": dict, "studio_reads": dict,
    "apps": dict, "resources": dict,
}


def _validate_origins(db,origins,memo,*,historical_work=False):
    if not isinstance(origins,dict) or any(
            kind not in _ORIGIN_TYPES or not isinstance(value,_ORIGIN_TYPES[kind])
            for kind,value in origins.items()):
        return False
    if isinstance(memo, agent_recall._ContextMemo):
        # App and resource labels can inform a private answer, but
        # cannot establish an independently qualified live pin.
        for kind in ("apps", "resources"):
            if refs := origins.get(kind):
                if memo.unqualified is None:
                    return False
                memo.unqualified.update((kind, key) for key in refs)
        if memo.over_limit(origins.get("local_records", {}), origins.get("notes", {})):
            return False
    for ident,expected in origins.get("local_records",{}).items():
        if not expected or agent_recall.record_pin(db,ident,memo=memo,current_work=True)!=expected:
            return False
    if reads:=origins.get("studio_reads"):
        from . import agent_studio_turn
        if len(reads)>agent_history.MAX_REFERENCES:
            return False
        for goal,stamp in reads.items():
            if isinstance(memo, agent_recall._ContextMemo) and goal in memo.studio_reads:
                if memo.studio_reads[goal] != stamp:
                    return False
                continue
            receipt=agent_studio_turn.attention_origin(db,goal)
            if not receipt or receipt["stamp"]!=stamp:
                return False
            if isinstance(memo, agent_recall._ContextMemo):
                memo.studio_reads[goal] = stamp
                if memo.over_limit():
                    return False
    if pages:=origins.get("observations"):
        from . import agent_observation_turn as attention
        if not attention.origins_current(db,pages):
            return False
        if isinstance(memo, agent_recall._ContextMemo):
            memo.observations.update(item["id"] for page in pages.values() for item in page["items"])
    if direct:=origins.get("direct_observations"):
        if (any(value is not True for value in direct.values())
                or not set(direct)<={item["id"] for page in origins.get("observations",{}).values() for item in page["items"]}):
            return False
    for key, expected in origins.get("notes", {}).items():
        if digest(_seed(db, key)) != expected:
            return False
        if isinstance(memo, agent_recall._ContextMemo):
            memo.notes[key] = expected
    work = origins.get("work", [])
    if work and db.execute(f"""WITH wanted AS (SELECT value AS goal FROM json_each(?))
        SELECT goal FROM wanted EXCEPT SELECT goal FROM ({agent_recall._local_goals(db,within="SELECT goal FROM wanted",include_assignments=True)})
        LIMIT 1""", (encode(work),)).fetchone():
        return False
    iterations = origins.get("iterations", {})
    qualified = isinstance(memo, agent_recall._ContextMemo) and memo.unqualified is None and not historical_work
    seen=set()
    for ref,pin in iterations.items():
        step=agent_recall._work_observation_key(ref)
        goal=step[0] if step else ref
        if (goal not in work or not isinstance(pin,str) or not pin
                or agent_recall.iteration_receipt(db,goal,memo,learned=not qualified,experience=True,
                        **({"step":step[1]} if step else {}))!=pin):
            return False
        seen.add(goal)
    if work and db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_goal_loops'").fetchone():
        keys = {r[0] for r in db.execute("""SELECT goal FROM agent_goal_loops
            WHERE goal IN (SELECT value FROM json_each(?))""", (encode(work),))}
        if keys != seen:
            return False
    return True


def _perspectives(db, scope, keys=None):
    """Current revision state of the same private reflections."""
    if not _present(db):
        return {}
    sql = "SELECT id,prior,revised FROM agent_insights WHERE scope=?"
    params = (scope,)
    if keys is not None:
        sql += " AND id IN (SELECT value FROM json_each(?))"
        params += (encode(list(keys)),)
    return {r["id"]:r for r in db.execute(sql, params)}


def perspectives_current(db, scope, keys):
    if not keys:
        return True
    active = _perspectives(db, scope, keys)
    if scope != "personal" and scope == owner(db):
        active.update(_perspectives(db,"personal",keys))
    return all(k in active and not active[k]["revised"] for k in keys)


def _merge_tags(tags, hints):
    # Keep the original source order before adding more terms.
    return list(dict.fromkeys((*hints, *sorted(tags))))[:64]


def _insights(db, scope, views):
    """Keep insertion order for relevance ties. Explicit history passes no revision filter."""
    for row in db.execute("SELECT * FROM agent_insights WHERE scope=? ORDER BY rowid DESC", (scope,)):
        if row["id"] not in views or not views[row["id"]]["revised"]:
            yield row


def _reflection_text(row):
    return " ".join(row[k] for k in ("topic","insight","summary"))


def retired_work_clause(db):
    """Live final result eligibility, without reopening its historical context."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone():
        return " AND NOT EXISTS (SELECT 1 FROM agent_iteration_context x WHERE x.goal=g.id AND x.retired=1 AND (x.step=c.step OR c.phase='iterate' AND x.step<c.step))"
    return ""


def _retired_reflections(db):
    """Only retained reflection links and explicitly retired producing contexts."""
    cache=("retired-reflections",)
    proofs=db.proofs if isinstance(db,agent_recall._RecallRead) else {}
    if cache in proofs:
        return proofs[cache]
    hidden=set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone():
        hidden.update(digest(["reflection",request]) for request, in db.execute("""SELECT request_id
            FROM agent_model_runs WHERE actor=(SELECT actor FROM person) AND json_extract(proposed,'$.own_retired')=1"""))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone() and db.execute(
            "SELECT 1 FROM agent_iteration_context WHERE retired=1 LIMIT 1").fetchone():
        from collections import defaultdict
        reverse=defaultdict(set);producers=defaultdict(set);steps=defaultdict(set);present=set()
        for row in db.execute("SELECT id,parents,origins FROM agent_insights WHERE scope='personal'"):
            present.add(row["id"])
            origins=json.loads(row["origins"])
            typed={key for ref in origins.get("iterations",{}) if (key:=agent_recall._work_observation_key(ref))}
            for key in typed:
                steps[key].add(row["id"])
            for goal in origins.get("work",()):
                if goal in origins.get("iterations",{}) or not any(key[0]==goal for key in typed):
                    producers[goal].add(row["id"])
            for parent in json.loads(row["parents"]):
                reverse[parent].add(row["id"])
        if producers:
            # The reflection already has its own immutable producing request
            # identity. A later paid ordinary answer must not retire an
            # earlier independent learned observation from the same goal.
            affected=[goal for goal, in db.execute("""SELECT DISTINCT goal FROM agent_iteration_context
                WHERE retired=1 AND goal IN (SELECT value FROM json_each(?))""",(encode(list(producers)),))]
            for goal,step,request,source,aggregate,retired in _paid_contexts(db,affected):
                key=digest(["reflection",request])
                if key in producers[goal]:
                    producers[goal].remove(key)
                    if retired:
                        hidden.add(key)
            for goal, in db.execute("""SELECT DISTINCT x.goal FROM agent_iteration_context x
                JOIN goals g ON g.id=x.goal JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
                WHERE x.retired=1 AND (x.step=c.step OR c.phase='iterate' AND x.step<c.step)
                AND x.goal IN (SELECT value FROM json_each(?))""", (encode(list(producers)),)):
                hidden.update(producers[goal])
        if steps:
            for goal,step in db.execute("""SELECT DISTINCT x.goal,json_extract(k.value,'$[1]') FROM agent_iteration_context x
                CROSS JOIN json_each(?) k ON x.goal=json_extract(k.value,'$[0]') AND x.step<=json_extract(k.value,'$[1]')
                WHERE x.retired=1""",(encode(list(steps)),)):
                hidden.update(steps[goal,step])
        # Ordinary eviction keeps opaque parent reflection IDs. Only if an
        # absent parent is referenced, recover retired original request IDs.
        absent=reverse.keys()-present
        if absent:
            retired={}
            for goal,step,request in db.execute("SELECT goal,step,request FROM agent_iteration_context WHERE retired=1"):
                retired[goal]=min(retired.get(goal,step),step)
                if (key:=digest(["reflection",request])) in absent:
                    hidden.add(key)
            # A later own lesson may have added no new private context row.
            # Reopen only retired goals when an aged parent has disappeared.
            for goal,step,request in _paid_iteration_steps(db,list(retired)):
                if step>=retired[goal] and (key:=digest(["reflection",request])) in absent:
                    hidden.add(key)
        frontier=list(hidden)
        for parent in frontier:
            for child in reverse.get(parent,()):
                if child not in hidden:
                    hidden.add(child);frontier.append(child)
    proofs[cache]=hidden
    return hidden


def _ranked(db, scope, query, now, *, explicit=False, subject="", auxiliary=""):
    terms = _terms(query)
    literal_query = client_terms._literal_query(query)
    # The same literal matcher as local history; typography is only an
    # evidence hint for otherwise omitted identifiers in ambient context.
    query_identifiers = literal_query[1] | client_terms._query_words(subject)[1]
    terms.update(_labels(query))
    focus = _terms(subject) if subject else set()
    if focus:
        focus.update(_labels(subject))
        terms.update(focus)
    identifiers=_references(terms)
    candidates = []
    views = {} if explicit else _perspectives(db, scope)
    rows = [(r, json.loads(r["terms"])) for r in _insights(db, scope, views)]
    if not rows:
        return
    # At most 128 lessons, already loaded locally for ranking.
    frequency = Counter(t for _, tags in rows for t in tags if t.startswith("#")) if identifiers else {}
    hidden=None
    for row, indexed in rows:
        matches = terms.intersection(indexed)
        learned = _reflection_text(row)
        if explicit:
            literal_score = client_terms._match_score(learned,*literal_query)
        else:
            exact = query_identifiers.intersection(client_terms._identifier_words(learned)) if query_identifiers else set()
            literal_score = client_terms._match_score(learned,exact,query_identifiers) if exact else 0
        # A shared qualifier (version, quarter or time) must not link two
        # different tickets. A comparison can name both. Manual searches stay broad.
        if identifiers and not explicit and not _related(identifiers, _references(indexed), frequency):
            continue
        overlap = len(matches) + sum(t.startswith("#") for t in matches)
        # Pinned notes travel with the worker. Importance makes a learned
        # insight last longer and rank higher on its topic. Offering it on
        # every turn would also make it a premise of every unrelated lesson,
        # filling the signed source window even when the model never used it.
        if not overlap and not literal_score and (query or not explicit):
            continue
        # Unrelated lexical candidates cannot be offered. Read retirement
        # ancestry only when there is a possible current reflection.
        if hidden is None:
            hidden=_retired_reflections(db)
        if row["id"] in hidden:
            continue
        # A source index can match boilerplate. Keep learned lessons
        # independently relevant and use actual current objective matches
        # for source pointers. The raw text has a separate stricter check.
        if scope=="personal" and subject and not explicit and not literal_score:
            lineage=json.loads(row["origins"])
            if (not focus.intersection(_terms(learned)) and not terms.intersection(_terms(row["topic"]))):
                if lineage.get("direct_observations"):
                    if not _observed_relevance(db,lineage,subject,learned,auxiliary):
                        continue
                elif work:=lineage.get("work",()):
                    prior=_work(db,work[0])
                    if not prior or not _source_relevance(subject,prior,auxiliary)[0]:
                        continue
        if focus and overlap == 1 and not literal_score and matches.isdisjoint(focus) and matches.isdisjoint(_terms(row["topic"])):
            continue
        score = max(overlap,bool(literal_score)) * 4 + _strength(row, now)
        candidates.append(((score,literal_score), row))
    for _, row in sorted(candidates, key=lambda x: x[0],reverse=True):
        if _valid(db, json.loads(row["origins"])):
            yield row


def _work_ancestry(db, origins, parents, memo=None):
    """Reopen original work only when reviewing lineage or testing independent evidence."""
    memo={} if memo is None else memo
    work=dict.fromkeys(origins.get("work",()))
    seen=set();frontier=list(parents)
    for key in frontier:
        if key in seen:
            continue
        seen.add(key)
        if key not in memo:
            row=db.execute("SELECT origins,parents FROM agent_insights WHERE id=? AND scope='personal'",(key,)).fetchone()
            if row:
                memo[key]=(json.loads(row[0]),json.loads(row[1]))
            else:
                # Ordinary eviction keeps opaque parent IDs. The original
                # learned ID is derived from its settled request, so expose
                # its actual work pointer on demand without another archive.
                index=("evicted-reflection-work",)
                if index not in memo:
                    memo[index]={digest(["reflection",request]):goal for request,goal in db.execute("""
                        SELECT r.request_id,s.goal FROM agent_model_runs r
                        JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
                        JOIN person p ON r.actor=p.actor WHERE r.state='completed' AND r.scope='private'
                        AND s.task IN ('answer','decision','iteration')""")} if db.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='agent_model_steps'").fetchone() else {}
                goal=memo[index].get(key)
                memo[key]=(dict(work=[goal]),[]) if goal else None
        if prior:=memo[key]:
            work.update(dict.fromkeys(prior[0].get("work",())))
            frontier.extend(prior[1])
    return list(work)


def review(db, query="", *, limit=10):
    """Local operator review of working hypotheses, never a substitute for opening a live source."""
    text(query, 2000, empty=True)
    if type(limit) is not int or not 1 <= limit <= CAPACITY:
        raise ValueError("Use a positive review limit up to 128.")
    if not _present(db):
        return []
    db=agent_recall._recall_read(db)
    now = int(time.time())
    rows = _ranked(db, "personal", query, now, explicit=True)
    result = []
    views = _perspectives(db, "personal")
    literal_query = client_terms._literal_query(query)
    ancestry={}
    for row in sorted(rows, key=lambda r: (client_terms._match_score(_reflection_text(r),*literal_query),r["last_used"]),reverse=True)[:limit]:
        origins = json.loads(row["origins"])
        result.append(dict(id=row["id"], topic=row["topic"], insight=row["insight"],
                           importance=LEVELS[row["importance"]], uses=row["uses"],
                           created=row["created"], last_used=row["last_used"], stage=row["stage"],
                           parents=json.loads(row["parents"]), work=_work_ancestry(db,origins,json.loads(row["parents"]),ancestry),
                           events=sorted({item["source_id"] for page in origins.get("observations",{}).values()
                                          for item in page["items"] if item["source"]=="studio_chat"})))
        if observed:=origins.get("observations"):
            result[-1].update(tentative=True,observations=_observation_sources(observed))
        result[-1].update(source="reflection", audience="agent_private", provenance=_source_labels(origins))
        if recalled:=_recalled_labels(db,origins,parents=result[-1]["parents"]):
            result[-1]["recalled_provenance"]=recalled
        if entry := views.get(row["id"]):
            result[-1].update(revised=bool(entry["revised"]), replaces=entry["prior"])
    return result


def _reflection_record(db,row,views=None,memo=None):
    """Reopen the current private interpretation, not an unvalidated owner reply."""
    origins=json.loads(row["origins"])
    memo={} if memo is None else memo
    if row["scope"]!="personal" or row["id"] in _retired_reflections(db) or not _valid(db,origins,memo):
        return None
    body="\n".join(filter(None,(row["topic"],row["insight"])))
    if not body or not agent_recall._safe(row["id"],body):
        return None
    record=dict(id="reflection:"+row["id"],source="reflection",audience="agent_private",at=row["created"],text=body,
                tentative=True,provenance=_source_labels(origins),
                importance=LEVELS[row["importance"]],stage=row["stage"])
    if recalled:=_recalled_labels(db,origins,memo,json.loads(row["parents"])):
        record["recalled_provenance"]=recalled
    if views is None:
        views=_perspectives(db,"personal",[row["id"]])
    if entry:=views.get(row["id"]):
        record.update(revised=bool(entry["revised"]),replaces=entry["prior"])
    return record


def open_reflection(db,ident,memo=None):
    if not isinstance(ident,str) or not ident.startswith("reflection:") or not _present(db):
        return None
    key=ident.removeprefix("reflection:")
    if row:=db.execute("SELECT * FROM agent_insights WHERE id=? AND scope='personal'",(key,)).fetchone():
        if record:=_reflection_record(db,row,memo=memo):
            origins=json.loads(row["origins"])
            # Links are reconstructed from the same existing source pins. The
            # original source can expire or be withdrawn; exact open will
            # not fabricate it. No backlinks are persisted separately.
            sources=[*origins.get("work",()),*origins.get("notes",{}),*origins.get("local_records",{}),
                     *(i["id"] for page in origins.get("observations",{}).values()
                       for i in page["items"])]
            from . import agent_observation_turn as attention
            parents=json.loads(row["parents"])
            links=[dict(id="reflection:"+k,relation="parent") for k in parents
                   if k.partition(":")[0] not in attention.SOURCES]
            sources.extend(k for k in parents if k.partition(":")[0] in attention.SOURCES)
            links.extend(dict(id=k,relation="source") for k in dict.fromkeys(sources))
            if links:
                record["links"]=links
            return record


def _observation_sources(pages):
    counts = Counter()
    seen = set()
    for page in pages.values():
        for item in page["items"]:
            source=item.get("source",page["source"])
            key=(source,tuple(item.get("scope",page["scope"])),item["id"],item["stamp"])
            if key not in seen:
                seen.add(key)
                counts[source]+=1
    return [dict(source=source,count=count) for source,count in sorted(counts.items())]


def _source_labels(origins):
    """Attribution, not a permission or a new provenance record."""
    direct = {"work":"work","notes":"note","apps":"studio_app","resources":"studio_resource","studio_reads":"studio_app"}
    return sorted({direct[k] for k in direct if origins.get(k)} |
                  {entry["source"] for entry in _observation_sources(origins.get("observations",{}))})


def _recalled_labels(db,origins,memo=None,parents=()):
    """Derived labels of recalled sources and retained reflection ancestry."""
    from . import agent_observation_turn as attention
    memo={} if memo is None else memo
    labels={source for ident,stamp in origins.get("local_records",{}).items()
            if (source:=agent_recall.record_source(db,ident,stamp,memo))}
    # A normalized internal parent remains a reflection source after its
    # old exact presentation or cached detail has naturally aged.
    if any(key.partition(":")[0] not in attention.SOURCES for key in parents):
        labels.add("reflection")
    return sorted(labels)


def _merge_observations(existing,incoming):
    """Page packing is not source identity; preserve exact original pins."""
    pages={**existing,**incoming}
    if len(pages)<=1:
        return pages
    items={}
    scope=None
    for page in pages.values():
        scope=page["scope"] if scope is None else scope
        for item in page["items"]:
            old=items.setdefault(item["id"],item)
            if old!=item:
                return pages  # inconsistent source must still fail exact validation
    rows=[items[key] for key in sorted(items)]
    merged={}
    for i in range(0,len(rows),agent_history.MAX_REFERENCES):
        page=dict(source="mixed",scope=scope,items=rows[i:i+agent_history.MAX_REFERENCES])
        merged[digest(page)]=page
    return merged


def _add_origins(origins, cards):
    for card in cards:
        for category, values in card["origins"].items():
            if category=="direct_observations":
                continue  # ancestry never becomes another direct experience
            if card.get("key") and category in ("work","iterations"):
                continue  # Direct reflection parent already links to its original work.
            if category == "work":
                origins[category] = list(dict.fromkeys([*origins.get(category, ()), *values]))
            elif category=="observations":
                origins[category]=_merge_observations(origins.get(category,{}),values)
            else:
                origins.setdefault(category, {}).update(values)


def clipped_reminders(items):
    return any(item.get("excerpt") or any(s.get("excerpt") for s in item.get("sources", ()))
               for item in items)


@dataclass(frozen=True)
class Context:
    revision: int
    scope: str
    profile: str
    cards: tuple = ()
    source: str = ""
    event: int = 0
    # Only the worker sees this projection. Studio sees numeric event IDs.
    recall: tuple = ()
    check: str = ""
    recent: tuple = ()
    local_progress: dict | None = None
    source_terms: tuple = ()
    draft_context: bool = False
    recent_observations: tuple = ()
    recent_pins: dict | None = None
    continuation_sources: frozenset = frozenset()

    @property
    def learning_scope(self):
        return "personal" if self.event else self.scope

    def perspectives(self):
        return [c["key"] for c in self.cards if c.get("key")]

    def current(self, db, *, direct=None):
        db=agent_recall._recall_read(db)
        valid=lambda origins: operational_origins_current(db,origins,direct)
        cfg = settings(db)
        if not cfg or cfg["revision"] != self.revision:
            return False
        selected = set(json.loads(cfg["core"]))
        if any(card["view"].get("kind")=="core" and card["view"].get("source_kind")=="note"
               and card["view"]["source_id"] not in selected for card in self.cards):
            return False
        if self.event and (owner(db) != self.scope or self.source and not valid(json.loads(self.source))):
            return False
        if self.local_progress is not None and self.local_progress != progress(db, self.scope):
            return False
        if self.recent_pins:
            if not valid(dict(local_records=self.recent_pins)):
                return False
            if any(agent_recall.work_pin(db,item["id"],authored=True)!=self.recent_pins.get(item["id"])
                   and not (direct and agent_recall.model_observation_key(item["id"])
                            and _discarded_input(db,direct)
                            and valid(dict(local_records={item["id"]:self.recent_pins.get(item["id"])})))
                   for item in self.recent_observations if item["source"]=="work"):
                return False
        return _operative_cards(db,self.cards,self.perspectives(),self.scope,direct)

    def projection(self, *, presented=()):
        items = [dict(number=i, **c["view"]) for i,c in enumerate(self.cards, 1)]
        # Keep the exact opening or current record ahead of a linked quote.
        # Numbering and the underlying evidence on each card stay intact.
        shown = set(presented).union(row["id"] for row in self.recent_observations)
        shown.update(item["source_id"] for item in items if item["kind"] == "history")
        for item in items:
            if item["kind"] == "observation" and item["source_id"] in shown:
                item.pop("thought", None)
                item.pop("excerpt", None)
            if key := item.get("source_id"):
                shown.add(key)
        for item in items:
            for detail in item.pop("sources", ()):
                if detail.get("id") not in shown:
                    item.setdefault("sources", []).append(detail)
                    if key := detail.get("id"):
                        shown.add(key)
        context = dict(profile=self.profile, reminders=items)
        if self.recent_observations:
            context["recent_observations"]=list(self.recent_observations)
        if self.recent:
            # Keep the original order and exact source identity. Each line
            # already labels its speaker and basis; our prior words are not
            # evidence of another participant's actions.
            context["recent_dialogue"]=list(self.recent)
        if self.local_progress:
            context["local_goal_progress"] = dict(self.local_progress, scope=(
                "Only your tracked private goals in this seat. This is a temporary snapshot. "
                "Keep it out of memories and tool inputs. Check Studio work separately."))
        return context

    def candidate(self, db, draft):
        """Only references to actually supplied cards have meaning."""
        if (not isinstance(draft,dict) or not self.source
                or self.event and not json.loads(self.source).get("observations")):
            return {}
        def string(key, size):
            value = text(draft.get(key, ""), size, empty=True).strip()
            if not agent_recall._safe("item", value):
                raise ValueError
            return value

        def indexes(name, cap):
            refs = draft.get(name, [])
            if (not isinstance(refs, list) or len(refs) > cap
                    or any(type(k) is not int or not 0 < k <= len(self.cards) for k in refs)
                    or len(set(refs)) != len(refs)):
                raise ValueError
            return [self.cards[k-1] for k in refs]

        try:
            used = indexes("used", len(self.cards))
            topic, insight = string("topic", 140), string("insight", 640)
            # A summary is an optional shorter form used only when aging a
            # note. Discard it whole if it would need truncation.
            summary = string("summary", 64000)
            if len(summary.encode()) > SUMMARY_BYTES:
                summary = ""
            importance = LEVELS.index(draft.get("importance", "normal"))
            replaces = draft.get("replaces", 0)
            if type(replaces) is not int or not 0 <= replaces <= len(self.cards):
                return {}
            if replaces:
                prior = self.cards[replaces-1]
                if not prior.get("key") or prior.get("scope",self.learning_scope)!=self.learning_scope:
                    return {}
        except (TypeError, ValueError):
            return {}
        draft = dict(used=[c["key"] for c in used if c.get("key")])
        if not topic or not insight:
            return draft
        # A related premise might have influenced a model even when the model
        # didn't cite it. Keep all private origins, never trusting invented IDs.
        origins = json.loads(self.source)
        if direct:={item["id"]:True for page in origins.get("observations",{}).values() for item in page["items"]}:
            origins["direct_observations"]=direct
        _add_origins(origins,self.cards)
        for card in self.cards:
            if card.get("key"):
                leaves=_parent_leaf_sources(db,card["origins"])
                if leaves is None:
                    return draft
                _add_origins(origins,[dict(origins=leaves)])
        if self.recent_pins:
            # Carry the original sources into the next reflection. Keeping
            # every intervening draft would turn the window into a chain.
            leaves=agent_recall.context_origins(db,self.recent_pins)
            if leaves is None:
                return draft
            _add_origins(origins,[dict(origins=leaves)])
        # Retain the private source links even when the working text rolls
        # out of the notebook. Withdrawing a source retires its dependents.
        # Leave one reference for the next question. The size of one page
        # limits the model's context, not how long we can verify its sources.
        overflow = (len(origins.get("iterations", {})) >= agent_history.MAX_REFERENCES-1
                    or len(origins.get("studio_reads", {})) >= agent_history.MAX_REFERENCES-1)
        if self.source_terms or overflow:
            draft["terms"] = sorted(_terms(topic+" "+insight))[:36] + list(self.source_terms)
        if overflow:
            # A pointer can still find the new source without retaining any
            # derived claim or words from a long chain of earlier sources.
            source = json.loads(self.source)
            lookup = ("Observed conversation" if source.get("observations") else "Personal work")
            return dict(draft, topic=lookup, insight="", summary="", importance=1, parents=[], origins=source)
        if replaces:
            draft["replaces"]=prior["key"]
        return dict(draft, topic=topic, insight=insight, summary=summary, importance=importance,
                    parents=[c["key"] for c in self.cards if c.get("key")], origins=origins)


def _base(db, cfg):
    name = db.execute("SELECT name FROM person").fetchone()[0]
    return f"{name}. {cfg['profile']}".strip()


def room_profile(db):
    """Only the working style explicitly configured for public decisions."""
    cfg = settings(db)
    return cfg["profile"] if cfg else ""


def recent_mood(db, now):
    """Only the local agent's latest delivery cue, scoped to the current seat."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_delivery_style'").fetchone():
        row = db.execute("""SELECT d.feeling, d.at, d.seat FROM agent_delivery_style d
            JOIN agent_mind m ON m.revision=d.revision AND m.enabled=1""").fetchone()
        if row and row["seat"] == owner(db):
            return client_dialogue.recent_mood(row["feeling"], now-row["at"])


def performance(db):
    """Locally chosen public style, explicitly signed or committed by later reflection."""
    link=placement(db)
    if not link or link["state"]!="placed":
        return None
    public=reflection=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_performance'").fetchone():
        public=db.execute("SELECT style,through_turn FROM agent_public_performance WHERE workspace=? AND reference=?",
                          (link["workspace"],link["reference"])).fetchone()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_performance_style'").fetchone():
        row=db.execute("""SELECT s.style,s.seat,s.turn FROM agent_performance_style s
            JOIN agent_mind m ON m.revision=s.revision AND m.enabled=1""").fetchone()
        if row and row["seat"]==owner(db):
            reflection=row
    chosen=reflection if reflection and (not public or reflection["turn"]>public["through_turn"]) else public
    return client_dialogue.performance_style(json.loads(chosen["style"])) if chosen else None


def delivery_hint(db, now):
    mood = recent_mood(db, now)
    return "\nYour recent mood (context only) " + encode(mood) + "\n" if mood else ""


def reply_instructions(db, now):
    """The private part of a plain reply, separate from the sender and message."""
    return client_dialogue.JUDGMENT + delivery_hint(db, now)


def public_style(db, message):
    """Peer and group replies can use only the shareable working profile."""
    if message["kind"] != "message" or message.get("sender") != "owner":
        return room_profile(db)


def room_stamp(db, message):
    if style := public_style(db, message):
        return digest(style)


def profile(db, now, opportunities):
    """Only offer words already present in this decision. Retain origins locally."""
    cfg = settings(db)
    if not cfg:
        return
    cards = []
    if opportunities:
        words = {word for item in opportunities for value in item.values() if isinstance(value, str)
                 for word in client_terms._words(value)}
        public = {digest(word)[:16]:word for word in words if word not in client_terms._STOP}
        for row in _ranked(db, "personal", " ".join(words), now):
            entry = _card(db, row)
            related = sorted(public[t] for t in public.keys() & _terms(row["topic"]))
            if related:
                entry["view"] = dict(related=related)
                cards.append(entry)
    return Context(cfg["revision"], "personal", _base(db, cfg), tuple(cards))


def _seeds(db, cfg, scope, query):
    if scope != "personal" and (not scope or scope != cfg["owner"]):
        return []
    terms = _terms(query)
    notes = []
    for key in json.loads(cfg["core"]):
        body = _seed(db, key)
        if body:
            score = len(terms.intersection(_terms(body)))
            notes.append((score, dict(view=dict(kind="core", source_kind="note", origin="internal", source_id=key, who="self",
                at=db.execute("SELECT created FROM memories WHERE id=?",(key,)).fetchone()[0],
                audience="agent_private",provenance=["note"], thought=agent_recall._snippet(
                body, set(client_terms._terms(query)))), origins=dict(notes={key:digest(body)}))))
    return [c for _,c in sorted(notes, key=lambda p:-p[0]) if c["view"]["thought"]][:4]


def _card(db, row, memo=None):
    kind = "core" if row["importance"] == 2 else "reminder"
    view = dict(kind=kind, topic=row["topic"], thought=row["insight"], at=row["created"])
    origins=json.loads(row["origins"])
    parents=json.loads(row["parents"])
    if parents or origins.get("observations"):
        view["tentative"] = True
    view.update(source_kind="reflection", origin="internal", source_id="reflection:"+row["id"],
                who="self", provenance=_source_labels(origins),audience="agent_private")
    if recalled:=_recalled_labels(db,origins,memo,parents):
        view["recalled_provenance"]=recalled
    return dict(view=view, key=row["id"], scope=row["scope"], origins=origins)


def recent_reflections(db, *, limit=2, exclude=()):
    """Newest current personal thoughts. Owner replies need their signed conversation plan."""
    if type(limit) is not int or not 1 <= limit <= CAPACITY:
        raise ValueError("Use a positive reflection limit up to 128.")
    if not settings(db):
        return ()
    db=agent_recall._recall_read(db)
    views = _perspectives(db, "personal")
    cards = []
    for row in sorted(_insights(db, "personal", views), key=lambda r: -r["created"]):
        # A compacted pointer can still open the original, but has no thought to offer.
        if not row["insight"] or (exclude and "reflection:" + row["id"] in exclude):
            continue
        memo = {}
        if _reflection_record(db, row, views, memo):
            cards.append(dict(_card(db, row, memo),position=row["position"]))
            if len(cards) == limit:
                break
    return tuple(cards)


def _source_relevance(query, prior, auxiliary=""):
    """Rank a source pointer separately from reopening its original text."""
    original,brief,result=prior
    record=" ".join(prior)
    words=agent_recall._terms(record)
    # A named or structured reference can anchor a literal match. Repeating
    # an entire earlier input segment, however, is not itself evidence of
    # the result's relevance (for example a shared formatting instruction).
    named=_labels(record,writing=True)
    def literal(text):
        return " ".join(client_terms._words(text))
    inputs=[]
    by_clause={}
    for value in (original,brief):
        for sentence in client_terms._sentences(value):
            focus=agent_recall._terms(sentence)
            inputs.append(focus)
            if span:=literal(sentence):
                by_clause.setdefault(span,set()).update(focus)
    # A copied input clause contributes only once, even across both fields.
    # Require genuinely distinct clause contributions for corroboration.
    seen=set()
    supported=set()
    for focus in by_clause.values():
        supported.update(seen & focus)
        seen.update(focus)
    evidence=agent_recall._terms(result)
    corroborated=evidence & agent_recall._terms(original) & agent_recall._terms(brief) & supported
    source_spans=[" "+literal(value)+" " for value in (original,brief)]
    def clauses(*values):
        return {span for value in values for sentence in client_terms._sentences(value)
                if (span:=literal(sentence))}
    covers_request=bool(by_clause) and by_clause.keys() <= clauses(query,auxiliary)
    def match(text):
        related=anchored=False
        complete=True
        spans=[(sentence,focus,literal(sentence)) for sentence in client_terms._sentences(text)
               if (focus:=agent_recall._terms(sentence))]
        # A whole literal input request is stronger than one echoed word in a
        # partial match. The source spans need not be in the same order.
        whole=bool(spans) and all(any(" "+span+" " in source for source in source_spans)
                                  for _,_,span in spans)
        for sentence,focus,span in spans:
            reference=_labels(sentence)&named
            matches=bool(focus<=words or reference)
            related |= matches
            complete &= matches
            # A lone overlap in a partial earlier request may be formatting,
            # not its subject. Preserve the source pointer in ambiguous cases
            # instead of guessing the meaning of an unrelated new clause,
            # including one supplied separately in the current task brief.
            anchored |= matches and bool(focus&corroborated
                                         or focus<=evidence and focus not in inputs
                                         or (covers_request or whole and focus not in inputs) and focus&evidence
                                         or reference and focus not in inputs)
        return related,complete,anchored
    related,complete,anchored=match(query)
    # A real task brief can clarify an otherwise unanchored objective.
    # An unrelated brief never grants raw access from repeated wording.
    auxiliary_anchor=auxiliary_candidate=False
    if not anchored and auxiliary:
        _,qualified,anchor=match(auxiliary)
        auxiliary_anchor=qualified and anchor
        auxiliary_candidate=qualified and bool(agent_recall._terms(auxiliary)&evidence)
    return related or auxiliary_candidate or auxiliary_anchor, anchored or (complete and related and auxiliary_anchor)


def _observed_relevance(db,origins,query,learned,auxiliary=""):
    """Match the actual direct observed source, not inherited boilerplate."""
    from . import agent_observation_turn as attention
    from types import SimpleNamespace
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    agent=SimpleNamespace(identity=identity,actor=actor,path=None)
    direct=origins.get("direct_observations",{})
    for page in origins.get("observations",{}).values():
        for pin in page["items"]:
            if pin["id"] not in direct:
                continue
            item=attention.open_observation(db,agent,pin)
            if item and not attention.stale(item["body"]):
                line=agent_recall.observation_search_text(item)
                if line and _source_relevance(query,(line,"",learned),auxiliary)[0]:
                    return True
    return False


def _work(db, key):
    """Reopen just this worker's own original recorded private exchange."""
    row = db.execute("""SELECT g.objective,g.brief,g.result,c.phase FROM goals g
        JOIN checkpoints c ON c.goal=g.id AND c.step=g.step-1
        WHERE g.id=? AND g.state='completed' AND g.phase='done' AND g.context='private'
        AND g.memories='[]' AND c.phase IN ('answer','decision','iterate','summarize')""", (key,)).fetchone()
    if (row and (row["phase"]!="iterate" or agent_recall.iteration_receipt(db,key,experience=True))
            and agent_recall._safe(key,*row[:3])):
        return tuple(row[:3])


def _source_who(body):
    if body.get("direction")=="outgoing":
        return "self"
    if claimed:=body.get("claimed_sender"):
        return "claimed sender: "+claimed
    return body.get("name") or body.get("role") or body.get("sender") or "correspondent"


def _observation_detail(db,origins,focus,links,terms,*,exclude_events=(),seen=()):
    """Reopen matched exact source receipts, not new history or a provider call."""
    from . import agent_observation_turn as attention
    from types import SimpleNamespace
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    agent=SimpleNamespace(identity=identity,actor=actor,path=None)
    details=[]
    for page in origins.get("observations",{}).values():
        for item in page["items"]:
            # Prelaunch/incomplete pins are never interpreted as a different
            # native ID. The observation adapter authenticates the full pin.
            try:
                opened=attention.open_observation(db,agent,item)
            except (KeyError,TypeError,ValueError):
                continue
            if (not opened or opened["id"] in seen or attention.stale(opened["body"])
                    or opened["source"]=="studio_chat" and opened["source_id"] in exclude_events
                    or not (line:=agent_recall.observation_text(opened))):
                continue
            search=agent_recall.observation_search_text(opened,line=line)
            matched=focus.intersection(agent_recall._terms(search))
            if not (focus and (focus<=matched or len(matched)>=2)
                    or links.intersection(_labels(search))):
                continue
            excerpt=agent_recall.observation_excerpt(opened,line,terms)
            if excerpt:
                details.append(dict(id=opened["id"],source=opened["source"],origin="external",
                                    who=_source_who(opened["body"]),
                                    at=opened["body"].get("at",opened["observed"]),
                                    audience=opened["body"].get("audience","private"),text=excerpt,
                                    **(dict(excerpt=True) if excerpt!=line else {}),
                                    **agent_recall.observation_identity(opened["body"]),
                                    **agent_recall.observation_flow(opened["body"])))
    # Provide the strongest matching passages first and keep the same small
    # per-reminder detail budget. No new copy is persisted.
    return sorted(details,key=lambda d:(len(terms & agent_recall._terms(d["text"])),d["at"]),
                  reverse=True)[:2]


def _matched_sources(db, query, focus, links, terms, origins, count, *, exclude_events=(), inputs=()):
    """Use the same bounded local lookup when a question needs original detail."""
    if not query or count<=0:
        return ()
    remaining=OBSERVATION_PAGES-len(origins.get("observations",{}))
    from . import agent_observation_turn as attention
    from types import SimpleNamespace
    if not (scope:=attention.scope(db)):
        return ()
    identity,actor=db.execute("SELECT identity,actor FROM person").fetchone()
    agent=SimpleNamespace(identity=identity,actor=actor,path=None)
    seen={item["id"] for page in origins.get("observations",{}).values()
          for item in page["items"]}
    cards=[]
    requested=_references(_labels(query))
    # Already captured observations are readable before a separate attention
    # decision. The existing local adapter checks source authority; matching
    # does not consume a source, trigger another turn or authorize an action.
    candidates=attention.observations(db,agent,attention.SOURCES,query=query[:2000],
            limit=min(128,7+len(exclude_events)),literal=False)
    text_by_id={item["id"]:agent_recall.observation_search_text(item) for item in candidates}
    refs_by_id={key:_references(_labels(value)) for key,value in text_by_id.items()}
    frequency=Counter(tag for values in refs_by_id.values() for tags in values.values() for tag in tags)
    for item in candidates:
        if (item["id"] in seen or attention.stale(item["body"])
                or item["source"] in ("studio_chat","studio_callbacks") and item["source_id"] in exclude_events
                or not (line:=agent_recall.observation_text(item))):
            continue
        search=text_by_id[item["id"]]
        if requested and not _related(requested,refs_by_id[item["id"]],frequency):
            continue
        # Rank once with the whole query. Test each actual input separately
        # so the end of one field cannot change a clause in the other.
        if not any(_source_relevance(part,(search,"",""))[0] for part in (inputs or (query,)) if part):
            continue
        if not (excerpt:=agent_recall.observation_excerpt(item,line,terms)):
            continue
        view=dict(kind="observation",source_kind=item["source"],origin="external",
                  who=_source_who(item["body"]),at=item["body"].get("at",item["observed"]),
                  source_id=item["id"],thought=excerpt,tentative=True,pending=item["pending"],
                  **(dict(excerpt=True) if excerpt!=line else {}),
                  audience=item["body"].get("audience","private"),
                  **agent_recall.observation_flow(item["body"]))
        if identity:=agent_recall.observation_identity(item["body"]):
            view["record"]=identity
        if item["pending"]:
            # The durable attention disposition has not been chosen. Use the
            # same exact current source pin as recent conversation context.
            if not (pin:=agent_recall.record_pin(db,item["id"],agent)):
                continue
            lineage=dict(local_records={item["id"]:pin})
        else:
            if remaining<=0:
                continue
            page=dict(source="mixed",scope=list(scope),items=[attention.pin_item(item)])
            lineage=dict(observations={digest(page):page})
            remaining-=1
        cards.append(dict(view=view,origins=lineage))
        if len(cards)>=count:
            break
    return tuple(cards)



def _personal_cards(db, cfg, query, subject, now, *, observations=None, include_seeds=True, auxiliary="", exclude_events=()):
    """One private personal mind across original work and current observation sources."""
    cards = _seeds(db, cfg, "personal", query) if include_seeds else []
    terms = agent_recall._terms(query)
    focus = agent_recall._terms(subject)
    links = _labels(subject)
    origins = dict(observations=dict(observations)) if observations else {}
    shown_sources=set()
    for previous in _ranked(db, "personal", query, now, subject=subject,auxiliary=auxiliary):
        if len(cards) >= 7:
            break
        card = _card(db,previous)
        # The whole supplied context might influence the decision. Keep every
        # underlying exact source within the existing bounded lineage.
        combined = {k:(dict(v) if isinstance(v,dict) else list(v)) for k,v in origins.items()}
        _add_origins(combined,[card])
        if len(combined.get("observations",{})) > OBSERVATION_PAGES:
            continue
        origins = combined
        refs = card["origins"].get("work", [])
        if refs and (prior := _work(db, refs[0])):
            # A good abstract lesson can omit the fact being asked for. The
            # pointer reopens the old evidence, without storing another copy.
            original, brief, result = prior
            # Use the current subject for opening a source. A general
            # preference may help even when its original facts do not.
            if _source_relevance(subject,prior,auxiliary)[1]:
                card["view"]["earlier_request"] = agent_recall._snippet(original, terms)
                if brief and brief != result:
                    card["view"]["earlier_input"] = agent_recall._snippet(brief, terms)
                card["view"]["source"] = agent_recall._snippet(result, terms)
        if card["origins"].get("observations"):
            # Raw source links are useful when the current question is more
            # specific than the learned lesson. The exact source must reopen
            # under current scope; do not expose its private routing data.
            if details:=_observation_detail(db,card["origins"],focus,links,terms,
                                             exclude_events=exclude_events,seen=shown_sources):
                card["view"]["sources"]=details
                shown_sources.update(d["id"] for d in details)
        cards.append(card)
    cards.extend(_matched_sources(db,query,focus,links,terms,origins,min(2,7-len(cards)),
                                  exclude_events=exclude_events,inputs=(subject,auxiliary)))
    return tuple(cards)



def observation(db, page, prompt, now):
    """An approved private attention page can reflect with the same personal mind."""
    from . import agent_observation_turn as attention
    cfg = settings(db)
    if not cfg or not page:
        return None
    # Only the safe, exact offered projection selects reminders. A fixed
    # scheduler objective and withheld source text must never drive lookup.
    labels = []
    for item in prompt.get("local_observations",()):
        if item.get("withheld") or attention.stale(item):
            continue
        if line:=agent_recall.observation_search_text({"body":item}):
            labels.append(line)
    query = "\n".join(labels)
    observations = {digest(page):page}
    cards = _personal_cards(db,cfg,query,query,now,observations=observations) if query else ()
    return Context(cfg["revision"],"personal",_base(db,cfg),cards,
                   source=encode(dict(observations=observations)),
                   source_terms=tuple(sorted(_terms(query)|_labels(query,writing=True))[:16]))


def conversation_query(db, query, now, *, exclude_events=()):
    """Select private reminders for this turn from the actor's current local store."""
    cfg=settings(db)
    if not cfg or not isinstance(query,str):
        return None
    cards=_personal_cards(db,cfg,query,query,now,exclude_events=exclude_events)
    return Context(cfg["revision"],"personal",_base(db,cfg),cards,draft_context=True)


def conversation(db, prompt, now, *, opportunities="", exclude_events=()):
    """Private actor-owned reasoning for a message that may have a public audience."""
    if not isinstance(prompt,dict):
        return None
    labels=[v for k in ("subject","message") if isinstance((v:=prompt.get(k)),str)]
    if opportunities:
        labels.extend(value for item in prompt.get(opportunities,()) if isinstance(item,dict)
                      for value in item.values() if isinstance(value,str))
    return conversation_query(db,"\n".join(labels),now,exclude_events=exclude_events)


def _without_working_pad(origins):
    """A mutable own scratch note is observed context, not retained authority."""
    from .agent_notepad import ID
    return {k:({key:p for key,p in v.items() if key!=ID}
               if k in ("notes","local_records","recent") else v) for k,v in origins.items()}


def _exposure(frame):
    """Every supplied immutable source may affect the paid answer."""
    pins=[dict(origins=_without_working_pad(card["origins"]),**(dict(key=card["key"],scope=card.get("scope",frame.scope))
          if card.get("key") else {})) for card in frame.cards]
    if frame.recent_pins:
        pins.append(dict(origins=_without_working_pad(dict(local_records=frame.recent_pins))))
    if frame.event and frame.source:
        pins.append(dict(origins=_without_working_pad(json.loads(frame.source))))
    return pins


def context_current(db,data,*,operational=False,seen=None):
    """Recheck exact source links of a private draft without reopening a different audience."""
    db=agent_recall._recall_read(db)
    cfg=settings(db)
    scope=data["scope"]
    if (not cfg or cfg["revision"]!=data["revision"]
            or scope not in ("personal",owner(db))):
        return False
    cards=data.get("exposure",data.get("context_only",()))
    return _operative_cards(db,cards,data.get("perspectives",()),scope,
                            data.get("direct_observations") if operational else None,seen=seen)

def personal(db, goal, now, *, after_tool=False):
    """An original private work goal, including current accepted assignments.

    A read-only quote can project the next eligible decision from a tool
    step without pretending that its operation or checkpoint is complete.
    """
    cfg = settings(db)
    if not cfg or not goal:
        return None
    iteration = agent_recall._iteration(db, goal)
    if iteration and (iteration[0]["phase"]=="iterate" or
                      after_tool and iteration[0]["phase"]=="iterate_tool"):
        row = iteration[0]
    else:
        row = db.execute(f"""SELECT g.* FROM goals g WHERE g.id=? AND context='private'
            AND phase='answer' AND memories='[]' AND g.id IN ({agent_recall._local_goals(db, exact=True)})""",
                         (goal,)).fetchone()
    if not row:
        return None
    from . import agent_outcomes
    if agent_outcomes.installed(db) and db.execute(
            "SELECT 1 FROM agent_model_trials WHERE goal=?", (goal,)).fetchone():
        return None
    query = row["objective"] + " " + row["brief"][:1000]
    cards = _personal_cards(db,cfg,query,row["objective"],now,auxiliary=row["brief"][:1000])
    return Context(cfg["revision"], "personal", _base(db, cfg), tuple(cards), encode(dict(work=[goal])))


def owner_plan(db,msg,now,*,observations=None,exclude_events=()):
    """Same actor-local lessons; one exact current owner question for transport."""
    cfg=settings(db)
    scope=owner(db) if cfg else ""
    if not scope:
        return None
    query=msg["body"]
    choices=_seeds(db,cfg,scope,query)
    cards=_personal_cards(db,cfg,query,msg["body"],now,include_seeds=False,observations=observations,exclude_events=[msg["id"],*exclude_events])
    choices.extend(cards[:7-len(choices)])
    return Context(cfg["revision"],scope,_base(db,cfg),tuple(choices),
                   event=msg["id"],recall=(msg["id"],))


def _iteration_context_pin(db, goal, step, actor, request, source, *, task="iteration"):
    run=db.execute("""SELECT r.digest,r.usage_ref FROM agent_model_runs r
        JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
        WHERE r.actor=? AND r.request_id=? AND r.state='completed'
        AND s.goal=? AND s.task=?""", (actor,request,goal,task)).fetchone()
    if not run:
        raise ValueError("The private context requires its exact completed receipt.")
    return _context_stamp(goal,step,request,run,source)


def _context_stamp(goal,step,request,run,source):
    return digest([goal,step,request,run["digest"],run["usage_ref"],source])


def _store_context(db,goal,step,request,source):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_iteration_context(
        goal TEXT REFERENCES goals(id), step INTEGER, request TEXT NOT NULL,
        sources TEXT NOT NULL, retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN (0,1)),
        PRIMARY KEY(goal,step))""")
    db.execute("CREATE INDEX IF NOT EXISTS agent_context_retired ON agent_iteration_context(goal,step) WHERE retired=1")
    db.execute("INSERT INTO agent_iteration_context(goal,step,request,sources) VALUES(?,?,?,?)",
               (goal,step,request,encode(source)))


def work_receipt(db, goal, step, task, request, receipt):
    """Bind even an empty private context to a completed answer. Older receipts remain explicit history."""
    data = pending(db, request)
    if not data:
        # A separately metered summary reads only its actual last tool
        # observation. Reuse the existing source pin for that paid answer,
        # without opening the rest of the private notebook or modifying the
        # summary provider contract. Exact non-model delivery has no such turn.
        from . import agent_models
        if (task!="summarize" or not receipt.get("route") or not settings(db)
                or not agent_models.capabilities(receipt["route"])["structured"]):
            return receipt
        row=db.execute("SELECT max(step) FROM checkpoints WHERE goal=? AND phase='tool'",(goal,)).fetchone()
        if row[0] is None:
            return receipt
        key=agent_recall.work_observation_id(goal,row[0])
        pin=agent_recall.work_pin(db,key,authored=True)
        if not pin:
            return receipt
        source=_context_sources(db,(),{key:pin})
    else:
        if data["scope"] != "personal" or "exposure" not in data:
            return receipt
        if not context_current(db, data):
            from . import agent_local, agent_outcomes
            raise agent_local._Wait("held", agent_outcomes.CONTEXT_CHANGED)
        recent = data.get("local_records", {})
        # _exposure appends the recent window after the explicit cards. Keep
        # its direct pins for this receipt, and only carry its leaves forward.
        exposure = data["exposure"]
        source = _context_sources(db, exposure[:-1] if recent else exposure, recent)
    if source is None:
        return receipt
    actor = db.execute("SELECT actor FROM person").fetchone()[0]
    pin = _iteration_context_pin(db, goal, step, actor, request, source, task=task)
    _store_context(db, goal, step, request, source)
    return dict(receipt, memory_context=pin)


def _work_sources(row, raw):
    """Only receipt-bound links, even after a referenced item has been forgotten."""
    try:
        source = json.loads(raw)
    except ValueError:
        return None
    if _context_stamp(row["id"], row["step"], row["request_id"], row, source) == row["memory_context"]:
        return source


def work_context_links(db, row, *, historical=True):
    """Recover the exact stored checkpoint inputs, even after their withdrawal."""
    if row["memory_context"] and db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone():
        saved = db.execute("SELECT sources,retired FROM agent_iteration_context WHERE goal=? AND step=? AND request=?",
                           (row["id"], row["step"], row["request_id"])).fetchone()
        if saved and (historical or not saved["retired"]):
            return _work_sources(row,saved[0])


def work_context_current(db, row, memo=None):
    """Reopen only the original paid turn's private inputs, never the current window."""
    if not (source := work_context_links(db,row,historical=False)):
        return False
    if source["notes"] and not source["notes"].keys() <= set(json.loads(settings(db)["core"])):
        return False
    memo = agent_recall._ContextMemo() if memo is None else memo
    return _context_cards(db, memo, **source) is not None


def _parent_leaf_sources(db, origins):
    """Original live inputs of a direct learned source, never its ancestor work graph."""
    fields=("notes","observations","local_records","studio_reads")
    leaves={key:dict(origins[key]) for key in fields if origins.get(key)}
    for ref in origins.get("iterations",{}):
        if key:=agent_recall._work_observation_key(ref):
            goal,step=key[0],key[1]+1
        else:
            goal=ref
            row=db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()
            if not row:
                return None
            step=row[0]
        if (links:=iteration_context(db,goal,step,_receipt_links=True)) is None:
            return None
        _add_origins(leaves,[dict(origins={key:links[key] for key in fields if links.get(key)})])
    return leaves


def _current_parent(db, origins, memo):
    # The original work receipt proves what was recorded, not that every
    # historic interpretation still occupies the live window. Validate the
    # original current observations/notes independently. Explicit forgetting
    # and source withdrawal retire their linked learned descendants.
    if not _valid(db,origins,memo,historical_work=True):
        return False
    leaves=_parent_leaf_sources(db,origins)
    return leaves is not None and _valid(db,leaves,memo)


def _context_sources(db, cards, recent):
    """Keep deliberate references, direct exposures and their original sources distinct."""
    recent = recent or {}
    # The 7+12 ambient window does not count explicit evidence already
    # carried by the original request. All input pins share the existing
    # actual source-reference bound.
    if len(cards) + len(recent) > agent_history.MAX_REFERENCES:
        return None
    leaves = agent_recall.context_origins(db, recent)
    if leaves is None:
        return None
    parents, observations = {}, {}
    notes = leaves.get("notes", {})
    local_records = leaves.get("local_records", {})
    studio_reads = leaves.get("studio_reads", {})
    for card in cards:
        studio_reads.update(card["origins"].get("studio_reads",{}))
        if key:=card.get("key"):
            parents[key] = digest(card["origins"])
            source=_parent_leaf_sources(db,card["origins"])
            if source is None:
                return None
        else:
            source=card["origins"]
        notes.update(source.get("notes",{}))
        observations.update(source.get("observations",{}))
        local_records.update(source.get("local_records",{}))
        studio_reads.update(source.get("studio_reads",{}))
    source=dict(parents=parents,notes=notes)
    for ident, pin in recent.items():
        if ident.startswith("reflection:"):
            # The projection can age. Its origins are stable, but seeing a
            # recent thought does not make it an explicitly selected parent.
            key = ident.removeprefix("reflection:")
            row = db.execute("SELECT origins FROM agent_insights WHERE id=? AND scope='personal'", (key,)).fetchone()
            if not row:
                raise ValueError("The selected personal reflection is no longer available.")
            pin = digest(json.loads(row[0]))
        if ident not in local_records:
            source.setdefault("recent", {})[ident] = pin
    if observations:
        source["observations"]=observations
    if local_records:
        source["local_records"]=local_records
    if studio_reads:
        source["studio_reads"]=studio_reads
    source=_without_working_pad(source)
    if sum(map(len, source.values())) <= ITERATION_CONTEXT_REFERENCES:
        return source


def _iteration_context_stage(db, goal, request, frame):
    """Save the exact input pins of every private loop decision, not just lessons."""
    from . import agent_local, agent_iterative
    if not goal or not (frame.cards or frame.recent_pins) or not (saved:=agent_iterative.policy(db,goal)):
        return
    if json.loads(saved["config"]).get("local_attention"):
        return  # Its exact offered observation page has its own receipt/disposition.
    row = db.execute("SELECT g.step,p.identity,p.actor FROM goals g CROSS JOIN person p WHERE g.id=?", (goal,)).fetchone()
    if request != agent_local.decision_key(row["identity"],goal,row["step"]):
        raise ValueError("The private context belongs to another decision.")
    source = _context_sources(db, frame.cards, frame.recent_pins)
    if source is None:
        raise ValueError("Check the bounded private decision context.")
    pin=_iteration_context_pin(db,goal,row["step"],row["actor"],request,source)
    _store_context(db,goal,row["step"],request,source)
    return pin


def _recent_current(db, recent, memo, retired):
    """Reopen this turn's direct inputs once. The original leaves are checked separately."""
    if not recent or (isinstance(memo, agent_recall._ContextMemo) and memo.direct):
        return True
    direct = agent_recall._ContextMemo(direct=True)
    for key, expected in recent.items():
        if key.startswith("reflection:"):
            row = db.execute("SELECT origins FROM agent_insights WHERE id=? AND scope='personal'",
                             (key.removeprefix("reflection:"),)).fetchone()
            if (not row or key.removeprefix("reflection:") in retired()
                    or digest(json.loads(row[0])) != expected):
                return False
        elif agent_recall.record_pin(db, key, memo=direct) != expected:
            return False
    return True

def _context_cards(db, memo, parents, notes, observations=None, local_records=None, recent=None, studio_reads=None):
    retired_set=None
    def retired():
        # This validation shares a snapshot, never the surrounding writer's
        # lifetime: a later call must see any newly retired producer.
        nonlocal retired_set
        if db.in_transaction is not True:
            return _retired_reflections(db)
        if retired_set is None:
            retired_set=_retired_reflections(db)
        return retired_set
    if not _recent_current(db, recent, memo, retired):
        return None
    cards = []
    hidden=retired() if parents else ()
    for key,expected in parents.items():
        if key in hidden:
            return None
        row=db.execute("SELECT origins FROM agent_insights WHERE id=? AND scope='personal'", (key,)).fetchone()
        if not row:
            return None
        origins=json.loads(row[0])
        if digest(origins)!=expected or not _current_parent(db,origins,memo):
            return None
        cards.append(dict(key=key,origins=origins))
    source={k:v for k,v in (("notes", notes), ("observations", observations),
                             ("local_records", local_records), ("studio_reads", studio_reads)) if v}
    if source:
        if not _valid(db, source, memo):
            return None
        cards.append(dict(origins=source))
    return cards


def iteration_context(db, goal, step, *, active=False, memo=None, _receipt_links=False, current_only=False):
    """Read the bounded, receipt-bound private lineage, never a saved prompt.

    Prior checkpoints bind their exact context. A just-paid decision's pin
    may be present at the active step before its outcome is checkpointed.
    current_only keeps just that pin after verifying every earlier source.
    """
    from . import agent_local, agent_iterative
    memo = {} if memo is None else memo
    try:
        end = step + int(active)
        if not 0 <= end <= agent_iterative._MAX_STEPS:
            return None
        identity,actor = db.execute("SELECT identity,actor FROM person").fetchone()
        staged = pending(db,agent_local.decision_key(identity,goal,step)) if active else None
        if staged and not context_current(db,staged):
            return None
        expected = (staged or {}).get("iteration_context")
        limit = ITERATION_CONTEXT_REFERENCES*end
        pins = {}
        sources = {k:{} for k in ("parents","notes","observations","local_records","recent","studio_reads")}
        # Stream the ordered checks, skipping receipts with no relevant
        # inputs. An actual checkpoint supersedes any pending step.
        def checkpoints():
            last = -1
            for last,raw in db.execute("""SELECT step,receipt FROM checkpoints
                    WHERE goal=? AND phase='iterate' AND step<? AND (step=? OR
                    CASE WHEN json_valid(receipt) THEN json_type(receipt)!='object'
                     OR json_type(receipt,'$.memory_context') IS NOT NULL
                     OR json_type(receipt,'$.provided_inputs') IS NOT NULL ELSE 1 END)
                    ORDER BY step""", (goal,end,step)):
                receipt = json.loads(raw)
                # Explicit answers are required even with optional memory off.
                if not isinstance(receipt,dict) or not isinstance(receipt.get("provided_inputs",{}),dict):
                    raise ValueError("Review the original checkpoint.")
                for key,pin in receipt.get("provided_inputs",{}).items():
                    if not isinstance(pin,str) or sources["local_records"].get(key,pin)!=pin:
                        raise ValueError("Review the original operator input.")
                    sources["local_records"][key]=pin
                if receipt.get("provided_inputs") and sum(map(len,sources.values()))>limit:
                    raise ValueError("Review the bounded decision context.")
                if receipt.get("memory_context") is not None:
                    yield last,receipt["memory_context"]
            # Before checkpointing the paid step is bound by its pending
            # reflection in the same transaction as the original inference.
            if expected is not None and last != step:
                yield step,expected

        rows=()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_iteration_context'").fetchone():
            rows=db.execute("""SELECT x.step,x.request,x.sources,x.retired,r.digest,s.usage_ref
                FROM agent_iteration_context x
                LEFT JOIN agent_model_runs r ON r.actor=? AND r.request_id=x.request AND r.state='completed'
                LEFT JOIN agent_model_steps s ON s.actor=r.actor AND s.usage_ref=r.usage_ref
                    AND s.goal=x.goal AND s.task='iteration'
                WHERE x.goal=? AND x.step<? ORDER BY x.step""",(actor,goal,end))
        used=False
        for check,row in zip_longest(checkpoints(),rows):
            if not check or not row or row["usage_ref"] is None:
                return None
            n,pin=check
            request=row["request"]
            if (not 0 <= n < end or n!=row["step"] or request!=agent_local.decision_key(identity,goal,n)
                    or row["retired"] and not _receipt_links):
                return None
            source=json.loads(row["sources"])
            if (not {"parents","notes"}<=set(source)<=sources.keys() or
                    not all(isinstance(v,dict) for v in source.values()) or
                    sum(map(len,source.values()))>ITERATION_CONTEXT_REFERENCES or
                    _context_stamp(goal,n,request,row,source)!=pin):
                return None
            used=True
            if not current_only or n==step:
                pins[n]=pin
            for category,values in source.items():
                known=sources[category]
                for k,v in values.items():
                    if known.get(k,v)!=v or not isinstance(v,dict if category=="observations" else str):
                        return None
                    known[k]=v
            if sum(map(len,sources.values()))>limit:
                return None
        if active and (expected!=pins.get(step) or used and not settings(db)):
            return None
        if _receipt_links:
            # Preserve receipt-authenticated links for retirement and the
            # original paid context pins for historical learned provenance.
            return dict(pins={str(k):v for k,v in pins.items()},
                        **{k:sources[k] for k in ("parents","local_records","observations","recent","notes","studio_reads")})
        cards = _context_cards(db, memo, **sources)
        if cards is None:
            return None
        return dict(pins={str(k):v for k,v in pins.items()},cards=cards)
    except (KeyError,IndexError,TypeError,ValueError):
        return None


def stage(db, request, frame, draft, *, app_lookup=False, iteration="", bind_context=False, learn="", now=None,direct=None):
    """Keep action exposure; learn a completed private conversation independently."""
    if not frame or not frame.current(db,direct=direct):
        return
    if not frame.current(db):
        draft,learn=None,""
    pin=_iteration_context_stage(db,iteration,request,frame)
    views=frame.perspectives()
    if learn and (frame.source or not frame.event):
        if frame.event:
            candidate=frame.candidate(db,draft)
        else:
            # A standalone private choice has already settled. Learn once
            # before saving its current exposure, so its own replacement
            # does not invalidate the unrelated offered operation.
            candidate=replace(frame,scope="personal",source=frame.source or encode({})).candidate(db,draft)
            _delivery_cues(db,request,dict(revision=frame.revision,**_reflection_cues(db,draft)))
            draft=None
        if learn=="remember" and not candidate.get("topic") and json.loads(frame.source).get("apps"):
            candidate=dict(topic="Studio app",insight="Check the matching app again for current information.",
                           summary="",used=[],importance=1,parents=[],
                           terms=list(frame.source_terms),origins=json.loads(frame.source))
        # The model settled under the current private grant/source; this
        # local reflection neither asserts nor awaits an external delivery.
        key=digest(["reflection",request])
        _remember(db,key,frame.learning_scope,candidate,now)
        compact(db,now)
        if candidate.get("replaces") and db.execute(
                "SELECT 1 FROM agent_insights WHERE id=? AND prior=?",(key,candidate["replaces"])).fetchone():
            views=[k for k in views if k!=candidate["replaces"]]
    if frame.draft_context or not frame.source and (pin or bind_context):
        context=dict(scope="personal",revision=frame.revision,draft={},recall=(),check="",
                     context_only=_exposure(frame),perspectives=views)
        if pin:
            context["iteration_context"]=pin
        if direct:
            context["direct_observations"]=direct
        db.execute("INSERT OR IGNORE INTO agent_pending_insights(request,data,event) VALUES(?,?,0)",
                   (request,encode(context)))
        return
    if not frame.source:
        return
    candidate = {} if frame.event else frame.candidate(db,draft)
    # A source can be discarded during a later inference. Its earlier
    # checkpoint is absent from the current frame, but still underlies the
    # proposed lesson. Preserve the settled receipt and pins, not new prose.
    if (iteration and candidate.get("topic") and _pending_iteration_links(
            db,request,frame.scope,candidate.get("origins",{}),validate=True) is None):
        candidate=_draft_proof(candidate)
    observation_source=json.loads(frame.source).get("observations")
    if observation_source and not frame.event:
        # Observation lessons stay in the private local store. Only an
        # explicit chosen delivery cue can update the actor's style.
        from . import agent_observation_turn as attention
        if not attention.origins_current(db,observation_source):
            return
        context=dict(scope="personal",revision=frame.revision,draft=candidate,recall=(),check="",
                     observation_source=observation_source,perspectives=frame.perspectives())
        context.update(_reflection_cues(db,draft))
        db.execute("INSERT OR IGNORE INTO agent_pending_insights(request,data,event) VALUES(?,?,0)",
                   (request,encode(context)))
        return
    context = dict(scope=frame.scope, revision=frame.revision, draft=candidate,
                   recall=frame.recall, check=frame.check, exposure=_exposure(frame))
    if frame.event:
        context["source"]=json.loads(frame.source)
    if direct:
        context["direct_observations"]=direct
    if frame.recent_pins:
        context["local_records"]=_without_working_pad(dict(local_records=frame.recent_pins))["local_records"]
    if pin:
        context["iteration_context"]=pin
    context.update(_reflection_cues(db,draft))
    if views:
        context["perspectives"]=views
    if frame.event and app_lookup:
        # A tool pointer can be chosen only after the result. Keep the exact
        # source and locally matched fingerprints from this verified frame.
        pointers = {key: card["key"] for card in frame.cards if card.get("key")
                    for key in card["origins"].get("apps", {})}
        if pointers:
            context["pointers"] = pointers
    if frame.local_progress is not None:
        context["progress_check"] = digest(frame.local_progress)
    db.execute("INSERT OR IGNORE INTO agent_pending_insights(request,data,event) VALUES(?,?,?)",
               (request, encode(context), frame.event))


def pending_context_current(db, request,*,operational=False):
    """A deferred private decision keeps its proof until actual settlement."""
    saved=pending(db,request)
    return not saved or not ({"context_only","exposure"} & saved.keys()) or context_current(db,saved,operational=operational)


def pending_contexts_current(db, requests,*,operational=False):
    return all(pending_context_current(db,request,operational=operational) for request in requests)


def pending(db, request):
    if _present(db):
        row = db.execute("SELECT data FROM agent_pending_insights WHERE request=?", (request,)).fetchone()
        if row:
            return json.loads(row[0])


def _learned_lineage(db,draft,memo):
    """Keep source ancestry, not an old projection of an internal reflection.

    The original selection has already been checked. Ordinary aging may
    change its presentation without changing the experience the agent learned.
    """
    origins=json.loads(encode(draft["origins"]))
    parents=list(draft["parents"])
    records=origins.get("local_records",{})
    seen,converted=set(),set()
    while unseen:=next((key for key in records if key not in seen),None):
        seen.add(unseen)
        if unseen.startswith("reflection:"):
            key=unseen.removeprefix("reflection:")
            row=db.execute("SELECT origins FROM agent_insights WHERE id=? AND scope='personal'",(key,)).fetchone()
            if not row:
                return
            parents.append(key)
            _add_origins(origins,[dict(key=key,origins=json.loads(row[0]))])
        elif (":" not in unseen and agent_recall.record_source(db,unseen,records[unseen],memo)=="work"
                and (pin:=agent_recall.iteration_receipt(db,unseen,memo,experience=True))):
            # The same completed-work receipt is stable. Keep its original
            # source links instead of the exact old rendered work excerpt.
            step=db.execute("SELECT step FROM goals WHERE id=?",(unseen,)).fetchone()[0]
            lineage=iteration_context(db,unseen,step,memo=memo)
            if lineage is None:
                return
            _add_origins(origins,[dict(origins=dict(work=[unseen],iterations={unseen:pin})),
                                  *lineage["cards"]])
            parents.extend(card["key"] for card in lineage["cards"] if card.get("key"))
        else:
            continue
        converted.add(unseen)
    for key in converted:
        records.pop(key,None)
    if not records:
        origins.pop("local_records",None)
    return origins,list(dict.fromkeys(parents))


def _reflection_cues(db,draft):
    """Only the actor's actual optional selected native/ordinary reflection cues."""
    context={}
    if isinstance(draft,dict) and draft.get("feeling") in client_dialogue.FEELINGS:
        context["delivery"]=[draft["feeling"],owner(db)]
    if isinstance(draft,dict) and draft.get("performance") is not None:
        try:
            context["performance"]=[encode(client_dialogue.automatic_performance(draft["performance"])),owner(db)]
        except ValueError:
            pass
    return context


def _remember(db, key, scope, draft, now):
    """Consume a suggestion once. A repeated insight in the same context reinforces one row."""
    if scope!="personal":
        raise ValueError("A learned reflection belongs to the local actor.")
    hidden=_retired_reflections(db)
    for entry in draft.get("used", ()):
        if entry in hidden:
            continue
        row = db.execute("SELECT origins FROM agent_insights WHERE id=? AND scope=?",(entry,scope)).fetchone()
        if not row or not _valid(db,json.loads(row[0])):
            continue
        db.execute("""UPDATE agent_insights SET uses=uses+1,last_used=max(last_used,?)
                      WHERE id=? AND scope=?""", (now, entry, scope))
    memo={}
    if "topic" not in draft or not _valid(db, draft["origins"],memo):
        return
    lineage=_learned_lineage(db,draft,memo)
    if lineage is None:
        return
    origins,parents=lineage
    draft=dict(draft,origins=origins,parents=parents)
    if hidden.intersection(parents):
        return
    if parents and len(parents) != db.execute("""SELECT count(*) FROM agent_insights WHERE scope=?
        AND id IN (SELECT value FROM json_each(?))""", (scope, encode(parents))).fetchone()[0]:
        return
    topic, body = draft["topic"], draft["insight"]
    origins = encode(draft["origins"])
    # Independently learned conclusions can share normalized origins. Only
    # the same parent set reinforces one derivation; keep its link order.
    parent_set = set(parents)
    same = next((row for row in db.execute("""SELECT id,parents FROM agent_insights
        WHERE scope=? AND topic=? AND insight=? AND origins=?""", (scope, topic, body, origins))
        if set(json.loads(row["parents"])) == parent_set), None)
    if same:
        db.execute("UPDATE agent_insights SET last_used=max(last_used,?) WHERE id=?", (now,same[0]))
        return True
    terms = draft.get("terms") or sorted(_terms(topic + " " + body))[:36]
    work = draft["origins"].get("work", [])
    if work and (prior := _work(db, work[0])):
        # Keep local references to named topics even if the lesson is abstract.
        # Only the current question can match pairs from an earlier input.
        subject = _terms(" ".join(prior))
        if len(subject) > 1:
            terms = _merge_tags(subject,terms)
        links = _labels(prior[1][:1000]) - set(terms)
        terms = _merge_tags(links,terms)
    # A concurrent answer can already have changed this view. Keep the
    # confirmed reply but do not fork an older interpretation.
    previous = draft.get("replaces")
    if previous and (previous not in parents or not perspectives_current(db, scope, [previous])):
        return
    added = db.execute("""INSERT OR IGNORE INTO agent_insights(id,scope,topic,insight,summary,importance,created,last_used,uses,stage,origins,parents,terms,prior,revised)
        VALUES(?,?,?,?,?,?,?,?,?,0,?,?,?,?,0)""",
        (key, scope, topic, body, draft["summary"], draft["importance"], now, now, 0,
         origins, encode(parents), encode(terms), previous))
    if added.rowcount and previous:
        db.execute("UPDATE agent_insights SET revised=1 WHERE id=? AND scope=?", (previous,scope))
    return bool(added.rowcount)


def commit(db, request, now, *, accepted=True, iteration=None, explicit=False):
    data = pending(db, request)
    if data is None:
        return
    accepted=(accepted and pending_context_current(db,request)
              and pending_contexts_current(db,data.get("related_context",())))
    cues = [(request,data)]
    for related in data.get("related_context",()):
        row=db.execute("""DELETE FROM agent_pending_insights WHERE request=? AND checksum=''
            AND (event=0 OR event=(SELECT event FROM agent_pending_insights WHERE request=?))
            RETURNING data""", (related,request)).fetchone()
        if accepted and row:
            context=json.loads(row[0])
            if context["scope"]==data["scope"] and context["revision"]==data["revision"]:
                cues.append((related,context))
    db.execute("DELETE FROM agent_pending_insights WHERE request=?", (request,))
    if accepted and iteration and (pages:=data.get("observation_source")):
        # Local model observations/explicit remembering are already recorded
        # in the same paid private model receipt. No terminal disposition or
        # external effect is a condition on cognition; check current exact
        # source eligibility only for the pending context settlement.
        from . import agent_observation_turn as attention
        # A use-only choice reinforces only its still-current named reminder;
        # unlike a new synthesis it does not depend on the discarded page.
        accepted=not data["draft"].get("origins") or attention.origins_current(db,pages)
    elif accepted and iteration:
        # The own private model turn suggested a lesson. Link its recorded
        # answer here, independently of ordinary outcome/operation eligibility.
        step=db.execute("SELECT step FROM goals WHERE id=?", (iteration,)).fetchone()[0]
        if explicit:
            from . import agent_local
            identity=db.execute("SELECT identity FROM person").fetchone()[0]
            key=agent_recall.work_observation_id(iteration,step-1)
            pin=(agent_recall.iteration_receipt(db,iteration,experience=True,step=step-1)
                 if step>0 and request==agent_local.decision_key(identity,iteration,step-1) else None)
        else:
            key=iteration
            pin=agent_recall.iteration_receipt(db,iteration,experience=True)
        accepted=bool(pin)
        if accepted and (origins := data["draft"].get("origins")) is not None:
            if origins.get("work", [])[:1] != [iteration]:
                accepted = False
            else:
                lineage=iteration_context(db,iteration,step)
                accepted=bool(lineage is not None)
                if accepted:
                    origins.setdefault("iterations", {})[key] = pin
                    _add_origins(origins,lineage["cards"])
                    parents=data["draft"]["parents"]
                    data["draft"]["parents"]=list(dict.fromkeys([*parents,
                        *(c["key"] for c in lineage["cards"] if c.get("key"))]))
                    if (len(data["draft"]["parents"])>agent_history.MAX_REFERENCES or
                            len(origins.get("observations",{}))>OBSERVATION_PAGES or
                            any(len(v)>agent_history.MAX_REFERENCES for v in origins.values())):
                        # The terminal answer is still settled, but a derived
                        # lesson whose complete lineage does not fit is optional.
                        data["draft"]={}
    cfg = settings(db)
    if (accepted and cfg and cfg["revision"] == data["revision"]
            and _valid(db,dict(local_records=data.get("local_records",{})))
            and data["scope"] in ("personal", owner(db))
            and perspectives_current(db, data["scope"], data.get("perspectives"))):
        # Each cue uses its originating model turn. The existing row order
        # check makes the newest explicit cue win, including on a late receipt.
        for origin,context in cues:
            _delivery_cues(db,origin,context)
        if data["scope"]=="personal":
            learned = _remember(db,digest(["reflection",request]),"personal",data["draft"],now)
            compact(db,now)
            return bool(learned)
    return False


def _delivery_cues(db,request,data):
    if delivery := data.get("delivery"):
        # Keep only a category. A recovered receipt cannot revive an
        # expired feeling or overtake a newer observation.
        db.execute("""CREATE TABLE IF NOT EXISTS agent_delivery_style(
            id INTEGER PRIMARY KEY CHECK(id=1), feeling TEXT, seat TEXT,
            revision INTEGER, at INTEGER, turn INTEGER)""")
        db.execute("""INSERT INTO agent_delivery_style
            SELECT 1,?,?,?,r.started,r.rowid FROM agent_model_runs r JOIN person USING(actor)
            WHERE request_id=? AND r.state='completed'
            ON CONFLICT(id) DO UPDATE SET feeling=excluded.feeling, seat=excluded.seat,
            revision=excluded.revision, at=excluded.at, turn=excluded.turn
            WHERE excluded.turn>turn""", (*delivery, data["revision"], request))
    if style:=data.get("performance"):
        db.execute("""CREATE TABLE IF NOT EXISTS agent_performance_style(
            id INTEGER PRIMARY KEY CHECK(id=1),style TEXT,seat TEXT,revision INTEGER,turn INTEGER)""")
        db.execute("""INSERT INTO agent_performance_style SELECT 1,?,?,?,r.rowid FROM agent_model_runs r JOIN person USING(actor)
            WHERE request_id=? AND r.state='completed' ON CONFLICT(id)
            DO UPDATE SET style=excluded.style,seat=excluded.seat,revision=excluded.revision,turn=excluded.turn
            WHERE excluded.turn>turn""",(*style,data["revision"],request))
