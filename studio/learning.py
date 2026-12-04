"""Select a new research question from reviewed output or reader feedback."""
from contextlib import closing
import json
import os
import time

from .capabilities import connect


def _configure(db, enabled, hours, mode):
    if type(enabled) is not bool or type(hours) is not int or not 1 <= hours <= 168 or mode not in ("demo", "openai"):
        raise ValueError("Choose a mode and an interval from 1 to 168 hours.")
    db.execute("UPDATE learning_schedule SET enabled=?,hours=?,mode=?,error='' WHERE id=1", (enabled, hours, mode))


def configure(path, enabled, hours, mode):
    with closing(connect(path)) as db, db:
        _configure(db, enabled, hours, mode)


def launch_followup(swarm, now=None):
    now = int(time.time()) if now is None else now
    live_ready = swarm.model_available()
    # Reserve the time slot first. A crash can skip a slot but cannot double-charge it.
    with closing(connect(swarm.db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        schedule = db.execute("SELECT * FROM learning_schedule WHERE id=1").fetchone()
        if not schedule["enabled"] or now - schedule["last_launch"] < schedule["hours"] * 3600:
            return
        mode = schedule["mode"]
        if mode == "openai" and not live_ready:
            return
        if db.execute("SELECT 1 FROM runs WHERE status IN ('running','queued') AND (mode='demo' OR model_provider=?) LIMIT 1", (swarm.model_provider,)).fetchone():
            return
        from .editorial import LATEST_REVIEW, _held_ids
        has_board = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='editorial_rounds'").fetchone()
        approved = f"AND ({LATEST_REVIEW})='release'" if has_board else ""
        done = db.execute(f"""SELECT r.id,r.result FROM runs r WHERE r.mode=? AND r.status='done'
                             {approved} ORDER BY r.updated_at DESC LIMIT 12""", (mode,)).fetchall()
        held=set(_held_ids(swarm.db_path,db))
        done=[r for r in done if r["id"] not in held]
        seen = {row["topic"].strip().casefold() for row in db.execute("SELECT topic FROM runs WHERE mode=?", (mode,))}
        # An explicit reader question has priority over the editor's proposed next episode.
        questions = [row["body"].strip() for row in db.execute(
            """SELECT n.body FROM learning_notes n LEFT JOIN runs r ON r.id=n.run_id
               WHERE n.kind='operator' AND n.body LIKE '%?' AND (n.run_id IS NULL OR r.mode=?)
               AND COALESCE(n.run_id,'') NOT IN (SELECT value FROM json_each(?))
               ORDER BY n.id DESC LIMIT 24""", (mode, json.dumps(sorted(held))))]
        questions.extend(json.loads(row["result"]).get("next_question", "") for row in done)
        topic = next((q.strip() for q in questions if isinstance(q, str) and 8 <= len(q.strip()) <= 240
                      and q.strip().casefold() not in seen), None)
        if not topic:
            return
        db.execute("UPDATE learning_schedule SET last_launch=?,last_topic=?,error='' WHERE id=1", (now, topic))
    try:
        return swarm.create_run(topic, 4, mode)
    except (ValueError, RuntimeError) as exc:
        with closing(connect(swarm.db_path)) as db, db:
            db.execute("UPDATE learning_schedule SET error=? WHERE id=1", (str(exc)[:240],))
