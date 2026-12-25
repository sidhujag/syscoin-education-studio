"""Private model activity grouped by request start, independent of payer limits."""
from . import agent_model_pool


INDEX = "CREATE INDEX IF NOT EXISTS agent_model_usage ON agent_model_runs(actor,started)"


def _total(high, low):
    return None if high is None else high * 1000000 + low


def snapshot(db, actor, now):
    """Rolling (start, now] totals for one actor across all its payers.

    Dispatches include unresolved claims. A retry belongs to the same request
    and never multiplies its usage. None means no reported value for that field.
    """
    sends = "coalesce(sum(dispatches),0)" if agent_model_pool.counted(db) else "count(*)"
    # Valid individual receipts can reach 2**53 - 1. Sum in parts to avoid
    # overflowing SQLite's integer accumulator or rounding through floats.
    query = f"""SELECT count(*),{sends},count(*) FILTER (WHERE state='unknown'),
               count(*) FILTER (WHERE inputs IS NULL OR outputs IS NULL),count(*)-count(cost),
               sum(inputs/1000000),sum(inputs%1000000),sum(outputs/1000000),sum(outputs%1000000),
               sum(cost/1000000),sum(cost%1000000)
               FROM agent_model_runs WHERE actor=? AND started>? AND started<=?"""

    def window(start, end):
        n, attempts, pending, missing, unpriced, *sums = db.execute(query, (actor, start, end)).fetchone()
        return dict(requests=n, dispatches=attempts, retries=attempts-n, pending=pending,
                    missing_tokens=missing, missing_prices=unpriced, input_tokens=_total(*sums[:2]),
                    output_tokens=_total(*sums[2:4]), known_micros=_total(*sums[4:]))

    # The day includes the hour. Seek disjoint intervals and add the reports,
    # preserving None only when neither interval reported that field.
    hour = window(now-3600, now)
    earlier = window(now-86400, now-3600)
    day = {key: None if value is None and earlier[key] is None else
           (value or 0) + (earlier[key] or 0) for key, value in hour.items()}
    return dict(hour=hour, day=day)


def _describe(period, row):
    count = row["requests"]
    summary = f"{period} {count} request" + ("" if count == 1 else "s")
    if not count:
        return summary
    if row["retries"]:
        summary += f" ({row['dispatches']} attempts)"
    inputs, outputs = row["input_tokens"], row["output_tokens"]
    summary += f", {inputs if inputs is not None else '?'} in/{outputs if outputs is not None else '?'} out tokens"
    if row["missing_tokens"]:
        summary += " (incomplete)"
    price = row["known_micros"]
    if price is None:
        summary += ", cost unknown"
    else:
        summary += f", ${price // 1000000}.{price % 1000000:06d}".rstrip("0").rstrip(".")
        if row["missing_prices"]:
            summary += f" known + {row['missing_prices']} unpriced"
    if row["pending"]:
        summary += f", {row['pending']} unresolved"
    return summary


def feedback(db, actor, now):
    """Return private instructions and exact populated lines to keep out of a draft."""
    # New decisions run in a writer transaction. Old stores gain the same
    # time index as fresh stores once, without changing any receipt.
    if db.in_transaction and not db.execute("PRAGMA query_only").fetchone()[0]:
        db.execute(INDEX)
    totals = snapshot(db, actor, now)
    periods = [(_describe(label, row), row["requests"])
               for label, row in (("1h", totals["hour"]), ("24h", totals["day"]))]
    note = "Your recorded model usage by request start. " + ". ".join(text for text, _ in periods) + "."
    return note, tuple(text for text, requests in periods if requests)
