"""Reusable feed drivers. The caller owns scope, permission and receipts.

Construct a driver in trusted deployment code. Prompts cannot select a host,
directory, credential or request path.
An independent account uses only its own operator and agent_social.
"""
from contextlib import closing
from dataclasses import dataclass, field, replace
from hashlib import sha256
from hmac import compare_digest
from html import unescape
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from uuid import uuid4

from . import client_feed as support
from .client_dialogue import integer


def _compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


PERSONAL = "Personal automated account"
DESCRIPTION_MISMATCH = "media_description_mismatch"


def _media_ready(status,row,description,require_description=False):
    """True is ready, False is processing, None requires description review.

    An omitted field is compatible with older responses. Once the instance
    reports a conflicting value, only a matching ready response can clear it.
    """
    if "description" in row:
        if row["description"]!=description:
            return None
    elif require_description:
        return None
    return bool(status==200 and row.get("url"))


def _id(value):
    if not isinstance(value,str) or not re.fullmatch("[1-9][0-9]{0,39}",value):
        raise ValueError("Missing native identifier.")
    return value


def _digest(data):
    return sha256(data).hexdigest()


def file_id(digest):
    """An immutable local receipt, recoverable after a lost response."""
    return str(int(digest,16)%(10**38)+1)


@dataclass(frozen=True)
class Identity:
    provider: str
    origin: str
    uid: str
    handle: str
    revision: int

    def __post_init__(self):
        _id(self.uid)
        if not re.fullmatch("[A-Za-z0-9_]{1,30}",self.handle):
            raise ValueError("Use a project account name.")
        integer(self.revision,1,2**53-1,"connection revision")

    @property
    def account(self):
        return _digest(_compact([self.provider,self.origin,self.uid]).encode())

    @property
    def binding(self):
        return _digest(_compact([self.account,self.handle,self.revision]).encode())


def _question(identity,key,author,body,edited):
    """Confirm a currently public, addressed question. Preserve no requester or raw text."""
    text=" ".join(unescape(re.sub(r"<[^>]*>","",body)).split())
    address=re.match("@"+re.escape(identity.handle)+r"\b",text,re.I)
    if (_id(author)==identity.uid or "?" not in text or support._STOP.search(text)
            or not address or support._sensitive(text[address.end():]) or len(text)>1000):
        raise ValueError("Recheck the original discussion with the custodian.")
    return _digest(_compact([identity.account,key,author,text,edited]).encode())


def _put(path,content):
    """Publish only complete files. A stale process cannot replace another publication."""
    with NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name,path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _read(path,limit=1_000_000):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:
        raise ValueError("Missing project artifact.")
    return path.read_bytes()


@dataclass(frozen=True)
class Folder:
    """A local file-backed project feed. The deployment owns the directory."""
    directory: Path
    uid: str
    handle: str
    revision: int = 1
    identity: Identity = field(init=False)

    def __post_init__(self):
        root=Path(self.directory).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Select a project directory.")
        object.__setattr__(self,"directory",root)
        object.__setattr__(self,"identity",Identity("folder",_digest(os.fsencode(root)),self.uid,
                                                   self.handle,self.revision))

    def _account(self):
        return _compact(dict(project="Studio",operator="automated",id=self.uid,handle=self.handle)).encode()

    def session(self):
        return self

    def verify(self,guard,*,provision=False):
        path=self.directory/"account.json"
        guard()
        if provision and not path.exists():
            _put(path,self._account())
        if _read(path)!=self._account():
            raise ValueError("The local project identity changed.")

    def question(self,key,guard):
        guard()
        post=json.loads(_read(self.directory/("question-"+_id(key)+".json")))
        if post["public"] is not True or post["allow_reply"] is not True:
            raise ValueError("Reply permission missing.")
        return _question(self.identity,key,post["author"],post["text"],post.get("edited"))

    def upload(self,data,description,guard):
        key=file_id(_digest(data))
        path=self.directory/(key+".webm")
        guard()
        if not path.exists():
            _put(path,data)
        if _read(path,8*1024*1024)!=data:
            raise ValueError("The uploaded lesson changed.")
        return key,True

    def submit(self,text,parent,media,digest,guard,*,description=""):
        key=file_id(digest)
        item=dict(id=key,account=self.uid,text=text,parent=parent,media=media)
        if media and description:
            item["description"]=description
        guard()
        _put(self.directory/("post-"+key+".json"),_compact(item).encode())
        return key

    def read(self,key,guard):
        guard()
        row=json.loads(_read(self.directory/("post-"+_id(key)+".json")))
        if row["id"]!=key or row["account"]!=self.uid:
            raise ValueError("Delivery identity changed.")
        media=row["media"]
        digest=_digest(_read(self.directory/(_id(media)+".webm"),8*1024*1024)) if media else ""
        return dict(text=row["text"],parent=row["parent"],media=media,sha256=digest,
                    description=row.get("description",""),counters={})


def instance(host):
    if (not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.)+[a-z]{2,63}",host)
            or len(host)>253):
        raise ValueError("Configure an exact instance hostname.")
    return host


def _https(host,path,guard,body,headers,allowed):
    with closing(HTTPSConnection(instance(host),timeout=10)) as client:
        client.set_debuglevel(0)
        guard()
        # DNS and TLS setup may block after the first consent check. Check
        # again on the established connection, immediately before any request
        # bytes (including credentials) leave, and forbid implicit reconnect.
        client.connect()
        client.auto_open = False
        guard()
        client.request("GET" if body is None else "POST",path,headers=headers,body=body)
        with client.getresponse() as response:
            if response.status not in allowed:
                raise ValueError("Check the platform and permission before proceeding.")
            raw=response.read(1_000_001)
            if len(raw)>1_000_000:
                raise ValueError("Oversized platform response.")
            return response.status,json.loads(raw)


def _credential_guard(guard, resolve, expected):
    """Check the exact live connection again before sending its stored bearer."""
    def current():
        token=resolve()
        if not isinstance(token,str) or not token.isascii() or not compare_digest(token,expected):
            raise ValueError("Refresh the project connection.")
        # Resolving a credential can block too; check consent afterwards.
        guard()
    return current


def _bearer(token):
    if not isinstance(token,str) or not re.fullmatch("[A-Za-z0-9._~+/=-]{16,4096}",token):
        raise ValueError("Check the credential.")
    return {"Authorization":"Bearer "+token,"Accept":"application/json"}


def disclosed_bot(host,token,guard):
    """Read the bot's native identity before constructing a pinned driver."""
    _,row=_https(host,"/api/v1/accounts/verify_credentials",guard,None,_bearer(token),(200,))
    if row["bot"] is not True or row.get("suspended") or row.get("moved"):
        raise ValueError("Check bot disclosure and account status.")
    return _id(row["id"]),row["username"],row.get("source",{}).get("note","")


@dataclass(frozen=True)
class Mastodon:
    """Transport for one approved Mastodon bot. No registration or discovery."""
    host: str
    uid: str
    handle: str
    revision: int
    credential: object = field(repr=False)
    identity: Identity = field(init=False)

    def __post_init__(self):
        instance(self.host)
        if not callable(self.credential):
            raise ValueError("Configure a credential resolver.")
        object.__setattr__(self,"identity",Identity("mastodon",self.host,self.uid,self.handle,self.revision))

    def session(self):
        """Re-read the secret at every step. Never write with a different token than the one verified."""
        pin=None
        def resolve():
            nonlocal pin
            token=self.credential()
            current=_digest(token.encode())
            if pin is not None and pin!=current:
                raise ValueError("Refresh the project connection.")
            pin=current
            return token
        return replace(self,credential=resolve)

    def _call(self,path,guard,body=None,headers=None,allowed=(200,)):
        guard()
        token=self.credential()
        auth={**_bearer(token),**(headers or {})}
        return _https(self.host,path,_credential_guard(guard,self.credential,token),body,auth,allowed)

    def verify(self,guard,*,provision=False):
        """Check a project account. Personal accounts use agent_social's own disclosure check."""
        guard()
        token=self.credential()
        uid,handle,note=disclosed_bot(self.host,token,_credential_guard(guard,self.credential,token))
        if uid!=self.uid or handle!=self.handle or note.partition("\n")[0].strip()==PERSONAL:
            raise ValueError("Check the approved project bot identity.")

    def _status(self,key,guard):
        _,row=self._call("/api/v1/statuses/"+_id(key),guard)
        if row["id"]!=key or row["visibility"]!="public" or row.get("reblog"):
            raise ValueError("Expected a public status.")
        return row

    def question(self,key,guard):
        row=self._status(key,guard)
        if ([m["id"] for m in row["mentions"]]!=[self.uid] or row["account"].get("bot") is not False
                or row.get("sensitive") or row.get("spoiler_text") or row.get("media_attachments")):
            raise ValueError("No addressed public request from a person.")
        return _question(self.identity,key,row["account"]["id"],row["content"],row.get("edited_at"))

    def upload(self,data,description,guard):
        boundary="Studio"+uuid4().hex
        prefix=(f'--{boundary}\r\nContent-Disposition: form-data; name="description"\r\n\r\n'
                f'{description}\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                'filename="lesson.webm"\r\nContent-Type: video/webm\r\n\r\n')
        body=prefix.encode()+data+f"\r\n--{boundary}--\r\n".encode()
        status,row=self._call("/api/v2/media",guard,body,{"Content-Type":"multipart/form-data; boundary="+boundary},
                              allowed=(200,202))
        # Preserve the ID even on a mismatch. The caller must never re-upload.
        return _id(row["id"]),_media_ready(status,row,description)

    def ready(self,key,guard,*,description,require_description=False):
        status,row=self._call("/api/v1/media/"+_id(key),guard,allowed=(200,206))
        if row["id"]!=key:
            raise ValueError("Unexpected media receipt.")
        return _media_ready(status,row,description,require_description)

    def submit(self,text,parent,media,digest,guard):
        fields={"status":text,"visibility":"public"}
        if parent:
            fields["in_reply_to_id"]=_id(parent)
        if media:
            fields["media_ids[]"]=_id(media)
        _,row=self._call("/api/v1/statuses",guard,urlencode(fields).encode(),
                         {"Content-Type":"application/x-www-form-urlencoded","Idempotency-Key":digest})
        if row["account"]["id"]!=self.uid:
            raise ValueError("Unexpected author.")
        return _id(row["id"])

    def read(self,key,guard):
        row=self._status(key,guard)
        media=row["media_attachments"]
        if row["account"]["id"]!=self.uid or len(media)>1:
            raise ValueError("Recheck the published account and attachments.")
        _,source=self._call("/api/v1/statuses/"+key+"/source",guard)
        if source["id"]!=key or source.get("spoiler_text"):
            raise ValueError("Unconfirmed published copy.")
        counts={k:row[k] for k in ("replies_count","favourites_count","reblogs_count")
                if type(row.get(k)) is int and row[k]>=0}
        attachment=_id(media[0]["id"]) if media else ""
        result=dict(text=source["text"],parent=row["in_reply_to_id"] or "",media=attachment,counters=counts,
                    created=support._epoch(row.get("created_at")),edited=row.get("edited_at"))
        if media and "description" in media[0]:
            result["description"]=media[0]["description"]
        return result
