"""Read, review and close earlier contributor exchanges. No new hosted exchanges."""
import re
import unicodedata

from . import org_community as projects, org_meet_memory, org_store as store

FIELDS = {"approve_exchange":{"approved"}, "confirm_exchange":{"confirmed"}, "withdraw_exchange":set()}

# Labels for previously recorded topics only. Nothing is scheduled by a label.
_GENERAL = {"steps":"A missing step","evidence":"Checking a claim","other":"Another obstacle"}
_SPANISH = {"guide":"La guía de zkSYS","network":"La red de prueba de zkSYS",
            "explorer":"El explorador de prueba de zkSYS","other":"Otro obstáculo"}


def _plain(value):
    text = unicodedata.normalize("NFKC", store.clean(value, 220, "observation"))
    if (not org_meet_memory.safe_body(text) or len(text)>220 or not text.isprintable()
            or sum(ch.isdecimal() for ch in text)>5
            or not re.fullmatch(r"[\w ,.!?¿¡'’“”()\-]+",text)
            or re.search(r"\d{4}|\w{32}|\b(?:case|caso|work|task|tarea|project|proyecto)\s+\d",text,re.I)):
        raise ValueError("Share one short observation without personal data, references or links.")
    return text


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_community_exchange'").fetchone()


def _allowed(member,viewers):
    return any(member["identity"]==projects._hash(member["project"],address) for address in viewers)


def _binding(db,ticket):
    # No public discussion or owner repurposing can inherit the invitation.
    if projects._independent(db,ticket):
        return None
    row=db.execute("""SELECT c.id,c.revision,c.lead_id,c.status,m.created_at,m.role,m.parent_id,m.region
        FROM org_cases c JOIN org_members m ON m.id=c.lead_id WHERE c.id=? AND m.active=1
        AND m.sector='community' AND m.rank='manager'
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id)""",(ticket,)).fetchone()
    return projects._hash(list(row)) if row else None


def _row(db,post):
    if _installed(db):
        return db.execute("SELECT * FROM org_community_exchange WHERE post=?",(post,)).fetchone()


def _topics(m):
    return _SPANISH if m["kind"]=="es-zksys" else _GENERAL


def card(db,now,m,item,viewers,owner):
    """Only public copy and this contributor's own scoped exchange."""
    if m["state"]!="active" or item["kind"]!="question" or not item["ticket"]:
        return
    row=_row(db,item["id"])
    if not row or row["state"]=="closed":
        return
    pin=_binding(db,item["ticket"])
    current=(pin and pin==row["binding"] and _allowed(m,viewers)
             and now<m["started"]+2*projects.WEEK and item["state"] in ("pending","reopened"))
    state=row["state"]
    if state=="working" and not db.execute("""SELECT 1 FROM org_turns WHERE id=?
            AND status='working' AND deadline>?""",(row["turn"],now)).fetchone():
        state="unconfirmed"
    # Worker admission alone must not invalidate a still-visible Withdraw
    # button. A content change always rotates the invitation revision.
    scope=projects._hash(pin,m["revision"],item["id"],
                        [row[k] for k in ("binding","topic","opening","kind","detail","answer")])
    if not current and state!="resolved":
        return dict(state="ended",scope=scope)
    out=dict(state=state,scope=scope,topic=_topics(m).get(row["topic"],"Earlier topic"),
             opening=row["opening"],kind=row["kind"],detail=row["detail"])
    if owner or state in ("answered","resolved"):
        out["answer"]=row["answer"]
    return out


def close(db,post,now):
    if _installed(db):
        db.execute("""UPDATE org_community_exchange SET state='closed',opening='',kind='',detail='',
            answer='',updated=?,turn=NULL WHERE post=?""",(now,post))


def change(db,now,m,data,owner,viewers):
    op=data["action"]
    if op not in FIELDS:
        raise ValueError("Use the existing shared conversation or owner answer for new questions.")
    post=store.integer(data.get("post"),1,projects.org_cases.MAX_ID,"question")
    item=db.execute("SELECT * FROM org_community_posts WHERE id=? AND author=?",(post,m["id"])).fetchone()
    if not item or (op!="withdraw_exchange" and owner!=(op=="approve_exchange")):
        raise PermissionError()
    offered=card(db,now,m,item,viewers,owner)
    if not offered or data.get("scope")!=offered["scope"]:
        raise store.Conflict("Refresh this exchange.")
    state=offered["state"]
    if op=="approve_exchange" and state=="review" and data.get("approved") is True:
        _plain(offered["answer"])
        db.execute("UPDATE org_community_exchange SET state='answered',updated=? WHERE post=?",(now,post))
    elif op=="confirm_exchange" and state in ("invited","answered") and data.get("confirmed") is True:
        db.execute("UPDATE org_community_exchange SET state='resolved',updated=? WHERE post=?",(now,post))
        db.execute("""UPDATE org_community_posts SET state='resolved',confirmed=1,decided=?
                      WHERE id=?""",(now,post))
        projects._case(db,now,m,item,"resolve")
    elif op=="withdraw_exchange":
        if state=="resolved":
            if owner:
                raise PermissionError()
            db.execute("""UPDATE org_community_posts SET state='reopened',confirmed=0,decided=NULL
                          WHERE id=?""",(post,))
            projects._case(db,now,m,item,"reopen")
        close(db,post,now)
    else:
        raise store.Conflict("Choose an available exchange action.")
    db.execute("UPDATE org_community_members SET revision=revision+1,updated=? WHERE id=?",(now,m["id"]))
