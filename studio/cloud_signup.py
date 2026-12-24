"""Retired automatic registration: exact historical withdrawal or expiry only."""
import re
import time

from . import cloud_resources as vault, org_enrollment_signup as ledger, org_store as store
from . import cloud_service_authority as authority

ACTIONS=("approve_registration","revoke_registration","attach_registration","verify_registration")
_CHANGED="Registration changed. Refresh Resources and check the selected member."


def _slots(pg,actor):
    return {r[0]:r for r in pg.execute("""SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources
        WHERE slot IN (%s,%s) FOR UPDATE""",("agentmail:"+actor,"botsinbox:"+actor))}


def manage(service,data,*,authorize=None):
    """Only a fresh owner may withdraw a previously approved registration."""
    if data.get("action")!="revoke_registration":
        raise ValueError("Agents manage their own account registration. Review any earlier registration with the provider.")
    actor=data.get("actor")
    if (set(data)!={"action","actor","revision","scope","confirm"} or data["confirm"] is not True
            or type(data["revision"]) is not int or not isinstance(actor,str)
            or not re.fullmatch(r"[a-z0-9_.-]{1,128}",actor) or not isinstance(data["scope"],str)):
        raise ValueError("Confirm one member and one registration action.")
    with vault._database(service) as (pg,cipher):
        vault._authorize(authorize)
        slots=_slots(pg,actor)
        providers={slot:dict(configured=bool(r[1] or vault._open(cipher,r)),revision=r[1])
                   for slot,r in slots.items()}
        with store.database(service.swarm.db_path,write=True) as db:
            now=int(time.time())
            card=ledger.view(db,now,providers,only=actor).get(actor)
            if (not card or card["scope"]!=data["scope"] or card["revision"]!=data["revision"]
                    or card["status"] not in ledger.OPEN):
                raise store.Conflict(_CHANGED)
            row=ledger.record(db,actor)
            ledger.move(db,row,"revoked",now=now)
        result=vault._report(service,pg,cipher)
        vault._authorize(authorize)
        return result


def due(db,swarm,now):
    if authority.shutdown(swarm) or not ledger.installed(db):
        return False
    return bool(db.execute("""SELECT 1 FROM org_agent_signup WHERE (status IN ('allowed','queued') AND
            (expires_at<=? OR NOT (SELECT enabled FROM org_control WHERE id=1)
                           OR epoch!=(SELECT epoch FROM org_control WHERE id=1)))
         OR (status IN ('registering','attaching','verifying') AND deadline<=?) LIMIT 1""",(now,now)).fetchone())


def tick(service,clock=time.time):
    """Only local status expiry; never read the provider or open a new registration."""
    swarm=service.swarm
    with store.database(swarm.db_path) as db:
        if not due(db,swarm,int(clock())):
            return False
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        if not due(db,swarm,now):
            return False
        ledger.expire(db,now)
        return True
