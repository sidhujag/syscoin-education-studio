"""Strict, actor- and ticket-scoped TURN-only media negotiation.

The TURN credential is transport authority only. Never accept a destination
from a caller other than an approved literal public relay address and range.
"""
from dataclasses import dataclass
from ipaddress import IPv4Address
import json
import re
import time

_ERROR = "Check the approved private-call media relay."


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


@dataclass(frozen=True)
class Relay:
    urls: str | tuple[str,...]
    ip: str
    first: int
    last: int

    @classmethod
    def read(cls, data):
        _require(isinstance(data,dict) and set(data)=={"urls","ip","first","last"})
        ip=data["ip"]
        _require(isinstance(ip,str) and str(IPv4Address(ip))==ip and IPv4Address(ip).is_global and not IPv4Address(ip).is_multicast and not IPv4Address(ip).is_reserved)
        urls=data["urls"]
        approved=[f"turn:{ip}:3478?transport={protocol}" for protocol in ("udp","tcp")]
        # A browser may offer both control transports to the same approved
        # relay; no other endpoint, duplicates or alternate ordering.
        if isinstance(urls,list):
            _require(urls==approved)
            urls=tuple(urls)
        else:
            _require(isinstance(urls,str) and urls in approved)
        first,last=data["first"],data["last"]
        _require(type(first) is type(last) is int and 1024<=first<=last<=65535 and last-first<=255)
        return cls(urls,ip,first,last)

    def public(self):
        return dict(urls=list(self.urls) if isinstance(self.urls,tuple) else self.urls,
                    ip=self.ip,first=self.first,last=self.last)

    def address(self,ip,port):
        return ip==self.ip and type(port) is int and self.first<=port<=self.last



def credentials(data):
    _require(all(isinstance(data.get(k),str) and re.fullmatch(r"[!-~]{1,256}",data[k])
                 for k in ("username","credential")))
    return dict(urls=data["urls"],username=data["username"],credential=data["credential"])


def grant_current(grant, *, now=None):
    now=int(time.time()) if now is None else now
    _require(type(grant.get("expires")) is int and now<grant["expires"]<=now+300)


def worker_config(raw, *, grant=None, ticket=None, now=None):
    value=json.loads(raw or "{}")
    fields={"urls","ip","first","last"}
    _require(isinstance(value,dict) and set(value)==fields)
    relay=Relay.read(value)
    # Only the signed per-call grant authorizes credentials. A malformed or
    # expired grant cannot alter the local relay pin or use a static fallback.
    _require(isinstance(grant,dict) and set(grant)=={"ticket","relay","ice","expires"}
             and isinstance(ticket,str) and grant["ticket"]==ticket)
    grant_current(grant,now=now)
    remote=Relay.read(grant["relay"])
    allowed=(remote.urls,) if isinstance(remote.urls,str) else remote.urls
    _require(isinstance(relay.urls,str) and relay.urls in allowed and
             (relay.ip,relay.first,relay.last)==(remote.ip,remote.first,remote.last))
    raw_ice=grant["ice"]
    _require(isinstance(raw_ice,dict) and set(raw_ice)=={"urls","username","credential"}
             and raw_ice["urls"]==remote.public()["urls"])
    ice=credentials(raw_ice)
    _require(re.fullmatch(str(grant["expires"])+r":studio:[a-f0-9]{32}",ice["username"])
             and re.fullmatch(r"[A-Za-z0-9+/]{27}=",ice["credential"]))
    return relay,dict(ice,urls=relay.urls)


def candidate(line,relay):
    """Return a normalized bare relay candidate and exact selected endpoint."""
    fields=line.split()
    _require(len(fields)>=8 and re.fullmatch(r"a=candidate:[A-Za-z0-9+/._-]{1,64}",fields[0]))
    _require(fields[1]=="1" and fields[2].lower()=="udp" and fields[6]=="typ" and fields[7]=="relay"
             and re.fullmatch(r"[0-9]{1,10}",fields[3]) and 0<int(fields[3])<2**32
             and re.fullmatch(r"[0-9]{1,5}",fields[5]))
    port=int(fields[5])
    _require(relay.address(fields[4],port))
    # Related addresses/ports and ICE-network identifiers are not forwarded.
    fields=fields[:8]
    fields[2]="udp"
    fields[5]=str(port)
    return " ".join(fields),(fields[4],port)


def sanitize(sdp,relay,*,strip=True,video=None):
    """One bounded BUNDLE offer or answer. Never disclose direct addresses.

    Browsers and the actor's own local SDP can remove host/srflx lines. A
    received signed SDP must already contain only approved relay candidates.
    """
    _require(isinstance(sdp,str) and 0<len(sdp.encode())<=12288
             and all(ord(c)>=32 or c in "\r\n\t" for c in sdp)
             and sdp.startswith("v=0"))
    _require(video is None or type(video) is bool)
    result=[]
    endpoints=set()
    mids=[]
    bundled=None
    candidates={}
    current=None
    media=None
    kinds=set()
    section=-1
    for line in sdp.splitlines():
        _require(len(line)<=2048 and line and line==line.strip())
        # Reject alternate-case/malformed address-bearing attributes rather
        # than let different SDP parsers interpret a hidden candidate.
        for prefix in ("a=candidate","a=remote-candidates","a=source-filter","a=connection:","a=ice-options:","a=rtcp:","c=","o="):
            if line.lower().startswith(prefix):
                _require(line.startswith(prefix+(":" if prefix in ("a=candidate","a=remote-candidates","a=source-filter") else "")))
        if line.startswith("a=candidate:"):
            # A malformed relay candidate must not downgrade to a direct path.
            f=line.split()
            if strip and len(f)>=8 and f[7] in ("host","srflx","prflx"):
                continue
            normalized,address=candidate(line,relay)
            _require(media is not None and
                     len(endpoints)<16 and address not in candidates.setdefault(section,set()))
            candidates[section].add(address)
            endpoints.add(address)
            result.append(normalized)
        elif line.startswith("a=group:BUNDLE "):
            _require(media is None and bundled is None)
            bundled=line.split()[1:]
            result.append(line)
        elif line.startswith("m="):
            f=line.split()
            _require(len(f)>=4 and f[0] in ("m=audio","m=video","m=application")
                     and re.fullmatch(r"[0-9]{1,5}",f[1]) and 0<int(f[1])<=65535
                     and (media is None or current is not None))
            _require(f[0] not in kinds)
            kinds.add(f[0])
            f[1]="9"
            media=f[0]
            section+=1
            current=None
            result.append(" ".join(f))
        elif line.startswith("a=mid:"):
            _require(current is None)
            current=line[6:]
            _require(media is not None and re.fullmatch(r"[A-Za-z0-9_-]{1,32}",current)
                     and current not in mids)
            mids.append(current)
            result.append(line)
        elif line.startswith("o="):
            f=line.split()
            _require(len(f)==6 and f[3]=="IN" and f[4] in ("IP4","IP6") and
                     re.fullmatch(r"[0-9]{1,20}",f[1]) and re.fullmatch(r"[0-9]{1,20}",f[2]))
            result.append("o=- "+f[1]+" "+f[2]+" IN IP4 0.0.0.0")
        elif line.startswith("c="):
            _require(re.fullmatch(r"c=IN (?:IP4|IP6) [^ \t]+",line))
            result.append("c=IN IP4 0.0.0.0")
        elif line.startswith(("a=rtcp:","a=remote-candidates:","a=ice-options:","a=source-filter:","a=connection:")):
            continue
        else:
            result.append(line)
    _require(bundled and mids and len(mids)<=3 and set(bundled)==set(mids)
             and len(bundled)==len(mids) and bundled[0]==mids[0]
             and len(mids)==section+1 and {"m=audio","m=application"}<=kinds
             and (video is None or ("m=video" in kinds)==video)
             and endpoints and candidates.get(0))
    clean="\r\n".join(result)+"\r\n"
    if not strip:
        _require(sdp==clean)
    return clean,frozenset(endpoints)
