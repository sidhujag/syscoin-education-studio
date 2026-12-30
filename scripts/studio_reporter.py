#!/usr/bin/env python3
"""Report numeric host capacity to a Studio portal. Optional idle Docker jobs."""
import argparse
from contextlib import closing
import getpass
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

# Run from the checkout, or copy this file and cloud_machine.py side by side.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"studio"))
from cloud_machine import IMAGE_ISSUES, check_image, metrics, run_job, idle


def pairing(source):
    if source:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) not in (0o400,0o600) or info.st_size > 64):
                raise ValueError("Use a local file owned by this user with mode 0600 or 0400.")
            value = os.read(fd,65).decode("ascii").strip()
        finally:
            os.close(fd)
    else:
        if not sys.stdin.isatty():
            raise ValueError("Use --token-file for unattended operation.")
        value = getpass.getpass("Server pairing code: ").strip()
    if not re.fullmatch(r"sr_[A-Za-z0-9_-]{43}", value):
        raise ValueError("Check the server pairing code.")
    return value


def exchange(origin, token, data, op):
    if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin):
        raise ValueError("Use the exact HTTPS Studio origin without a path.")
    url = urlsplit(origin)
    with closing(HTTPSConnection(url.hostname, url.port, timeout=10)) as connection:
        connection.request("POST", "/api/studio?op="+op, body=json.dumps(data),
                           headers={"Authorization":"Bearer "+token, "Origin":origin,
                                    "Content-Type":"application/json", "X-Studio-Request":"1"})
        with connection.getresponse() as reply:
            if reply.status in (401,403):
                return {"unpaired":True}
            if reply.status == 200:
                return json.loads(reply.read(32768))
            return {}


def report(origin,token,data):
    item = exchange(origin,token,data,"heartbeat")
    return "unpaired" if item.get("unpaired") else "accepted" if item.get("ok") is True else "unavailable"


def preflight():
    image, issue = check_image()
    return image, "" if image else IMAGE_ISSUES.get(issue,"Docker image check inconclusive")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", help="Example: https://studio.example.org")
    parser.add_argument("--slot", required=True, metavar="SERVER-ID")
    parser.add_argument("--label", help="Optional owner-visible host label (one DNS label)")
    parser.add_argument("--token-file", type=Path, help="Private file containing the pairing code")
    parser.add_argument("--once", action="store_true", help="Send one capacity report and exit")
    parser.add_argument("--jobs",action="store_true",help="Opt in to one offline Docker batch at a time")
    parser.add_argument("--check", action="store_true", help="Show a local sample without a code or connection")
    args = parser.parse_args()
    if not re.fullmatch(r"server-[0-9a-f]{16}",args.slot):
        parser.error("Choose the exact server ID shown in Studio.")
    data = {"slot":args.slot}
    if args.label:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",args.label):
            parser.error("Use one DNS label.")
        data["hostname"] = args.label
    if args.check:
        print(json.dumps({**data, **metrics()}))
        if args.jobs:
            image, reason = preflight()
            if not image:
                print(reason,file=sys.stderr)
                return 2
            print("Local python:3.12-slim image confirmed",file=sys.stderr)
        return 0
    if not args.origin:
        parser.error("Pass the HTTPS Studio origin.")
    try:
        if args.once and args.jobs:
            parser.error("--once is for reporting only.")
        token, previous = None, ""
        pending = {}
        while True:
            image, reason = preflight() if args.jobs else ("","")
            if reason and reason!=previous:
                print(reason,file=sys.stderr)
            previous = reason
            if token is None:
                if reason:
                    return 2
                token = pairing(args.token_file)
            try:
                sample = metrics()
                ready = bool(image and idle(sample))
                outcome = report(args.origin, token, {**data, **sample,"offer":ready})
                if outcome=="accepted" and (ready or pending):
                    reply = exchange(args.origin,token,{"slot":args.slot,"image":image,**pending},"batch")
                    if reply.get("ok"):
                        pending = {}
                        if "job" in reply:
                            # Resolve the same local image again before execution. A pending
                            # receipt must still go back if the image disappears afterwards.
                            current, _ = check_image()
                            output = run_job(image,reply["program"]) if ready and current==image else "failed"
                            pending = {"job":reply["job"],"output":output,"image":image}
                            continue
                    elif reply.get("unpaired"):
                        return 1
            except (OSError,HTTPException):
                outcome = "unavailable"
            print("Capacity report "+outcome,flush=True)
            if args.once or outcome == "unpaired":
                return 0 if outcome == "accepted" else 1
            time.sleep(15 if args.jobs else 45)
    except (OSError,ValueError,EOFError,subprocess.SubprocessError):
        print("Check the HTTPS origin and code. Token files must be private (0400 or 0600).",file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
