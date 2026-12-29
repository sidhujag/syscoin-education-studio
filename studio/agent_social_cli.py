"""Operator commands for one independent agent. No callback or secret on argv."""
import argparse
from contextlib import nullcontext
from getpass import getpass
from pathlib import Path
import sys
import time

from .agent import Agent
from .agent_cli import _write_json
from .project_channels import _read


def main(personal):
    parser = argparse.ArgumentParser(prog="python -m studio.agent_social")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    source.add_argument("--cloud", metavar="SLOT")
    commands = parser.add_subparsers(dest="action", required=True)
    folder = commands.add_parser("create-folder", help="Create one disclosed personal file feed")
    folder.add_argument("directory", type=Path)
    folder.add_argument("handle")
    setup = commands.add_parser("request", help="Open a personal Mastodon 5 signup or sign-in")
    for name in ("host", "handle", "client_id", "redirect"):
        setup.add_argument(name)
    setup.add_argument("--media", action="store_true")
    setup.add_argument("--login", action="store_true")
    commands.add_parser("complete", help="Finish registration at the provider first")
    commands.add_parser("verify")
    commands.add_parser("revoke")
    grant = commands.add_parser("allow")
    grant.add_argument("modes", choices=("post", "correct", "media", "read"), nargs="+")
    grant.add_argument("--hours", type=int, required=True)
    for command in (folder, setup, grant):
        command.add_argument("--confirm", dest="confirmed", action="store_true", required=True,
                             help="Confirm personal control, permissions, platform policy and included fees")
    draft = commands.add_parser("draft")
    draft.add_argument("text", help="Public copy only")
    draft.add_argument("--prior", help="Digest of this agent's own verified original to correct")
    draft.add_argument("--replace", metavar="DIGEST", help="Replace this exact unsent draft")
    draft.add_argument("--description", default="")
    draft.add_argument("--rights", action="store_true", help="Confirm rights and captions on this exact clip")
    submit = commands.add_parser("submit")
    for command in (draft, submit):
        command.add_argument("--video", type=Path)
    read = commands.add_parser("measure")
    read.add_argument("--candidate", help="Native ID to reconcile a lost receipt")
    for command in (submit, read):
        command.add_argument("key")
    retire = commands.add_parser("retire-unpublished", help="Close an uncertain operation after a manual check")
    retire.add_argument("key")
    retire.add_argument("proof", help="Nonsecret reference to the native check")
    retire.add_argument("--confirmed-absent", action="store_true", required=True)
    commands.add_parser("status").add_argument("key", nargs="?")
    args = vars(parser.parse_args())
    cloud, path, action = args.pop("cloud"), args.pop("db"), args.pop("action")
    try:
        if cloud:
            from .agent_cloud import deployment
        with deployment() if cloud else nullcontext() as fleet:
            account = personal(Agent(fleet.slot(cloud) if cloud else path))
            if action == "allow":
                args["expires"] = int(time.time()) + args.pop("hours")*3600
            if action == "complete":
                if not cloud or not sys.stdin.isatty():
                    raise ValueError("Use an encrypted personal slot at a private terminal.")
                args.update(callback=getpass("Returned callback URL (hidden): "),
                            client_secret=getpass("App secret (hidden): "))
            if args.get("video"):
                args["video"] = _read(args["video"], 8*1024*1024)
            result = getattr(account, action.replace("-", "_"))(**args)
            _write_json(account.status(result) if action == "draft" else result, sys.stdout)
            return 0
    except Exception:
        print("Personal operation held. Check the account, permissions and status before continuing.", file=sys.stderr)
        return 1
