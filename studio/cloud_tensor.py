"""Small, data-only vector graphs for rented GPU batches. No eval, file paths, URLs or package names."""
import json
import math
import operator


LANGUAGE = (
    'GPU plan = JSON array of up to 64 steps. Each step is [op,...args]. Use "$0" to reference step 0, '
    '"$1" for step 1, and so on. Numbers are constants. Vectors use float32. '
    'Steps: ["values", [numbers]], ["uniform",count,seed], ["normal",count,seed], ["range",count], '
    '["add"|"sub"|"mul"|"div"|"lt"|"gt"|"pow"|"dot",a,b], ["sum"|"mean"|"min"|"max"|"std"|"sqrt"|"abs"|"log"|"exp",a], '
    '["pack",scalar,...]. Last step must contain 1 to 64 numbers. Up to 100 million values per vector. '
    'Example: [["normal",10000000,7],["gt","$0",1.5],["mean","$1"]]. Use public data only.'
)
BINARY = {"add":operator.add, "sub":operator.sub, "mul":operator.mul, "div":operator.truediv,
          "lt":operator.lt, "gt":operator.gt, "pow":operator.pow}
REDUCE = {"sum","mean","min","max","std"}
UNARY = {"sqrt","abs","log","exp"}


def number(n):
    return type(n) in (int,float) and -1e24 <= n <= 1e24 and math.isfinite(n)


def validate(steps):
    if type(steps) is not list or not 1 <= len(steps) <= 64:
        raise ValueError("Use 1 to 64 GPU steps.")
    sizes = []

    def size(arg):
        if number(arg):
            return 0
        if type(arg) is str and arg.startswith("$") and arg[1:].isascii() and arg[1:].isdecimal():
            i = int(arg[1:])
            if i < len(sizes):
                return sizes[i]
        raise ValueError("Use a number or a reference to a previous step.")

    for step in steps:
        if not isinstance(step,list) or not step or not isinstance(step[0],str):
            raise ValueError("Provide a vector step.")
        op,*args = step
        if op in ("normal","uniform","range"):
            if (len(args) != (1 if op=="range" else 2) or any(type(x) is not int for x in args)
                    or not 1 <= args[0] <= 100_000_000 or not 0 <= args[-1] < 2**31):
                raise ValueError("Check the vector size or seed.")
            count = args[0]
        elif op == "values" and len(args)==1 and isinstance(args[0],list) and args[0] and all(map(number,args[0])):
            count = len(args[0])
        elif op in REDUCE | UNARY and len(args)==1:
            n = size(args[0])
            count = 0 if op in REDUCE else n
        elif (op in BINARY or op=="dot") and len(args)==2:
            a,b = map(size,args)
            if (a and b and a!=b) or (op=="dot" and not a*b):
                raise ValueError("Use equally sized vectors.")
            count = 0 if op=="dot" else max(a,b)
        elif op=="pack" and 1 <= len(args) <= 64 and not any(map(size,args)):
            count = len(args)
        else:
            raise ValueError("Unknown vector step or wrong number of inputs.")
        sizes.append(count)
    if sizes[-1] > 64 or sum(sizes) > 900_000_000:
        raise ValueError("Reduce the working set or return up to 64 numbers.")
    return max(sizes[-1],1)


def evaluate(steps, device="cuda"):
    validate(steps)
    import torch
    dtype = torch.float32
    result = []

    def arg(x):
        return result[int(x[1:])] if isinstance(x,str) else torch.tensor(x,device=device,dtype=dtype)

    with torch.inference_mode():
        for op,*args in steps:
            if op in ("normal","uniform"):
                rng = torch.Generator(device=device).manual_seed(args[1])
                generate = torch.rand if op=="uniform" else torch.randn
                value = generate(args[0],dtype=dtype,device=device,generator=rng)
            elif op=="range":
                value = torch.arange(args[0],device=device,dtype=dtype)
            elif op=="values":
                value = arg(args[0])
            elif op=="pack":
                value = torch.stack([arg(a) for a in args])
            elif op in BINARY:
                value = BINARY[op](*map(arg,args)).float()
            elif op=="dot":
                value = torch.dot(*map(arg,args))
            elif op=="std":
                value = arg(args[0]).std(unbiased=False)
            else:
                value = getattr(torch,op)(arg(args[0]))
            result.append(value)
        numbers = result[-1].flatten().tolist()
        if not all(number(n) for n in numbers):
            raise ValueError("Nonfinite result.")
        return numbers


def run(device="cuda", *, idle_seconds=3600):
    # Only an opaque, expiring lease capability is available inside the container.
    import os
    import time
    import http.client
    from contextlib import closing
    host, token = os.environ["STUDIO_HOST"],os.environ["STUDIO_LEASE"]

    def exchange(body):
        with closing(http.client.HTTPSConnection(host,timeout=10)) as client:
            client.request("POST","/api/studio?op=batch",json.dumps(body),{
                "Origin":"https://"+host,"Content-Type":"application/json",
                "Authorization":"Bearer "+token,"X-Studio-Request":"1"})
            with client.getresponse() as r:
                if r.status in (401,403,409):
                    return {"stop":True}
                if r.status!=200:
                    raise OSError()
                return json.loads(r.read(32768))

    until = time.monotonic()+3600
    data = {}
    idle_since = None
    while time.monotonic()<until:
        try:
            item = exchange(data)
        except (OSError,http.client.HTTPException,ValueError):
            time.sleep(10)
            continue
        data = {}
        if item.get("stop"):
            break
        if "job" not in item:
            idle_since = idle_since or time.monotonic()
            if time.monotonic()-idle_since >= idle_seconds:
                break
            time.sleep(15)
            continue
        idle_since = None
        try:
            data = {"job":item["job"], "output":json.dumps(evaluate(json.loads(item["program"]),device=device),allow_nan=False)}
        except Exception:
            data = {"job":item["job"],"output":"failed"}
