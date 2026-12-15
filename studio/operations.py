"""Read-only public chain observations and optional owner-supplied health reports.

Only poll() does network I/O. No owner data, arbitrary URLs, or credentials
are sent. A moving application head alone says nothing about bridge delivery.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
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
# Destination SplitPausableIsm contracts. The July watchdog and registry
# templates are historical. Use the accepted table and v32Deployment.test.ts.
# Change the storage namespace with any change of deployment.
BRIDGE_DEPLOYMENT = "v32"
BRIDGE_SOURCE = ("https://github.com/syscoin/zksys-bridge/blob/20ceaab28220dce7c6b6a0d8fb53054adc180eb9/"
                 "scripts/deployments/tanenbaum-testnet/README.md#L74-L91")
INBOUND = {
    "USDC": "0x8ab9e56ef85de16530b1c6e7c9e8eb3b4eea16f9",
    "tSYS": "0xaac4ae4ff4ca74bb653fa36c1586c3bc1a8f7be4",
}
OUTBOUND = {
    "USDC": "0xf3764b4bc99a8500e9b3e05d3ad5a9ec1574b3f8",
    "tSYS": "0x6cf4616a1156760a2af6cabb42cf6003cd966923",
}
# Same Sepolia endpoint as the pinned deployment, also published by
# https://ethereum.publicnode.com/. No credentials or alternative upstream.
SEPOLIA = (f"Tanenbaum to Sepolia {BRIDGE_DEPLOYMENT} pause flags", "ethereum-sepolia-rpc.publicnode.com", 11155111)
ROUTE_READS = {"tanenbaum_rpc": INBOUND, "bridge_reverse": OUTBOUND}
BRIDGE_CHECKS = frozenset(("bridge_routes", "bridge_reverse"))
BRIDGE_OBSERVATIONS = frozenset("observation-" + key.replace("_", "-") for key in BRIDGE_CHECKS)
ARCHIVED_BRIDGE = ("This investigation used older bridge controls. "
                   f"Check the {BRIDGE_DEPLOYMENT} pause flags for current status.")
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
CHECKS["bridge_routes"] = (f"Sepolia to Tanenbaum {BRIDGE_DEPLOYMENT} pause flags", RPC["tanenbaum_rpc"][1])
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


def sample_id(key):
    """Preserve public IDs while isolating samples and alerts for each deployment."""
    return f"{key}@{BRIDGE_DEPLOYMENT}" if key in BRIDGE_CHECKS else key


def has_archived_bridge(sources):
    """Previously frozen citations have no deployment pin. Keep them historical."""
    return any(isinstance(source, dict) and isinstance(source.get("id"), str) and source["id"] in BRIDGE_OBSERVATIONS
               and source.get("source_pin") != BRIDGE_SOURCE for source in sources or ())


_SAMPLE_KEYS = {sample_id(key): key for key in CHECKS}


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


_FLAG = r"(paused|unpaused|unknown)"
_PAUSE_READING = re.compile(
    rf"USDC {_FLAG} · tSYS {_FLAG} · latest block ([0-9,]+) · "
    rf"(?:recent finalized state unavailable|finalized reading (?:agrees|shows USDC {_FLAG}, tSYS {_FLAG})"
    r" at block ([0-9,]+))(?: · [0-9]+ ms from this host)?")


def bridge_flags(row):
    """Decode only the monitor's exact pause format for summaries and engineering."""
    match = _PAUSE_READING.fullmatch(row["detail"])
    if not match or type(row["head"]) is not int or match[3] != f"{row['head']:,}":
        return None
    latest = {"USDC": match[1], "tSYS": match[2]}
    final = {}
    if match[6]:
        number = match[6].replace(",", "")
        if not 1 <= len(number) <= 16 or int(number) > row["head"] or f"{int(number):,}" != match[6]:
            return None
        final = {"USDC": match[4], "tSYS": match[5]} if match[4] else latest
        if int(number) == row["head"] and latest != final:
            return None
    if row["status"] != _flag_status(latest, final):
        return None
    return latest, final


def _flag_status(latest, final):
    if "paused" in latest.values() or "paused" in final.values():
        return "warning"
    if "unknown" in latest.values():
        return "unavailable"
    if not final or "unknown" in final.values():
        return "waiting"
    return "healthy"


def _block_ref(header):
    digest = header["hash"]
    if not isinstance(digest, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", digest) or not int(digest, 16):
        raise ValueError()
    return _quantity(header["number"]), _quantity(header["timestamp"]), digest.lower()


def _routes(host, chain, routes, headers, now, delta, since):
    # Resolve each tag once. Pin calls to those numeric heights and compare
    # their hashes with the original headers in the second batch. This
    # checks a single endpoint, not an independent finality or delivery proof.
    current = _block_ref(headers[2])
    head, timestamp, _ = current
    blocks = [current]
    try:
        settled = _block_ref(headers[3])
        height, stamp, _ = settled
        if height < head and settled[2] != current[2] and 0 < stamp <= timestamp and now - stamp <= 3600:
            blocks.append(settled)
    except (KeyError, ValueError, TypeError):
        settled = None
    calls = [("eth_chainId", [])]
    for number, _, _ in blocks:
        calls.append(("eth_getBlockByNumber", [hex(number), False]))
        calls += [("eth_call", [{"to": address, "data": "0x5c975abb"}, hex(number)])
                  for address in routes.values()]
    results = _rpc_results(host, chain, calls)
    if _block_ref(results[2]) != current:
        raise _Unavailable("The latest block changed during the check. Pause settings are unknown.")
    latest = _flags(results, routes, 3)
    detail = " · ".join(f"{token} {flag}" for token, flag in latest.items())
    final = latest if settled == current else {}
    if len(blocks) == 2:
        try:
            if _block_ref(results[5]) == settled:
                final = _flags(results, routes, 6)
        except (KeyError, ValueError, TypeError):
            pass
    status = _flag_status(latest, final)
    if not final:
        note = "recent finalized state unavailable"
    elif latest == final and "unknown" not in final.values():
        note = "finalized reading agrees"
    else:
        note = "finalized reading shows " + ", ".join(f"{k} {v}" for k, v in final.items())
    if final:
        note += f" at block {settled[0]:,}"
    return _sample(status, f"{detail} · latest block {head:,} · {note}", now, head, delta, since)


def _rpc_results(host, chain, calls):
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
    return results


def _rpc(key, prior, now):
    _, host, chain = SEPOLIA if key == "bridge_reverse" else RPC[key]
    calls = [("eth_chainId", []), ("eth_getBlockByNumber", ["latest", False])]
    genesis = key == "zksys_rpc"
    if genesis:
        calls.append(("eth_syncing", []))
    if genesis or key in ROUTE_READS:
        calls.append(("eth_getBlockByNumber", ["finalized", False]))
    results = _rpc_results(host, chain, calls)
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
                try:
                    readings[route_id] = _routes(host, chain, ROUTE_READS[key], results, now, delta, since)
                except _Unavailable as error:
                    readings[route_id] = _sample("unavailable", str(error), now)
                except (KeyError, TypeError, ValueError, RecursionError, AttributeError):
                    readings[route_id] = _sample("unavailable", "Could not verify the pause settings at this block.", now)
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


class OperatorReportError(ValueError):
    """Only fixed diagnostics are safe to show in the monitor and CLI."""


def _operator_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError()
    return fields


def _operator_constant(_):
    # Python's decoder otherwise accepts NaN and Infinity outside JSON.
    raise ValueError()


def _operator_json(file, limit=4096):
    """Bounded local JSON only. Never echo an external path, key or value."""
    def opener(path, flags):
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    try:
        with open(file, "rb", opener=opener) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError()
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        raise
    except OSError:
        raise OperatorReportError("Unreadable operator report. Use a readable regular file without a symlink.") from None
    if len(raw) > limit:
        raise OperatorReportError(f"Operator report too large. Keep it within {limit // 1024} KiB.")
    try:
        report = json.loads(raw, object_pairs_hook=_operator_fields, parse_constant=_operator_constant)
    except (ValueError, RecursionError):
        raise OperatorReportError("Invalid operator report. Use valid JSON with no repeated fields.") from None
    if not isinstance(report, dict) or type(report.get("chain_id")) is not int or report["chain_id"] != 57057:
        raise OperatorReportError("Unverified network. Supply a Genesis testnet report with chain_id 57057.")
    return report


def _operator_readings(report, now):
    at = report.get("observed_at")
    if type(at) is not int or at <= 0:
        raise OperatorReportError("Missing or invalid observed_at. Provide the original sample time in Unix seconds.")
    if at > now:
        raise OperatorReportError("Operator report is future-dated. Check the clocks and use Unix seconds.")
    if set(report) - set(OPERATOR) - {"chain_id", "observed_at"}:
        raise OperatorReportError("Unexpected fields. Export only the documented operator summary.")
    readings = {}
    for key, label in OPERATOR.items():
        value = report.get(key)
        idle = key == "sequencer" and value == "idle"
        if key not in report:
            readings[key] = _sample("unavailable", f"No reading for {label} in this report. Health is unknown.")
        elif not idle and value not in ("healthy", "degraded", "paused", "down", "unknown"):
            readings[key] = _sample("unavailable", "Invalid operator status. Check the allowed values.")
        elif now - at > REPORT_TTL:
            readings[key] = _sample("stale", "Operator report expired. Check the observer for a new sample.", at)
        elif idle:
            readings[key] = _sample("healthy", IDLE_REPORT, at)
        else:
            status = {"healthy": "healthy", "unknown": "unavailable"}.get(value, "warning")
            readings[key] = _sample(status, f"Operator reports {value}.", at)
    return readings


def _operator(path, now):
    """Only an explicit operator observation can confirm on-demand idle."""
    try:
        return _operator_readings(_operator_json(Path(path).parent / OPERATOR_FILE), now)
    except FileNotFoundError:
        detail = "No operator report connected. Provide operator-health.json in the Studio data folder."
    except OperatorReportError as error:
        detail = str(error)
    return {key: _sample("unavailable", detail) for key in OPERATOR}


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
        prior = {_SAMPLE_KEYS[r["check_id"]]: r for r in db.execute(
            "SELECT * FROM operations_samples WHERE at=(SELECT max(at) FROM operations_samples)")
            if r["check_id"] in _SAMPLE_KEYS}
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
        db.execute("""DELETE FROM operations_samples WHERE at < ?
                      OR (at >= ? AND check_id IN (SELECT value FROM json_each(?)))""",
                   (now - KEEP, now, json.dumps(list(_SAMPLE_KEYS))))
        db.executemany("""INSERT INTO operations_samples
            (check_id, at, observed_at, status, detail, head, delta, since_at)
            VALUES (:id,:at,:observed_at,:status,:detail,:head,:delta,:since_at)""",
            [dict(reading, id=sample_id(key), at=now) for key, reading in readings.items()])
    return True


def _operator_gap(row):
    """Keep an explicit unknown distinct from a missing or expired reading."""
    if row and row["observed_at"]:
        if row["status"] in ("healthy", "warning"):
            return None
        if row["status"] == "stale":
            return "expired"
        if row["status"] == "unavailable" and row["detail"] == "Operator reports unknown.":
            return "unknown"
    return "missing"


def _summary(checks):
    responding = sum(checks[key]["status"] in ("healthy", "warning") for key in RPC)
    progress = {"healthy": "blocks advancing", "warning": "block height regressed",
                "waiting": "block production unconfirmed"}
    head = checks["zksys_head"]["status"]
    notes = [f"{responding} of {len(RPC)} Syscoin RPCs responding", f"zkSYS {progress.get(head, head)}"]
    warnings = sum(row["status"] == "warning" for row in checks.values())
    unavailable = sum(row["status"] in ("unavailable", "stale") for key, row in checks.items()
                      if key not in OPERATOR)
    gaps = [_operator_gap(checks[key]) for key in OPERATOR if key in checks]
    pauses = []
    for key, direction in (("bridge_routes", "Inbound"), ("bridge_reverse", "Outbound")):
        routes = checks[key]
        if routes["status"] == "warning":
            flags = bridge_flags(routes)
            if flags:
                warnings -= 1
                latest, final = flags
                paused = " and ".join(k for k, flag in latest.items() if flag == "paused")
                if final == latest:
                    pauses.append(f"{direction} {paused} paused")
                elif paused:
                    note = "finalized flags differ" if final else "finalized flags unavailable"
                    notes.append(f"{direction} {paused} paused at latest, {note}")
                else:
                    settled = " and ".join(k for k, flag in final.items() if flag == "paused")
                    notes.append(f"{direction} {settled} paused at finalized, latest flags differ")
        elif routes["status"] == "waiting":
            notes.append(f"{direction} finalized reading pending" if routes["observed_at"]
                         else f"{direction} {BRIDGE_DEPLOYMENT} pause check pending")
        elif routes["status"] == "stale":
            notes.append(f"{direction} pause settings unavailable")
            unavailable -= 1
    same_poll = checks["bridge_routes"]["observed_at"] == checks["bridge_reverse"]["observed_at"]
    if same_poll and len(pauses) == 2 and all("USDC and tSYS" in note for note in pauses):
        notes.append(f"{BRIDGE_DEPLOYMENT} USDC and tSYS paused both ways")
    elif same_poll and all(checks[key]["status"] == "healthy" and bridge_flags(checks[key])
                           for key in BRIDGE_CHECKS):
        notes.append(f"{BRIDGE_DEPLOYMENT} USDC and tSYS flags unpaused both ways")
    else:
        notes.extend(pauses)
    if warnings:
        notes.append(f"{warnings} warning" + ("s" if warnings != 1 else ""))
    if unavailable:
        notes.append(f"{unavailable} public check" + ("s" if unavailable != 1 else "") + " unavailable")
    for gap in ("missing", "expired", "unknown"):
        count = gaps.count(gap)
        if count:
            notes.append(f"{count} operator signal{'s' if count != 1 else ''} {gap}")
    return " · ".join(notes)


def state(db_path, *, now=None, db=None, include_operator=True):
    """Return local observations. Age the last pass even if the sampler has stopped."""
    now = int(time.time()) if now is None else now
    enabled = _enabled()
    keys = {sid: key for sid, key in _SAMPLE_KEYS.items() if include_operator or key not in OPERATOR}
    history = {key: [] for key in keys.values()}
    checked = None
    if enabled and (db is not None or Path(db_path).is_file()):
        with (nullcontext(db) if db is not None else closing(connect(db_path))) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='operations_samples'").fetchone():
                # Keep archived readings under normal retention. Filter before
                # pagination so a retiring sampler cannot displace this history.
                for row in db.execute("""SELECT * FROM operations_samples
                        WHERE check_id IN (SELECT value FROM json_each(?)) ORDER BY at DESC LIMIT ?""",
                                      (json.dumps(list(keys)), HISTORY * len(keys))):
                    history[keys[row["check_id"]]].append(row)
                    checked = checked or row["at"]
    checks = {}
    for key, records in history.items():
        label, source = CHECKS[key]
        rows = records[:HISTORY]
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
        if key in BRIDGE_CHECKS:
            inbound = key == "bridge_routes"
            checks[key].update(deployment=BRIDGE_DEPLOYMENT, source_pin=BRIDGE_SOURCE,
                               chain_id=RPC["tanenbaum_rpc"][2] if inbound else SEPOLIA[2],
                               pause_controls=dict(INBOUND if inbound else OUTBOUND))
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
    # "Latest on zkSYS Bridge" asks for project news. Keep explicit monitor
    # subjects and let the regular status check recognize health or pauses.
    if (re.search(r"\b(?:syscoin|zksys)[ -]bridge\b", text)
            and not re.search(r"\b(?:flags?|controls?|routes?|validators?|relayers?|watchdog|"
                              r"blocks?|heights?|rpcs?|sequenc\w*)\b", text)):
        text = re.sub(r"\b(?:latest|happening|going on|progress|up with)\b", "", text)
    # The deployment number by itself also appears in ordinary release questions.
    controls = re.search(rf"\b{re.escape(BRIDGE_DEPLOYMENT)} (?:(?:inbound|outbound|reverse) )?"
                         r"(?:controls|pause (?:controls|flags|settings))\b", text)
    idle = IDLE_INTENT.search(text)
    followup = re.fullmatch(r"(?:what|how) about (?:the |our )?(?:(?:mainnet|testnet|syscoin|zksys|genesis|"
                            r"nevm|tanenbaum|gateway) )*(?:rpcs?|explorers?|sequencers?|full nodes?)\s*[?.!]*", text)
    if (not (idle or controls) and re.search(r"\b(latest|new|happening|going on|progress|current)\b", text)
            and not re.search(r"\b(networks?|health|status|up|down|rpcs?|sequenc\w*|blocks?|heads?|heights?|"
                              r"nodes?|fullnodes?|explorers?|blockbook|validators?|bridge|servers?|gateway|"
                              r"(?:outbound|inbound|reverse) routes?)\b", text)):
        return set()
    status = re.search(r"\b(status|health|healthy|healthcheck|up|down|ok|okay|issues?|working|running|"
                       r"online|offline|live|alive|stuck|stalled|stale|in sync|out of sync|"
                       r"advancing|progress|moving|lagging|behind|"
                       r"syncing|synced|outages?|(?:un)?paused|pause (?:flags?|settings|controls?)|"
                       r"producing|sequencing|produced|current|latest|check|"
                       r"doing|happening|going on|how (?:is|are)|how['’]s|head|height|alerts?|latency|responding)\b", text)
    if not (idle or followup or status or controls):
        return set()
    if gateway_only(text):
        return {"unsupported_gateway"}
    selected = set()
    genesis = re.search(r"\b(zksys|genesis)\b", text)
    if re.search(r"\bsequenc\w*\b", text):
        selected.update(("zksys_rpc", "zksys_head", "sequencer"))
    if re.search(r"\brpcs?\b", text):
        selected.update(("zksys_rpc",) if genesis else RPC)
    if (controls or re.search(r"\b(bridge|validators?|watchdog|relayer|sepolia|(?:reverse|inbound|outbound) routes?)\b", text)
            or re.search(r"\b(usdc|tsys)\b", text) and re.search(r"\b((?:un)?paused?|routes?|both ways)\b", text)):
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
        pair = bridge_flags(row)
        if not pair or pair[0] != pair[1] or len(set(pair[0].values())) != 1:
            return ""
        flags.append(pair[0]["USDC"])
    if len(set(flags)) > 1:
        return ""
    direction = "in both directions" if len(routes) == 2 else names[routes[0]]
    sentences = [f"The {BRIDGE_DEPLOYMENT} testnet controls show USDC and tSYS are {flags[0]} {direction}.",
                 "The latest and finalized pause flags agree."]
    reports, uncertain, missing = [], [], []
    for key, subject in (("bridge", "the bridge is"), ("validators", "the validators are")):
        row = checks.get(key)
        gap = _operator_gap(row)
        if gap is None:
            condition = row["detail"].removeprefix("Operator reports ").removesuffix(".")
            reports.append(f"{subject} {condition}")
        elif gap == "unknown":
            uncertain.append("bridge" if key == "bridge" else "validator")
        elif key == "validators":
            missing.append("Validator health is unknown because the reading expired." if gap == "expired"
                           else "Validator health is unknown because no valid reading was provided.")
        else:
            missing.append("There’s no current bridge operator report." +
                           (" The last one expired." if gap == "expired" else ""))
    if reports:
        sentences.append("The operator reports " + " and ".join(reports) + ".")
    if uncertain:
        sentences.append("The current operator report lists " + " and ".join(uncertain) + " health as unknown.")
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
    gap = _operator_gap(operator)
    if gap is None:
        condition = operator["detail"].removeprefix("Operator reports ")
        lead = f"The operator reports the zkSYS Genesis sequencer is {condition} The {observed}"
        if operator["status"] == "warning" or operator["detail"] == IDLE_REPORT:
            return lead
        if asking_idle:
            return lead + " The report doesn’t say whether it’s idle."
        if head["status"] == "waiting":
            return lead + " Genesis produces blocks on demand. No new block was confirmed."
        return lead
    reason = {"expired": "The operator report expired.", "missing": "There’s no current operator report.",
              "unknown": "The current operator report lists sequencer status as unknown."}[gap]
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
    gaps = {key: _operator_gap(row) for key, row in checks.items() if key in OPERATOR}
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
        visible = [row for row in visible if not gaps.get(row["id"])]
        for gap, prefix in (("missing", "No current operator data for "),
                            ("expired", "Operator readings expired for "),
                            ("unknown", "The operator reports unknown status for ")):
            names = [OPERATOR[key] for key, value in gaps.items() if value == gap]
            if names:
                lines.append(prefix + ", ".join(names) + ".")
    for item in sorted(visible, key=lambda row: row["status"] != "warning"):
        status = "unknown" if gaps.get(item["id"]) == "unknown" else item["status"]
        reading = f"{item['label']} ({status}) — {item['detail']}"
        if item["id"] in OPERATOR and item["observed_at"]:
            when = datetime.fromtimestamp(item["observed_at"], timezone.utc).strftime("%H:%M:%S UTC")
            reading += f" Reported at {when}."
        lines.append(reading)
    if "zksys_head" in selected:
        if IDLE_INTENT.search(text) and checks.get("sequencer", {}).get("detail") != IDLE_REPORT:
            if gaps.get("sequencer") == "unknown":
                lines.append("The current report cannot confirm whether the sequencer is idle.")
            else:
                lines.append("No fresh operator report confirms that the sequencer is idle.")
        lines.append("Genesis produces blocks on demand. An idle testnet can go without new blocks. "
                     "The public height alone cannot show pending transactions or confirm sequencer uptime.")
    if selected.intersection(BRIDGE_CHECKS):
        lines.append("These checks read pause settings. They cannot confirm delivery or validator health.")
    if selected.intersection(("core_node", "testnet_node")):
        lines.append("Core readings cover Blockbook’s backend, with no direct check of operator-owned nodes.")
    if any(value in ("missing", "expired") for value in gaps.values()):
        lines.append("For missing or expired readings, check operator-health.json.")
    return "\n".join(lines)
