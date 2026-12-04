"""Open the private local triage page for the owner of the studio's data directory."""
import argparse
import os
from pathlib import Path
import secrets
import webbrowser
from .credentials import default_data


def token(data):
    return _credential(data / "owner.token")


def manager_token(data):
    return _credential(data / "manager-client.token")


def _credential(path):
    try:
        fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd,"w") as out: out.write(secrets.token_urlsafe(36))
    return path.read_text().strip()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=default_data())
    parser.add_argument("--port",type=int,default=8765)
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--security",action="store_true",help="Open the defensive review queue directly.")
    destination.add_argument("--manager",action="store_true",help="Open your private studio manager.")
    args=parser.parse_args()
    credential=manager_token(args.data) if args.manager else token(args.data)
    section = "manager" if args.manager else "private-review" if args.security else "attention"
    webbrowser.open(f"http://127.0.0.1:{args.port}/{section}/#{credential}")


if __name__ == "__main__":
    main()
