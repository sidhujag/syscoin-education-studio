"""Load the versioned Syscoin reading list included in a deployment."""
import json
import re
import urllib.parse
from pathlib import Path

MAX_SOURCE_BYTES = 16_000

MIN_EVIDENCE_QUOTE = 8

MAX_CATALOG = 64

from .model import StepError

def _clean(value, max_len, label, *, min_len=1):
    if not isinstance(value, str) or not min_len <= len(value.strip()) <= max_len:
        raise StepError(f"Invalid {label} in the model result.")
    return value.strip()

def _source_fields(entry):
    return {
        "id": _clean(entry["id"], 100, "source ID"),
        "title": _clean(entry["title"], 220, "source title"),
        "url": _clean(entry["url"], 650, "source URL"),
        "status": _clean(entry["status"], 120, "source status"),
        "summary": _clean(entry["summary"], 1500, "source summary"),
    }

def _validate_source(source, sources):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", source["id"]):
        raise ValueError("Invalid source ID.")
    if source["id"] in sources:
        raise ValueError("Duplicate source ID.")
    url = urllib.parse.urlsplit(source["url"])
    if url.scheme not in ("http", "https") or not url.hostname or url.username:
        raise ValueError("Source URLs must be ordinary HTTP or HTTPS links.")
    return url

def _load_catalog(source_dir):
    directory = Path(source_dir).resolve()
    catalog_path = directory / "catalog.json"
    with catalog_path.open(encoding="utf-8") as handle:
        catalog = json.loads(handle.read(64_000))
    if not isinstance(catalog, list) or not 1 <= len(catalog) <= MAX_CATALOG:
        raise ValueError(f"Catalog requires 1–{MAX_CATALOG} entries.")
    sources = {}
    for entry in catalog:
        try:
            source = _source_fields(entry)
            _validate_source(source, sources)
            excerpt_path = (directory / entry["path"]).resolve()
            if not excerpt_path.is_relative_to(directory) or not excerpt_path.is_file():
                raise ValueError("Source excerpts must be files within the source directory.")
            # Keep the literal bounded prefix. If it cuts a UTF-8 character,
            # check only the missing bytes of that character before omitting it.
            # Unrelated bytes beyond the limit are never part of the excerpt.
            try:
                with excerpt_path.open("rb") as excerpt:
                    raw = excerpt.read(MAX_SOURCE_BYTES)
                    try:
                        source["excerpt"] = raw.decode("utf-8")
                    except UnicodeDecodeError as error:
                        if (len(raw) != MAX_SOURCE_BYTES or error.end != len(raw)
                                or error.reason != "unexpected end of data"):
                            raise
                        tail = raw[error.start:]
                        width = 2 if tail[0] < 0xe0 else 3 if tail[0] < 0xf0 else 4
                        (tail + excerpt.read(width - len(tail))).decode("utf-8")
                        source["excerpt"] = raw[:error.start].decode("utf-8")
            except UnicodeDecodeError as error:
                raise ValueError("Source excerpts must contain valid UTF-8 text.") from error
            if len(source["excerpt"].strip()) < MIN_EVIDENCE_QUOTE:
                raise ValueError("Source excerpt is too short.")
            sources[source["id"]] = source
        except (TypeError, KeyError, StepError) as error:
            raise ValueError("Invalid entry in source catalog.") from error
    from .documents import attach_pins
    attach_pins(sources)
    return sources
