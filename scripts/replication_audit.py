"""Blind, offline replication of chain-setting parsers on fresh RPC challenges."""
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from studio import org_rpc_benchmark as network, zksys_sample as sample


def challenges(seed):
    """Choose native chain numbers first. Derive display strings only after selection."""
    rng = Random(int(seed, 16))
    chains = [network.GENESIS, network.TANENBAUM]
    # New values prevent a parser that always selects Genesis from passing.
    chains.extend(rng.sample(range(100_000, 2**32), 6))
    cases = [(wire(chain), chain, rng.randrange(1, 2**53)) for chain in chains for wire in (str, hex)]
    rng.shuffle(cases)
    return cases


def verify(parsed, chain, height):
    """A setting must accept its own head and reject a neighboring network."""
    if type(parsed) is not int:
        return False

    def probe(value):
        replies = [{"jsonrpc": "2.0", "id": 2, "result": hex(height)},
                   {"jsonrpc": "2.0", "id": 1, "result": hex(value)}]
        return sample.read(replies, parsed)

    return (probe(chain) == {"status": "head", "height": height}
            and probe(chain ^ 1) == {"status": "wrong-network"})


def audit(commitment, *, seed=None):
    """The investigator supplies only a digest. No participant or fit data enters this process."""
    seed = seed or secrets.token_hex(16)
    cases = challenges(seed)
    # Run the same candidate code in a separate interpreter. It only gets the
    # shuffled display values, never the evaluator's native numbers or heights.
    # A separate public label salt cannot be used as the fixture generator seed.
    nonce = sha256(("arms:" + seed).encode()).hexdigest()[:32]
    request = dict(nonce=nonce, inputs=[value for value, _, _ in cases])
    with TemporaryDirectory() as scratch:
        worker = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT/"scripts"/"replication_pilot.py"), "--predict"],
            input=json.dumps(request), text=True, capture_output=True, timeout=10, check=True,
            cwd=scratch, env={})
    replies = json.loads(worker.stdout)
    scores = {}
    for label, parsed in replies.items():
        misses = [i for i, ((_, native, height), value) in enumerate(zip(cases, parsed, strict=True))
                  if not verify(value, native, height)]
        scores[label] = dict(matched=len(cases)-len(misses), failed=misses)
    return dict(commitment=commitment, seed=seed, nonce=nonce, trials=len(cases),
                sample_sha256=sha256(Path(sample.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
                inputs=request["inputs"], scores=scores)


if __name__ == "__main__":
    print(json.dumps(audit(sys.stdin.read().strip()), sort_keys=True, allow_nan=False))
