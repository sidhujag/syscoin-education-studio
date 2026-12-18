"""Prepaid Clore and Runpod dispatch. Persist uncertainty before the single create_order POST."""
from contextlib import closing
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
from http.client import HTTPSConnection
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

from . import cloud_runpod, cloud_tensor, cloud_resources as inventory, org_compute as jobs, org_runtime, org_store as store


_IMAGE = "pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime"
_FEES = {"usd":"0.10","clore":"0.5","bitcoin":"0.0000003"}
_MINIMUM = {"usd":"1","clore":"5","bitcoin":"0.00001"}
_DELAY = 180
_UNKNOWN = "Order unconfirmed. Check the provider history. The possible charge stays reserved."
_FAILED = "The provider declined the order. Check the account balance and permissions."
_NONE = "No verified prepaid offer within budget. Check balances, capacity and permissions."


def change(service,data):
    from .cloud_vault import Conflict
    enable=data.get("action")=="allow"
    provider=data.get("provider","clore")
    fields={"revision","action"}|({"key_revision","currency","budget","confirm_spend"} if enable else set())
    if "provider" in data:
        fields.add("provider")
    if (set(data)!=fields or type(data["revision"]) is not int or provider not in ("clore","runpod")
            or data["action"] not in ("allow","disable")):
        raise ValueError("Review compute permissions.")
    grant,currency,limit=0,"",""
    with inventory._database(service) as (pg,cipher):
        if enable:
            currency,limit=data["currency"],data["budget"]
            if (not isinstance(currency,str) or currency not in _FEES or provider=="runpod" and currency!="usd"
                    or type(data["key_revision"]) is not int or not isinstance(limit,str)
                    or data["confirm_spend"] is not True or limit and
                    (not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,8})?",limit) or Decimal(limit)<=0)):
                raise ValueError("Confirm this account's rental allowance.")
            row=inventory._locked(pg,provider)
            if not inventory._open(cipher,row) or data["key_revision"]!=row[1]:
                raise Conflict("The provider key changed.")
            grant=row[1]
        with store.database(service.swarm.db_path,write=True) as db:
            jobs.install(db)
            if data["revision"]!=jobs.policy(db)["revision"]:
                raise Conflict("The pool changed.")
            if provider=="runpod":
                db.execute("""UPDATE org_compute_policy SET revision=revision+1,runpod_key=?,
                       runpod_limit=?,retry=0,issue=''""",(grant,limit))
            else:
                db.execute("""UPDATE org_compute_policy SET revision=revision+1,clore_key=?,
                       currency=?,allowance=?,retry=0,issue=''""",(grant,currency,limit))
            now=int(time.time())
            jobs.expire(db,now)
            return jobs.overview(db,now)


def key_changed(service,provider):
    with store.database(service.swarm.db_path,write=True) as db:
        if not jobs.installed(db):
            return
        jobs.install(db)
        field="runpod_key" if provider=="runpod" else "clore_key"
        if jobs.policy(db)[field]:
            db.execute(f"UPDATE org_compute_policy SET revision=revision+1,{field}=0,issue=?,retry=0",
                       ("Reconnect "+provider+" before renting again.",))
            jobs.expire(db,int(time.time()))


def _clore_balance(key,currency):
    response=_http(key,path="/v1/wallets")
    entries=[w["balance"] for w in response["wallets"] if w["name"]==currency]
    if response["code"]!=0 or len(entries)!=1:
        raise ValueError()
    return cloud_runpod.number(entries[0])
def _http(key,body=None,*,path="/v1/marketplace"):
    with closing(HTTPSConnection("api.clore.ai", timeout=10)) as conn:
        auth={"auth":key,"Accept":"application/json"}
        if body is None:
            conn.request("GET",path,headers=auth)
        else:
            conn.request("POST","/v1/create_order",json.dumps(body,allow_nan=False),
                         headers={**auth,"Content-Type":"application/json"})
        with conn.getresponse() as reply:
            if reply.status!=200:
                raise OSError("Provider unavailable")
            limit=16*1024**2 if body is None else 65536
            raw=reply.read(limit+1)
            if len(raw)>limit:
                raise ValueError("Unexpected response size")
            result=json.loads(raw,parse_float=Decimal)
            if not isinstance(result,dict) or type(result.get("code")) is not int:
                raise ValueError("Unrecognized response")
            return result


def _quote(market,currency,device="gpu"):
    if market.get("code")!=0 or not isinstance(market.get("servers"),list):
        raise ValueError("No marketplace response")
    choices=[]
    for item in market["servers"]:
        try:
            machine = item["id"]
            specs=item["specs"]
            if (type(machine) is not int or not 0<machine<2**53 or machine in market.get("my_servers",[])
                    or item["rented"] is not False or item["mrl"]<1 or specs["gpuram"]<(24 if device=="gpu-large" else 8)
                    or specs["ram"]<8 or not re.search(r"\b(?:RTX|A100|H100|A40|L40|A6000)\b",specs["gpu"],re.I)):
                continue
            # Only the exact currency explicitly offered by this host. No conversion.
            prices=item["price"]["on_demand"]
            value=str(prices[currency])
            if not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,12})?|[0-9]+(?:\.[0-9]+)?E-0?[1-9]",value):
                continue
            daily=Decimal(value)
            if not 0<daily or Decimal(str(float(daily)))!=daily:
                continue
            amount=(daily*Decimal("1.05")/24+Decimal(_FEES[currency])).quantize(
                Decimal("0.00000001"),rounding=ROUND_CEILING)
            choices.append((amount,daily,machine))
        except (KeyError,ValueError,TypeError,ArithmeticError,OverflowError):
            continue
    return min(choices) if choices else None


def _request(origin,token,quote,currency):
    _,daily,machine=quote
    # Fixed data interpreter from this release. Never run a model-generated command on a rental.
    source=Path(cloud_tensor.__file__).read_text(encoding="utf-8")
    return dict(image=_IMAGE,renting_server=machine,currency=currency,required_price=float(daily),
                type="on-demand",rental_hours=1,auto_renew=False,ports={},autossh_entrypoint=False,
                env={"STUDIO_HOST":urlsplit(origin).netloc,"STUDIO_LEASE":token},
                command="#!/bin/sh\nexec python -IB - <<'STUDIO_GRAPH'\n"+source+"\nrun()\nSTUDIO_GRAPH\n")


def _eligible(service,db,now):
    if (service.swarm.org_shutdown.is_set() or not jobs.installed(db)
            or not org_runtime.api_authorized(db,service.swarm)):
        return None
    plan=jobs.policy(db)
    if (not (plan["clore_key"] or plan["runpod_key"]) or plan["retry"]>now or db.execute(
            "SELECT 1 FROM org_rentals WHERE until>? AND state NOT IN ('declined','released')",(now,)).fetchone()):
        return None
    return plan


def _pending(db):
    return db.execute("""SELECT * FROM org_compute WHERE state='queued'
                  AND device IN ('gpu','gpu-large','cpu-large') ORDER BY priority DESC,id LIMIT 1""").fetchone()


def _confirm_exit(service,now):
    """The pod has been asked to exit. Wait for the provider before renting another one."""
    path=service.swarm.db_path
    with store.database(path) as db:
        if (not jobs.installed(db) or "runpod_key" not in jobs.policy(db).keys()
                or not _pending(db) or not org_runtime.api_authorized(db,service.swarm)):
            return
        row=db.execute("""SELECT r.id,r.reference,p.runpod_key FROM org_rentals r
            JOIN org_compute_policy p ON p.revision=r.policy WHERE r.state='stopping'
            AND r.provider='runpod' AND r.until>? AND r.last_seen<=? AND p.runpod_key>0""",
            (now,now-30)).fetchone()
        if not row:
            return
    with store.database(path,write=True) as db:
        if not org_runtime.api_authorized(db,service.swarm):
            return
        if not db.execute("""UPDATE org_rentals SET last_seen=? WHERE id=?
                AND state='stopping' AND last_seen<=?""",(now,row[0],now-30)).rowcount:
            return
    with inventory._database(service,reporter=True) as (pg,cipher):
        saved=inventory._locked(pg,"runpod")
        if saved[1]!=row[2] or not (key:=inventory._open(cipher,saved)):
            return
    try:
        details=cloud_runpod.request(key.decode("ascii"),"GET","pods/"+row[1])
        if details is not None and (details.get("id")!=row[1] or details.get("status")!="TERMINATED"):
            return
    except Exception:
        return
    with store.database(path,write=True) as db:
        db.execute("UPDATE org_rentals SET state='released' WHERE id=? AND state='stopping'",(row[0],))


def _intent(service,now):
    with store.database(service.swarm.db_path) as db:
        if not jobs.installed(db) or (not db.execute(
                "SELECT 1 FROM org_compute WHERE state IN ('running','queued') LIMIT 1").fetchone()
                and not db.execute("SELECT 1 FROM org_rentals WHERE state='submitting'").fetchone()):
            return
    with store.database(service.swarm.db_path,write=True) as db:
        if not org_runtime.maintenance_allowed(db,service.swarm):
            return
        jobs.install(db)
        jobs.expire(db,now)
        if db.execute("""UPDATE org_rentals SET state='uncertain' WHERE state='submitting'
                AND started<?""",(now-90,)).rowcount:
            db.execute("UPDATE org_compute_policy SET issue=?",(_UNKNOWN,))
        plan=_eligible(service,db,now)
        job=_pending(db)
        if plan and job:
            return job["id"],job["device"],dict(plan)


def _wait(service,revision,now,reason):
    with store.database(service.swarm.db_path,write=True) as db:
        # A late quote from a former worker must not stall the new queue.
        if not org_runtime.api_authorized(db,service.swarm):
            return
        db.execute("UPDATE org_compute_policy SET retry=?,issue=? WHERE revision=?",
                   (now+_DELAY,reason,revision))


def _room(db,plan,provider,currency,amount,now):
    limit=plan["runpod_limit" if provider=="runpod" else "allowance"]
    if not limit:
        return True
    spend=sum((Decimal(r[0]) for r in db.execute("""SELECT amount FROM org_rentals
                WHERE provider=? AND state!='declined' AND currency=? AND started>?""",
                (provider,currency,now-store.DAY))),Decimal(0))
    return spend+amount<=Decimal(limit)


def _offers(service,device,plan,now):
    """Only compare converted rates when a market supplies the actual exchange rate."""
    eligible=[]
    for provider in ("clore","runpod"):
        revision=plan[provider+"_key"]
        if not revision or (device=="cpu-large" and provider=="clore"):
            continue
        with inventory._database(service,reporter=True) as (pg,cipher):
            row=inventory._locked(pg,provider)
            if row[1]!=revision or not (secret:=inventory._open(cipher,row)):
                continue
        key=secret.decode("ascii")
        try:
            rate=Decimal(1)
            if provider=="runpod":
                currency="usd"
                credit=cloud_runpod.balance(key)
                quote=cloud_runpod.quote(key,device) if credit>0 else None
            else:
                currency=plan["currency"]
                market=_http(key)
                quote=_quote(market,currency,device)
                if not quote:
                    continue
                credit=_clore_balance(key,currency)
                if credit < Decimal(_MINIMUM[currency]):
                    continue
                if currency!="usd":
                    rate=Decimal(str(market.get("currency_rates_in_usd",{}).get(currency,"Infinity")))
                    if rate<=0:
                        rate=Decimal("Infinity")
            if not quote or quote[0]>credit:
                continue
            with store.database(service.swarm.db_path) as db:
                if not _room(db,plan,provider,currency,quote[0],now):
                    continue
            eligible.append((quote[0]*rate,provider,currency,quote,key))
        except Exception:
            # A missing, rejected or malformed balance never authorizes spending.
            continue
    return min(eligible,key=lambda x:x[0]) if eligible else None


def tick(service,clock=time.time):
    """Check balances and prices outside locks. Serialize the last check and reservation."""
    _confirm_exit(service,int(clock()))
    intent=_intent(service,int(clock()))
    if not intent:
        return
    ident,device,snapshot=intent
    revision=snapshot["revision"]
    offer=_offers(service,device,snapshot,int(clock()))
    if not offer:
        return _wait(service,revision,int(clock()),_NONE)
    _,provider,currency,(amount,rate,machine),secret=offer
    token="sg_"+secrets.token_urlsafe(32)
    pod=provider=="runpod"
    host=urlsplit(service.config.origin).netloc
    name="studio-"+secrets.token_hex(12) if pod else ""
    with inventory._database(service,reporter=True) as (pg,cipher):
        if inventory._locked(pg,provider)[1]!=snapshot[provider+"_key"]:
            return
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(clock())
            if not org_runtime.maintenance_allowed(db,service.swarm):
                return
            jobs.expire(db,now)
            plan=_eligible(service,db,now)
            job=_pending(db)
            if not plan or plan["revision"]!=revision or not job or job["id"]!=ident:
                return
            if not _room(db,plan,provider,currency,amount,now):
                db.execute("UPDATE org_compute_policy SET retry=?,issue=?",(now+_DELAY,_NONE))
                return
            until=now+3600
            lease=db.execute("""INSERT INTO org_rentals(policy,epoch,job,machine,amount,currency,daily,started,
                until,state,verifier,provider,reference,device,image) VALUES(?,?,?,?,?,?,?,?,?,'submitting',?,?,?,?,?)""",
                (revision,job["epoch"],ident,machine,str(amount),currency,str(rate*24 if pod else rate),now,until,
                 sha256(token.encode("ascii")).hexdigest(),provider,name,device,_IMAGE)).lastrowid
            from . import org_expenses
            org_expenses.bind(db,now,f"rental:{lease}","rentals",job["actor"],parent_ref=f"compute:{ident}")
            db.execute("UPDATE org_compute_policy SET issue='',retry=0")
    # No provider create retry after this commit. Dirty shutdown or lost response retains the hold.
    reference=""
    try:
        if pod:
            code=Path(cloud_tensor.__file__).read_text(encoding="utf-8")
            target="cpu" if device=="cpu-large" else "cuda"
            spec=cloud_runpod.specification(_IMAGE,dict(STUDIO_HOST=host,STUDIO_LEASE=token),
                code+f"\nrun({target!r}, idle_seconds=60)\n",device,name,machine,until)
            state,reference=cloud_runpod.submit(secret,spec,rate)
        else:
            result=_http(secret,_request(service.config.origin,token,(amount,rate,machine),currency))
            state="declined" if result["code"] else "ordered"
    except Exception:
        state="uncertain"
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        # A first callback can precede the provider response. Retain its online state.
        if reference:
            db.execute("UPDATE org_rentals SET reference=? WHERE id=?",(reference,lease))
        if db.execute("UPDATE org_rentals SET state=? WHERE id=? AND state='submitting'",(state,lease)).rowcount:
            if state!="ordered":
                message=_FAILED if state=="declined" else _UNKNOWN
                if state=="released":
                    message="The pod did not match its quote or lifetime. It was released."
                    jobs._finish(db,job,now,"failed",message)
                db.execute("UPDATE org_compute_policy SET retry=?,issue=? WHERE revision=?",
                           (now+_DELAY,message,revision))
            store.event(db,now,job["actor"],"compute",f"{provider.title()} order {state}",
                        f"Compute #{ident} · {amount} {currency} one-hour estimate. No renewal.")


def exchange(service,token,data,clock=time.time):
    if not re.fullmatch(r"sg_[A-Za-z0-9_-]{43}",token):
        raise PermissionError()
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if not jobs.installed(db):
            raise PermissionError()
        row=db.execute("SELECT * FROM org_rentals WHERE verifier=?",
                       (sha256(token.encode("ascii")).hexdigest(),)).fetchone()
        if not row or row["until"]<=now or row["state"] in ("declined","released","stopping"):
            raise PermissionError()
        device=row["device"] if "device" in row.keys() else "gpu"
        pod="provider" in row.keys() and row["provider"]=="runpod"
        current=(row["epoch"]==store.settings(db)["epoch"] and row["policy"]==jobs.policy(db)["revision"]
                 and org_runtime.api_authorized(db,service.swarm))
        if not current or row["until"]<=now+45 and not data:
            return {"stop":True}
        worker="gpu:"+str(row["id"])
        if pod and row["state"]=="submitting":
            return {"ok":True}
        if pod and row["state"]=="uncertain":
            return {"stop":True}
        if (pod and not data and not jobs.pending(db,device)
                and not db.execute("SELECT 1 FROM org_compute WHERE worker=? AND state='running'",(worker,)).fetchone()):
            if row["last_seen"] and now-row["last_seen"]<45:
                return {"ok":True}
            db.execute("UPDATE org_rentals SET state='stopping',last_seen=? WHERE id=?",(now,row["id"]))
            return {"stop":True}
        db.execute("UPDATE org_rentals SET state='online',last_seen=? WHERE id=?",(now,row["id"]))
        db.execute("UPDATE org_compute_policy SET issue='' WHERE issue=?",(_UNKNOWN,))
        return jobs.exchange(db,now,worker,device,data,image=row["image"] if "image" in row.keys() else "")
