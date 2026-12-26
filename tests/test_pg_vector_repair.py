"""Exercise cold and warm native-cache repair without a database server."""
from collections import Counter
from contextlib import closing, nullcontext
import sqlite3
from struct import pack
from unittest import TestCase

from studio import org_semantic as semantic, pg_vectors


class NativeRows:
    """Only the native metadata/sequence/publish/delete contract, no network."""
    def __init__(self, windows):
        self.windows = list(windows)
        self.next_doc = 100
        self.fail_delete = False

    def execute(self, sql, params=()):
        if sql.startswith("CREATE "):
            return []
        if sql.startswith("SELECT nextval"):
            result = [(doc,) for doc in range(self.next_doc, self.next_doc + params[0])]
            self.next_doc += params[0]
            return result
        if sql.startswith("SELECT doc,"):
            rows = self.windows
            if params:
                rows = [r for r in rows if r[0] in params[0]]
            width = 1 if "doc,count(*)" in sql else 4
            if width == 4 and "GROUP BY doc,family,source,model" not in sql:
                raise AssertionError(sql)
            return [(*key, count) for key, count in Counter(r[:width] for r in rows).items()]
        if sql.startswith("DELETE FROM studio_vectors"):
            if self.fail_delete:
                raise RuntimeError("native cache unavailable")
            self.windows = [r for r in self.windows if params and r[0] not in params[0]]
            return []
        raise AssertionError(sql)

    def cursor(self):
        return nullcontext(self)

    def transaction(self):
        return nullcontext()

    def executemany(self, sql, rows):
        if not sql.startswith("INSERT INTO studio_vectors"):
            raise AssertionError(sql)
        self.windows.extend(tuple(row[:5]) for row in rows)


class NativeRepair(TestCase):
    model = "fixture-384"

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""CREATE TABLE org_notes(id INTEGER PRIMARY KEY, title TEXT,
            body TEXT, withdrawn_at INTEGER, superseded_by INTEGER);
            CREATE TABLE org_members(id TEXT PRIMARY KEY, role, personality, interests, active);
        """ + semantic.SCHEMA)
        self.db.executemany("INSERT INTO org_notes VALUES(?,?,'body',NULL,NULL)",
                            [(i, f"Note {i}") for i in range(1, 9)])

    def link(self, ref, doc, *, count=1, model=None, family="note"):
        self.db.execute("INSERT INTO org_vectors VALUES(?,?,?,?,?)", (family, ref,
            pg_vectors.PART + str(count), pg_vectors.PREFIX + (model or self.model), doc))

    def window(self, doc, ref, *, part="title", family="note", model=None):
        return doc, family, str(ref), model or self.model, part

    def links(self):
        return [tuple(r) for r in self.db.execute(
            "SELECT ref,vector FROM org_vectors WHERE family='note' ORDER BY ref")]

    def pending(self):
        return [r["id"] for r in semantic._pending(self.db, "note", 50, None)]

    def docs(self, pg):
        return {r[0] for r in pg.windows}

    def reindex(self, store):
        vector = pack("=f", 1).ljust(1536, b"\0")
        store.publish(self.db, [("note", ref, [("title", self.model, vector)])
                               for ref in self.pending()])
        store.flush(self.db)

    def test_cold_prepare_retains_actual_owner_repairs_misbound_and_orphaned_docs(self):
        pg = NativeRows([self.window(11, 1), self.window(12, 2),
            self.window(33, 3, model="other"), self.window(44, 4, family="trait"),
            self.window(55, 5), self.window(55, 8, part="0"),
            self.window(66, 6), self.window(77, 7), self.window(88, 999),
            self.window(90, "worker", family="person"), self.window(91, 0, family="guide")])
        self.link(1, 12)  # Earlier SQLite ref must not claim ref 2's document.
        self.link(2, 12)
        self.link("2", 12)  # Noncanonical alias cannot masquerade as the numeric source.
        self.link(3, 33)  # Correct source, incorrect model.
        self.link(4, 44)  # Correct source ID, incorrect family.
        self.link(5, 55, count=2)  # Mixed-source windows are not a document.
        self.link(6, 66, count=2)  # Partial cache restore.
        self.link(7, 77)
        self.link(8, "broken")  # Malformed opaque ID.
        self.link("worker", 90, family="person")
        self.link(0, 91, family="guide")
        kept_other_families = {90, 91}
        store = pg_vectors.Store(pg)
        store.prepare(self.db, False)
        self.assertEqual(self.links(), [(2, 12), (7, 77)])
        self.assertEqual(self.docs(pg), {12, 77} | kept_other_families)
        # The rejected duplicate queued doc 12 through the deletion trigger.
        # It is still correctly owned, so flushing must never delete it.
        store.flush(self.db)
        self.assertEqual(self.docs(pg), {12, 77} | kept_other_families)
        self.assertEqual(self.pending(), [1, 3, 4, 5, 6, 8])
        self.reindex(store)
        expected = self.links()
        self.assertEqual(dict(expected)[2], 12)
        self.assertEqual(dict(expected)[7], 77)
        self.assertEqual(self.docs(pg), {doc for _, doc in expected} | kept_other_families)
        self.assertFalse(self.pending())
        cold = pg_vectors.Store(pg)
        cold.prepare(self.db, False)
        cold.flush(self.db)
        self.assertEqual(self.links(), expected)
        self.assertEqual(self.docs(pg), {doc for _, doc in expected} | kept_other_families)
