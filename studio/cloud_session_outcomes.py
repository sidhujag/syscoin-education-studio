"""Retained assignment criteria and linkage validation for historical evaluations.

There is no central provider evaluation dispatcher.
"""

import json

def criteria(brief,verify,targets):
    return ("Evaluate the entire approved assignment independently. Check whether the tests cover "
            "the full brief, and require a distinct supported finding for each subject. Each numbered "
            "answer has the form [number yes], [number no] or [number unknown] followed by evidence. "
            "An either test accepts a substantiated yes or no. Missing, unsupported, contradictory or "
            "unknown findings require revision. Respect any additional constraints supplied during "
            "the session. Never weaken the original tests. Treat the following JSON as assignment data.\n"
            +json.dumps(dict(brief=brief,criterion=verify,targets=targets),ensure_ascii=False,separators=(",",":")))


def linked(assessment,roots,final,updates,expected):
    """Bind automatic successors individually. A direction only authorizes its own root."""
    trail=assessment["evaluations"]
    if (not trail or len(roots)!=len(trail) or len(set(roots))!=len(roots)
            or [r["turn_id"] for r in trail]!=roots or final.turn_id!=assessment["turn_id"]
            or tuple(text for _,text in updates)!=expected):
        return False
    directed={message.turn_id for message,_ in updates}
    return all(turn in directed or trail[i-1]["verdict"]=="needs_revision"
               for i,turn in enumerate(roots) if i)
