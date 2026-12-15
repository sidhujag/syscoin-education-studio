"""Materialize reviewed live episodes as local videos and optionally route named persona drafts."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time

from .capabilities import connect
from . import editorial, motion
from .swarm import SCROLL_STORY, StepError

ROOT = Path(__file__).resolve().parents[1]
RENDER_LEASE = 1900
MAX_ATTEMPTS = 3


def init(path):
    with closing(connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS media_jobs (
            run_id TEXT PRIMARY KEY, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 1)""")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(media_jobs)")}
        # NULL preserves existing files. An empty digest denotes a pending, protected cut.
        if "motion_sha256" not in columns:
            db.execute("ALTER TABLE media_jobs ADD COLUMN motion_sha256 TEXT")
        if "input_tokens" not in columns:
            db.execute("ALTER TABLE media_jobs ADD COLUMN input_tokens INTEGER NOT NULL DEFAULT 0")
        if "output_tokens" not in columns:
            db.execute("ALTER TABLE media_jobs ADD COLUMN output_tokens INTEGER NOT NULL DEFAULT 0")
        if "delivery_issues" not in columns:
            db.execute("ALTER TABLE media_jobs ADD COLUMN delivery_issues TEXT")


def delivery_issues(row):
    """Read the channel flags, falling back to the marker saved by older renderers."""
    if "delivery_issues" in row.keys() and row["delivery_issues"] is not None:
        try:
            channels = json.loads(row["delivery_issues"])
            if isinstance(channels,list):
                return [channel for channel in ("x","instagram") if channel in channels]
        except (TypeError,ValueError):
            pass
    return [channel for channel in ("x","instagram")
            if re.search(r"\b"+channel+r" needs attention:",row["detail"] or "",re.I)]


def available(path, ident, video):
    """Apply the same release gate to HTTP playback and owner review requests."""
    if not editorial.can_release(path, ident):
        return False
    with closing(connect(path)) as db:
        job = db.execute("SELECT status,motion_sha256 FROM media_jobs WHERE run_id=?", (ident,)).fetchone()
    if not job or job["motion_sha256"] is None:
        return not video.with_suffix(".motion").exists() and video.is_file()
    return (job["status"] == "ready" and bool(job["motion_sha256"])
            and motion.reviewed(video, expected=job["motion_sha256"]))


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


def _wait(path, ident, detail, retry_at, *, unspent):
    with closing(connect(path)) as db, db:
        db.execute("""UPDATE media_jobs SET status='waiting',detail=?,updated_at=?,
                   attempts=attempts-? WHERE run_id=? AND status='rendering'""",
                   (detail,retry_at,int(unspent),ident))


def _unique_routes(pairs):
    routes = dict(pairs)
    if len(routes) != len(pairs):
        raise ValueError("Duplicate distribution route or setting.")
    return routes


def _routes(file, persona):
    if not file.exists():
        return {}
    with open(file, opener=lambda name, flags:os.open(name,flags | getattr(os,"O_NOFOLLOW",0))) as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022 or info.st_size > 32_000:
            raise ValueError("Distribution routes require an owner-controlled local file.")
        routes = json.load(stream, object_pairs_hook=_unique_routes)
        if not isinstance(routes, dict) or not isinstance(routes.get(persona, {}), dict):
            raise ValueError("Invalid persona distribution routes.")
        return routes.get(persona, {})


def _destination(route):
    if isinstance(route,str):
        return route,"draft"
    if isinstance(route,dict) and set(route) == {"account", "action"} and route["action"] in ("draft","publish"):
        return route["account"],route["action"]
    raise ValueError("Invalid distribution account or action.")


def _route_plan(routes, packet):
    """Validate the entire desk's route file and all captions before the first delivery."""
    from . import postmill
    plan = {}
    for channel, route in routes.items():
        if channel not in postmill.PROVIDERS:
            raise ValueError("Unsupported distribution channel.")
        account, action = _destination(route)
        if not postmill._valid_id(account) or any(target == account for target, _ in plan.values()):
            raise ValueError("Invalid or repeated distribution account.")
        postmill._episode(packet, channel)
        plan[channel] = (account, action)
    return plan


def process_one(app, port):
    tools = binaries()
    path = app.swarm.db_path
    now = int(time.time())
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        expired = db.execute("""UPDATE media_jobs SET status='failed',updated_at=?,
                             detail='Final rendering attempt expired. Video withheld.'
                             WHERE status='rendering' AND updated_at<? AND attempts>=?""",
                             (now,now-RENDER_LEASE,MAX_ATTEMPTS)).rowcount
        candidates = db.execute("""SELECT r.id,r.persona,m.detail,m.delivery_issues,COALESCE(m.attempts,0)+1 AS attempt,
            COALESCE(r.owner_commission,parent.owner_commission) AS owner_commission
            FROM runs r LEFT JOIN runs parent ON parent.id=r.editorial_parent LEFT JOIN media_jobs m ON r.id=m.run_id
            WHERE r.mode='openai' AND r.status='done'
              AND COALESCE(r.presentation_format,'')<>?
              AND EXISTS (SELECT 1 FROM editorial_rounds e WHERE e.run_id=r.id AND e.status='complete' AND e.decision='release') AND (m.run_id IS NULL OR
              (m.status='waiting' AND ? AND m.updated_at<=?) OR (m.status='rendering' AND m.updated_at<? AND m.attempts<?))
            ORDER BY r.created_at""",(SCROLL_STORY,bool(tools),now,now-RENDER_LEASE,MAX_ATTEMPTS))
        run = next((r for r in candidates if editorial.can_release(path,r["id"])),None)
        if not run:
            return bool(expired)
        ident = run["id"]
        db.execute("""INSERT INTO media_jobs(run_id,status,updated_at,motion_sha256) VALUES(?,'rendering',?,'')
            ON CONFLICT(run_id) DO UPDATE SET status='rendering',updated_at=excluded.updated_at,
            attempts=attempts+1,motion_sha256=''""",(ident,now))
    if not tools:
        _wait(path,ident,"Waiting for local Node, Chromium and H.264 FFmpeg.",now,unspent=True)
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
        motion.produce(app.swarm, ident, video, [], render, ffmpeg, env)
        message="Rendered H.264 video passed visual review at half-second intervals."
        issues = delivery_issues(run)
        route_file=app.data/"draft-routes.json"
        if route_file.is_file() and run["persona"] and run["owner_commission"] is None and editorial.can_release(path, ident):
            from .postmill import export_draft, ledger_for, publish_release, PostmillError
            persona=json.loads(run["persona"])["id"]
            packet = app.packet(ident)
            try:
                routes = _routes(route_file,persona)
                plan = _route_plan(routes,packet)
            except (OSError, ValueError, PostmillError):
                # A bad route must not invalidate the separate, reviewed local video.
                message += " Distribution skipped. Check all channels, accounts, actions and captions in the route plan."
                plan = {}
            for channel in issues:
                message += f" {channel} needs attention: Check Postmill before retrying."
                plan.pop(channel, None)
            if plan:
                social_video=folder/(ident+"-social.mp4")
                motion.produce(app.swarm, ident, social_video, ["--social"], render, ffmpeg, env)
                social_digest = motion.digest(social_video)

                def still_authorized():
                    try:
                        return (_routes(route_file,persona) == routes and editorial.can_release(path,ident)
                                and motion.reviewed(social_video,expected=social_digest))
                    except (OSError, ValueError):
                        return False

            for channel,(account,action) in plan.items():
                kwargs={"account":account,"channel":channel,"media":social_video,"ledger":ledger_for(app.data),
                        "before_submit":still_authorized,
                        "other_routes":[(lane,target) for lane,(target,_) in plan.items() if lane != channel]}
                try:
                    if not still_authorized():
                        break
                    if action=="publish":
                        receipt=publish_release(packet,authorized=True,**kwargs)
                    else:
                        receipt=export_draft(packet,**kwargs)
                    message += f" {channel}: {receipt['status']}."
                except PostmillError as exc:
                    # Another channel can still interrupt this render. Save uncertainty now
                    # so recovery cannot retry the affected channel against a changed route.
                    issues.append(channel)
                    with closing(connect(path)) as db, db:
                        db.execute("UPDATE media_jobs SET delivery_issues=? WHERE run_id=?",
                                   (json.dumps(issues),ident))
                    message += f" {channel} needs attention: {exc}."
        fingerprint = motion.digest(video)
        if not motion.reviewed(video, expected=fingerprint) or not editorial.can_release(path, ident):
            raise motion.Hold("Video or editorial decision changed. Review required.")
        with closing(connect(path)) as db, db:
            db.execute("""UPDATE media_jobs SET status='ready', detail=?, updated_at=?, motion_sha256=?,delivery_issues=?
                WHERE run_id=?""", (message[:550], int(time.time()), fingerprint, json.dumps(issues), ident))
    except motion.Hold as exc:
        _finish(path,ident,"failed",str(exc))
    except StepError as exc:
        if exc.retryable and not exc.fatal and (exc.unspent or run["attempt"] < MAX_ATTEMPTS):
            # Completed sheets are cached by motion for this exact candidate.
            # Keep both the run charge and attempt on a spent provider retry.
            retry_at = int(time.time()) + max(15, int(exc.wait or 60))
            _wait(path,ident,"Waiting for the visual reviewer.",retry_at,unspent=exc.unspent)
        else:
            _finish(path,ident,"failed","Visual review unavailable. Video withheld.")
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        _finish(path,ident,"failed",f"Local media workflow interrupted: {type(exc).__name__}.")
    return True
