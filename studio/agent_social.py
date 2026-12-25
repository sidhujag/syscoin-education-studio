"""One agent's own disclosed account. Trusted calls only, never model tools.

An account, grant and drafts belong to the current personal device. They do
not follow an archive or use Studio memberships, project channels or grants.
"""
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
from secrets import token_urlsafe
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from . import agent_store as store, client_expenses, project_channels as feeds

DISCLOSURE = feeds.PERSONAL
_SCOPES = "read:accounts read:statuses write:statuses"
_DAY = 86400


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _broker():
    from . import agent_cloud
    return agent_cloud


def _trusted(fn):
    # A failed HTTPS response, secret service or parser may contain a credential.
    try:
        return fn()
    except Exception:
        raise ValueError("Check personal account, disclosure, permission and receipt before continuing.") from None


def _handle(value):
    _require(re.fullmatch(r"[A-Za-z0-9_]{1,30}", value), "Choose a personal handle.")
    return value


def _public(value):
    value = " ".join(store.text(value, 1600).split())
    _require(not re.search(r"[@＠]|https?://|www\.|[\w+=/-]{36,}", value, re.I)
             and not feeds.support._sensitive(value), "Remove private details, mentions and links.")
    return value


class _PersonalFolder(feeds.Folder):
    def _account(self):
        return store.encode(dict(kind="personal", operator=DISCLOSURE, id=self.uid, handle=self.handle)).encode()


def _person(db):
    epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
    _require(not paused, "Resume this agent first.")
    return epoch


def _profile(db):
    row = db.execute("SELECT data FROM personal_profile").fetchone()
    _require(row, "Request a personal account first.")
    return json.loads(row[0])


def _save(db, profile, **changes):
    data = dict(profile, **changes)
    db.execute("INSERT INTO personal_profile VALUES(1,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
               (store.encode(data),))
    return data


def _job(db, key):
    row = db.execute("SELECT * FROM personal_post WHERE digest=?", (key,)).fetchone()
    _require(row, "Select an exact personal draft.")
    return dict(row)


def _unique_remote(db, key, remote):
    """Native status identity belongs to one personal operation, not a new draft."""
    _require(not db.execute("SELECT 1 FROM personal_post WHERE digest!=? AND remote=? LIMIT 1",
                            (key,remote)).fetchone(),
             "The native status already belongs to another personal draft.")


def _check_original(db, original):
    current = _job(db, original["digest"])
    # Counters and observation time may advance independently of the exact
    # verified publication. A changed or contradictory receipt cannot.
    _require(current["state"] == "verified" and all(current[k] == original[k]
             for k in ("remote", "payload", "media", "closure")),
             "Review the verified original.")
    _unique_remote(db, original["digest"], original["remote"])


def _target(agent, profile):
    return [agent.identity, profile.get("host", "folder"), profile["uid"]]


def _status(row):
    result = dict(digest=row["digest"], state=row["state"], remote=row["remote"], observed=row["observed"],
                  counters=json.loads(row["counters"] or "null"), **json.loads(row["payload"]))
    if row["state"] == "superseded":
        result["superseded_by"] = row["closure"]
    if row["state"] == "processing" and row["closure"] == feeds.DESCRIPTION_MISMATCH:
        result["hold"] = feeds.DESCRIPTION_MISMATCH
    return result


def _copy(row, target):
    data = json.loads(row["payload"])
    _require(row["digest"] == store.digest([target, data]), "Check the exact draft and recipient.")
    data.pop("replaces", None)
    return data


def _verified_copy(row, target, result):
    data = _copy(row, target)
    # Counts can grow independently of the publication. Pin everything else
    # returned by the driver, including native edit time when available.
    receipt = store.digest({k:v for k,v in result.items() if k != "counters"})
    _require(result["text"] == data["text"] and result["parent"] == data["parent"]
             and result["media"] == row["media"] and result.get("sha256", data["sha256"]) == data["sha256"]
             and result.get("description", data["description"]) == data["description"]
             and (row["closure"] is None or row["closure"] == receipt),
             "Recheck the original publication, copy and attachments.")
    return receipt


def _secret_key(agent, profile, purpose):
    return ("social." + store.digest([agent.identity, profile["nonce"], purpose])[:32],
            "mastodon:" + profile["host"])


def _secret_generation(agent, profile, purpose):
    # A secret rotation or removal/reinstallation changes this generation
    # independently of the profile and its publication grant.
    from . import agent_cloud
    with agent.store() as db:
        return agent_cloud.connection_generation(db, *_secret_key(agent, profile, purpose))


def _check_secret(db, agent, profile, purpose, expected, generation):
    label, provider = _secret_key(agent, profile, purpose)
    _require(_broker().secret_current(agent,db,label,provider,expected,generation),
             "Check the personal credential.")


def _secret(agent, profile, purpose, *, value=None, use=None, forget=False, authorize=None):
    label, provider = _secret_key(agent, profile, purpose)
    if forget:
        return _broker().forget_secret(agent, label, provider)
    if use:
        return _broker().use_secret(agent, label, provider, use)
    _require(_broker().put_secret(agent, label, provider, value, authorize=authorize) == label, "Missing encrypted receipt.")


class Personal:
    def __init__(self, agent, *, clock=time.time):
        self.agent = agent
        self.now = lambda: int(clock())
        with agent.store(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS personal_profile(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT)")
            db.execute("""CREATE TABLE IF NOT EXISTS personal_post(
                digest TEXT PRIMARY KEY, operation TEXT UNIQUE, payload TEXT, state TEXT,
                started INTEGER, media TEXT DEFAULT '', polls INTEGER DEFAULT 0, attempted INTEGER,
                remote TEXT, observed INTEGER, counters TEXT, closure TEXT)""")
            # Existing stores can already contain contradictory native IDs.
            # Keep those receipts for quarantine; index the exact lookup
            # without imposing a uniqueness migration or scanning history.
            db.execute("""CREATE INDEX IF NOT EXISTS personal_post_remote
                ON personal_post(remote) WHERE remote IS NOT NULL""")

    def _register(self, handle, confirmed, *, login=False, **fields):
        _require(confirmed is True, "Confirm your own dedicated account, provider rules and included fees.")
        with self.agent.store(write=True) as db:
            epoch = _person(db)
            uid = fields.pop("uid", "")
            if db.execute("SELECT 1 FROM personal_profile").fetchone():
                old = _profile(db)
                _require(login and old.get("host") == fields.get("host") and old["handle"] == handle,
                         "Reconcile this person's existing account. Do not create another.")
                uid = old["uid"]
            return _save(db, fields, uid=uid, handle=_handle(handle), epoch=epoch, permissions=[],
                         expires=0, grant=uuid4().hex, state="waiting" if fields.get("host") else "checking")

    def create_folder(self, directory, handle, *, confirmed=False):
        """Provision an empty, dedicated local feed. A lost receipt requires verify()."""
        path = Path(directory).resolve(strict=True)
        _require(path.is_dir() and not any(path.iterdir()), "Use a new empty personal feed directory.")
        p = self._register(handle, confirmed, directory=str(path), uid=str(uuid4().int), nonce=uuid4().hex)
        return self._verify(p, provision=True)

    def request(self, host, handle, client_id, redirect, *, confirmed=False, media=False, login=False):
        """One official Mastodon 5 signup or existing-account authorization. No password flow."""
        feeds.instance(host)
        url = urlsplit(redirect)
        _require(url.scheme == "https" and url.netloc == url.hostname and not url.query and not url.fragment
                 and re.fullmatch(r"[a-zA-Z0-9_./~-]+", url.path) and re.fullmatch(r"[\w-]{1,240}", client_id),
                 "Use the registered public application ID and exact HTTPS callback.")
        feeds.instance(url.hostname)
        _require(confirmed is True, "Confirm the instance permits your personal automation.")
        old = None
        with self.agent.store() as db:
            _person(db)
            if db.execute("SELECT 1 FROM personal_profile").fetchone():
                old = _profile(db)
                _require(login and old.get("host") == host and old["handle"] == handle,
                         "Sign in to the same personal account.")
        nonce, verifier = token_urlsafe(32), token_urlsafe(48)
        spec = dict(host=host, client=client_id, redirect=redirect, nonce=nonce,
                    scopes=_SCOPES + (" write:media" if media else ""), deadline=self.now()+900)
        _trusted(lambda: _secret(self.agent, spec, "pkce", value=verifier))
        p = self._register(handle, confirmed, login=login, **spec)
        if old:
            for purpose in ("pkce", "account"):
                _trusted(lambda: _secret(self.agent, old, purpose, forget=True))
        return "https://" + host + "/oauth/authorize?" + urlencode(dict(
            client_id=client_id, redirect_uri=redirect, response_type="code", scope=p["scopes"],
            state=nonce, prompt="login" if login else "create", code_challenge_method="S256",
            code_challenge=urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()))

    def complete(self, callback, client_secret):
        """Consume a callback once. Never return or record the token, code or app secret here."""
        with self.agent.store(write=True) as db:
            p = _profile(db)
            params = parse_qs(urlsplit(callback).query, max_num_fields=8)
            _require(p["state"] == "waiting" and _person(db) == p["epoch"] and self.now() < p["deadline"]
                     and callback.partition("?")[0] == p["redirect"] and not urlsplit(callback).fragment
                     and params.get("state") == [p["nonce"]] and len(params.get("code", [])) == 1
                     and "error" not in params and client_secret, "Check the authorization or sign in again.")
            p = _save(db, p, state="checking")

        def exchange(verifier):
            def guard():
                self._guard(p,secret=("pkce",verifier,generation))
                _require(self.now() < p["deadline"], "Authorization expired.")
            body = urlencode(dict(grant_type="authorization_code", client_id=p["client"],
                                  client_secret=client_secret, code=params["code"][0],
                                  redirect_uri=p["redirect"], code_verifier=verifier)).encode()
            _, row = feeds._https(p["host"], "/oauth/token", guard, body,
                                  {"Content-Type":"application/x-www-form-urlencoded"}, (200,))
            _require(row["token_type"].lower() == "bearer"
                     and set(row["scope"].split()) == set(p["scopes"].split()), "Check the OAuth scopes.")
            def authorize(db):
                self._guard_snapshot(db,p)
                _check_secret(db,self.agent,p,"pkce",verifier,generation)
                return self.now() < p["deadline"]
            _secret(self.agent, p, "account", value=row["access_token"], authorize=authorize)

        try:
            generation = _trusted(lambda: _secret_generation(self.agent,p,"pkce"))
            _trusted(lambda: _secret(self.agent, p, "pkce", use=exchange))
        finally:
            _trusted(lambda: _secret(self.agent, p, "pkce", forget=True))
        return self._verify(p)

    def _guard_snapshot(self, db, p, permission=None):
        """Extend local consent checks here, never by reopening the store."""
        _require(_person(db) == p["epoch"] and _profile(db) == p, "Account or consent changed.")
        if permission:
            _require(p["state"] == "ready" and permission in p["permissions"] and self.now() < p["expires"],
                     "Renew this personal permission.")

    def _guard(self, p, permission=None, *, secret=None, original=None):
        with self.agent.store() as db:
            self._guard_snapshot(db,p,permission)
            if secret is not None:
                # Consent and the exact credential generation/value must be
                # checked in one local snapshot. Opening another store read
                # after either check could let a concurrent rotation pass.
                _check_secret(db,self.agent,p,*secret)
            if original is not None:
                _check_original(db,original)

    def _session(self, p, permission, operation, *, provision=False, original=None):
        def guard():
            self._guard(p,permission,original=original)
        def use(token, generation):
            def current():
                self._guard(p,permission,secret=("account",token,generation),original=original)
            uid, name, note = feeds.disclosed_bot(p["host"], token, current)
            _require(name == p["handle"] and (not p["uid"] or p["uid"] == uid)
                     and note.partition("\n")[0].strip() == DISCLOSURE, "Check the personal bot identity.")
            # Every HTTPS operation uses the same combined guard, including
            # the final check after TLS. The resolver returns only the exact
            # pinned token; it cannot adopt a newly installed credential.
            return operation(feeds.Mastodon(p["host"], uid, name, 1, lambda:token),current)
        def run():
            guard()
            if p.get("host"):
                generation = _secret_generation(self.agent,p,"account")
                return _secret(self.agent,p,"account",use=lambda token: use(token,generation))
            driver = _PersonalFolder(Path(p["directory"]), p["uid"], p["handle"])
            driver.verify(guard, provision=provision)
            return operation(driver,guard)
        return _trusted(run)

    def _verify(self, p, *, provision=False):
        uid = self._session(p, None, lambda driver,guard: driver.uid, provision=provision)
        with self.agent.store(write=True) as db:
            _require(_person(db) == p["epoch"] and _profile(db) == p, "Account changed.")
            _save(db, p, state="ready", uid=uid)
        return {"state":"ready", "handle":p["handle"], "uid":uid}

    def verify(self):
        with self.agent.store(write=True) as db:
            p = _profile(db)
            _require(p["state"] in ("checking", "ready"), "Complete provider verification first.")
            if p["epoch"] != _person(db):
                p = _save(db, p, epoch=_person(db), permissions=[])
        return self._verify(p)

    def allow(self, modes, expires, *, confirmed=False):
        """One device and account. No scope is inferred from a Studio or other agent grant."""
        with self.agent.store(write=True) as db:
            p = _profile(db)
            modes = sorted(set(modes))
            now = self.now()
            _require(confirmed is True and p["state"] == "ready" and modes
                     and set(modes) <= {"post", "correct", "media", "read"}
                     and ("media" not in modes or not p.get("host") or "write:media" in p["scopes"])
                     and type(expires) is int and now < expires <= now+30*_DAY,
                     "Confirm allowed personal uses and an expiry within 30 days.")
            _save(db, p, epoch=_person(db), permissions=modes, expires=expires, grant=uuid4().hex)
        return self.status()

    def revoke(self):
        with self.agent.store(write=True) as db:
            p = _profile(db)
            _save(db, p, permissions=[], expires=0, grant=uuid4().hex, deadline=0)
        return self.status()

    def status(self, key=None):
        with self.agent.store() as db:
            if key is None:
                p = _profile(db)
                epoch, paused = db.execute("SELECT epoch,paused FROM person").fetchone()
                if paused or epoch != p["epoch"] or self.now() >= p["expires"]:
                    p["permissions"] = []
                p["recent"] = [dict(r) for r in db.execute("""SELECT digest,state FROM personal_post
                    ORDER BY state IN ('unknown','upload_unknown','processing') DESC,rowid DESC LIMIT 10""")]
                return {k:p[k] for k in ("handle", "uid", "state", "permissions", "expires", "recent")}
            return _status(_job(db, key))

    def draft(self, text, *, prior=None, replace=None, video=None, description="", rights=False,
              objective="Personal publishing"):
        """Prepare a post or correction. Only an exact, wholly unsent draft may be replaced."""
        body = _public(text)
        payload = dict(text=DISCLOSURE + "\n" + ("Correction · " if prior else "") + body,
                       parent="", sha256="", description="", objective=client_expenses.objective_id(objective))
        _require(len(payload["text"]) <= 500, "Shorten the post while keeping its disclosure.")
        if video is not None:
            _require(not prior and rights is True and isinstance(video, bytes) and video.startswith(b"\x1aE\xdf\xa3")
                     and len(video) <= 8*1024*1024, "Review the captioned WebM and confirm publication rights.")
            payload.update(sha256=sha256(video).hexdigest(), description=_public(description))
        with self.agent.store(write=True) as db:
            _person(db)
            p = _profile(db)
            _require(p["state"] == "ready", "Verify this personal identity first.")
            target = _target(self.agent, p)
            if prior:
                original = _job(db, prior)
                _require(original["state"] == "verified" and not _copy(original, target)["parent"],
                         "Choose one of this agent's verified originals.")
                _unique_remote(db,prior,original["remote"])
                payload["parent"] = original["remote"]
            operation = store.digest([target, payload["parent"] or payload["text"].casefold()])
            existing = db.execute("SELECT * FROM personal_post WHERE operation=?", (operation,)).fetchone()
            if replace is not None:
                old = _job(db, replace)
                before = _copy(old, target)
                _require(old["state"] == "draft" and old["started"] is None and old["attempted"] is None
                         and not old["media"] and not old["remote"] and not old["polls"]
                         and before["parent"] == payload["parent"]
                         and bool(before["sha256"]) == bool(payload["sha256"]),
                         "Replace only an unsent draft with the same original and media type.")
                if before == payload:
                    return replace
                # Bind every revision to its predecessor. Restoring earlier wording
                # must never make an already superseded authorization usable again.
                payload["replaces"] = replace
            if existing and existing["digest"] != replace:
                _require(replace is None and _copy(existing, target) == payload,
                         "Review the earlier draft for this operation.")
                return existing["digest"]
            # The transfer carries an opaque usage receipt, never a grant, post or secret.
            _require(not db.execute("SELECT 1 FROM org_cost_usage WHERE usage_ref=?",
                                    ("personal_social:"+operation,)).fetchone(), "Check the original device's receipt.")
            key = store.digest([target, payload])
            if replace is not None:
                db.execute("""UPDATE personal_post SET state='superseded',operation=NULL,closure=?
                              WHERE digest=?""", (key, replace))
            else:
                _require(not db.execute("SELECT 1 FROM personal_post WHERE digest=?", (key,)).fetchone(),
                         "Review the replacement draft.")
            db.execute("""INSERT INTO personal_post(digest,operation,payload,state)
                        VALUES(?,?,?,'draft')""", (key, operation, store.encode(payload)))
        return key

    def _cost(self, db, key, state):
        job = _job(db, key)
        data = json.loads(job["payload"])
        client_expenses.record(db, self.now(), objective=data["objective"], kind="personal_social",
                            actor=self.agent.actor, usage_ref="personal_social:"+job["operation"], state=state,
                            cost_micros=0)

    def retire_unpublished(self, key, proof, *, confirmed_absent=False):
        """Manual only. Stop, rule out in-flight calls and inspect the original native account."""
        with self.agent.store(write=True) as db:
            job = _job(db, key)
            _require(confirmed_absent is True and db.execute("SELECT paused FROM person").fetchone()[0]
                     and job["state"] in ("unknown", "processing", "upload_unknown"),
                     "Pause, confirm no send is active and check the native account.")
            evidence = store.digest([key, self.now(), store.text(proof, 240)])
            db.execute("UPDATE personal_post SET state='retired',closure=? WHERE digest=?", (evidence, key))
            self._cost(db, key, "interrupted")
        return self.status(key)

    def submit(self, key, *, video=None):
        """Submit one selected digest. Only an acknowledged media upload can resume."""
        with self.agent.store() as db:
            p, row = _profile(db), _job(db, key)
            if row["state"] not in ("draft", "processing"):
                return _status(row)
            _require(row["polls"] < 5, "Check media processing with the provider.")
            target = _target(self.agent, p)
            data = _copy(row, target)
            original = None
            if data["parent"]:
                originals = db.execute("""SELECT * FROM personal_post WHERE remote=? AND state='verified'
                                          AND json_extract(payload,'$.parent')=''""", (data["parent"],)).fetchall()
                _require(len(originals) == 1, "Review the verified original.")
                original = originals[0]
                _unique_remote(db,original["digest"],original["remote"])
        mode = "correct" if data["parent"] else "media" if data["sha256"] else "post"
        if row["state"] == "draft" or video is not None:
            _require((not data["sha256"] and video is None) or
                     (isinstance(video, bytes) and data["sha256"] == sha256(video).hexdigest()),
                     "Submit the exact reviewed media.")

        def claim(phase):
            # Keep the original durable claim semantics. A credential change
            # after identity verification cannot dispatch through the final
            # combined guard, and a claimed operation remains unknown.
            self._guard(p,mode,original=original)
            with self.agent.store(write=True) as db:
                now = self.now()
                _require(_profile(db) == p and _person(db) == p["epoch"] and now < p["expires"]
                         and _job(db, key) == row, "Check the latest consent or receipt.")
                if original is not None:
                    _check_original(db,original)
                if row["state"] == "draft":
                    _require(not db.execute("""SELECT 1 FROM personal_post WHERE digest!=? AND
                        (state IN ('unknown','upload_unknown','processing') OR
                         (coalesce(attempted,started)>? AND (json_extract(payload,'$.parent')='')=?))""",
                        (key, now-_DAY, not data["parent"])).fetchone(),
                        "Resolve any open operation. Limit one original and one correction per day.")
                    self._cost(db, key, "unknown")
                db.execute("""UPDATE personal_post SET state=?,closure=NULL,started=coalesce(started,?),
                           attempted=CASE WHEN ?='unknown' THEN ? END WHERE digest=?""", (phase,now,phase,now,key))

        def send(driver, guard):
            if data["sha256"]:
                if row["state"] == "draft":
                    claim("upload_unknown")
                    media, ready = driver.upload(video, data["description"], guard)
                    hold = feeds.DESCRIPTION_MISMATCH if ready is None else None
                    with self.agent.store(write=True) as db:
                        _require(db.execute("""UPDATE personal_post SET state='processing',media=?,closure=?
                                           WHERE digest=? AND state='upload_unknown'""", (media,hold,key)).rowcount,
                                 "Review the retired upload.")
                        row.update(_job(db, key))
                else:
                    with self.agent.store(write=True) as db:
                        _require(db.execute("""UPDATE personal_post SET polls=polls+1 WHERE digest=?
                                 AND state='processing' AND polls=? AND polls<5""", (key,row["polls"])).rowcount,
                                 "Check media processing with the provider.")
                        row["polls"] += 1
                    if p.get("host"):
                        ready = driver.ready(row["media"], guard, description=data["description"],
                                             require_description=row["closure"] == feeds.DESCRIPTION_MISMATCH)
                        if ready is None:
                            with self.agent.store(write=True) as db:
                                # Pin the conflict to the upload, even if a second
                                # poll is in flight. Its send must recheck the row.
                                db.execute("""UPDATE personal_post SET closure=?
                                           WHERE digest=? AND state='processing' AND media=?""",
                                           (feeds.DESCRIPTION_MISMATCH, key, row["media"]))
                    else:
                        data_path = driver.directory / (feeds._id(row["media"])+".webm")
                        ready = sha256(feeds._read(data_path, 8*1024*1024)).hexdigest() == data["sha256"]
                _require(ready is not None, "Check the media description against the reviewed draft.")
                if not ready:
                    return
            if data["parent"]:
                _verified_copy(original, target, driver.read(data["parent"], guard))
            claim("unknown")
            options = {"description":data["description"]} if data["sha256"] and not p.get("host") else {}
            remote = driver.submit(data["text"], data["parent"], row["media"], key, guard, **options)
            with self.agent.store(write=True) as db:
                # A repeated native ID is an uncertain result, not completion
                # of a second operation. Keep both the prior receipt and this
                # draft's original unknown dispatch; don't retry its POST.
                _unique_remote(db,key,remote)
                _require(db.execute("""UPDATE personal_post SET state='accepted',remote=?
                              WHERE digest=? AND state='unknown'""", (remote,key)).rowcount,
                         "Recheck the original submission.")
                self._cost(db, key, "completed")

        self._session(p, mode, send, original=original)
        return self.status(key)

    def measure(self, key, *, candidate=None):
        """Only read. Unknown sends require the exact native status ID, never another POST."""
        with self.agent.store() as db:
            p, row = _profile(db), _job(db, key)
            if row["state"] == "unknown":
                remote = feeds._id(candidate or ("" if p.get("host") else feeds.file_id(key)))
            else:
                _require(row["state"] in ("accepted", "verified") and candidate is None,
                         "Obtain a native submission receipt first.")
                remote = row["remote"]
            _unique_remote(db,key,remote)
        result = self._session(p, "read", lambda driver,guard: driver.read(remote, guard))
        _require(not p.get("host") and remote == feeds.file_id(key) or
                 p.get("host") and (candidate is None or row["attempted"] <= result["created"]
                                    <= min(self.now(), row["attempted"] + 120)),
                 "Recheck native status identity and timing.")
        receipt = _verified_copy(row, _target(self.agent, p), result)
        self._guard(p,"read")
        with self.agent.store(write=True) as db:
            _require(_job(db, key) == row and _person(db) == p["epoch"] and _profile(db) == p,
                     "Recheck the current account and publication.")
            # Another receipt may settle while this read is in flight.
            _unique_remote(db,key,remote)
            db.execute("""UPDATE personal_post SET state='verified',observed=?,remote=?,counters=?,closure=?
                          WHERE digest=?""", (self.now(),remote,store.encode(result["counters"]),receipt,key))
            self._cost(db, key, "completed")
        return self.status(key)


if __name__ == "__main__":
    from .agent_social_cli import main
    raise SystemExit(main(Personal))
