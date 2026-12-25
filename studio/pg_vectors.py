"""Optional exact pgvector ranking, in the same transaction as a Studio snapshot.

Only the workspace decides visibility. Each current document has one opaque
integer link in org_vectors. All its windows live in Postgres. The existing
content/withdrawal triggers remove the link before any subsequent search.
Neither query text nor query embeddings are stored.
"""
from array import array
from contextlib import ExitStack
from functools import lru_cache
import logging
import sqlite3
import sys

LOG = logging.getLogger(__name__)
FORMAT = ":pgvector-384-v1"
PREFIX = "pgvector:"
PART = "@windows:"


class Snapshot(sqlite3.Connection):
    vectors = None


def _literal(raw):
    from .org_semantic import _similarity
    if not isinstance(raw, bytes) or len(raw) != 1536 or _similarity(raw, raw) < .999:
        raise ValueError("Expected a normalized 384 component vector.")
    # Nine significant decimal digits round-trip binary32 values.
    return "[" + ",".join(format(x, ".9g") for x in memoryview(raw).cast("f")) + "]"


def _binary(data):
    # pgvector's vector_send returns dimensions, a reserved field, then network floats.
    if len(data) != 1540 or data[:4] != b"\x01\x80\0\0":
        raise ValueError("Unexpected vector format.")
    values = array("f")
    values.frombytes(data[4:])
    if sys.byteorder == "little":
        values.byteswap()
    return values.tobytes()


def _pair(ref, doc):
    return (doc, str(ref)) if type(doc) is int and doc > 0 else None


class Store:
    def __init__(self, pg):
        self.pg = pg

    def prepare(self, db, reset):
        # Only the indexing worker installs a cache. Never create an extension
        # with the application role. The schema is owned by the DB administrator.
        self.pg.execute("CREATE SEQUENCE IF NOT EXISTS studio_vector_id AS bigint")
        self.pg.execute("""CREATE TABLE IF NOT EXISTS studio_vectors(
            doc bigint NOT NULL, family text NOT NULL, source text NOT NULL,
            model text NOT NULL, part text NOT NULL,
            embedding studio_extensions.vector(384) NOT NULL,
            PRIMARY KEY(doc,part))""")
        db.execute("CREATE TABLE IF NOT EXISTS org_vector_purge(doc INTEGER PRIMARY KEY)")
        db.execute("""CREATE TRIGGER IF NOT EXISTS org_unlink_vector AFTER DELETE ON org_vectors
            WHEN OLD.part LIKE '@windows:%' AND typeof(OLD.vector)='integer' BEGIN
              INSERT OR IGNORE INTO org_vector_purge VALUES(OLD.vector);
            END""")
        if reset:
            self.pg.execute("DELETE FROM studio_vectors")
        else:
            # A whole DB backup normally restores links and windows together.
            # Repair a partial restore before declaring any source indexed.
            self._repair(db, db.execute("SELECT family,ref,vector,model,part FROM org_vectors"))

    def _owners(self, docs=None):
        """Exact document ownership and window count, including mixed-owner cache damage."""
        saved = {}
        query = "SELECT doc,family,source,model,count(*) FROM studio_vectors"
        args = ()
        if docs is not None:
            if not docs:
                return saved
            query += " WHERE doc=ANY(%s)"
            args = (sorted(docs),)
        for doc, family, source, model, count in self.pg.execute(
                query + " GROUP BY doc,family,source,model", args):
            # A single opaque ID must never contain multiple owners or models.
            saved[doc] = None if doc in saved else (family, source, PREFIX + model, PART + str(count))
        return saved

    def _repair(self, db, links, pending=None):
        """Retain only complete, unambiguous native documents and their links."""
        links = list(links)
        saved = self._owners(None if pending is None else {row[2] for row in links})
        kept = set()
        for family, ref, doc, model, part in links:
            pair = _pair(ref, doc)
            # Native publication uses the source's own ID type. An old text
            # alias of a numeric ID would otherwise strand the pending queue.
            canonical = type(ref) is (str if family == "person" else int)
            if pair and canonical and saved.get(doc) == (family, pair[1], model, part):
                kept.add(doc)
            else:
                db.execute("DELETE FROM org_vectors WHERE family=? AND ref=? AND part=?", (family, ref, part))
        discard = (set(saved) if pending is None else pending) - kept
        if discard:
            self.pg.execute("DELETE FROM studio_vectors WHERE doc=ANY(%s)", (list(discard),))

    def publish(self, db, documents):
        if not documents:
            return
        numbers = self.pg.execute(
            "SELECT nextval('studio_vector_id') FROM generate_series(1,%s)", (len(documents),))
        windows = []
        for (doc,), (family, ref, parts) in zip(numbers, documents, strict=True):
            model = parts[0][1]
            for part, tag, vector in parts:
                if tag != model:
                    raise ValueError("Mixed vector models.")
                windows.append((doc, family, str(ref), model, part, _literal(vector)))
            # An overlapping batch or migrated format must also retire the old
            # link. SQLite REPLACE alone does not always run delete triggers.
            db.execute("DELETE FROM org_vectors WHERE family=? AND ref=?", (family, ref))
            db.execute("INSERT INTO org_vectors VALUES(?,?,?,?,?)",
                       (family, ref, PART + str(len(parts)), PREFIX + model, doc))
        with self.pg.cursor() as cursor:
            cursor.executemany("""INSERT INTO studio_vectors VALUES(
                %s,%s,%s,%s,%s,%s::studio_extensions.vector)""", windows)

    def flush(self, db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_vector_purge'").fetchone():
            return
        pending = {r[0] for r in db.execute("SELECT doc FROM org_vector_purge")}
        if pending:
            try:
                with self.pg.transaction():
                    # Removing a corrupt alias must not purge the actual owner's
                    # document. Conversely, a stale alias cannot keep an orphan.
                    db.execute("""CREATE INDEX IF NOT EXISTS org_vector_native_doc ON org_vectors(vector)
                                  WHERE typeof(vector)='integer'""")
                    # The unary + disables the purge column's integer affinity,
                    # so SQLite probes the untyped vector key for each retired ID.
                    links = db.execute("""SELECT v.family,v.ref,v.vector,v.model,v.part
                        FROM org_vector_purge p CROSS JOIN org_vectors v
                        WHERE v.vector=+p.doc AND typeof(v.vector)='integer'""")
                    self._repair(db, links, pending)
            except Exception:
                # A missing index cannot prevent a withdrawal. Unlinked vectors
                # cannot participate and the next writer retries the deletion.
                LOG.warning("Vector cleanup deferred.")
            else:
                db.execute("DELETE FROM org_vector_purge")

    def possible(self, db, family, select, args, vector, threshold):
        """Return only an unordered, overinclusive threshold set, never scores.

        Use the same conservative float32 margin as exact ranking. The caller
        repeats source screening and exact scoring before retaining any match.
        """
        model, raw = vector
        try:
            documents = {}
            for ref, _, link in db.execute(select, (PREFIX + model, *args)):
                documents.setdefault(link, set()).add(ref)
            if not documents:
                return set()
            with self.pg.transaction():
                rows = self.pg.execute("""SELECT DISTINCT doc FROM studio_vectors
                    WHERE doc=ANY(%s::bigint[]) AND model=%s AND family=%s
                    AND (embedding OPERATOR(studio_extensions.<#>) %s::studio_extensions.vector) + 0 <= %s""",
                    (list(documents), model, family, _literal(raw), -threshold + .0001)).fetchall()
                return {ref for doc, in rows for ref in documents.get(doc, ())}
        except Exception:
            # A failed prefilter never decides eligibility. Retry exact lookup
            # from a fully screened batch within the still-usable transaction.
            LOG.warning("PostgreSQL meaning prefilter unavailable. Checking references normally.")
            return None

    def best(self, db, family, select, args, vector, limit):
        """Score authorized links only, then use Studio's score and tie rules."""
        from .org_semantic import _best
        if not vector or limit <= 0:
            return {}
        model, raw = vector
        # A derived cache can have duplicate or misbound opaque links after
        # partial recovery. A typed source-table join may also admit a text
        # alias of a numeric ID. Validate the exact canonical link before the
        # document can spend any of the native ranking candidate budget.
        def current(ref, doc, marker):
            return db.execute("""SELECT 1 FROM org_vectors WHERE family=? AND ref=?
                AND typeof(ref)=? AND part=? AND model=? AND vector=? AND typeof(vector)='integer'""",
                (family, ref, "text" if family == "person" else "integer", marker, PREFIX + model, doc)).fetchone()

        candidates = {}
        for ref, marker, doc in db.execute(select, (PREFIX + model, *args)):
            if ((pair := _pair(ref, doc)) and type(ref) is (str if family == "person" else int)
                    and isinstance(marker, str) and marker.startswith(PART) and current(ref, doc, marker)):
                candidates.setdefault(pair, set()).add(marker)
        if not candidates:
            return {}

        @lru_cache(maxsize=512)
        def still_current(ref, doc, marker):
            # A fresh final recheck, not the earlier eligibility lookup.
            return current(ref, doc, marker)

        def checked(results):
            for doc, source, part, value in results:
                marker = eligible.get((doc, source))
                if marker is None:
                    continue
                ref = source if family == "person" else int(source)
                if still_current(ref, doc, marker):
                    yield ref, part, _binary(value)

        try:
            with self.pg.transaction(), ExitStack() as stack:
                owners = self._owners({doc for doc, _ in candidates})
                eligible = {}
                for (doc, source), markers in candidates.items():
                    owner = owners.get(doc)
                    # Use the same exact family/source/model/window count as
                    # cold repair. A malformed, incomplete or mixed-owner
                    # document cannot crowd out a valid weaker neighbor.
                    if owner and owner[:3] == (family, source, PREFIX + model) and owner[3] in markers:
                        eligible[doc, source] = owner[3]
                if not eligible:
                    return {}
                # No ANN index. Exact scans include only eligible documents.
                # + 0 preserves exact ranking even if a DBA adds an ANN index.
                results = self._rank(eligible, model, family, raw, limit, stack)
                return _best(checked(results), vector, limit)
        except Exception:
            # Keep the outer workspace transaction usable after a statement
            # error. Never broaden to an unfiltered or older index.
            LOG.warning("PostgreSQL meaning search unavailable. Using text search.")
            return {}

    def _rank(self, eligible, model, family, raw, limit, stack):
        # Each exact scan uses the same locked eligibility set. pgvector's
        # float32 accumulation can differ slightly from math.sumprod. Keep a
        # conservative margin on normalized vectors at both cutoffs. A large
        # set of near ties must not silently exclude the true highest score.
        docs, sources = map(list, zip(*sorted(eligible)))
        params = (_literal(raw), docs, sources, model, family)
        scored = """SELECT doc,source,part,
                (embedding OPERATOR(studio_extensions.<#>) %s::studio_extensions.vector) + 0 AS d
                FROM studio_vectors
                JOIN unnest(%s::bigint[], %s::text[]) AS authorized(doc,source) USING(doc,source)
                WHERE model=%s AND family=%s"""
        # The first read returns only IDs, part names and distances. For a
        # typical query only one window per final match needs to come back.
        leading = self.pg.execute(scored + " ORDER BY d LIMIT %s", (*params, limit * 10 + 1),
                                  binary=True).fetchall()
        if not leading:
            return []
        cutoff = -.2799
        best = {}
        for doc, source, part, distance in leading:
            if distance > cutoff:
                break
            if (doc, source) not in best:
                best[doc, source] = distance
                if len(best) == limit:
                    cutoff = min(cutoff, distance + .0001)
        if not best:
            return []
        if len(leading) > limit * 10 and leading[-1][3] <= cutoff:
            # Never truncate a band using a second rounded dot product. Even
            # float64 SQL SUM can order ties differently from math.sumprod.
            # Only bit-identical embeddings are guaranteed to tie. Keep each
            # such group's best possible windows by the original tie rules.
            # A large band of distinct vectors must not all reside in the
            # Function's memory at once. The cursor closes before the savepoint.
            cursor = stack.enter_context(self.pg.cursor("studio_vector_windows", binary=True))
            cursor.itersize = 1024
            return cursor.execute("""WITH candidates AS (""" + scored + """), ranked AS (
                SELECT v.doc,v.source,v.part,studio_extensions.vector_send(v.embedding) AS vec,
                  row_number() OVER (PARTITION BY studio_extensions.vector_send(v.embedding)
                     ORDER BY CASE WHEN %s THEN NULL ELSE v.source::bigint END DESC,
                     v.source COLLATE "C" DESC,v.part COLLATE "C" DESC) AS n
                FROM candidates c JOIN studio_vectors v USING(doc,source,part)
                WHERE c.d <= %s)
                SELECT doc,source,part,vec FROM ranked WHERE n <= %s""",
                (*params, family=="person", cutoff, limit*10))
        winners = [(doc, source, part) for doc, source, part, d in leading
                   if (doc, source) in best and d <= min(cutoff, best[doc, source] + .0001)]
        docs, sources, parts = map(list, zip(*winners))
        return self.pg.execute("""SELECT doc,source,part,studio_extensions.vector_send(embedding)
            FROM unnest(%s::bigint[], %s::text[], %s::text[]) AS targets(doc,source,part)
            JOIN studio_vectors USING(doc,source,part) WHERE family=%s AND model=%s""",
            (docs, sources, parts, family, model), binary=True).fetchall()
