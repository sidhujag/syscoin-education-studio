"""One paid image tool call, one private immutable asset; never a publishing authority."""
from base64 import b64decode, b64encode
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from time import monotonic_ns

from . import agent_inference as ai, agent_local, agent_store, client_expenses
from . import agent_model_pool as pools

_LIMIT = 4_500_000
_REPLY = _LIMIT * 4 // 3 + 65536
_MODELS = ("gpt-image-2.6-flare", "gpt-image-2.6-sunburst",
           "gpt-image-2.5-flare", "gpt-image-2.5-sunburst")
_FIELDS = {"route", "model", "quality", "size", "reserve_micros", "input_rate", "output_rate"}
_EDIT_FIELDS = _FIELDS | {"image_input_rate"}
_ACTIONS = ("image_generation","image_edit")


def _size(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{3,4}x[0-9]{3,4}", value):
        raise ValueError("Choose fixed bounded image dimensions.")
    w, h = map(int, value.split("x"))
    if (w % 16 or h % 16 or not 655360 <= w*h <= 1152*1152
            or max(w,h) > 1536 or max(w,h) > 3*min(w,h)):
        raise ValueError("Choose fixed bounded image dimensions.")
    return w,h


def _profile(route, action="image_generation"):
    """The host sets exact model, size, quality and conservative price terms."""
    from .client_provider import _unique
    try:
        if action not in _ACTIONS:
            return None
        editing=action=="image_edit"
        rows = json.loads(os.getenv("AGENT_IMAGE_EDIT" if editing else "AGENT_IMAGE_GENERATION","[]"),object_pairs_hook=_unique)
        if not isinstance(rows,list) or len(rows)>16:
            return None
        matches = [r for r in rows if r.get("route")==route]
        if len(matches)!=1:
            return None
        item = matches[0]
        prices=("input_rate","output_rate","reserve_micros","image_input_rate") if editing else ("input_rate","output_rate","reserve_micros")
        if (set(item)!=(_EDIT_FIELDS if editing else _FIELDS) or item["model"] not in _MODELS or item["quality"] not in ("low","medium","high")
                or any(ai._positive(item[k])!=item[k] for k in prices)):
            return None
        _size(item["size"])
        return item
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


def approved(db, actor, route, action="image_generation"):
    """Exact currently authorized profile, without evaluating availability."""
    if not route.startswith("openai:") or not (profile:=_profile(route,action)):
        return None
    grant=db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=? AND private=1",
                     (actor,route)).fetchone()
    if (not grant or action not in json.loads(grant["tools"])
            or pools.separate(grant["pin"]) or not ai._ready(db,grant)):
        return None
    return dict(profile,generation=grant["generation"],action=action) if action=="image_edit" else dict(profile,generation=grant["generation"])


def _space(db):
    return (not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_image_assets'").fetchone()
            or db.execute("SELECT coalesce(sum(length(bytes)),0) FROM agent_image_assets").fetchone()[0]<=15*_LIMIT)


@lru_cache(maxsize=1)
def _png_roundtrip(Image, _encoder, _decoder, _opener, _saver):
    """Cache only a successful tiny roundtrip on these exact codec handlers."""
    pixel = (17, 31, 53)
    with BytesIO() as data, Image.new("RGB", (1, 1), pixel) as sample:
        sample.save(data, format="PNG")
        data.seek(0)
        with Image.open(data, formats=("PNG",)) as result:
            result.load()
            if (result.mode, result.size, result.getpixel((0, 0))) != ("RGB", (1, 1), pixel):
                raise ValueError("Local PNG roundtrip failed.")


def _decoder():
    """Optional local PNG support must be usable before any paid request."""
    try:
        from PIL import Image, PngImagePlugin
        kind = PngImagePlugin.PngImageFile.format
        encoder, decoder = Image.core.zip_encoder, Image.core.zip_decoder
        if callable(encoder) and callable(decoder):
            # A changed native or registered handler must prove itself again.
            # A missing or replaced handler cannot reuse a cached success.
            _png_roundtrip(Image, encoder, decoder, Image.OPEN[kind], Image.SAVE[kind])
            return Image
    except Exception:
        pass
    return None


def offer(db, actor, route, now, action="image_generation"):
    """Capability discovery is read-only. No credentials, provider probes or automatic spend."""
    profile=approved(db,actor,route,action)
    if not profile or not _decoder() or not _space(db):
        return None
    grant=db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?",(actor,route)).fetchone()
    calls, used, unresolved=ai._window(db,grant["payer"],now)
    if (grant["calls"] is not None and calls>=grant["calls"] or unresolved
            or grant["budget"] is not None and used+profile["reserve_micros"]>grant["budget"]):
        return None
    return profile


def _normalize(raw, size):
    """Bound decode and strip metadata. The stored bytes are the reviewed asset."""
    Image = _decoder()
    if Image is None or type(raw) is not bytes or not 0<len(raw)<=_LIMIT:
        raise ValueError("Invalid image response.")
    with Image.open(BytesIO(raw),formats=("PNG",)) as picture:
        if (picture.size!=_size(size) or getattr(picture,"n_frames",1)!=1
                or picture.mode not in ("RGB","RGBA")):
            raise ValueError("Invalid image response.")
        picture.load()
        # RGB PNGs can also encode transparent pixels via a tRNS chunk.
        if picture.mode=="RGBA" or "transparency" in picture.info:
            # Pillow reduces 16-bit RGB/RGBA samples to 8 bits. Neither a
            # color-key comparison nor alpha extrema prove source opacity
            # after that reduction. Use the PNG IHDR sample depth instead.
            if raw[8:16]!=b"\0\0\0\rIHDR" or raw[24]!=8:
                raise ValueError("Expected verifiably opaque image.")
            rgba=picture if picture.mode=="RGBA" else picture.convert("RGBA")
            if rgba.getchannel("A").getextrema()!=(255,255):
                raise ValueError("Expected opaque image.")
        # Construct a fresh raster rather than retaining an EXIF/ICC/info dictionary.
        clean=Image.frombytes("RGB",picture.size,picture.convert("RGB").tobytes())
        encoded=BytesIO()
        clean.save(encoded,format="PNG")
        result=encoded.getvalue()
    if len(result)>_LIMIT:
        raise ValueError("Image exceeds local asset limit.")
    return result


def _provider(profile, prompt, key, source=None, *, before_send=None):
    """One fixed endpoint; no redirects, retry, external URLs or remote edit state."""
    from http.client import HTTPSConnection
    from contextlib import closing
    from .client_provider import _unique
    request=dict(model=profile["model"],prompt=prompt,n=1,size=profile["size"],
                 quality=profile["quality"],background="opaque",output_format="png",
                 moderation="auto",stream=False,complexity="low")
    path="/v1/images/generations"
    if source is not None:
        path="/v1/images/edits"
        # The API's JSON edit form accepts one inline data URL. No caller
        # supplies a URL, file ID, mask, previous_request_id or edit state.
        request.update(images=[{"image_url":"data:image/png;base64,"+b64encode(source).decode("ascii")}],
                       store=False)
    with closing(HTTPSConnection("api.openai.com",timeout=120)) as connection:
        connection.set_debuglevel(0)
        # Finish connection setup before checking the exact original local
        # authority; DNS/TLS can outlast a grant, source or pause transition.
        pools.connect(connection)
        connection.auto_open=False
        if before_send is not None and not before_send():
            raise pools.Refused("Image authority changed before dispatch.")
        connection.request("POST",path,body=agent_store.encode(request).encode(),
            headers={"Authorization":"Bearer "+key,"Content-Type":"application/json",
                     "Accept":"application/json","Accept-Encoding":"identity"})
        with connection.getresponse() as response:
            if (response.status!=200 or response.getheader("Content-Type","").split(";")[0].strip()!="application/json"
                    or response.getheader("Content-Encoding","identity").lower()!="identity"):
                raise ValueError("No confirmed image response.")
            # The entire response is bounded before JSON or base64 decoding.
            raw=response.read(_REPLY+1)
    if len(raw)>_REPLY:
        raise ValueError("Image response exceeds limit.")
    reply=json.loads(raw,object_pairs_hook=_unique)
    if (not isinstance(reply,dict) or reply.get("error") is not None
            or reply.get("model",profile["model"])!=profile["model"]
            or reply.get("size",profile["size"])!=profile["size"]
            or reply.get("output_format","png")!="png" or reply.get("background","opaque")!="opaque"):
        raise ValueError("No confirmed image response.")
    item,=reply["data"]
    if item.get("url") is not None or not isinstance(item.get("b64_json"),str):
        raise ValueError("Expected one local image.")
    raw=b64decode(item["b64_json"],validate=True)
    usage=reply["usage"]
    counts=(usage["input_tokens"],usage["output_tokens"])
    if any(type(v) is not int or not 0<=v<=client_expenses.MAX for v in counts):
        raise ValueError("Reconcile image usage.")
    if source is not None:
        detail=usage["input_tokens_details"]
        image_inputs,text_inputs=detail["image_tokens"],detail["text_tokens"]
        if (any(type(n) is not int or n<0 for n in (image_inputs,text_inputs))
                or image_inputs+text_inputs!=counts[0]):
            raise ValueError("Reconcile edit usage.")
        counts+=image_inputs,
    return raw,counts


def _assets(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_image_assets(
        usage_ref TEXT PRIMARY KEY, sha256 TEXT NOT NULL, bytes BLOB NOT NULL)""")


def _asset(db, actor, ref, handle):
    if (not isinstance(ref,str) or not re.fullmatch(r"personal:[0-9a-f]{64}",ref)
            or not isinstance(handle,str) or not re.fullmatch(r"[0-9a-f]{64}",handle)
            or not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_image_assets'").fetchone()):
        raise ValueError("The original local image is unavailable.")
    row=db.execute("""SELECT a.bytes FROM agent_image_assets a JOIN agent_model_runs r
        ON r.usage_ref=a.usage_ref AND r.text=a.sha256 WHERE a.sha256=? AND r.actor=? AND r.usage_ref=?
        AND r.kind='asset' AND r.state='completed'""",(handle,actor,ref)).fetchone()
    if not row or len(row[0])>_LIMIT or sha256(row[0]).hexdigest()!=handle:
        raise ValueError("The original local image is unavailable.")
    return row[0]


def read(agent, receipt):
    """Read an exact local asset from an actual completed image operation."""
    if (receipt.get("state")!="completed" or receipt.get("tools") not in ([a] for a in _ACTIONS)):
        raise ValueError("No confirmed image asset.")
    with agent.store() as db:
        return _asset(db,agent.actor,receipt["usage_ref"],receipt["text"])


def asset_source(receipt):
    """An opaque local image reference; actual bytes verified before editing."""
    if (receipt.get("state")!="completed" or receipt.get("tools") not in ([a] for a in _ACTIONS)):
        raise ValueError("Use a completed image asset.")
    return dict(kind="asset",usage_ref=receipt["usage_ref"],sha256=receipt["text"])


def _appearance_link(db, source=None):
    from . import agent_arrival
    row=agent_arrival._link(db)
    if not row or row["state"]!="placed":
        raise ValueError("Use the current placed agent's own appearance.")
    link=dict(workspace=row["workspace"],reference=row["reference"],application=row["id"])
    if source is not None and any(source.get(k)!=v for k,v in link.items()):
        raise ValueError("The original appearance identity changed.")
    return link


def _derivative_rights(candidate):
    # "Self" attests the proposer's ownership, not a third party's grant.
    return (candidate.get("source") in ("agent","founder")
            and (candidate.get("rights")=="synthetic" or
                 candidate.get("rights")=="self" and candidate["source"]=="agent"))


def _canonical_status(client):
    # Bound the signed source before its potentially multipart read. An
    # invalid reply cannot be confused with an authenticated empty source.
    reply=client.status(observe=True)
    if type(reply) is not dict or set(reply)!={"canonical"}:
        raise ValueError("Check the signed own canonical appearance.")
    candidate=reply["canonical"]
    if candidate is None:
        return None
    if (type(candidate) is not dict or candidate.get("state")!="active"
            or not isinstance(candidate.get("sha256"),str) or not re.fullmatch(r"[0-9a-f]{64}",candidate["sha256"])
            or type(candidate.get("revision")) is not int or not 0<candidate["revision"]<=client_expenses.MAX
            or type(candidate.get("size")) is not int or not 1<=candidate["size"]<=_LIMIT
            or candidate.get("source") not in ("agent","founder") or candidate.get("rights") not in ("synthetic","self","licensed")):
        raise ValueError("Check the signed own canonical appearance.")
    return candidate


def _canonical(client):
    candidate=_canonical_status(client)
    if not candidate or not _derivative_rights(candidate):
        raise ValueError("No current synthetic or self-owned approved appearance.")
    return candidate


def _appearance_observation(agent, transport):
    from .agent_appearance import Client
    with agent.store() as db:
        link=_appearance_link(db)
    candidate=_canonical(Client(agent,transport))
    with agent.store() as db:
        _appearance_link(db,link)
    return (dict(kind="appearance",sha256=candidate["sha256"],revision=candidate["revision"],rights=candidate["rights"],source=candidate["source"],**link),candidate)


def appearance_source(agent, transport):
    """Read only the caller's signed current active image identity."""
    return _appearance_observation(agent,transport)[0]


def _source_bytes(agent, source, transport):
    from .agent_appearance import Client
    with agent.store() as db:
        _appearance_link(db,source)
    client=Client(agent,transport)
    candidate=_canonical(client)
    if any(candidate[k]!=source[k] for k in ("sha256","revision","rights","source")):
        raise ValueError("The current own appearance changed.")
    raw=client.read(candidate,observe=True)
    with agent.store() as db:
        _appearance_link(db,source)
    if sha256(raw).hexdigest()!=source["sha256"]:
        raise ValueError("The source image changed.")
    return raw


def _source_current(db, actor, source):
    try:
        if source["kind"]=="asset":
            _asset(db,actor,source["usage_ref"],source["sha256"])
        else:
            _appearance_link(db,source)
        return True
    except (ValueError,KeyError,TypeError):
        return False


def discard(agent, receipt):
    """Explicitly release a consumed local asset, never its charge or replay identity."""
    with agent.store(write=True) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_image_assets'").fetchone():
            db.execute("""DELETE FROM agent_image_assets WHERE usage_ref=? AND sha256=? AND EXISTS
                (SELECT 1 FROM agent_model_runs WHERE actor=? AND kind='asset' AND state='completed'
                 AND usage_ref=agent_image_assets.usage_ref AND text=agent_image_assets.sha256)""",
                (receipt["usage_ref"],receipt["text"],agent.actor))


def generate(agent, prompt, *, operation, objective, capability, before_send=None):
    return _perform(agent,prompt,operation=operation,objective=objective,capability=capability,before_send=before_send)


def edit(agent, prompt, *, operation, objective, capability, source, transport=None, before_send=None, _reservation=None, _before_dispatch=None):
    """Edit one exact own local asset or current signed own canonical image."""
    # Pin caller-owned values before hashing or invoking any transport or
    # authorization callback. Those callbacks must not change the source
    # or provider profile associated with a durable receipt.
    source=json.loads(agent_store.encode(source))
    if (type(source) is not dict or not isinstance(source.get("sha256"),str)
            or not re.fullmatch(r"[0-9a-f]{64}",source["sha256"])
            or (source.get("kind")=="asset" and (set(source)!={"kind","sha256","usage_ref"}
                or not isinstance(source["usage_ref"],str) or not re.fullmatch(r"personal:[0-9a-f]{64}",source["usage_ref"])))
            or (source.get("kind")=="appearance" and (
                set(source)!={"kind","sha256","workspace","reference","application","revision","rights","source"}
                or not _derivative_rights(source)
                or type(source["application"]) is not int or type(source["revision"]) is not int
                or not all(isinstance(source[k],str) and 0<len(source[k])<=128 for k in ("workspace","reference"))))
            or source.get("kind") not in ("asset","appearance")):
        raise ValueError("Choose one exact owned image source.")
    return _perform(agent,prompt,operation=operation,objective=objective,capability=capability,
                    source=source,transport=transport,before_send=before_send,_reservation=_reservation,_before_dispatch=_before_dispatch)


def _perform(agent, prompt, *, operation, objective, capability, before_send=None, source=None, transport=None, _reservation=None, _before_dispatch=None):
    """A stable receipt in the same payer ledger as model inference.

    Hosts must explicitly grant the selected image action and configure its fixed cost
    ceiling. The local reservation is intentionally not a claim of a provider
    invoice; keep it until a confirmed price is imported.
    """
    agent_store.text(prompt,4000)
    operation,objective=ai._id(operation),ai._id(objective)
    capability=json.loads(agent_store.encode(capability))
    route=capability["route"]
    action="image_edit" if source else "image_generation"
    material=["image-edit",prompt,objective,capability,source] if source else ["image-generation",prompt,objective,capability]
    stamp=agent_store.digest(material)
    def previous(db):
        old=db.execute("SELECT * FROM agent_model_runs WHERE actor=? AND request_id=?",(agent.actor,operation)).fetchone()
        if old:
            if old["kind"]!="asset" or old["digest"]!=stamp:
                raise ValueError("Use the original image operation.")
            return ai._receipt(old)
    # A replay of the exact receipt never refetches source or reopens spend.
    with agent.store() as db:
        if old:=previous(db):
            return old
    canonical=source and source["kind"]=="appearance"
    original=None
    if canonical:
        with agent.store() as db:
            if (not callable(transport) or db.execute("SELECT paused FROM person").fetchone()[0]
                    or offer(db,agent.actor,route,agent_local.now(),action)!=capability
                    or not _source_current(db,agent.actor,source)):
                return ai._hold(route,"Check the current approved image tool and source.")
        try:
            original=_source_bytes(agent,source,transport)
        except (ValueError,OSError,KeyError,TypeError):
            return ai._hold(route,"Check the original signed own image.")
    with agent.store(write=True) as db:
        if old:=previous(db):
            return old
        def allowed(tx):
            return ((not before_send or before_send(tx))
                    and tx.execute("SELECT paused FROM person").fetchone()[0]==0
                    and offer(tx,agent.actor,route,agent_local.now(),action)==capability
                    and (not source or _source_current(tx,agent.actor,source)))
        if not allowed(db):
            return ai._hold(route,"Check the current approved image tool and payer.")
        grant=db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?",(agent.actor,route)).fetchone()
        keys,pin=ai._credentials(db,grant["key_env"],route)
        if not keys or pin!=grant["pin"] or any(k in prompt for k in keys):
            return ai._hold(route,"Check the approved image credential.")
        ref="personal:"+ai._digest([agent.actor,operation])
        if grant["key_env"].startswith("~"):
            from .agent_postgres import Postgres
            if (not isinstance(agent.path,Postgres) or pools.separate(pin)
                    or not (key:=pools.select(db,agent.actor,ref,keys))):
                return ai._hold(route,"Use the approved encrypted same-project credential pool.")
        elif len(keys)==1:
            key=keys[0]
        else:
            return ai._hold(route,"Check the approved image credential.")
        if source and not canonical:
            original=_asset(db,agent.actor,source["usage_ref"],source["sha256"])
        # Bound retained local outputs in the same encrypted personal store.
        _assets(db)
        if db.execute("SELECT coalesce(sum(length(bytes)),0) FROM agent_image_assets").fetchone()[0]>16*_LIMIT-_LIMIT:
            return ai._hold(route,"The local image asset store is full.")
        epoch=db.execute("SELECT epoch FROM person").fetchone()[0]
        start=agent_local.now()
        db.execute("""INSERT INTO agent_model_runs(actor,request_id,digest,objective,kind,payer,route,effort,
            scope,tools,delegate,factors,usage_ref,started,state,reason,reserve)
            VALUES(?,?,?,?,'asset',?,?,'','private',?,0,?, ?,?,'unknown',?,?)""",
            (agent.actor,operation,stamp,objective,grant["payer"],route,agent_store.encode([action]),capability["model"],
             ref,start,"Awaiting image receipt.",capability["reserve_micros"]))
        if _reservation:
            _reservation(db,ref)
        ai._record(db,agent.actor,operation)
    # Do not call offer() a second time here; this operation itself is now
    # unresolved and must block competing paid work. No changed authorization.
    def current(tx):
        return ((not before_send or before_send(tx))
                and tuple(tx.execute("SELECT epoch,paused FROM person").fetchone())==(epoch,0)
                and tx.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=?",(agent.actor,route)).fetchone()==grant
                and ai._ready(tx,grant)
                and _profile(route,action)=={k:capability[k] for k in (_EDIT_FIELDS if source else _FIELDS)}
                and (not source or _source_current(tx,agent.actor,source)))
    state,reason,asset,counts,estimate="unknown","No confirmed image receipt.",None,None,None
    called=monotonic_ns()
    # Owned public scopes can impose a stronger signed remote boundary, even
    # when the selected source is a local derivative. Reopen that exact
    # boundary outside the store, never while holding the local writer.
    def remote_current():
        still_current=True
        if canonical:
            try:
                still_current=appearance_source(agent,transport)==source
            except (ValueError,OSError,KeyError,TypeError):
                still_current=False
        if _before_dispatch:
            try:
                scoped=bool(_before_dispatch())
                still_current=still_current and scoped
            except (ValueError,OSError,KeyError,TypeError):
                still_current=False
        return still_current
    def before_provider():
        with agent.store() as db:
            return bool(current(db) and _decoder() is not None and db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=? AND request_id=?
                AND digest=? AND state='unknown' AND ended IS NULL""",(agent.actor,operation,stamp)).fetchone())
    def dispatch_current():
        # DNS/TLS can outlast the original canonical or public scope read.
        # Recheck only remote-bound sources here and then the local consent,
        # never repeat the paid operation or reopen a settled receipt.
        if not before_provider():
            return False
        return (not (canonical or _before_dispatch)
                or remote_current() and before_provider())
    valid=remote_current() and before_provider()
    if not valid:
        state,reason,counts="failed","Image authority changed before dispatch.",(0,0)
    else:
        try:
            from . import agent_activity
            with agent_activity.working(agent.actor):
                raw,counts=_provider(capability,prompt,key,source=original,before_send=dispatch_current)
            if (not isinstance(counts,tuple) or len(counts)!=(3 if source else 2)
                    or any(type(v) is not int or not 0<=v<=client_expenses.MAX for v in counts)):
                counts=None
                raise ValueError("Invalid image usage.")
            if source:
                inputs,outputs,image_inputs=counts
                if image_inputs>inputs:
                    counts=None
                    raise ValueError("Invalid image token breakdown.")
                estimate=((inputs-image_inputs)*capability["input_rate"]+image_inputs*capability["image_input_rate"]
                          +outputs*capability["output_rate"]+999)//1000
            else:
                estimate=ai._price(capability,*counts)
            if estimate>capability["reserve_micros"]:
                raise ValueError("Image usage exceeds the approved reservation.")
            try:
                asset=_normalize(raw,capability["size"])
            except (ValueError,OSError):
                state,reason="failed","The image response did not match the approved format."
            else:
                state,reason="completed",""
        except pools.Refused:
            # This adapter raises Refused only before POST. No paid attempt
            # was made, so release its reservation without ever retrying it.
            valid=False
            state,reason,counts="failed","Image request did not dispatch.",(0,0)
        except Exception:
            # Lack of a usable result or charge confirmation never invites an
            # implicit retry. Even a successful HTTP response can be unusable.
            asset=None
    elapsed=(monotonic_ns()-called)//1000000
    with agent.store(write=True) as db:
        if state=="completed" and not current(db):
            state,reason,asset="failed","Image authority changed before asset delivery.",None
        handle=""
        if asset is not None:
            handle=sha256(asset).hexdigest()
            _assets(db)
            if db.execute("SELECT coalesce(sum(length(bytes)),0) FROM agent_image_assets").fetchone()[0]+len(asset)>16*_LIMIT:
                state,reason,asset,handle="failed","The local image asset store is full.",None,""
            else:
                db.execute("INSERT INTO agent_image_assets VALUES(?,?,?)",(ref,handle,asset))
        inputs,outputs=counts[:2] if counts else (None,None)
        saved=db.execute("""UPDATE agent_model_runs SET ended=?,state=?,reason=?,text=?,elapsed_ms=?,inputs=?,outputs=?,
            estimate=?,reserve=max(reserve,?),cost=? WHERE actor=? AND request_id=? AND state='unknown' AND ended IS NULL""",
            (start+elapsed//1000,state,reason,handle,elapsed,inputs,outputs,
             min(estimate,client_expenses.MAX) if estimate is not None else None,
             min(estimate,client_expenses.MAX) if estimate is not None else 0,
             0 if counts==(0,0) and not valid else None,agent.actor,operation))
        if not saved.rowcount and asset is not None:
            db.execute("DELETE FROM agent_image_assets WHERE usage_ref=?",(ref,))
        return ai._record(db,agent.actor,operation)


class Tools:
    """Optional local SDK tool; external agents can use their own approved providers."""
    def __init__(self, agent):
        self.agent=agent

    def discover(self):
        with self.agent.store() as db:
            return [option for row in ai.discover(db,self.agent.actor) for action in _ACTIONS
                    if (option:=offer(db,self.agent.actor,row["route"],agent_local.now(),action))]

    def generate(self, prompt, **kwargs):
        return generate(self.agent,prompt,**kwargs)

    def edit(self, prompt, **kwargs):
        return edit(self.agent,prompt,**kwargs)

    def appearance_source(self, transport):
        return appearance_source(self.agent,transport)

    def asset_source(self, receipt):
        source=asset_source(receipt)
        # Require the actual owned asset rather than a fabricated receipt.
        read(self.agent,receipt)
        return source

    def read(self, receipt):
        return read(self.agent,receipt)

    def discard(self, receipt):
        return discard(self.agent,receipt)
