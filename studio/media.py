"""Materialize reviewed live episodes as local videos and optionally route named persona drafts."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import time

from .capabilities import connect
from . import editorial
from .swarm import SCROLL_STORY

ROOT = Path(__file__).resolve().parents[1]


def init(path):
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS media_jobs (
            run_id TEXT PRIMARY KEY, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 1)""")


def receipts(path):
    with closing(connect(path)) as db:
        return {r["run_id"]:dict(r) for r in db.execute("SELECT * FROM media_jobs ORDER BY updated_at DESC LIMIT 60")}


def binaries():
    node = shutil.which("node")
    chrome = os.getenv("CHROME_PATH") or shutil.which("chromium") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    ffmpeg = os.getenv("FFMPEG_PATH") or shutil.which("ffmpeg")
    if not ffmpeg:
        ffmpeg = next((str(p) for p in (ROOT/".studio/tools/imageio_ffmpeg/binaries").glob("ffmpeg-*") if os.access(p, os.X_OK)), None)
    if node and ffmpeg and Path(chrome).is_file() and Path(ffmpeg).is_file():
        return node, chrome, ffmpeg
    return None


def _finish(path, ident, status, detail):
    with closing(connect(path)) as db, db:
        db.execute("UPDATE media_jobs SET status=?,detail=?,updated_at=? WHERE run_id=?", (status,detail[:550],int(time.time()),ident))


def _routes(file, persona):
    if not file.exists():
        return {}
    with open(file, opener=lambda name, flags:os.open(name,flags | getattr(os,"O_NOFOLLOW",0))) as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 or info.st_size > 32_000:
            raise ValueError("Distribution routes require an owner-controlled local file.")
        return json.load(stream).get(persona,{})


def _destination(route):
    if isinstance(route,str):
        return route,"draft"
    if isinstance(route,dict) and isinstance(route.get("account"),str) and route.get("action") in ("draft","publish"):
        return route["account"],route["action"]
    raise ValueError("Invalid distribution account or action.")


def process_one(app, port):
    tools = binaries()
    path = app.swarm.db_path
    now = int(time.time())
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        candidates = db.execute("""SELECT r.id,r.persona,COALESCE(r.owner_commission,parent.owner_commission) AS owner_commission
            FROM runs r LEFT JOIN runs parent ON parent.id=r.editorial_parent LEFT JOIN media_jobs m ON r.id=m.run_id
            WHERE r.mode='openai' AND r.status='done'
              AND COALESCE(r.presentation_format,'')<>?
              AND EXISTS (SELECT 1 FROM editorial_rounds e WHERE e.run_id=r.id AND e.status='complete' AND e.decision='release') AND (m.run_id IS NULL OR
              (m.status='waiting' AND ?) OR (m.status='rendering' AND m.updated_at<? AND m.attempts<3))
            ORDER BY r.created_at""",(SCROLL_STORY,bool(tools),now-1900))
        run = next((r for r in candidates if editorial.can_release(path,r["id"])),None)
        if not run:
            return False
        ident = run["id"]
        db.execute("""INSERT INTO media_jobs(run_id,status,updated_at) VALUES(?,'rendering',?)
            ON CONFLICT(run_id) DO UPDATE SET status='rendering',updated_at=excluded.updated_at,attempts=attempts+1""",(ident,now))
    if not tools:
        _finish(path,ident,"waiting","Waiting for local Node, Chromium and H.264 FFmpeg.")
        return False
    node,chrome,ffmpeg = tools
    folder=app.data/"renders"; folder.mkdir(parents=True,exist_ok=True)
    video=folder/(ident+".mp4")
    try:
        runtime_env = {k:v for k,v in os.environ.items() if k in {"PATH","HOME","TMPDIR","TEMP","LANG","LC_ALL","TZ","XDG_RUNTIME_DIR","XDG_CONFIG_HOME"}}
        env={**runtime_env,"STUDIO_URL":f"http://127.0.0.1:{port}","CHROME_PATH":chrome,"FFMPEG_PATH":ffmpeg}
        def render(asset, flags):
            if not asset.is_file():
                subprocess.run([node,str(ROOT/"scripts/render-run.mjs"),ident,str(asset),*flags],
                               env=env,cwd=ROOT,timeout=1800,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        render(video,[])
        message="Rendered full local H.264 video."
        route_file=app.data/"draft-routes.json"
        if route_file.is_file() and run["persona"] and run["owner_commission"] is None and editorial.can_release(path, ident):
            from .postmill import export_draft, publish_release, PostmillError
            persona=json.loads(run["persona"])["id"]
            for channel,route in _routes(route_file,persona).items():
                if channel not in ("x","instagram"):
                    raise ValueError("Invalid persona distribution route.")
                account,action=_destination(route)
                def still_authorized():
                    return (_routes(route_file,persona).get(channel)==route and
                            editorial.can_release(path,ident))
                social_video=folder/(ident+"-social.mp4")
                render(social_video,["--social"])
                kwargs={"account":account,"channel":channel,"media":social_video,"ledger":app.data/"postmill-drafts.sqlite3"}
                try:
                    if not still_authorized():
                        continue
                    if action=="publish":
                        receipt=publish_release(app.packet(ident),authorized=True,before_submit=still_authorized,**kwargs)
                        message += f" {channel}: {receipt['status']}."
                    else:
                        export_draft(app.packet(ident),**kwargs)
                        message += f" {channel} draft created."
                except PostmillError as exc:
                    message += f" {channel} needs attention: {exc}."
        _finish(path,ident,"ready",message)
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        _finish(path,ident,"ready" if video.exists() else "failed",f"Local media workflow interrupted: {type(exc).__name__}.")
    return True
