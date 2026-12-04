"""Install or update the loopback dashboard as a per-user macOS LaunchAgent."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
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
    support=Path.home()/"Library/Application Support/Syscoin Education Studio"
    support.mkdir(parents=True,exist_ok=True,mode=0o700)
    service_data=support/".studio"
    service_data.mkdir(exist_ok=True,mode=0o700)
    revision=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    runtime=support/"versions"/revision
    runtime.mkdir(parents=True,exist_ok=True)
    for folder in ("studio","web","episodes","sources","adapters","scripts"):
        shutil.copytree(ROOT/folder,runtime/folder,dirs_exist_ok=True,ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    env={"PATH":os.environ.get("PATH","/usr/bin:/bin"),"PYTHONUNBUFFERED":"1","STUDIO_SEMANTIC_RECALL":"1"}
    encoder=next((p for p in (data/"tools/imageio_ffmpeg/binaries").glob("ffmpeg-*") if os.access(p,os.X_OK)),None)
    if encoder:
        bin_dir=support/"bin";bin_dir.mkdir(exist_ok=True)
        shutil.copy2(encoder,bin_dir/"ffmpeg")
        env["FFMPEG_PATH"]=str(bin_dir/"ffmpeg")
    (data/"service-data-path").write_text(str(service_data)+"\n")
    agents=Path.home()/"Library/LaunchAgents"
    agents.mkdir(parents=True,exist_ok=True)
    file=agents/(LABEL+".plist")
    if file.exists():
        old=plistlib.loads(file.read_bytes())
        if old.get("WorkingDirectory")!=str(ROOT) and not Path(old.get("WorkingDirectory", "/")).is_relative_to(support/"versions"):
            parser.error("An existing service uses this label in another checkout.")
    uid=f"gui/{os.getuid()}"
    spec={"Label":LABEL,"ProgramArguments":[sys.executable,"-m","studio","--port",str(args.port),"--data",str(service_data)],
          "WorkingDirectory":str(runtime),"RunAtLoad":True,"KeepAlive":{"SuccessfulExit":False},"ThrottleInterval":15,
          "EnvironmentVariables":env,
          "StandardOutPath":str(service_data/"service.log"),"StandardErrorPath":str(service_data/"service-errors.log")}
    file.write_bytes(plistlib.dumps(spec))
    subprocess.run(["launchctl","bootout",uid+"/"+LABEL],capture_output=True)
    subprocess.run(["launchctl","bootstrap",uid,str(file)],check=True)
    print(f"Installed {LABEL} on http://127.0.0.1:{args.port}/")


if __name__ == "__main__":
    main()
