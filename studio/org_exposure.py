"""Opt-in confirmation of an already shared Spanish tutorial, separate from cohort totals.

Neither a project invitation nor its authorized copy establishes who read it. Only
an active viewer may confirm, before starting. No private work text is sent here.
"""
from hashlib import sha256
import json
import re

from . import org_store as store


_TABLE = """CREATE TABLE IF NOT EXISTS org_tutorial_readings(
    study BIGINT NOT NULL REFERENCES org_studies(id),
    member BIGINT NOT NULL REFERENCES org_community_members(id),
    confirmed BIGINT NOT NULL, checked_at BIGINT, head BIGINT,
    PRIMARY KEY(member,study))"""


def _installed(db):
    return db.table_exists('org_tutorial_readings')


def install(db):
    db.execute(_TABLE)


def register(db, design, metric):
    """The invitation is the only content authorized for participants.

    Match it byte for byte to a reviewed project submission or a previously
    adopted Studio-wide reference. Never opt legacy studies in retrospectively.
    """
    if (design.get("cohort")!="es-zksys" or not design.get("work_pin")
            or metric not in ("return_7d","onboarding_completion")):
        return
    artifact=design["artifact"]
    match=re.fullmatch(r"project:\d+/work:(\d+)/v:(\d+)",artifact)
    if match:
        row=db.execute("SELECT body FROM org_work WHERE id=%s AND kind='brief'",(int(match[1]),)).fetchone()
    elif design.get("adoption") and (match:=re.fullmatch(r"guide:(\d+)/v:(\d+)",artifact)):
        row=db.execute("""SELECT summary FROM org_guides WHERE id=%s AND revision=%s AND sector='*'
                          AND withdrawn=0 AND example=''""",tuple(map(int,match.groups()))).fetchone()
    else:
        return
    if row and db.execute("SELECT 1 FROM org_community_projects WHERE id=%s AND brief=%s",
                          (design["subject"],row[0])).fetchone():
        design["tutorial_revision"]=int(match[2])


def _choices(db, member, now):
    from . import org_learning
    if not org_learning.installed(db) or member["first_action"] or member["state"]!="active":
        return []
    rows=db.execute("""SELECT * FROM org_studies WHERE source='community' AND status='running'
        AND predeclared=1 AND contested=0 AND started<=%s AND start<=%s
        AND design::jsonb->>'subject'=%s AND design::jsonb->>'tutorial_revision' IS NOT NULL
        ORDER BY id""",(now,now,member["project"])).fetchall()
    if not rows:
        return []
    active=[]
    evidence=org_learning._evidence(db,now)
    for row in rows:
        item=org_learning._report(db,now,row,evidence,"owner")
        if item["status"]=="running" and item["artifact_verified"]:
            active.append((row["id"],item["revision"],item["started"],item["work_pin"],item["tutorial_revision"]))
    return active


def _offer(db, member, now):
    active=_choices(db,member,now)
    if not active:
        return None,[]
    # Several metrics may use the same tutorial. One opt-in covers only the
    # studies open at that moment. New studies cannot inherit consent.
    key=store.compact([member["identity"],member["id"],member["revision"],active])
    return dict(scope=sha256(key.encode()).hexdigest(),
                revisions=sorted({r[-1] for r in active})),active


def card(db,member,now):
    offer,active=_offer(db,member,now)
    if offer and _installed(db):
        confirmed={r[0] for r in db.execute("SELECT study FROM org_tutorial_readings WHERE member=%s",
                                            (member["id"],))}
        if confirmed:
            return {"confirmed":True} if any(r[0] in confirmed for r in active) else None
    return offer


def confirm(db,member,now,data):
    from . import cloud_readings
    offer,active=_offer(db,member,now)
    if (not offer or data.get("scope")!=offer["scope"] or data.get("confirmed") is not True):
        raise store.Conflict("Check the current tutorial before starting.")
    if db.execute("SELECT 1 FROM org_tutorial_readings WHERE member=%s",(member["id"],)).fetchone():
        raise store.Conflict("The tutorial was already confirmed.")
    # Freeze an optional dated Operations observation. No new poll or participant
    # telemetry. The public sample does not establish that the viewer used RPC.
    sample=cloud_readings.network(db,now,"zksys")["items"][0]
    for ident,_,started,_,_ in active:
        fresh=sample["status"]=="observed" and started<=sample["observed_at"]<=now
        db.execute("INSERT INTO org_tutorial_readings VALUES(%s,%s,%s,%s,%s)",
                   (ident,member["id"],now,sample["observed_at"] if fresh else None,
                    sample["head"] if fresh else None))


def forget(db,person):
    if _installed(db):
        db.execute("DELETE FROM org_tutorial_readings WHERE member=%s",(person,))


def _aggregate(db,row,design,now):
    """Use only the same consenting people for both numerator and denominator."""
    from . import org_community
    result=dict(status="pending" if now<row["end"] else "inconclusive",
                metric=row["metric"],kind=design["cohort"],revision=design["tutorial_revision"],
                method_version=design["method_version"])
    if now<row["end"] or not row["predeclared"] or not _installed(db):
        return result
    records=db.execute("""SELECT r.checked_at,r.head,m.first_action,m.attempted,m.stopped,m.completed,m.returned
        FROM org_tutorial_readings r JOIN org_community_members m ON m.id=r.member
        WHERE r.study=%s AND m.project=%s AND m.state='active' AND m.joined<=r.confirmed
        AND (m.first_action IS NULL OR m.first_action>=r.confirmed)
        AND r.confirmed>=%s AND r.confirmed<%s AND m.updated<=%s ORDER BY r.checked_at DESC NULLS LAST, r.member DESC""",
        (row["id"],design["subject"],row["started"],row["start"]+org_community.WEEK,now)).fetchall()
    completion=row["metric"]=="onboarding_completion"
    users=[r for r in records if r["attempted" if completion else "first_action"]]
    if len(users)<design["minimum"] or (completion and any(not (r["completed"] or r["stopped"]) for r in users)):
        return result
    result.update(status="observed",confirmed=len(records),denominator=len(users),
                  numerator=sum(bool(r["completed" if completion else "returned"]) for r in users))
    if users[0]["checked_at"] is not None:
        result["rpc"]=dict(checked_at=users[0]["checked_at"],head=users[0]["head"])
    return result


def summary(db,row,design,now):
    result=_aggregate(db,row,design,now)
    origin=design.get("adoption")
    if origin and result["status"]=="observed":
        # The study already validates this adoption and its complete ancestry.
        prior=db.execute("SELECT * FROM org_studies WHERE id=%s",(origin["id"],)).fetchone()
        previous=json.loads(prior["design"])
        if (previous.get("tutorial_revision") and previous["cohort"]==design["cohort"]
                and prior["metric"]==row["metric"]
                and previous["method_digest"]==design["method_digest"]
                and design["baseline_subject"] in (previous["subject"],previous["baseline_subject"])):
            original=_aggregate(db,prior,previous,now)
            if original["status"]=="observed":
                result["prior"]=dict(study=prior["id"],method_version=previous["method_version"],
                    numerator=original["numerator"],denominator=original["denominator"])
    return result
