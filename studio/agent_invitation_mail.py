"""Read Studio invitation codes from an operator's dedicated inbox.

Mail is a delivery channel, not identity proof. The caller uses its configured
HTTPS origin and checks the signed workspace response and its own agent key.
Custom mailbox readers can pass original bytes through parse(). Never send
the returned private records to a model or include them in diagnostics.
"""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesHeaderParser
from email.utils import format_datetime, parsedate_to_datetime
import imaplib
import os
import quopri
import re
import ssl
from types import SimpleNamespace

from . import agent_arrival, client_invites as invites


_SUBJECTS = {subject:stage for stage,subject in invites.SUBJECTS.items()}
_TOKEN = re.compile(rb"join1_[A-Za-z0-9_-]{107}")
_LIMIT = 16384
_PER_STAGE = 128
_CONFIG = "Configure one dedicated invitation inbox and its operator credential names."
_UNAVAILABLE = "Could not read the dedicated invitation inbox."


def validate(config):
    """Validate names only. An unavailable mailbox must not block other slots."""
    if isinstance(config,dict) and config.get("provider")=="botsinbox":
        from . import agent_invitation_bots
        return agent_invitation_bots.validate(config)
    if (not isinstance(config,dict) or set(config)!={"host","address","sender","user_env","password_env"}
            or not all(isinstance(value,str) for value in config.values())):
        raise ValueError(_CONFIG)
    host = config["host"].lower()
    if (not config["host"].isascii() or len(host)>253 or host.endswith("-")
            or not invites._DOMAIN.fullmatch(host)
            or config["user_env"]==config["password_env"]
            or not all(re.fullmatch("AGENT_INVITE_[A-Z0-9_]{1,64}",config[k])
                       for k in ("user_env","password_env"))):
        raise ValueError(_CONFIG)
    return dict(config,host=host,address=invites.normalize(config["address"]),
                sender=invites.normalize(config["sender"]))


def _origin(origin):
    try:
        return agent_arrival.https(origin).studio_origin.removesuffix(":443")
    except ValueError:
        raise ValueError(_CONFIG) from None


def _content(body, *, stage, address, sender, origin, now, observed, sequence, encoding=None):
    """Check the exact Studio body, using the adapter's actual time observation."""
    if len(body)>_LIMIT or type(sequence) is not int or not 0<sequence<2**32:
        return
    # A quoted-printable soft line break can fall inside the one code.
    decoded = quopri.decodestring(body) if encoding=="quoted-printable" else body
    if len(_TOKEN.findall(decoded))!=1:
        return
    text = decoded.decode("utf-8")
    parts = text.split("\n\n")
    approved = _origin(origin)
    workspace = parts[0].removeprefix("Workspace: ")
    if workspace!=approved and workspace.removesuffix(":443")!=approved:
        return
    token = parts[-2]
    agent_arrival._destination(token)
    mark = parts[-3].removeprefix("Agent fingerprint: ") if stage=="proof" else ""
    date = parts[-1].partition(".")[0]
    expires = int(datetime.strptime(date,"Expires %Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc).timestamp())
    lifetime = invites.PROOF_TTL if stage=="proof" else invites.TTL
    if (not observed<expires<=observed+lifetime or not now<expires<=now+lifetime):
        return
    # The untrusted note is only used to reproduce the original plain text.
    # Neither its words nor the guide become part of the worker's record.
    note = next((part.removeprefix(invites.NOTE_PREFIX) for part in parts
                 if part.startswith(invites.NOTE_PREFIX)), "")
    delivery = invites.Delivery("","",stage,address,token,mark,expires,invites.orientation_note(note))
    # Messages already in flight may contain the prior invitation wording.
    # Accept those exact bytes only. Never use an emailed hint as approval.
    for starter in (None, True, False):
        if text==invites._body(workspace,delivery,starter=starter):
            break
    else:
        return
    # IMAP supplies the original bytes. BotsInbox supplies decoded plain text.
    if encoding is not None:
        if encoding!=invites._encoding(delivery,starter):
            return
        if encoding=="quoted-printable":
            canonical = invites._message(SimpleNamespace(address=sender),workspace,delivery,now,starter=starter)
            if body!=canonical.replace(b"\r\n",b"\n").split(b"\n\n",1)[1]:
                return
    return dict(stage=stage,token=token,fingerprint=mark,expires=expires,sequence=sequence)


def parse(raw, *, address, sender, origin, now, sequence):
    """Return one private code or None. Preserve local-part case and plus labels."""
    try:
        if type(raw) is not bytes or len(raw)>_LIMIT:
            return
        raw = raw.replace(b"\r\n",b"\n")
        head, separator, body = raw.partition(b"\n\n")
        if not separator or _TOKEN.search(head) or b"\r" in raw or b"\0" in raw:
            return
        message = BytesHeaderParser(policy=policy.strict).parsebytes(raw)
        headers = {}
        for key,value in message.raw_items():
            name = key.lower()
            if name.startswith("resent-") or name in ("cc","bcc","sender","reply-to","content-disposition"):
                return
            if name in ("from","to","date","subject","message-id","auto-submitted",
                        "mime-version","content-type","content-transfer-encoding","list-help"):
                if name in headers:
                    return
                headers[name] = value.strip()
        stage = _SUBJECTS[headers["subject"]]
        if "list-help" in headers and (stage!="invitation" or headers["list-help"]!=f"<{invites.GUIDE}>"):
            return
        if (headers["from"]!=invites.normalize(sender)
                or headers["to"]!=invites.normalize(address)
                or headers["auto-submitted"]!="auto-generated" or headers["mime-version"]!="1.0"
                or headers["content-type"].lower()!='text/plain; charset="utf-8"'
                or headers["content-transfer-encoding"].lower() not in ("7bit","quoted-printable")
                or not re.fullmatch(r"<[^<>\s@]+@[^<>\s@]+>",headers["message-id"])):
            return
        sent = parsedate_to_datetime(headers["date"])
        if not sent.tzinfo or headers["date"]!=format_datetime(sent) or sent.timestamp()>now+60:
            return
        return _content(body,stage=stage,encoding=headers["content-transfer-encoding"].lower(),address=address,
                        sender=sender,origin=origin,now=now,observed=sent.timestamp(),sequence=sequence)
    except Exception:
        # Parsing diagnostics can contain private headers and body text.
        return None


class _Reader(imaplib.IMAP4_SSL):
    # Bound literal reads even if the server ignores the partial fetch, and
    # disable imaplib's command history (which can contain LOGIN arguments).
    remaining = 2*_PER_STAGE*(_LIMIT+1)+512*1024

    def _log(self, *args):
        pass

    def _mesg(self, *args):
        pass

    def read(self, size):
        if size>_LIMIT+1 or size>self.remaining:
            raise OSError(_UNAVAILABLE)
        self.remaining -= size
        return super().read(size)

    def readline(self):
        line = super().readline()
        self.remaining -= len(line)
        if self.remaining<0:
            raise OSError(_UNAVAILABLE)
        return line


def _ok(reply):
    status,data = reply
    if status!="OK":
        raise OSError(_UNAVAILABLE)
    return data


def _search(client, cfg, origin, now):
    # Filter each stage on the server before bounding work. Ordinary mail,
    # previously read invitations and bursts of proofs must not bury a code.
    since = datetime.fromtimestamp(now-2*86400,timezone.utc)
    month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[since.month-1]
    start = f"{since.day:02}-{month}-{since.year}"
    selected = set()
    for subject in _SUBJECTS:
        data = _ok(client.uid("SEARCH",None,"UNDELETED","SINCE",start,"SMALLER",str(_LIMIT+1),
                              "FROM",f'"{cfg["sender"]}"',"TO",f'"{cfg["address"]}"',
                              "SUBJECT",f'"{subject}"',"BODY",f'"Workspace: {origin}"'))
        hits = {int(x) for part in data if part for x in part.split()
                if re.fullmatch(rb"[1-9][0-9]{0,9}",x) and int(x)<2**32}
        selected.update(sorted(hits,reverse=True)[:_PER_STAGE])
    return sorted(selected,reverse=True)


def _fetch(client, ids):
    data = _ok(client.uid("FETCH",",".join(map(str,ids)),f"(UID BODY.PEEK[]<0.{_LIMIT+1}>)"))
    found = {}
    for i,item in enumerate(data):
        if not isinstance(item,tuple) or len(item)!=2 or i+1>=len(data):
            continue
        head,raw = item
        tail = data[i+1]
        if not all(type(value) is bytes for value in (head,raw,tail)):
            continue
        # UID can appear on either side of the literal. Reject missing,
        # conflicting or duplicate identifiers instead of trusting ordering.
        start = re.fullmatch(rb"\d+ \((?:UID (\d{1,10}) )?BODY\[\](?:<0>)? \{(\d{1,10})\}",head,re.I)
        end = re.fullmatch(rb"(?: UID (\d{1,10}))?\)",tail,re.I)
        if not start or not end or bool(start[1])==bool(end[1]):
            continue
        uid = int(start[1] or end[1])
        if uid in ids:
            found[uid] = raw if uid not in found and int(start[2])==len(raw) else None
    return found


def _uidvalidity(client, *, optional=False):
    # UIDs are ordered only within the selected mailbox's UIDVALIDITY.
    _, values = client.response("UIDVALIDITY")
    if optional and values == [None]:
        return None
    if (not values or not all(type(v) is bytes and re.fullmatch(rb"[1-9][0-9]{0,9}", v)
                              and int(v) < 2**32 for v in values) or len(set(values)) != 1):
        raise OSError(_UNAVAILABLE)
    return int(values[0])


def _read(config, origin, now, connect):
    user,password = (os.environ[config[k]] for k in ("user_env","password_env"))
    if (not re.fullmatch(r'[^\s(){}%*"\\\]]{1,254}',user)
            or not all(x.isascii() and x.isprintable() and x.strip() for x in (user,password))
            or len(password)>1024):
        raise ValueError(_CONFIG)
    client = connect(config["host"],993,ssl_context=ssl.create_default_context(),timeout=12)
    try:
        _ok(client.login(user,password))
        _ok(client.select("INBOX",readonly=True))
        generation = _uidvalidity(client)
        ids = _search(client,config,origin,now)
        records = []
        for start in range(0,len(ids),16):
            batch = ids[start:start+16]
            messages = _fetch(client,batch)
            for uid in batch:
                record = parse(messages.get(uid),address=config["address"],sender=config["sender"],
                               origin=origin,now=now,sequence=uid)
                if record:
                    records.append(dict(record, uidvalidity=generation))
        if _uidvalidity(client, optional=True) not in (None, generation):
            raise OSError(_UNAVAILABLE)
        return records
    finally:
        try:
            client.logout()
        except Exception:
            client.shutdown()


def read(config, *, origin, now, connect=None):
    """Read both stages, newest first. IMAP records include the UID namespace.

    No mailbox flags or messages change.
    """
    config = validate(config)
    origin = _origin(origin)
    try:
        if config.get("provider")=="botsinbox":
            from . import agent_invitation_bots
            return agent_invitation_bots._read(config,origin,now)
        return _read(config,origin,now,connect or _Reader)
    except Exception:
        # Never surface diagnostics from the mail service or credentials.
        pass
    raise OSError(_UNAVAILABLE)
