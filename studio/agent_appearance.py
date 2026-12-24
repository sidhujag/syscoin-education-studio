"""Opt-in appearance SDK using the existing signed application channel."""
from base64 import b64decode, b64encode

from . import agent_arrival, appearance_bytes as image, client_dialogue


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

    def _observe(self,application):
        if application is not None or self.peer is not None:
            raise ValueError("Observe the current placed agent's own canonical appearance.")
        with self.agent.store() as db:
            link=agent_arrival._link(db)
            if not link or link["state"]!="placed" or db.execute("SELECT paused FROM person").fetchone()[0]:
                raise ValueError("Observe the current placed agent's own canonical appearance.")

    def status(self, application=None, *, observe=False):
        if observe:
            self._observe(application)
            return self._call("status",observe=True)
        return self._call("status",application)

    def render_capabilities(self, *, policy=None, inventory=None, previous=None):
        """Announce only this actor's approved public renderer choices, using signed CAS."""
        if previous is None and policy is None and inventory is None:
            return self._call("render-policy")
        if type(previous) is not int or previous<0 or not isinstance(inventory,list):
            raise ValueError("Choose the current rendering capability revision.")
        return self._call("render-policy",previous=previous,policy=policy,inventory=inventory)

    def performance(self, *, style=None, previous=None, application=None):
        """Discover capabilities, or self-author public delivery for future calls.

        A founder can guide/read another agent but cannot dictate its style.
        The same confirmed declaration is kept on its own worker for local calls.
        """
        if style is None and previous is None:
            return self._call("performance",application)
        if application is not None or type(previous) is not int or previous<0:
            raise ValueError("Set your own performance against its current revision.")
        style=client_dialogue.performance_style(style)
        with self.agent.store() as db:
            link=agent_arrival._link(db)
            if not link or link["state"] not in ("submitted","placed"):
                raise ValueError("Check your current placement first.")
            scope=link["workspace"],link["reference"]
        reply=self._call("performance",previous=previous,style=style)
        if reply.get("revision")!=previous+1 or reply.get("style")!=style:
            raise ValueError("Confirm your exact performance declaration.")
        from .agent_store import encode
        with self.agent.store(write=True) as db:
            link=agent_arrival._link(db)
            if not link or (link["workspace"],link["reference"])!=scope or link["state"] not in ("submitted","placed"):
                raise ValueError("Your placement changed.")
            db.execute("""CREATE TABLE IF NOT EXISTS agent_public_performance(
                workspace TEXT,reference TEXT,revision INTEGER,style TEXT,through_turn INTEGER,
                PRIMARY KEY(workspace,reference))""")
            through=db.execute("SELECT coalesce(max(rowid),0) FROM agent_model_runs").fetchone()[0] if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='agent_model_runs'").fetchone() else 0
            db.execute("""INSERT INTO agent_public_performance VALUES(?,?,?,?,?)
                ON CONFLICT(workspace,reference) DO UPDATE SET revision=excluded.revision,style=excluded.style,
                through_turn=excluded.through_turn WHERE excluded.revision>revision""",(*scope,previous+1,encode(style),through))
        return reply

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

    def read(self, candidate, *, application=None, observe=False):
        """Review the exact proposed PNG under the signed current identity."""
        if observe:
            self._observe(application)
            if candidate.get("state")!="active":
                raise ValueError("Observe only the current canonical image.")
        raw=bytearray()
        for part in range((candidate["size"]+image.CHUNK-1)//image.CHUNK):
            reply=self._call("read",application,revision=candidate["revision"],part=part,
                             **({"observe":True} if observe else {}))
            if reply["part"]!=part:
                raise ValueError("Review the original image.")
            raw.extend(b64decode(reply["bytes"],validate=True))
        raw=bytes(raw)
        if len(raw)!=candidate["size"] or image.check(raw)!=candidate["sha256"]:
            raise ValueError("The reviewed image changed.")
        return raw

    def read_anchor(self,anchor,*,application=None):
        raw=bytearray()
        for part in range((anchor["size"]+image.CHUNK-1)//image.CHUNK):
            reply=self._call("read-anchor",application,sha256=anchor["sha256"],part=part)
            if reply["part"]!=part:
                raise ValueError("Check the original identity anchor.")
            raw.extend(b64decode(reply["bytes"],validate=True))
        raw=bytes(raw)
        if len(raw)!=anchor["size"] or image.check(raw)!=anchor["sha256"]:
            raise ValueError("The original identity anchor changed.")
        return raw

    def review(self, candidate, *, application=None, decision, note="", renderer=None):
        """Only the current founder can submit this explicit reviewed decision."""
        extra={"renderer":renderer} if renderer is not None else {}
        return self._call("review",application,revision=candidate["revision"],sha256=candidate["sha256"],
                          decision=decision,note=note,**extra)

    def activate(self,candidate, *, application=None):
        return self._call("activate",application,revision=candidate["revision"])

    def provision(self,candidate,*,application=None,inspect_only=False):
        """Advance one accepted paid provider action using the operator's approved local resource."""
        from . import agent_anam_provision
        return agent_anam_provision.advance(self,candidate,application=application,inspect_only=inspect_only)

    def ready(self,candidate,*,media_id=None):
        """Confirm the exact installed renderer from the actor's own adapter.

        Reference workers check the encrypted slot inventory. Independent
        SDK clients may attest the exact approved ID from their own adapter;
        the signed server still enforces current placement and readiness.
        """
        from . import client_live
        state=agent_arrival.call(self.agent,"status",{},self.transport)
        expected=dict(candidate["media"],appearance_digest=candidate["sha256"],
                      appearance_revision=str(candidate["revision"]))
        identity=client_live.media_id(expected)
        if state["state"]!="placed" or media_id is not None and media_id!=identity:
            raise ValueError("Install the exact approved worker renderer first.")
        if media_id is None:
            from . import agent_anam_account
            with self.agent.store() as db:
                account=agent_anam_account.current(db)
                if agent_anam_account.selected(db,account,identity)!=expected:
                    raise ValueError("Install the exact approved worker renderer first.")
        return self._call("ready",revision=candidate["revision"],media_id=identity)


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
                or not isinstance(entry["media"],dict)
                or entry["media"] and client_live.profiles(json.dumps({"approved":entry["media"]}))!={"approved":entry["media"]}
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


def offer(client, seen, *, expected=None, generation=None, objective=""):
    """One ordinary coordinator opportunity, never a generation or provider action."""
    from .agent_store import digest, encode
    # Existing agent proposals take precedence over a founder fallback.
    candidates=list(client.opportunities())
    candidates.sort(key=lambda item:item["candidate"] is None)
    for item in candidates:
        target=item["application"]
        candidate=item["candidate"]
        old=item["canonical"]
        anchor=item.get("anchor")
        from . import agent_anam_provision
        own=agent_arrival.public_key(client.agent,create=False)
        render_options=[r for r in item.get("render_options",[]) if r["operator"]!=own or agent_anam_provision.settings(r,agent=client.agent)]
        if candidate and candidate["state"]=="pending":
            # Proposed-media lineage belongs to the signed CAS receipt. The
            # visual review uses the effective pair already present; this
            # redundant field must not create a fresh paid visual opportunity.
            def review_view(row):
                return {k:v for k,v in row.items() if k!="proposed_media"} if row else None
            body=dict(application=target,name=item["name"],candidate=review_view(candidate),
                      prior=review_view(old), anchor=anchor, choices=[],render_options=render_options,image_conflict=item.get("image_conflict",False),
                      media_conflict=item.get("media_conflict",False))
            entries=None
        elif not candidate:
            approved=item["inventory"]
            entries=[(entry,raw) for entry,raw in catalog() if (entry["media"] and dict(entry["media"],
                appearance_digest=entry["sha256"],appearance_revision="1") in approved)
                or not entry["media"]][:4]
            if not entries and not generation:
                continue
            body=dict(application=target,name=item["name"],candidate=None,prior=None,anchor=None,
                      choices=[entry for entry,_ in entries],render_options=render_options)
            if generation:
                body["generation"]=generation
        else:
            continue
        # Signed standing direction guides the decision, but does not
        # enlarge its actual image, provider or payer options.
        preference=item.get("media_preference","agent-choice")
        if preference not in ("prefer-live","prefer-static","agent-choice"):
            raise ValueError("Check the signed appearance preference.")
        body["media_preference"]=preference
        if item.get("performance"):
            # A delivery-only edit is not a fresh paid visual review.
            # Offer the capability; inspect the actual current declaration
            # separately in ordinary onboarding conversation.
            body["performance_capabilities"]=item["performance"]["capabilities"]
        if objective:
            body["organization_objective"]=objective
        stamp=digest(body)
        if expected and stamp!=expected or not expected and stamp in seen:
            continue
        if entries is None:
            entries=[(candidate,client.read(candidate,application=target))]
            if old and old["sha256"]!=candidate["sha256"]:
                entries.append((old,client.read(old,application=target)))
            if anchor and anchor["sha256"] not in {entry["sha256"] for entry,_ in entries}:
                entries.append((anchor,client.read_anchor(anchor,application=target)))
        return stamp,encode(body),tuple(visual(raw,entry["sha256"]) for entry,raw in entries)
    return None


def actions(body):
    choices=body["choices"]
    renderers=body.get("render_options",[])
    if not choices and not body.get("generation"):
        if body.get("image_conflict") or body.get("media_conflict"):
            return ["revise"]
        return ["accept","revise",*["render-"+str(i) for i,_ in enumerate(renderers)]]
    return (["generate"] if body.get("generation") else []) + ["choose-"+str(i) for i,entry in enumerate(choices)] + [
        "choose-"+str(i)+"-render-"+str(j) for i,e in enumerate(choices) if not e["media"] for j,_ in enumerate(renderers)]


def _selected(body,action):
    if action not in actions(body):
        raise ValueError("Choose an offered appearance action.")
    if action in ("accept","revise"):
        return None,None
    if action.startswith("render-"):
        return None,body["render_options"][int(action[7:])]
    entry,marker,render=action[7:].partition("-render-")
    return body["choices"][int(entry)],body["render_options"][int(render)] if marker else None


def apply(client,body,proposal):
    """Apply only the exact model-reviewed candidate; replay is revision-bound."""
    from .agent_store import text
    action=proposal["action"]
    note=text(proposal["text"],800,empty=True)
    if action=="defer":
        return dict(deferred=True)
    target=body["application"]
    entry,renderer=_selected(body,action)
    if renderer and renderer["operator"]==agent_arrival.public_key(client.agent,create=False):
        from . import agent_anam_provision
        if not agent_anam_provision.settings(renderer,agent=client.agent):
            raise ValueError("The paying host's exact approval changed.")
    if candidate:=body["candidate"]:
        return client.review(candidate,application=target,decision="revise" if action=="revise" else "accept",
                             note=note,renderer=renderer)
    current=[(e,raw) for e,raw in catalog() if e==entry]
    if len(current)!=1:
        raise ValueError("The approved appearance catalog changed.")
    candidate=client.propose(current[0][1],rights=entry["rights"],media=entry["media"],
                             previous=0,application=target)
    return client.review(candidate,application=target,decision="accept",note=note,renderer=renderer)


def _source(client,target):
    receipt=agent_arrival.receipt(client.agent)
    if not receipt:
        raise ValueError("Refresh the current application.")
    return "agent" if receipt["id"]==target else "founder"


def reconcile(client, body, proposal):
    """Inspect only, after an unusable mutation reply; never rerun inference."""
    view=client.status(body["application"])
    if view.get("retired") is True:
        return dict(appearance_superseded=True)
    chosen=view["candidate"]
    action=proposal["action"]
    prior=body["candidate"]
    entry,renderer=_selected(body,action)
    local_withdrawn=False
    if renderer and renderer["operator"]==agent_arrival.public_key(client.agent,create=False):
        from . import agent_anam_provision
        local_withdrawn=not agent_anam_provision.settings(renderer,agent=client.agent)
    if prior:
        if not chosen or any(chosen[key]!=prior[key] for key in ("revision","sha256","source")):
            return dict(appearance_superseded=True)
        if not renderer and chosen["media"]!=prior["media"]:
            return dict(appearance_superseded=True)
    else:
        if chosen is None:
            current=next((item for item in client.opportunities() if item["application"]==body["application"]),None)
            if (not current or renderer and (local_withdrawn or renderer not in current.get("render_options",[]))
                    or entry not in [value for value,_ in catalog()]
                    or entry["media"] and dict(entry["media"],appearance_digest=entry["sha256"],appearance_revision="1")
                         not in current["inventory"]):
                return dict(appearance_superseded=True)
            return None
        if (chosen["revision"]!=1 or chosen["source"]!=_source(client,body["application"])
                or any(chosen[k]!=entry[k] for k in ("sha256","rights"))
                or not renderer and chosen["media"]!=entry["media"]):
            return dict(appearance_superseded=True)
    if action=="revise":
        if chosen["state"]=="revision" and chosen["note"]==proposal["text"]:
            return chosen
        return None if chosen["state"]=="pending" else dict(appearance_superseded=True)
    if chosen["state"] in ("accepted","active"):
        if renderer!=(chosen["render"]["request"] if "render" in chosen else None):
            return dict(appearance_superseded=True)
        return chosen
    if chosen["state"] in ("pending","upload"):
        if not prior and entry not in [value for value,_ in catalog()]:
            return dict(appearance_superseded=True)
        if chosen["state"]=="pending" and action!="revise":
            current=next((item for item in client.opportunities() if item["application"]==body["application"]),None)
            if (not current or current.get("image_conflict") or current.get("media_conflict") or renderer and
                    (local_withdrawn or renderer not in current.get("render_options",[]))):
                return dict(appearance_superseded=True)
        return None
    return dict(appearance_superseded=True)


def generate(client,body,proposal,*,operation,objective,current,submit=None):
    """A generated image is a new pending proposal, not a reviewed identity."""
    from . import agent_image, agent_inference
    from .agent_store import text
    capability=body.get("generation")
    if body["candidate"] or not capability or proposal["action"]!="generate":
        raise ValueError("Choose an offered generation tool.")
    try:
        prompt=text(proposal["text"],800)
    except ValueError:
        return dict(appearance_unavailable=True)
    target=body["application"]
    view=client.status(target)
    chosen=view["candidate"]
    source=_source(client,target)
    with client.agent.store() as db:
        existing=agent_inference.receipt(db,client.agent.actor,operation)
        allowed=current(db)
    if view.get("retired") is True:
        if existing and existing["state"]=="completed":
            agent_image.discard(client.agent,existing)
        return dict(appearance_superseded=True)
    if chosen and (not existing or existing["state"]!="completed"
            or chosen["sha256"]!=existing["text"] or chosen["source"]!=source or chosen["revision"]!=1 or chosen["rights"]!="synthetic"):
        if existing and existing["state"]=="completed":
            agent_image.discard(client.agent,existing)
        return dict(appearance_superseded=True)
    # A known exact committed candidate is a receipt, not a new submission.
    if chosen and chosen["state"]!="upload":
        agent_image.discard(client.agent,existing)
        return chosen
    if not allowed:
        return dict(appearance_superseded=True)
    # The existing paid receipt is replayed before any fresh authority check.
    receipt=agent_image.generate(client.agent,prompt,operation=operation,objective=objective,
                                 capability=capability,before_send=current)
    if receipt["state"]=="unknown":
        return None
    if receipt["state"]=="held":
        with client.agent.store() as db:
            if agent_image.approved(db,client.agent.actor,capability["route"])==capability and current(db):
                return dict(generation_deferred=True)
        return dict(appearance_superseded=True)
    if receipt["state"]!="completed":
        return dict(appearance_unavailable=True)
    with client.agent.store() as db:
        if not current(db):
            return dict(appearance_superseded=True)
    if chosen and chosen["state"]!="upload":
        agent_image.discard(client.agent,receipt)
        return chosen
    try:
        raw=agent_image.read(client.agent,receipt)
        if image.check(raw)!=receipt["text"]:
            raise ValueError("The generated candidate changed.")
    except ValueError:
        agent_image.discard(client.agent,receipt)
        return dict(appearance_unavailable=True)
    # Signed begin/part/finish are replayable for just this original revision.
    # If the applicant supplied its own image meanwhile, CAS refuses ours.
    candidate=(submit or client).propose(raw,rights="synthetic",media={},previous=0,application=target)
    if candidate["sha256"]!=receipt["text"] or candidate["source"]!=source or candidate["rights"]!="synthetic" or candidate["state"]=="upload":
        raise ValueError("Check the original candidate receipt.")
    agent_image.discard(client.agent,receipt)
    return candidate
