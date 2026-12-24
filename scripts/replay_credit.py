#!/usr/bin/env python3
"""Offline, disposable example of third-party adoption, competition and rollback."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from studio import org_economy as economy, org_skill_comparison as compare, org_skills, org_store as store
from tests import seeded_roster

NOW = 1_800_000_000


def _scripted(steps, values):
    # Deterministic accounting fixture. The Quality checks still run independently.
    return compare.BATCH*{4:100,3:80,2:60}[len(steps)]


def replay(*,scripted=False):
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"credit.db"
        seeded_roster.init(path,NOW)
        with store.database(path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=8")

        def decide(actor,action,**fields):
            with store.database(path,write=True) as db:
                who = store.member(db,actor)
                context = {}
                org_skills.offer(db,who,context,{"properties":{}},NOW)
                choice = dict(action=action,id=0,revision=0,name="",intent="",field="",steps=[],
                              example=[],expected=0,refs=[],reason="")
                choice.update(fields)
                result = org_skills.apply(db,who,context,{"skill":choice},NOW)
                if not result or "held" in result or "failed" in result:
                    raise ValueError(result or "Missing skill receipt.")

        evidence = []
        for index,(author,reviewer,steps) in enumerate([
                ("auxpow","protocol",["sort","sort","sort","max"]),
                ("protocol-research","protocol",["sort","sort","max"]),
                ("operations","engineering-team",["sort","max"])],1):
            decide(author,"propose",name="longest_"+str(index),intent="Find the longest source excerpt",
                   field="source_words",steps=steps,example=[4,10,3],expected=10)
            decide(reviewer,"test",id=index,revision=1,example=[2,6,7,4],expected=7)
            decide(reviewer,"promote",id=index,revision=1,reason="Passed the independent check.")
            with store.database(path,write=True) as db:
                org_skills.call(db,"rpc",NOW,index,1,["aida-memory","architecture","comparison"])
                trial = org_skills.recent(db,"rpc",NOW)[0]["trial_id"]
                timing = patch.object(compare,"_timed",_scripted) if scripted else nullcontext()
                with timing:
                    result = economy.adopt(db,"rpc",NOW,trial,"max","Size an excerpt review.")
                retry = economy.adopt(db,"rpc",NOW,trial,"max","Retry a lost acknowledgement.")
                if retry!=result:
                    raise ValueError("The duplicate adoption changed its receipt.")
                evidence.append({k:result[k] for k in ("id","author","outcome","checks","passed","baseline",
                    "baseline_ns","candidate_ns","saved_percent","saved_cents","faster_pairs")})

        with store.database(path,write=True) as db:
            before = [r["author"] for r in economy.evidence(db,NOW) if r["earned"]]
            org_skills.adopt(db,"engineering-team",NOW,3,1,"rollback","Retire the third workflow.")
        with store.database(path,write=True) as db:
            winner, = [r for r in economy.evidence(db,NOW) if r["earned"]]
            economy.allocate(db,"coordinator",NOW,winner["id"],"Prefer the accepted contributor on a tie.",
                             revision=economy.revision(db))
            priority = economy.preferred(db,NOW,["rpc",winner["author"]],1)
            if priority!=winner["author"] or len(before)!=1:
                raise ValueError("Unexpected number of current credits.")
            return dict(clock="scripted ns, no measured savings" if scripted else "local paired elapsed ns",
                        decisions=evidence,prior_winner=before[0],after_rollback=priority,
                        live_credits=economy.team(db,NOW,"engineering")["earned"],
                        provider_turns=db.execute("SELECT count(*) FROM org_turns").fetchone()[0])


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripted",action="store_true",help="Use the deterministic accounting clock.")
    print(json.dumps(replay(scripted=parser.parse_args().scripted),indent=2,allow_nan=False))
