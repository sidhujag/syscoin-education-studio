"""Small member-private records outside the notebooks, search and conversation logs.

The trusted caller supplies the authenticated member ID, an open Studio transaction,
a stable workspace namespace and an in-memory AESGCM instance. Never take these or
adapter functions from a model or a request body. No IO beyond the caller's database.
"""
from hashlib import sha256
import re
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import org_store as store


class Unavailable(RuntimeError):
    """A key, authenticated record or trusted operation is unavailable."""


_LOCKED="Cannot authenticate private records."
_STALE="This private record changed. Refresh before continuing."
_MISMATCH="This private record has a different purpose."
_SCHEMA="""CREATE TABLE IF NOT EXISTS org_private_records(
    actor TEXT NOT NULL REFERENCES org_members(id), slot TEXT NOT NULL,
    revision BIGINT NOT NULL, kind TEXT NOT NULL, binding TEXT NOT NULL,
    label BYTEA NOT NULL, value BYTEA NOT NULL, PRIMARY KEY(actor,slot))"""
# The empty ID is reserved for a fixed workspace check. It authenticates the
# injected key even on a member's first write and never contains member data.
_WORKSPACE=""
_INDEX="""CREATE TABLE IF NOT EXISTS org_private_index(
    actor TEXT PRIMARY KEY,seal BYTEA NOT NULL)"""


def _binding(pair):
    # The exact service and account are supplied again by the adapter, never listed.
    if (type(pair) is not tuple or len(pair)!=2 or
            any(type(p) is not str or store.clean(p,250,"service identity")!=p for p in pair)):
        raise ValueError("Choose one exact service and account.")
    return store.compact(pair).encode()


def _display(label,slot,secret=None):
    label=store.clean(label,64,"private label")
    if not re.fullmatch(r"[\w .()'’-]+",label) or re.search(r"\.{2}|[\w-]{24,}",label):
        raise ValueError("Use a short descriptive label.")
    if secret is not None:
        # Reject a pasted credential or a displayed last-four hint. A service
        # name can legitimately overlap a provider's common key prefix.
        tail=rb"(?<![a-z0-9])"+re.escape(secret[-4:].lower())+rb"(?![a-z0-9])"
        for field in (label,slot):
            shown=field.encode().lower()
            if secret.lower() in shown or re.search(tail,shown):
                raise ValueError("Choose a label and ID unrelated to the credential.")
    return label


class Records:
    """Only trusted callers supply the workspace key, member key selector and adapters."""
    def __init__(self,cipher,*,namespace,adapters=None,member_cipher=None):
        if not isinstance(cipher,AESGCM) or (member_cipher is not None and not callable(member_cipher)):
            raise Unavailable(_LOCKED)
        if type(namespace) is not str or store.clean(namespace,200,"namespace")!=namespace:
            raise ValueError("Provide a stable workspace namespace.")
        self._workspace_cipher=cipher
        self._member_cipher=member_cipher
        self._prefix=store.compact(["studio-private-records",1,namespace]).encode()
        self._adapters=dict(adapters or {})

    def _cipher(self,actor):
        # Resolve once for this operation. Never cache across revocations or
        # substitute the workspace key when a configured lookup fails.
        if self._member_cipher is None:
            return self._workspace_cipher
        try:
            cipher=self._member_cipher(actor)
            if isinstance(cipher,AESGCM):
                return cipher
        except Exception:
            pass  # Private provider errors must not reach the caller.
        raise Unavailable(_LOCKED)

    def _seal(self,cipher,data,aad):
        nonce=token_bytes(12)
        return nonce+cipher.encrypt(nonce,data,self._prefix+aad)

    def _open(self,cipher,data,aad):
        if isinstance(data,bytes) and len(data)>=28:
            try:
                return cipher.decrypt(data[:12],data[12:],self._prefix+aad)
            except InvalidTag:
                pass
        raise Unavailable(_LOCKED)

    @staticmethod
    def _index(actor,rows):
        # Bind the actor even if a damaged inventory has lost every row.
        digest=sha256(store.compact(actor).encode())
        try:
            for slot in sorted(rows):
                row=rows[slot]
                digest.update(store.compact(row[:5]).encode())
                for sealed in row[5:]:
                    digest.update(sha256(sealed).digest())
        except (TypeError,ValueError):
            raise Unavailable(_LOCKED) from None
        return b"index:"+digest.digest()

    def _rows(self,db,actor):
        if type(actor) is not str or store.clean(actor,100,"member")!=actor:
            raise ValueError("Choose a current member.")
        store.member(db,actor)
        cipher=self._cipher(actor)
        tables=db.execute("""SELECT count(*) FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relkind IN ('r','p')
            AND c.relname IN ('org_private_records','org_private_index')""").fetchone()[0]
        if not tables:
            return cipher,{}
        if tables!=2:
            raise Unavailable(_LOCKED)
        guards=dict(db.execute("SELECT actor,seal FROM org_private_index WHERE actor IN (%s,%s)",(_WORKSPACE,actor)))
        self._open(self._workspace_cipher,guards.get(_WORKSPACE),b"workspace")
        rows={r["slot"]:r for r in db.execute(
            'SELECT * FROM org_private_records WHERE actor=%s ORDER BY slot COLLATE "C"',(actor,))}
        if rows or actor in guards:
            self._open(cipher,guards.get(actor),self._index(actor,rows))
        return cipher,rows

    def _get(self,db,actor,slot,revision,*,put=False):
        if (type(slot) is not str or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}",slot)
                or store.clean(slot,80,"slot")!=slot):
            raise ValueError("Use a stable private record ID.")
        store.integer(revision,0,2**53-1,"revision")
        cipher,rows=self._rows(db,actor)
        row=rows.get(slot)
        if (row["revision"] if row else 0)!=revision or (not put and (not row or row["kind"]=="forgotten")):
            raise store.Conflict(_STALE)
        return cipher,row,rows

    def _check_binding(self,cipher,row,binding):
        # Keep account identifiers private too, including when two members
        # use the same account. Neither a public hash nor a key hint is needed.
        aad=store.compact(row[:4]).encode()+b":account"
        if self._open(cipher,bytes.fromhex(row["binding"]),aad)!=binding:
            raise ValueError(_MISMATCH)

    def _save(self,db,actor,slot,revision,kind,binding,label,value,*,notes_only=False):
        if not db.in_transaction or not db.write:
            raise RuntimeError("Use a Studio write transaction.")
        # Current trusted writers use the coarse Workspace authority fence.
        # If a scoped caller is admitted, serialize this authenticated index
        # from first schema creation through the existing exact revision CAS.
        db.lock_scope("private-records")
        cipher,old,rows=self._get(db,actor,slot,revision,put=kind!="forgotten")
        # A note turn may create a new slot or change a live note. Only the
        # trusted store can repurpose a tombstone or remove a service binding.
        if notes_only and old and old["kind"]!="note":
            raise store.Conflict(_STALE)
        if old and "forgotten" not in (kind,old["kind"]):
            if kind!=old["kind"]:
                raise ValueError(_MISMATCH)
            if binding:
                self._check_binding(cipher,old,binding)
        header=(actor,slot,revision+1,kind)
        sealed=self._seal(cipher,binding,store.compact(header).encode()+b":account").hex() if binding else ""
        header=(*header,sealed)
        aad=store.compact(header).encode()
        fields=self._seal(cipher,label.encode(),aad+b":label"),self._seal(cipher,value,aad+b":value")
        with db.transaction():
            if not rows and not db.table_exists("org_private_records"):
                # A truly absent pair may be initialized once. A present
                # empty/damaged guard never enters here: _rows rejects it.
                db.execute(_SCHEMA)
                db.execute(_INDEX)
                db.execute("INSERT INTO org_private_index VALUES(%s,%s) ON CONFLICT(actor) DO NOTHING",
                           (_WORKSPACE,self._seal(self._workspace_cipher,b"",b"workspace")))
            rows[slot]=(*header,*fields)
            db.execute("""INSERT INTO org_private_records VALUES(%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(actor,slot) DO UPDATE SET revision=excluded.revision,kind=excluded.kind,
                binding=excluded.binding,label=excluded.label,value=excluded.value""",rows[slot])
            db.execute("""INSERT INTO org_private_index VALUES(%s,%s)
                ON CONFLICT(actor) DO UPDATE SET seal=excluded.seal""",
                       (actor,self._seal(cipher,b"",self._index(actor,rows))))
        result=dict(slot=slot,revision=revision+1)
        if kind!="forgotten":
            result.update(kind=kind,label=label)
        return result

    def put_note(self,db,actor,slot,revision,label,text,*,notes_only=False):
        text=store.clean(text,4096,"private note")
        if re.search(r"\b(?:password|passphrase|api[ _-]?key|(?:access|auth|refresh)[ _-]?token)\s*[:=]\s*\S",text,re.I):
            raise ValueError("Keep credentials out of private notes.")
        return self._save(db,actor,slot,revision,"note",None,_display(label,slot),text.encode(),
                          notes_only=notes_only)

    def put_credential(self,db,actor,slot,revision,label,binding,value):
        if type(value) is not bytes or not 1<=len(value)<=16384 or type(slot) is not str:
            raise ValueError("Provide an opaque service credential.")
        return self._save(db,actor,slot,revision,"credential",_binding(binding),_display(label,slot,value),value)

    def forget(self,db,actor,slot,revision,*,notes_only=False):
        return self._save(db,actor,slot,revision,"forgotten",None,"",b"",notes_only=notes_only)

    def list(self,db,actor,*,notes_only=False):
        cipher,rows=self._rows(db,actor)
        return [dict(slot=r["slot"],revision=r["revision"],kind=r["kind"],
                     label=self._open(cipher,r["label"],store.compact(r[:5]).encode()+b":label").decode())
                for r in rows.values() if r["kind"]!="forgotten" and (not notes_only or r["kind"]=="note")]

    def count(self,db,actor,*,notes_only=False):
        _,rows=self._rows(db,actor)
        return sum(r["kind"]!="forgotten" and (not notes_only or r["kind"]=="note") for r in rows.values())

    def read_note(self,db,actor,slot,revision):
        cipher,row,_=self._get(db,actor,slot,revision)
        if row["kind"]!="note":
            raise store.Conflict(_STALE)
        return self._open(cipher,row["value"],store.compact(row[:5]).encode()+b":value").decode()

    def use_credential(self,db,actor,slot,revision,binding):
        """Only the preconfigured local adapter may receive the opaque value."""
        cipher,row,_=self._get(db,actor,slot,revision)
        if row["kind"]!="credential":
            raise ValueError(_MISMATCH)
        self._check_binding(cipher,row,_binding(binding))
        adapter=self._adapters.get((actor,*binding))
        if adapter:
            value=self._open(cipher,row["value"],store.compact(row[:5]).encode()+b":value")
            try:
                accepted=adapter(value)
                if type(accepted) is bool:
                    return accepted
            except Exception:
                pass  # Neither the adapter's return data nor its exception is public.
        raise Unavailable("Private service operation unavailable.")


def notes_for(records,actor):
    """Bind a trusted member once. Worker callers still supply the expected actor."""
    if records is None:
        return None
    if (not isinstance(records,Records) or type(actor) is not str
            or store.clean(actor,100,"member")!=actor):
        raise Unavailable(_LOCKED)

    def checked(requested):
        if type(requested) is not str or requested!=actor:
            raise Unavailable(_LOCKED)
        return actor

    class Notes:
        # Neither the full store nor a mutable actor is part of this interface.
        __slots__=()

        def list(self,db,actor):
            return records.list(db,checked(actor),notes_only=True)

        def count(self,db,actor):
            return records.count(db,checked(actor),notes_only=True)

        def read_note(self,db,actor,slot,revision):
            return records.read_note(db,checked(actor),slot,revision)

        def put_note(self,db,actor,slot,revision,label,text):
            return records.put_note(db,checked(actor),slot,revision,label,text,notes_only=True)

        def forget(self,db,actor,slot,revision):
            return records.forget(db,checked(actor),slot,revision,notes_only=True)

    return Notes()
