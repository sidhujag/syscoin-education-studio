"""A fixed, public CPU comparison. Only the existing numeric worker runs this program."""
from statistics import median


NAME = "lookup-v1"
METRIC, UNIT = "lookup speedup", "x"
RECORDS, QUERIES, PAIRS = 4096, 256, 5
ARCHITECTURES = ("unknown","x86_64","aarch64","arm64","AMD64")

# This exact fixture, including building the index, is the unit under test.
# Keep prior versions immutable so a later release can still interpret a run.
_PROGRAM = """
import os
import sys
from time import perf_counter_ns
records = [(i,(37*i+SEED)%65521) for i in range(N)]
queries = [(SEED+109*i+11*i*i)%N for i in range(Q)]

def scan():
    return sum(next(value for key,value in records if key==q) for q in queries)

def indexed():
    table = dict(records)
    return sum(table[q] for q in queries)

arch = getattr(os, "uname", lambda: None)()
machine = arch.machine if arch else ""
baseline, candidate = scan(), indexed()
result = [SEED,N,Q,baseline,candidate,*sys.version_info[:3],
          ARCH.index(machine) if machine in ARCH else 0]
for i in range(PAIRS):
    durations = [0,0]
    for j in ((1,0) if i%2 else (0,1)):
        method = (scan,indexed)[j]
        start = perf_counter_ns()
        answer = method()
        durations[j] = perf_counter_ns()-start
        if answer != (baseline,candidate)[j]:
            raise ValueError()
    result.extend(durations)
print(result)
"""


def source(seed):
    if type(seed) is not int or not 0<=seed<2**31:
        raise ValueError("Supply the fixture seed.")
    return (f"SEED={seed}\nN={RECORDS}\nQ={QUERIES}\nPAIRS={PAIRS}\n"
            f"ARCH={ARCHITECTURES!r}\n"+_PROGRAM)


def measure(numbers, seed, target):
    """Compare paired whole-batch timings after checking both implementations."""
    if (len(numbers)!=9+2*PAIRS or any(type(n) is not int for n in numbers)
            or numbers[:3]!=[seed,RECORDS,QUERIES]
            or not all(0<=n<1000 for n in numbers[5:8])
            or not 0<=numbers[8]<len(ARCHITECTURES)
            or not all(0<t<=90_000_000_000 for t in numbers[9:])):
        raise ValueError("Malformed lookup benchmark result.")
    expected=sum((37*((seed+109*i+11*i*i)%RECORDS)+seed)%65521 for i in range(QUERIES))
    if numbers[3:5]!=[expected,expected]:
        raise ValueError("Lookup check disagrees with the fixture.")
    speedup=median(a/b for a,b in zip(numbers[9::2],numbers[10::2]))
    return dict(metric=METRIC,unit=UNIT,value=speedup,target=target,
                outcome="positive" if speedup>=target else "negative",
                samples=1,successes=int(speedup>=target),
                python=".".join(map(str,numbers[5:8])),architecture=ARCHITECTURES[numbers[8]])
