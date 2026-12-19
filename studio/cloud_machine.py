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


# Official Python 3.12.16 slim, multi-platform manifest. The optional owner
# download uses the digest only, leaving the machine's existing tags alone.
CPU_IMAGE = "docker.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
IMAGE_ISSUES = {
    "client_missing":"Docker CLI not found for the Studio account",
    "client_denied":"Studio lacks permission to run the Docker CLI",
    "daemon_denied":"Docker daemon access denied for the Studio account",
    "daemon_unreachable":"Studio could not reach the Docker daemon",
    "image_missing":"Local python:3.12-slim image missing",
    "invalid":"Docker returned an invalid image ID",
    "timeout":"Docker image check timed out",
}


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


def local_image(ref="python:3.12-slim"):
    # Resolve a local, explicitly installed image. Jobs cannot change its
    # digest or pass arguments to the container manager.
    image = subprocess.check_output(["docker","image","inspect","--format={{.Id}}",
                                     ref],timeout=10,text=True,errors="replace",stderr=subprocess.PIPE).strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",image):
        raise ValueError("Missing batch image.")
    return image


def _image_issue(error):
    # Keep paths, daemon addresses and raw Docker output on the host.
    if isinstance(error,FileNotFoundError):
        return "client_missing"
    if isinstance(error,PermissionError):
        return "client_denied"
    if isinstance(error,subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(error,ValueError):
        return "invalid"
    if isinstance(error,subprocess.CalledProcessError):
        detail = (error.stderr or "")[-4096:].lower()
        if isinstance(detail,bytes):
            detail = detail.decode("utf8","replace")
        # A separate config warning can also mention permissions.
        for line in reversed(detail.splitlines()):
            if line.lstrip().startswith("warning:"):
                continue
            if "permission denied while trying to connect" in line or "connect: permission denied" in line:
                return "daemon_denied"
            if ("cannot connect to the docker daemon" in line or "error during connect" in line
                    or re.search(r"failed to connect to (?:the )?docker (?:api|daemon)",line)):
                return "daemon_unreachable"
            missing = re.search(r"\bno such (?:image|object): (?:docker\.io/)?(?:library/)?(\S+)",line)
            if missing and missing[1] in ("python:3.12-slim",CPU_IMAGE.rsplit("/",1)[1]):
                return "image_missing"
    return ""


def check_image():
    # Prefer a locally managed tag. Fall back only on a confirmed absence.
    for ref in ("python:3.12-slim",CPU_IMAGE):
        try:
            return local_image(ref), ""
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            issue = _image_issue(error)
            if issue != "image_missing":
                return "", issue
    return "", "image_missing"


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
                if 1<=len(items)<=64 and all(type(x) in (float,int) and -(10**24)<=x<=10**24 for x in items):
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
    # Local image checks can take 20 seconds. Recheck service health and
    # capacity after them, just before any preparation or job.
    image, issue = check_image() if jobs else ("","")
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
    return {"metrics":metrics(), "status":status, "image":image, "image_issue":issue}


def can_prepare(sample, status):
    # Leave an extra GiB beyond the threshold for a normal job.
    return (status in ("","active") and idle(sample)
            and (sample["disk_free_mib"]-1024)*10 > sample["disk_total_mib"]
            and sample["disk_free_mib"]>=5120)


def prepare_cpu(unit):
    before = inspect(unit,True)
    if before["image_issue"]!="image_missing" or not can_prepare(before["metrics"],before["status"]):
        return before
    try:
        subprocess.run(["docker","image","pull","--quiet",CPU_IMAGE],check=True,timeout=60,
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        # The daemon could still finish the download. Let monitoring confirm.
        raise
    except (OSError,subprocess.CalledProcessError):
        pass
    return dict(inspect(unit,True),attempted=True)


def serve():
    # The SSH command is identical on every host. Arguments are data on stdin.
    body = json.loads(sys.stdin.buffer.read(40000))
    if "prepare_cpu" in body:
        if body["prepare_cpu"] is not True or body["jobs"] is not True or set(body)!={"unit","jobs","prepare_cpu"}:
            raise ValueError()
        return prepare_cpu(body["unit"])
    info = inspect(body["unit"], body["jobs"])
    if "program" not in body:
        return info
    if (not info["image"] or info["image"] != body["image"] or not idle(info["metrics"])
            or info["status"] not in ("","active")):
        # Distinguish a refused start from a failure inside a running job.
        return {"output":"unavailable"}
    return {"output":run_job(info["image"], body["program"])}


if __name__ == "__main__":
    print(json.dumps(serve()))
