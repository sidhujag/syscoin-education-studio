"""Advance explicit personal slots once. No discovery, provisioning or retries."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import os

from . import agent_cloud
from .agent_store import identifier


_OK = {"idle", "paused", "busy", "ready", "completed"}
_ATTENTION = {"help", "held", "failed", "unknown", "interrupted", "queued", "check slot"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes offending input, which may be sensitive.
        raise ValueError("Invalid worker arguments.")


def _advance(fleet, slot, args):
    try:
        # Isolate even an unreadable slot without retrying earlier work.
        state = fleet.tick([slot], steps=args.steps, decide=args.decide)[slot]
        if state in _OK or state in _ATTENTION:
            return state
    except Exception:
        # Never forward adapter exceptions or provider messages to a job log.
        pass
    return "check slot"


def main(argv=None):
    parser = _Parser(prog="studio-agent-worker", allow_abbrev=False,
                     description="Advance each named personal agent once, in first occurrence order.")
    parser.add_argument("slots", metavar="SLOT", nargs="+", type=identifier,
                        help="One to 100 distinct existing slots under one operator")
    parser.add_argument("--steps", type=int, default=1, choices=range(1, 17), metavar="N",
                        help="Maximum steps per agent, from 1 to 16 (default 1)")
    parser.add_argument("--decide", action="store_true",
                        help="Use each agent's selected private generator for a first-step decision")
    try:
        args = parser.parse_intermixed_args(argv)
        slots = list(dict.fromkeys(args.slots))
        if len(slots) > 100:
            raise ValueError
    except ValueError:
        print(json.dumps({"error": "invalid arguments"}))
        return 2

    states = []
    try:
        # Keep driver and provider diagnostics out of the command's output.
        with open(os.devnull, "w") as quiet, redirect_stderr(quiet), redirect_stdout(quiet):
            with agent_cloud.deployment() as fleet:
                for slot in slots:
                    states.append(_advance(fleet, slot, args))
    except Exception:
        print(json.dumps({"error": "deployment unavailable", "states": states}))
        return 2
    print(json.dumps({"states": states}))
    return int(any(state not in _OK for state in states))


if __name__ == "__main__":
    raise SystemExit(main())
