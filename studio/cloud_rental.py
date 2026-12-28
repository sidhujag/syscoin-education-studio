"""Read-only history and authenticated receipts of retired hosted rentals."""
from hashlib import sha256
import re
import time

from . import org_compute as jobs, org_store as store


def key_changed(service,provider):
    with store.database(service.swarm.db_path,write=True) as db:
        if not jobs.installed(db):
            return
        field="runpod_key" if provider=="runpod" else "clore_key"
        if jobs.policy(db)[field]:
            db.execute(f"UPDATE org_compute_policy SET revision=revision+1,{field}=0,issue=%s,retry=0",
                       ("Hosted rental retired; review existing provider receipts.",))
            jobs.expire(db,int(time.time()))



def exchange(service,token,data,clock=time.time):
    if not re.fullmatch(r"sg_[A-Za-z0-9_-]{43}",token):
        raise PermissionError()
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if not jobs.installed(db) or not db.table_exists("org_rentals"):
            raise PermissionError()
        row=db.execute("SELECT * FROM org_rentals WHERE verifier=%s",
                       (sha256(token.encode("ascii")).hexdigest(),)).fetchone()
        if not row or row["until"]<=now or row["state"] in ("declined","released","stopping"):
            raise PermissionError()
        # The old authenticated host may settle its exact outstanding
        # original receipt. Never supply a task or revive an expired lease.
        current=(row["epoch"]==store.settings(db)["epoch"]
                 and row["policy"]==jobs.policy(db)["revision"])
        if not data or not current or row["state"] in ("submitting","uncertain"):
            return {"stop":True}
        return jobs.exchange(db,now,"gpu:"+str(row["id"]),row["device"],data,
                             accept=False,image=row["image"])
