"""Encrypted, per-agent SQLite images. Only PostgreSQL commits durable state.

The host supplies a connection pool and a secret root outside the database.
No shared Studio workspace, file cache, model calls or connection strings
are involved in the personal store.
"""
from contextlib import closing, contextmanager
from hashlib import sha256
from hmac import compare_digest
from os import urandom
import re
import sqlite3
from struct import pack
from threading import Lock


_FORMAT = 1
_BLOCK = 16 * 1024
_BATCH = 64
_MAX = 128 * 1024 * 1024
_MAX_REVISION = 2**63 - 1
_NONCE = 12
_OVERHEAD = _NONCE + 16
_DOMAIN = b"syscoin-studio/personal-state/v1"
_INVALID = "The personal agent snapshot could not be verified."


class StoreError(RuntimeError):
    """Storage failure with no connection, key, identity or record in the message."""


def snapshot_tables(pg, *, for_create=False):
    """Check both tables, taking the installation lock only on a cold or split probe."""
    heads, blocks = pg.execute("""SELECT to_regclass('agent_snapshots') IS NOT NULL,
        to_regclass('agent_snapshot_blocks') IS NOT NULL""").fetchone()
    if heads != blocks or (for_create and not heads):
        # The two catalog lookups can straddle another installer's commit.
        # Recheck under its lock before declaring damage or running any DDL.
        pg.execute("""SELECT pg_advisory_xact_lock(hashtext(current_schema()),
                    hashtext('agent_snapshots/schema'))""")
        # Repeating to_regclass after waiting can reuse cached misses. Read
        # both names from one catalog snapshot on the same search path.
        heads, blocks = pg.execute("""SELECT
            count(*) FILTER (WHERE relname='agent_snapshots') > 0,
            count(*) FILTER (WHERE relname='agent_snapshot_blocks') > 0
            FROM pg_catalog.pg_class WHERE relname IN ('agent_snapshots','agent_snapshot_blocks')
            AND pg_catalog.pg_table_is_visible(oid)""").fetchone()
    return heads, blocks


def _install(pg, create):
    heads, blocks = snapshot_tables(pg, for_create=create)
    if heads and blocks:
        return
    if heads or blocks:
        raise StoreError(_INVALID)
    if not create:
        raise FileNotFoundError("No saved agent in this slot.")
    pg.execute(f"""CREATE TABLE agent_snapshots(
        slot bytea PRIMARY KEY CHECK(octet_length(slot)=32),
        format smallint NOT NULL, revision bigint NOT NULL CHECK(revision>0),
        size integer NOT NULL CHECK(size BETWEEN 1 AND {_MAX}),
        seal bytea NOT NULL CHECK(octet_length(seal)={32 + _OVERHEAD}))""")
    pg.execute(f"""CREATE TABLE agent_snapshot_blocks(
        slot bytea NOT NULL REFERENCES agent_snapshots(slot),
        ordinal integer NOT NULL CHECK(ordinal>=0 AND ordinal<{_MAX // _BLOCK}),
        revision bigint NOT NULL CHECK(revision>0),
        payload bytea NOT NULL CHECK(octet_length(payload) BETWEEN {_OVERHEAD + 1} AND {_BLOCK + _OVERHEAD}),
        PRIMARY KEY(slot,ordinal))""")


def _digest(image, revisions):
    # The authenticated header commits to every byte and the exact generation
    # of every block, including those left untouched by a later transaction.
    digest = sha256(image)
    digest.update(b"".join(pack(">Q", r) for r in revisions))
    return digest.digest()


@contextmanager
def _memory(image, write):
    with closing(sqlite3.connect(":memory:")) as db:
        try:
            if image is None:
                # Materialize even a blank database. Return unused pages on
                # commit so deleting large temporary records also shrinks the slot.
                db.execute("PRAGMA auto_vacuum=FULL")
                db.execute("PRAGMA user_version=0")
            else:
                db.deserialize(image)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            # A released draft can occupy overflow pages before its delivery receipt.
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MAX)
            db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            page = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={_MAX // page}")
            if not write:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
        except (AttributeError, sqlite3.DatabaseError):
            raise StoreError("Cannot open the personal agent image in memory.") from None
        del image
        try:
            yield db
        except sqlite3.Error as exc:
            if getattr(exc, "sqlite_errorcode", None) in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_TOOBIG):
                raise StoreError("The agent snapshot exceeds the storage limit.") from None
            raise


class Postgres:
    """One slot under a trusted operator root. Construction performs no I/O."""

    def __init__(self, pool, slot, key, *, cache_bytes=0):
        if not isinstance(slot, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}", slot):
            raise ValueError("Choose a short agent slot ID.")
        if type(key) is not bytes or len(key) != 32:
            raise ValueError("A 32-byte external storage key is required.")
        self._cache_lock=Lock()
        self._cache_epoch=0
        self.warm_cache(cache_bytes)
        if not all(hasattr(sqlite3.Connection, name) for name in ("serialize", "deserialize", "setlimit")):
            raise StoreError("Use SQLite with in-memory serialization support for the PostgreSQL store.")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from cryptography.hazmat.primitives.hashes import SHA256
            from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        except ImportError:
            raise StoreError("Install cryptography to use the encrypted store.") from None
        self._pool = pool
        # A wrong key must address the same slot, never create another agent.
        self._slot = sha256(_DOMAIN + b"/slot/" + slot.encode("ascii")).digest()
        self._cipher = AESGCM(HKDF(algorithm=SHA256(), length=32, salt=self._slot,
                                  info=_DOMAIN + b"/key").derive(key))
        # The common operator can be recognized within one workspace without
        # publishing a slot, device identity or cross-workspace identifier.
        self._peer_secret = HKDF(algorithm=SHA256(), length=32, salt=None,
                                 info=_DOMAIN + b"/peer-group").derive(key)

    def warm_cache(self, cache_bytes):
        """Configure this private instance before sharing it with a worker."""
        if type(cache_bytes) is not int or not 0 <= cache_bytes <= _MAX:
            raise ValueError("Choose a bounded warm snapshot cache in bytes.")
        with self._cache_lock:
            self._cache_limit=cache_bytes
            self._cache=None  # Immutable, instance-local, and never serialized.
            self._cache_epoch+=1

    def peer_operator(self, workspace):
        import hmac
        return hmac.digest(self._peer_secret,workspace.encode("ascii"),"sha256").hex()

    def _seal(self, data, aad):
        nonce = urandom(_NONCE)
        return nonce + self._cipher.encrypt(nonce, data, self._slot + aad)

    def _open(self, value, size, aad):
        from cryptography.exceptions import InvalidTag
        if not isinstance(value, bytes) or len(value) != size + _OVERHEAD:
            raise StoreError(_INVALID)
        try:
            return self._cipher.decrypt(value[:_NONCE], value[_NONCE:], self._slot + aad)
        except InvalidTag:
            raise StoreError(_INVALID) from None

    @contextmanager
    def _postgres(self):
        try:
            from psycopg import Error
        except ImportError:
            raise StoreError("Install psycopg to use the PostgreSQL store.") from None
        try:
            with self._pool.connection() as pg, pg.transaction():
                yield pg
        except Error:
            # A connection can be lost after the server committed. Report
            # uncertainty rather than replaying a caller's logical operation.
            raise StoreError("PostgreSQL did not confirm the transaction. Check the saved agent before retrying.") from None

    def _cached_blocks(self, pg, cache, size, revision, count):
        """Reverify all ciphertext under the current header lock; reuse only exact matches."""
        old, versions, hashes = cache
        rows=pg.execute("""SELECT ordinal,revision,octet_length(payload),
            CASE WHEN octet_length(payload)<=%s THEN sha256(payload) END
            FROM agent_snapshot_blocks WHERE slot=%s ORDER BY ordinal LIMIT %s""",
            (_BLOCK+_OVERHEAD,self._slot,count+1)).fetchall()
        if len(rows)!=count:
            raise StoreError(_INVALID)
        changed=[]
        for pos,(ordinal,version,length,encrypted_digest) in enumerate(rows):
            start=pos*_BLOCK
            n=min(_BLOCK,size-start)
            if (pos!=ordinal or not 0<version<=revision or length!=n+_OVERHEAD
                    or not isinstance(encrypted_digest,bytes) or len(encrypted_digest)!=32):
                raise StoreError(_INVALID)
            if (pos>=len(versions) or version!=versions[pos]
                    or encrypted_digest!=hashes[pos]
                    or min(_BLOCK,len(old)-start)!=n):
                changed.append(pos)
        new_versions=tuple(row[1] for row in rows)
        new_hashes=tuple(row[3] for row in rows)
        if not changed and len(old)==size:
            return old,new_versions,new_hashes
        image=bytearray(size)
        retained=min(len(old),size)
        image[:retained]=old[:retained]
        for start in range(0,len(changed),_BATCH):
            batch=changed[start:start+_BATCH]
            blocks=pg.execute("""SELECT ordinal,revision,
                CASE WHEN octet_length(payload)<=%s THEN payload END
                FROM agent_snapshot_blocks WHERE slot=%s AND ordinal=ANY(%s) ORDER BY ordinal""",
                (_BLOCK+_OVERHEAD,self._slot,batch)).fetchall()
            if len(blocks)!=len(batch):
                raise StoreError(_INVALID)
            for pos,(ordinal,version,payload) in zip(batch,blocks):
                if (pos!=ordinal or version!=new_versions[pos] or not isinstance(payload,bytes)
                        or sha256(payload).digest()!=new_hashes[pos]):
                    raise StoreError(_INVALID)
                offset=pos*_BLOCK
                n=min(_BLOCK,size-offset)
                image[offset:offset+n]=self._open(payload,n,b"page"+pack(">QI",version,pos))
        return image,new_versions,new_hashes

    def _load(self, pg, write, create, *, nowait=False):
        _install(pg, create)
        if create:
            # Lock only this absent slot. The unique index also protects
            # callers using a different pool or transaction isolation level.
            pg.execute("SELECT pg_advisory_xact_lock(%s::bigint)",
                       (int.from_bytes(self._slot[:8], "big", signed=True),))
        lock = " FOR UPDATE" if write else " FOR SHARE NOWAIT" if nowait else " FOR SHARE"
        row = pg.execute("""SELECT format,revision,size,
                         CASE WHEN octet_length(seal)=%s THEN seal END FROM agent_snapshots
                         WHERE slot=%s""" + lock, (32 + _OVERHEAD, self._slot)).fetchone()
        if create:
            if row:
                raise FileExistsError("An agent already occupies this slot.")
            return 0, None, []
        if not row:
            raise FileNotFoundError("No saved agent in this slot.")
        version, revision, size, seal = row
        if version != _FORMAT or not 0 < revision <= _MAX_REVISION or not 0 < size <= _MAX:
            raise StoreError(_INVALID)
        expected = self._open(seal, 32, b"head" + pack(">IQI", version, revision, size))
        count = (size + _BLOCK - 1) // _BLOCK
        cache=self._cache if size<=self._cache_limit else None
        if cache:
            image,revisions,hashes=self._cached_blocks(pg,cache,size,revision,count)
        else:
            image = bytearray()
            revisions = []
            hashes=[]
            for start in range(0, count, _BATCH):
                # Seek one extra row in the final batch so both load paths
                # detect excess ordinals without a second database round trip.
                limit = _BATCH + int(start + _BATCH >= count)
                rows = pg.execute("""SELECT ordinal,revision,
                    CASE WHEN octet_length(payload)<=%s THEN payload END
                    FROM agent_snapshot_blocks
                    WHERE slot=%s AND ordinal>=%s ORDER BY ordinal LIMIT %s""",
                    (_BLOCK + _OVERHEAD, self._slot, start, limit))
                for pos, changed, payload in rows:
                    if pos != len(revisions) or pos >= count or not 0 < changed <= revision:
                        raise StoreError(_INVALID)
                    n = min(_BLOCK, size - pos * _BLOCK)
                    image.extend(self._open(payload, n, b"page" + pack(">QI", changed, pos)))
                    revisions.append(changed)
                    if size<=self._cache_limit:
                        hashes.append(sha256(payload).digest())
        if len(revisions) != count or not compare_digest(expected, _digest(image, revisions)):
            raise StoreError(_INVALID)
        with self._cache_lock:
            if size<=self._cache_limit:
                image=bytes(image)
                self._cache=(image,tuple(revisions),tuple(hashes))
            else:
                self._cache=None
            self._cache_epoch+=1
        return revision, image, revisions

    def _save(self, pg, prior, image):
        old_revision, old, revisions = prior
        if image == old:
            return self._cache
        if not image or len(image) > _MAX or old_revision >= _MAX_REVISION:
            raise StoreError("The agent snapshot exceeds the storage limit.")
        revision = old_revision + 1
        count = (len(image) + _BLOCK - 1) // _BLOCK
        before = old or b""
        changes = []
        versions = []
        cache=self._cache
        # Only prior ciphertext metadata from this exact authenticated image
        # can be carried across a write. A fresh image is installed after commit.
        hashes=([None]*count if len(image)<=self._cache_limit
                and (old is None or (cache and cache[0] is old)) else None)
        for pos in range(count):
            begin = pos * _BLOCK
            end = begin + _BLOCK
            if before[begin:end] == image[begin:end]:
                versions.append(revisions[pos])
                if hashes is not None:
                    hashes[pos]=cache[2][pos]
            else:
                versions.append(revision)
                changes.append(pos)
        seal = self._seal(_digest(image, versions), b"head" + pack(">IQI", _FORMAT, revision, len(image)))
        if old is None:
            if pg.execute("""INSERT INTO agent_snapshots(slot,format,revision,size,seal)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (self._slot, _FORMAT, revision, len(image), seal)).rowcount != 1:
                raise FileExistsError("An agent already occupies this slot.")
        else:
            if pg.execute("""UPDATE agent_snapshots SET revision=%s,size=%s,seal=%s
                    WHERE slot=%s AND revision=%s""",
                    (revision, len(image), seal, self._slot, old_revision)).rowcount != 1:
                raise StoreError("The saved agent changed during this transaction.")
            if count < len(revisions):
                pg.execute("DELETE FROM agent_snapshot_blocks WHERE slot=%s AND ordinal>=%s",
                           (self._slot, count))
        with pg.cursor() as cursor:
            for start in range(0, len(changes), _BATCH):
                batch = []
                for pos in changes[start:start + _BATCH]:
                    data = image[pos * _BLOCK:(pos + 1) * _BLOCK]
                    payload = self._seal(data, b"page" + pack(">QI", revision, pos))
                    if hashes is not None:
                        hashes[pos]=sha256(payload).digest()
                    batch.append((self._slot, pos, revision, payload))
                cursor.executemany("""INSERT INTO agent_snapshot_blocks(slot,ordinal,revision,payload)
                    VALUES(%s,%s,%s,%s) ON CONFLICT(slot,ordinal) DO UPDATE
                    SET revision=excluded.revision,payload=excluded.payload""", batch)
        return (image,tuple(versions),tuple(hashes)) if hashes is not None else None

    @contextmanager
    def transaction(self, write=False, create=False, *, nowait=False):
        """Run local database operations only. Never hold a writer across inference or network I/O."""
        if (type(write) is not bool or type(create) is not bool or type(nowait) is not bool
                or (create and not write) or (nowait and write)):
            raise ValueError("Creating an agent requires a write transaction.")
        try:
            if not write:
                with self._postgres() as pg:
                    _, image, _ = self._load(pg, False, False, nowait=nowait)
                # Release the PostgreSQL connection and shared lock before a
                # reader interprets the private, immutable point-in-time view.
                with _memory(image, False) as db:
                    del image
                    yield db
                return
            with self._postgres() as pg:
                prior = self._load(pg, True, create)
                with _memory(prior[1], True) as db:
                    yield db
                    db.commit()
                    image = db.serialize()
                with self._cache_lock:
                    epoch=self._cache_epoch
                committed_cache=self._save(pg, prior, image)
            with self._cache_lock:
                # A newer transaction may already have loaded its image after
                # PostgreSQL released this lock; never overwrite that cache.
                if self._cache_epoch==epoch:
                    self._cache=committed_cache
                    self._cache_epoch+=1
        except BaseException:
            with self._cache_lock:
                self._cache=None
                self._cache_epoch+=1
            raise
