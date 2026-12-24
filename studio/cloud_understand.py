"""Read-only receipts for earlier recording analysis."""
import json
from . import org_store as store

ERROR="The requested media analysis was unavailable. No additional model call was made."

def _unavailable(reason):
    return dict(state="unavailable",reason=reason)


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_clip_access'").fetchone()


def describe(db,items,now):
    """Only the original chat's owner sees the numerical evidence. No provider text or IDs."""
    if not items or not _installed(db):
        return
    for row in db.execute("""SELECT a.*,t.status FROM org_clip_access a LEFT JOIN org_turns t ON t.id=a.turn
                   WHERE event IN (SELECT value FROM json_each(?)) ORDER BY a.event,a.actor""",
                   (store.compact(list(items)),)):
        for file in items[row["event"]].get("media",()):
            if file["id"]!=row["attachment"]:
                continue
            if row["receipt"]:
                info=json.loads(row["receipt"])
            elif row["turn"]:
                info={"state":"processing" if row["status"]=="working" else "unconfirmed"}
            elif now>=row["expires"]:
                info={"state":"expired"}
            elif "route_pin" not in row.keys() or row["route_pin"] is None:
                info=_unavailable("This earlier request has no confirmed recipient route.")
            elif not db.execute("""SELECT 1 FROM org_chat_log l JOIN org_members m ON m.id=? AND m.active
                    WHERE l.event_id=? AND (l.thread='dm:'||m.id OR EXISTS(
                      SELECT 1 FROM org_chat_members g WHERE g.member_id=m.id AND g.joined_after<l.event_id
                        AND l.thread='group:'||g.group_id))""",(row["actor"],row["event"])).fetchone():
                info=_unavailable("This recipient left the conversation.")
            else:
                info=_unavailable("Central recording analysis is retired. The agent manages its own analysis.")
            file.setdefault("analysis",[]).append(dict(info,actor=row["actor"]))
