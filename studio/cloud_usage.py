"""Compact provider receipts. No prompts, intermediate answers or API keys."""

from . import org_store as store


class Usage(tuple):
    """Keep the two-token-count interface shared with the desktop runner."""
    def __new__(cls, counts, details):
        value = super().__new__(cls, counts)
        def read(key):
            number = details.get(key)
            return number if type(number) is int and 0<=number<=counts[0] else None
        value.cached = read("cached_tokens")
        value.written = read("cache_write_tokens")
        return value


def record(db, key, usage):
    if usage.cached is None and usage.written is None:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_cache_usage(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id), cached INTEGER, written INTEGER)""")
    db.execute("INSERT OR IGNORE INTO org_cache_usage VALUES(?,?,?)",(key,usage.cached,usage.written))


def summary(db, now):
    """Report unknown separately. A hit rate is over responses that actually reported it."""
    since=now-store.DAY
    sources=["""SELECT input_tokens,output_tokens,NULL AS cached,NULL AS written
                FROM org_turns WHERE charged AND sent_at>?"""]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_cache_usage'").fetchone():
        sources[0]="""SELECT t.input_tokens,t.output_tokens,c.cached,c.written FROM org_turns t
           LEFT JOIN org_cache_usage c ON t.id=c.turn WHERE t.charged AND t.sent_at>?"""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_sessions'").fetchone():
        sources.append("SELECT inputs,outputs,cached,NULL FROM org_sessions WHERE started>0 AND updated>?")
    voice={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calls'").fetchone():
        sources.append("""SELECT v.inputs,v.outputs,v.cached,NULL FROM org_voice_usage v
                          JOIN org_calls c ON c.id=v.call WHERE c.start>?""")
        # A page may disappear without a final receipt. Apply the same
        # stale-call rule as admission even when the member never redials.
        unknown="status='interrupted'"
        if any(r[1]=="usage_final" for r in db.execute("PRAGMA table_info(org_calls)")):
            unknown="coalesce(usage_final=0,status='interrupted')"
        voice=dict(db.execute(f"""SELECT sum(live_seconds) AS voice_seconds,
                   count(*) FILTER(WHERE live_seconds IS NULL OR {unknown}
                     OR (status='live' AND channel='Studio call'
                         AND (expires<=? OR coalesce(last_ping,start)<?))) AS voice_unreported
                   FROM org_calls WHERE start>? AND remote!=''""",(now,now-120,since)).fetchone())
    query="""SELECT sum(input_tokens) AS inputs,sum(output_tokens) AS outputs,sum(cached) AS cached,
                    sum(written) AS writes, sum(input_tokens) FILTER(WHERE cached IS NOT NULL) AS measured,
                    count(*) FILTER(WHERE input_tokens IS NULL OR output_tokens IS NULL) AS unknown
              FROM ("""+" UNION ALL ".join(sources)+")"
    return dict(db.execute(query,[since]*len(sources)).fetchone(),**voice)
