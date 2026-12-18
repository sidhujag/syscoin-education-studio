"""Local organization memory. The caller decides who may review and read notes.

Only explicit, reviewed writes should use 'core'. Recurrence never promotes a
note. A normal SQLite index stores normalized keywords and bilingual concepts.
Ranking uses only the visible note, so private documents cannot change the
order or score of an unrelated team's results.
"""

from contextlib import contextmanager
from hashlib import sha256
import json
import math
import re
import unicodedata


SECTORS = ("studio", "engineering", "developers", "marketing", "community")
KINDS = ("note", "lesson", "core")
MAX_TITLE, MAX_BODY, MAX_SOURCE = 125, 2500, 300
MAX_QUERY, MAX_TERMS, MAX_RESULTS, MAX_GROUPS = 2000, 32, 100, 128

SCHEMA = """
CREATE TABLE IF NOT EXISTS org_notes (
 id INTEGER PRIMARY KEY,
 sector TEXT NOT NULL CHECK (sector IN ('studio','engineering','developers','marketing','community')),
 member_id TEXT NOT NULL DEFAULT '',
 group_id TEXT NOT NULL DEFAULT '',
 kind TEXT NOT NULL CHECK (kind IN ('core','lesson','note')),
 title TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL,
 created_at REAL NOT NULL,
 shared INTEGER NOT NULL DEFAULT 0 CHECK (shared IN (0,1)),
 fingerprint TEXT NOT NULL UNIQUE,
 withdrawn_at REAL,
 superseded_by INTEGER REFERENCES org_notes(id),
 CHECK (member_id='' OR group_id=''),
 CHECK (shared=0 OR (member_id='' AND group_id='')),
 CHECK (kind!='core' OR length(source)>0),
 CHECK (superseded_by IS NULL OR (withdrawn_at IS NULL AND superseded_by!=id))
);
CREATE UNIQUE INDEX IF NOT EXISTS org_notes_successor ON org_notes(superseded_by)
 WHERE superseded_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS org_notes_recent ON org_notes(created_at DESC,id DESC)
 WHERE withdrawn_at IS NULL AND superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS org_notes_scope ON org_notes(sector,member_id,group_id,created_at DESC,id DESC)
 WHERE withdrawn_at IS NULL AND superseded_by IS NULL;
CREATE TABLE IF NOT EXISTS org_note_terms (
 term TEXT NOT NULL, note_id INTEGER NOT NULL REFERENCES org_notes(id) ON DELETE CASCADE,
 weight INTEGER NOT NULL, PRIMARY KEY(term,note_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS org_note_terms_note ON org_note_terms(note_id);
CREATE TABLE IF NOT EXISTS org_authors (
 note_id INTEGER PRIMARY KEY REFERENCES org_notes(id), author TEXT NOT NULL
);
-- Earlier revisions kept their source but lost their author. Follow only
-- missing links so an explicitly attributed revision is never overwritten.
WITH RECURSIVE missing(note_id,author) AS (
 SELECT n.superseded_by,a.author FROM org_notes n JOIN org_authors a ON a.note_id=n.id
 WHERE n.superseded_by IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM org_authors WHERE note_id=n.superseded_by)
 UNION
 SELECT n.superseded_by,m.author FROM missing m JOIN org_notes n ON n.id=m.note_id
 WHERE n.superseded_by IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM org_authors WHERE note_id=n.superseded_by)
)
INSERT OR IGNORE INTO org_authors(note_id,author) SELECT note_id,author FROM missing;
CREATE TABLE IF NOT EXISTS org_inherited_groups (
 sector TEXT NOT NULL, holder_id TEXT NOT NULL CHECK(holder_id!=''),
 group_id TEXT NOT NULL CHECK(group_id!=''),
 descendants INTEGER NOT NULL CHECK(descendants IN (0,1)),
 PRIMARY KEY (sector,holder_id,group_id)
) WITHOUT ROWID;
"""


# Match multiword aliases before individual words in the same position.
_CONCEPTS = {
    "Syscoin": ("sys", "sys coin"),
    "Syscoin Core": ("syscoind",),
    "Bitcoin": ("btc",),
    "Ethereum": ("eth",),
    "merge mining": ("auxpow", "aux pow", "merged mining", "merge mined", "merged mined",
                     "auxiliary proof of work", "mineria combinada", "mineria fusionada",
                     "minado combinado", "mineria conjunta", "prueba de trabajo auxiliar"),
    "mining": ("miner", "miners", "mineria", "minado", "mineros", "minero"),
    "proof of work": ("pow", "prueba de trabajo"),
    "ChainLocks": ("chainlock", "chain locks", "chain lock", "bloqueos de cadena", "bloqueo de cadena"),
    "finality": ("finalization", "finalidad", "finalizacion", "irreversibilidad"),
    "masternode": ("masternodes", "master node", "nodo maestro", "nodos maestros"),
    "quorum": ("quorums", "llmq", "llmqs", "long living masternode quorum"),
    "data availability": ("poda", "da", "proof of data availability", "disponibilidad de datos",
                          "prueba de disponibilidad de datos"),
    "zkSYS": ("zk sys",),
    "NEVM": ("network enhanced virtual machine",),
    "EVM": ("ethereum virtual machine", "maquina virtual de ethereum"),
    "rollup": ("rollups", "roll up"),
    "zero knowledge": ("zk", "zkp", "conocimiento cero"),
    "settlement": ("settle", "liquidacion"),
    "consensus": ("consenso",),
    "protocol": ("protocols", "protocolo", "protocolos"),
    "smart contract": ("smart contracts", "contrato inteligente", "contratos inteligentes"),
    "UTXO": ("utxos", "unspent transaction output", "salida de transaccion no gastada"),
    "sequencer": ("sequencing", "secuenciador", "secuenciadores"),
    "bridge": ("bridges", "bridging", "puente", "puentes"),
    "withdrawal": ("withdraw", "withdrawals", "retirar", "retiro", "retiros"),
    "deposit": ("deposits", "depositar", "deposito", "depositos"),
    "Pali": ("paliwallet",),
    "wallet": ("wallets", "monedero", "monederos", "cartera", "carteras", "billetera", "billeteras"),
    "recovery": ("recover", "restore", "restauracion", "recuperacion", "recuperar"),
    "seed phrase": ("recovery phrase", "mnemonic", "frase semilla", "frase de recuperacion"),
    "Blockbook": ("block book",),
    "Tanenbaum": (),
    "testnet": ("test net", "test network", "red de pruebas"),
    "mainnet": ("main net", "red principal"),
    "transaction": ("transactions", "tx", "txs", "transaccion", "transacciones"),
    "fee": ("fees", "comision", "comisiones", "tarifa", "tarifas"),
    "block": ("blocks", "bloque", "bloques"),
    "node": ("nodes", "nodo", "nodos"),
    "RPC": ("json rpc", "remote procedure call", "remote procedure calls", "llamada a procedimiento remoto"),
    "security": ("seguridad",),
    "documentation": ("docs", "documentacion"),
    "release": ("releases", "lanzamiento", "lanzamientos", "versiones"),
    "upgrade": ("upgrades", "update", "updates", "actualizacion", "actualizaciones"),
    "developer": ("developers", "desarrollador", "desarrolladores"),
    "engineering": ("ingenieria",),
    "marketing": ("mercadotecnia", "mercadeo"),
    "social media": ("social networks", "redes sociales"),
    "audience": ("audiences", "audiencia", "audiencias"),
    "community": ("comunidad", "comunidades", "communities"),
    "campaign": ("campaigns", "campana", "campanas"),
    "tutorial": ("tutorials", "guide", "guides", "guia", "guias", "tutoriales"),
    "roadmap": ("hoja de ruta",),
    "governance": ("gobernanza",),
}
_RELATED = {
    "merge mining": ("proof of work", "mining"), "ChainLocks": ("finality",),
    "Pali": ("wallet",), "Tanenbaum": ("testnet",), "zkSYS": ("rollup",),
    "seed phrase": ("recovery",), "NEVM": ("EVM",),
}
_STOP = set("""
    a an and are as at be by can could do does for from has have how i in is it me of on or our
    please show tell that the their this to us was we what when where which who why will with you
    al como con cual cuales cuando de del donde el en es esta estas esto la las lo los me o para
    por que se sobre son su sus un una y http https www com org
""".split())


def _words(text):
    normalized = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in normalized if not unicodedata.combining(c)))


_ALIASES = {tuple(_words(alias)): concept for concept, aliases in _CONCEPTS.items()
            for alias in (concept, *aliases)}
_LONGEST = max(map(len, _ALIASES))


def _terms(text, *, index=False, subphrases=False):
    words = _words(text)
    i = 0
    while i < len(words):
        for length in range(min(_LONGEST, len(words)-i), 0, -1):
            phrase = tuple(words[i:i+length])
            if phrase in _ALIASES:
                yield _ALIASES[phrase]
                if index and length > 1:
                    for word in phrase:
                        if word not in _STOP:
                            yield _ALIASES.get((word,), word)
                    # Personal recall also indexes shorter concepts occurring
                    # contiguously in this alias, in any supported language.
                    if subphrases:
                        for size in range(2, length):
                            for start in range(length-size+1):
                                if term := _ALIASES.get(phrase[start:start+size]):
                                    yield term
                i += length
                break
        else:
            word = words[i]
            if word not in _STOP and len(word) <= 64:
                yield word
            i += 1


_LOCATION = {12:"title", 8:"body", 4:"source", 2:"related concept"}


def _index(db, ident, title, body, source):
    # Each concept counts once, at its strongest location. Repetition adds no points.
    weights = {}
    for value, weight in ((title, 12), (body, 8), (source, 4)):
        for term in _terms(value, index=True):
            weights.setdefault(term, weight)
    for term in tuple(weights):
        for related in _RELATED.get(term, ()):
            weights.setdefault(related, 2)
    db.executemany("INSERT INTO org_note_terms(term,note_id,weight) VALUES(?,?,?)",
                   ((term, ident, weight) for term, weight in weights.items()))


def _identity(value):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"[\w.:-]{1,128}", value):
        raise ValueError("Invalid member or manager ID.")
    return value


def _time(value):
    if type(value) not in (int, float) or not 0 <= value < 2**63 or not math.isfinite(value):
        raise ValueError("Use a Unix timestamp for this change.")
    return value


def _field(value, label, maximum, *, optional=False):
    if not isinstance(value, str) or len(value)>maximum or "\0" in value or not (optional or value.strip()):
        raise ValueError(f"Enter a valid {label} of at most {maximum} characters.")
    return value.strip()


def _content(sector, member_id, group_id, kind, title, body, source, shared):
    if sector not in SECTORS or kind not in KINDS:
        raise ValueError("Choose an existing sector and memory kind.")
    member_id, group_id = _identity(member_id), _identity(group_id)
    if type(shared) is not bool or bool(member_id) + bool(group_id) + shared > 1:
        raise ValueError("Choose only one audience for this memory.")
    title = _field(title, "title", MAX_TITLE)
    body = _field(body, "memory", MAX_BODY)
    source = _field(source, "source", MAX_SOURCE, optional=kind!="core")
    fields = (sector, member_id, group_id, kind, title, body, source, shared)
    return (*fields, sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest())


@contextmanager
def _write(db):
    """Protect a multi-statement edit without committing any caller-owned work."""
    nested = db.in_transaction
    if nested:
        db.execute("SAVEPOINT org_knowledge_write")
    else:
        db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK TO org_knowledge_write" if nested else "ROLLBACK")
        raise
    finally:
        if nested and db.in_transaction:
            db.execute("RELEASE org_knowledge_write")


def _insert(db, content, now):
    cursor = db.execute("""INSERT INTO org_notes
        (sector,member_id,group_id,kind,title,body,source,shared,fingerprint,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING""", (*content, now))
    if cursor.rowcount:
        _index(db, cursor.lastrowid, *content[4:7])
        return cursor.lastrowid
    return db.execute("SELECT id FROM org_notes WHERE fingerprint=?", (content[-1],)).fetchone()[0]


def remember(db, *, sector, member_id="", group_id="", kind, title, body, source, now, shared=False):
    """Return a stable integer ID. A retry cannot reactivate retired material."""
    now = _time(now)
    content = _content(sector, member_id, group_id, kind, title, body, source, shared)
    with _write(db):
        return _insert(db, content, now)


def _existing(db, note_id):
    if type(note_id) is not int or not 0 < note_id < 2**63:
        raise ValueError("Choose an existing memory.")
    row = db.execute("""SELECT sector,member_id,group_id,kind,shared,created_at,
                               withdrawn_at,superseded_by,fingerprint FROM org_notes WHERE id=?""",
                     (note_id,)).fetchone()
    if not row:
        raise ValueError("Choose an existing memory.")
    return row


def install_inputs(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_note_inputs(
          source INTEGER REFERENCES org_notes(id), result INTEGER REFERENCES org_notes(id),
          PRIMARY KEY(source,result)) WITHOUT ROWID""")


def depends_on(db, note, sources):
    """Track derived results so withdrawing their source removes stale answers too."""
    if not sources:
        return
    install_inputs(db)
    db.executemany("INSERT OR IGNORE INTO org_note_inputs VALUES(?,?)",
                   ((key,note) for key in sources if key!=note))


# Follow only current derivatives. A manual correction has a new ID. The
# source is a fixed SELECT supplied by the writer or its invalidation trigger.
DEPENDENTS = """WITH RECURSIVE stale(id) AS (
    {source} UNION SELECT i.result FROM stale s JOIN org_note_inputs i ON s.id=i.source
    JOIN org_notes n ON n.id=i.result WHERE n.superseded_by IS NULL AND n.withdrawn_at IS NULL
    ) SELECT id FROM stale"""


def _invalidate(db, note, now):
    db.execute("DELETE FROM org_note_terms WHERE note_id=?", (note,))
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_note_inputs'").fetchone():
        return
    linked=DEPENDENTS.format(source="SELECT ?")
    db.execute(f"UPDATE org_notes SET withdrawn_at=? WHERE id IN ({linked}) AND id!=?",(now,note,note))
    db.execute("""DELETE FROM org_note_terms WHERE note_id IN
               (SELECT id FROM org_notes WHERE withdrawn_at=?)""",(now,))


def supersede(db, note_id, *, title, body, source, now):
    """Replace exactly this revision, keeping its audience and review class."""
    return supersede_batch(db, {note_id:(title,body,source)}, now=now)[note_id]


def supersede_batch(db, changes, *, now):
    """Link simultaneous revisions before invalidating their older derivatives."""
    now = _time(now)
    replaced = {}
    with _write(db):
        for note_id,(title,body,source) in changes.items():
            sector, member, group, kind, shared, created, withdrawn, successor, old = _existing(db, note_id)
            content = _content(sector, member, group, kind, title, body, source, bool(shared))
            if successor and _existing(db, successor)[-1] == content[-1]:
                replaced[note_id] = successor
                continue
            if successor or withdrawn is not None or now < created:
                raise ValueError("This memory changed. Refresh before replacing it.")
            if content[-1] == old:
                replaced[note_id] = note_id
                continue
            if db.execute("SELECT 1 FROM org_notes WHERE fingerprint=?", (content[-1],)).fetchone():
                raise ValueError("That revision already exists. Check its history.")
            replacement = _insert(db, content, now)
            db.execute("""INSERT INTO org_authors(note_id,author)
                          SELECT ?,author FROM org_authors WHERE note_id=?""", (replacement, note_id))
            db.execute("UPDATE org_notes SET superseded_by=? WHERE id=?", (replacement, note_id))
            replaced[note_id] = replacement
        for prior, successor in replaced.items():
            if prior != successor:
                _invalidate(db,prior,now)
    return replaced


def withdraw(db, note_id, *, now):
    """Retain provenance but remove the selected memory from every search."""
    now = _time(now)
    with _write(db):
        *_, created, withdrawn, successor, _ = _existing(db, note_id)
        if successor or now < created:
            raise ValueError("This memory changed. Refresh before withdrawing it.")
        if withdrawn is not None:
            return False
        db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?", (now, note_id))
        _invalidate(db,note_id,now)
        return True


def _scope(sector, member_id, group_ids, member_only, only_scope):
    member = _identity(member_id)
    if not isinstance(group_ids, (list, tuple, set, frozenset)) or len(group_ids)>MAX_GROUPS:
        raise ValueError("Supply a bounded list of manager IDs.")
    groups = tuple(_identity(g) for g in group_ids)
    if "" in groups or type(member_only) is not bool:
        raise ValueError("Specify a valid member and manager scope.")
    if only_scope not in ("", "personal", "team", "sector", "shared", "lessons", "conversation"):
        raise ValueError("Choose a valid memory audience.")
    if member_only:
        if only_scope not in ("", "personal"):
            raise ValueError("Conflicting memory audiences.")
        only_scope = "personal"
    if sector is None and not (member or groups or only_scope):
        return "1", ()
    if only_scope == "shared" and (sector is None or sector in SECTORS):
        return "n.shared=1", ()
    if sector not in SECTORS:
        raise ValueError("Specify the member's sector.")
    if only_scope in ("lessons", "conversation"):
        # A member can draw on their own lessons. Raw transcripts and work logs
        # are observations, separate from learned core beliefs and lessons.
        if not member:
            raise ValueError("Choose a member to recall their lessons.")
        own = """(n.sector=? AND n.member_id=? AND n.kind IN ('core','lesson')
            AND EXISTS(SELECT 1 FROM org_authors a WHERE a.note_id=n.id AND a.author=n.member_id))"""
        return ("(n.shared=1 OR "+own+")" if only_scope=="conversation" else own), (sector,member)
    if only_scope == "personal":
        if not member:
            raise ValueError("Choose a member to see personal memories.")
        return "n.sector=? AND n.member_id=?", (sector, member)
    if only_scope == "sector":
        return "n.sector=? AND n.member_id='' AND n.group_id='' AND n.shared=0", (sector,)
    # A retired manager's notes stay on one shelf. The new custodian may read
    # them personally. Only branches that used to report to the retired
    # manager also get access through their ordinary chain of managers.
    team, team_args = [], []
    if groups:
        marks = ",".join("?" for _ in groups)
        team.append(f"n.group_id IN ({marks})")
        team.append(f"""n.group_id IN (SELECT group_id FROM org_inherited_groups
                        WHERE sector=? AND holder_id IN ({marks}) AND descendants=1)""")
        team_args.extend((*groups, sector, *groups))
    if member:
        team.append("""n.group_id IN (SELECT group_id FROM org_inherited_groups
                       WHERE sector=? AND holder_id=?)""")
        team_args.extend((sector, member))
    # The coordinator has a separate sector. Only the explicit team lesson
    # reaches the leads, never private reflections or owner-supplied notes.
    leads = (" OR (n.sector='studio' AND n.group_id='coordinator' AND n.kind='lesson'"
             " AND n.source='Team review')" if "coordinator" in groups and sector!="studio" else "")
    if only_scope == "team":
        if not groups:
            raise ValueError("Choose a manager to see team memories.")
        return f"((n.sector=? AND ({' OR '.join(team)})){leads})", (sector, *team_args)
    allowed = ["(n.member_id='' AND n.group_id='')"]
    params = [sector]
    if member:
        allowed.append("n.member_id=?")
        params.append(member)
    allowed.extend(team)
    params.extend(team_args)
    return f"(n.shared=1 OR (n.sector=? AND ({' OR '.join(allowed)})){leads})", params


_FIELDS = ("id","sector","member_id","group_id","kind","title","body","source","created_at","shared")
_SELECT = ",".join(f"n.{field}" for field in _FIELDS)


def visible(db, keys, *, sector, member_id, group_ids):
    """Recheck saved references against the current reporting line and current versions."""
    if not keys:
        return True
    scope, args = _scope(sector, member_id, group_ids, False, "")
    found = db.execute(f"""SELECT count(*) FROM org_notes n WHERE {scope}
        AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL
        AND n.id IN (SELECT value FROM json_each(?))""", (*args,json.dumps(sorted(keys)))).fetchone()[0]
    return found == len(set(keys))


def search(db, query, *, sector=None, member_id=None, group_ids=(), member_only=False,
           only_scope="", kind=None, limit=12, vector=None, ids=None, own_notes=None):
    """Search only the supplied audience. An entirely unscoped search is owner-only.

    Empty searches return newest first. Otherwise sum title/body/source/related
    weights (12/8/4/2) once per concept, add 2 for core or 1 for a lesson, and
    break ties by newest revision. Blend the strongest visible semantic matches
    with the broad lexical shortlist before applying the caller's limit.
    """
    scope, args = _scope(sector, member_id, group_ids, member_only, only_scope)
    if kind is not None:
        if kind not in KINDS:
            raise ValueError("Choose a memory kind.")
        scope += " AND n.kind=?"
        args = (*args, kind)
    if not isinstance(query, str) or type(limit) is not int or limit < 0:
        raise ValueError("Use a text query and a nonnegative result limit.")
    limit = min(limit, MAX_RESULTS)
    active = f"n.withdrawn_at IS NULL AND n.superseded_by IS NULL AND {scope}"
    if ids is not None:
        if (not isinstance(ids,(tuple,list)) or len(ids)>MAX_RESULTS
                or any(type(v) is not int or not 1<=v<2**63 for v in ids)):
            raise ValueError("Choose a bounded set of memory IDs.")
        active += " AND n.id IN (SELECT value FROM json_each(?))"
        args = (*args,json.dumps(ids))
    # A grouped Meet fragment can be half a number or a negation. Members
    # recall it only through the complete, visibility-checked spoken view.
    if member_id and db.execute("SELECT 1 FROM sqlite_master WHERE name='org_meet_parts'").fetchone():
        active += " AND NOT EXISTS(SELECT 1 FROM org_meet_parts p WHERE p.note=n.id)"
    if own_notes is not None and member_id:
        from . import org_spoken
        if org_spoken.installed(db):
            # Apply the same window before both lexical and semantic ranking.
            active += f""" AND NOT EXISTS (SELECT 1 FROM org_spoken s JOIN org_calls c ON c.id=s.call
                WHERE s.note=n.id AND c.actor=? AND NOT {org_spoken.REPLY_WINDOW})"""
            args = (*args,member_id,own_notes,own_notes)
    sample = query[:MAX_QUERY]
    if not limit:
        return []
    similar = {}
    if not sample.strip() and len(query)<=MAX_QUERY:
        rows = db.execute(f"""SELECT {_SELECT}, 0, '' FROM org_notes n WHERE {active}
                              ORDER BY n.created_at DESC,n.id DESC LIMIT ?""", (*args, limit))
    else:
        terms = list(dict.fromkeys(_terms(sample)))[:MAX_TERMS]
        breadth = max(30,2*limit) if vector else limit
        if vector:
            from . import org_semantic
            similar = org_semantic.notes(db,active,args,vector,breadth)
        if not terms and not similar:
            return []
        # Don't return every Syscoin note for a more specific project question.
        if len(terms)>1 and "Syscoin" in terms:
            terms.remove("Syscoin")
        marks = ",".join("?" for _ in terms) or "NULL"
        rows = list(db.execute(f"""
            WITH ranked AS (
              SELECT t.note_id, sum(t.weight) + CASE n.kind WHEN 'core' THEN 2 WHEN 'lesson' THEN 1 ELSE 0 END AS score,
                     group_concat(t.term || ':' || t.weight, '|') AS hits, n.created_at
              FROM org_note_terms t CROSS JOIN org_notes n ON n.id=t.note_id
              WHERE t.term IN ({marks}) AND {active}
              GROUP BY t.note_id ORDER BY score DESC,n.created_at DESC,t.note_id DESC LIMIT ?
            )
            SELECT {_SELECT},r.score,r.hits FROM ranked r JOIN org_notes n ON n.id=r.note_id
            ORDER BY r.score DESC,r.created_at DESC,r.note_id DESC""", (*terms, *args, breadth)))
        extras = set(similar).difference(row[0] for row in rows)
        if extras:
            marks = ",".join("?" for _ in extras)
            rows.extend(db.execute(f"""SELECT {_SELECT},0,'' FROM org_notes n
                        WHERE n.id IN ({marks}) AND {active}""", (*extras,*args)))
    results = []
    for row in rows:
        result = dict(zip(_FIELDS, row))
        result["shared"] = bool(result["shared"])
        score, hits = row[-2:]
        matches = []
        if hits:
            for hit in sorted(hits.split("|")):
                term, weight = hit.split(":")
                matches.append(f"{term} ({_LOCATION[int(weight)]} +{weight})")
        reason = "Matched " + ", ".join(matches) + "." if matches else "Newest first."
        if hits and result["kind"] != "note":
            reason += " Reviewed core memory +2." if result["kind"]=="core" else " Saved lesson +1."
        match = similar.get(result["id"])
        if match:
            similarity,part = match
            # A strong paraphrase can beat one incidental keyword, while
            # multiple exact terms still count for technical identifiers.
            score += round(26*similarity)
            if not hits:
                score += 2 if result["kind"]=="core" else int(result["kind"]=="lesson")
            reason = "Similar meaning." + (" " + reason if hits else "")
            result["match_offset"] = int(part) if part.isdigit() else 0
        results.append({**result, "score":score, "reason":reason})
    if similar:
        results.sort(key=lambda r:(r["score"],r["created_at"],r["id"]),reverse=True)
    return results[:limit]
