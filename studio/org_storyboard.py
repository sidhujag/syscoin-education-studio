"""Owner storyboard projection and revalidated, revision-specific media access.

No network, credentials, publication or external assets. Publication callers must
separately verify channel permission in the same transaction as the last check.
"""
from functools import lru_cache
from hashlib import sha256
import json
import re
import time
from urllib.parse import urlsplit

from . import org_lineage, org_store as store


SCENES = ("studio", "workshop", "conversation", "outdoors")
STAGES = ("educational", "proposed", "testnet", "released")
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[A-Za-z]{2,4})?")
_RELEASE = re.compile(r"\b(?:shipped|released|now available|generally available|latest release|now live|"
                      r"ya disponible|se lanzó|en producción|lancé|en production)\b", re.I)
_RELEASE_URL = re.compile(r"https://github\.com/syscoin/[a-zA-Z0-9_.-]+/releases/tag/"
                          r"(?:zksync-os-(?:server-)?|syscoin-|pali-wallet-)?v?\d{1,6}(?:[.-]\d{1,6}){1,4}")
_DEPLOYMENT = re.compile(r"\b(?:in production|deployed|live on mainnet|on mainnet now|mainnet is live|"
                         r"en producción|en production|en la red principal)\b",re.I)
_TESTNET = re.compile(r"\b(?:testnet|red de pruebas|réseau de test)\b",re.I)
_LICENSE = re.compile(r"\b(?:licen[sc]e[s]?|licencia[s]?|creative commons)\b",re.I)
_SCHEMA = """CREATE TABLE IF NOT EXISTS org_story_reviews(
 id INTEGER PRIMARY KEY, project INTEGER NOT NULL REFERENCES org_projects(id),
 work INTEGER NOT NULL REFERENCES org_work(id), pin TEXT NOT NULL,
 actor TEXT NOT NULL, decision TEXT NOT NULL, created_at INTEGER NOT NULL
)"""


def _label(value):
    if not isinstance(value,str) or not _LANGUAGE.fullmatch(value):
        raise ValueError("Use a language code such as en, es or pt-BR.")
    return value


def _caption(value):
    caption = " ".join(store.clean(value,240,"caption").split())
    # XML 1.0 excludes these two BMP noncharacters even in escaped text.
    if "\ufffe" in caption or "\uffff" in caption:
        raise ValueError("Use valid text for the illustrated caption.")
    return caption


def normalize(data):
    """Parse only the authoring contract. Never copy arbitrary fixture fields."""
    frames=data.get("frames") if isinstance(data,dict) else None
    if not isinstance(frames,list) or not 2<=len(frames)<=6:
        raise ValueError("Use two to six frames.")
    story={"frames":[]}
    for raw in frames:
        if not isinstance(raw,dict) or raw.get("scene") not in SCENES:
            raise ValueError("Choose an illustrated scene.")
        cast=raw.get("member_ids",[])
        if not isinstance(cast,list) or len(cast)>3 or not all(isinstance(p,str) and
                re.fullmatch(r"[a-z0-9_-]{1,100}",p) for p in cast):
            raise ValueError("Choose up to three characters.")
        frame=dict(scene=raw["scene"],caption=_caption(raw.get("caption")),member_ids=cast)
        if "stage" in raw:
            if raw["stage"] not in STAGES:
                raise ValueError("Choose educational, proposed, testnet or released.")
            frame["stage"]=raw["stage"]
        if "source" in raw:
            frame["source"]=store.integer(raw["source"],1,8,"source number")
        if "seconds" in raw:
            frame["seconds"]=store.integer(raw["seconds"],3,20,"frame duration")
        story["frames"].append(frame)
    if "rights" in data:
        if data["rights"] not in ("unknown","original","licensed"):
            raise ValueError("Specify original, licensed or unknown rights.")
        story["rights"]=data["rights"]
    if "license_source" in data:
        story["license_source"]=store.integer(data["license_source"],1,8,"license source number")
    if "language" in data:
        story["language"]=_label(data["language"])
    tracks=data.get("subtitles",{})
    if not isinstance(tracks,dict) or len(tracks)>4:
        raise ValueError("Supply up to four subtitle tracks.")
    tags={story.get("language","und").lower()}
    for tag,lines in tracks.items():
        if _label(tag).lower() in tags or not isinstance(lines,list) or len(lines)!=len(frames):
            raise ValueError("Use one caption per frame for each distinct language.")
        tags.add(tag.lower())
        story.setdefault("subtitles",{})[tag]=[_caption(s) for s in lines]
    return story


def _sources(value):
    """Keep numbered citations stable. A malformed list cannot supply evidence."""
    try:
        rows=json.loads(value)
        if not isinstance(rows,list) or len(rows)>8:
            return []
        result=[]
        for src in rows:
            url=store.clean(src["url"],2048,"source URL")
            parsed=urlsplit(url)
            if (not url.startswith("https://") or not parsed.hostname or parsed.username is not None
                    or parsed.password is not None or parsed.port not in (443,None)
                    or "\\" in url or re.search(r"\s",url)
                    or re.search(r"(?i)[?&](?:auth|key|code|token|signature|access_token)=",url)):
                return []
            result.append(dict(title=store.clean(src.get("title") or parsed.hostname,180,"source title"),url=url))
        return result
    except (AttributeError,KeyError,TypeError,ValueError):
        return []


@lru_cache(maxsize=1)
def _guides():
    # Exactly the pinned passages in read=media. Only bundled public documents
    # can establish this path, never an agent-provided address or a private note.
    from . import org_briefs
    index={}
    for topic in org_briefs._GUIDES:
        guide=org_briefs._guide(0,topic=topic)
        if guide:
            _,excerpt,_,source=guide
            index[source["url"],source["title"]]=excerpt
    return index


def evidence(sources):
    """Bounded excerpts in citation order. These stay in the review packet."""
    if not sources or len(sources)>8:
        return []
    result=[_guides().get((s.get("url"),s.get("title"))) for s in sources]
    return result if all(result) else []


def _issues(story,sources,title):
    problems=[]
    rights=story.get("rights")
    if rights not in ("original","licensed"):
        problems.append("The creator must identify the rights to this work.")
    if rights=="licensed":
        linked=story.get("license_source",0)
        if (not 1<=linked<=len(sources) or not _LICENSE.search(
                sources[linked-1]["title"]+" "+urlsplit(sources[linked-1]["url"]).path)):
            problems.append("Cite the license before review.")
    elif "license_source" in story:
        problems.append("Clarify whether the work is licensed or original.")
    if story.get("language","und")=="und":
        problems.append("Identify the caption language.")
    if not sources:
        problems.append("Attach a public source from Studio’s reading list.")
    stages=set()
    for n,frame in enumerate(story["frames"]):
        stage=frame.get("stage")
        stages.add(stage)
        lines=[frame["caption"],*(track[n] for track in story.get("subtitles",{}).values())]
        label=f"Frame {n+1} "
        if not stage:
            problems.append(label+"needs a claim stage.")
        if any(_DEPLOYMENT.search(line) for line in lines):
            problems.append(label+"claims a deployment. This review cannot verify activation.")
        if stage!="testnet" and any(_TESTNET.search(line) for line in lines):
            problems.append(label+"needs a testnet label.")
        if stage!="released" and any(_RELEASE.search(line) for line in lines):
            problems.append(label+"uses release wording outside the released stage.")
        source=frame.get("source",0)
        if not 1<=source<=len(sources):
            problems.append(label+"needs a matching source number.")
        elif stage=="released" and not _RELEASE_URL.fullmatch(sources[source-1]["url"]):
            problems.append(label+"needs a tagged project release as evidence.")
    if _DEPLOYMENT.search(title):
        problems.append("The title claims a deployment that this review cannot verify.")
    if _TESTNET.search(title) and stages!={"testnet"}:
        problems.append("The title needs a consistent testnet label.")
    if _RELEASE.search(title) and stages!={"released"}:
        problems.append("The title claims a release for content with another stage.")
    return problems


def _barrier(db,work):
    """A hold fences this revision everywhere. Clearing it never restores approvals."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_story_reviews'").fetchone():
        return db.execute("""SELECT * FROM org_story_reviews WHERE work=? AND actor='owner'
                             AND decision IN ('hold','release') ORDER BY id DESC LIMIT 1""",(work,)).fetchone()


def stale(db,work):
    """Reveal that the submitted version is obsolete without disclosing a private edit."""
    return bool(db.execute("""SELECT 1 FROM org_work w JOIN org_work newer ON newer.root=w.root
                       WHERE w.id=? AND w.kind='storyboard' AND newer.version>w.version LIMIT 1""",
                       (work,)).fetchone())


def review_flags(db,work):
    flags={}
    if barrier:=_barrier(db,work):
        flags["media_hold_id"]=barrier["id"]
        if barrier["decision"]=="hold":
            flags["media_review"]="held"
    if stale(db,work):
        flags["stale_media"]=True
    return flags


def _latest(db,project,work):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_story_reviews'").fetchone():
        return None
    barrier=_barrier(db,work)
    if barrier and barrier["decision"]=="hold":
        return barrier
    return db.execute("""SELECT * FROM org_story_reviews WHERE project=? AND work=?
                         AND decision='approve' AND id>? ORDER BY id DESC LIMIT 1""",
                         (project,work,barrier["id"] if barrier else 0)).fetchone() or barrier


def _load(db,now,project_id,work_id,pin=None):
    """Check the project, work, ancestry and active attachment on every read."""
    store.integer(project_id,1,2**63-1,"project ID")
    store.integer(work_id,1,2**63-1,"work ID")
    row=db.execute("""SELECT p.id,p.last_update,p.updated_at,p.status,p.manager_id,p.lead_id,
                 w.id AS work_id,w.root,w.version,w.member_id,w.title,w.story,w.sources,
                 (SELECT id FROM org_work prev WHERE prev.root=w.root AND prev.version=w.version-1) AS prior
              FROM org_projects p JOIN org_work w ON w.id=p.work_id
              WHERE p.id=? AND w.id=? AND w.kind='storyboard'
              AND NOT EXISTS (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)
              AND NOT EXISTS (SELECT 1 FROM org_work next WHERE next.root=w.root AND next.version>w.version)
              AND NOT EXISTS (SELECT 1 FROM org_work v JOIN org_simulated_work s ON s.id=v.id
                              WHERE v.root=w.root)""",(project_id,work_id)).fetchone()
    checks=org_lineage.Inputs()
    if (not row or not checks.projects(db,now,[row]) or checks.filter(db,now,"work",
            (r[0] for r in db.execute("SELECT id FROM org_work WHERE root=?",(row["root"],))))):
        raise store.Conflict("This storyboard is no longer current.")
    story=normalize(json.loads(row["story"]))
    sources=_sources(row["sources"])
    from . import story_render
    binding=[story_render.VERSION,project_id,row["last_update"],row["updated_at"],row["status"],
             row["manager_id"],row["lead_id"],work_id,row["version"],row["prior"],row["member_id"],
             row["title"],story,sources,sorted(checks.seen.items())]
    digest=sha256(store.compact(binding).encode()).hexdigest()
    if pin is not None and pin!=digest:
        raise store.Conflict("Refresh the storyboard before using this revision.")
    review=_latest(db,project_id,work_id)
    approved=None
    issues=_issues(story,sources,row["title"])
    if row["status"] in ("blocked","paused"):
        issues.append("The project is on hold.")
    if review:
        if review["decision"]=="hold":
            approved="held"
        elif review["decision"]=="approve" and review["pin"]==digest:
            approved="owner" if review["actor"]=="owner" else "manager"
    # Legacy SQL links remain inspectable. A real handoff by the author is
    # required for independent manager approval within a standing grant.
    attached=db.execute("""SELECT 1 FROM org_project_updates WHERE project_id=? AND work_id=?
                           AND member_id=? AND kind IN ('create','update') LIMIT 1""",
                        (project_id,work_id,row["member_id"])).fetchone()
    from . import org_projects
    routine=bool(attached and org_projects.confirmed(db,project_id,work_id)
                 and story.get("rights")=="original" and evidence(sources)
                 and all(f.get("stage") in ("educational","proposed") for f in story["frames"]))
    info=dict(pin=digest,project_id=project_id,work_id=work_id,version=row["version"],
              supersedes=row["prior"],languages=[story.get("language","und"),*story.get("subtitles",{})],
              issues=issues,review_id=review["id"] if review else 0,review=approved or "pending",
              routine=routine,author=row["member_id"])
    return row,story,sources,info


def details(db,now,project_id,work_id):
    _,story,sources,info=_load(db,now,project_id,work_id)
    return dict(story=story,sources=sources,media=info)


def _load_exact(db,now,project_id,work_id,pin):
    if not isinstance(pin,str):
        raise ValueError("Specify an exact revision.")
    return _load(db,now,project_id,work_id,pin)


def _readiness(info,allow_manager):
    signed=info["review"]=="owner" or (
        allow_manager is True and info["routine"] and info["review"]=="manager")
    return dict(info,ready=signed and not info["issues"])


def readiness(db,now,project_id,work_id,pin,*,allow_manager=False):
    """A channel grant is separate. Enable manager review only inside its scope."""
    return _readiness(_load_exact(db,now,project_id,work_id,pin)[3],allow_manager)


def _decide(db,now,info,actor,decision):
    db.execute(_SCHEMA)
    # Both review lookups start from one work, not the whole retained archive.
    if not db.execute("SELECT 1 FROM pragma_index_list('org_story_reviews') WHERE name='org_story_review_work'").fetchone():
        db.execute("CREATE INDEX org_story_review_work ON org_story_reviews(work)")
    db.execute("""INSERT INTO org_story_reviews(project,work,pin,actor,decision,created_at)
                   VALUES(?,?,?,?,?,?)""",(info["project_id"],info["work_id"],info["pin"],actor,decision,now))


def _check_tracks(db,row,story,sources,info):
    """A failed render in any language blocks sign-off on the whole lesson."""
    from . import story_render
    for language in info["languages"]:
        story_render.package(db,row,story,sources,info,language)


def manager_review(db,now,who,project_id,decision,context):
    """The internal sign-off and any media approval must refer to reviewable work."""
    body=decision["body"].strip()
    submitted=db.execute("""SELECT w.id FROM org_projects p JOIN org_work w ON p.work_id=w.id
                        WHERE p.id=? AND w.kind='storyboard'""",(project_id,)).fetchone()
    explicit=body.startswith("Approve media #")
    if not submitted:
        if explicit:
            raise ValueError("Review the current storyboard attachment first.")
        return
    work_id=submitted["id"]
    row,story,sources,info=_load(db,now,project_id,work_id)
    if info["review"]=="held" or info["issues"]:
        raise ValueError("This storyboard is held or needs a correction before sign-off.")
    packet=(context or {}).get("my_work",{})
    items=[packet.get("inspect"),*packet.get("also_attached",[])]
    seen=next((w for w in items if w and w.get("id")==work_id and not w.get("simulated")),None)
    barrier=_barrier(db,work_id)
    if (not seen or seen.get("stale_media") or seen.get("media_review")=="held" or
            seen.get("media_hold_id",0)!=(barrier["id"] if barrier else 0) or
            seen.get("version")!=row["version"] or seen.get("title")!=row["title"] or
            seen.get("story")!=story or seen.get("sources")!=sources):
        raise ValueError("Review the current storyboard attachment first.")
    _check_tracks(db,row,story,sources,info)
    if not explicit:
        return
    match=re.match(r"Approve media #([1-9][0-9]{0,17})\r?\n\S",body)
    if not match or int(match[1])!=work_id:
        raise ValueError("Use the exact approval on one line, then explain the source checks.")
    if (row["manager_id"]!=who["id"] or row["member_id"]==who["id"] or
            store.member(db,row["member_id"])["parent_id"]!=who["id"] or
            not info["routine"] or seen.get("media_evidence")!=evidence(sources)):
        raise ValueError("This storyboard needs independent review or a correction.")
    _decide(db,now,info,who["id"],"approve")


def _render(db,row,story,sources,info,language,*,for_publication=False,allow_manager=False):
    # Render the exact tuple already checked in this uninterrupted workspace read.
    info=_readiness(info,allow_manager)
    if for_publication and not info["ready"]:
        raise store.Conflict("The current storyboard needs review.")
    from . import story_render
    return story_render.package(db,row,story,sources,info,language or info["languages"][0])


def export(db,now,project_id,work_id,pin,language="",*,for_publication=False,allow_manager=False):
    """Render only a current, authorized revision. Return data, never run a posting action."""
    return _render(db,*_load_exact(db,now,project_id,work_id,pin),language,
                   for_publication=for_publication,allow_manager=allow_manager)


def action(swarm,data,now=None):
    now=int(time.time()) if now is None else now
    action=data.get("action")
    fields={"action","project_id","work_id","pin","review_id"}
    fields|={"export":{"language"},"approve":{"rights","claims"},"hold":set()}.get(action,set())
    if action not in ("export","approve","hold","release") or set(data)!=fields:
        raise ValueError("Choose one storyboard action.")
    with store.database(swarm.db_path,write=action!="export") as db:
        args=(db,now,data["project_id"],data["work_id"],data["pin"])
        row,story,sources,info=_load_exact(*args)
        review_id=store.integer(data["review_id"],0,2**63-1,"review ID")
        if info["review_id"]!=review_id:
            raise store.Conflict("The review changed.")
        if action=="export":
            return _render(db,row,story,sources,info,_label(data["language"]))
        if action=="release" and info["review"]!="held":
            raise store.Conflict("There is no active hold on this revision.")
        if action!="release" and info["review"]=="held":
            raise store.Conflict("Clear an active hold explicitly before reviewing this revision.")
        if action=="approve" and (info["issues"] or data["rights"] is not True or data["claims"] is not True):
            raise store.Conflict("Confirm the rights and evidence first.")
        if action=="approve":
            _check_tracks(db,row,story,sources,info)
        _decide(db,now,info,"owner",action)
        return readiness(*args)
