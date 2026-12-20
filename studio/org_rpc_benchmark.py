"""Frozen zkSYS Genesis reader fixture. No endpoint, client state or live observations."""
import json

from .org_benchmark import ARCHITECTURES


NAME = "zksys-rpc-v1"
GENESIS, TANENBAUM = 57057, 5700
PIN = "8d4a8b462efdf5ef48b07eba6265ca186db896d1"  # sources/network-status.md
METHODS = ("eth_chainId", "eth_blockNumber")


def _cases(seed):
    """Name, replies and the expected height for each allowed reader configuration."""
    if type(seed) is not int or not 0<=seed<2**31:
        raise ValueError("Supply the fixture seed.")
    height=1024+seed
    chain=dict(jsonrpc="2.0",id=1,result=hex(GENESIS))
    head=dict(jsonrpc="2.0",id=2,result=hex(height))
    later=dict(head,result=hex(height+1))
    return (
        ("ordered", [chain,head], height,-1),
        ("reversed", [later,chain], height+1,-1),
        ("idle", [chain,later], height+1,-1),
        ("zero", [chain,dict(head,result="0x0")], 0,-1),
        ("exact-limit", [chain,dict(head,result=hex(2**53-1))], 2**53-1,-1),
        ("other-testnet", [dict(chain,result=hex(TANENBAUM)),head], -1,height),
        ("missing", [chain], -1,-1),
        ("extra", [chain,head,head], -1,-1),
        ("duplicate-id", [chain,dict(head,id=1)], -1,-1),
        ("boolean-id", [dict(chain,id=True),head], -1,-1),
        ("string-id", [chain,dict(head,id="2")], -1,-1),
        ("wrong-version", [chain,dict(head,jsonrpc="1.0")], -1,-1),
        ("rpc-error", [chain,dict(jsonrpc="2.0",id=2,error=dict(code=-32000,message="Unavailable"))], -1,-1),
        ("null-result", [chain,dict(head,result=None)], -1,-1),
        ("decimal-chain", [dict(chain,result=str(GENESIS)),head], -1,-1),
        ("height-overflow", [chain,dict(head,result=hex(2**53))], -1,-1),
    )


TARGET = len(_cases(0))
METRIC, UNIT = "offline zkSYS RPC cases matched", "cases"


def fixture(seed):
    """Export the same batches to help a developer test a separate reader offline."""
    return dict(benchmark=NAME,seed=seed,source_pin=PIN,expected_chain_id=GENESIS,
                requests=[dict(jsonrpc="2.0",id=i,method=method,params=[])
                          for i,method in enumerate(METHODS,1)],
                cases=[dict(name=name,replies=replies,expected_height=expected if expected>=0 else None)
                       for name,replies,expected,_ in _cases(seed)])


def score(seed,heights):
    """Grade a local reader's ordered answers without creating Studio evidence."""
    if not isinstance(heights,(list,tuple)) or len(heights)!=TARGET:
        raise ValueError("Return one height or None for each fixture case.")
    missed=[]
    for (name,_,expected,_),height in zip(_cases(seed),heights,strict=True):
        if expected<0:
            expected=None
        if type(height) is not type(expected) or height!=expected:
            missed.append(name)
    return dict(metric=METRIC,unit=UNIT,target=TARGET,value=TARGET-len(missed),
                failed_cases=missed,outcome="negative" if missed else "positive")


# Match Studio's public reading contract. The worker receives only raw batches,
# not labels, expected heights, pass counts or a way to contact a network.
_PROGRAM = """
import json, os, re, sys

def decode(payload):
    replies = json.loads(payload)
    if not isinstance(replies, list) or len(replies) != 2:
        return -1
    values = {}
    for item in replies:
        ident = item.get("id")
        value = item.get("result")
        if (item.get("jsonrpc") != "2.0" or "error" in item or type(ident) is not int
                or ident not in (1, 2) or ident in values or not isinstance(value, str)
                or not re.fullmatch(r"0x[0-9a-fA-F]{1,14}", value) or int(value, 16) >= 2**53):
            return -1
        values[ident] = int(value, 16)
    return values[2] if values[1] == CONFIG else -1

machine = os.uname().machine if hasattr(os, "uname") else ""
print([SEED, CONFIG, *sys.version_info[:3], ARCH.index(machine) if machine in ARCH else 0,
       *map(decode, BATCHES)])
"""


def source(seed,chain):
    if type(chain) is not int or chain not in (GENESIS,TANENBAUM):
        raise ValueError("Choose Genesis 57057 or the Tanenbaum 5700 negative control.")
    batches=[json.dumps(replies,separators=(",",":")) for _,replies,_,_ in _cases(seed)]
    return (f"# {NAME} sys-docs {PIN}\nSEED={seed}\nCONFIG={chain}\nARCH={ARCHITECTURES!r}\n"
            f"BATCHES={batches!r}\n"+_PROGRAM)


def describe(chain):
    return dict(metric=METRIC,unit=UNIT,target=TARGET,
                fixture=dict(scope="synthetic",source_pin=PIN,expected_chain_id=GENESIS,
                             configured_chain_id=chain,methods=list(METHODS)))


def measure(numbers,seed,chain):
    """Check the worker against its configured chain, then grade against Genesis."""
    if (len(numbers)!=6+TARGET or any(type(n) is not int for n in numbers)
            or numbers[:2]!=[seed,chain] or type(chain) is not int or chain not in (GENESIS,TANENBAUM)
            or numbers[2]!=3 or not all(0<=n<1000 for n in numbers[3:5])
            or not 0<=numbers[5]<len(ARCHITECTURES)):
        raise ValueError("Malformed zkSYS RPC benchmark result.")
    expected=[height if chain==GENESIS else control for _,_,height,control in _cases(seed)]
    if numbers[6:]!=expected:
        raise ValueError("Decoded RPC fixture disagrees with the configured reader.")
    result=score(seed,[None if n==-1 else n for n in numbers[6:]])
    return dict(result,**describe(chain),samples=1,successes=int(result["value"]==TARGET),
                python=".".join(map(str,numbers[2:5])),architecture=ARCHITECTURES[numbers[5]])
