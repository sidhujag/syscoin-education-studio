"""Compact native voice usage receipts. No prompts, answers or credentials."""

from . import org_store as store
from .client_provider import Usage


def summary(db, now):
    """Report unknown separately. A hit rate is over responses that actually reported it."""
    since=now-store.DAY
    # Independent model and tool receipts are owned by their original portable
    # ledgers. This aggregate measures the central voice responses only.
    totals=dict(db.execute("""SELECT sum(v.inputs) AS inputs,sum(v.outputs) AS outputs,
        sum(v.cached) AS cached,NULL AS writes,
        sum(v.inputs) FILTER(WHERE v.cached IS NOT NULL) AS measured,
        count(*) FILTER(WHERE v.inputs IS NULL OR v.outputs IS NULL) AS unknown
        FROM org_voice_usage v JOIN org_calls c ON c.id=v.call WHERE c.start>%s""",
        (since,)).fetchone())
    # A page may disappear without a final receipt. Apply the same stale-call
    # rule as admission even when the member never redials.
    totals.update(db.execute("""SELECT sum(live_seconds) AS voice_seconds,
        count(*) FILTER(WHERE live_seconds IS NULL OR coalesce(usage_final=0,status='interrupted')
          OR (status='live' AND channel='Studio call'
              AND (expires<=%s OR coalesce(last_ping,start)<%s))) AS voice_unreported
        FROM org_calls WHERE start>%s AND remote!=''""",
        (now,now-120,since)).fetchone())
    return {key:int(value) if value is not None else None for key,value in totals.items()}
