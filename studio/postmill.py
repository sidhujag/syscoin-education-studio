"""Optional Postmill analytics, draft export, and explicitly authorized release delivery."""

import argparse
import hashlib
import ipaddress
import json
import math
import os
import re
import sqlite3
import sys
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import credentials

MAX_JSON = 2 * 1024 * 1024
MAX_MEDIA = 48 * 1024 * 1024
DEFAULT_LEDGER = credentials.DEFAULT_DATA / "postmill-drafts.sqlite3"
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
PROVIDERS = {
    "x": {"x", "twitter"},
    "instagram": {"instagram", "instagram-standalone"},
}
REJECTED_BEFORE_CREATE = {400, 401, 402, 403, 404, 405, 413, 415, 422, 429}


class PostmillError(Exception):
    """A display-safe failure that never includes tokens or upstream bodies."""

    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def _origin(raw, *, local_only=False):
    if not isinstance(raw, str) or len(raw) > 1024 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        raise PostmillError("Enter a valid service base URL.")
    try:
        url = urlsplit(raw)
        host = url.hostname
        port = url.port
    except ValueError:
        raise PostmillError("Enter a valid service base URL.") from None
    path = url.path.rstrip("/")
    if (
        not host or not re.fullmatch(r"[A-Za-z0-9._:-]+", host)
        or url.scheme not in {"https", "http"} or url.query or url.fragment
        or url.username is not None or url.password is not None or port == 0
        or (path and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", path))
    ):
        raise PostmillError("Enter a service base URL without credentials, query, or fragment.")
    if local_only and not _loopback(host):
        raise PostmillError("The Studio packet service must be on loopback.")
    if url.scheme == "http" and not _loopback(host):
        raise PostmillError("Postmill requires HTTPS away from loopback.")
    # urlsplit().hostname normalizes DNS case. The original netloc retains
    # case and explicit default ports, which must not split receipt identity.
    host = host.removesuffix(".")
    if not host:
        raise PostmillError("Enter a valid service base URL.")
    if ":" in host:
        host = "[" + ipaddress.IPv6Address(host).compressed + "]"
    if port is not None and port != (443 if url.scheme == "https" else 80):
        host += f":{port}"
    return urlunsplit((url.scheme, host, path, "", ""))


def configured():
    return bool(os.environ.get("POSTMILL_URL") and os.environ.get("POSTMILL_API_KEY"))


def _credentials():
    base, key = os.environ.get("POSTMILL_URL"), os.environ.get("POSTMILL_API_KEY")
    if not base or not key:
        raise PostmillError("Set POSTMILL_URL and POSTMILL_API_KEY to connect Postmill.")
    if len(key) > 2048 or not re.fullmatch(r"[!-~]+", key):
        raise PostmillError("The configured Postmill API key is invalid.")
    return _origin(base), key


def _bounded_json(data):
    if len(data) > MAX_JSON:
        raise PostmillError("The response exceeds the 2 MiB limit.")
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        raise PostmillError("The service returned invalid JSON.") from None


def _request(url, *, method="GET", key=None, data=None, media_type=None, idempotency_key=None):
    headers = {"Accept": "application/json"}
    if key is not None:
        headers["Authorization"] = key
    if data is not None and media_type is not None:
        headers["Content-Type"] = media_type
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = Request(url, data=data, headers=headers, method=method)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=12) as response:
            return _bounded_json(response.read(MAX_JSON + 1))
    except HTTPError as error:
        status = error.code
        error.close()
        if 300 <= status < 400:
            raise PostmillError("The service redirected. Set its direct API base URL.", status=status) from None
        raise PostmillError(f"The service returned HTTP {status}.", status=status) from None
    except (URLError, OSError, TimeoutError, ValueError):
        raise PostmillError("The service could not be reached securely.") from None


def _string(value, limit=160):
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable()).strip()[:limit]


def _metric_list(raw):
    if not isinstance(raw, list):
        return []
    output = []
    for item in raw[:32]:
        if not isinstance(item, dict):
            continue
        metric = _string(item.get("metric"), 80)
        total = item.get("total")
        if not metric or not _finite(total):
            continue
        value = {"metric": metric, "label": _string(item.get("label"), 90) or metric, "total": total}
        for field in ("previousTotal", "percentageChange"):
            candidate = item.get(field)
            if _finite(candidate):
                value[field] = candidate
        output.append(value)
    return output


def _finite(value):
    return type(value) in {int, float} and abs(value) <= 1e18 and math.isfinite(value)


def analytics(*, days=14, completed=False):
    """Return only a bounded aggregate from Postmill's persisted analytics."""
    if type(days) is not int or not 1 <= days <= 30:
        raise PostmillError("Choose an analytics window of 1 to 30 days.")
    base, key = _credentials()
    now = datetime.now(timezone.utc)
    end = now.date() - timedelta(days=1) if completed else now.date()
    start = end - timedelta(days=days - 1)
    params = urlencode({"from": start.isoformat(), "to": end.isoformat(), "compare": "true"})
    response = _request(base + "/public/v1/analytics/overview?" + params, key=key)
    if not isinstance(response, dict) or not isinstance(response.get("kpis"), list):
        raise PostmillError("Postmill returned an unexpected analytics response.")
    channels = []
    raw_channels = response.get("byChannel")
    if isinstance(raw_channels, list):
        for item in raw_channels[:24]:
            if not isinstance(item, dict) or not _valid_id(item.get("integrationId")):
                continue
            channels.append({
                "id": item["integrationId"],
                "name": _string(item.get("name")),
                "platform": _string(item.get("identifier"), 80),
                "kpis": _metric_list(item.get("kpis"))[:32 if completed else 12],
            })
    return {
        "provider": "postmill", "from": start.isoformat(), "to": end.isoformat(),
        "checked_at": now.isoformat(), "kpis": _metric_list(response["kpis"]), "channels": channels,
        **({"service_key": hashlib.sha256(base.encode()).hexdigest()} if completed else {}),
    }


def _valid_id(value):
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def _id(value, label):
    if not _valid_id(value):
        raise PostmillError("Invalid " + label + ".")
    return value


def _list_connections(base, key):
    result = _request(base + "/public/v1/integrations", key=key)
    if not isinstance(result, list):
        raise PostmillError("Postmill returned an unexpected integration list.")
    return [{
        "id": item["id"], "name": _string(item.get("name")),
        "platform": _string(item.get("identifier"), 80), "disabled": item.get("disabled") is True,
    } for item in result if isinstance(item, dict) and _valid_id(item.get("id"))]


def connections():
    return _list_connections(*_credentials())


def packet_from_run(run_id, studio_url):
    run_id = _id(run_id, "run ID")
    url = _origin(studio_url, local_only=True) + "/api/runs/" + quote(run_id) + "/packet"
    return _request(url)


def packet_from_file(path):
    try:
        with Path(path).open("rb") as handle:
            return _bounded_json(handle.read(MAX_JSON + 1))
    except OSError:
        raise PostmillError("Could not read the local episode packet.") from None


def _episode(packet, channel):
    if not isinstance(packet, dict) or packet.get("status") != "done":
        raise PostmillError("Export requires a completed episode packet.")
    editorial = packet.get("editorial")
    if packet.get("mode") != "openai" or not isinstance(editorial, dict) or editorial.get("decision") != "release":
        raise PostmillError("Postmill export requires a live OpenAI episode with a release decision.")
    run_id = _id(packet.get("id"), "run ID")
    result = packet.get("result")
    social = result.get("social") if isinstance(result, dict) else None
    caption = social.get(channel) if isinstance(social, dict) else None
    limit = 280 if channel == "x" else 2200
    if (
        not isinstance(caption, str) or not caption.strip() or len(caption) > limit
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", caption)
    ):
        raise PostmillError("The packet caption is missing, invalid, or too long for " + channel + ".")
    return run_id, caption.strip()


def _read_video(path):
    if Path(path).suffix.lower() != ".mp4":
        raise PostmillError("Attach a local MP4 video.")
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(MAX_MEDIA + 1)
    except OSError:
        raise PostmillError("Could not read the local MP4 file.") from None
    if len(data) < 12 or len(data) > MAX_MEDIA or data[4:8] != b"ftyp":
        raise PostmillError("Attach a valid MP4 of at most 48 MiB.")
    return data


def _upload(base, key, video, draft_key):
    boundary = uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="episode.mp4"\r\n'
        "Content-Type: video/mp4\r\n\r\n"
    ).encode("ascii")
    result = _request(
        base + "/public/v1/upload", method="POST", key=key,
        data=head + video + f"\r\n--{boundary}--\r\n".encode("ascii"),
        media_type="multipart/form-data; boundary=" + boundary,
        idempotency_key="studio-video-" + draft_key,
    )
    if not isinstance(result, dict) or not _valid_id(result.get("id")):
        raise PostmillError("Postmill did not return an uploaded file ID.")
    path = result.get("path")
    if not isinstance(path, str) or not path or len(path) > 4096 or re.search(r"[\x00-\x1f\x7f]", path):
        raise PostmillError("Postmill did not return a usable uploaded media path.")
    return {"id": result["id"], "path": path}


def ledger_for(data):
    """Use the receipt database belonging to this Studio data directory."""
    return Path(data) / DEFAULT_LEDGER.name


def _ledger(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS postmill_drafts (
        idempotency_key TEXT PRIMARY KEY, receipt TEXT
    )""")
    # Preserve the old keys and receipts. A separate identity also survives an
    # interruption between reserving a delivery and recording the response.
    db.execute("""CREATE TABLE IF NOT EXISTS postmill_destinations (
        idempotency_key TEXT PRIMARY KEY, canonical_key TEXT NOT NULL,
        run_id TEXT NOT NULL, account_id TEXT NOT NULL, channel TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS postmill_canonical ON postmill_destinations(canonical_key)")
    return db


def _delivery_key(base, run_id, account, channel):
    return hashlib.sha256(json.dumps([base, run_id, account, channel]).encode()).hexdigest()


def _legacy_bases(base):
    """Old keys hashed the original authority. Include configured spelling
    and common DNS/port forms, including for reservations without receipts."""
    url = urlsplit(base)
    host = url.hostname
    if ":" in host:
        names = {f"[{host}]", f"[{ipaddress.IPv6Address(host).exploded}]"}
    else:
        first, dot, suffix = host.partition(".")
        names = {host, host.upper(), first.upper() + dot + suffix, host + "."}
    ports = ("", ":443" if url.scheme == "https" else ":80") if url.port is None else (f":{url.port}",)
    authorities = {name + port for name in names for port in ports}
    raw = os.environ.get("POSTMILL_URL")
    if raw and _origin(raw) == base:
        authorities.add(urlsplit(raw).netloc)
    return {urlunsplit((url.scheme, authority, url.path, "", "")) for authority in authorities}


def _reserve(ledger, draft_key, *, aliases, identity):
    with closing(_ledger(ledger)) as db, db:
        # A concurrent CLI and service must decide on all aliases together.
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("""SELECT idempotency_key,receipt FROM postmill_drafts
            WHERE idempotency_key IN (SELECT value FROM json_each(?)
                UNION SELECT idempotency_key FROM postmill_destinations WHERE canonical_key=?)""",
            (json.dumps(sorted(aliases | {draft_key})),draft_key)).fetchall()
        if len(rows) > 1:
            raise PostmillError("Multiple receipts exist for the same delivery. Check Postmill before retrying.")
        if rows:
            old_key, receipt = rows[0]
            # Matching the original configured spelling positively identifies
            # even a pre-upgrade pending row. Keep it pending for this target.
            db.execute("INSERT OR IGNORE INTO postmill_destinations VALUES(?,?,?,?,?)",
                       (old_key, draft_key, *identity))
            if not receipt:
                db.commit()
                raise PostmillError("A prior draft request or release submission is pending or its outcome is unknown. Check Postmill before retrying.")
            return {**json.loads(receipt), "reused": True}
        # A legacy NULL contains no run, account or service, only a hash. Never
        # guess that a new submission is independent of an unidentified post.
        legacy = db.execute("""SELECT d.receipt FROM postmill_drafts d
            LEFT JOIN postmill_destinations s USING(idempotency_key)
            WHERE s.idempotency_key IS NULL AND CASE WHEN json_valid(d.receipt) THEN
                json_extract(d.receipt,'$.run_id')=? AND json_extract(d.receipt,'$.account_id')=?
                AND json_extract(d.receipt,'$.channel')=? ELSE 1 END LIMIT 1""", identity).fetchone()
        if legacy:
            if not legacy[0]:
                raise PostmillError("An older request has an unknown destination and outcome. Check Postmill and reconcile the old reservation before submitting.")
            raise PostmillError("A previous delivery to this account has an unverified service address. Check Postmill before retrying.")
        db.execute("INSERT INTO postmill_drafts VALUES (?, NULL)", (draft_key,))
        db.execute("INSERT INTO postmill_destinations VALUES(?,?,?,?,?)", (draft_key, draft_key, *identity))
        return None


def _release(ledger, draft_key):
    with closing(_ledger(ledger)) as db, db:
        deleted = db.execute(
            "DELETE FROM postmill_drafts WHERE idempotency_key = ? AND receipt IS NULL", (draft_key,)
        ).rowcount
        if deleted:
            db.execute("DELETE FROM postmill_destinations WHERE idempotency_key=?", (draft_key,))


def _finalize(ledger, draft_key, receipt):
    with closing(_ledger(ledger)) as db, db:
        db.execute(
            "UPDATE postmill_drafts SET receipt = ? WHERE idempotency_key = ?",
            (json.dumps(receipt), draft_key),
        )


def _response_ids(result):
    records = result if isinstance(result, list) else [result]
    seen = set()
    for record in records[:25]:
        if not isinstance(record, dict):
            continue
        for field in ("id", "postId", "group", "groupId"):
            value = record.get(field)
            if _valid_id(value):
                seen.add(value)
    return sorted(seen)


def _x_disclosure_supported(base, key, account):
    try:
        response = _request(base + "/public/v1/integration-settings/" + quote(account), key=key)
    except PostmillError as error:
        if error.status == 404:
            return False
        raise
    output = response.get("output") if isinstance(response, dict) else None
    settings = output.get("settings") if isinstance(output, dict) else None
    properties = settings.get("properties") if isinstance(settings, dict) else None
    property_schema = properties.get("made_with_ai") if isinstance(properties, dict) else None
    return isinstance(property_schema, dict) and property_schema.get("type") == "boolean"


def _still_authorized(check):
    if check is not None and (not callable(check) or check() is not True):
        raise PostmillError("The distribution grant or release decision changed. No post was submitted.")


def _send_episode(packet, *, account, channel, media, ledger, publish, before_submit=None, other_routes=()):
    if channel not in PROVIDERS:
        raise PostmillError("Choose x or instagram as the caption lane.")
    account = _id(account, "Postmill account ID")
    run_id, caption = _episode(packet, channel)
    if publish and not media:
        raise PostmillError("Release delivery requires a rendered MP4.")
    _still_authorized(before_submit)
    base, key = _credentials()
    if ledger is None:
        ledger = ledger_for(credentials.default_data())
    # Share the draft key with release submissions. Existing draft receipts never
    # lead to a second outgoing post if the owner changes the route afterward.
    identity = (run_id, account, channel)
    draft_key = _delivery_key(base, *identity)
    aliases = {_delivery_key(prior, *identity) for prior in _legacy_bases(base)}
    cached = _reserve(ledger, draft_key, aliases=aliases, identity=identity)
    if cached:
        return cached
    dispatched = False
    try:
        connections = _list_connections(base, key)
        # Check all intended integrations in the same read before any upload,
        # even if a different channel is first in the local routes file.
        for lane, target in (*other_routes, (channel, account)):
            matches = [entry for entry in connections if entry["id"] == target]
            if len(matches) != 1 or matches[0]["platform"].lower() not in PROVIDERS.get(lane, ()):
                raise PostmillError("The selected Postmill integration does not match the caption lane.")
            if lane == channel and target == account:
                connection = matches[0]
        note = ""
        publish_now = False
        if publish:
            if channel == "instagram":
                note = "Postmill's verified Instagram adapter omits Meta's generated-content disclosure. Created a draft for manual labeling."
            elif connection["disabled"]:
                note = "The X integration is disabled or disconnected. Created a draft."
            elif not _x_disclosure_supported(base, key, account):
                note = "Postmill did not advertise X's AI disclosure field. Created a draft for manual labeling."
            else:
                publish_now = True
        attachments = []
        if media:
            video = _read_video(media)
            _still_authorized(before_submit)
            attachments.append(_upload(base, key, video, draft_key))
        operation = "now" if publish_now else "draft"
        post = {
            "type": operation,
            "integration": {"id": account},
            "value": [{"content": caption, "image": attachments}],
        }
        if publish_now:
            post["settings"] = {"who_can_reply_post": "everyone", "made_with_ai": True}
        body = {
            "type": operation,
            "shortLink": False,
            "date": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "tags": [],
            "posts": [post],
        }
        # Upload can outlive an account route, owner approval or visual review.
        # Draft creation is also an external mutation and needs the same gate.
        _still_authorized(before_submit)
        dispatched = True
        response = _request(
            base + "/public/v1/posts", method="POST", key=key,
            data=json.dumps(body).encode(), media_type="application/json",
            idempotency_key=("studio-release-" if publish_now else "studio-draft-") + draft_key,
        )
    except PostmillError as error:
        if not dispatched or error.status in REJECTED_BEFORE_CREATE:
            _release(ledger, draft_key)
        raise
    except Exception:
        if not dispatched:
            _release(ledger, draft_key)
        raise
    receipt = {
        "status": "submitted" if publish_now else "draft", "run_id": run_id,
        "channel": channel, "account_id": account, "ids": _response_ids(response),
        "media_attached": bool(attachments), "reused": False,
    }
    if note:
        receipt["detail"] = note
    if not receipt["ids"]:
        raise PostmillError("Postmill returned no post ID. Check Postmill before retrying.")
    _finalize(ledger, draft_key, receipt)
    return receipt


def export_draft(packet, *, account, channel, media=None, ledger=None, before_submit=None, other_routes=()):
    """Create one draft using an explicit Postmill integration ID and caption lane."""
    return _send_episode(packet, account=account, channel=channel, media=media, ledger=ledger,
                         publish=False, before_submit=before_submit, other_routes=other_routes)


def publish_release(packet, *, account, channel, media=None, ledger=None,
                    authorized=False, before_submit=None, other_routes=()):
    """Submit a released X video after explicit grant; fall back to a draft without label support."""
    if authorized is not True or not callable(before_submit):
        raise PostmillError("Automatic release delivery requires an explicit account grant and revalidation.")
    return _send_episode(
        packet, account=account, channel=channel, media=media, ledger=ledger,
        publish=True, before_submit=before_submit, other_routes=other_routes,
    )


def main(argv=None):
    data = credentials.default_data()
    credentials.load_postmill(data)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    overview = sub.add_parser("analytics", help="Read a bounded analytics summary")
    overview.add_argument("--days", type=int, default=14)
    sub.add_parser("accounts", help="List connected Postmill integration IDs")
    draft = sub.add_parser("draft", help="Export one draft to an explicit account and caption lane")
    location = draft.add_mutually_exclusive_group(required=True)
    location.add_argument("--packet", type=Path)
    location.add_argument("--run")
    draft.add_argument("--studio-url", default="http://127.0.0.1:8765")
    draft.add_argument("--account", required=True)
    draft.add_argument("--channel", choices=sorted(PROVIDERS), required=True)
    draft.add_argument("--media", type=Path)
    draft.add_argument("--ledger", type=Path, default=ledger_for(data))
    args = parser.parse_args(argv)
    try:
        if args.action == "analytics":
            output = analytics(days=args.days)
        elif args.action == "accounts":
            output = connections()
        else:
            packet = packet_from_file(args.packet) if args.packet else packet_from_run(args.run, args.studio_url)
            output = export_draft(packet, account=args.account, channel=args.channel, media=args.media, ledger=args.ledger)
    except (OSError, sqlite3.Error):
        print("The local draft receipt database could not be used.", file=sys.stderr)
        return 1
    except PostmillError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
