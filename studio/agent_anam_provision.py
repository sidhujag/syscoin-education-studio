"""One approved avatar creation. Keys and signed source URLs stay on the paying host."""
from hashlib import sha256
from io import BytesIO
import json
import re
import time
from urllib.parse import urlsplit

from . import appearance_bytes as image, agent_arrival, agent_anam_account
from .agent_store import digest, encode

API="https://api.anam.ai/v1/"
SOURCE_LIMIT=8*1024*1024
JSON_LIMIT=512*1024


def _unique(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError()
    return result


def settings(request,*,agent=None,db=None,inspect_only=False):
    """Explicit standing local grant; never take credentials from a proposal."""
    try:
        if db is None:
            if agent is None:
                return None
            with agent.store() as store:
                return settings(request,db=store,inspect_only=inspect_only)
        account=agent_anam_account.current(db)
        if (not account or account.organization!=request.get("organization")
                or not inspect_only and agent_anam_account.active_grant(db,account)!=request.get("grant")):
            return None
        configured=agent_anam_account.creation(db,account,request["grant"])
        if not configured:
            return None
        policy,hosts=configured
        if (digest(policy)!=request["terms"] or request.get("provider")!="anam"
                or any(request.get(k)!=policy[k] for k in ("operator","organization","scope","limit","expires"))
                or request["voice_id"] not in policy["voices"] or request["avatar_model"] not in policy["models"]
                or not inspect_only and policy["expires"]<=int(time.time())):
            return None
        return account,hosts,policy["limit"]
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
    def __init__(self,key,hosts,*,before_send,factory=None):
        if factory is None:
            from openai import DefaultHttpxClient
            factory=DefaultHttpxClient
        self.factory,self.key,self.hosts=factory,key,hosts
        self.before_send=before_send

    def _json(self,method,path,**kwargs):
        # All API paths are constants plus a checked UUID, never user-supplied URLs.
        with self.factory(trust_env=False,follow_redirects=False,timeout=30) as client:
            self.before_send()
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
            self.before_send()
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
        if not _allowed(client,db,snapshot) or settings(request,db=db)!=approved:
            return False
        _install(db)
        prior=db.execute("SELECT * FROM agent_anam_creates WHERE name=? ORDER BY attempt DESC LIMIT 1",
                         (claimed["name"],)).fetchone()
        attempt=claimed["attempt"]
        if (type(attempt) is not int or not 1<=attempt<=3
                or prior and (prior["state"]!="busy" or prior["attempt"]+1!=attempt
                              or prior["terms"]!=digest([request["terms"],approved[0].pin]))
                or not prior and attempt!=1
                or db.execute("SELECT coalesce(sum(charged),0) FROM agent_anam_creates WHERE grant_id=?",
                              (request["grant"],)).fetchone()[0]>=approved[2]):
            return False
        db.execute("INSERT INTO agent_anam_creates VALUES(?,?,?,?,'unknown',1)",
                   (request["grant"],claimed["name"],attempt,digest([request["terms"],approved[0].pin])))
        return True


def _record(client,request,claimed,outcome,approved):
    with client.agent.store(write=True) as db:
        _install(db)
        prior=db.execute("SELECT * FROM agent_anam_creates WHERE name=? AND attempt=?",
                        (claimed["name"],claimed["attempt"])).fetchone()
        if prior and prior["terms"]!=digest([request["terms"],approved[0].pin]):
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
                       (request["grant"],claimed["name"],claimed["attempt"],digest([request["terms"],approved[0].pin]),outcome))


def advance(client,candidate,*,application=None,factory=None,inspect_only=False):
    """Continue this exact reviewed operation once. No model inference or new grant."""
    render=candidate.get("render")
    if not render or candidate["state"]!="accepted" or (not inspect_only and render["state"] not in ("requested","busy","unknown","pending")):
        return "idle"
    request=render["request"]
    snapshot=_snapshot(client)
    if not snapshot or request["operator"]!=agent_arrival.public_key(client.agent,create=False) or not (approved:=settings(request,agent=client.agent,inspect_only=inspect_only)):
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
        # A definitive provider no-job response is durable even when its
        # signed Studio settlement was lost. Replay only that exact receipt;
        # neither inspect the nonexistent avatar nor acquire a new attempt.
        busy=(render["state"]=="unknown" and not render["avatar"]
              and settings(request,db=db,inspect_only=inspect_only)==approved
              and db.execute("""SELECT 1 FROM agent_anam_creates WHERE grant_id=? AND name=? AND attempt=?
                  AND terms=? AND state='busy' AND charged=0""",
                  (request["grant"],render["name"],render["attempt"],
                   digest([request["terms"],approved[0].pin]))).fetchone())
        cached=db.execute("SELECT sha256,pixels FROM agent_anam_source_pixels WHERE name=?",(render["name"],)).fetchone()
        if cached and cached["sha256"]!=candidate["sha256"]:
            return "held"
    if busy:
        client._call("render-result",application,revision=candidate["revision"],attempt=render["attempt"],
                     name=render["name"],sha256=candidate["sha256"],result="busy",avatar="",pixels="")
        return "waiting"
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
    if claimed["name"]!=render["name"] or claimed["request"]!=request or settings(request,agent=client.agent,inspect_only=inspect_only)!=approved:
        return "held"
    with client.agent.store() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_anam_creates'").fetchone():
            prior=db.execute("SELECT terms FROM agent_anam_creates WHERE name=? ORDER BY attempt DESC LIMIT 1",(claimed["name"],)).fetchone()
            if prior and prior["terms"]!=digest([request["terms"],approved[0].pin]):
                return "held"
    def before_send():
        # Recheck after HTTP client setup, before each original provider
        # request. Explicit inspection retains its existing receipt policy.
        with client.agent.store() as db:
            if not _allowed(client,db,snapshot) or settings(request,db=db,inspect_only=inspect_only)!=approved:
                raise ValueError("The original local renderer approval changed.")

    provider=Provider(approved[0].key,approved[1],factory=factory,before_send=before_send)
    try:
        if step["action"]=="create":
            if raw is None:
                return "held"
            if not _reserve(client,request,claimed,snapshot,approved):
                return "held"
            from . import agent_activity
            with agent_activity.working(getattr(client.agent,"actor","")):
                outcome,avatar=provider.create(claimed["name"],request,raw)
            source=""
        elif step["action"]=="inspect":
            outcome,avatar,source=provider.inspect(claimed["name"],request,claimed["avatar"],expected)
        else:
            return "held"
    except Exception:
        # An exception after permission was reserved is uncertain. No blind
        # create retry, no provider URLs/keys/error body in any log.
        return "held"
    _record(client,request,claimed,outcome,approved)
    if outcome=="ready" and application is None:
        # A checked provider GET and exact source pixels authorize this
        # slot's own immutable media identity. Do not overwrite current
        # appearance: signed founder activation chooses which approved ID
        # the next call may use. A receipt is safe to recover without charge.
        with client.agent.store(write=True) as db:
            if _allowed(client,db,snapshot) and settings(request,db=db,inspect_only=inspect_only)==approved:
                agent_anam_account.remember(db,approved[0],dict(avatar_id=avatar,voice_id=request["voice_id"],
                    avatar_model=request["avatar_model"],appearance_digest=candidate["sha256"],
                    appearance_revision=str(candidate["revision"])))
    client._call("render-result",application,revision=candidate["revision"],attempt=claimed["attempt"],
                 name=claimed["name"],sha256=candidate["sha256"],result=outcome,avatar=avatar,pixels=source)
    return "ready" if outcome=="ready" else "held" if outcome=="blocked" else "waiting"


def own(agent,transport,*,distinguish_wait=False):
    """Reconcile only this actor's local approved capability/accepted renderer."""
    from . import agent_appearance, agent_local
    with agent.store() as db:
        if (not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_anam_account'").fetchone()
                or db.execute("SELECT paused FROM person").fetchone()[0]):
            return "idle"
        link=agent_arrival._link(db)
        if not link or link["state"]!="placed":
            return "idle"
        seat=(link["workspace"],link["reference"],link["id"],link["member"])
        epoch=db.execute("SELECT epoch FROM person").fetchone()[0]
        public=agent_anam_account.public(db)
        origin=link["origin"]
    if transport is None:
        # Ordinary explicit slots do not receive an injected peer transport.
        # Use the same original placed HTTPS association as signed mail and
        # other native operations; never select a host from appearance data.
        if not origin:
            return "idle"
        transport=agent_arrival._bound(agent_arrival.https(origin),
                                     dict(workspace=seat[0],reference=seat[1]))
    client=agent_appearance.Client(agent,transport)
    saved=client.render_capabilities()
    # The ordinary signed read itself advances the wire serial. Compare
    # the stable seat and local approval epoch, not the entire link row.
    if dict(policy=saved["policy"],inventory=sorted(saved["inventory"],key=encode))!=public:
        with agent.store() as db:
            link=agent_arrival._link(db)
            if (not link or link["state"]!="placed" or (link["workspace"],link["reference"],link["id"],link["member"])!=seat
                    or tuple(db.execute("SELECT epoch,paused FROM person").fetchone())!=(epoch,0)
                    or agent_anam_account.public(db)!=public):
                return "idle"
        client.render_capabilities(previous=saved["revision"],**public)
        return "ready"
    status=client.status()
    candidate=status.get("candidate")
    if not candidate or candidate["state"] not in ("accepted","active"):
        return "idle"
    render=candidate.get("render")
    if candidate["state"]=="accepted" and render and render["request"]["operator"]==agent_arrival.public_key(agent,create=False):
        if render["state"] in ("requested","busy","unknown","pending") and render["next_at"]<=agent_local.now():
            result=advance(client,candidate,inspect_only=render["state"] in ("unknown","pending"))
            if result=="waiting" and render["state"] in ("unknown","pending"):
                return "confirmed_wait" if distinguish_wait else "idle"
            return result
    if candidate.get("media") and not candidate.get("worker_ready"):
        from . import client_live
        expected=dict(candidate["media"],appearance_digest=candidate["sha256"],
                      appearance_revision=str(candidate["revision"]))
        with agent.store() as db:
            approved=agent_anam_account.current(db)
            known=agent_anam_account.selected(db,approved,client_live.media_id(expected))==expected
        if known:
            client.ready(candidate)
            return "ready"
        # Reopen an exact ready provider receipt, without buying another
        # avatar, only if its already-approved local identity is missing.
        if candidate["state"]=="accepted" and render and render["state"]=="ready":
            return advance(client,candidate,inspect_only=True)
    return "idle"


def coordinator(agent,transport,*,distinguish_wait=False):
    """Use the ordinary coordinator poll to advance one model-chosen authorized job."""
    from . import agent_appearance, agent_peer_work
    try:
        personal=own(agent,transport,distinguish_wait=distinguish_wait)
        if personal!="idle":
            return personal
    except (ValueError,OSError,ImportError,KeyError,TypeError):
        pass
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
        for item in client.opportunities():
            candidate=item["candidate"]
            if item["ready"] and candidate["state"]=="accepted":
                if client.activate(candidate,application=item["application"])["state"]=="active":
                    return "ready"
        return "idle"
    except (ValueError,OSError,ImportError):
        return "idle"
