"""Private model activity grouped by request start, independent of payer limits."""

INDEX = "CREATE INDEX IF NOT EXISTS agent_model_usage ON agent_model_runs(actor,started)"


def _total(high, low):
    return None if high is None else high * 1000000 + low


def snapshot(db, actor, now):
    """Rolling (start, now] totals for one actor across all its payers.

    Dispatches include unresolved claims. A retry belongs to the same request
    and never multiplies its usage. None means no reported value for that field.
    """
    # Valid individual receipts can reach 2**53 - 1. Sum in parts to avoid
    # overflowing SQLite's integer accumulator or rounding through floats.
    query = """SELECT count(*),coalesce(sum(dispatches),0),count(*) FILTER (WHERE state='unknown'),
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


def _feedback(periods):
    note = "Your recorded model usage by request start. " + ". ".join(text for text, _ in periods) + "."
    return note, tuple(text for text, requests in periods if requests)


def feedback(db, actor, now, *, after_tokens=None):
    """Return private instructions and exact populated lines to keep out of a draft.

    A quote can bound the formatting of one known, not-yet-settled request.
    It does not add a receipt or expose these hypothetical totals to a model.
    """
    totals = snapshot(db, actor, now)
    periods=[]
    for label,row in (("1h",totals["hour"]),("24h",totals["day"])):
        if after_tokens is None:
            periods.append((_describe(label,row),row["requests"]))
            continue
        base=dict(row,requests=row["requests"]+1,dispatches=row["dispatches"]+1)
        # Token totals and the missing-usage markers change the real
        # instruction's encoded size. Bound each possible settled form
        # using the adapter's funded token limit, not a fixed text cushion.
        counted=dict(base,input_tokens=(row["input_tokens"] or 0)+after_tokens,
                     output_tokens=(row["output_tokens"] or 0)+after_tokens,
                     missing_prices=row["missing_prices"]+1)
        missing=dict(base,missing_tokens=row["missing_tokens"]+1,missing_prices=row["missing_prices"]+1)
        zero=dict(base,known_micros=row["known_micros"] or 0,
                  input_tokens=row["input_tokens"] or 0,output_tokens=row["output_tokens"] or 0)
        view=max((_describe(label,r) for r in (counted,missing,zero)),key=lambda s:len(s.encode()))
        periods.append((view,base["requests"]))
    return _feedback(periods)
