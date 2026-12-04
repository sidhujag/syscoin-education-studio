"""Explicitly provision the local background service's API key without exposing it to shell history."""
import argparse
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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=default_data())
    parser.add_argument("--pool",action="store_true",help="Provision an array of credentials for this one swarm.")
    args=parser.parse_args()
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
