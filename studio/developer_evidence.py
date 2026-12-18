"""Reproducible local sample and read-only verifier. Studio never runs participant code."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo


VERSION = "zksys-genesis-1.0.0"
SOURCE = "3f5c1c8409ea7b3e75332e8c29978e73f245455cd1cea463e83cc62aedb059a2"
GENESIS, TANENBAUM = 57057, 5700  # sources/network-status.md
PREFIX = b"Studio offline zkSYS sample observation v1\n"
LABELS = ("wrong-block", "reverted", "wrong-network")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return sha256(data).hexdigest()


def split(challenge):
    if not isinstance(challenge, str) or not re.fullmatch(r"zk1\.[0-9a-f]{64}(?:\.[0-9a-f]{64})?", challenge):
        raise ValueError("Copy your current sample challenge.")
    _, first, *later = challenge.split(".")
    return first, later[0] if later else ""


def bundle(challenge, chain):
    """A deterministic zipapp. Only the original challenge and chain configure the build."""
    first, _ = split(challenge)
    if type(chain) is not int or chain not in (GENESIS, TANENBAUM):
        raise ValueError("Choose the chain from the Genesis or Tanenbaum example.")
    source = Path(__file__).with_name("zksys_sample.py").read_bytes().replace(b"\r\n", b"\n")
    if digest(source) != SOURCE:
        raise ValueError("Restore the exact sample version before building.")
    config = f"CHAIN = {chain}\nBUILD = '{first}'\n".encode()
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, body in (("__main__.py", source), ("configuration.py", config)):
            entry = ZipInfo(name, (2020, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, body)
    return data.getvalue()


def exercise(challenge):
    """Construct the input batches and independent expected results, without importing the app."""
    first, later = split(challenge)
    seed = int(later or first, 16)
    height = 1024 + seed % 1_000_000

    def batch(chain, *extra):
        values = (hex(chain), hex(height), *extra)
        return [dict(id=i+1, jsonrpc="2.0", result=values[i]) for i in reversed(range(len(values)))]

    if not later:
        return [batch(GENESIS), batch(TANENBAUM)], [
            dict(status="head", height=height), dict(status="wrong-network")]
    depth = 1 + seed % 20
    tx = "0x" + digest(first.encode())
    block = dict(number=hex(height-depth), hash="0x"+later, transactions=[tx])
    receipt = dict(blockNumber=block["number"], transactionHash=tx, blockHash=block["hash"], status="0x1")
    issue = LABELS[seed % len(LABELS)]
    changed = dict(receipt)
    if issue == "reverted":
        changed["status"] = "0x0"
    elif issue == "wrong-block":
        changed["blockHash"] = "0x"+digest(later.encode())
    chain = TANENBAUM if issue == "wrong-network" else GENESIS
    return [batch(GENESIS, receipt, block), batch(chain, changed, block)], [
        dict(status="included", depth=depth), dict(status=issue)]


def observer(key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not isinstance(key, str) or not re.fullmatch(r"ed25519:[0-9a-f]{64}", key):
        raise ValueError("Use the independent observer's public key.")
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(key[8:]))


def verified(key, challenge, receipt):
    """Authenticate the witness, then recompute the build and expected observations locally.

    The caller separately checks consent, identity, receipt order and both clocks.
    No client-submitted count, success boolean or arbitrary command enters the ledger.
    """
    from cryptography.exceptions import InvalidSignature
    if not isinstance(receipt, dict):
        raise ValueError("Use a signed sample observation.")
    signed = dict(receipt)
    sig = signed.pop("signature", None)
    chain, at = signed.get("chain"), signed.get("at")
    if (not isinstance(sig, str) or not re.fullmatch(r"[0-9a-f]{128}", sig)
            or type(chain) is not int or chain not in (GENESIS, TANENBAUM)
            or type(at) is not int or not 0 < at < 2**53):
        raise ValueError("Check the signed sample observation.")
    try:
        observer(key).verify(bytes.fromhex(sig), PREFIX + canonical(signed))
    except InvalidSignature as error:
        raise ValueError("The designated observer did not confirm this attempt.") from error
    first, later = split(challenge)
    _, expected = exercise(challenge)
    if chain != GENESIS:
        if later:
            raise ValueError("Use the verified first build.")
        expected.reverse()  # The wrong chain accepts only the second fixture.
    record = dict(version=VERSION, source=SOURCE, challenge=challenge, at=at, participant="human",
                  chain=chain, artifact=digest(bundle(challenge, chain)),
                  output=digest(canonical(dict(build=first, results=expected))),
                  diagnosis=expected[-1]["status"] if later else "")
    if canonical(signed) != canonical(record):
        raise ValueError("The sample, participant, build or diagnosis does not match this challenge.")
    return dict(action="diagnose" if later else "build", at=at, passed=chain == GENESIS,
                artifact=record["artifact"], receipt=digest(canonical(receipt)))
