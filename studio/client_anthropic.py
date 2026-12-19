"""Shared Anthropic model catalog, Messages endpoint and receipt validation."""
from . import model as limits
from .agent_models import EFFORTS


PROVIDER = "anthropic"
_HOST = "api.anthropic.com"
_PATH = "/v1/messages"
_VERSION = "2026-10-21"
_MODELS = {
    "claude-haiku-5-5": EFFORTS,
    "claude-sonnet-5-5": EFFORTS,
    "claude-opus-5-5": EFFORTS,
    "claude-sonnet-4-6": ("low", "medium", "high"),
}


def _usage(raw):
    if not limits._usage(raw):
        return None
    total=raw["input_tokens"]
    details={}
    for field,local in (("cache_read_input_tokens","cached_tokens"),("cache_creation_input_tokens","cache_write_tokens")):
        if field in raw:
            value=raw[field]
            if type(value) is not int or value<0:
                return None
            total+=value
            details[local]=value
    counts=dict(input_tokens=total,output_tokens=raw["output_tokens"],input_tokens_details=details)
    return counts if limits._usage(counts) else None


def _answer(doc,model):
    if (doc.get("type")!="message" or doc.get("role")!="assistant" or doc.get("model")!=model
            or doc.get("error") is not None or doc.get("stop_details") is not None
            or doc.get("stop_reason")!="end_turn" or not isinstance(doc.get("content"),list)):
        return None
    texts=[]
    for block in doc["content"]:
        if not isinstance(block,dict):
            return None
        if block.get("type") in ("thinking","redacted_thinking"):
            continue
        if block.get("type")!="text" or not isinstance(block.get("text"),str):
            return None
        texts.append(block["text"])
    return "".join(texts)
