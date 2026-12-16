"""Clore dispatch. Persist uncertainty before the single create_order POST."""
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

from . import cloud_tensor, cloud_resources as inventory, org_compute as jobs, org_runtime, org_store as store


_IMAGE = "pytorch/pytorch:2.6.0-cuda12.4-cudnn9-runtime"
_FEES = {"usd":"0.10","clore":"0.075","bitcoin":"0.0000003"}
_DELAY = 180
_UNKNOWN = "Clore did not confirm the order. Check its order history. The possible charge stays reserved."
_FAILED = "Clore declined the order. Check the account balance and permissions."
_NONE = "No eligible Clore offer within the available budget."
_KEY = "Reconnect Clore before renting again."


def change(service,data):
    from .cloud_vault import Conflict
    enable = data.get("action")=="allow"
    fields = {"revision","action"}|({"key_revision","currency","budget","confirm_spend"} if enable else set())
    if (set(data)!=fields or type(data["revision"]) is not int
            or data["action"] not in ("allow","disable")):
        raise ValueError("Review compute permissions.")
    grant, currency, limit = 0, "", ""
    with inventory._database(service) as (pg,cipher):
        if enable:
            currency,limit=data["currency"],data["budget"]
            if (currency not in _FEES or type(data["key_revision"]) is not int
                    or not isinstance(limit,str) or data["confirm_spend"] is not True
                    or limit and (not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,8})?",limit)
                                 or Decimal(limit)<=0)):
                raise ValueError("Confirm the Clore allowance.")
            row=inventory._locked(pg,"clore")
            if not inventory._open(cipher,row) or data["key_revision"]!=row[1]:
                raise Conflict("The Clore key changed.")
            grant=row[1]
        with store.database(service.swarm.db_path,write=True) as db:
            jobs.install(db)
            if data["revision"]!=jobs.policy(db)["revision"]:
                raise Conflict("The pool changed.")
            db.execute("""UPDATE org_compute_policy SET revision=revision+1,clore_key=?,
                currency=?,allowance=?,retry=0,issue=''""",(grant,currency,limit))
            now=int(time.time())
            jobs.expire(db,now)
            return jobs.overview(db,now)


def key_changed(service):
    with store.database(service.swarm.db_path,write=True) as db:
        if jobs.installed(db) and jobs.policy(db)["clore_key"]:
            db.execute("UPDATE org_compute_policy SET revision=revision+1,clore_key=0,issue=?,retry=0",(_KEY,))
            jobs.expire(db,int(time.time()))


def _http(key,body=None):
    with closing(HTTPSConnection("api.clore.ai", timeout=10)) as conn:
        auth={"auth":key,"Accept":"application/json"}
        if body is None:
            conn.request("GET","/v1/marketplace",headers=auth)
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


def _quote(market,currency):
    if market.get("code")!=0 or not isinstance(market.get("servers"),list):
        raise ValueError("No marketplace response")
    choices=[]
    for item in market["servers"]:
        try:
            machine = item["id"]
            specs=item["specs"]
            if (type(machine) is not int or not 0<machine<2**53 or machine in market.get("my_servers",[])
                    or item["rented"] is not False or item["mrl"]<1 or specs["gpuram"]<8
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
    if (not plan["clore_key"] or plan["retry"]>now or db.execute(
            "SELECT 1 FROM org_rentals WHERE until>? AND state!='declined'",(now,)).fetchone()):
        return None
    return plan


def _intent(service,now):
    with store.database(service.swarm.db_path) as db:
        if not jobs.installed(db):
            return
        if (not db.execute("SELECT 1 FROM org_compute WHERE state IN ('running','queued') LIMIT 1").fetchone()
                and not db.execute("SELECT 1 FROM org_rentals WHERE state='submitting'").fetchone()):
            return
    with store.database(service.swarm.db_path,write=True) as db:
        jobs.expire(db,now)
        if db.execute("""UPDATE org_rentals SET state='uncertain' WHERE state='submitting'
                AND started<?""",(now-90,)).rowcount:
            db.execute("UPDATE org_compute_policy SET issue=?",(_UNKNOWN,))
        plan=_eligible(service,db,now)
        job=jobs.pending(db,"gpu")
        if plan and job:
            return job["id"],plan["revision"],plan["clore_key"],plan["currency"]


def _wait(service,revision,now,reason):
    with store.database(service.swarm.db_path,write=True) as db:
        db.execute("UPDATE org_compute_policy SET retry=?,issue=? WHERE revision=?",
                   (now+_DELAY,reason,revision))


def tick(service,clock=time.time):
    """No locks across provider I/O. A second dispatcher cannot buy the same capacity."""
    intent=_intent(service,int(clock()))
    if not intent:
        return
    ident,revision,key_rev,currency=intent
    with inventory._database(service,reporter=True) as (pg,cipher):
        key=inventory._locked(pg,"clore")
        if key[1]!=key_rev or not (secret:=inventory._open(cipher,key)):
            return
    try:
        quote=_quote(_http(secret.decode("ascii")),currency)
    except Exception:
        return _wait(service,revision,int(clock()),"Cannot check Clore offers. The job is waiting.")
    if not quote:
        return _wait(service,revision,int(clock()),_NONE)
    amount,daily,machine=quote
    token="sg_"+secrets.token_urlsafe(32)
    body=_request(service.config.origin,token,quote,currency)
    with inventory._database(service,reporter=True) as (pg,cipher):
        if inventory._locked(pg,"clore")[1]!=key_rev:
            return
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(clock())
            jobs.expire(db,now)
            plan=_eligible(service,db,now)
            job=jobs.pending(db,"gpu")
            if not plan or plan["revision"]!=revision or not job or job["id"]!=ident:
                return
            spend=sum((Decimal(row[0]) for row in db.execute("""SELECT amount FROM org_rentals
                WHERE state!='declined' AND currency=? AND started>?""",(currency,now-store.DAY))),Decimal(0))
            if plan["allowance"] and spend+amount>Decimal(plan["allowance"]):
                db.execute("UPDATE org_compute_policy SET retry=?,issue=?",(now+_DELAY,_NONE))
                return
            lease=db.execute("""INSERT INTO org_rentals(policy,epoch,job,machine,amount,currency,daily,started,
                until,state,verifier) VALUES(?,?,?,?,?,?,?,?,?,'submitting',?)""",
                (revision,job["epoch"],ident,machine,str(amount),currency,str(daily),now,now+3600,
                 sha256(token.encode("ascii")).hexdigest())).lastrowid
            db.execute("UPDATE org_compute_policy SET issue='',retry=0")
    # At this boundary a process exit or timeout is ambiguous. Never retry the POST.
    try:
        result=_http(secret.decode("ascii"),body)
        state="declined" if result["code"] else "ordered"
    except Exception:
        state="uncertain"
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if db.execute("UPDATE org_rentals SET state=? WHERE id=? AND state='submitting'",(state,lease)).rowcount:
            if state!="ordered":
                db.execute("UPDATE org_compute_policy SET retry=?,issue=? WHERE revision=?",
                           (now+_DELAY,_FAILED if state=="declined" else _UNKNOWN,revision))
            store.event(db,now,job["actor"],"compute",f"Clore order {state}",
                        f"GPU batch #{ident} · {amount} {currency} estimated for one hour. No renewal.")


def exchange(service,token,data,clock=time.time):
    if not re.fullmatch(r"sg_[A-Za-z0-9_-]{43}",token):
        raise PermissionError()
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if not jobs.installed(db):
            raise PermissionError()
        row=db.execute("SELECT * FROM org_rentals WHERE verifier=?",
                       (sha256(token.encode("ascii")).hexdigest(),)).fetchone()
        if not row or row["until"]<=now or row["state"]=="declined":
            raise PermissionError()
        current=(row["epoch"]==store.settings(db)["epoch"] and row["policy"]==jobs.policy(db)["revision"]
                 and org_runtime.api_authorized(db,service.swarm))
        if not current or row["until"]<=now+45 and not data:
            return {"stop":True}
        db.execute("UPDATE org_rentals SET state='online',last_seen=? WHERE id=?",(now,row["id"]))
        db.execute("UPDATE org_compute_policy SET issue='' WHERE issue=?",(_UNKNOWN,))
        return jobs.exchange(db,now,"gpu:"+str(row["id"]),"gpu",data)
