"""Post a content-free local alert when a newly escalated item needs the owner."""
import subprocess
import sys
import time

from . import triage


def notify(path, summary, *, clock=time.time, run=subprocess.run, platform=sys.platform):
    revision=summary.get("revision",0)
    if platform!="darwin" or not revision or not summary.get("unread"):
        return False
    now=int(clock())
    with triage._connection(path) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS private_notification (
            slot INTEGER PRIMARY KEY, revision INTEGER NOT NULL, attempted_at INTEGER NOT NULL)""")
        row=db.execute("SELECT revision,attempted_at FROM private_notification WHERE slot=1").fetchone()
        if row and (revision<=row["revision"] or now-row["attempted_at"]<90):
            return False
        db.execute("""INSERT INTO private_notification VALUES(1,0,?) ON CONFLICT(slot)
            DO UPDATE SET attempted_at=excluded.attempted_at""",(now,))
    try:
        result=run(["/usr/bin/osascript","-e",'display notification "Open your local Owner Inbox to follow up." with title "Syscoin Studio needs your attention"'],
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    except (OSError,subprocess.TimeoutExpired):
        return False
    if result.returncode: return False
    with triage._connection(path) as db, db:
        db.execute("UPDATE private_notification SET revision=MAX(revision,?) WHERE slot=1",(revision,))
    return True
