"""Opt-in, fixed public observations. Members can read the cache but cannot trigger requests."""
from contextlib import closing
from datetime import datetime
from http.client import HTTPSConnection, HTTPException
import json
import os
import secrets
import time

from . import operations as ops, org_briefs, org_observations as observations, org_store, research_feed


# A deployment opt-in covers this exact set. Never derive targets from a request, task or response.
CHAINS = ("zksys", "tanenbaum")
REPOS = ("syscoin/syscoin", "syscoin/zksync-os-server", "syscoin/zksync-os",
         "syscoin/go-ethereum", "syscoin/zksys-bridge", "syscoin/syscoin-bridge", "syscoin/pali-wallet")
ROUTES = ("pulls", "releases")
LEASE = 45
GAP = 30


def enabled():
    return os.environ.get("STUDIO_PUBLIC_READINGS") == "1"


def _at(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.utcoffset() is None:
        raise ValueError
    return int(when.timestamp())


def _changes(repo, route, rows, now):
    """Retain canonical links, dates, approved version tags and broad topics only."""
    if not isinstance(rows, list) or len(rows) > 6:
        raise ValueError
    items = []
    for row in rows:
        if route == "pulls":
            if row.get("merged_at"):
                kind, at = "merged", _at(row["merged_at"])
            elif row["state"] == "open":
                kind, at = "open", _at(row["updated_at"])
            elif row["state"] == "closed":
                continue
            else:
                raise ValueError
            if type(row["number"]) is not int or row["html_url"] != f"https://github.com/{repo}/pull/{row['number']}":
                raise ValueError
            title = row["title"]
        else:
            if row["draft"] is not False or row["prerelease"] is not False:
                continue
            kind, at, title = "release", _at(row["published_at"]), row["tag_name"]
            if not isinstance(title,str) or row["html_url"] != f"https://github.com/{repo}/releases/tag/{title}":
                raise ValueError
        if not 0 < at <= now:
            raise ValueError
        entry = dict(kind=kind, at=at, title=title, url=row["html_url"])
        item = org_briefs._change(repo, route, now, entry, now)
        if item:
            if route == "pulls":
                entry["title"] = item.topic or "change"
            items.append(entry)
    return items


def _github(repo, route, now):
    if repo not in REPOS or route not in ROUTES:
        raise ValueError
    # A release list can establish an empty sample without interpreting a 404 as success.
    suffix = research_feed.ROUTES["pulls"] if route == "pulls" else "releases?per_page=6"
    headers = {"User-Agent":"Syscoin-Studio", "Accept":"application/vnd.github+json",
               "X-GitHub-Api-Version":"2026-03-10"}
    with closing(HTTPSConnection("api.github.com", timeout=4)) as client:
        client.request("GET", f"/repos/{repo}/{suffix}", headers=headers)
        with client.getresponse() as response:
            hold = 0
            if response.status in (403, 429) or response.getheader("X-RateLimit-Remaining") == "0":
                def seconds(header):
                    value = response.getheader(header) or ""
                    return int(value) if len(value) <= 10 and value.isdecimal() else 0
                hold = max(now + 60, now + seconds("Retry-After"), seconds("X-RateLimit-Reset"))
                if hold == now + 60:
                    hold = now + research_feed.INTERVAL
            if response.status != 200:
                return [], "limited" if hold else "unavailable", hold
            payload = response.read(ops.MAX_REPLY + 1)
            if len(payload) > ops.MAX_REPLY:
                return [], "oversize", hold
            try:
                return _changes(repo, route, json.loads(payload), now), "", hold
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, OSError):
                return [], "invalid", hold


def _rpc(chain):
    if chain not in CHAINS:
        raise ValueError
    _, host, expected, _ = observations._NETWORKS[chain]
    values = observations._read(host, [("eth_chainId", []), ("eth_blockNumber", [])], time.monotonic()+6)
    if ops._quantity(values[0]) != expected:
        return None, "wrong network"
    return ops._quantity(values[1]), ""


def _installed(db, table):
    return db.table_exists(table)


def install(db):
    db.execute(ops.SCHEMA)
    db.execute(research_feed.SCHEMA)


def _reserve(db, now):
    if _installed(db,"operations_poll"):
        lock = db.execute("SELECT lease_until,started FROM operations_poll WHERE id=1").fetchone()
        if lock and (lock["lease_until"] > now or lock["started"] > now-GAP):
            return
    prior = db.execute("SELECT max(at) FROM operations_samples WHERE check_id='zksys_rpc'").fetchone()[0]
    rpc = prior is None or not 0 <= now-prior < ops.INTERVAL
    due = {(r["repo"],r["route"]):r["next_due"] for r in
           db.execute("SELECT repo,route,next_due FROM research_activity")}
    pair = min(((repo,route) for repo in REPOS for route in ROUTES), key=lambda k:due.get(k,0))
    if due.get(pair,0) > now:
        pair = None
    if not rpc and not pair:
        return
    token = secrets.token_hex(16)
    db.execute("INSERT INTO operations_poll VALUES(1,%s,%s,%s) ON CONFLICT(id) DO UPDATE SET token=excluded.token,lease_until=excluded.lease_until,started=excluded.started", (token,now+LEASE,now))
    return token, rpc, pair


def _record(db, chain, at, head, problem):
    key = chain + "_rpc"
    previous = db.execute("""SELECT head,at FROM operations_samples WHERE check_id=%s
                            ORDER BY at DESC LIMIT 1""",(key,)).fetchone()
    delta = None
    if head is not None and previous and type(previous["head"]) is int and 0 < at-previous["at"] <= ops.STALE_AFTER:
        delta = head-previous["head"]
    status = "unavailable" if problem else "warning" if delta is not None and delta<0 else "healthy"
    for name in ((key,"zksys_head") if chain=="zksys" else (key,)):
        if name == "zksys_head" and status=="healthy" and not delta:
            status="waiting"
        db.execute("""INSERT INTO operations_samples(check_id,at,observed_at,status,detail,head,delta)
                      VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(check_id,at) DO UPDATE SET observed_at=excluded.observed_at,status=excluded.status,detail=excluded.detail,head=excluded.head,delta=excluded.delta,since_at=NULL""", (name,at,None if problem else at,status,problem,head,delta))
        db.execute("""DELETE FROM operations_samples WHERE check_id=%s AND at NOT IN
                      (SELECT at FROM operations_samples WHERE check_id=%s ORDER BY at DESC LIMIT %s)""",
                   (name,name,ops.HISTORY))


def _save(db, pair, now, items, problem, hold):
    db.executemany("INSERT INTO research_activity(repo,route) VALUES(%s,%s) ON CONFLICT(repo,route) DO NOTHING",
                   ((repo,route) for repo in REPOS for route in ROUTES))
    db.execute("""UPDATE research_activity SET last_checked=%s,next_due=%s,problem=%s,
               failures=CASE WHEN %s='' THEN 0 ELSE failures+1 END,
               last_success=CASE WHEN %s='' THEN %s ELSE last_success END,items=%s
               WHERE repo=%s AND route=%s""", (now,now+research_feed.INTERVAL,problem,problem,
                    problem,now,org_store.compact(items),*pair))
    if hold:
        db.execute("""UPDATE research_activity SET next_due=greatest(%s,next_due)
                      WHERE repo = ANY(%s) AND route IN ('pulls','releases')""",
                   (hold,list(REPOS)))


def tick(service, clock=time.time):
    """One lease covers up to two RPCs and one GitHub page. No lock spans I/O."""
    if not enabled():
        return False
    from . import cloud_service_authority as authority
    swarm = service.swarm
    def active(db):
        return enabled() and not authority.shutdown(swarm)
    with org_store.database(swarm.db_path, write=True) as db:
        if not active(db):
            return False
        epoch = org_store.settings(db)["epoch"]
        started = int(clock())
        plan = _reserve(db, started)
        if not plan:
            return False
    token, rpc, pair = plan
    def current(db):
        return (active(db) and org_store.settings(db)["epoch"] == epoch and started <= int(clock()) < started+LEASE
                and db.execute("SELECT 1 FROM operations_poll WHERE id=1 AND token=%s", (token,)).fetchone())
    readings = {}
    for chain in CHAINS if rpc else ():
        with org_store.database(swarm.db_path) as db:
            if not current(db):
                return False
        try:
            readings[chain] = _rpc(chain)
        except (ValueError, TypeError, KeyError, RecursionError, observations._Incomplete):
            readings[chain] = (None, "invalid response")
        except (HTTPException, OSError, ops._Unavailable):
            readings[chain] = (None, "unavailable")
    if pair:
        with org_store.database(swarm.db_path) as db:
            if not current(db):
                return False
        try:
            changes = _github(*pair,int(clock()))
        except (HTTPException, OSError):
            changes = ([], "unavailable", 0)
    with org_store.database(swarm.db_path,write=True) as db:
        if not current(db):
            return False
        for chain,result in readings.items():
            _record(db,chain,started,*result)
        if pair:
            _save(db,pair,started,*changes)
        db.execute("UPDATE operations_poll SET token=NULL,lease_until=0 WHERE id=1")
    return True


def network(db, now, which="rpc"):
    """A dated reading. Raw responses and untrusted saved descriptions never enter prompts."""
    chains = CHAINS if which=="rpc" else (which,)
    items, lines, sources = [], [], []
    for chain in chains:
        name, _, expected, url = observations._NETWORKS[chain]
        key = chain+"_rpc"
        rows = db.execute("""SELECT status,at,observed_at,head,delta,detail FROM operations_samples
                            WHERE check_id=%s ORDER BY at DESC LIMIT %s""", (key,ops.HISTORY)).fetchall() if (
            enabled() and _installed(db,"operations_samples")) else []
        row = rows[0] if rows else None
        at = row["at"] if row else None
        age = now-at if at is not None and 0<at<=now else None
        head = delta = None
        if not row:
            state = "pending" if enabled() else "off"
            detail = "waiting for the first sample" if enabled() else "sampling is off"
        elif age is None or age > ops.STALE_AFTER:
            state,detail = "stale","stale or invalid sample time"
        elif row["status"] not in ("healthy","warning") or type(row["head"]) is not int or row["observed_at"]!=at:
            state = "unavailable"
            detail = row["detail"] if row["detail"] in ("wrong network","invalid response") else "unavailable"
        else:
            head,delta = row["head"],row["delta"]
            state = "warning" if delta is not None and delta<0 else "observed"
            detail = f"chain ID {expected}, block {head:,}"
            if delta is not None:
                detail += f" ({delta:+,})"
        line = f"{name} — {detail}"
        if age is not None:
            line += f" · {ops._duration(age)} ago"
        lines.append(line)
        sources.append({"title":name+" testnet settings","url":url})
        items.append(dict(id=key,label=name,status=state,head=head,delta=delta,age_seconds=age,
            checked_at=at,observed_at=at if head is not None else None,
            history=[{f:r[f] for f in ("at","observed_at","head","status")} for r in reversed(rows)]))
    states = {item["status"] for item in items}
    state = next(s for s in ("off","stale","unavailable","warning","pending","observed") if s in states)
    at = max((item["checked_at"] for item in items if item["checked_at"]),default=None)
    prefix = f"Testnet readings at {observations._stamp(at)}. " if at and at<=now else ""
    return dict(title="Public RPC samples · "+state,
                body=prefix+". ".join(lines)+". Height alone cannot establish liveness, finality or settlement.",
                items=items, sources=sources, attention=state in ("warning","unavailable","stale"),
                status=state, sampled_at=at, public_cache=which)


def status(db, now, *, running):
    """Compact owner status, rendered in Remote work beside the worker's existing heartbeat."""
    if not enabled():
        return None
    from . import org_signals
    research = org_signals._read(org_signals._research,db,now) or dict(
        fresh=0,total=len(REPOS)*len(ROUTES),failed=0,stale=0,oldest_seconds=None,latest_check_seconds=None,status="pending")
    snapshot = network(db,now)
    lines = ["Public readings" if running else "Public readings paused"]
    for item in snapshot["items"]:
        label = item["label"]+" "+(f"#{item['head']:,}" if item["head"] is not None else item["status"])
        if item["status"]=="warning":
            label += " · height fell"
        if item["age_seconds"] is not None:
            label += f" ({ops._duration(item['age_seconds'])} ago)"
        lines.append(label)
    github = f"GitHub {research['fresh']}/{research['total']} fresh"
    if research["status"]=="pending":
        github += ", waiting"
    if research["stale"]:
        github += f", {research['stale']} stale"
    if research["failed"]:
        github += f", {research['failed']} failed"
    if research["oldest_seconds"] is not None:
        github += f", oldest fresh check {ops._duration(research['oldest_seconds'])} ago"
    elif research["latest_check_seconds"] is not None:
        github += f", last check {ops._duration(research['latest_check_seconds'])} ago"
    return dict(summary=" · ".join([*lines,github]),research=research,
                testnet=snapshot["status"],sampled_at=snapshot["sampled_at"])
