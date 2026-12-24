#!/usr/bin/env python3
"""Offline lookup-v1 fixture, cached control and independent process rerun.

Only fixed repository benchmarks run locally. No Studio service, account,
rental, network, saved workspace or arbitrary job input is used.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from studio import org_benchmark, org_compute, org_fleet, org_rpc_benchmark, org_store
from tests import seeded_roster


def replay(seed=42,target=2):
    return replay_fixture(org_benchmark.NAME,seed,target)


def replay_fixture(name,seed,setting):
    """Use a disposable Studio queue and an independent Python process per run."""
    if name==org_benchmark.NAME:
        purpose="Measure batched lookup speedup"
        expected=org_benchmark.source(seed)
    elif name==org_rpc_benchmark.NAME:
        purpose="Check synthetic zkSYS Genesis RPC replies offline"
        expected=org_rpc_benchmark.source(seed,setting)
    else:
        raise ValueError("Choose a built-in benchmark.")
    now=1_800_000_000  # Synthetic receipt clock.
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"offline.db"
        seeded_roster.init(path,now)
        with org_store.database(path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")

        def request(turn,at,actor,repeat=0):
            with org_store.database(path,write=True) as db:
                org_fleet.sample(db,"fixture",1,"Local fixture",at,{},offer=True)
                who=org_store.member(db,actor)
                context={}
                org_compute.attach(db,who,at,context,dict(required=[],properties={}))
                choice=dict(action="cpu",job=repeat,purpose=purpose,program="" if repeat else name,
                            fresh=turn!=2,seed=-1 if repeat else seed,inputs=[] if repeat else [setting])
                ident=org_compute.stage(db,who,turn,at,context,choice)
                if not ident:
                    raise ValueError("Invalid benchmark request.")
                return ident

        def run(ident,at):
            with org_store.database(path,write=True) as db:
                task=org_compute.exchange(db,at,"local","cpu",{})
                if task.get("job")!=ident or task["program"]!=expected:
                    raise ValueError("Unexpected benchmark job.")
            # Never pass database or caller-supplied code to the local interpreter.
            child=subprocess.run([sys.executable,"-ISB","-"],input=expected,text=True,
                                 env={},capture_output=True,check=True,timeout=15)
            with org_store.database(path,write=True) as db:
                org_compute.exchange(db,at+1,"local","cpu",dict(job=ident,output=child.stdout))

        first=request(1,now,"protocol-research")
        run(first,now)
        control=request(2,now+2,"protocol-research")
        repeat=request(3,now+3,"engineering",first)
        run(repeat,now+3)
        with org_store.database(path) as db:
            rows=[org_compute.evidence(db,job) for job in (first,control,repeat)]
            distinct=org_compute.distinct_evidence(db,(first,control,repeat))
        return dict(profile="Local Python processes on one machine, synthetic Studio clock",
                    runs=rows,executions=len(distinct),samples=sum(r["samples"] for r in distinct),
                    successes=sum(r["successes"] for r in distinct))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--target",type=float,default=2,help="Required median speedup, 1 to 10000")
    args=parser.parse_args()
    try:
        print(json.dumps(replay(args.seed,args.target),allow_nan=False,indent=2))
    except ValueError as exc:
        parser.error(str(exc))
