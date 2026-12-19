"""Explicit, signed public numeric work for an already placed personal agent.

No execution, host selection, background polling or automatic retries. Only
the workspace can confirm a job or a revocation. Each retry signs a new nonce.
"""
from hashlib import sha256
import json
import re

from . import agent_arrival as wire, agent_peers, agent_store, client_peer_numeric as numeric


_BAD = "The CPU record does not match the signed request and workspace receipt."


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Use the positive CPU record number.")
    return value


def _token(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Use a current CPU grant from this agent's status.")
    return value


def _sha(value):
    return sha256(value.encode()).hexdigest()


def _pair(record, workspace, number, domain):
    """Verify the original agent request against the workspace's separate signature."""
    signed = record["request"]
    proof = wire._verify(workspace, domain, record["proof"])
    request = wire._verify(signed["public_key"], b"request", signed)
    if (proof["workspace"] != workspace or request["workspace"] != workspace
            or _id(proof["id"]) != _id(number) or _id(record["id"]) != number
            or request["action"] != "compute" or request["invitation"]
            or proof["request_sha256"] != agent_store.digest(signed)):
        raise ValueError(_BAD)
    return proof, request


def _check(record, workspace, job, *, detail):
    proof, request = _pair(record, workspace, job, b"compute")
    data = request["data"]
    if (set(data) != {"action", "operation", "purpose", "program", "grant"}
            or data["action"] != "submit" or _sha(data["program"]) != proof["program_sha256"]):
        raise ValueError(_BAD)
    _token(data["grant"])
    output = record.get("output", "")
    if proof["state"] == "completed":
        if numeric.output(output) != output or _sha(output) != proof["output_sha256"]:
            raise ValueError(_BAD)
    elif output != "" or proof["output_sha256"] != "":
        raise ValueError(_BAD)
    fields = ("grant_id", "created", "started", "finished", "state", "program_sha256", "output_sha256")
    if detail:
        fields += ("workspace", "actor", "slot", "revision", "image")
        if record["program"] != data["program"] or record["purpose"] != data["purpose"]:
            raise ValueError(_BAD)
    if any(agent_store.encode(record[k]) != agent_store.encode(proof[k]) for k in fields):
        raise ValueError(_BAD)
    return dict(proof, operation=data["operation"], program=data["program"], purpose=data["purpose"],
                identity=request["identity"], public_key=request["public_key"], output=output)


def verify(record, *, workspace, job):
    """Verify saved inspection evidence using an independently pinned workspace and job ID.

    Return only attested facts. Display names and current grant status belong
    to the live response. The purpose is a statement by the signing agent.
    """
    try:
        return _check(record, workspace, job, detail=True)
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        raise ValueError(_BAD) from None


class Client:
    """One approved personal connection. Every read uses the current placement."""

    def __init__(self, agent, transport):
        self.link = agent_peers.Client(agent, transport)

    @property
    def workspace(self):
        return self.link.workspace

    def _send(self, **data):
        return self.link._send(data, channel="compute")

    def _write(self, data):
        # Commit only an immutable intent digest. Never treat a local cache as
        # ongoing permission. Explicit replays use the current signed endpoint.
        link = self.link
        key = (link.workspace, link.reference, agent_store.identifier(data["operation"]))
        stamp = (link.epoch, agent_store.digest(data))
        with link.agent.store(write=True) as db:
            link._guard(db)
            db.execute("""CREATE TABLE IF NOT EXISTS peer_cpu_intents(
                workspace TEXT,reference TEXT,operation TEXT,epoch INTEGER,checksum TEXT,
                PRIMARY KEY(workspace,reference,operation))""")
            db.execute("INSERT OR IGNORE INTO peer_cpu_intents VALUES(?,?,?,?,?)", (*key, *stamp))
            row = db.execute("""SELECT epoch,checksum FROM peer_cpu_intents
                WHERE workspace=? AND reference=? AND operation=?""", key).fetchone()
            if tuple(row) != stamp:
                raise ValueError("Check the original CPU operation and personal approval.")
        return self._send(**data)

    def _mine(self, record):
        request = record["request"]
        agent = self.link.agent
        if (request["identity"] != agent.identity or request["reference"] != self.link.reference
                or request["public_key"] != wire.public_key(agent, create=False)):
            raise ValueError(_BAD)
        with agent.store() as db:
            self.link._guard(db)
            return wire._link(db)["member"]

    def status(self):
        return self._send(action="status")

    def submit(self, *, grant, operation, purpose, program):
        numeric.public(purpose, 240, "purpose")
        return self._write(dict(action="submit", grant=_token(grant), operation=operation,
                                purpose=purpose, program=numeric.program(program)))

    def pull(self, job, *, grant):
        receipt = self._send(action="pull", grant=_token(grant), id=_id(job))
        facts = _check(receipt, self.workspace, job, detail=False)
        if receipt["request"]["data"]["grant"] != grant or facts["actor"] != self._mine(receipt):
            raise ValueError(_BAD)
        return receipt

    def overview(self):
        return self._send(action="overview")

    def inspect(self, job):
        record = self._send(action="inspect", id=_id(job))
        verify(record, workspace=self.workspace, job=job)
        return record

    def revoke(self, grant_id, *, operation, reason):
        data = dict(action="revoke", id=_id(grant_id), operation=operation,
                    reason=numeric.public(reason, 240, "reason"))
        record = self._write(data)
        proof, request = _pair(record, self.workspace, grant_id, b"compute-revoke")
        if (request["data"] != data or record["state"] != "revoked" or proof["revoked"] != record["revoked"]
                or proof["revoker"] != self._mine(record) or proof["reason"] != data["reason"]):
            raise ValueError(_BAD)
        return record


def _command(agent, args):
    from .agent_cli import _read
    from .client_provider import _unique
    with agent.store() as db:
        link = wire._link(db)
    if args.action in ("submit", "revoke", "verify"):
        data = json.loads(_read(args.file), object_pairs_hook=_unique)
        if args.action == "verify":
            return verify(data, workspace=link["workspace"], job=args.job)
    client = Client(agent, wire.https(link["origin"]))
    if args.action == "submit":
        return client.submit(**data)
    if args.action == "revoke":
        return client.revoke(data.pop("id"), **data)
    if args.action == "inspect":
        return client.inspect(args.job)
    if args.action == "pull":
        return client.pull(args.job, grant=args.grant)
    return client.status() if args.action == "status" else client.overview()


def main(argv=None):
    import argparse
    from contextlib import nullcontext
    from pathlib import Path
    import sys
    from .agent import Agent
    from .agent_cloud import deployment

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Check the CPU command with --help.\n")

    parser = Parser(prog="python -m studio.agent_peer_compute", description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    source.add_argument("--cloud", metavar="SLOT")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="Read my grants and job numbers")
    actions.add_parser("overview", help="Review supervised grants and jobs")
    for name in ("submit", "revoke"):
        command = actions.add_parser(name, allow_abbrev=False, help="Send one approved JSON request to the original Studio")
        command.add_argument("file", type=Path)
        command.add_argument("--approve", action="store_true", required=True)
    for name, help_text in (("pull", "Read my current job result"), ("inspect", "Review a supervised job"),
                            ("verify", "Verify a previously saved inspection locally")):
        command = actions.add_parser(name, help=help_text, allow_abbrev=False)
        command.add_argument("job", type=int)
        if name == "pull":
            command.add_argument("--grant", required=True, help="The job's grant digest")
        elif name == "verify":
            command.add_argument("file", type=Path, help="A saved inspection to verify without contacting Studio")
    args = parser.parse_args(argv)
    try:
        with deployment() if args.cloud is not None else nullcontext() as fleet:
            answer = _command(Agent(fleet.slot(args.cloud) if fleet else args.db), args)
        agent_store._check(answer)
        print(agent_store.encode(answer))
        return 0
    except Exception:
        print("CPU exchange unconfirmed. Check the original agent, grant and operation.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
