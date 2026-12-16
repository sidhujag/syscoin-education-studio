"""Self-contained Linux checks used by both pull reporting and SSH."""
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import subprocess
import sys
import time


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


def idle(sample):
    return (sample.get("ram_available_mib", 0) >= 1536 and sample["disk_free_mib"] >= 4096
            and sample["disk_free_mib"]*10 > sample["disk_total_mib"]
            and sample.get("load100") is not None and sample["load100"] < sample["cores"]*80)


def inspect(unit, jobs):
    sample = metrics()
    status = ""
    if unit:
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.:-]{0,110}\.service", unit):
            raise ValueError()
        try:
            result = subprocess.run(["systemctl","is-active","--",unit], timeout=3,
                                    capture_output=True, text=True)
            status = result.stdout.strip()
            if status not in ("active","inactive","failed","activating","deactivating","reloading"):
                status = "unknown"
        except (OSError, subprocess.SubprocessError):
            status = "unknown"
    image = ""
    if jobs:
        try:
            image = local_image()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return {"metrics":sample, "status":status, "image":image}


def serve():
    # The SSH command is identical on every host. Arguments are data on stdin.
    body = json.loads(sys.stdin.buffer.read(40000))
    info = inspect(body["unit"], body["jobs"])
    if "program" not in body:
        return info
    if (not info["image"] or info["image"] != body["image"] or not idle(info["metrics"])
            or info["status"] not in ("","active")):
        return {"output":"failed"}
    return {"output":run_job(info["image"], body["program"])}


if __name__ == "__main__":
    print(json.dumps(serve()))
