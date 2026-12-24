"""Opt-in appearance SDK using the existing signed application channel."""
from base64 import b64decode, b64encode

from . import agent_arrival, appearance_bytes as image


class Client:
    def __init__(self, agent, transport, *, peer=None):
        self.agent,self.transport,self.peer=agent,transport,peer

    def _call(self, action, application=None, **data):
        if application is not None:
            data["application"]=application
        if self.peer is not None:
            return self.peer._send(dict(action=action,**data),channel="appearance")
        reply=agent_arrival.call(self.agent,"appearance",dict(action=action,**data),self.transport)
        if not isinstance(reply["result"],dict):
            raise ValueError("Recheck the approved appearance.")
        return reply["result"]

    def status(self, application=None):
        return self._call("status",application)

    def candidates(self, *, after=0):
        return self._call("queue",after=after)

    def opportunities(self):
        after=0
        while True:
            page=self.candidates(after=after)
            yield from page["candidates"]
            if not page["after"]:
                return
            if type(page["after"]) is not int or page["after"]<=after:
                raise ValueError("Refresh the appearance queue.")
            after=page["after"]

    def propose(self, raw, *, rights, previous, media=None, application=None):
        """One exact prepared image, no generation or provider side effects."""
        sha=image.check(raw)
        offer=self._call("begin",application,previous=previous,sha256=sha,size=len(raw),
                         rights=rights,media=media or {})
        revision=offer["revision"]
        if offer["state"]=="upload":
            for part,start in enumerate(range(0,len(raw),image.CHUNK)):
                self._call("part",application,revision=revision,part=part,
                           bytes=b64encode(raw[start:start+image.CHUNK]).decode("ascii"))
            return self._call("finish",application,revision=revision)
        return offer

    def read(self, candidate, *, application=None):
        """Review the exact proposed PNG under the signed current identity."""
        raw=bytearray()
        for part in range((candidate["size"]+image.CHUNK-1)//image.CHUNK):
            reply=self._call("read",application,revision=candidate["revision"],part=part)
            if reply["part"]!=part:
                raise ValueError("Review the original image.")
            raw.extend(b64decode(reply["bytes"],validate=True))
        raw=bytes(raw)
        if len(raw)!=candidate["size"] or image.check(raw)!=candidate["sha256"]:
            raise ValueError("The reviewed image changed.")
        return raw

    def review(self, candidate, *, application=None, decision, note=""):
        """Only the current founder can submit this explicit reviewed decision."""
        return self._call("review",application,revision=candidate["revision"],sha256=candidate["sha256"],
                          decision=decision,note=note)

    def activate(self,candidate, *, application=None):
        return self._call("activate",application,revision=candidate["revision"])

    def ready(self,candidate):
        """The actual placed worker confirms its locally configured exact renderer, not a voice grant."""
        from . import client_live
        state=agent_arrival.call(self.agent,"status",{},self.transport)
        expected=dict(candidate["media"],appearance_digest=candidate["sha256"],
                      appearance_revision=str(candidate["revision"]))
        if state["state"]!="placed" or client_live.persona(state["member"],worker=True)!=expected:
            raise ValueError("Install the exact approved worker renderer first.")
        return self._call("ready",revision=candidate["revision"],media_id=client_live.media_id(expected))


def catalog():
    """Prepared, operator-authorized image assets, never a provider query or arbitrary URL."""
    import json
    import os
    from pathlib import Path
    from . import client_live
    if not (configured:=os.getenv("AGENT_APPEARANCE_CATALOG")):
        return []
    origin=Path(configured).resolve()
    with origin.open("rb") as source:
        encoded=source.read(65537)
        if len(encoded)>65536:
            raise ValueError("Use a bounded approved appearance catalog.")
        rows=json.loads(encoded)
    if not isinstance(rows,list) or not 1<=len(rows)<=12:
        raise ValueError("Check the approved appearance catalog.")
    items=[]
    for entry in rows:
        if not isinstance(entry,dict) or set(entry)!={"file","sha256","rights","media"}:
            raise ValueError("Check the exact approved appearance assets.")
        path=(origin.parent/entry["file"]).resolve()
        if path.parent!=origin.parent or path.suffix.lower()!=".png":
            raise ValueError("Use a prepared PNG beside the approved catalog.")
        with path.open("rb") as f:
            raw=f.read(image.LIMIT+1)
        sha=image.check(raw)
        if (sha!=entry["sha256"] or entry["rights"] not in ("synthetic","self","licensed")
                or not entry["media"] or client_live.profiles(json.dumps({"approved":entry["media"]}))!={"approved":entry["media"]}
                or set(entry["media"])&{"appearance_digest","appearance_revision"}):
            raise ValueError("Review the approved image and rendering identity.")
        items.append((dict(sha256=sha,rights=entry["rights"],media=entry["media"]),raw))
    if len({entry["sha256"] for entry,_ in items})!=len(items):
        raise ValueError("Choose distinct catalog images.")
    return items


def visual(raw,sha):
    from io import BytesIO
    from PIL import Image
    from .client_media import PublicVisual, MAX_PREVIEW
    if image.check(raw)!=sha:
        raise ValueError("The original review image changed.")
    with Image.open(BytesIO(raw)) as picture:
        for side in (448,320,224):
            picture.thumbnail((side,side))
            view=BytesIO()
            picture.save(view,format="JPEG",quality=77)
            if len(view.getvalue())<=MAX_PREVIEW:
                return PublicVisual(sha,view.getvalue())
    raise ValueError("Choose a smaller review preview.")


def offer(client, seen, *, expected=None):
    """One ordinary coordinator opportunity, never a generation or provider action."""
    from .agent_store import digest, encode
    # Existing agent proposals take precedence over a founder fallback.
    candidates=list(client.opportunities())
    candidates.sort(key=lambda item:item["candidate"] is None)
    for item in candidates:
        target=item["application"]
        candidate=item["candidate"]
        old=item["canonical"]
        if candidate and candidate["state"]=="pending":
            body=dict(application=target,name=item["name"],candidate=candidate,
                      prior=old, choices=[])
            entries=None
        elif not candidate:
            approved=item["inventory"]
            entries=[(entry,raw) for entry,raw in catalog() if dict(entry["media"],
                appearance_digest=entry["sha256"],appearance_revision="1") in approved][:4]
            if not entries:
                continue
            body=dict(application=target,name=item["name"],candidate=None,prior=None,
                      choices=[entry for entry,_ in entries])
        else:
            continue
        stamp=digest(body)
        if expected and stamp!=expected or not expected and stamp in seen:
            continue
        if entries is None:
            entries=[(candidate,client.read(candidate,application=target))]
            if old and old["sha256"]!=candidate["sha256"]:
                entries.append((old,client.read(old,application=target)))
        return stamp,encode(body),tuple(visual(raw,entry["sha256"]) for entry,raw in entries)
    return None


def apply(client,body,proposal):
    """Apply only the exact model-reviewed candidate; replay is revision-bound."""
    from .agent_store import text
    action=proposal["action"]
    note=text(proposal["text"],800,empty=True)
    if action=="defer":
        return dict(deferred=True)
    target=body["application"]
    if candidate:=body["candidate"]:
        if action not in ("accept","revise"):
            raise ValueError("Choose a reviewed decision.")
        return client.review(candidate,application=target,decision=action,note=note)
    if not action.startswith("choose-") or not action[7:].isdigit():
        raise ValueError("Choose an approved identity.")
    n=int(action[7:])
    entry=body["choices"][n]
    # Re-read, check, never send a different local file for the accepted choice.
    current=[(e,raw) for e,raw in catalog() if e==entry]
    if len(current)!=1:
        raise ValueError("The approved appearance catalog changed.")
    candidate=client.propose(current[0][1],rights=entry["rights"],media=entry["media"],
                             previous=0,application=target)
    return client.review(candidate,application=target,decision="accept",note=note)


def reconcile(client, body, proposal):
    """Inspect only, after an unusable mutation reply; never rerun inference."""
    chosen=client.status(body["application"])["candidate"]
    action=proposal["action"]
    prior=body["candidate"]
    if prior:
        if not chosen or any(chosen[key]!=prior[key] for key in ("revision","sha256","source","media")):
            return dict(appearance_superseded=True)
    else:
        entry=body["choices"][int(action[7:])]
        if chosen is None:
            return None
        if (chosen["revision"]!=1 or chosen["source"]!="founder"
                or any(chosen[k]!=entry[k] for k in ("sha256","rights","media"))):
            return dict(appearance_superseded=True)
    if action=="revise":
        if chosen["state"]=="revision" and chosen["note"]==proposal["text"]:
            return chosen
        return None if chosen["state"]=="pending" else dict(appearance_superseded=True)
    if chosen["state"] in ("accepted","active"):
        return chosen
    if chosen["state"] in ("pending","upload"):
        return None
    return dict(appearance_superseded=True)
