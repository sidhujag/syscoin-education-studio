"""Read-only client for the local developer RPC workload. No node internals or controller state."""
from hashlib import sha256
from http.client import HTTPConnection
import json
import math
import time

from studio import org_rpc_benchmark

CHAIN = org_rpc_benchmark.GENESIS
HEIGHT = org_rpc_benchmark.fixture(3071)["cases"][0]["expected_height"]
SAMPLE = tuple(1 + n*47 % HEIGHT for n in range(99)) + (HEIGHT,)


def expected(number):
    return sha256(f"zkSYS-{CHAIN}-{number}".encode()).hexdigest()


def probe(port, slot):
    client = HTTPConnection("127.0.0.1", port, timeout=2)
    path = "/"
    ident = steps = pages = 0

    def call(method, *params):
        nonlocal ident, steps, pages
        ident += 1
        request = dict(jsonrpc="2.0", id=ident, method=method, params=params)
        client.request("POST", path, json.dumps(request))
        with client.getresponse() as response:
            raw = response.read(4097)
            if ident == 1 and response.status == 503:
                return None
            if response.status != 200 or len(raw) > 4096:
                raise ValueError("Testnet fixture failed to answer.")
            data = json.loads(raw)
            if (data["jsonrpc"] != "2.0" or type(data["id"]) is not int
                    or data["id"] != ident or "error" in data):
                raise ValueError("Invalid RPC reply.")
            steps += int(response.getheader("X-SQLite-Steps"))
            pages = int(response.getheader("X-SQLite-Bytes"))
            return data["result"]

    try:
        chain = call("eth_chainId")
        serving = chain is not None
        if not serving:
            path = "/canary"
            chain = call("eth_chainId")
        head = int(call("eth_blockNumber"), 16)
        peers = int(call("net_peerCount"), 16)
        version = call("web3_clientVersion")
        genesis = call("eth_getBlockByNumber", "0x0", False)["hash"].removeprefix("0x")
        times, results, errors, steps = [], [], 0, 0
        start = time.monotonic_ns()
        for n in SAMPLE:
            before = time.monotonic_ns()
            block = call("eth_getBlockByNumber", hex(n), False)
            times.append(time.monotonic_ns()-before)
            results.append((block["number"], block["hash"]))
            errors += results[-1] != (hex(n), "0x"+expected(n))
        elapsed = time.monotonic_ns()-start
    finally:
        client.close()
    # The final sample is the tip. This client is the only traffic generator.
    age = int(time.time()) - int(block["timestamp"], 16)
    p95 = sorted(times)[math.ceil(len(times)*0.95)-1]
    return dict(slot=slot, domain=slot, role="rpc", network="testnet", chain_id=int(chain, 16),
                version=version, genesis=genesis, ready=int(chain, 16)==CHAIN and head==HEIGHT,
                serving=serving, spare_capacity=not errors and elapsed < 5_000_000_000, in_flight=0,
                height=head, tip_age_s=age, peers=peers, requests=len(times), mismatches=errors,
                error_bps=10_000*errors//len(times), p95_ms=math.ceil(p95/1_000_000),
                elapsed_us=elapsed//1000, sqlite_vm_steps=steps, active_db_bytes=pages,
                results_sha256=sha256(json.dumps(results).encode()).hexdigest())
