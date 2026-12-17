#!/usr/bin/env python3
"""Check a zkSYS Genesis chain setting against synthetic offline RPC batches."""
import argparse
import json
from pathlib import Path
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_lookup import replay_fixture
from studio import org_rpc_benchmark as rpc


def replay(seed=42,chain=rpc.GENESIS):
    return replay_fixture(rpc.NAME,seed,chain)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=42)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--chain-id",type=int,choices=(rpc.GENESIS,rpc.TANENBAUM),default=rpc.GENESIS,
                      help="Use 5700 for a deliberate wrong-chain comparison.")
    mode.add_argument("--fixtures",action="store_true",help="Export the batches and expected heights without running.")
    args=parser.parse_args()
    try:
        result=rpc.fixture(args.seed) if args.fixtures else replay(args.seed,args.chain_id)
        print(json.dumps(result,allow_nan=False,indent=2))
        if not args.fixtures and result["successes"]!=2:
            sys.exit(1)
    except ValueError as exc:
        parser.error(str(exc))
