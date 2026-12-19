"""Versioned internal work. The browser receives inert text, data and chart points."""

from contextlib import nullcontext
import json
import math
from urllib.parse import urlsplit

from . import operations, org_briefs, org_comparison, org_observations
from .org_store import clean, compact, database, event, integer


READS = {
    "rpc": "Public RPC + explorer samples. data.items has id, label, status, head, delta, observed_at, history.",
    "upstream": "Recent public project, release and pull request metadata from Studio's cache.",
    "developers": "Public change evidence and developer documentation.",
    "media": "Citable reference material for an educational piece.",
    "community": "Local terminology and public documentation for your audience.",
    "settlement": "Dated comparison of Starknet's proposed L1 with Syscoin, including source links.",
    "activity": "My team's internal workload. data.items has name, turns, pending, last_at. Never user adoption.",
    "library": "Look up a Studio source by its ID from the reading list.",
    "zksys": "Read-only zkSYS Genesis testnet height and SHA-256 check.",
    "tanenbaum": "Read-only Tanenbaum testnet height and SHA-256 check.",
}
TESTNET = {"zksys", "tanenbaum"}
KINDS = ("brief", "proposal", "design", "program", "chart", "storyboard", "funding")
TITLE_LIMIT = 125
BODY_LIMIT = 4500
MAX_WORK_BYTES = 32768


def can_read_capacity(swarm, who):
    return callable(getattr(swarm,"org_server_capacity",None))


def available(testnet):
    from . import cloud_readings
    if cloud_readings.enabled():
        return {**READS, "rpc":"Dated public zkSYS and Tanenbaum RPC samples with history.",
                **{chain:f"Cached {chain} chain ID and height. No live request." for chain in TESTNET}}
    return {k:v for k,v in READS.items() if testnet or k not in TESTNET}


def cached(db, read, now):
    from . import cloud_readings
    if read=="rpc" or read in TESTNET:
        return cloud_readings.network(db,now,read)
    if read in ("upstream","developers"):
        report = (org_briefs.engineering if read=="upstream" else org_briefs.developers)(db,now)
        return dict(report,public_cache=read)
    return {}


def last_read(db, who, now):
    # A previous turn may predate a failed check or the freshness deadline.
    saved = json.loads(who["tool"] or "{}")
    if key:=saved.get("public_cache"):
        from . import cloud_readings
        return cached(db,key,now) if cloud_readings.enabled() else {}
    return saved


def observe(swarm, who, read, reference, now):
    path = swarm.db_path
    if not read:
        return {}
    if read == "infrastructure" and can_read_capacity(swarm,who):
        return swarm.org_server_capacity()
    if read == "library":
        page = swarm.catalog.get(reference)
        if not page:
            return {"title":"Unknown reference", "body":"Choose a source ID from the reading list."}
        return {"title":page["title"], "body":page["excerpt"][:2600],
                "sources":[{"title":page["title"], "url":page["url"]}]}
    from . import cloud_readings
    if (cloud_readings.enabled() and read in ("rpc","upstream","developers",*TESTNET)
            or read in TESTNET and (getattr(swarm,"model_provider",None)=="api" or not operations._enabled())):
        with database(path) as db:
            return cached(db,read,now)
    if read == "rpc":
        if getattr(swarm, "organization_only", False):
            return {"title":"No network monitor in this workspace",
                    "body":"Use the main Studio for live service health. This workspace has no RPC samples.",
                    "items":[], "attention":False, "sources":[]}
        # Legacy snapshots can also be present without the hosted sampler. Read
        # both the summary and its public samples from the same saved snapshot.
        with (database(path) if hasattr(path, "org_database") else nullcontext()) as db:
            snapshot = operations.state(path, now=now, include_operator=False, db=db)
            if db is not None and snapshot["checked_at"] is None:
                return {"title":"No public RPC readings available",
                        "body":"This workspace has no RPC samples available. Current network health is unknown.",
                        "items":[], "attention":False, "sources":[]}
            pack = org_observations.engineering(path, now, include_operator=False, db=db)
        pack["items"] = [{k:item[k] for k in ("id","label","status","head","delta","observed_at","history")}
                         for item in snapshot["checks"] if item["id"] not in operations.OPERATOR]
        return pack
    if read == "activity":
        with database(path) as db:
            group = who["parent_id"] if who["rank"] == "staff" else who["id"]
            # A staff member sees only their own workload.
            rows = db.execute("""SELECT m.name,b.turns,b.last_at,
                (SELECT count(*) FROM org_events WHERE peer_id=m.id AND unread=1) AS pending
                FROM org_members m JOIN org_minds b ON b.id=m.id
                WHERE m.active AND (m.id=? OR (m.parent_id=? AND ?)) ORDER BY m.name""",
                (who["id"], group, who["rank"] != "staff"))
            return {"title":"Internal work", "body":"Agent work only. No external reach data.",
                    "items":[dict(row) for row in rows]}
    if read in TESTNET:
        return org_observations.testnet(read)
    if read == "community":
        return org_briefs.community(path, now, who["region"])
    return {"upstream":org_briefs.engineering, "developers":org_briefs.developers,
            "media":org_briefs.marketing, "settlement":org_comparison.compare}[read](path, now)


def sources(observation):
    # Only built-in sources returned by the reader can become active links.
    result = []
    for entry in observation.get("sources", [])[:8]:
        parsed = urlsplit(entry["url"])
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            result.append({"title":(entry.get("title") or parsed.hostname)[:180], "url":entry["url"]})
    return result


def chart(data):
    if not isinstance(data, dict):
        raise ValueError("Return chart data as one object.")
    labels, values = data.get("labels"), data.get("values")
    if (type(labels) is not list or type(values) is not list or
            not 1 <= len(values) <= 36 or len(labels) != len(values) or
            any(type(x) not in (int,float) or not -1e15 <= x <= 1e15 or not math.isfinite(x) for x in values)):
        raise ValueError("Use 1–36 labels with one finite number per label.")
    style = data.get("type","bars")
    if style not in ("bars", "line"):
        raise ValueError("Choose line or bars.")
    return {"type":style, "labels":[clean(x,80,"chart label") for x in labels], "values":values,
            "unit":clean(data.get("unit",""),32,"chart unit",optional=True)}


def _story(raw):
    from . import org_storyboard
    data = json.loads(clean(raw,4800,"storyboard"))
    story = org_storyboard.normalize(data)
    selection = data.get("citation_source","prior")
    if selection not in ("prior","last_read"):
        raise ValueError("Keep prior storyboard citations or select last_read.")
    return story,selection


def story_sources(db, actor, spec, context, project, attachment, links):
    """Numbered sources follow the work unless the author chooses a new reading."""
    from . import org_projects, org_storyboard
    if spec["citation_source"] == "last_read":
        indexes = [frame.get("source",0) for frame in spec["story"]["frames"]]
        indexes.append(spec["story"].get("license_source",0))
        if (not links or max(indexes)>len(links)
                or org_storyboard._sources(compact(links))!=links):
            raise ValueError("Read the replacement sources first and check the frame references.")
        return links
    prior = None
    if spec["revision_of"]:
        prior = db.execute("""SELECT sources FROM org_work WHERE id=? AND member_id=?
                           AND kind='storyboard'""",(spec["revision_of"],actor)).fetchone()
    elif project.get("action")=="update" and attachment==-1:
        # A successor can create their own corrected version from an assigned,
        # delivered attachment. They cannot edit another author's private work.
        key = project["id"]
        prior = db.execute("""SELECT w.sources,w.id FROM org_projects p JOIN org_work w ON p.work_id=w.id
                           WHERE p.id=? AND p.lead_id=? AND w.member_id!=? AND w.kind='storyboard'""",
                           (key,actor,actor)).fetchone()
        if prior:
            packet = context.get("my_work",{})
            items = [packet.get("inspect"),*packet.get("also_attached",[])]
            if not org_projects.confirmed(db,key,prior["id"]) or not any(
                    item and item["id"]==prior["id"] and not item.get("simulated")
                    and key in item.get("current_for",()) for item in items):
                raise ValueError("Review the current storyboard before replacing it.")
    if prior is None:
        return links
    saved = org_storyboard._sources(prior["sources"])
    if not saved and prior["sources"]!="[]":
        raise ValueError("Read the evidence again and select last_read to replace invalid citations.")
    return saved


def _required_text(value, limit, label):
    # Preserve the full plain-text and private-data checks. Only the two
    # missing fields need a distinct diagnostic from the length limit.
    text = clean(value, limit, label, optional=True)
    if not text:
        raise ValueError(f"The {label} is empty.")
    return text


def calculation(kind, source, payload):
    """Validate a local run, including the requested output format."""
    from . import org_lab
    checked = org_lab.run(source,payload)
    output = clean(checked["output"],3000,"computed result")
    ok = checked["ok"] is True
    return dict(output=output, ok=ok, chart=chart(json.loads(output)) if ok and kind=="chart" else None)


def prepare(spec, observation):
    """Test an agent's own data program. No SQL writer lock while the child runs."""
    kind = spec["kind"]
    if not kind:
        return None
    if kind not in KINDS:
        raise ValueError("Unknown work type.")
    result = {"kind":kind, "title":_required_text(spec["title"],TITLE_LIMIT,"work title"),
              "body":_required_text(spec["body"],BODY_LIMIT,"work description"),
              "revision_of":integer(spec["revision_of"],0,2**63-1,"previous work ID"),
              "source_code":clean(spec["code"],9000,"program",optional=True),
              "input_data":"", "ok":None, "chart":None, "output":""}
    if kind == "funding" and (result["source_code"] or spec.get("fixture","").strip()):
        raise ValueError("Use plain text for a funding plan.")
    if kind == "storyboard":
        result["story"],result["citation_source"] = _story(spec["fixture"])
    if kind in ("program", "chart"):
        if not result["source_code"]:
            raise ValueError("A program or chart needs source code.")
        payload = observation
        try:
            if not payload:
                payload = json.loads(clean(spec["fixture"] or "{}", 4000, "example data"))
            encoded = compact(payload)
            if len(encoded.encode()) > MAX_WORK_BYTES:
                raise ValueError("Data exceeds 32 KiB.")
            result["input_data"] = encoded
            result.update(calculation(kind,result["source_code"],payload))
        except (ValueError, TypeError, RecursionError, OverflowError):
            result.update(ok=False, output="Check the input JSON, program limits and chart format.")
    return result


def save(db, now, who, spec, links, reader=""):
    if not spec:
        return None
    version, root = 1, None
    if spec["revision_of"]:
        prior = db.execute("SELECT * FROM org_work WHERE id=? AND member_id=?",
                           (spec["revision_of"],who["id"])).fetchone()
        if not prior:
            raise ValueError("Only an author can revise their work.")
        if (prior["kind"]=="funding") != (spec["kind"]=="funding"):
            raise ValueError("Keep a funding plan separate from other work.")
        version, root = prior["version"]+1, prior["root"]
        if db.execute("SELECT 1 FROM org_work WHERE root=? AND version>=?", (root,version)).fetchone():
            raise ValueError("Use the latest revision.")
    if story := spec.get("story"):
        for frame in story["frames"]:
            for person in frame["member_ids"]:
                if not db.execute("SELECT 1 FROM org_members WHERE id=? AND active=1",(person,)).fetchone():
                    raise ValueError("Use current team members in a storyboard.")
    key = db.execute("""INSERT INTO org_work(member_id,root,version,created_at,kind,title,body,
           source_code,input_data,output,ok,chart,sources,reader,story) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
           (who["id"],root,version,now,spec["kind"],spec["title"],spec["body"],spec["source_code"],
            spec["input_data"],spec["output"],spec["ok"],compact(spec["chart"]),compact(links),reader,compact(story))).lastrowid
    if not root:
        db.execute("UPDATE org_work SET root=id WHERE id=?", (key,))
    else:
        # Retain the original request and recommendation for history, but
        # neither Aster nor the owner can answer for the replacement revision.
        db.execute("""UPDATE org_events SET resolved_at=? WHERE attention=1 AND resolved_at IS NULL
                      AND work_id=? AND id IN (SELECT event_id FROM org_decision_queue
                      WHERE action IN ('escalate','direct') OR (action IS NULL AND org_events.kind='delegate'))""",
                   (now,spec["revision_of"]))
    if story:
        from . import story_render
        story_render.record(db,key,story)
    event(db,now,who["id"],"work",spec["title"],spec["body"],work_id=key,sources=links)
    return key


def attachment(db, context, choice, produced):
    """Resolve one explicit destination against the exact revisions shown to this author."""
    integer(choice,-1,2**63-1,"attachment")
    if not choice:
        return None
    if choice == -1:
        if not produced:
            raise ValueError("Save a deliverable before attaching it.")
        return produced
    if choice not in context["my_work"]["revisable_ids"] or not db.execute("""
            SELECT 1 FROM org_work w WHERE w.id=? AND w.member_id=?
            AND NOT EXISTS (SELECT 1 FROM org_work newer WHERE newer.root=w.root AND newer.version>w.version)
            AND NOT EXISTS (SELECT 1 FROM org_simulated_work s WHERE s.id=w.id)""",
            (choice,context["you"]["id"])).fetchone():
        raise ValueError("Choose one of your own current, available revisions.")
    return choice


def gallery(db, *, sector="engineering", kind="", history=None, before=None):
    """Page by work ID. An old linked revision gets one reserved slot on the first page."""
    args = []
    order = "w.id DESC"
    if kind and (kind not in KINDS or history is not None):
        raise ValueError("Choose a work type for the gallery or a revision for history.")
    if history is not None:
        args.append(integer(history, 1, 2**63-1, "work ID"))
        where = "w.root=(SELECT root FROM org_work WHERE id=?)"
        if before is None:
            order = "(w.id=?) DESC, w.id DESC"
        else:
            # The link may be much older than the first 29 ordinary results.
            where += " AND w.id<>?"
        args.append(history)
    else:
        from . import org_roster
        if sector != "all" and not org_roster.known_department(db, sector):
            raise ValueError("Choose a team.")
        # Only the outer query is paged. A newer revision above the cursor still supersedes this row.
        where = "NOT EXISTS (SELECT 1 FROM org_work v WHERE v.root=w.root AND v.version>w.version)"
        if sector != "all":
            where += " AND m.sector=?"
            args.append(sector)
        if kind:
            where += " AND w.kind=?"
            args.append(kind)
    if before is not None:
        where += " AND w.id<?"
        args.append(integer(before, 1, 2**63-1, "work cursor"))
    rows = db.execute(f"""SELECT w.*,m.name,m.sector,m.active,w.id IN (SELECT id FROM org_simulated_work) AS simulated
        FROM org_work w JOIN org_members m ON m.id=w.member_id
        WHERE {where} ORDER BY {order} LIMIT 31""", args).fetchall()
    return {"items":[{**dict(r), "active":bool(r["active"]), "simulated":bool(r["simulated"]), "chart":json.loads(r["chart"] or "null"),
                      "story":json.loads(r["story"] or "null"), "sources":json.loads(r["sources"]),
                      "ok":bool(r["ok"]) if r["ok"] is not None else None} for r in rows[:30]],
            "next_before":rows[29]["id"] if len(rows)>30 else None}
