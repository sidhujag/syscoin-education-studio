#!/usr/bin/env python3
"""Run fixed public benchmark fixtures in two independent Python processes.

No shared workspace, provider, receipt, cache, or arbitrary job input is used.
"""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from studio import org_benchmark, org_rpc_benchmark


def replay(seed=42,target=2):
    return replay_fixture(org_benchmark.NAME,seed,target)


def replay_fixture(name,seed,setting):
    """Validate each actual process result independently, with no synthetic receipt."""
    if name==org_benchmark.NAME:
        if type(setting) not in (int,float) or not 1<=setting<=10000:
            raise ValueError("Choose a target from 1 to 10000.")
        program=org_benchmark.source(seed)
        measure=lambda numbers:org_benchmark.measure(numbers,seed,setting)
    elif name==org_rpc_benchmark.NAME:
        program=org_rpc_benchmark.source(seed,setting)
        measure=lambda numbers:org_rpc_benchmark.measure(numbers,seed,setting)
    else:
        raise ValueError("Choose a built-in benchmark.")
    runs=[]
    for _ in range(2):
        child=subprocess.run([sys.executable,"-ISB","-"],input=program,text=True,
                             env={},capture_output=True,check=True,timeout=15)
        output=json.dumps(json.loads(child.stdout),separators=(",",":"))
        runs.append(dict(measure(json.loads(output)),benchmark=name,seed=seed,
                         inputs=[setting],output=output,
                         code_sha256=sha256(program.encode()).hexdigest(),
                         artifact_sha256=sha256(output.encode()).hexdigest()))
    return dict(profile="Two local Python processes on one machine; no Studio receipts",
                runs=runs,executions=len(runs),samples=sum(r["samples"] for r in runs),
                successes=sum(r["successes"] for r in runs))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--target",type=float,default=2,help="Required median speedup, 1 to 10000")
    args=parser.parse_args()
    try:
        print(json.dumps(replay(args.seed,args.target),allow_nan=False,indent=2))
    except ValueError as exc:
        parser.error(str(exc))
