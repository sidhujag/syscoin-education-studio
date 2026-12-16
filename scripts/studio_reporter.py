#!/usr/bin/env python3
"""Report numeric host capacity to a Studio portal. No listener or job execution."""
import argparse
from contextlib import closing
import getpass
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit


def metrics():
    disk = shutil.disk_usage("/")
    values = dict(cores=os.cpu_count() or 1, disk_free_mib=disk.free//1048576,
                  disk_total_mib=disk.total//1048576)
    try:
        values["load100"] = round(os.getloadavg()[0]*100)
    except (OSError, AttributeError):
        pass
    try:
        available = next(line for line in Path("/proc/meminfo").read_text().splitlines()
                         if line.startswith("MemAvailable:"))
        values["ram_available_mib"] = int(available.split()[1])//1024
    except (OSError, StopIteration, ValueError, IndexError):
        pass
    return values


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


def local_image():
    # Resolve a local, explicitly installed image once. Jobs cannot change its
    # digest or pass arguments to the container manager.
    image = subprocess.check_output(["docker","image","inspect","--format={{.Id}}",
                                     "python:3.12-slim"],timeout=10,text=True).strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",image):
        raise ValueError("Missing batch image.")
    return image


def run_job(image,source):
    """One disposable offline container. No mounts, env inheritance, ports or Docker socket."""
    if not isinstance(source,str) or len(source.encode())>6000:
        return "failed"
    name="studio-batch-"+secrets.token_hex(16)
    args=["docker","run","--name",name,"--rm","--network=none","--pull=never","--read-only",
          "--user=65534:65534","--cap-drop=ALL","--security-opt=no-new-privileges",
          "--pids-limit=64","--cpus=1","--memory=512m","--memory-swap=512m","--log-driver=none",
          "--ulimit","nofile=128:128","--ulimit","cpu=90:90","-i",image,
          "timeout","-k","3","90","python","-ISB","-"]
    child=None
    try:
        child=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        child.stdin.write(source.encode())
        child.stdin.close()
        end=time.monotonic()+105
        buf=bytearray()
        while len(buf)<=2200 and time.monotonic()<end:
            if not select.select([child.stdout],[],[],max(0,end-time.monotonic()))[0]:
                return "failed"
            chunk=os.read(child.stdout.fileno(),2201)
            if not chunk:
                if child.wait(timeout=5)!=0:
                    return "failed"
                raw=buf.decode().strip()
                result=json.loads(raw)
                items=result if isinstance(result,list) else [result]
                if 1<=len(items)<=64 and all(type(x) in (float,int) and -1e24<=x<=1e24 for x in items):
                    return raw
                return "failed"
            buf.extend(chunk)
    except (OSError,ValueError,subprocess.SubprocessError,RecursionError):
        pass
    finally:
        if child:
            if child.poll() is None:
                child.kill()
                child.wait()
                subprocess.run(["docker","rm","-f",name],timeout=10,check=False,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            child.stdout.close()
            child.stdin.close()
    return "failed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", help="Example: https://studio.example.org")
    parser.add_argument("--slot", choices=("sequencer", "faucet", "explorer"), required=True)
    parser.add_argument("--label", help="Optional owner-visible host label (one DNS label)")
    parser.add_argument("--token-file", type=Path, help="Private file containing the pairing code")
    parser.add_argument("--once", action="store_true", help="Send one capacity report and exit")
    parser.add_argument("--jobs",action="store_true",help="Opt in to one offline Docker batch at a time")
    parser.add_argument("--check", action="store_true", help="Show a local sample without a code or connection")
    args = parser.parse_args()
    data = {"slot":args.slot}
    if args.label:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?",args.label):
            parser.error("Use one DNS label.")
        data["hostname"] = args.label
    if args.check:
        print(json.dumps({**data, **metrics()}))
        return 0
    if not args.origin:
        parser.error("Pass the HTTPS Studio origin.")
    try:
        if args.once and args.jobs:
            parser.error("--once is for reporting only.")
        image=local_image() if args.jobs else None
        token = pairing(args.token_file)
        pending = {}
        while True:
            try:
                sample = metrics()
                ready = bool(image and sample.get("ram_available_mib",0)>=1536 and
                             sample["disk_free_mib"]>=4096 and sample.get("load100") is not None and
                             sample["load100"]<sample["cores"]*80)
                outcome = report(args.origin, token, {**data, **sample,"offer":ready})
                if outcome=="accepted" and (ready or pending):
                    reply = exchange(args.origin,token,{"slot":args.slot,**pending},"batch")
                    if reply.get("ok"):
                        pending = {}
                        if "job" in reply:
                            pending = {"job":reply["job"],"output":run_job(image,reply["program"])}
                            continue
                    elif reply.get("unpaired"):
                        return 1
            except (OSError,HTTPException):
                outcome = "unavailable"
            print("Capacity report "+outcome,flush=True)
            if args.once or outcome == "unpaired":
                return 0 if outcome == "accepted" else 1
            time.sleep(15 if image else 45)
    except (OSError,ValueError,EOFError,subprocess.SubprocessError):
        print("Check the HTTPS origin and code. Token files must be private (0400 or 0600).",file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
