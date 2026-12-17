"""Independent objectives and paired, bounded local measurements for Studio skills."""
from fractions import Fraction
from math import isclose
from random import Random
from statistics import mean, median
from time import perf_counter_ns

from . import org_skill_ops as ops

OBJECTIVES = ("min","max","sum","mean","median","spread","largest_gap")
PAIRS, BATCH = 9, 64
CASES = 5
PROFILE = "series-comparison-v1"


def _answer(goal, values):
    # Use exact arithmetic independent of the production pipeline.
    series = list(map(Fraction,values))
    if goal=="largest_gap":
        if len(series)<2:
            return None
        return max(abs(a-b) for a,b in zip(series,series[1:]))
    return dict(min=min,max=max,mean=mean,sum=sum,median=median,
                spread=lambda ns:max(ns)-min(ns))[goal](series)


def _cases(field, key, seen):
    # Neither contributor chooses the independent checks. Derivation is
    # reproducible from a receipt key, separate from any model randomness.
    gen = Random(ops.digest([PROFILE,key]))
    chosen = set()
    for i in range(100):
        width = 3+i%6
        if field=="lookup_pass":
            sample = [gen.randrange(2) for _ in range(width)]
        else:
            sample = [gen.randint(1,99) for _ in range(width)]
            if field=="source_words" and i%3==1:
                sample[1]=0
        shape = tuple(sorted(sample))
        if shape in seen or shape in chosen or len(set(sample))<2:
            continue
        chosen.add(shape)
        yield sample
        if len(chosen)==CASES:
            return
    raise ValueError("No independent test set available.")


def _quality(steps, goal, cases):
    successes = 0
    for series in cases:
        expected = _answer(goal,series)
        try:
            observed = ops.run(steps,series)
        except ValueError:
            continue
        if expected is not None and isclose(observed,float(expected),rel_tol=1e-9,abs_tol=1e-9):
            successes += 1
    return successes


def _timed(steps, series):
    start = perf_counter_ns()
    for _ in range(BATCH):
        ops.run(steps,series)
    return perf_counter_ns()-start


def _paired(before, after, values):
    pairs = []
    for i in range(PAIRS):
        times = [0,0]
        for index in ((1,0) if i%2 else (0,1)):
            times[index] = _timed((before,after)[index],values)
        pairs.append(times)
    return pairs


def compare(candidate, baseline, goal, key, excluded):
    """Score the submitted use and unseen examples before any time comparison.

    Both pipelines are run on the same data in the same process, alternating
    order across pairs. No caller-provided timing, price or success flag.
    """
    if goal not in OBJECTIVES:
        raise ValueError("Select a supported quality check.")
    field,values = candidate["field"],candidate["inputs"]
    cases = [values,*_cases(field,key,excluded)]
    passed = _quality(candidate["steps"],goal,cases)
    target = _answer(goal,values)
    valid = bool(target is not None and candidate["ok"] and passed==len(cases)
                 and isclose(candidate["observed"],float(target),rel_tol=1e-9,abs_tol=1e-9)
                 and ops.unit(field,candidate["steps"])==ops.FIELDS[field])
    result = dict(profile=PROFILE,objective=goal,quality=valid,checks=len(cases),passed=passed,
                  input_digest=ops.digest(cases),baseline_passed=None,pairs=[],batch=BATCH,
                  faster_pairs=None,baseline_ns=None,candidate_ns=None,saved_percent=None,
                  cents=None,baseline_cents=None,saved_cents=None)
    if not baseline:
        return dict(result,outcome="adopted" if valid else "quality_failed")
    before = baseline["steps"]
    result["baseline_passed"] = _quality(before,goal,cases)
    if not valid:
        return dict(result,outcome="quality_failed")
    if result["baseline_passed"]!=len(cases):
        return dict(result,outcome="baseline_failed")
    pairs = _paired(before,candidate["steps"],values)
    if len(pairs)!=PAIRS or any(type(t) is not int or t<=0 for pair in pairs for t in pair):
        return dict(result,outcome="unknown")
    old,new = zip(*pairs)
    wins = sum(a>b for a,b in pairs)
    saved = median([100*(a-b)/a for a,b in pairs])
    result.update(pairs=pairs,faster_pairs=wins,baseline_ns=median(old)/BATCH,
                  candidate_ns=median(new)/BATCH,saved_percent=round(saved,3))
    # Small wall-clock fluctuations must not transfer a useful-work credit.
    return dict(result,outcome="improved" if saved>=10 and wins>=7 else "no_improvement")
