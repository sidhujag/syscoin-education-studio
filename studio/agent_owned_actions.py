"""Typed, local owner-approved operations for a personal Turn.

Adapters define a capability and verified observation, not a workflow. Paid
private assets are never publication authority. A decision lists only exact
capabilities and sources; there is no generic arbitrary network execution.
"""
from . import agent_inference as ai, agent_local, agent_outcomes


class ImageEdit:
    name="image_edit"

    @staticmethod
    def transport(agent):
        from . import agent_arrival
        with agent.store() as db:
            link=agent_arrival._link(db)
            if not link or not link["origin"] or link["state"]!="placed":
                return None
            return agent_arrival.https(link["origin"])

    def prefetch(self,agent):
        """Read only the caller's signed active public source identity, no bytes."""
        from . import agent_image
        try:
            if connection:=self.transport(agent):
                source,observed=agent_image._appearance_observation(agent,connection)
                return source,isinstance(observed.get("proposed_media"),dict)
        except (ValueError,OSError,KeyError,TypeError,ImportError):
            pass
        return None,False

    def capability(self,db,actor,route,available,*,after=(0,0)):
        from . import agent_image
        return (agent_image.offer(db,actor,route,agent_local.now(),self.name,after=after) if available else
                agent_image.approved(db,actor,route,self.name))

    def options(self,db,actor,capability,source,assets):
        return [dict(owned=self.name,capability=capability,source=ref)
                for ref in [*([source] if source else []),*assets] if self.verify(db,actor,capability,ref)]

    @staticmethod
    def verify(db,actor,capability,source):
        from . import agent_image
        if not agent_image._source_current(db,actor,source):
            return False
        # The route already shown this goal's previous private image can
        # refine it; a different payer-equal grant sees only its receipt.
        return (source["kind"]!="asset" or db.execute("""SELECT 1 FROM agent_model_runs WHERE actor=?
                AND usage_ref=? AND route=? AND state='completed'""",
                (actor,source["usage_ref"],capability["route"])).fetchone() is not None)

    @staticmethod
    def review_source(item):
        return item["source"] if item["source"]["kind"]=="appearance" else None

    def review_options(self,db,actor,capability,source,assets,selected):
        # Keep the already offered canonical source and actual prior assets.
        # The one new result is a shape only for this quote, never an asset
        # reference or permission to edit it.
        options=self.options(db,actor,capability,source,assets)
        if selected["owned"]==self.name and selected["capability"]["route"]==capability["route"]:
            options.append(dict(owned=self.name,capability=capability,
                                source=dict(kind="asset",sha256="0"*64)))
        return options

    def describe(self,item):
        return dict(name=self.name,kind="private_asset",source=item["source"]["kind"],
                    digest=item["source"]["sha256"],model=item["capability"]["model"],
                    reserve_micros=item["capability"]["reserve_micros"],
                    purpose="Edit this exact owned image; your text is the requested change. Result stays private.")

    @staticmethod
    def review_usage(item):
        cap=item["capability"]
        # Every reported token is charged at least the smallest positive
        # approved rate. The adapter rejects any estimate above its reserve.
        return cap["reserve_micros"],cap["reserve_micros"]*1000//min(
            cap["input_rate"],cap["image_input_rate"],cap["output_rate"])

    @staticmethod
    def review_observation():
        # The actual typed success has one fixed-size digest; no asset bytes
        # enter an ordinary private review. A public review may add one preview.
        return dict(ok=True,asset="0"*64,state="private"),1

    def expected(self,db,actor,receipt):
        from . import agent_image
        if receipt["state"]=="completed":
            source=agent_image.asset_source(receipt)
            agent_image._asset(db,actor,source["usage_ref"],source["sha256"])
            return dict(ok=True,asset=source["sha256"],state="private"),source
        return dict(ok=False,error="The confirmed owned image operation did not produce an asset."),None

    def execute(self,agent,item,prompt,operation,objective,*,before_send,reserve,before_dispatch=None,admission=None):
        from . import agent_image
        return agent_image.edit(agent,prompt,operation=operation,objective=objective,
            capability=item["capability"],source=item["source"],transport=self.transport(agent),
            before_send=before_send,_reservation=reserve,_before_dispatch=before_dispatch,_admission=admission)


# Host-reviewed typed adapters, not a model-selected Python/URL interface.
ADAPTERS={ImageEdit.name:ImageEdit()}
ACTIONS=tuple(ADAPTERS)


def capabilities(db,actor,config,*,available=False,selected_route=None,after=(0,0)):
    result=[]
    for route,generation in sorted(config["routes"].items()):
        if selected_route is not None and route!=selected_route:
            continue
        for action in config.get("owned_actions",[]):
            cap=ADAPTERS[action].capability(db,actor,route,available,after=after)
            if cap and cap["generation"]==generation:
                grant=db.execute("SELECT payer,calls FROM agent_model_grants WHERE actor=? AND route=?",(actor,route)).fetchone()
                if not grant or grant["payer"]!=config["payer"]:
                    continue
                if available:
                    used,_,_=ai._window(db,config["payer"],agent_local.now())
                    # One decision, one paid action, one following decision.
                    # A later change in capacity still rechecks before reserve.
                    if grant["calls"] is not None and grant["calls"]-used-after[0]<3:
                        continue
                result.append(cap)
    return result


def prefetch(agent,actions):
    sources={}
    for action in actions:
        source,public_ready=ADAPTERS[action].prefetch(agent)
        sources[action]=source
        if public_ready:
            # Explicit signed capability evidence from the same observation.
            # The exact private source descriptor stays unchanged.
            sources["public:"+action]=source
    return sources


def menu(db,actor,config,sources,assets,remaining,selected_route,*,prospective=None):
    items={}
    after=(1,prospective["capability"]["reserve_micros"]) if prospective else (0,0)
    # A model-composed private argument must not automatically cross into a
    # different provider/account, even if both grants share the payer name.
    for capability in capabilities(db,actor,config,available=True,selected_route=selected_route,after=after):
        if remaining<capability["reserve_micros"]:
            continue
        action=capability["action"]
        adapter=ADAPTERS[action]
        source=(sources or {}).get(action)
        options=(adapter.review_options(db,actor,capability,source,assets,prospective) if prospective else
                 adapter.options(db,actor,capability,source,assets))
        for item in options:
            items[f"act:{len(items)+1}"]=item
    return items


def verify(db,actor,config,item):
    adapter=ADAPTERS.get(item["owned"])
    return (adapter and item["capability"] in capabilities(db,actor,config)
            and item["capability"]["action"]==item["owned"]
            and adapter.verify(db,actor,item["capability"],item["source"]))


def describe(item):
    return ADAPTERS[item["owned"]].describe(item)


def review_sources(offer):
    sources={}
    for item in offer["methods"].values():
        if adapter:=ADAPTERS.get(item.get("owned")):
            if source:=adapter.review_source(item):
                sources[item["owned"]]=source
    return sources


def review_observation(item,step):
    value,previews=ADAPTERS[item["owned"]].review_observation()
    return dict(plan=item,observation=dict(source=f"result:{step}",tool=item["owned"],**value),
                previews=previews,usage=ADAPTERS[item["owned"]].review_usage(item))


def expected(db,actor,goal,step,item,*,no_dispatch=False):
    """Read a completed or failed original step's exact owned-action receipt."""
    receipt=ai.receipt(db,actor,step)
    if no_dispatch:
        # Known rejection before a reservation is not an ambiguous outcome.
        # Check the absence of a receipt again in the checkpoint transaction.
        if receipt:
            raise ValueError("Use the original owned operation receipt.")
        return (dict(ok=False,error="The owned action did not dispatch; check the current source and allowance."),
                dict(owned=item,no_dispatch=True),None)
    if not receipt or receipt["state"] not in ("completed","failed") or receipt["tools"]!=[item]:
        raise ValueError("The original owned operation has no confirmed receipt.")
    if not db.execute("""SELECT 1 FROM agent_model_steps WHERE actor=? AND goal=?
        AND usage_ref=? AND task='tool'""",(actor,goal,receipt["usage_ref"])).fetchone():
        raise ValueError("The owned operation has a different goal.")
    value,source=ADAPTERS[item].expected(db,actor,receipt)
    return value,dict(owned=item,usage_ref=receipt["usage_ref"]),source


def bind(db,actor,goal,ref):
    # This callback is part of the paid reservation transaction; no network
    # request is possible before the goal owns its cumulative reserve.
    root=agent_outcomes._root(db,actor,goal)
    if not root:
        raise ValueError("Use the original personal decision.")
    db.execute("INSERT INTO agent_model_steps VALUES(?,?,?,?,?)",(actor,ref,goal,"tool",root))


def execute(agent,item,prompt,operation,objective,*,before_send,reserve,before_dispatch=None,admission=None):
    return ADAPTERS[item["owned"]].execute(agent,item,prompt,operation,objective,
                                        before_send=before_send,reserve=reserve,before_dispatch=before_dispatch,
                                        admission=admission)
