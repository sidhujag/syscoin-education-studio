"""Install or update the loopback dashboard as a per-user macOS LaunchAgent."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time

LABEL = "io.sidhujag.syscoin-education-studio"
ROOT = Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--provider",choices=("api","codex"),help="Select the general model provider. Updates preserve the installed provider.")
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
    previous_env={}
    if file.exists():
        old=plistlib.loads(file.read_bytes())
        if old.get("WorkingDirectory")!=str(ROOT) and not Path(old.get("WorkingDirectory", "/")).is_relative_to(support/"versions"):
            parser.error("An existing service uses this label in another checkout.")
        previous_env=old.get("EnvironmentVariables",{})
    roster_limit = os.environ.get("STUDIO_PERSONA_LIMIT", previous_env.get("STUDIO_PERSONA_LIMIT"))
    if roster_limit is not None:
        if not roster_limit.isascii() or not roster_limit.isdigit() or not 2 <= int(roster_limit) <= 256:
            parser.error("STUDIO_PERSONA_LIMIT must be a whole number from 2 to 256.")
        env["STUDIO_PERSONA_LIMIT"] = roster_limit
    provider=args.provider or previous_env.get("STUDIO_MODEL_PROVIDER","api")
    env["STUDIO_MODEL_PROVIDER"]=provider
    if provider=="codex":
        binary=shutil.which("codex") or previous_env.get("STUDIO_CODEX_BIN")
        if not binary or not Path(binary).is_absolute() or not os.access(binary,os.X_OK):
            parser.error("The Codex CLI must be installed to use your ChatGPT sign-in.")
        env["STUDIO_CODEX_BIN"]=binary
        env["STUDIO_WORKERS"]="1"
        env["STUDIO_SEMANTIC_RECALL"]="0"
        for key in ("STUDIO_CODEX_MODEL","STUDIO_CODEX_ANALYST_MODEL","STUDIO_CODEX_LEAD_MODEL","STUDIO_CODEX_WORKER_MODEL"):
            value=os.environ.get(key) or previous_env.get(key)
            if value:
                env[key]=value
    uid=f"gui/{os.getuid()}"
    spec={"Label":LABEL,"ProgramArguments":[sys.executable,"-m","studio","--port",str(args.port),"--data",str(service_data)],
          "WorkingDirectory":str(runtime),"RunAtLoad":True,"KeepAlive":{"SuccessfulExit":False},"ThrottleInterval":15,
          "EnvironmentVariables":env,
          "StandardOutPath":str(service_data/"service.log"),"StandardErrorPath":str(service_data/"service-errors.log")}
    file.write_bytes(plistlib.dumps(spec))
    subprocess.run(["launchctl","bootout",uid+"/"+LABEL],capture_output=True)
    for attempt in range(3):
        result = subprocess.run(["launchctl", "bootstrap", uid, str(file)], capture_output=True, text=True)
        if result.returncode == 0:
            break
        if result.returncode != 5 or attempt == 2:
            if result.stderr:
                print(result.stderr.rstrip(), file=sys.stderr)
            result.check_returncode()
        # launchd can briefly retain the former job's registration after bootout.
        time.sleep(0.4 * (attempt + 1))
    print(f"Installed {LABEL} on http://127.0.0.1:{args.port}/")


if __name__ == "__main__":
    main()
