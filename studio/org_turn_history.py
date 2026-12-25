"""Read and settle previously recorded turn accounting; never authorize new model work."""
from . import org_capacity, org_dispatch
from .org_store import DAY

class Interrupted(Exception):
    """An exact source/permission no longer matches."""

def allowance(db, now):
    row = db.execute("""SELECT count(*) AS calls,min(sent_at) AS first,
        coalesce(sum(input_tokens),0) AS input_tokens,coalesce(sum(output_tokens),0) AS output_tokens,
        count(*) FILTER (WHERE input_tokens IS NULL) AS awaiting,
        count(*) FILTER (WHERE sent_at>?) AS recent,min(sent_at) FILTER (WHERE sent_at>?) AS earliest
        FROM org_turns WHERE charged=1 AND sent_at>?""",(now-3600,now-3600,now-DAY)).fetchone()
    return dict(row)


def receipt(db, key, now, usage, status, result="", unspent=False, *, uncertain=False):
    # A lost lease or Stop suppresses the answer, never the usage. Replayed
    # callbacks cannot account a second time or change the terminal outcome.
    # Only a confirmed local response can explicitly return a zero-cost
    # receipt. Nonzero usage always wins over a conflicting refund flag.
    unspent = unspent and usage in (None, (0,0))
    inp, out = usage or (None,None)
    changed = db.execute("""UPDATE org_turns SET finished_at=?,input_tokens=?,output_tokens=?,
           charged=CASE WHEN ? THEN 0 ELSE charged END,
           status=CASE WHEN status IN ('preparing','working') THEN ? ELSE status END,
           result=? WHERE id=? AND finished_at IS NULL""", (now,inp,out,unspent,status,result,key))
    if changed.rowcount and not uncertain:
        # A superseded check ended before the next send. Even if its search
        # was paid, the answer is known unsent and needs no retry.
        org_dispatch.settle(db,key,now,completed=status=="completed" or (unspent and status=="superseded"))
    if usage is not None and not unspent:
        # A later provider callback can fill absent usage or a missing price
        # without reopening a settled turn, repeating it or changing its status.
        from . import cloud_usage
        cloud_usage.record(db,key,usage,now=now,late=not changed.rowcount)
    if changed.rowcount and status=="completed" and usage and not unspent:
        org_capacity.observe(db,key,now,0)
