"""Strict tool-call envelope parsing for the existing voice transport."""

from dataclasses import dataclass
import json
import re

from . import client_provider, org_store as store

# A JSON-escaped Unicode scalar can occupy twelve characters. Limit each
# decoded field independently from the envelope used by all transports.
MAX_ARGUMENTS = 8192
CALL_ID = re.compile(r"[a-zA-Z0-9_-]{1,180}")


def check_continuation(items):
    """Only encrypted reasoning and completed commentary can accompany tool calls."""
    for item in items:
        if item["type"]=="reasoning":
            if (not all(type(item.get(k)) is str and item[k] for k in ("id","encrypted_content"))
                    or not isinstance(item.get("summary",[]),list)):
                raise ValueError
        elif not client_provider.commentary(item):
            raise ValueError


def decode_call(call,unique,limit=MAX_ARGUMENTS):
    if (call.get("status","completed")!="completed" or not CALL_ID.fullmatch(call["call_id"])
            or type(call["arguments"]) is not str or len(call["arguments"])>limit):
        raise ValueError
    return json.loads(call["arguments"],object_pairs_hook=unique)


def arguments(call,output,unique,name,*,limit=MAX_ARGUMENTS):
    if call.get("name")!=name or call.get("caller") not in (None,{"type":"direct"}) or call.get("namespace"):
        raise ValueError
    check_continuation(item for item in output if item is not call)
    return decode_call(call,unique,limit)


@dataclass(frozen=True)
class Search:
    query: str
    call_id: str
    items: list

    @classmethod
    def parse(cls, call, output, unique):
        args=arguments(call,output,unique,"search_studio")
        if (not isinstance(args,dict) or set(args)!={"query"} or not isinstance(args["query"],str)
                or not 1<=len(args["query"].strip())<=300):
            raise ValueError()
        return cls(args["query"].strip(),call["call_id"],output)

    def follow_up(self, context, results):
        return [{"role":"user","content":context}, *self.items,
                {"type":"function_call_output","call_id":self.call_id,"output":store.compact(results)}]
