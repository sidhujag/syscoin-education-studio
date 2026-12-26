"""Lease each external attempt once. There is no retry after crossing the dispatch boundary."""
import json
import re
import time

from . import cloud_services, org_grants, org_readers, org_requests as requests, cloud_service_authority as authority, org_store as store


_LEASE=120
_NEXT="""SELECT * FROM org_service_requests
         WHERE (state='queued' OR (state='dispatch' AND deadline<=%s))
         AND (substr(request,1,5)='peer:' OR NOT (SELECT enabled FROM org_control WHERE id=1)
              OR (epoch>=0 AND epoch!=(SELECT epoch FROM org_control WHERE id=1)))
         ORDER BY state='dispatch' DESC,id LIMIT 1"""


def _current(db,swarm,row,plan,now,response=None):
    if row["request"].startswith("peer:"):
        from . import org_peer_services
        if not org_peer_services.current(db,now,row,getattr(swarm,"org_deployment","")):
            return False
    else:
        # Retired hosted requests can only be settled. A prior central
        # reservation is not a signed independent service authorization.
        return False
    if (authority.shutdown(swarm) or not org_grants.current(db,now,row["claim"])
            or not requests.question_current(db,row["actor"],now,row["question"])
            or not requests.source_current(db,row["id"])):
        return False
    who=store.member(db,row["actor"],active=False)
    if not who["active"] or org_readers.reading(who) or requests.role(who)!=row["role"]:
        return False
    if not db.execute("""SELECT 1 FROM org_grant_claims WHERE id=%s AND actor=%s AND action=%s AND target=%s
            AND request_id=%s AND evidence=%s""",(row["claim"],row["actor"],row["action"],row["target"],
            org_grants._digest(row["request"]),org_grants._digest(row["digest"]))).fetchone():
        return False
    try:
        return (row["digest"]==plan["digest"] and row["action"]==plan["action"]
                and cloud_services.prepare(row["target"],row["operation"],plan["arguments"],
                                           db=db,actor=row["actor"])==plan)
    except (TypeError,KeyError,ValueError,OverflowError):
        return False


def _checked(plan,result,verify=None):
    """Only an authenticated dispatch receipt settles the outcome or releases any held cost."""
    if not isinstance(result,dict):
        return "unknown",None,"",None
    outcome=result.get("outcome")
    spent=result.get("spent_micros")
    if (result.get("dispatched") is False and outcome=="failed" and result.get("receipt")==""
            and type(spent) is int and spent==0):
        return "held",0,"",None
    try:
        receipt=result["receipt"]
        if (result["dispatched"] is not True or outcome not in ("succeeded","failed","unknown")
                or not re.fullmatch(r"[a-f0-9]{64}",receipt)
                or not (verify or cloud_services.verify)(plan,result)):
            raise ValueError
        if spent is not None:
            store.integer(spent,0,2**53-1,"cost")
    except (KeyError,TypeError,ValueError,OverflowError):
        return "unknown",None,"",None
    if outcome!="succeeded":
        return outcome,spent,receipt,None
    try:
        if result.get("reason") or not isinstance(result["response"],dict) or (spent or 0)>plan["max_micros"]:
            raise ValueError
        text=store.clean(store.compact(result["response"]),2048,"response")
        if len(text.encode())>2048:
            raise ValueError
        return outcome,spent,receipt,text
    except (ValueError,TypeError,KeyError,RecursionError):
        return "withheld",spent,receipt,None


def tick(service,clock=time.time):
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if not requests.installed(db) or not db.execute(_NEXT,(int(clock()),)).fetchone():
            return False
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute(_NEXT,(now,)).fetchone()
        if (not row or authority.shutdown(swarm) or
                (not row["request"].startswith("peer:") and not authority.maintenance_allowed(
                    db,swarm,epoch=None if row["epoch"]==-1 else row["epoch"]))):
            return False
        if row["state"]=="dispatch":
            requests.report(db,row,now,"unknown")
            return True
        try:
            plan=json.loads(row["plan"])
        except (ValueError,RecursionError):
            plan=None
        if not _current(db,swarm,row,plan,now):
            requests.report(db,row,now,"held",spent=0)
            return True
        try:
            send,verify=cloud_services.dispatcher(db,row["actor"],plan,getattr(service,"private_records",None))
        except Exception:
            # Nothing has left Studio. Never switch accounts or publish provider diagnostics.
            requests.report(db,row,now,"held",spent=0)
            return True
        deadline=now+_LEASE
        db.execute("UPDATE org_service_requests SET state='dispatch',deadline=%s,updated=%s WHERE id=%s",
                   (deadline,now,row["id"]))

    def authorized():
        with store.database(swarm.db_path) as db:
            now=int(clock())
            pending=db.execute("""SELECT 1 FROM org_service_requests WHERE id=%s AND claim=%s
                AND state='dispatch' AND deadline=%s AND deadline>%s AND digest=%s""",
                (row["id"],row["claim"],deadline,now,row["digest"]))
            return bool(pending.fetchone() and _current(db,swarm,row,plan,now))

    # No connection or transaction is held across the transport. A process
    # loss here leaves the reservation pending until the lease becomes unknown.
    try:
        result=send(plan,authorized=authorized)
        state,spent,receipt,response=_checked(plan,result,verify)
    except Exception:
        state,spent,receipt,response="unknown",None,"",None
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        # Expiry leaves an unsigned unknown. A verified pending response can
        # still carry a charge. Never replace a later receipt or another lease.
        active=db.execute("""SELECT r.* FROM org_service_requests r JOIN org_grant_claims c ON c.id=r.claim
            WHERE r.id=%s AND r.claim=%s AND r.digest=%s AND r.deadline=%s
            AND coalesce(r.receipt,'')='' AND c.receipt=''
            AND ((r.state='dispatch' AND c.outcome='pending')
              OR (r.state='unknown' AND c.outcome='unknown'))""",
            (row["id"],row["claim"],row["digest"],deadline)).fetchone()
        if not active or (active["state"]==state=="unknown" and not receipt):
            return True
        if state=="succeeded" and (active["state"]!="dispatch" or active["deadline"]<=now
                or not _current(db,swarm,row,plan,now,response)):
            state,response="withheld",None
        requests.report(db,active,now,state,spent=spent,receipt=receipt,response=response)
    return True
