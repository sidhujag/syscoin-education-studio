"""Install or update the loopback dashboard as a per-user macOS LaunchAgent."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

LABEL = "io.sidhujag.syscoin-education-studio"
ROOT = Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args()
    if sys.platform!="darwin":
        parser.error("launchd is macOS-specific. Start the studio with python3 -m studio.")
    data=ROOT/".studio"
    data.mkdir(exist_ok=True,mode=0o700)
    agents=Path.home()/"Library/LaunchAgents"
    agents.mkdir(parents=True,exist_ok=True)
    file=agents/(LABEL+".plist")
    if file.exists():
        old=plistlib.loads(file.read_bytes())
        if old.get("WorkingDirectory")!=str(ROOT):
            parser.error("An existing service uses this label in another checkout.")
    uid=f"gui/{os.getuid()}"
    spec={"Label":LABEL,"ProgramArguments":[sys.executable,"-m","studio","--port",str(args.port)],
          "WorkingDirectory":str(ROOT),"RunAtLoad":True,"KeepAlive":{"SuccessfulExit":False},"ThrottleInterval":15,
          "EnvironmentVariables":{"PATH":os.environ.get("PATH","/usr/bin:/bin"),"PYTHONUNBUFFERED":"1"},
          "StandardOutPath":str(data/"service.log"),"StandardErrorPath":str(data/"service-errors.log")}
    file.write_bytes(plistlib.dumps(spec))
    subprocess.run(["launchctl","bootout",uid+"/"+LABEL],capture_output=True)
    subprocess.run(["launchctl","bootstrap",uid,str(file)],check=True)
    print(f"Installed {LABEL} on http://127.0.0.1:{args.port}/")


if __name__ == "__main__":
    main()
