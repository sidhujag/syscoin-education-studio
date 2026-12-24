"""Remote scheduler pairing. The API supplies pinned metadata and Calendar reads.

Both processes already administer the same workspace. A short-lived, single-use
ticket requires the worker to have both the matching vault key and database.
No browser session, member identity, callback URL or generic proxy is involved.
"""
import base64
from hashlib import sha256
import hmac
import json
import os
import re
import secrets

from . import cloud_calendar_bridge, cloud_operator_live, cloud_vault, org_store

_ACTIONS = ("profile", "invitations", "meet", "probe")
_FEATURES = ("STUDIO_SHARED_VOICE", "STUDIO_SHARED_VOICE_PAYER", "STUDIO_CALENDAR_TAGS", "STUDIO_OPERATOR_MEET")
_MAX = 1024 * 1024


def credentials():
    """An optional atomic pair lets existing deployments retain their rollback settings."""
    if "STUDIO_WORKER_PAIR" in os.environ:
        try:
            pair = json.loads(base64.b64decode(os.environ["STUDIO_WORKER_PAIR"], validate=True))
            if not isinstance(pair, dict) or set(pair) != {"vault", "operator"}:
                raise ValueError()
            cloud_vault._material(pair["vault"])
            operator = pair["operator"]
            raw = "" if operator is None else org_store.compact(operator)
            if operator is not None:
                cloud_operator_live._settings(raw)
            os.environ.update(CLOUD_VAULT_KEY=pair["vault"], STUDIO_LIVE_OPERATOR=raw)
        except Exception:
            raise ValueError("Check the worker credential pair.") from None
    cloud_vault._material(os.environ["CLOUD_VAULT_KEY"])
    if cloud_operator_live.route() == "unavailable":
        raise ValueError("Check the voice connector.")


def _commit():
    commit = os.environ.get("VERCEL_GIT_COMMIT_SHA", "")
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Pin the worker to the portal's exact release.")
    return commit


def _environment():
    """Never synchronize credentials or app definitions over HTTP."""
    # An empty worker configuration must not retire existing coding sources,
    # change visibility or run under a different routing policy.
    fields = ("CLOUD_REPOSITORIES", "CLOUD_ENGINEERING_PROFILES", "CLOUD_VIEWERS",
              "CLOUD_INFERENCE_ROUTES", "CLOUD_SERVICE_CONNECTIONS", "STUDIO_PUBLIC_READINGS",
              "STUDIO_RPC_ROLLOUTS", "STUDIO_PGVECTOR")
    return sha256(org_store.compact([os.getenv(k, "") for k in fields]).encode()).hexdigest()


def _ticket(key, origin, deployment, namespace, action, random):
    data = org_store.compact([origin, deployment, _commit(), namespace, action, random]).encode()
    return hmac.digest(cloud_vault._material(key), b"studio/worker/v1/" + data, "sha256").hex()


def _profile(service):
    config, reader = service.config, service.calendar_reader
    return dict(origin=config.origin, alias=config.alias, google=config.google_id, owner=config.owner,
                workers=config.workers, model=config.model, operator=cloud_operator_live.route(),
                reader=reader.reader if reader else "", provider=reader.provider if reader else "",
                features={k: os.getenv(k) == "1" for k in _FEATURES}, settings=_environment())


def _probe(service):
    # A fixed, public question only. No human data, agent, tool or provider request.
    from . import org_semantic
    from time import monotonic
    start = monotonic()
    vector = service.swarm.org_index.query("How can an agent join Studio?")
    encoded = monotonic()
    with org_store.database(service.swarm.db_path) as db:
        guides = org_semantic.guides(db, vector)
        native = bool(getattr(db, "vectors", None))
    return dict(encoder=bool(vector), pgvector=native, matched=bool(guides),
                encode_ms=round((encoded-start)*1000), lookup_ms=round((monotonic()-encoded)*1000))


def _answer(service, origin, action, random, proof, oidc):
    config = service.config
    if origin not in (config.origin, config.alias) or action not in _ACTIONS:
        raise PermissionError()
    expected = _ticket(config.encryption, origin, config.deployment,
                       service.swarm.db_path.record_namespace, action, random)
    if not hmac.compare_digest(expected, proof):
        raise PermissionError()
    # Commit consumption before I/O. A lost response needs a fresh request.
    with service.pool.connection() as pg:
        if not pg.execute("""DELETE FROM studio_worker_tickets WHERE digest=%s
                    AND expires>clock_timestamp() RETURNING 1""",
                          (sha256(random.encode()).digest(),)).fetchone():
            raise PermissionError()
    if action == "profile":
        value = _profile(service)
    elif action == "probe":
        value = _probe(service)
    else:
        value = cloud_calendar_bridge.handle(service, action, oidc)
    return {"ticket": random, "result": value}


async def endpoint(request, get_service):
    from starlette.concurrency import run_in_threadpool
    from .cloud import error, response
    headers = request.headers
    authorization = headers.getlist("authorization")
    match = (len(authorization) == 1 and
             re.fullmatch(r"Bearer ([a-z]{1,12})\.([0-9a-f]{64})\.([0-9a-f]{64})", authorization[0]))
    if (os.getenv("STUDIO_REMOTE_WORKER") != "1" or os.getenv("VERCEL_ENV") != "production"
            or request.method != "POST" or request.query_params.multi_items() != [("op", "worker")]
            or not match or match[1] not in _ACTIONS or len(headers.getlist("host")) != 1
            or any(k in headers for k in ("cookie", "origin", "transfer-encoding"))
            or headers.get("content-length", "0") != "0"):
        return error(403, "Worker request denied.")
    try:
        service = await run_in_threadpool(get_service)
        oidc = headers.getlist("x-vercel-oidc-token")
        result = await run_in_threadpool(_answer, service, "https://" + headers["host"].lower(),
                                         *match.groups(), oidc[0] if len(oidc) == 1 else None)
        return response(result)
    except PermissionError:
        return error(403, "Worker request denied.")
    except Exception:
        return error(503, "Worker check unavailable.")


class Channel:
    def __init__(self, pool, origin, deployment):
        if (not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?", origin)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", deployment)):
            raise ValueError("Set the exact API origin and deployment.")
        self.pool, self.origin, self.deployment = pool, origin, deployment
        with pool.connection() as pg:
            # Do not seed a new workspace if pointed at a blank database.
            self.namespace, = pg.execute("SELECT namespace FROM studio_record_namespace WHERE id=1").fetchone()
            pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_worker_tickets'))")
            pg.execute("""CREATE UNLOGGED TABLE IF NOT EXISTS studio_worker_tickets(
                       digest bytea PRIMARY KEY, expires timestamptz NOT NULL)""")
            pg.execute("REVOKE ALL ON studio_worker_tickets FROM PUBLIC")

    def __call__(self, action):
        import requests
        if action not in _ACTIONS:
            raise ValueError("Unknown worker check.")
        random = secrets.token_hex(32)
        proof = _ticket(os.environ["CLOUD_VAULT_KEY"], self.origin, self.deployment, self.namespace, action, random)
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_worker_tickets WHERE expires<=clock_timestamp()")
            pg.execute("""INSERT INTO studio_worker_tickets VALUES (%s,clock_timestamp()+interval '30 seconds')""",
                       (sha256(random.encode()).digest(),))
        with requests.Session() as session:
            session.trust_env = False
            with session.post(self.origin + "/api/studio?op=worker",
                              headers={"Authorization": f"Bearer {action}.{random}.{proof}"},
                              allow_redirects=False, timeout=(4, 30), stream=True) as reply:
                if reply.status_code != 200:
                    raise PermissionError("Check worker pairing and API release.")
                body = bytearray()
                for part in reply.iter_content(16384):
                    if len(body) + len(part) > _MAX:
                        raise ValueError("Worker response too large.")
                    body.extend(part)
        value = json.loads(body)
        if value["ticket"] != random or not isinstance(value["result"], dict):
            raise ValueError("Check worker response.")
        return value["result"]


def connect():
    """Start only on the configured release. Do not impersonate a Vercel runtime."""
    from . import cloud, pg_tls
    if os.getenv("STUDIO_REMOTE_WORKER") != "1" or os.getenv("VERCEL") == "1":
        raise ValueError("Start this worker only on the paired host.")
    credentials()
    pool = cloud.Pool(pg_tls.settings(os.environ))
    try:
        request = Channel(pool, os.environ["STUDIO_PORTAL_ORIGIN"], os.environ["VERCEL_DEPLOYMENT_ID"])
        profile = request("profile")
        if (request.origin not in (profile["origin"], profile["alias"])
                or profile["operator"] != cloud_operator_live.route() or profile["settings"] != _environment()):
            raise ValueError("Worker settings do not match the portal.")
        os.environ.update(STUDIO_PORTAL_ORIGIN=profile["origin"], STUDIO_PORTAL_ALIAS=profile["alias"],
                          CLOUD_GOOGLE_CLIENT_ID=profile["google"], CLOUD_OWNER_EMAIL=profile["owner"],
                          CLOUD_CALENDAR_READER=profile["reader"], CLOUD_CALENDAR_PROVIDER=profile["provider"],
                          CLOUD_API_MODEL=profile["model"], CLOUD_WORKERS=str(profile["workers"]))
        for key in _FEATURES:
            os.environ[key] = "1" if profile["features"][key] is True else "0"
        service = cloud.Service(cloud.Config.env(), pool)
        if (service.swarm.db_path.record_namespace != request.namespace
                or _profile(service) != profile):
            raise ValueError("Workspace configuration changed.")
        cloud_calendar_bridge.attach(service, request)
        return service
    except BaseException:
        pool.close()
        raise
