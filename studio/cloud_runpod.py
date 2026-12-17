"""Runpod API v2. One ephemeral pod with a provider-side deadline, no volumes."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from http.client import HTTPSConnection
import json
import re

DISK = 24
CPU_COUNT = 8


def request(key, method, path, payload=None):
    with closing(HTTPSConnection("api.runpod.io",timeout=10)) as client:
        headers={"Authorization":"Bearer "+key,"Accept":"application/json"}
        if payload is not None:
            headers["Content-Type"]="application/json"
        client.request(method,"/v2/"+path,json.dumps(payload) if payload is not None else None,headers)
        with client.getresponse() as response:
            if method=="DELETE" and response.status in (204,404):
                return {}
            if method=="GET" and response.status==404 and path.startswith("pods/"):
                return None
            if method=="POST" and response.status in (400,401,402,403,422,429):
                return None
            if response.status!=(201 if method=="POST" else 200):
                raise OSError("Unconfirmed provider response.")
            data=response.read(2**20+1)
            if len(data)>2**20:
                raise ValueError()
            result=json.loads(data,parse_float=Decimal)
            if not isinstance(result,dict):
                raise ValueError()
            return result


def number(value):
    if type(value) not in (Decimal,float,int) or not 0<=Decimal(str(value))<10**9:
        raise ValueError()
    return Decimal(str(value))


def balance(key):
    data=request(key,"GET","billing/balance")
    if data.get("billingMode")!="PREPAID":
        raise ValueError("A prepaid balance is required.")
    return number(data.get("balanceAmount"))


def quote(key,device):
    cpu=device=="cpu-large"
    path="catalog/cpus?include=AVAILABILITY&product=POD&vcpuCount=8" if cpu else (
        "catalog/gpus?include=AVAILABILITY&product=POD&count=1&cloud=SECURE&minCudaVersion=12.4")
    items=request(key,"GET",path)["cpus" if cpu else "gpus"]
    prices=[]
    for item in items:
        try:
            name=item["id"]
            if (item["availability"] not in ("HIGH","MEDIUM","LOW")
                    or not re.fullmatch(r"[\w .+-]{1,112}",name,re.ASCII)):
                continue
            if cpu:
                if (not item["vcpu"]["min"]<=CPU_COUNT<=item["vcpu"]["max"]
                        or item["ramGbPerVcpu"]*CPU_COUNT<32
                        or item["maxContainerDiskGbPerVcpu"]*CPU_COUNT<DISK):
                    continue
                rate=number(item["price"]["securePerVcpu"])*CPU_COUNT
            else:
                if (item["manufacturer"]!="NVIDIA" or item["secure"] is not True
                        or item["memory"]<(24 if device=="gpu-large" else 8)):
                    continue
                rate=number(item["price"]["secure"])
            if rate>0:
                # Reserve an hour even on early exit. Account for ephemeral
                # disk using a short month, rounded up to a cent.
                estimate=(rate+Decimal("0.10")*DISK/(28*24)).quantize(Decimal(".01"),rounding=ROUND_CEILING)
                prices.append((estimate,rate,name))
        except (KeyError,ValueError,ArithmeticError,TypeError):
            continue
    return min(prices) if prices else None


def specification(image, env, command, device, name, machine, until):
    spec=dict(name=name,cloud="SECURE",image=image,disk=DISK,ports=[],env=env,
              startSsh=False,startJupyter=False,globalNetworking=False,
              entrypoint=["python"],cmd=["-IB","-c",command],
              stopAt=datetime.fromtimestamp(until,timezone.utc).isoformat().replace("+00:00","Z"),
              restarts=dict(policy="NEVER",terminateOnExit=True))
    if device=="cpu-large":
        spec["cpu"]=dict(id=machine,vcpuCount=CPU_COUNT)
    else:
        spec["gpu"]=dict(id=machine,count=1,minCudaVersion="12.4",minRamPerGpu=8)
    return spec


def submit(key,spec,rate):
    """Check price and lifecycle guarantees before accepting a receipt."""
    result=request(key,"POST","pods",spec)
    if result is None:
        return "declined",""
    ident=result.get("id","")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}",ident) or result.get("name")!=spec["name"]:
        raise ValueError()
    try:
        restarts=result["restarts"]
        safe=(0<number(result["cost"])<=rate and restarts["policy"]=="NEVER"
              and restarts["terminateOnExit"] is True
              and datetime.fromisoformat(result["stopAt"])<=datetime.fromisoformat(spec["stopAt"]))
    except (KeyError,TypeError,ValueError,ArithmeticError):
        safe=False
    if safe:
        return "ordered",ident
    # Only the new, correctly identified pod can be released. Never touch a
    # pre-existing pod or repeat a create whose response was interrupted.
    try:
        request(key,"DELETE","pods/"+ident)
        return "released",ident
    except Exception:
        return "uncertain",ident
