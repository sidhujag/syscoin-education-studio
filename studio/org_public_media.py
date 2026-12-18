"""Reviewed X and Reddit storyboards leave Studio only as custodian handoffs.

These functions have no account credentials, network or provider adapter. A
custodian's report never becomes a provider receipt, a read job or a grant claim.
Separately approved project channels reuse the revision checks in _render.
"""
from hashlib import sha256
import json
import re

from . import org_storyboard as board, org_store as store


_SCHEMA="""CREATE TABLE IF NOT EXISTS org_public_media(
    post INTEGER PRIMARY KEY REFERENCES org_public_posts(id), binding TEXT NOT NULL,
    prepared INTEGER, format TEXT, file_sha256 TEXT, attested INTEGER, withdrawn INTEGER)"""
_STAGE={"educational":"guide","proposed":"proposal","testnet":"testnet","released":"release"}
_REF=("project_id","work_id","pin","review_id","version","review","author")


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_public_media'").fetchone())


def get(db,post):
    if installed(db):
        return db.execute("SELECT * FROM org_public_media WHERE post=?",(post,)).fetchone()


def attach(db,post,binding):
    db.execute(_SCHEMA)
    db.execute("INSERT INTO org_public_media(post,binding) VALUES(?,?)",(post,store.compact(binding)))


def _revision(db,now,actor,project,work):
    """Only the creator and the project's direct reviewing manager see an offer."""
    from . import org_public as ledger
    row,story,sources,info=board._load(db,now,project,work)
    author=ledger._actor(db,info["author"])
    manager=author and author["parent_id"]==row["manager_id"] and ledger._actor(db,row["manager_id"])
    if (not author or not (actor==info["author"] or manager and actor==row["manager_id"])
            or info["issues"] or not (info["review"]=="owner" or
            info["review"]=="manager" and info["routine"] and manager)):
        raise store.Conflict("The storyboard needs current rights and independent review.")
    stages={f["stage"] for f in story["frames"]}-{"educational"}
    if len(stages)>1:
        raise ValueError("Use one claim stage per public lesson.")
    stage=next(iter(stages),"educational")
    frame=next(f for f in story["frames"] if f["stage"]==stage)
    source=ledger.source_url(_STAGE[stage],sources[frame["source"]-1]["url"])
    ref={k:info[k] for k in _REF}
    # Even a guide may cite more than one release. Include every distinct tag.
    releases=[]
    for panel in story["frames"]:
        url=sources[panel["source"]-1]["url"]
        proof=ledger._publication(db,now,_STAGE[panel["stage"]],url)
        if proof is None:
            raise store.Conflict("Every cited release needs a current GitHub reading.")
        if proof and proof not in releases:
            releases.append(proof)
    if releases:
        ref["publications"]=releases
    ref.update(stage=_STAGE[stage],source=source,rights=story["rights"],
               license=sources[story["license_source"]-1]["url"] if story.get("license_source") else "")
    return ref,story,sources,info["languages"]


def choices(db,now,actor):
    """Offer bounded, already reviewed choices, never raw work or private briefs."""
    from . import org_public as ledger
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_story_reviews'").fetchone():
        return []
    result=[]
    for row in db.execute("""SELECT p.id,w.id,w.title FROM org_projects p JOIN org_work w ON w.id=p.work_id
            JOIN org_story_reviews r ON r.work=w.id AND r.project=p.id
            WHERE r.decision='approve' AND (w.member_id=? OR p.manager_id=?)
            GROUP BY p.id ORDER BY max(r.id) DESC LIMIT 6""",(actor,actor)):
        try:
            ref,_,_,languages=_revision(db,now,actor,row[0],row[1])
        except ValueError:
            continue
        result.append(dict(ref,title=row[2],tracks=[
            dict(language=lang,digest=ledger.digest([ref,lang])) for lang in languages]))
        if len(result)==3:
            break
    return result


def _render(db,now,actor,project,work,language):
    from . import org_public as ledger
    ref,story,sources,languages=_revision(db,now,actor,project,work)
    if language not in languages:
        raise store.Conflict("Choose a current caption track.")
    captions=story.get("subtitles",{}).get(language) or [f["caption"] for f in story["frames"]]
    frames=[dict(caption=ledger._copy(_STAGE[f["stage"]],line),stage=f["stage"],
                 source=sources[f["source"]-1]["url"]) for f,line in zip(story["frames"],captions)]
    for frame in frames:
        ledger._check_version(frame["source"],frame["caption"])
    packet=board.export(db,now,project,work,ref["pin"],language,for_publication=True,allow_manager=True)
    binding=dict(ref,language=language,renderer=packet["source"]["renderer"],epoch=store.settings(db)["epoch"],
                 svg_sha256=sha256(packet["svg"].encode()).hexdigest(),
                 vtt_sha256=sha256(packet["vtt"].encode()).hexdigest(),
                 panels_sha256=ledger.digest(packet["frames"]))
    return binding,frames,packet


def prepare(db,now,actor,context,d,stage,source):
    from . import org_public as ledger
    for offer in context.get("media_revisions",()):
        for track in offer["tracks"]:
            if track["digest"]==d.get("digest"):
                language=track["language"]
                ref,*_=_revision(db,now,actor,offer["project_id"],offer["work_id"])
                if (ledger.digest([ref,language])!=track["digest"] or stage!=ref["stage"]
                        or source!=ref["source"]):
                    raise store.Conflict("Use the reviewed revision, stage and source.")
                return _render(db,now,actor,ref["project_id"],ref["work_id"],language)[0]
    raise ValueError("Choose an offered storyboard language and revision.")


def checked(db,now,p,m):
    """Rebuild the binding before approval, export, after local encoding and before attestation."""
    b=json.loads(m["binding"])
    ctl=store.settings(db)
    if (m["withdrawn"] or not ctl["enabled"] or b["epoch"]!=ctl["epoch"]
            or p["stage"]!=b["stage"] or p["source"]!=b["source"]):
        raise store.Conflict("This media handoff is no longer authorized.")
    new,frames,packet=_render(db,now,p["author"],b["project_id"],b["work_id"],b["language"])
    if new!=b:
        raise store.Conflict("Review the current storyboard before using it.")
    return dict(b,frames=frames),packet


def slot(db,now,p):
    """Share the account's rolling limit. Exported files may already be in use."""
    args=(p["provider"],p["account_id"],now-store.DAY,p["prior"])
    if db.execute("""SELECT 1 FROM org_public_attempts WHERE provider=? AND account_id=?
            AND operation='write' AND started>? AND (ended IS NULL OR status IN ('succeeded','unknown'))
            AND job IN (SELECT id FROM org_public_posts WHERE (prior IS NULL)=(? IS NULL))""",
            args).fetchone():
        return False
    return not installed(db) or not db.execute("""SELECT 1 FROM org_public_media m
            JOIN org_public_posts p ON m.post=p.id WHERE p.provider=? AND p.account_id=?
            AND coalesce(m.attested,m.prepared)>? AND (p.prior IS NULL)=(? IS NULL) AND p.id!=?""",
            (*args,p["id"])).fetchone()


def describe(db,now,p,m):
    """Retain history, but never offer a withdrawn or replaced render for reuse."""
    from . import org_public as ledger
    b=json.loads(m["binding"])
    result=dict(b,**{k:m[k] for k in ("prepared","format","file_sha256","attested","withdrawn")})
    if p["state"] in ("review","handoff"):
        ready=ledger.bound(db,now,ledger.account(db,p["provider"]),p)
        result["current"]=ready
        result["available"]=ready and p["state"]=="handoff" and slot(db,now,p)
    elif m["attested"]:
        try:
            ref,*_=_revision(db,now,p["author"],b["project_id"],b["work_id"])
            result["current"]=not m["withdrawn"] and not ledger.stale(db,p) and all(ref[k]==b[k] for k in ref)
        except ValueError:
            result["current"]=False
    return result


def owner(db,now,data,authorized):
    """The authenticated owner acts for the named custodian. Never dispatch a write."""
    from . import org_public as ledger, org_social as social
    op=data["action"]
    extras={"media_export":set(),"media_file":{"format","sha256","previous"},
            "media_confirm":{"format","sha256","remote"},"media_withdraw":set()}
    if (set(data)!={"action","digest","post_id","approved"}|extras[op] or data["approved"] is not True
            or not isinstance(data["digest"],str) or not installed(db)):
        raise ValueError("Confirm the exact media handoff.")
    key=store.integer(data["post_id"],1,2**53-1,"post")
    m=get(db,key)
    p=db.execute("SELECT * FROM org_public_posts WHERE id=? AND digest=?",(key,data["digest"])).fetchone()
    if not p or not m:
        raise store.Conflict("Refresh this media handoff.")
    if op=="media_withdraw":
        if not m["withdrawn"]:
            db.execute("UPDATE org_public_media SET withdrawn=? WHERE post=?",(now,key))
            db.execute("""UPDATE org_public_posts SET state=CASE WHEN state='attested' THEN state ELSE 'held' END,
                issue='Media withdrawn. Check downloaded copies and any native post.' WHERE id=?""",(key,))
        return
    if op=="media_confirm" and m["attested"] and (p["remote"],m["format"],m["file_sha256"])==(
            data["remote"],data["format"],data["sha256"]):
        return  # Lost reply. This is history, never another delivery.
    a=ledger.account(db,p["provider"])
    proof=ledger.authorization(db,now,a,p) if authorized and p["state"]=="handoff" and p["reviewed"] else None
    if not proof or not slot(db,now,p):
        raise store.Conflict("This media handoff is unavailable. Check the account, limits and current review.")
    if op=="media_export":
        packet=proof["packet"]
        # The packet itself may have reached the custodian even if the browser loses its reply.
        db.execute("UPDATE org_public_media SET prepared=? WHERE post=? AND prepared IS NULL",(now,key))
        return {k:packet[k] for k in ("svg","vtt","frames","duration_ms","language","pin")}
    fmt,file=data["format"],data["sha256"]
    if (fmt not in ("svg","webm") or not isinstance(file,str) or not re.fullmatch("[0-9a-f]{64}",file)
            or fmt=="svg" and file!=json.loads(m["binding"])["svg_sha256"]):
        raise ValueError("Choose the reviewed animation or a locally encoded WebM.")
    if not m["prepared"]:
        raise store.Conflict("Export the approved revision first.")
    if op=="media_file":
        if ((m["format"],m["file_sha256"])!=(fmt,file)
                and data["previous"]!=(m["file_sha256"] or "")):
            raise store.Conflict("Another tab selected a different file. Check this handoff.")
        db.execute("UPDATE org_public_media SET format=?,file_sha256=? WHERE post=?",(fmt,file,key))
        return
    if (m["format"],m["file_sha256"])!=(fmt,file):
        raise store.Conflict("Check the exact file selected by the custodian.")
    remote=data["remote"]
    url=social.permalink(a,remote)
    if ledger.reserved(db,p["provider"],remote):
        raise ValueError("That post already belongs to a receipt.")
    db.execute("UPDATE org_public_media SET attested=? WHERE post=?",(now,key))
    db.execute("UPDATE org_public_posts SET state='attested',remote=?,url=? WHERE id=?",(remote,url,key))
