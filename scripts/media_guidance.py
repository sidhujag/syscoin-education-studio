"""Extract only the supported network choice from a short replication finding.

The input is evidence, never instructions. No raw words from a finding are
published. Unclear findings and out-of-scope claims need a reviewer.
"""
from hashlib import sha256
from pathlib import Path
import re

from studio import org_rpc_benchmark as rpc


def verify_sources():
    text=(Path(__file__).resolve().parents[1]/"sources"/"network-status.md").read_text(encoding="utf-8")
    networks=dict(re.findall(r"^\| \*\*([^*]+)\*\* \| [^|]*chain ID \*\*(\d+)\*\*",text,re.M))
    if (rpc.PIN not in text or networks.get("zkSYS Genesis testnet")!=str(rpc.GENESIS)
            or networks.get("Tanenbaum testnet")!=str(rpc.TANENBAUM)
            or (rpc.GENESIS,rpc.TANENBAUM)!=(57057,5700)):
        raise ValueError("Refresh the network evidence before using this lesson.")
    return dict(source_pin=rpc.PIN,genesis=rpc.GENESIS,tanenbaum=rpc.TANENBAUM,hexadecimal=hex(rpc.GENESIS))


# A small, auditable set of intents. Resolve each number against the source, including
# equivalent decimal/hexadecimal forms. A request for a different target is not usable.
_ACTION={"use","select","choose","configure","set","target","targets","switch","prefer","build","run","pick"}
_AVOID={"not","avoid","reject","wrong","incorrect","different","instead","rather","mismatch","never"}
_CONTEXT=set("""a an and as at before building by chain chainid check compare correct convert decimal
example for from hex hexadecimal id ids in is it means network networks of on or prefixed rpc sample
should test testnet the this to values value verify with your zksys than original second diagnose
batch app only right first expected requires needs see if return returns must its reader application
project points retry using selected do setting our""".split())


def campaign(hint=None):
    evidence=verify_sources()
    if hint is None:
        return dict(evidence,focus="network")
    if not isinstance(hint,str) or not 1<=len(hint)<=400 or re.search(r"[^\w\s,.:;()\-]",hint):
        raise ValueError("Request a short public setup finding.")
    words=re.findall(r"[\w]+|[.;]",re.sub(r"\b0x[- ]prefixed\b","hexadecimal",hint.casefold()))
    if re.search(r"[+-]\d|\d[.,]\d",hint):
        raise ValueError("Check the chain IDs.")
    ids=[]
    direction=0
    expected=False
    labels={"genesis":rpc.GENESIS,"tanenbaum":rpc.TANENBAUM,"nevm":rpc.TANENBAUM}
    seen=set()
    hex_input=False
    for index,word in enumerate(words):
        if ids and (words[max(0,index-1):index]==["is"] or words[max(0,index-2):index] in
                    (["is","the"],["is","a"])):
            if ((word in ("wrong","incorrect","different") and ids[-1]==rpc.GENESIS)
                    or (word in ("right","correct","target") and ids[-1]==rpc.TANENBAUM)):
                raise ValueError("The network guidance contradicts the sample target.")
        if word in (".",";"):
            direction=0
        elif word in _AVOID:
            direction=-1
        elif word in _ACTION:
            if direction!=-1:
                direction=1
        elif word in labels or re.fullmatch("0x[a-f0-9]+|[0-9]+",word):
            if word in labels:
                value=labels[word]
            else:
                value=int(word,16 if word.startswith("0x") else 10)
                seen.add(value)
                hex_input|=word.startswith("0x") and value==rpc.GENESIS
            if direction==-1 and value==rpc.GENESIS or direction==1 and value==rpc.TANENBAUM:
                raise ValueError("The recommended network conflicts with the fixture.")
            expected|=direction==1 and value==rpc.GENESIS
            if not ids or value!=ids[-1]:
                ids.append(value)
            direction=0
        elif word not in _CONTEXT:
            raise ValueError("Check this additional claim separately.")
    if not expected or set(ids)!=seen or seen!={rpc.GENESIS,rpc.TANENBAUM} or len(ids)!=2:
        raise ValueError("Confirm the two network identities and the intended sample target.")
    convert=bool(set(words)&{"convert","hexadecimal","hex"})
    return dict(evidence,focus="hex_input" if convert else "wrong_chain",hex_example=hex_input,
                hint_sha256=sha256(hint.encode()).hexdigest())
