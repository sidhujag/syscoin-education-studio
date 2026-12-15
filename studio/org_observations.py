"""Internal engineering observations and a fixed, read-only testnet exercise."""

from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
import re
import sqlite3
import time

from . import operations as ops


# The public RPC and chain ID pairs are pinned to the Syscoin references below.
# Only the owner-triggered testnet function uses the network.
_NETWORKS = {
    "zksys": ("zkSYS Genesis", "rpc-zk.tanenbaum.io", 57057, "https://docs.syscoin.org/docs/reference/zksys"),
    "tanenbaum": ("Tanenbaum NEVM", "rpc.tanenbaum.io", 5700, "https://docs.syscoin.org/docs/reference/nevm"),
}
_STATUS = {"title": "Syscoin networks and explorers", "url": "https://docs.syscoin.org/docs/intro/status"}
_ROUTES = {"title": "Genesis bridge routes and receipts", "url": _NETWORKS["zksys"][3]}
_CALL = {"title": "Read-only eth_call", "url": "https://ethereum.org/developers/docs/apis/json-rpc/#eth_call"}


def _explorer(chain):
    name, host, _ = ops.EXPLORERS[chain + "_explorer"]
    return {"title": name, "url": f"https://{host}/"}


def _result(title, body, sources, attention):
    return {"title": title, "body": body, "sources": [dict(item) for item in sources], "attention": attention}


def _stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _fresh(at, now, limit):
    return type(at) in (int, float) and 0 < at <= now and now - at <= limit


def _operator(row, now):
    """Never reuse the free text of a stored reading, even in the owner view."""
    if row["status"] == "stale":
        return "unknown (report expired)"
    if _fresh(row.get("observed_at"), now, ops.REPORT_TTL):
        if row["status"] == "healthy":
            if row["id"] == "sequencer" and row["detail"] == ops.IDLE_REPORT:
                return "idle, waiting for transactions"
            if row["detail"] == "Operator reports healthy.":
                return "healthy"
        if row["status"] == "warning":
            for label in ("down", "degraded", "paused"):
                if row["detail"] == f"Operator reports {label}.":
                    return label
    return "unknown"


# Exact formats emitted by operations._routes, including the optional timing
# suffix. Partial or old readings never become affirmative pause settings.
_FLAG = r"(paused|unpaused|unknown)"
_FLAGS = re.compile(
    rf"USDC {_FLAG} · tSYS {_FLAG} · latest block ([0-9,]+) · "
    rf"(finalized reading agrees|recent finalized state unavailable|finalized reading shows USDC {_FLAG}, tSYS {_FLAG})"
    r"(?: · [0-9]+ ms from this host)?")


def _flags(row, now):
    """Return the latest and finalized reading for one direction and its priority."""
    if row.get("status") == "stale":
        return "pause settings unknown (stale reading)", True
    if not _fresh(row.get("observed_at"), now, ops.STALE_AFTER):
        return "no current pause reading", bool(row.get("observed_at"))
    match = _FLAGS.fullmatch(row["detail"])
    if not match or type(row["head"]) is not int or match[3] != f"{row['head']:,}":
        return "pause settings unavailable", True

    def pair(usdc, tsys):
        return f"USDC and tSYS {usdc}" if usdc == tsys else f"USDC {usdc}, tSYS {tsys}"

    latest = pair(match[1], match[2])
    if match[4] == "finalized reading agrees":
        flags = match[1], match[2]
        paused = "paused" in flags
        if "unknown" in flags or row["status"] != ("warning" if paused else "healthy"):
            return "inconsistent pause readings", True
        return f"{latest} at latest and finalized blocks", paused
    final = pair(match[5], match[6]) if match[5] else "unknown"
    return f"latest {latest}, finalized {final}", True


def _genesis(rows, now):
    rpc, head = rows["zksys_rpc"], rows["zksys_head"]
    if not _fresh(rpc["observed_at"], now, ops.STALE_AFTER) or rpc["status"] not in ("healthy", "warning"):
        return "Current RPC and block progress are unknown.", True
    if (type(rpc["head"]) is not int or rpc["head"] != head["head"]
            or rpc["observed_at"] != head["observed_at"]):
        return "RPC responded without a matching block reading.", True
    height = f"block {head['head']:,}"
    if head["status"] == "warning":
        return f"The reported height fell to {height}.", True
    if rpc["status"] == "warning":
        return f"RPC responded at {height}. Sync is unconfirmed.", True
    if head["status"] == "healthy" and type(head["delta"]) is int and head["delta"] > 0:
        return f"RPC advanced by {head['delta']:,} to {height}.", False
    if head["status"] == "waiting":
        return (f"RPC responded at {height}. Blocks are produced on demand. "
                "Height alone cannot distinguish idle from stalled."), False
    return f"RPC responded at {height}. Block progress is unconfirmed.", True


def engineering(db_path, now, *, include_operator=True):
    """Read the monitor only. Regenerate with include_operator=False before sharing."""
    try:
        snapshot = ops.state(db_path, now=now)
    except (sqlite3.Error, OSError):
        return _result("Network readings unavailable", "Check the local monitor and wait for a complete reading.",
                       [_STATUS], True)
    if not snapshot["enabled"]:
        return _result("Network monitoring is off", "Enable monitoring before assessing current service health.",
                       [_STATUS], False)
    # An operator heartbeat alone must not refresh the public observation time.
    at = max((row["history"][-1]["at"] for row in snapshot["checks"]
              if row["id"] not in ops.OPERATOR and row["history"]), default=None)
    if at is None:
        return _result("Waiting for the first network check", "Check again after the next monitor cycle.",
                       [_STATUS], False)
    if not _fresh(at, now, ops.STALE_AFTER):
        last = f"The last public check was at {_stamp(at)}." if 0 < at <= now else "Check the monitor clock."
        return _result("Network readings are stale", f"{last} Current health is unknown. "
                       "Wait for a fresh snapshot before diagnosing a service.", [_STATUS], True)

    rows = {row["id"]: row for row in snapshot["checks"]}
    progress, check_head = _genesis(rows, now)
    lines = [f"Testnet readings at {_stamp(at)}. zkSYS Genesis — {progress}"]
    check_routes = False
    for key, direction in (("bridge_routes", "Sepolia → Tanenbaum"), ("bridge_reverse", "Tanenbaum → Sepolia")):
        flags, issue = _flags(rows[key], now)
        lines.append(f"{direction} — {flags}.")
        check_routes |= issue
    lines.append("Pause settings cannot confirm transfer delivery.")
    other = [ops.CHECKS[key][0] for key in ("zksys_explorer", "tanenbaum_rpc", "tanenbaum_explorer",
                                           "testnet_explorer", "testnet_node")
             if rows[key]["status"] in ("warning", "unavailable", "stale")]
    if other:
        lines.append("Also check " + ", ".join(other) + ".")

    problems = []
    if include_operator:
        labels = {key: _operator(rows[key], now) for key in ops.OPERATOR}
        lines.append("Operator status — " + " · ".join(f"{key} {label}" for key, label in labels.items()) + ".")
        problems = [key for key, label in labels.items() if label in ("down", "degraded", "paused")]
    else:
        lines.append("Public readings cannot confirm sequencer, server or validator health.")

    if problems:
        title = f"Operator reports {problems[0]} {labels[problems[0]]}"
        action = "Compare the next independent operator reading with public progress before declaring recovery."
    elif check_head or other:
        title = "Check Genesis block progress" if check_head else "Check testnet RPC and explorer agreement"
        action = "Compare the affected RPC height with its explorer on the next check."
    elif check_routes:
        title = "Review testnet bridge pause settings"
        action = "Compare the latest and finalized flags for that direction, then check the destination receipt."
    else:
        title = "Testnet engineering snapshot"
        action = "For the next known transaction, compare its receipt with the Genesis explorer."
    lines.append(action)
    sources = [_STATUS, _ROUTES, _explorer("zksys"), _explorer("tanenbaum")]
    return _result(title, "\n".join(lines), sources, bool(problems or check_head or other or check_routes))


class _Incomplete(Exception):
    """Only fixed, safe messages are passed to the result."""


def _read(host, calls, deadline):
    # Reuse direct HTTPS with the monitor's four-second timeout and response
    # size limit. No redirection, environment credentials or automatic retry.
    if time.monotonic() + 4 > deadline:
        raise TimeoutError
    replies = ops._request(host, calls)
    if time.monotonic() >= deadline:
        raise TimeoutError
    if not isinstance(replies, list) or len(replies) != len(calls):
        raise ValueError
    values = {}
    for item in replies:
        ident = item["id"]
        if (item["jsonrpc"] != "2.0" or type(ident) is not int or not 1 <= ident <= len(calls)
                or ident in values):
            raise ValueError
        if "error" in item:
            if calls[ident - 1][0] == "eth_call":
                raise _Incomplete("The endpoint rejected the fixed eth_call. Check call support at this height.")
            raise _Incomplete("The endpoint rejected a required chain or block read. Try again after the next check.")
        values[ident] = item["result"]
    return [values[n] for n in range(1, len(calls) + 1)]


def _block(host, expected, tag, deadline):
    chain, block = _read(host, [("eth_chainId", []), ("eth_getBlockByNumber", [tag, False])], deadline)
    if ops._quantity(chain) != expected:
        raise _Incomplete(f"The RPC returned the wrong network. Confirm the published testnet chain ID {expected}.")
    if not block:
        raise _Incomplete("The RPC returned no block. Check this testnet’s explorer before retrying.")
    height, timestamp = ops._quantity(block["number"]), ops._quantity(block["timestamp"])
    digest = block["hash"]
    if (not re.fullmatch(r"0x[0-9a-fA-F]{64}", digest) or int(digest, 16) == 0
            or timestamp == 0 or timestamp > time.time() + 120):
        raise ValueError
    return height, timestamp, digest.lower()


def testnet(chain):
    """Exercise SHA-256 on one selected testnet using a constant, zero-value eth_call."""
    if type(chain) is not str or chain not in _NETWORKS:
        raise ValueError("Choose zksys or tanenbaum.")
    name, host, expected, reference = _NETWORKS[chain]
    sources = [{"title": f"{name} testnet settings", "url": reference}, _explorer(chain), _CALL]
    deadline = time.monotonic() + 12
    try:
        block = _block(host, expected, "latest", deadline)
        height, timestamp, digest = block
        tag = hex(height)
        age = max(0, int(time.time()) - timestamp)
        if chain == "tanenbaum" and age > 1800:
            raise _Incomplete(f"The latest block ({height:,}) is {ops._duration(age)} old. Check the explorer "
                              "for a newer block before running the simulation.")
        # SHA-256 is the EVM precompile at 0x02 (go-ethereum/core/vm/contracts.go).
        # Only the validated numeric height is derived from the endpoint.
        vector = b"abc"
        call = {"to": "0x0000000000000000000000000000000000000002", "value": "0x0", "data": "0x" + vector.hex()}
        result, = _read(host, [("eth_call", [call, tag])], deadline)
        if result in (None, "", "0x"):
            raise _Incomplete("The read-only call returned no digest. Check SHA-256 support on this testnet.")
        if not re.fullmatch(r"0x[0-9a-fA-F]{64}", result):
            raise ValueError
        # Recheck the numeric height after the call. This does not guarantee
        # hash-pinned or finalized execution (see EIP-1898).
        if _block(host, expected, tag, deadline) != block:
            raise _Incomplete("The block changed during the check. Compare the explorer and retry on a stable block.")
        if result.lower() != "0x" + sha256(vector).hexdigest():
            raise _Incomplete(f"The SHA-256 result at block {height:,} differed from the local digest. "
                              "Check the same block in the explorer before repeating the calculation.")
    except _Incomplete as exc:
        reason = str(exc)
    except TimeoutError:
        reason = "The read-only check timed out. Check the public RPC before retrying."
    except (OSError, HTTPException, ops._Unavailable):
        reason = "The public RPC did not complete the check. Check endpoint availability before retrying."
    except (ValueError, KeyError, TypeError, RecursionError):
        reason = "The public RPC returned an invalid or incomplete response. Recheck the published testnet endpoint."
    else:
        body = (f"Checked at {_stamp(time.time())} on chain ID {expected}. SHA-256 of “abc” matched the local "
                f"digest at block {height:,} ({_stamp(timestamp)}). Block hash {digest} matched before and after "
                "the zero-value eth_call.")
        title = f"{name} testnet SHA-256 check passed"
        if chain == "zksys" and age > ops.REPORT_TTL:
            title += f" at older block {height:,}"
            body += f" This block is {ops._duration(age)} old. Genesis produces blocks on demand."
        body += " This read-only result cannot establish current block production, finality or settlement."
        return _result(title, body + " No transaction was sent.", sources, False)
    return _result(f"{name} testnet SHA-256 check incomplete", reason + " No transaction was sent.", sources, True)
