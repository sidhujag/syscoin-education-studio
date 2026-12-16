"""Read public observations and normalize testnet reports."""
from contextlib import closing, nullcontext
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import time
from .org_store import connect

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

_SAMPLE_KEYS = {sample_id(key): key for key in CHECKS}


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


def _duration(seconds):
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m"
    return f"{seconds // 60}m" if seconds >= 120 else f"{seconds}s"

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
