"""Inert document metadata and transfer bounds, independent of any provider."""
import re
import unicodedata
from uuid import UUID
from .client_media import MAX_FILES, MAX_MESSAGE

CHUNK = 256 * 1024

DOCUMENT_TYPES = frozenset(("text/plain","text/markdown","text/csv","application/json",
                            "application/pdf","application/octet-stream"))


def document(filename, mime, checksum):
    if (not isinstance(filename,str) or not filename.strip() or filename in (".","..")
            or len(filename.encode("utf-8"))>240 or any(c in "/\\"
            or unicodedata.category(c) in ("Cc","Cf","Cs") for c in filename)
            or not isinstance(mime,str) or mime not in DOCUMENT_TYPES or not isinstance(checksum,str)
            or not re.fullmatch("[a-f0-9]{64}",checksum)):
        raise ValueError("Choose a safe file name, type and checksum.")
    return filename


def key(value):
    if not isinstance(value,str) or str(UUID(value))!=value:
        raise ValueError("Invalid file.")
    return value


def ids(values):
    if not isinstance(values,(tuple,list)) or not 1<=len(values)<=MAX_FILES:
        raise ValueError("Choose up to four attachments.")
    values=[key(value) for value in values]
    if len(set(values))!=len(values):
        raise ValueError("Choose distinct attachments.")
    return values


def descriptor(value):
    if (not isinstance(value,dict) or set(value)!={"slot","filename","mime","size","sha256"}
            or type(value["slot"]) is not int or not 0<=value["slot"]<MAX_FILES
            or type(value["size"]) is not int or not 0<value["size"]<=MAX_MESSAGE):
        raise ValueError("Check the current file reference.")
    document(value["filename"],value["mime"],value["sha256"])
    return value


def descriptors(values):
    if not isinstance(values,list) or len(values)>MAX_FILES:
        raise ValueError("Check the current files.")
    values=[descriptor(value) for value in values]
    if [v["slot"] for v in values]!=sorted(set(v["slot"] for v in values)):
        raise ValueError("Check the current file order.")
    if sum(v["size"] for v in values)>MAX_MESSAGE:
        raise ValueError("Check the current file size.")
    return values
