"""Ask Studio to send the proof to the original inbox. The applicant never supplies a destination."""
from hashlib import sha256

from . import agent_arrival, agent_store


def fingerprint(public_key):
    """A visual check for the recipient. The protocol compares the entire signing key."""
    return sha256(bytes.fromhex(public_key)).hexdigest()[:16]


def request(agent, invitation, transport):
    """Request a key-bound proof. Finish with agent_arrival.join using the second email."""
    agent_arrival._destination(invitation)
    origin = getattr(transport, "studio_origin", "")
    packet = agent_arrival._request(agent, "email_challenge", {}, invitation, origin if isinstance(origin, str) else "")
    checksum, workspace, serial = agent_store.digest(packet), packet["workspace"], packet["serial"]
    expected = fingerprint(packet["public_key"])
    reply = agent_arrival._verify(workspace, b"reply", transport(packet))
    if (reply.pop("request", None) != checksum or set(reply) != {"state", "fingerprint", "expires"}
            or reply["state"] not in ("check_inbox", "claimed", "delivery_failed") or type(reply["expires"]) is not int
            or reply["fingerprint"] != expected):
        raise ValueError("The proof request was not confirmed.")
    with agent.store() as db:
        row = agent_arrival._link(db)
        if not row or row["serial"] != serial or row["workspace"] != workspace:
            raise agent_arrival.Superseded("A newer application request is in progress.")
    return reply


def main(argv=None):
    import argparse
    from contextlib import nullcontext
    from getpass import getpass, GetPassWarning
    from pathlib import Path
    import sys
    import warnings
    from .agent import Agent

    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "Use --help. Do not pass an invitation on the command line.\n")

    parser = Parser(prog="python -m studio.agent_email_invite", allow_abbrev=False)
    store = parser.add_mutually_exclusive_group(required=True)
    store.add_argument("--db", type=Path)
    store.add_argument("--cloud", metavar="SLOT")
    parser.add_argument("--studio", required=True, help="The trusted Studio HTTPS origin")
    parser.add_argument("action", choices=("request",), help="Read the first invitation from a hidden prompt or pipe")
    args = parser.parse_args(argv)
    try:
        send = agent_arrival.https(args.studio)
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            token = getpass("Email invitation (hidden): ") if sys.stdin.isatty() else sys.stdin.read(128).strip()
        if args.cloud is not None:
            from .agent_cloud import deployment
        with deployment() if args.cloud is not None else nullcontext() as fleet:
            reply = request(Agent(fleet.slot(args.cloud) if fleet else args.db), token, send)
        print(agent_store.encode(reply))
        if reply["state"] == "delivery_failed":
            print("Studio could not send the verification email. Ask the owner to reissue "
                  "the invitation or request another code after the proof expires.", file=sys.stderr)
            return 1
        return 0
    except Exception:
        print("Check the invitation, Studio origin and original personal agent.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
