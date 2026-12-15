"""Wait for one new invitation to Aster. Mail never grants permission to join."""
import argparse
import os
from pathlib import Path
import select
import sys
import time

from . import codex_runner, org_inboxes, org_mail, org_meet, org_runtime, org_store


ACTOR = "coordinator"
POLL = 60


class Closed(Exception):
    """Local operator messages only. Never include data from the provider."""


def _identity(db):
    ctl = org_store.settings(db)
    if ctl["enabled"]:
        raise Closed("Private rehearsal requires a stopped organization.")
    if org_store.member(db, ACTOR)["rank"] != "coordinator":
        raise Closed("Coordinator unavailable.")
    row = db.execute("""SELECT * FROM org_accounts
                        WHERE member_id=? AND channel='email'""", (ACTOR,)).fetchone()
    if not row or row["provider"] not in org_inboxes._PROVIDERS:
        raise Closed("Connect the coordinator’s email first.")
    now = time.time()
    if row["deadline"] > now or org_inboxes.reconnecting(db, ACTOR, "email", now):
        raise Closed("The coordinator’s email is being checked or reconnected. Try again later.")
    return (ctl["epoch"], row["provider"], row["account_id"], row["handle"], row["key_ref"])


def _check(path, identity):
    with org_store.database(path) as db:
        if _identity(db) != identity:
            raise Closed("Organization or inbox changed.")
    started = int(time.time())
    # Manual checks lease only this member's verified email. Never use the
    # summary list to select an invitation: it can be truncated by other mail.
    org_inboxes.check(path, ACTOR)
    with org_store.database(path) as db:
        if _identity(db) != identity or not db.execute("""SELECT 1 FROM org_accounts
                WHERE member_id=? AND channel='email' AND issue='' AND checked_at>=?
                AND lease IS NULL""", (ACTOR, started)).fetchone():
            raise Closed("Could not verify a fresh reading of the coordinator’s email.")


def _candidate(path, identity, baseline, armed):
    with org_store.database(path) as db:
        if _identity(db) != identity:
            raise Closed("Organization or inbox changed.")
        rows = db.execute("""SELECT id,source,at,received_at,url,redacted FROM org_notifications
                             WHERE member_id=? AND channel='email' AND calendar=1
                               AND id>? AND at>? AND received_at>? LIMIT 2""",
                          (ACTOR, baseline, armed, armed)).fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise Closed("Multiple invitations arrived. Select the intended meeting manually.")
        # A full provider batch can leave another invitation beyond the cursor.
        if db.execute("""SELECT count(*) FROM org_notifications WHERE member_id=?
                         AND channel='email' AND id>?""", (ACTOR, baseline)).fetchone()[0] >= org_mail._LIMIT:
            raise Closed("Too much new mail to verify a single invitation. Check the inbox manually.")
        row = rows[0]
        if (not org_inboxes._MEET.fullmatch(row["url"])
                or not row["at"] <= row["received_at"] <= time.time()
                or db.execute("""SELECT 1 FROM org_notifications WHERE member_id=? AND channel='email'
                                 AND url=? AND id!=?""", (ACTOR, row["url"], row["id"])).fetchone()):
            raise Closed("This is not a unique new private meeting. Check the invitation manually.")
        return row


def _confirm(seconds):
    import termios
    if not sys.stdin.isatty():
        return False
    # A Y typed before this exact invitation was found must never authorize it.
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    print(f"One invitation arrived. Verify the link in Studio with the host. Sender unverified. "
          f"Type Y and press Enter within {seconds}s only for the agreed private call.", flush=True)
    ready, _, _ = select.select([sys.stdin], [], [], seconds)
    return bool(ready) and sys.stdin.readline().strip() == "Y"


def wait_for_host(path, wait, api, render, *, shared_chat=False):
    with org_store.database(path) as db:
        identity = _identity(db)
    _check(path, identity)
    with org_store.database(path) as db:
        baseline = db.execute("""SELECT coalesce(max(id),0) FROM org_notifications
                                 WHERE member_id=? AND channel='email'""", (ACTOR,)).fetchone()[0]
    armed = int(time.time())
    stop = time.monotonic() + wait

    def remaining():
        now = time.time()
        left = min(stop - time.monotonic(), armed + wait - now)
        if left <= 0 or now < armed:
            raise Closed("Invitation window expired.")
        return left

    print(f"Armed for {wait}s. Invite Aster to a new private Meet now. Checking email once a minute.", flush=True)
    while True:
        time.sleep(min(POLL, remaining()))
        remaining()
        _check(path, identity)
        item = _candidate(path, identity, baseline, armed)
        seconds = int(remaining())
        if item:
            break
        print(f"No fresh invitation yet. {seconds}s left.", flush=True)
    prompt = time.monotonic()
    if not seconds or not _confirm(min(90, seconds)):
        raise Closed("Host confirmation missing.")
    remaining()
    delay = time.monotonic() - prompt
    if delay >= 90:
        raise Closed("Host confirmation expired.")
    # The operator's Y is scoped to the exact still-current invitation. A
    # second invitation can arrive even during a short confirmation prompt.
    if _candidate(path, identity, baseline, armed) != item:
        raise Closed("Invitation changed during confirmation.")
    _check(path, identity)
    if _candidate(path, identity, baseline, armed) != item:
        raise Closed("Invitation changed during confirmation.")
    remaining()
    code = item["url"].rsplit("/", 1)[1]
    room = org_meet.Conversation(path, identity[0], int(time.time()) + org_meet.REHEARSAL_DURATION,
                                 "", rehearsal=True, clock=time.time)
    org_meet.attend(room, api, code, render, shared_chat=shared_chat)


def main():
    parser = argparse.ArgumentParser(description="Supervise one fresh Meet invitation to Aster’s email.")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--wait", type=int, default=600, help="New invitation window in seconds (61–600)")
    parser.add_argument("--consent", action="store_true", help="Participants consent to captions and AI voice")
    parser.add_argument("--shared-chat", action="store_true", help="Include public in-meeting chat in the conversation")
    args = parser.parse_args()
    if not args.consent or not sys.stdin.isatty():
        parser.error("Confirm participant agreement with --consent and use an interactive terminal.")
    if not POLL < args.wait <= 600 or not 1 <= args.port <= 65535:
        parser.error("Check the local port and choose a 61–600 second invitation window.")
    if not args.database.is_file() or not codex_runner.enabled():
        parser.error("Select the existing Studio database and Codex provider.")
    token = os.environ.pop("STUDIO_ATTENDEE_KEY", "")
    ffmpeg = Path.home() / "Library/Application Support/Syscoin Education Studio/bin/ffmpeg"
    if not token or not ffmpeg.is_file() or not org_meet.provider_ready():
        parser.error("Check the local Attendee key, audio setup and Codex availability.")
    api = org_meet.Attendee(args.port, token)
    if not isinstance(api("?deduplication_key=studio-aster-preflight").get("results"), list):
        parser.error("Unexpected participant service response.")
    if not org_meet.audio("Local audio check.", ffmpeg):
        parser.error("Voice check failed.")
    wait_for_host(args.database, args.wait, api, lambda line: org_meet.audio(line, ffmpeg),
                  shared_chat=args.shared_chat)


if __name__ == "__main__":
    try:
        main()
    except Closed as exc:
        raise SystemExit(str(exc) + " No request to join sent.") from None
    except (KeyboardInterrupt, org_runtime.Interrupted):
        print("Stopped.")
    except Exception:
        raise SystemExit("Interrupted. Verify the inbox and local participant status before retrying.") from None
