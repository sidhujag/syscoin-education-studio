"""Run with python -B -m scripts.developer_sample. All commands are offline."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from studio import developer_evidence as evidence


def public_key(secret):
    return "ed25519:" + secret.public_key().public_bytes_raw().hex()


def build(path, challenge, chain):
    if evidence.split(challenge)[1]:
        raise ValueError("Return with the original zipapp.")
    with path.open("xb") as output:
        output.write(evidence.bundle(challenge, chain))


def execute(path, challenge):
    """Compare bytes first. Only a clean, locally reconstructed zipapp runs on the observer host."""
    first, later = evidence.split(challenge)
    with path.open("rb") as stream:
        received = stream.read(32769)
    for chain in (evidence.GENESIS, evidence.TANENBAUM):
        trusted = evidence.bundle(challenge, chain)
        if trusted == received:
            break
    else:
        raise ValueError("Use the exact build from this challenge.")
    if later and chain != evidence.GENESIS:
        raise ValueError("A correct first build is required.")
    inputs, _ = evidence.exercise(challenge)
    with TemporaryDirectory() as folder:
        clean = Path(folder) / "sample.pyz"
        clean.write_bytes(trusted)
        proc = subprocess.run([sys.executable, "-ISB", str(clean)], input=evidence.canonical(inputs),
                              cwd=folder, env={}, capture_output=True, check=True, timeout=5)
    result = json.loads(proc.stdout)
    if result["build"] != first:
        raise ValueError("The app did not identify this build.")
    return chain, evidence.digest(trusted), result


def witness(secret, path, challenge, *, human_present, diagnosis="", clock=time.time):
    """The independent operator observes the participant, runs the check and signs its output."""
    if human_present is not True:
        raise ValueError("An independent observer must confirm a human completed this exercise.")
    chain, artifact, result = execute(path, challenge)
    record = dict(version=evidence.VERSION, source=evidence.SOURCE, challenge=challenge, at=int(clock()),
                  participant="human", chain=chain, artifact=artifact,
                  output=evidence.digest(evidence.canonical(result)), diagnosis=diagnosis)
    record["signature"] = secret.sign(evidence.PREFIX + evidence.canonical(record)).hex()
    evidence.verified(public_key(secret), challenge, record)
    return record


def main(argv=None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    keygen = actions.add_parser("keygen", help="Independent observer only. Print the public key.")
    keygen.add_argument("--private", type=Path, required=True)
    for name in ("build", "run", "witness", "verify"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--challenge", required=True)
        if name == "verify":
            cmd.add_argument("--public", required=True)
            cmd.add_argument("--receipt", type=Path, required=True)
            continue
        cmd.add_argument("--app", type=Path, required=True)
        if name == "build":
            cmd.add_argument("--chain-id", type=int, required=True)
        if name == "witness":
            cmd.add_argument("--private", type=Path, required=True)
            cmd.add_argument("--human-present", action="store_true", required=True)
            cmd.add_argument("--diagnosis", choices=evidence.LABELS, default="")
    args = parser.parse_args(argv)
    if args.action == "keygen":
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(args.private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            out.write(key.private_bytes_raw())
        print(public_key(key))
        return
    if args.action == "build":
        build(args.app, args.challenge, args.chain_id)
    if args.action in ("build", "run"):
        chain, artifact, result = execute(args.app, args.challenge)
        outcome = dict(chain=chain, artifact=artifact, batches=evidence.exercise(args.challenge)[0],
                       result=result)
    elif args.action == "verify":
        outcome = evidence.verified(args.public, args.challenge, json.loads(args.receipt.read_text()))
    else:
        key = Ed25519PrivateKey.from_private_bytes(args.private.read_bytes())
        outcome = witness(key, args.app, args.challenge, human_present=args.human_present,
                          diagnosis=args.diagnosis)
    print(json.dumps(outcome, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as problem:
        raise SystemExit(str(problem)) from None
