"""Read-only public chain observations and optional owner-supplied health reports.

Only poll() does network I/O. No owner data, arbitrary URLs, or credentials
are sent. A moving application head alone says nothing about bridge delivery.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import stat
import time
from uuid import uuid4

from .capabilities import connect

# https://docs.syscoin.org/docs/reference/{nevm,zksys}
RPC = {
    "zksys_rpc": ("zkSYS Genesis testnet RPC", "rpc-zk.tanenbaum.io", 57057),
    "tanenbaum_rpc": ("Tanenbaum NEVM testnet RPC", "rpc.tanenbaum.io", 5700),
    "nevm_rpc": ("Syscoin NEVM mainnet RPC", "rpc.syscoin.org", 57),
}
# https://docs.syscoin.org/docs/dev-resources/documentation/javascript-sdk-ref/blockbook
BLOCKBOOK = {
    "core": ("Syscoin mainnet", "blockbook.syscoin.org", "Syscoin", "main"),
    "testnet": ("Tanenbaum testnet", "blockbook-dev.syscoin.org", "Syscoin Testnet", "test"),
}
# Explorer origins from Syscoin's network status. Both run Blockscout.
# https://docs.blockscout.com/devs/apis/rpc/block#get-the-latest-block-number
EXPLORERS = {
    "zksys_explorer": ("zkSYS Genesis testnet explorer", "explorer-zk.tanenbaum.io", "zksys_rpc"),
    "tanenbaum_explorer": ("Tanenbaum NEVM testnet explorer", "explorer.tanenbaum.io", "tanenbaum_rpc"),
}
EXPLORER_PATH = "/api?module=block&action=eth_block_number&id=1"
# Public destinationSplitPausableIsm contracts from syscoin/zksys-bridge
# 20ceaab28220dce7c6b6a0d8fb53054adc180eb9, scripts/watchdog/config.tanenbaum-testnet.json
# and scripts/deployments/tanenbaum-testnet/deployment.yaml (both directions).
# scripts/watchdog/src/pause.ts isPaused() reads paused() (selector 0x5c975abb).
INBOUND = {
    "USDC": "0x948D218BDa2e52Fd9Ac9Bf2445270CB50F5a478b",
    "tSYS": "0xA735291439cEDb7dDC079713D01c1A2f56563E07",
}
OUTBOUND = {
    "USDC": "0x8E85Da9DF7501E691BdF3f97F11b69024380C30a",
    "tSYS": "0xa8856947cb3e263F262f9258d7aef16F7eb2b4B6",
}
# Same Sepolia endpoint as the pinned deployment, also published by
# https://ethereum.publicnode.com/. No credentials or alternative upstream.
SEPOLIA = ("Tanenbaum to Sepolia pause flags", "ethereum-sepolia-rpc.publicnode.com", 11155111)
ROUTE_READS = {"tanenbaum_rpc": INBOUND, "bridge_reverse": OUTBOUND}
BRIDGE_CHECKS = frozenset(("bridge_routes", "bridge_reverse"))
RPC_HOSTS = {entry[1] for entry in RPC.values()} | {SEPOLIA[1]}
GET_PATHS = {entry[1]: "/api/v2" for entry in BLOCKBOOK.values()}
GET_PATHS.update({entry[1]: EXPLORER_PATH for entry in EXPLORERS.values()})
OPERATOR_FILE = "operator-health.json"
IDLE_REPORT = "Operator reports idle, waiting for transactions."
IDLE_INTENT = re.compile(
    r"\b(idle|on[- ]demand|waiting (?:for|on) (?:(?:a|the|a new|the next) )?(?:transactions?|txs?))\b", re.I)
OPERATOR = {
    "sequencer": "sequencer process", "bridge": "bridge", "validators": "bridge validators",
    "servers": "servers",
}
CHECKS = {key: (label, host) for key, (label, host, _) in RPC.items()}
CHECKS["zksys_head"] = ("zkSYS Genesis testnet head", RPC["zksys_rpc"][1])
CHECKS["bridge_routes"] = ("Sepolia to Tanenbaum pause flags", RPC["tanenbaum_rpc"][1])
CHECKS["bridge_reverse"] = SEPOLIA[:2]
CHECKS.update({key: (label, host) for key, (label, host, _) in EXPLORERS.items()})
for _key, (_label, _host, _, _) in BLOCKBOOK.items():
    CHECKS[_key + "_explorer"] = (_label + " Blockbook index", _host)
    CHECKS[_key + "_node"] = (_label + " Core backend", _host)
CHECKS.update({key: ("zkSYS testnet " + label, OPERATOR_FILE) for key, label in OPERATOR.items()})

INTERVAL = 60
STALE_AFTER = 180
REPORT_TTL = 300
KEEP = 86400
HISTORY = 12
MAX_REPLY = 524288
SCHEMA = """
CREATE TABLE IF NOT EXISTS operations_poll(
 id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, lease_until INTEGER, started INTEGER);
CREATE TABLE IF NOT EXISTS operations_samples(
 check_id TEXT NOT NULL, at INTEGER NOT NULL, observed_at INTEGER,
 status TEXT NOT NULL, detail TEXT NOT NULL, head INTEGER, delta INTEGER, since_at INTEGER,
 PRIMARY KEY(check_id,at));
CREATE INDEX IF NOT EXISTS operations_time ON operations_samples(at);
"""


def init(db_path):
    with closing(connect(db_path)) as db, db:
        db.executescript(SCHEMA)


def _enabled():
    return os.getenv("STUDIO_MONITOR") == "1"


class _Unavailable(Exception):
    """Only fixed, owner-safe messages belong here."""


def _request(host, calls=None):
    """Direct TLS to a fixed host. Never follow redirects or include environment credentials."""
    if host not in (RPC_HOSTS if calls else GET_PATHS):
        raise _Unavailable("Unrecognized public data source.")
    headers = {"Accept": "application/json", "User-Agent": "syscoin-studio"}
    with closing(HTTPSConnection(host, timeout=4)) as client:
        if calls:
            headers["Content-Type"] = "application/json"
            body = [{"jsonrpc": "2.0", "id": n, "method": method, "params": params}
                    for n, (method, params) in enumerate(calls, 1)]
            client.request("POST", "/", json.dumps(body).encode(), headers)
        else:
            client.request("GET", GET_PATHS[host], headers=headers)
        with client.getresponse() as response:
            if response.status != 200:
                if response.status in (502, 503, 504):
                    raise HTTPException()
                raise _Unavailable(f"HTTP {response.status} from the public endpoint.")
            raw = response.read(MAX_REPLY + 1)
            if len(raw) > MAX_REPLY:
                raise _Unavailable("Public reply exceeded the read limit.")
            return json.loads(raw)


def _fetch(host, calls=None):
    for attempt in range(2):
        try:
            return _request(host, calls)
        except (OSError, HTTPException):
            if attempt:
                raise _Unavailable("Public endpoint did not respond successfully.") from None
            time.sleep(0.25)


def _height(value):
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError()
    return value


def _quantity(value):
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{1,14}", value):
        raise ValueError()
    return _height(int(value, 16))


def _sample(status, detail, at=None, head=None, delta=None, since=None):
    return dict(status=status, detail=detail, observed_at=at, head=head, delta=delta, since_at=since)


def signal_status(key, reading):
    """A fresh observation of an old chain head means the flags are unavailable.

    The UI still shows 'stale'. Expired polling snapshots have no head and
    cannot serve as new evidence. Private reports never use this exception.
    """
    if key in BRIDGE_CHECKS and reading["status"] == "stale" and reading.get("head") is not None:
        return "unavailable"
    return reading["status"]


def _duration(seconds):
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m"
    return f"{seconds // 60}m" if seconds >= 120 else f"{seconds}s"


def _movement(previous, head, now):
    if not previous or previous["head"] is None or not 0 < now - previous["at"] <= STALE_AFTER:
        return None, now, "waiting for a second reading"
    delta = head - previous["head"]
    if delta:
        return delta, now, f"{delta:+,} in {_duration(now - previous['at'])}"
    since = previous["since_at"] or previous["at"]
    return 0, since, f"unchanged for {_duration(now - since)}"


def _flags(results, routes, start):
    # Only canonical 32-byte Solidity bools count. An empty result is not false.
    values = {"0x" + "0" * 63 + "1": "paused", "0x" + "0" * 64: "unpaused"}
    flags = {}
    for n, token in enumerate(routes, start):
        value = results.get(n)
        flags[token] = values.get(value, "unknown") if isinstance(value, str) else "unknown"
    return flags


def _routes(results, routes, now, head, timestamp, delta, since):
    latest = _flags(results, routes, 3)
    detail = " · ".join(f"{token} {flag}" for token, flag in latest.items())
    try:
        finalized = _quantity(results[5]["number"])
        finalized_time = _quantity(results[5]["timestamp"])
        if finalized > head or finalized_time > timestamp or now - finalized_time > 3600:
            raise ValueError()
        final = _flags(results, routes, 6)
    except (KeyError, ValueError, TypeError):
        final = {}
    # These are independent tag reads, not a proof of settlement or relay activity.
    status = "healthy"
    if "paused" in latest.values() or "paused" in final.values():
        status = "warning"
    elif "unknown" in latest.values():
        status = "unavailable"
    elif not final or "unknown" in final.values():
        status = "waiting"
    if not final:
        note = "recent finalized state unavailable"
    elif latest == final and "unknown" not in final.values():
        note = "finalized reading agrees"
    else:
        note = "finalized reading shows " + ", ".join(f"{k} {v}" for k, v in final.items())
    return _sample(status, f"{detail} · latest block {head:,} · {note}", now, head, delta, since)


def _rpc(key, prior, now):
    _, host, chain = SEPOLIA if key == "bridge_reverse" else RPC[key]
    calls = [("eth_chainId", []), ("eth_getBlockByNumber", ["latest", False])]
    genesis = key == "zksys_rpc"
    if genesis:
        calls += [("eth_syncing", []), ("eth_getBlockByNumber", ["finalized", False])]
    elif key in ROUTE_READS:
        for tag in ("latest", "finalized"):
            if tag == "finalized":
                calls.append(("eth_getBlockByNumber", [tag, False]))
            calls += [("eth_call", [{"to": address, "data": "0x5c975abb"}, tag])
                      for address in ROUTE_READS[key].values()]
    replies = _fetch(host, calls)
    if not isinstance(replies, list):
        raise ValueError()
    results = {}
    for item in replies:
        ident = item["id"]
        if (item.get("jsonrpc") != "2.0" or type(ident) is not int or not 1 <= ident <= len(calls)
                or ident in results):
            raise ValueError()
        results[ident] = None if "error" in item else item.get("result")
    if _quantity(results[1]) != chain:
        raise _Unavailable(f"Unexpected network. Expected chain {chain}.")
    head = _quantity(results[2]["number"])
    block_time = _quantity(results[2]["timestamp"])
    if not block_time or block_time > now + 120:
        raise _Unavailable("Unexpected block timestamp.")
    delta, since, movement = _movement(prior.get(key), head, now)
    age = _duration(max(0, now - block_time))
    status = "healthy"
    detail = f"Chain {chain} · block {head:,}"
    if not genesis:
        if (delta or 0) < 0 or now - block_time > (180 if key == "bridge_reverse" else 1800):
            status = "warning"
        readings = {key: _sample(status, f"{detail} · {movement} · block age {age}", now, head, delta, since)}
        if key in ROUTE_READS:
            route_id = "bridge_routes" if key == "tanenbaum_rpc" else key
            if status == "healthy":
                readings[route_id] = _routes(results, ROUTE_READS[key], now, head, block_time, delta, since)
            else:
                network = "Sepolia" if key == "bridge_reverse" else "Tanenbaum"
                reason = f"height fell by {-delta:,}" if (delta or 0) < 0 else "stale block"
                notice = f"{network} RPC returned block {head:,} ({reason}, {age} old). Current pause settings are unknown."
                readings[route_id] = _sample("stale", notice, now, head, delta, since)
        return readings
    syncing = results.get(3)
    if syncing is not False:
        status = "warning"
        detail += " · syncing" if isinstance(syncing, dict) or syncing is True else " · sync unknown"
    else:
        detail += " · no sync in progress"
    try:
        finalized = _quantity(results[4]["number"])
        if finalized > head:
            raise ValueError()
        detail += f" · RPC finalized {finalized:,}"
    except (KeyError, TypeError, ValueError):
        detail += " · RPC finality unknown"
    # An idle testnet can produce no blocks. Neither silence nor eth_syncing
    # establishes whether the private sequencer is serving submitted work.
    progress = "waiting"
    if (delta or 0) < 0:
        progress = "warning"
    elif delta and syncing is False and now - block_time <= REPORT_TTL:
        progress = "healthy"
    note = f"Block {head:,} · {movement} · block age {age}"
    if progress == "waiting":
        note += " · new block production unconfirmed"
    return {
        key: _sample(status, detail, now, head, delta, since),
        "zksys_head": _sample(progress, note, now, head, delta, since),
    }


def _blockbook(key, prior, now):
    _, host, coin, network = BLOCKBOOK[key]
    response = _fetch(host)
    index, node = response["blockbook"], response["backend"]
    if index["coin"] != coin or node["chain"] != network:
        raise _Unavailable("Wrong network reported by Blockbook.")
    indexed = _height(index["bestHeight"])
    blocks = _height(node["blocks"])
    headers = _height(node["headers"])
    if type(index["inSync"]) is not bool:
        raise ValueError()
    index_ok = index["inSync"] and not index.get("initialSync") and abs(indexed - blocks) <= 1
    readings = {}
    for suffix, head, ok, detail in [
        ("_explorer", indexed, index_ok, f"Indexed {indexed:,} · " + ("in sync" if index_ok else "check index sync")),
        ("_node", blocks, abs(headers - blocks) <= 1, f"Blockbook backend {blocks:,} · {headers:,} headers"),
    ]:
        ident = key + suffix
        delta, since, movement = _movement(prior.get(ident), head, now)
        status = "healthy" if ok and (delta or 0) >= 0 and now - since < 1800 else "warning"
        readings[ident] = _sample(status, detail + " · " + movement, now, head, delta, since)
    return readings


def _explorer(key, prior, now):
    data = _fetch(EXPLORERS[key][1])
    if (data.get("jsonrpc") != "2.0" or type(data.get("id")) not in (int, str)
            or str(data["id"]) != "1" or "error" in data):
        raise ValueError()
    head = _quantity(data["result"])
    delta, since, movement = _movement(prior.get(key), head, now)
    status = "warning" if (delta or 0) < 0 else "healthy"
    return {key: _sample(status, f"Blockscout {head:,} · {movement}", now, head, delta, since)}


def _public(key, prior, now):
    fetch = _blockbook if key in BLOCKBOOK else _explorer if key in EXPLORERS else _rpc
    start = time.monotonic()
    try:
        readings = fetch(key, prior, now)
        elapsed = round((time.monotonic() - start) * 1000)
        row = readings[key + "_explorer" if key in BLOCKBOOK else key]
        row["detail"] += f" · {elapsed} ms from this host"
        return readings
    except _Unavailable as error:
        detail = str(error)
    except (KeyError, TypeError, ValueError, RecursionError, AttributeError):
        detail = "Invalid or incomplete public response."
    if key in BLOCKBOOK:
        return {key + suffix: _sample("unavailable", detail, now) for suffix in ("_node", "_explorer")}
    result = {key: _sample("unavailable", detail, now)}
    if key == "zksys_rpc":
        result["zksys_head"] = _sample("unavailable", "No verified Genesis head from the public RPC.", now)
    elif key == "tanenbaum_rpc":
        result["bridge_routes"] = _sample("unavailable", "No verified Tanenbaum RPC reading.", now)
    return result


def _operator_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError()
    return fields


def _operator(path, now):
    """Read only the allowlisted testnet report. A watcher may explicitly
    supply "sequencer": "idle" for a healthy service awaiting transactions.
    No public block age or missing operator report establishes that condition.
    """
    try:
        fd = os.open(Path(path).parent / OPERATOR_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError()
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError()
        report = json.loads(raw, object_pairs_hook=_operator_fields)
        at = report["observed_at"]
        if (type(at) is not int or not 0 < at <= now or type(report["chain_id"]) is not int
                or report["chain_id"] != 57057 or set(report) - set(OPERATOR) - {"chain_id", "observed_at"}):
            raise ValueError()
    except FileNotFoundError:
        return {key: _sample("unavailable", "No operator report connected.") for key in OPERATOR}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return {key: _sample("unavailable", "Invalid or unreadable testnet report.") for key in OPERATOR}
    readings = {}
    for key in OPERATOR:
        value = report.get(key)
        idle = key == "sequencer" and value == "idle"
        if not idle and value not in ("healthy", "degraded", "paused", "down", "unknown"):
            readings[key] = _sample("unavailable", "No valid operator reading.")
        elif now - at > REPORT_TTL:
            readings[key] = _sample("stale", "Operator report expired.", at)
        elif idle:
            readings[key] = _sample("healthy", IDLE_REPORT, at)
        else:
            status = {"healthy": "healthy", "unknown": "unavailable"}.get(value, "warning")
            readings[key] = _sample(status, f"Operator reports {value}.", at)
    return readings


def poll(swarm, *, now=None):
    """Reserve a cycle across processes and atomically store one complete snapshot."""
    if not _enabled():
        return False
    path = swarm.db_path
    now = int(time.time()) if now is None else now
    token = uuid4().hex
    init(path)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT * FROM operations_poll WHERE id=1").fetchone()
        if last and last["started"] <= now and (last["lease_until"] > now or now - last["started"] < INTERVAL):
            return False
        db.execute("REPLACE INTO operations_poll VALUES(1,?,?,?)", (token, now + 90, now))
        prior = {r["check_id"]: r for r in db.execute(
            "SELECT * FROM operations_samples WHERE at=(SELECT max(at) FROM operations_samples)")}
    readings = _operator(path, now)
    sources = [*RPC, *BLOCKBOOK, *EXPLORERS, "bridge_reverse"]
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        for group in pool.map(lambda key: _public(key, prior, now), sources):
            readings.update(group)
    for key, (_, _, rpc) in EXPLORERS.items():
        item, reference = readings[key], readings[rpc]["head"]
        if item["head"] is None:
            continue
        if reference is None:
            if item["status"] == "healthy":
                item["status"] = "waiting"
            item["detail"] += " · RPC comparison unavailable"
            continue
        difference = item["head"] - reference
        if abs(difference) > 3:
            item["status"] = "warning"
        item["detail"] += f" · {difference:+,} vs RPC" if difference else " · matches RPC height"
    with closing(connect(path)) as db, db:
        if not db.execute("UPDATE operations_poll SET lease_until=0, token=NULL WHERE token=?", (token,)).rowcount:
            return False
        db.execute("DELETE FROM operations_samples WHERE at < ? OR at >= ?", (now - KEEP, now))
        db.executemany("""INSERT INTO operations_samples
            (check_id, at, observed_at, status, detail, head, delta, since_at)
            VALUES (:id,:at,:observed_at,:status,:detail,:head,:delta,:since_at)""",
            [dict(reading, id=key, at=now) for key, reading in readings.items()])
    return True


def _summary(checks):
    responding = sum(checks[key]["status"] in ("healthy", "warning") for key in RPC)
    progress = {"healthy": "blocks advancing", "warning": "block height regressed",
                "waiting": "block production unconfirmed"}
    head = checks["zksys_head"]["status"]
    notes = [f"{responding} of {len(RPC)} Syscoin RPCs responding", f"zkSYS {progress.get(head, head)}"]
    warnings = sum(row["status"] == "warning" for row in checks.values())
    unavailable = sum(row["status"] in ("unavailable", "stale") for key, row in checks.items()
                      if key not in OPERATOR)
    missing = sum(checks[key]["status"] in ("unavailable", "stale") for key in OPERATOR)
    pauses = []
    for key, direction in (("bridge_routes", "Inbound"), ("bridge_reverse", "Outbound")):
        routes = checks[key]
        if routes["status"] == "warning":
            latest = routes["detail"].split(" · latest")[0]
            paused = [token for token in INBOUND if f"{token} paused" in latest]
            if paused:
                pauses.append(f"{direction} {' and '.join(paused)} paused")
                warnings -= 1
        elif routes["status"] == "waiting":
            notes.append(f"{direction} finalized reading pending")
        elif routes["status"] == "stale":
            notes.append(f"{direction} pause settings unavailable")
            unavailable -= 1
    if len(pauses) == 2 and all("USDC and tSYS" in note for note in pauses):
        notes.append("USDC and tSYS paused both ways")
    else:
        notes.extend(pauses)
    if warnings:
        notes.append(f"{warnings} warning" + ("s" if warnings != 1 else ""))
    if unavailable:
        notes.append(f"{unavailable} public check" + ("s" if unavailable != 1 else "") + " unavailable")
    if missing:
        notes.append(f"{missing} operator signal" + ("s" if missing != 1 else "") + " missing")
    return " · ".join(notes)


def state(db_path, *, now=None):
    """Return local observations. Age the last pass even if the sampler has stopped."""
    now = int(time.time()) if now is None else now
    enabled = _enabled()
    history = {key: [] for key in CHECKS}
    checked = None
    if enabled and Path(db_path).is_file():
        with closing(connect(db_path)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='operations_samples'").fetchone():
                for row in db.execute("SELECT * FROM operations_samples ORDER BY at DESC LIMIT ?",
                                      (HISTORY * len(CHECKS),)):
                    if row["check_id"] in history:
                        history[row["check_id"]].append(row)
                        checked = checked or row["at"]
    checks = {}
    for key, (label, source) in CHECKS.items():
        rows = history[key][:HISTORY]
        if not enabled:
            item = _sample("disabled", "Monitoring is off.")
        elif not rows:
            item = _sample("waiting", "Waiting for the first check.")
        else:
            latest = rows[0]
            item = dict(latest)
            if not 0 <= now - latest["at"] <= STALE_AFTER:
                item = _sample("stale", "No recent check. Last sample is out of date.", latest["observed_at"])
            elif key in OPERATOR and latest["observed_at"] and now - latest["observed_at"] > REPORT_TTL:
                item = _sample("stale", "Operator report expired.", latest["observed_at"])
        checks[key] = {
            "id": key, "label": label, "source": source,
            **{field: item[field] for field in ("status", "detail", "observed_at", "head", "delta")},
            "history": [{f: r[f] for f in ("at", "observed_at", "head", "status")} for r in reversed(rows)],
        }
    if not enabled:
        summary = "Network monitoring is off."
    elif checked is None:
        summary = "Waiting for the first network check."
    elif not 0 <= now - checked <= STALE_AFTER:
        summary = "Network checks are stale. Current health is unknown."
    else:
        summary = _summary(checks)
    return {"enabled": enabled, "checked_at": checked, "summary": summary, "checks": list(checks.values())}


def bridge_checks(text):
    """Restrict a direction-specific question to its destination chain."""
    inbound = re.search(r"\b(inbound|from sepolia|to tanenbaum)\b|(?:→|->)\s*tanenbaum\b", text, re.I)
    outbound = re.search(r"\b(outbound|reverse|to sepolia|from tanenbaum)\b|(?:→|->)\s*sepolia\b", text, re.I)
    if bool(inbound) == bool(outbound) or re.search(r"\bboth (ways|directions)\b", text, re.I):
        return BRIDGE_CHECKS
    return {"bridge_routes" if inbound else "bridge_reverse"}


def gateway_only(text):
    """The zkSYS Gateway is separate from the monitored Genesis application chain."""
    if not re.search(r"\bgateway\b", text, re.I):
        return False
    other_names = re.sub(r"\bzksys[ -]+gateway\b|\bgateway (?:of|for) zksys\b", "", text, flags=re.I)
    return not re.search(r"\b(zksys|genesis|edge(?:chain)?)\b", other_names, re.I)


def _topics(text):
    """Only intercept explicit operations questions, leaving commissions and explanations alone."""
    text = text.casefold().strip()
    if (not text or len(text) > 360 or re.search(
            r"\b(explain|write|create|make|research|commission|campaign|episode|video|article|post|publish|"
            r"desk|schedule|compare|tutorial|deploy|restart|install|fix|configure|why|how does|how do|"
            r"what does|what is meant by|differences?|different|"
            r"upstream|releases?|road ?map|planned|plans|news|prs?|pull requests?|development|merged|"
            r"review|commits?|versions?|design|whitepaper|repo|github|draft|updates?|capacity|throughput)\b", text)):
        return set()
    idle = IDLE_INTENT.search(text)
    followup = re.fullmatch(r"(?:what|how) about (?:the |our )?(?:(?:mainnet|testnet|syscoin|zksys|genesis|"
                            r"nevm|tanenbaum|gateway) )*(?:rpcs?|explorers?|sequencers?|full nodes?)\s*[?.!]*", text)
    if (not idle and re.search(r"\b(latest|new|happening|going on|progress|current)\b", text)
            and not re.search(r"\b(networks?|health|status|up|down|rpcs?|sequenc\w*|blocks?|heads?|heights?|"
                              r"nodes?|fullnodes?|explorers?|blockbook|validators?|bridge|servers?|gateway|"
                              r"(?:outbound|inbound|reverse) routes?)\b", text)):
        return set()
    status = re.search(r"\b(status|health|healthy|healthcheck|up|down|ok|okay|issues?|working|running|"
                       r"online|offline|live|alive|stuck|stalled|stale|in sync|out of sync|"
                       r"advancing|progress|moving|lagging|behind|"
                       r"syncing|synced|outages?|paused|producing|sequencing|produced|current|latest|check|"
                       r"doing|happening|going on|how (?:is|are)|how['’]s|head|height|alerts?|latency|responding)\b", text)
    if not (idle or followup or status):
        return set()
    if gateway_only(text):
        return {"unsupported_gateway"}
    selected = set()
    genesis = re.search(r"\b(zksys|genesis)\b", text)
    if re.search(r"\bsequenc\w*\b", text):
        selected.update(("zksys_rpc", "zksys_head", "sequencer"))
    if re.search(r"\brpcs?\b", text):
        selected.update(("zksys_rpc",) if genesis else RPC)
    if (re.search(r"\b(bridge|validators?|watchdog|relayer|sepolia|(?:reverse|inbound|outbound) routes?)\b", text)
            or re.search(r"\b(usdc|tsys)\b", text) and re.search(r"\b(paused|routes?|both ways)\b", text)):
        selected.update(bridge_checks(text), ("bridge", "validators"))
    if re.search(r"\bservers?\b", text):
        selected.add("servers")
    if re.search(r"\b(explorers?|blockbook)\b", text):
        selected.update(("zksys_explorer",) if genesis else (key for key in CHECKS if key.endswith("_explorer")))
    if re.search(r"\b((?:full|core) nodes?|fullnodes?)\b", text):
        selected.update(("core_node", "testnet_node"))
    if not selected and genesis:
        selected.update(("zksys_rpc", "zksys_head", "sequencer"))
    if not selected and re.search(r"\bnevm\b", text):
        selected.update(("nevm_rpc", "tanenbaum_rpc"))
    if not selected and re.search(r"\b(networks?|testnet|tanenbaum|mainnet|syscoin|infrastructure)\b", text):
        selected.update(CHECKS)
    if "mainnet" in text and "testnet" not in text:
        if selected and not selected.intersection(("nevm_rpc", "core_explorer", "core_node")):
            return {"unsupported_mainnet"}
        selected.intersection_update(("nevm_rpc", "core_explorer", "core_node"))
    elif "mainnet" not in text and re.search(r"\b(tanenbaum|testnet)\b", text):
        selected.difference_update(("nevm_rpc", "core_explorer", "core_node"))
    return selected


def _bridge_brief(checks):
    """Only summarize matching, complete readings. Keep exceptions fully visible."""
    names = {"bridge_routes": "from Sepolia to Tanenbaum", "bridge_reverse": "from Tanenbaum to Sepolia"}
    routes = [key for key in names if key in checks]
    if not routes or not checks.keys() <= BRIDGE_CHECKS | {"bridge", "validators"}:
        return ""
    if len({checks[key]["observed_at"] for key in routes}) > 1:
        return ""  # Don't combine different checks into a single two-way result.
    # Match only the complete, internally consistent output of _routes. A
    # warning can also mean the finalized flag differs from the latest one.
    flags = []
    for key in routes:
        row = checks[key]
        if row["head"] is None or not row["observed_at"] or row["status"] not in ("healthy", "warning"):
            return ""
        flag = "paused" if row["status"] == "warning" else "unpaused"
        # _public appends the request duration to the outbound reading.
        detail = re.sub(r" · \d+ ms from this host$", "", row["detail"])
        if detail != f"USDC {flag} · tSYS {flag} · latest block {row['head']:,} · finalized reading agrees":
            return ""
        flags.append(flag)
    if len(set(flags)) > 1:
        return ""
    direction = "in both directions" if len(routes) == 2 else names[routes[0]]
    sentences = [f"USDC and tSYS are {flags[0]} {direction} on the testnet bridge."]
    if flags[0] == "paused":
        sentences.append("The latest and finalized readings agree.")
    reports, missing = [], []
    for key, subject in (("bridge", "the bridge is"), ("validators", "the validators are")):
        row = checks.get(key)
        if row and row["status"] in ("healthy", "warning") and row["observed_at"]:
            condition = row["detail"].removeprefix("Operator reports ").removesuffix(".")
            reports.append(f"{subject} {condition}")
        elif key == "validators":
            missing.append("Validator health is unknown.")
        else:
            missing.append("There’s no current bridge operator report.")
    if reports:
        sentences.append("The operator reports " + " and ".join(reports) + ".")
    sentences.extend(missing)
    sentences.append("I can’t verify individual transfers.")
    return " ".join(sentences)


def _sequencer_brief(checks, *, asking_idle=False):
    if set(checks) != {"zksys_rpc", "zksys_head", "sequencer"}:
        return ""
    rpc, head, operator = (checks[key] for key in ("zksys_rpc", "zksys_head", "sequencer"))
    if (rpc["status"] != "healthy" or "finality unknown" in rpc["detail"]
            or head["status"] not in ("waiting", "healthy") or head["head"] is None
            or head["head"] != rpc["head"] or not head["observed_at"] or head["observed_at"] != rpc["observed_at"]
            or head["status"] == "waiting" and head["delta"]):
        return ""
    activity = "advanced to" if head["status"] == "healthy" else "RPC responded at"
    observed = f"testnet {activity} block {head['head']:,}."
    if operator["status"] in ("healthy", "warning") and operator["observed_at"]:
        condition = operator["detail"].removeprefix("Operator reports ")
        lead = f"The operator reports the zkSYS Genesis sequencer is {condition} The {observed}"
        if operator["status"] == "warning" or operator["detail"] == IDLE_REPORT:
            return lead
        if asking_idle:
            return lead + " The report doesn’t say whether it’s idle."
        if head["status"] == "waiting":
            return lead + " Genesis produces blocks on demand. No new block was confirmed."
        return lead
    reason = ("The operator report expired." if operator["status"] == "stale"
              else "There’s no current operator report.")
    lead = f"The zkSYS Genesis {observed} {reason}"
    if head["status"] == "waiting":
        return lead + " Genesis produces blocks on demand. I can’t tell whether the sequencer is idle or stalled."
    if asking_idle:
        return lead + " I can’t confirm whether the sequencer is idle."
    return lead + " Sequencer health is unknown."


def answer(db_path, text):
    selected = _topics(text)
    if not selected:
        return None
    scope = ""
    if re.search(r"\bgateway\b", text, re.I):
        scope = "Gateway health is unknown. Studio has no Gateway monitor. "
    elif "sequencer" in selected and (re.search(r"\bsequencers\b", text, re.I)
                                      or not re.search(r"\b(zksys|genesis)\b", text, re.I)):
        scope = "Sequencer coverage is limited to the zkSYS Genesis testnet. "
    if "unsupported_gateway" in selected:
        return scope.strip()
    if "unsupported_mainnet" in selected:
        return scope + "I only have zkSYS, bridge and operator coverage for the Genesis testnet."
    snapshot = state(db_path)
    if not snapshot["checked_at"]:
        return scope + snapshot["summary"] + " I have no current readings."
    stamp = datetime.fromtimestamp(snapshot["checked_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = [item for item in snapshot["checks"] if item["id"] in selected]
    if all(signal_status(row["id"], row) == "stale" for row in rows):
        return scope + f"Last check at {stamp}. These readings are stale. Current health is unknown."
    checks = {row["id"]: row for row in rows}
    brief = _bridge_brief(checks) or _sequencer_brief(checks, asking_idle=bool(IDLE_INTENT.search(text)))
    # A separate lead paragraph lets both clients fold the underlying readings.
    lead = scope + (brief + "\n\n" if brief else "")
    lines = [lead + f"Last check at {stamp}."]
    visible = rows
    if len(rows) > 5:
        groups = []
        for label, keys in (("RPCs", RPC), ("Blockscout", EXPLORERS),
                            ("Blockbook indexes", ("core_explorer", "testnet_explorer")),
                            ("Core backends", ("core_node", "testnet_node"))):
            group = [row for row in rows if row["id"] in keys]
            if group:
                groups.append(f"{label} {sum(row['status'] == 'healthy' for row in group)}/{len(group)}")
        if groups:
            lines.append("Healthy checks — " + " · ".join(groups))
        visible = [row for row in rows if row["id"] in ("bridge_routes", "bridge_reverse", "zksys_head")
                   or row["status"] != "healthy" or row["id"] in OPERATOR]
        missing = [row for row in visible if row["id"] in OPERATOR and row["status"] in ("unavailable", "stale")]
        if missing:
            visible = [row for row in visible if row not in missing]
            lines.append("No current operator data for " + ", ".join(OPERATOR[row["id"]] for row in missing) + ".")
    for item in sorted(visible, key=lambda row: row["status"] != "warning"):
        reading = f"{item['label']} ({item['status']}) — {item['detail']}"
        if item["id"] in OPERATOR and item["observed_at"]:
            when = datetime.fromtimestamp(item["observed_at"], timezone.utc).strftime("%H:%M:%S UTC")
            reading += f" Reported at {when}."
        lines.append(reading)
    if "zksys_head" in selected:
        if IDLE_INTENT.search(text) and not any(row["id"] == "sequencer" and row["detail"] == IDLE_REPORT for row in rows):
            lines.append("No fresh operator report confirms that the sequencer is idle.")
        lines.append("Genesis produces blocks on demand. An idle testnet can go without new blocks. "
                     "The public height alone cannot show pending transactions or confirm sequencer uptime.")
    if selected.intersection(BRIDGE_CHECKS):
        lines.append("These checks read pause settings. They cannot confirm delivery or validator health.")
    if selected.intersection(("core_node", "testnet_node")):
        lines.append("Core readings cover Blockbook’s backend, with no direct check of operator-owned nodes.")
    if any(row["id"] in OPERATOR and row["status"] in ("unavailable", "stale") for row in rows):
        lines.append("Private services need a fresh operator-health.json report.")
    return "\n".join(lines)
