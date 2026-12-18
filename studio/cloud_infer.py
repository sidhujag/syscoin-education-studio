"""A member's optional, text-only self-call. Never pass a turn packet or expose tools."""
from dataclasses import dataclass

from . import org_growth, org_store as store


EFFORTS=("", *org_growth.LEVELS)
LIMIT=1024


def schema(routes=()):
    fields=dict(system={"type":"string"},input={"type":"string"},
                effort={"type":"string","enum":list(EFFORTS)},query={"type":"string"})
    choices=""
    if routes:
        fields["route"]={"type":"string","enum":["",*(r.id for r in routes)]}
        choices=(" Leave route empty for your own model or choose an approved provider and model. "
                 "An alternate receives your supplied text and selected notes. Supported efforts are "
                 +", ".join(f"{r.id} ({', '.join(r.efforts)})" for r in routes)
                 +". If your current effort is unsupported, blank uses the lowest available effort.")
    return dict(type="function",name="infer",strict=True,
        description="Normally answer directly. A separate private thought uses three calls total, including this turn and the final reply. Provide "
                    "your own text. Only your system instructions (up to 1000 characters) and input "
                    "(up to 3000) are sent. To include relevant notes, supply a search query (up to 300). "
                    "Leave system or query empty to omit them. Empty effort uses your current level. "
                    "Returns plain text. No tools or actions."+choices,
        parameters=dict(type="object",properties=fields,required=list(fields),additionalProperties=False))


@dataclass(frozen=True)
class Inference:
    system: str
    input: str
    effort: str
    query: str
    call_id: str
    items: list
    route: str = ""

    @classmethod
    def parse(cls,call,output,unique,original,routes=()):
        from .cloud_tools import arguments
        fields=arguments(call,output,unique,"infer",limit=4300*12+1024)
        if (not isinstance(fields,dict) or set(fields)!=set(schema(routes)["parameters"]["required"])
                or fields["effort"] not in EFFORTS):
            raise ValueError()
        selected=fields.get("route","")
        if selected!="" and not any(r.id==selected and (not fields["effort"] or fields["effort"] in r.efforts)
                                    for r in routes):
            raise ValueError()
        return cls(store.clean(fields["system"],1000,optional=True),store.clean(fields["input"],3000),
                   fields["effort"],store.clean(fields["query"],300,optional=True),call["call_id"],original,
                   selected)

    def payload(self,model,effort,notes):
        if effort not in EFFORTS or not effort or (notes and not self.query):
            raise ValueError()
        data=dict(model=model,store=False,max_output_tokens=LIMIT,
                  reasoning=dict(effort=effort),input=self.input)
        if self.system:
            data["instructions"]=self.system
        if notes:
            data["input"]=[dict(role="user",content=store.compact(dict(notes=notes))),
                           dict(role="user",content=self.input)]
        return data

    def follow_up(self,context,reply):
        return [dict(role="user",content=context),*self.items,
                dict(type="function_call_output",call_id=self.call_id,output=reply)]


def adapted(adapter,sector,call,model,effort,notes,before_send):
    """Only trusted, in-process text adapters can implement an alternate provider."""
    from . import cloud_provider as api, cloud_usage, model as contract
    if before_send() is False:
        raise contract.StepError(api._STOP,unspent=True)
    try:
        text,counts=adapter.infer(sector=sector,model=model,system=call.system,input=call.input,
                                  notes=notes,effort=effort,max_output_tokens=LIMIT,timeout=90)
    except TimeoutError:
        raise contract.StepError(api.PrivateIssue.TIMEOUT.value,uncertain=True) from None
    except Exception:
        # No diagnostic, private text or credential may escape from an adapter.
        raise contract.StepError(api._NETWORK,uncertain=True) from None
    usage=contract._usage(counts)
    if usage is not None:
        details=counts.get("input_tokens_details")
        usage=cloud_usage.Usage(usage,details if isinstance(details,dict) else {},
                                cost_micros=counts.get("cost_micros"))
    if type(text) is api.PrivateIssue:
        raise contract.StepError(text.value,usage=usage,uncertain=usage is None)
    if usage is None:
        raise contract.StepError(api._USAGE,uncertain=True)
    if usage[1]>LIMIT:
        raise contract.StepError(api._LIMIT,usage=usage)
    try:
        return store.clean(text,8192),usage
    except ValueError:
        raise contract.StepError(api._REPLY,usage=usage) from None
