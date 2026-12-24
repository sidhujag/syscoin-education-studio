"""One approved avatar creation. Keys and signed source URLs stay on the paying host."""
from hashlib import sha256
from io import BytesIO
import json
import os
import re
import time
from urllib.parse import urlsplit

from . import appearance_bytes as image, agent_arrival
from .agent_store import digest

API="https://api.anam.ai/v1/"
SOURCE_LIMIT=8*1024*1024
JSON_LIMIT=512*1024


def _unique(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError()
    return result


def settings(request,*,inspect_only=False):
    """Explicit standing local grant; never take credentials from a proposal."""
    try:
        key=os.environ["ANAM_API_KEY"]
        rows=json.loads(os.environ["AGENT_ANAM_CREATION"],object_pairs_hook=_unique)
        if (not re.fullmatch(r"[!-~]{16,1024}",key) or not isinstance(rows,list) or len(rows)>16):
            raise ValueError()
        allowed=[row for row in rows if row.get("policy",{}).get("id")==request["grant"]]
        if len(allowed)!=1:
            return None
        row=allowed[0]
        policy=row["policy"]
        if (set(row)!={"policy","key_sha256","source_hosts"}
                or set(policy)!={"id","operator","organization","voices","models","limit","expires","scope"}
                or row["key_sha256"]!=sha256(key.encode()).hexdigest()
                or digest(policy)!=request["terms"] or request.get("provider")!="anam"
                or any(request.get(k)!=policy[k] for k in ("operator","organization","scope","limit","expires"))
                or not isinstance(policy["voices"],list) or request["voice_id"] not in policy["voices"]
                or not isinstance(policy["models"],list) or request["avatar_model"] not in policy["models"]
                or type(policy["limit"]) is not int or not 1<=policy["limit"]<=1000
                or type(policy["expires"]) is not int or not inspect_only and policy["expires"]<=int(time.time())
                or not isinstance(row["source_hosts"],list) or not 1<=len(row["source_hosts"])<=12
                or any(not isinstance(v,str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}",v)
                       for v in row["source_hosts"])):
            return None
        return key,tuple(row["source_hosts"]),policy["limit"]
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
        return None


def _avatar(v):
    return isinstance(v,str) and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",v)


def _body(response,limit):
    if response.headers.get("content-encoding","identity").lower()!="identity":
        raise ValueError("Unexpected provider compression.")
    length=response.headers.get("content-length")
    if length and (not length.isdigit() or int(length)>limit):
        raise ValueError("Unexpected provider response.")
    raw=bytearray()
    for part in response.iter_raw(chunk_size=16384):
        raw.extend(part)
        if len(raw)>limit:
            raise ValueError("Unexpected provider response.")
    return bytes(raw)


def pixels(raw):
    """Compare actual opaque square pixels; PNG encoders may differ."""
    from PIL import Image
    with Image.open(BytesIO(raw),formats=("PNG","WEBP")) as photo:
        if (photo.size!=(image.SIDE,image.SIDE) or getattr(photo,"n_frames",1)!=1
                or photo.mode not in ("RGB","RGBA")):
            raise ValueError("Provider source image differs.")
        photo.load()
        if photo.mode=="RGBA" and photo.getchannel("A").getextrema()!=(255,255):
            raise ValueError("Provider source is not opaque.")
        return sha256(b"studio-rgb-v1\0"+photo.convert("RGB").tobytes()).hexdigest()


class Provider:
    def __init__(self,key,hosts,*,factory=None):
        if factory is None:
            from openai import DefaultHttpxClient
            factory=DefaultHttpxClient
        self.factory,self.key,self.hosts=factory,key,hosts

    def _json(self,method,path,**kwargs):
        # All API paths are constants plus a checked UUID, never user-supplied URLs.
        with self.factory(trust_env=False,follow_redirects=False,timeout=30) as client:
            with client.stream(method,API+path,headers={"Authorization":"Bearer "+self.key,
                "Accept":"application/json","Accept-Encoding":"identity"},**kwargs) as response:
                if response.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
                    raise ValueError("Unexpected provider reply.")
                status=response.status_code
                body=json.loads(_body(response,JSON_LIMIT),object_pairs_hook=_unique)
                return status,body

    def create(self,name,request,raw):
        if not image.check(raw):
            raise ValueError()
        status,body=self._json("POST","avatars",data={"displayName":name,"imageProcessing":"preserve",
                    "avatarModel":request["avatar_model"]},files={"imageFile":("appearance.png",raw,"image/png")})
        if status==429 and isinstance(body,dict) and (body.get("code")=="CREATION_BUSY"
                or isinstance(body.get("error"),dict) and body["error"].get("code")=="CREATION_BUSY"):
            # Official API explicitly says this code starts no job.
            return "busy",""
        if status!=201 or not self._identity(body,name,request):
            return "unknown",""
        return "pending",body["id"]

    @staticmethod
    def _identity(row,name,request,avatar=None):
        return (isinstance(row,dict) and _avatar(row.get("id")) and (avatar is None or row["id"]==avatar)
                and row.get("displayName")==name and row.get("createdByOrganizationId")==request["organization"])

    def lookup(self,name,request):
        # Search only the unique operation label. Exact name and organization,
        # not similarity or one result on a truncated first page.
        matches=set()
        for page in range(1,21):
            status,body=self._json("GET","avatars",params={"search":name,"page":page,"perPage":100})
            if status!=200 or body["meta"]["currentPage"]!=page or not isinstance(body["data"],list) or len(body["data"])>100:
                raise ValueError("Could not reconcile avatar creation.")
            matches.update(row["id"] for row in body["data"] if self._identity(row,name,request))
            if page>=body["meta"]["lastPage"]:
                return next(iter(matches)) if len(matches)==1 else "" if not matches else None
        raise ValueError("Could not reconcile avatar creation.")

    def _source(self,url):
        # Only authenticated Anam GET returned this URL, and only an explicit
        # operator-approved HTTPS image host may receive a read. Never send
        # the API bearer or follow redirects; signed URLs are not logged.
        if not isinstance(url,str) or len(url)>8192:
            raise ValueError("Unexpected provider source URL.")
        target=urlsplit(url)
        if (target.scheme!="https" or target.hostname not in self.hosts or target.username or target.password
                or target.port not in (None,443) or target.fragment):
            raise ValueError("Provider source host was not approved.")
        with self.factory(trust_env=False,follow_redirects=False,timeout=15) as client:
            with client.stream("GET",url,headers={"Accept":"image/png,image/webp","Accept-Encoding":"identity"}) as response:
                if response.status_code!=200 or response.headers.get("content-type","").split(";")[0].strip().lower() not in ("image/png","image/webp"):
                    raise ValueError("Unexpected provider source response.")
                return _body(response,SOURCE_LIMIT)

    def inspect(self,name,request,avatar,expected):
        if not avatar:
            avatar=self.lookup(name,request)
            if avatar is None:  # More than one exact match: never pick a different avatar.
                return "blocked","",""
            if not avatar:
                return "unknown","",""
        if not _avatar(avatar):
            raise ValueError("Unexpected avatar ID.")
        status,row=self._json("GET","avatars/"+avatar)
        if status!=200:
            return "pending",avatar,""
        if not self._identity(row,name,request,avatar):
            return "blocked",avatar,""
        # The official response has no creationStatus field. The requested
        # model must be available and the source/landscape image ready.
        if (request["avatar_model"] not in row.get("availableVersions",[])
                or not row.get("sourceImageUrl") or not row.get("landscapeImageUrl")):
            return "pending",avatar,""
        actual=pixels(self._source(row["sourceImageUrl"]))
        if actual!=expected:
            return "blocked",avatar,""
        return "ready",avatar,actual


def _snapshot(client):
    with client.agent.store() as db:
        epoch,paused=db.execute("SELECT epoch,paused FROM person").fetchone()
        link=agent_arrival._link(db)
        if paused or not link or link["state"]!="placed":
            return None
        return epoch,link["workspace"],link["reference"]


def _allowed(client,db,snapshot):
    if not snapshot:
        return False
    epoch,paused=db.execute("SELECT epoch,paused FROM person").fetchone()
    link=agent_arrival._link(db)
    if paused or not link or (epoch,link["workspace"],link["reference"])!=snapshot or link["state"]!="placed":
        return False
    if client.peer is not None:
        try:
            client.peer._guard(db)
            if client.peer.before_dispatch and not client.peer.before_dispatch(db):
                return False
        except ValueError:
            return False
    return True


def _install(db):
    # Independent payer's own durable record. Even a stale restored workspace
    # cannot authorize the same operation/attempt twice on this intact host.
    db.execute("""CREATE TABLE IF NOT EXISTS agent_anam_source_pixels(
        name TEXT PRIMARY KEY, sha256 TEXT NOT NULL, pixels TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS agent_anam_creates(
        grant_id TEXT NOT NULL, name TEXT NOT NULL, attempt INTEGER NOT NULL, terms TEXT NOT NULL,
        state TEXT NOT NULL, charged INTEGER NOT NULL, PRIMARY KEY(name,attempt))""")


def _reserve(client,request,claimed,snapshot,approved):
    with client.agent.store(write=True) as db:
        if not _allowed(client,db,snapshot) or settings(request)!=approved:
            return False
        _install(db)
        prior=db.execute("SELECT * FROM agent_anam_creates WHERE name=? ORDER BY attempt DESC LIMIT 1",
                         (claimed["name"],)).fetchone()
        attempt=claimed["attempt"]
        if (type(attempt) is not int or not 1<=attempt<=3
                or prior and (prior["state"]!="busy" or prior["attempt"]+1!=attempt
                              or prior["terms"]!=request["terms"])
                or not prior and attempt!=1
                or db.execute("SELECT coalesce(sum(charged),0) FROM agent_anam_creates WHERE grant_id=?",
                              (request["grant"],)).fetchone()[0]>=approved[2]):
            return False
        db.execute("INSERT INTO agent_anam_creates VALUES(?,?,?,?,'unknown',1)",
                   (request["grant"],claimed["name"],attempt,request["terms"]))
        return True


def _record(client,request,claimed,outcome):
    with client.agent.store(write=True) as db:
        _install(db)
        prior=db.execute("SELECT * FROM agent_anam_creates WHERE name=? AND attempt=?",
                        (claimed["name"],claimed["attempt"])).fetchone()
        if prior and prior["terms"]!=request["terms"]:
            raise ValueError("The original creation allowance changed.")
        if prior:
            old=prior["state"]
            if (outcome=="busy" and old=="unknown" or outcome in ("pending","ready","blocked") and old in ("unknown","pending")):
                db.execute("UPDATE agent_anam_creates SET state=?,charged=? WHERE name=? AND attempt=?",
                           (outcome,int(outcome!="busy"),claimed["name"],claimed["attempt"]))
        elif outcome!="busy":
            # A read-only recovery on a restored paying worker is an observed
            # charge reservation, not authority to create another avatar.
            db.execute("INSERT INTO agent_anam_creates VALUES(?,?,?,?,?,1)",
                       (request["grant"],claimed["name"],claimed["attempt"],request["terms"],outcome))


def advance(client,candidate,*,application=None,factory=None,inspect_only=False):
    """Continue this exact reviewed operation once. No model inference or new grant."""
    render=candidate.get("render")
    if not render or candidate["state"]!="accepted" or (not inspect_only and render["state"] not in ("requested","busy","unknown","pending")):
        return "idle"
    request=render["request"]
    snapshot=_snapshot(client)
    if not snapshot or request["operator"]!=agent_arrival.public_key(client.agent,create=False) or not (approved:=settings(request,inspect_only=inspect_only)):
        return "idle"
    # Recheck the signed current candidate before reading any image/provider.
    current=client.status(application)["candidate"]
    if current!=candidate:
        return "idle"
    # On an inspection, reuse the originally verified pixel digest; don't
    # retrieve hundreds of signed image chunks for every status lookup.
    with client.agent.store(write=True) as db:
        if not _allowed(client,db,snapshot):
            return "held"
        _install(db)
        cached=db.execute("SELECT sha256,pixels FROM agent_anam_source_pixels WHERE name=?",(render["name"],)).fetchone()
        if cached and cached["sha256"]!=candidate["sha256"]:
            return "held"
    raw=None
    if not cached or render["state"] in ("requested","busy") and not inspect_only:
        raw=client.read(candidate,application=application)
        if image.check(raw)!=candidate["sha256"]:
            return "held"
        expected=pixels(raw)
        with client.agent.store(write=True) as db:
            if not _allowed(client,db,snapshot):
                return "held"
            db.execute("INSERT OR IGNORE INTO agent_anam_source_pixels VALUES(?,?,?)",
                       (render["name"],candidate["sha256"],expected))
            if db.execute("SELECT sha256,pixels FROM agent_anam_source_pixels WHERE name=?",
                          (render["name"],)).fetchone()[:]!= (candidate["sha256"],expected):
                return "held"
    else:
        expected=cached["pixels"]
    step=client._call("render-inspect" if inspect_only else "render-next",application,revision=candidate["revision"])
    if step["action"]=="hold":
        return "idle"
    if inspect_only and step["action"]!="inspect":
        return "held"
    claimed=step["render"]
    if claimed["name"]!=render["name"] or claimed["request"]!=request or settings(request,inspect_only=inspect_only)!=approved:
        return "held"
    provider=Provider(approved[0],approved[1],factory=factory)
    try:
        if step["action"]=="create":
            if raw is None:
                return "held"
            if not _reserve(client,request,claimed,snapshot,approved):
                return "held"
            # Final local authority check immediately before the costly send.
            with client.agent.store() as db:
                if not _allowed(client,db,snapshot) or settings(request)!=approved:
                    return "held"
            from . import agent_activity
            with agent_activity.working(getattr(client.agent,"actor","")):
                outcome,avatar=provider.create(claimed["name"],request,raw)
            source=""
        elif step["action"]=="inspect":
            with client.agent.store() as db:
                if not _allowed(client,db,snapshot) or settings(request,inspect_only=inspect_only)!=approved:
                    return "held"
            outcome,avatar,source=provider.inspect(claimed["name"],request,claimed["avatar"],expected)
        else:
            return "held"
    except Exception:
        # An exception after permission was reserved is uncertain. No blind
        # create retry, no provider URLs/keys/error body in any log.
        return "held"
    _record(client,request,claimed,outcome)
    client._call("render-result",application,revision=candidate["revision"],attempt=claimed["attempt"],
                 name=claimed["name"],sha256=candidate["sha256"],result=outcome,avatar=avatar,pixels=source)
    return "ready" if outcome=="ready" else "held" if outcome=="blocked" else "waiting"


def coordinator(agent,transport,*,distinguish_wait=False):
    """Use the ordinary coordinator poll to advance one model-chosen authorized job."""
    from . import agent_appearance, agent_peer_work, agent_local
    with agent.store() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_placement'").fetchone():
            return "idle"
        approval=db.execute("SELECT * FROM peer_placement ORDER BY rowid DESC LIMIT 1").fetchone()
        if not approval or approval["state"] not in ("active","completed") or approval["run"] or not json.loads(approval["approval"]).get("appearances"):
            return "idle"
        epoch,paused=db.execute("SELECT epoch,paused FROM person").fetchone()
        cfg=json.loads(approval["approval"])
        if paused or agent_peer_work._link(db)!=cfg["link"]:
            return "idle"
    def allowed(db):
        return bool(agent_peer_work._link(db)==cfg["link"] and db.execute(
            """SELECT 1 FROM person,peer_placement WHERE identity=? AND epoch=? AND NOT paused
               AND operation=? AND approval=? AND state IN ('active','completed') AND run IS NULL
               AND peer_placement.rowid=(SELECT max(rowid) FROM peer_placement)""",
            (agent.identity,epoch,approval["operation"],approval["approval"])).fetchone())
    try:
        peer=agent_peer_work._worker(agent,transport,before_dispatch=allowed)
        client=agent_appearance.Client(agent,transport,peer=peer)
        standby=False
        own=agent_arrival.public_key(agent,create=False)
        for item in client.opportunities():
            candidate=item["candidate"]
            render=candidate.get("render") if candidate else None
            if item["ready"] and item["candidate"]["state"]=="accepted":
                if client.activate(candidate,application=item["application"])["state"]=="active":
                    return "ready"
            if (render and item["member"] and render["request"]["operator"]==own
                    and render["state"] in ("requested","busy","unknown","pending","ready")):
                standby=True
                if render["state"]!="ready" and render["next_at"]<=agent_local.now():
                    state=advance(client,candidate,application=item["application"])
                    if state!="idle":
                        if state=="waiting" and render["state"] in ("unknown","pending"):
                            return "confirmed_wait" if distinguish_wait else "idle"
                        return state
        return "confirmed_wait" if distinguish_wait and standby else "idle"
    except (ValueError,OSError,ImportError):
        return "idle"
