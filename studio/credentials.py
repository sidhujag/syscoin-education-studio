"""Explicitly provision the local background service's API key without exposing it to shell history."""
import argparse
import json
from getpass import getpass
import os
from pathlib import Path
import stat
import tempfile

DEFAULT_DATA = Path(__file__).resolve().parents[1] / ".studio"


def default_data():
    marker = DEFAULT_DATA / "service-data-path"
    expected = Path.home()/"Library/Application Support/Syscoin Education Studio/.studio"
    if marker.is_file() and marker.read_text().strip() == str(expected):
        return expected
    return DEFAULT_DATA


def load_key(data):
    if os.environ.get("OPENAI_API_KEY"):
        return True
    path = data / "openai.key"
    try:
        with open(path, opener=lambda name,flags:os.open(name,flags | getattr(os,"O_NOFOLLOW",0))) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
                return False
            key = stream.read(1000).strip()
    except OSError:
        return False
    if key:
        os.environ["OPENAI_API_KEY"] = key
    return bool(key)


def load_postmill(data):
    if os.environ.get("POSTMILL_URL") or os.environ.get("POSTMILL_API_KEY"):
        return
    try:
        with open(data/"postmill.json",opener=lambda name,flags:os.open(name,flags | getattr(os,"O_NOFOLLOW",0))) as stream:
            info=os.fstat(stream.fileno())
            if info.st_uid!=os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode) or info.st_size>4096: return
            saved=json.load(stream)
        from .postmill import _origin,PostmillError
        base=_origin(saved["url"])
        key=saved["key"]
        if not isinstance(key,str) or not key or len(key)>2048 or not key.isprintable() or " " in key: return
        os.environ.update(POSTMILL_URL=base,POSTMILL_API_KEY=key)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError):
        return


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=default_data())
    parser.add_argument("--pool",action="store_true",help="Provision an array of credentials for this one swarm.")
    parser.add_argument("--postmill",action="store_true",help="Connect an existing Postmill instance for the running service.")
    args=parser.parse_args()
    if args.postmill:
        from .postmill import _origin,PostmillError
        try: url=_origin(input("Postmill instance URL: ").strip())
        except PostmillError as exc: parser.error(str(exc))
        key=getpass("Postmill API key: ").strip()
        if not key or len(key)>2048 or not key.isprintable() or " " in key:
            parser.error("Expected a valid Postmill API key.")
        args.data.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile("w",dir=args.data,delete=False) as handle:
            os.fchmod(handle.fileno(),0o600)
            json.dump({"url":url,"key":key},handle)
            name=handle.name
        os.replace(name,args.data/"postmill.json")
        print("Postmill credential saved locally. Restart for an existing connection to pick up a rotation.")
        return
    if args.pool:
        from .keypool import provision
        args.data.mkdir(mode=0o700,parents=True,exist_ok=True)
        provision(args.data/"openai-profiles.json")
        print("Saved the private credential pool. The studio refreshes its configuration automatically.")
        return
    key=getpass("OpenAI API key for this studio: ").strip()
    if not key or len(key)>850 or any(c.isspace() for c in key):
        parser.error("Expected a single API key.")
    args.data.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile("w",dir=args.data,delete=False) as handle:
        os.fchmod(handle.fileno(),0o600)
        handle.write(key+"\n")
        name=handle.name
    os.replace(name,args.data/"openai.key")
    print("Saved the private local credential. A waiting studio picks it up within 30 seconds. Restart after rotating an active key.")


if __name__ == "__main__":
    main()
