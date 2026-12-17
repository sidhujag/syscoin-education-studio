"""Evidence for managed assignments. Only public execution facts cross the task boundary."""

from hashlib import sha256
import json
import re
from unicodedata import normalize
from urllib.parse import urlsplit

from . import org_compute, org_knowledge, org_store as store


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_provenance(
        job INTEGER PRIMARY KEY REFERENCES org_task_tests(job), declared INTEGER NOT NULL,
        observed TEXT NOT NULL DEFAULT '{}', credit TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_runs(
        job INTEGER NOT NULL REFERENCES org_task_tests(job), request INTEGER NOT NULL,
        execution INTEGER NOT NULL, source_note INTEGER NOT NULL, digest TEXT NOT NULL,
        PRIMARY KEY(job,request), UNIQUE(job,execution)) WITHOUT ROWID""")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_task_provenance'").fetchone())


def _digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def key(text):
    return " ".join(normalize("NFKC",text).casefold().split())


def recent(context):
    return {r["id"]:r for r in context.get("compute_pool",{}).get("recent",())
            if r["state"]=="completed"}


def _facts(row):
    # A cache alias can cite its original, but cannot add a sample. Feedback
    # and priority are mutable annotations, not part of the observation.
    return {k:row.get(k) for k in ("execution_id","code_sha256","code_commit","input_sha256",
            "artifact_sha256","seed","environment","finished","output","replication_of")}


def _resolve(db,requests,offered=None):
    if not requests:
        return []
    if not org_compute.installed(db):
        return
    executions=org_compute.distinct_evidence(db,requests)
    if len(executions)!=len(requests):
        return
    pins=[]
    for request,run in zip(requests,executions,strict=True):
        if not run or run["state"]!="completed" or run["samples"]!=1 or not run["artifact_sha256"]:
            return
        facts=_facts(run)
        if offered is not None and (request not in offered or _facts(offered[request])!=facts):
            return
        if request!=run["id"]:
            alias=org_compute.evidence(db,request)
            if not alias or _facts(alias)!=facts:
                return
        origin=db.execute("SELECT note FROM org_compute WHERE id=? AND worker!=''",(run["id"],)).fetchone()
        if not origin or not origin[0]:
            return
        pins.append((request,run["id"],origin[0],_digest(facts)))
    return pins


def prepare(db,context,choice):
    offered=recent(context)
    # A retry may outlive the recent-runs carousel. Only its own manager's
    # still-current, exact mandate can restore those already-bound facts.
    if choice.get("followup"):
        for item in context.get("quality_followup",()):
            if item["task_id"]==choice["followup"]:
                offered.update({run["request_id"]:run for run in item.get("compute_trials",())})
    requests=choice.get("evidence_jobs",[])
    if (not isinstance(requests,list) or len(requests)>8 or any(type(i) is not int or i not in offered for i in requests)
            or (pins:=_resolve(db,requests,offered)) is None):
        raise store.Conflict("Choose distinct, completed compute trials that are still available.")
    # Older callers cannot distinguish unbound compute claims from unrelated
    # work. Return their result for inspection without granting experience.
    return not offered or "evidence_jobs" in choice,pins


def plan(db,job,binding):
    install(db)
    declared,pins=binding
    db.execute("INSERT INTO org_task_provenance(job,declared) VALUES(?,?)",(job,declared))
    db.executemany("INSERT INTO org_task_runs VALUES(?,?,?,?,?)",((job,*pin) for pin in pins))
    if pins:
        # Level and assignment queries read many members at once. Invalidate
        # their indexed proof on mutation instead of decoding every trial on
        # each roster read. Feedback and priorities do not change the result.
        immutable="state,worker,execution_id,note,program,device,output,seed,inputs,benchmark,image,code_commit,finished,replication_of"
        altered=" OR ".join(f"OLD.{name} IS NOT NEW.{name}" for name in immutable.split(","))
        for name,clause in (("removed","DELETE"),("changed","UPDATE OF "+immutable)):
            condition=" WHEN "+altered if name=="changed" else ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS org_trial_{name} AFTER {clause}
                ON org_compute{condition} BEGIN
                UPDATE org_task_runs SET digest='' WHERE execution=OLD.id OR request=OLD.id;
                END""")


def _pins(db,job):
    if not installed(db):
        return []
    return [tuple(r) for r in db.execute("""SELECT request,execution,source_note,digest FROM org_task_runs
        WHERE job=? ORDER BY request""",(job,))]


def current(db,job):
    pins=_pins(db,job)
    return not pins or pins==_resolve(db,[r[0] for r in pins])


def link(db,job,note):
    # Source IDs are only revocation edges. Never expose another member's personal notebook.
    org_knowledge.depends_on(db,note,[r[2] for r in _pins(db,job)])


def trials(db,job):
    data=[]
    for request,execution,_,_ in _pins(db,job):
        run=org_compute.evidence(db,execution)
        if run:
            data.append(dict(request_id=request,reused=request!=execution,same_worker=run.get("same_worker"),
                             **_facts(run)))
    return data


_LINE=re.compile(r"^[ \t]*\[([1-9][0-9]*) (yes|no|unknown)\][ \t]+([^\r\n]+)",re.M)
_URL=re.compile(r'https://[^\s<>"\]]+')


def findings(text):
    lines={}
    for line in _LINE.finditer(text):
        index=line[1]
        lines[index]=None if index in lines else line
    return lines


def bound(line,targets,index):
    """The numbered finding must actually name that exact subject first."""
    body=key(line[3])
    names=[key(t["subject"]) for t in targets]
    # Full names win over a shorter name with the same initial words.
    choices=[s for s in names if body.startswith(s) and re.match(r"^(?:[.:;,—–]? |[。、])",body[len(s):])]
    if not choices or max(choices,key=len)!=names[index-1]:
        return False
    rest=body[len(names[index-1]):]
    return substantive(rest)


def substantive(text):
    return any(c.isalnum() for c in _URL.sub("",text))


def _url(value):
    if not isinstance(value,str) or not value.startswith("https://") or len(value)>2048:
        return
    try:
        parsed=urlsplit(value)
        if parsed.hostname and parsed.username is None and not any(c.isspace() for c in value):
            return value
    except ValueError:
        return


def _citation(line,opened):
    if not opened:
        return
    for found in _URL.finditer(line[3]):
        raw=found[0]
        for candidate in (raw,raw.rstrip(".,);")):
            if candidate in opened:
                return line.start(3)+found.start(),len(candidate)


def observed(session,turns,items,answer,targets,*,web):
    """Measure observations within completed turns of this exact session.

    A successful search query has no URL in the SDK. Only completed opens
    or finds can attest a URL. Keep offsets and helper test numbers, never
    raw helper messages, query strings or provider identifiers.
    """
    completed={t.id:t.subagent_id for t in turns if t.session_id==session and t.status=="completed" and t.id}
    opened={}
    helpers={}
    for item in items:
        tid=getattr(item,"turn_id",None)
        if tid not in completed or getattr(item,"status",None)!="completed":
            continue
        actor=completed[tid]
        if item.type=="web_search_call":
            action=getattr(item,"action",None)
            if (getattr(action,"type",None) in ("open_page","find_in_page")
                    and (url:=_url(getattr(action,"url",None)))):
                opened.setdefault(actor,set()).add(url)
        elif (actor and item.type=="message" and item.role=="assistant"
              and item.phase in ("final_answer",None) and item.output_text.strip()):
            helpers.setdefault(actor,item.output_text)
    if not targets:
        return {}
    answer=answer.strip() # same normalization as store.clean at commit
    lines=findings(answer)
    pages=set().union(*opened.values())
    sources=[]
    for i in range(1,len(targets)+1):
        line=lines.get(str(i))
        if line and bound(line,targets,i) and (match:=_citation(line,pages)):
            sources.append(dict(target=i,start=match[0],length=match[1]))
    independent=[]
    seen={key(answer)}
    for actor,text in helpers.items():
        if key(text) in seen:
            continue
        seen.add(key(text))
        claims=findings(text)
        supported=[]
        for i in range(1,len(targets)+1):
            entry=claims.get(str(i))
            root=lines.get(str(i))
            if (entry and root and entry[2]==root[2] and entry[2]!="unknown" and bound(entry,targets,i)
                    and (not web or _citation(entry,opened.get(actor)))):
                supported.append(i)
        if supported:
            independent.append(supported)
    return dict(opened=sources,helper_tests=independent[:8],binding=_digest([answer,targets]))


def save(db,job,receipt):
    if receipt and installed(db):
        db.execute("UPDATE org_task_provenance SET observed=? WHERE job=?",(store.compact(receipt),job))


def review_packet(db,row):
    job=row["id"]
    record=(db.execute("SELECT declared,observed FROM org_task_provenance WHERE job=?",(job,)).fetchone()
            if installed(db) else None)
    facts=json.loads(record["observed"]) if record else {}
    if facts.get("binding")!=_digest([row["answer"],json.loads(row["targets"])]):
        facts={} # stale offsets or a revised test cannot prove the current answer
    packet={}
    if not record or not record["declared"]:
        packet["unbound_evidence"]=True
    if runs:=trials(db,job):
        packet["compute_trials"]=runs
    if row["hosted"]:
        if row["kind"]=="research":
            packet["opened_sources"]=facts.get("opened",[])
        if row["helpers"]:
            packet["helper_tests"]=facts.get("helper_tests",[])
    # Corrections can change both the number of subjects and what would
    # satisfy them. Never infer an amended scoring contract from prose.
    events=list(db.execute("""SELECT s.event,s.state,e.created_at,e.member_id,e.body
        FROM org_steers s JOIN org_events e ON e.id=s.event WHERE s.job=? AND s.state!='cancelled'
        ORDER BY s.event DESC LIMIT 5""",(job,)))
    if events:
        packet["superseded"]=True
        packet["directions"]=[dict(event=r["event"],at=r["created_at"],state=r["state"],
            sender=r["member_id"],**({"text":r["body"]} if r["state"]=="accepted" else {}))
            for r in reversed(events[:4])]
        if len(events)>4:
            packet["earlier_directions"]=True
    return packet


def satisfied(item):
    if item.get("unbound_evidence") or item.get("superseded"):
        return False
    if "helper_tests" in item and len(item["helper_tests"])<item["requested_helpers"]:
        return False
    if "opened_sources" in item:
        return [e["target"] for e in item["opened_sources"]]==list(range(1,len(item["targets"])+1))
    return True


def credit(db,item):
    """A repeated answer to identical tests cannot become a second experience."""
    fingerprint=_digest([item["targets"],key(item["result"]),
                         sorted(r["execution_id"] for r in item.get("compute_trials",[]))])
    if db.execute("""SELECT 1 FROM org_task_provenance p JOIN org_sessions s ON s.id=p.job
        JOIN org_notes n ON s.note=n.id WHERE p.credit=? AND s.actor=? AND n.withdrawn_at IS NULL
        AND n.superseded_by IS NULL""",(fingerprint,item["author"])).fetchone():
        return False
    db.execute("UPDATE org_task_provenance SET credit=? WHERE job=?",(fingerprint,item["task_id"]))
    return True
