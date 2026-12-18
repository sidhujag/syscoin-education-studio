"""Exclusive channel for the paired Studio daemon. Never run in a terminal."""
import fcntl
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SOCKET = HERE / "run" / "voice.sock"
PARTICIPANTS = ("first", "second")
ACTIVE = ("joining", "joined_recording", "joined_not_recording", "waiting_room",
          "joined_recording_paused", "joining_breakout_room", "leaving_breakout_room")


def send(**fields):
    print(json.dumps(fields), flush=True)


def clear():
    try:
        mode = SOCKET.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        raise RuntimeError("Unexpected listener")
    SOCKET.unlink()


def request(token, path, post=False):
    conn = HTTPConnection("127.0.0.1", 18765, timeout=3)
    try:
        conn.request("POST" if post else "GET", "/api/v1/bots" + path,
                     b"{}" if post else None,
                     {"Authorization": "Token " + token, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status // 100 != 2:
            raise RuntimeError("Local participant service unavailable")
        return json.loads(response.read(256 * 1024) or b"{}")
    finally:
        conn.close()


def depart(token):
    # The project belongs to this connector alone. Never fetch meeting transcripts.
    path = "?" + "&".join("states=" + item for item in ACTIVE)
    for row in request(token, path)["results"]:
        ident = row.get("id", "")
        if row.get("state") in ACTIVE and re.fullmatch(r"bot_[a-zA-Z0-9_-]+", ident):
            try:
                request(token, "/" + ident + "/leave", True)
            except Exception:
                continue


def probe(name, path):
    if not isinstance(path, str) or not re.fullmatch(r"/studio-audio/[A-Za-z0-9_-]{43}", path):
        return False
    result = subprocess.run(["docker", "compose", "exec", "-T", name, "python3",
                             "-B", "/etc/studio/challenge.py"], cwd=HERE,
                            input=(path + "\n").encode(), stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=10)
    return result.returncode == 0


def main():
    if (sys.stdin.isatty() or sys.stdout.isatty() or not os.environ.get("SSH_CONNECTION")
            or HERE.stat().st_mode & 0o077 or HERE.owner() != os.environ.get("USER")):
        return
    os.umask(0o077)
    with (HERE / "run" / "owner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            send(busy=True)
            return
        clear()
        token = (HERE / "api-token").read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9]{32}", token):
            return
        # Reconcile an earlier hard exit before exposing any new admission.
        depart(token)
        index = 0
        try:
            send(token=token, socket=str(SOCKET), capacity=len(PARTICIPANTS))
            while select.select([sys.stdin], [], [], 50)[0]:
                line = sys.stdin.buffer.readline(160)
                if not line.endswith(b"\n"):
                    break
                message = json.loads(line)
                if message == {"alive": True}:
                    send(ok=True)
                elif isinstance(message, dict) and set(message) == {"probe"}:
                    send(ok=probe(PARTICIPANTS[index % len(PARTICIPANTS)], message["probe"]))
                    index += 1
                else:
                    break
        finally:
            clear()
            depart(token)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(1) from None
