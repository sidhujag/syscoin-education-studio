"""Durable compute choices and receipts shared across the hosted organization.

The model can request work, reuse a receipt, or reprioritize its subtree. Only
the dispatcher sees hosts and billing. All transitions use the workspace writer.
"""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import NamedTuple
import json
import os
import re

from . import cloud_tensor, org_benchmark, org_rpc_benchmark, org_store as store


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_compute_policy'").fetchone())


RENTED=("gpu","gpu-large","cpu-large")
_FIXTURES={org_benchmark.NAME:org_benchmark, org_rpc_benchmark.NAME:org_rpc_benchmark}

# Older workspaces are readable before their first write. A legacy completion
# with no worker is a cache hit with no reliable execution ID or finish time.
_FIELDS = {"execution_id":"INTEGER", "fresh":"INTEGER NOT NULL DEFAULT 0", "seed":"INTEGER",
           "inputs":"TEXT NOT NULL DEFAULT '[]'", "benchmark":"TEXT NOT NULL DEFAULT ''",
           "replication_of":"INTEGER", "image":"TEXT NOT NULL DEFAULT ''","code_commit":"TEXT"}


def install(db):
    if installed(db):
        if "runpod_key" not in policy(db).keys():
            db.execute("ALTER TABLE org_compute_policy ADD COLUMN runpod_key INTEGER DEFAULT 0")
            db.execute("ALTER TABLE org_compute_policy ADD COLUMN runpod_limit TEXT DEFAULT ''")
            db.execute("ALTER TABLE org_rentals ADD COLUMN provider TEXT DEFAULT 'clore'")
            db.execute("ALTER TABLE org_rentals ADD COLUMN reference TEXT DEFAULT ''")
            db.execute("ALTER TABLE org_rentals ADD COLUMN device TEXT DEFAULT 'gpu'")
        present={column[1] for column in db.execute("PRAGMA table_info(org_compute)")}
        for name,definition in _FIELDS.items():
            if name not in present:
                db.execute(f"ALTER TABLE org_compute ADD COLUMN {name} {definition}")
        if "execution_id" not in present:
            db.execute("UPDATE org_compute SET execution_id=id WHERE worker!=''")
        if not any(col[1]=="image" for col in db.execute("PRAGMA table_info(org_rentals)")):
            db.execute("ALTER TABLE org_rentals ADD COLUMN image TEXT NOT NULL DEFAULT ''")
        return
    for statement in (
        """CREATE TABLE org_compute_policy(id INTEGER PRIMARY KEY, revision INTEGER DEFAULT 0,
              runpod_key INTEGER DEFAULT 0, runpod_limit TEXT DEFAULT '',
              clore_key INTEGER DEFAULT 0, currency TEXT DEFAULT '', allowance TEXT DEFAULT '',
              retry INTEGER DEFAULT 0, issue TEXT DEFAULT '')""",
        "INSERT INTO org_compute_policy(id) VALUES(1)",
        """CREATE TABLE org_compute_hosts(slot TEXT PRIMARY KEY, revision INTEGER, seen INTEGER)""",
        """CREATE TABLE org_compute(id INTEGER PRIMARY KEY, actor TEXT NOT NULL, turn INTEGER UNIQUE,
              epoch INTEGER, policy INTEGER, created INTEGER, device TEXT, purpose TEXT, program TEXT,
              fingerprint TEXT, state TEXT, priority INTEGER DEFAULT 0, worker TEXT DEFAULT '',
              started INTEGER DEFAULT 0, deadline INTEGER DEFAULT 0, finished INTEGER DEFAULT 0,
              output TEXT DEFAULT '', feedback TEXT DEFAULT '', note INTEGER DEFAULT 0, """
              + ", ".join(f"{name} {definition}" for name,definition in _FIELDS.items()) + ")",
        "CREATE INDEX org_batch_schedule ON org_compute(state, device, priority, id)",
        "CREATE INDEX org_batch_hash ON org_compute(fingerprint, id)",
        """CREATE TABLE org_rentals(id INTEGER PRIMARY KEY, policy INTEGER, epoch INTEGER, job INTEGER,
              machine INTEGER, amount TEXT, currency TEXT, daily TEXT, started INTEGER, until INTEGER,
              state TEXT, last_seen INTEGER DEFAULT 0, verifier TEXT UNIQUE,
              provider TEXT DEFAULT 'clore', reference TEXT DEFAULT '', device TEXT DEFAULT 'gpu',
              image TEXT NOT NULL DEFAULT '')"""):
        db.execute(statement)


def policy(db):
    return db.execute("SELECT * FROM org_compute_policy WHERE id=1").fetchone()


def _machines(db,now):
    return db.execute("SELECT count(*) FROM org_compute_hosts WHERE seen>? AND seen<=?", (now-90,now)).fetchone()[0]


def _available(db,row):
    # Withdrawal of the original note removes every alias from future evidence.
    return not row["note"] or bool(db.execute("""SELECT 1 FROM org_notes WHERE id=?
        AND superseded_by IS NULL AND withdrawn_at IS NULL""",(row["note"],)).fetchone())


def _receipt(db,row):
    row=dict(row)
    if not _available(db,row):
        return None
    receipt = {field:row[field] for field in
               ("id","actor","device","purpose","state","created","started","finished","feedback","priority")}
    reused=row["state"]=="completed" and not row["worker"]
    execution=row["id"] if row["worker"] else row.get("execution_id")
    origin=row
    if reused and not execution:
        receipt.update(started=None,finished=None)
    if reused and execution:
        original=db.execute("SELECT * FROM org_compute WHERE id=? AND worker!=''",(execution,)).fetchone()
        if not original or not _available(db,original):
            return None
        origin=dict(original)
    inputs=json.loads(origin.get("inputs","[]"))
    seed=origin.get("seed")
    benchmark=origin.get("benchmark","")
    device=origin["device"]
    environment=dict(device=device,runner="vector-float32" if device in RENTED else "offline-python",
                     image=origin.get("image") or None)
    if device in RENTED:
        seeds=[step[2] for step in json.loads(origin["program"]) if step[0] in ("normal","uniform")]
        receipt["seeds"]=seeds
        if len(seeds)==1:
            seed=seeds[0]
    # Public numeric inputs can be embedded in the program or explicitly bound.
    # The hash of the dispatched bytes always covers both.
    code=sha256(origin["program"].encode()).hexdigest()
    bound=store.compact([benchmark,seed,inputs]) if device=="cpu" and (inputs or seed is not None) else ""
    receipt.update(execution_id=execution,execution_actor=origin["actor"] if execution else None,
                   reused=reused,fresh=bool(row.get("fresh")),replication_of=origin.get("replication_of"),
                   seed=seed,inputs=inputs,benchmark=benchmark,environment=environment,
                   code_sha256=code,code_commit=origin.get("code_commit"),
                   input_sha256=sha256(bound.encode()).hexdigest() if bound else code,
                   ready_at=receipt["finished"] or None,cents=None,artifact_sha256=None,
                   metric="numeric result",unit="number",outcome="unscored",samples=0,successes=None)
    if origin.get("replication_of") and origin["worker"]:
        previous=db.execute("SELECT worker FROM org_compute WHERE id=?",(origin["replication_of"],)).fetchone()
        receipt["same_worker"]=bool(previous and previous[0]==origin["worker"])
    if benchmark==org_benchmark.NAME:
        receipt.update(metric="lookup speedup",unit="x",target=inputs[0])
    elif benchmark==org_rpc_benchmark.NAME:
        receipt.update(org_rpc_benchmark.describe(inputs[0]))
    if row["output"]:
        # Validated, finite vectors are already bounded by exchange. Keep the
        # canonical string so browser number parsing cannot round large ints.
        receipt["output"] = row["output"]
    if execution and row["state"]=="completed":
        receipt.update(samples=1,artifact_sha256=sha256(row["output"].encode()).hexdigest())
        if benchmark in _FIXTURES:
            result=_FIXTURES[benchmark].measure(json.loads(row["output"]),seed,inputs[0])
            for key in ("python","architecture"):
                environment[key]=result.pop(key)
            receipt.update(result)
        if reused:
            receipt.update(samples=0,successes=0 if receipt["successes"] is not None else None)
    return receipt


def evidence(db,job_id):
    """One public numeric receipt. Never return submitted code or host identities."""
    if type(job_id) is not int or not 0<job_id<2**63 or not installed(db):
        return None
    row=db.execute("SELECT * FROM org_compute WHERE id=?",(job_id,)).fetchone()
    return _receipt(db,row) if row else None


def distinct_evidence(db,job_ids):
    """Resolve aliases to completed observations without counting a reused request twice."""
    results={}
    for key in job_ids:
        result=evidence(db,key)
        if not result or result["state"]!="completed" or not (origin:=result["execution_id"]):
            continue
        if origin not in results:
            results[origin]=evidence(db,origin) if result["reused"] else result
    return list(results.values())


def _receipts(db,rows):
    return [result for row in rows if (result:=_receipt(db,row))]


def overview(db, now):
    if not installed(db):
        return dict(revision=0,enabled=False,hosts=0,currency="",allowance="",issue="",jobs=[],leases=[])
    plan = policy(db)
    extended="runpod_key" in plan.keys()
    jobs=_receipts(db,db.execute("SELECT * FROM org_compute ORDER BY id DESC LIMIT 20"))
    # Browser JSON decoders round integers outside the safe range. Only the
    # owner projection uses decimal strings. The worker and digest keep numbers.
    for job in jobs:
        job["inputs"]=[str(n) if type(n) is int and abs(n)>=2**53 else n for n in job["inputs"]]
    details="provider,reference,device," if extended else "'clore' AS provider,'gpu' AS device,"
    return dict(runpod=bool(extended and plan["runpod_key"]),runpod_limit=plan["runpod_limit"] if extended else "",
                revision=plan["revision"],enabled=bool(plan["clore_key"]),hosts=_machines(db,now),
                currency=plan["currency"],allowance=plan["allowance"],issue=plan["issue"],
                jobs=jobs,
                leases=[dict(row) for row in db.execute(f"""SELECT {details}id,job,machine,amount,currency,daily,started,
                    until,last_seen,CASE WHEN until<=? THEN 'window ended' ELSE state END AS state
                    FROM org_rentals ORDER BY id DESC LIMIT 10""",(now,))])


def _managed(db,who,actor):
    if who["id"]==actor or who["rank"]=="coordinator":
        return True
    if who["rank"]=="staff":
        return False
    row = store.member(db,actor,active=False)
    visited = set()
    while row["parent_id"] and row["id"] not in visited:
        if row["parent_id"] == who["id"]:
            return True
        visited.add(row["id"])
        row = store.member(db,row["parent_id"],active=False)
    return False


def attach(db,who,now,context,schema):
    if not installed(db):
        return ""
    from . import org_brain,org_fleet
    servers=org_fleet.inventory(db,now)
    plan = policy(db)
    pod = "runpod_key" in plan.keys() and bool(plan["runpod_key"])
    gpu = bool(plan["clore_key"]) or pod
    cpu = bool(_machines(db,now))
    own = db.execute("SELECT * FROM org_compute WHERE actor=? ORDER BY id DESC LIMIT 3",(who["id"],)).fetchall()
    if not gpu and not cpu and not own and not servers:
        return ""
    recent = db.execute("""SELECT * FROM org_compute
        ORDER BY (state IN ('running','queued')) DESC,id DESC LIMIT 8""").fetchall()
    shared = _receipts(db,{r["id"]:r for r in [*own,*recent]}.values())
    context["compute_pool"] = {
        "revision":plan["revision"], "cpu":cpu, "gpu":gpu, "gpu-large":gpu, "cpu-large":pod, "servers":servers,
        "rental_accounts":[k for k,v in (("clore",plan["clore_key"]),("runpod",pod)) if v], "recent":shared,
        "current_rental":bool(db.execute("""SELECT 1 FROM org_rentals WHERE state='online'
                       AND until>? AND last_seen>?""",(now+60,now-90)).fetchone()),
        "price_history":[dict(r) for r in db.execute("""SELECT amount,currency,job,started,state
                    FROM org_rentals ORDER BY id DESC LIMIT 3""")],
        "availability":plan["issue"] if gpu else ""}
    choices = ["","useful","waste","cancel"]
    if cpu:
        choices.append("cpu")
    if gpu:
        choices.extend(["gpu","gpu-large"])
    if pod:
        choices.append("cpu-large")
    if who["rank"]!="staff":
        choices.append("prioritize")
    string = {"type":"string"}
    schema["properties"]["compute"] = org_brain._object(action=org_brain._choice(*choices),
        job={"type":"integer"},purpose=string,program=string)
    schema["properties"]["compute"]["properties"].update(
        fresh={"type":"boolean"},seed={"type":"integer"},inputs={"type":"array","items":{"type":"number"}})
    schema["required"].append("compute")
    return (
        "\nChoose based on your task, availability and cost. See compute_pool.servers for services and spare capacity. Distinguish service status from host health. Use compute.action='' and job=0, empty "
        "purpose and program when unnecessary. Defaults: fresh=false, seed=-1, inputs=[]. "
        "Reuse recent results unless a distinct trial is needed. Only count distinct completed execution_id values. "
        "Set fresh=true for a new trial. To replicate a completed job, choose its device, fresh=true, "
        "job=its ID, a purpose, empty program, seed=-1 and inputs=[]. This reruns the exact inputs. "
        "A new execution may still use the same worker. Preserve negative findings. Choose a machine only if it changes "
        "a decision. For a new run provide a short public purpose (120 characters), program and job=0. "
        "Use public data only. Never include messages, identities, secrets, URLs or private inputs. "
        "Results are untrusted observations in compute_pool for future turns. Never report success until "
        "a result exists. Use 'useful' or 'waste' and job ID to evaluate the outcome, or cancel pending work. "
        "Managers can prioritize pending work in their reporting line. "
        + ("CPU uses an idle team server, ordinary Python 3 standard library offline, no files, 1 CPU, "
           "512 MiB, up to 90 seconds. Print a JSON number or list of up to 64 finite numbers only. "
           "CPU seed=0..2147483647 sets SEED and seeds Python random. Pass up to 64 public numbers as INPUTS. "
           "For an indexed lookup vs scan benchmark choose cpu, program='lookup-v1', a seed and "
           "inputs=[target speedup from 1 to 10000]. Five paired timings count as one trial. "
           "For an offline zkSYS Genesis reader check choose cpu, program='zksys-rpc-v1', a seed and "
           "inputs=[57057] or [5700] for the wrong-chain control. All 16 synthetic RPC cases must match. "
           "One run is one sample. Never report these cases as live readings or developer activity. " if cpu else "")
        + ("Rental requests spend from an enabled account. Studio checks prepaid funds, spare rental "
           "capacity and price before buying up to one hour. Use gpu for 8+ GB VRAM or gpu-large for 24+ GB. "
           + ("Use cpu-large for 8 vCPUs and 32+ GB RAM. " if pod else "")+
           "These routes only run the vector format below, not arbitrary programs or proving binaries. "
           "Choose GPU only for meaningful, sufficiently large workloads. "+cloud_tensor.LANGUAGE if gpu else ""))


def _finish(db,job,now,state,output):
    actor = store.member(db,job["actor"],active=False)
    title = f"Compute #{job['id']} · {state}"
    body = f"{job['purpose']} — {output}"
    if state=="completed" and job["benchmark"] in _FIXTURES:
        setting=json.loads(job["inputs"])[0]
        measured=_FIXTURES[job["benchmark"]].measure(json.loads(output),job["seed"],setting)
        title+=f" · {measured['outcome']}"
        if job["benchmark"]==org_rpc_benchmark.NAME:
            score=(f"offline chain setting {setting}, {measured['value']}/{measured['target']} "
                   "synthetic RPC cases matched")
            if measured["failed_cases"]:
                score+=", missed "+", ".join(measured["failed_cases"])
        else:
            score=f"measured {measured['value']}× against {measured['target']}× target"
        body=f"{job['benchmark']} seed {job['seed']}, {score}. "+body
    db.execute("UPDATE org_compute SET state=?,finished=?,output=? WHERE id=?",(state,now,output,job["id"]))
    store.event(db, now, job["actor"], "compute", title, body)
    # Relevance-based personal recall survives across other sessions and conversations.
    if actor["active"]:
        note = store.remember(db,now,actor["id"],"personal",actor,"note",title,body,"Compute receipt")
        db.execute("UPDATE org_compute SET note=? WHERE id=?",(note,job["id"]))
        if store.settings(db)["enabled"]:
            db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,actor["id"]))


def _reuse(db,ident,actor,now,prior):
    """A request may cite one original worker result. It is never a second observation."""
    db.execute("""UPDATE org_compute SET state='completed',execution_id=?,started=?,finished=?,
                  output=?,note=?,image=? WHERE id=?""",
               (prior["id"],prior["started"],prior["finished"],prior["output"],
                prior["note"] if prior["actor"]==actor else 0,prior["image"],ident))
    store.event(db,now,actor,"compute",f"Compute #{ident} reused execution #{prior['id']}",
                "No new run. The original result and time are unchanged.")
    if store.settings(db)["enabled"]:
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,actor))


def _prepare(action, source):
    if action in RENTED:
        graph=json.loads(source)
        cloud_tensor.validate(graph)
        return store.compact(graph)
    import ast
    ast.parse(source,mode="exec")
    return source


def _experiment(db,pool,choice):
    action,ref=choice["action"],choice["job"]
    fresh=choice.get("fresh",False)
    seed=store.integer(choice.get("seed",-1),-1,2**31-1,"seed")
    inputs=choice.get("inputs",[])
    if (type(fresh) is not bool or type(inputs) is not list or len(inputs)>64
            or not all(map(cloud_tensor.number,inputs))):
        raise ValueError()
    if ref:
        if (not fresh or seed!=-1 or inputs or choice["program"] or
                not any(item["id"]==ref for item in pool["recent"])):
            raise ValueError()
        prior=evidence(db,ref)
        if (not prior or prior["state"]!="completed" or not prior["execution_id"]
                or prior["device"]!=action):
            raise ValueError()
        origin=db.execute("SELECT * FROM org_compute WHERE id=?",(prior["execution_id"],)).fetchone()
        return (origin["program"],True,origin["seed"],origin["inputs"],origin["benchmark"],
                origin["id"],origin["code_commit"])
    source=store.clean(choice["program"],6000,"program")
    seed=None if seed<0 else seed
    benchmark=""
    commit=None
    if action in RENTED:
        if seed is not None or inputs:
            raise ValueError()  # Vector graphs carry their own seeds and values.
    elif source in _FIXTURES:
        if len(inputs)!=1:
            raise ValueError()
        benchmark=source
        if benchmark==org_benchmark.NAME:
            if not 1<=inputs[0]<=10000:
                raise ValueError()
            source=org_benchmark.source(seed)
        else:
            source=org_rpc_benchmark.source(seed,inputs[0])
        # Only the built-in fixtures come from the Studio checkout. Never
        # attribute an arbitrary member's program to the deployment commit.
        revision=os.getenv("VERCEL_GIT_COMMIT_SHA","")
        if re.fullmatch(r"[0-9a-f]{40}",revision):
            commit=revision
    elif seed is not None or inputs:
        prefix=f"SEED={seed}\nINPUTS={store.compact(inputs)}\n"
        if seed is not None:
            prefix+="import random\nrandom.seed(SEED)\n"
        source=prefix+source
    if len(source.encode())>6000:
        raise ValueError()
    program=_prepare(action,source)
    return program,fresh,seed,store.compact(inputs),benchmark,None,commit


class Receipt(NamedTuple):
    state: str
    detail: str = ""
    job: int | None = None


def stage(db, who, key, now, context, choice):
    """The numeric API returns an ID only when a new job record was created."""
    return admit(db,who,key,now,context,choice).job


def admit(db, who, key, now, context, choice):
    if not choice or not choice["action"]:
        return Receipt("idle")
    install(db)
    actor = who["id"]
    def held(reason):
        store.event(db,now,actor,"returned","Compute request held",reason)
        return Receipt("held",reason)
    action,ref = choice["action"],choice["job"]
    pool = context.get("compute_pool",{})
    plan = policy(db)
    if plan["revision"]!=pool.get("revision"):
        return held("Shared compute settings changed. No job was changed or started.")
    if action in ("prioritize","cancel","useful","waste"):
        if not any(r["id"]==ref for r in pool["recent"]):
            return held("The requested job is no longer available.")
        job=db.execute("SELECT * FROM org_compute WHERE id=?", (ref,)).fetchone()
        if not job or not _managed(db,who,job["actor"]):
            return held("That job cannot be changed from here.")
        if action=="cancel" and job["state"]=="queued":
            _finish(db,job,now,"cancelled","Withdrawn before execution.")
        elif action=="prioritize" and who["rank"]!="staff" and job["state"]=="queued":
            db.execute("UPDATE org_compute SET priority=1 WHERE id=?",(ref,))
        elif action in ("useful","waste") and job["state"] in ("completed","failed"):
            db.execute("UPDATE org_compute SET feedback=? WHERE id=?",(action,ref))
        else:
            return held("This change no longer applies to that job.")
        return Receipt("updated")
    if action not in ("cpu",*RENTED) or type(ref) is not int or not pool.get(action):
        return held("The requested compute is unavailable. No job started.")
    try:
        purpose=store.clean(choice["purpose"],120,"public purpose")
        program,fresh,seed,inputs,benchmark,replica,commit=_experiment(db,pool,choice)
        if len(program.encode())>6000 or re.search(r'(?i)https?://|[\w.-]+@[\w.-]+',program+purpose):
            raise ValueError()
    except (SyntaxError,ValueError,TypeError,RecursionError,OverflowError):
        return held("No job started. Check the public program, format and size.")
    identity=action+":"+program
    if seed is not None or inputs!="[]" or benchmark:
        identity=store.compact([action,program,seed,inputs,benchmark])
    digest=sha256(identity.encode()).hexdigest()
    ctl=store.settings(db)
    if db.execute("SELECT 1 FROM org_compute WHERE turn=?",(key,)).fetchone():
        return Receipt("existing","This request already has a job. No new run started.")
    # A worker may not have polled since a deadline or withdrawal. Only join a
    # job still eligible in this same transaction, including after a restart.
    expire(db,now)
    prior=db.execute("""SELECT * FROM org_compute WHERE fingerprint=? AND
        state IN ('running','queued') AND epoch=? ORDER BY id DESC LIMIT 1""",
        (digest,ctl["epoch"])).fetchone()
    if prior:
        store.event(db,now,actor,"returned","Compute already underway",f"Follow job #{prior['id']} for the result.")
        return Receipt("existing",f"Job #{prior['id']} is already underway. No new run started.")
    prior=None if fresh else db.execute("""SELECT * FROM org_compute WHERE fingerprint=? AND worker!=''
        AND state='completed' AND finished>? AND finished<=? ORDER BY finished DESC,id DESC LIMIT 1""",
        (digest,now-store.DAY,now)).fetchone()
    ident=db.execute("""INSERT INTO org_compute
        (actor,turn,epoch,policy,created,device,purpose,program,fingerprint,state,
         fresh,seed,inputs,benchmark,replication_of,code_commit)
        VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?,?)""",
        (actor,key,ctl["epoch"],plan["revision"],now,action,purpose,program,digest,
         int(fresh),seed,inputs,benchmark,replica,commit)).lastrowid
    from . import org_expenses
    org_expenses.bind(db,now,f"compute:{ident}","compute",actor,parent_ref=f"turn:{key}")
    if prior and _available(db,prior):
        _reuse(db,ident,actor,now,prior)
        return Receipt("reused",f"Job #{ident} reused execution #{prior['id']}. No new run started.",ident)
    store.event(db,now,actor,"compute",f"Compute #{ident} queued",purpose)
    return Receipt("queued",job=ident)


def retired(db,actor,now):
    """Drop unclaimed work. A host already computing may still return a receipt."""
    if installed(db):
        for job in db.execute("SELECT * FROM org_compute WHERE actor=? AND state='queued'",(actor,)).fetchall():
            _finish(db,job,now,"cancelled","Withdrawn before execution.")


def expire(db,now):
    if not installed(db):
        return
    install(db)
    ctl=store.settings(db)
    rev=policy(db)["revision"]
    stale=db.execute("""SELECT * FROM org_compute WHERE
        (state='queued' AND (created<=? OR epoch!=? OR policy!=? OR ?=0 OR
          NOT EXISTS(SELECT 1 FROM org_members WHERE id=actor AND active=1)
          OR (replication_of IS NOT NULL AND NOT EXISTS(
              SELECT 1 FROM org_compute original LEFT JOIN org_notes n ON original.note=n.id
              WHERE original.id=org_compute.replication_of AND original.state='completed'
                AND (original.note=0 OR (n.id IS NOT NULL AND n.withdrawn_at IS NULL
                                         AND n.superseded_by IS NULL))))))
        OR (state='running' AND deadline<=?)""",(now-1800,ctl["epoch"],rev,ctl["enabled"],now)).fetchall()
    for job in stale:
        _finish(db,job,now,"cancelled" if job["state"]=="queued" else "unknown",
                "Request expired or withdrawn." if job["state"]=="queued" else "No result confirmed. Check before repeating.")


def pending(db,device):
    return db.execute("""SELECT * FROM org_compute WHERE state='queued' AND device=?
        ORDER BY priority DESC, id LIMIT 1""",(device,)).fetchone()


def _result_number(token):
    """Keep ordinary float receipts stable without rounding a finer reported decimal."""
    try:
        exact=Decimal(token)
    except InvalidOperation:
        raise ValueError("Invalid decimal result.") from None
    if not exact.is_finite() or exact.copy_abs()>10**24:
        raise ValueError("Expected finite numeric results.")
    value=float(exact)
    return value if Decimal(str(value))==exact else exact


def exchange(db,now,worker,device,data,*,accept=True,image=""):
    """A worker may only finish its own live claim and never receives private context."""
    if not worker or device not in ("cpu",*RENTED):
        raise PermissionError()
    expire(db,now)
    if data:
        if (set(data)!={"job","output"} or type(data["job"]) is not int or
                not isinstance(data["output"],str) or len(data["output"])>2200):
            raise ValueError("Invalid result.")
        job=db.execute("SELECT * FROM org_compute WHERE id=? AND worker=? AND device=?",
                       (data["job"],worker,device)).fetchone()
        if not job:
            raise PermissionError()
        if job["state"]=="unknown" and job["deadline"]<=now:
            # A late delivery is still paired. Keep the expired receipt and
            # discard the result without reassigning the task or losing the host.
            return {"ok":True,"expired":True}
        output=data["output"]
        if output!="failed":
            numbers=json.loads(output,parse_float=_result_number)
            if not isinstance(numbers,list):
                numbers=[numbers]
            if (not 1<=len(numbers)<=64 or not all(type(n) is Decimal or cloud_tensor.number(n) for n in numbers)
                    or (device in RENTED and len(numbers)!=cloud_tensor.validate(json.loads(job["program"])))):
                raise ValueError("Expected finite numeric results.")
            # Only validated JSON numbers reach this canonical numeric vector.
            output="["+",".join(map(str,numbers))+"]"
            if len(output)>2200:
                raise ValueError("Invalid result.")
        if job["state"]=="running":
            _finish(db,job,now,"failed" if output=="failed" else "completed",output)
        elif job["output"]!=output:
            raise PermissionError()
        return {"ok":True}
    if not accept:
        return {"stop":True}
    if db.execute("SELECT 1 FROM org_compute WHERE worker=? AND state='running'",(worker,)).fetchone():
        return {"ok":True}
    job=pending(db,device)
    if not job:
        return {"ok":True}
    db.execute("""UPDATE org_compute SET state='running',execution_id=id,worker=?,started=?,deadline=?,image=?
                  WHERE id=?""",(worker,now,now+(300 if device in RENTED else 150),image,job["id"]))
    return {"ok":True,"job":job["id"],"program":job["program"]}
