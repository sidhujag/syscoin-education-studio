"""Optional authenticated HTTPS ingress to the existing persistent voice API.

The edge alone may normalize the canonical portal host after proving its
identity. The existing app still enforces exact origin, owner session, request
shape, call authority and spending checks. No provider acts at this boundary.
"""
import hmac
import os
import re

from . import cloud


def guard(app, *, origins, ingress_host, secret):
    if (not isinstance(origins,tuple) or not 1<=len(origins)<=2
            or not all(isinstance(value,str) and re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?",value)
                       for value in origins)
            or not isinstance(ingress_host,str) or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?",ingress_host)
            or not isinstance(secret,str) or not re.fullmatch(r"[0-9a-f]{64}",secret)):
        raise ValueError("Configure the trusted voice ingress.")
    portals = {value.encode("ascii"):value[8:].encode("ascii") for value in origins}
    ingress_host = ingress_host.encode("ascii")
    secret = secret.encode("ascii")
    edge = b"x-studio-origin-secret"

    async def admission(scope, receive, send):
        if scope["type"]=="lifespan":
            return await app(scope,receive,send)
        if scope["type"]=="websocket":
            return await send({"type":"websocket.close","code":1008})
        if scope["type"]!="http":
            raise ValueError("Unsupported ingress.")
        headers=scope.get("headers",[])
        def values(name):
            return [value for key,value in headers if key.lower()==name]
        proofs=values(edge)
        origins=values(b"origin")
        portal=portals.get(origins[0]) if len(origins)==1 else None
        if (scope.get("method")!="POST" or scope.get("path")!="/api/studio"
                or scope.get("raw_path")!=b"/api/studio"
                or scope.get("query_string")!=b"op=voice"
                or len(proofs)!=1 or not hmac.compare_digest(proofs[0],secret)
                or values(b"host")!=[ingress_host] or not portal
                or values(b"x-forwarded-host")!=[portal]
                or values(b"x-forwarded-proto")!=[b"https"]
                or values(b"x-studio-request")!=[b"1"]):
            return await cloud.error(403,"Voice ingress denied.")(scope,receive,send)

        # Only after authenticating the exact HTTPS portal at the trusted
        # edge. Do not synthesize Origin, cookie, or any caller authorization.
        trusted=[(key,value) for key,value in headers
                 if key.lower() not in (edge,b"host",b"forwarded",b"x-real-ip")
                 and not key.lower().startswith(b"x-forwarded-")]
        trusted.append((b"host",portal))
        return await app(dict(scope,headers=trusted,scheme="https"),receive,send)

    return admission


def routes():
    """Uvicorn factory for the dedicated ingress, never a serverless function."""
    if os.getenv("VERCEL")=="1":
        raise ValueError("Run media on a persistent API host.")
    origins=(os.environ["STUDIO_PORTAL_ORIGIN"],)
    if alias:=os.getenv("STUDIO_PORTAL_ALIAS"):
        origins+=alias,
    return guard(cloud.routes(persistent_voice=True),origins=origins,
                 ingress_host=os.environ["STUDIO_VOICE_INGRESS_HOST"],
                 secret=os.environ["STUDIO_VOICE_ORIGIN_SECRET"])
