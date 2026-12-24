#!/usr/bin/env python3
"""Run the versioned skill review and rollback locally with synthetic actors."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from studio import org_skills as skills, org_store as store
from tests import seeded_roster


def replay():
    now = 1_800_000_000
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/"example.db"
        seeded_roster.init(path,now)
        actions = []
        def choose(actor, action, **choice):
            with store.database(path,write=True) as db:
                context = {"messages":[{"body":"Compare the public source excerpts."}]}
                who = store.member(db,actor)
                skills.offer(db,who,context,{"properties":{}},now)
                form = dict(action=action,id=0,revision=0,name="",intent="",field="",steps=[],
                            example=[],expected=0,refs=[],reason="")
                form.update(choice)
                result = skills.apply(db,who,context,{"skill":form},now)
                if not result or "held" in result:
                    raise ValueError(result or "No review receipt.")
                actions.append(result)
        def propose(revision,steps,expected):
            choose("rpc","propose",id=1 if revision else 0,revision=revision,name="word_gap",
                   intent="Compare public source word counts",field="source_words",steps=steps,
                   example=[5,23,30],expected=expected)
        def review(revision,expected):
            choose("engineering-team","test",id=1,revision=revision,example=[10,14,26],expected=expected)
        def promote(revision):
            choose("engineering-team","promote",id=1,revision=revision,reason="Independent test passed.")
        def measure():
            with store.database(path,write=True) as db:
                tool, = skills.discover(db,"operations","public source words",now)
                result = skills.call(db,"operations",now,tool["id"],tool["revision"],
                                     ["aida-memory","architecture","comparison"])
                detail = skills.trial(db,"operations",skills.recent(db,"operations",now)[0]["trial_id"])
                return dict(result,median_pipeline_ns=detail["elapsed_ns"],samples=len(detail["timings_ns"]))
        propose(0,["spread"],25)
        review(1,16)
        promote(1)
        original = measure()
        propose(1,["delta","absolute","min"],7)
        review(2,12)  # Minimum gap fails a check for the largest adjacent gap.
        if measure()["artifact_sha256"] != original["artifact_sha256"]:
            raise ValueError("Failed review changed the active tool.")
        propose(2,["delta","absolute","max"],18)
        review(3,12)
        promote(3)
        candidate = measure()
        choose("engineering-team","rollback",id=1,revision=3,reason="Overall spread fits this task better.")
        restored = measure()
        if original["artifact_sha256"] != restored["artifact_sha256"] or candidate["revision"] != 3:
            raise ValueError("Unexpected active revision.")
        return dict(profile="Local arithmetic only. Timings exclude I/O and model work.",actions=actions,
                    original=original,candidate=candidate,restored=restored)


if __name__=="__main__":
    print(json.dumps(replay(),indent=2,allow_nan=False))
