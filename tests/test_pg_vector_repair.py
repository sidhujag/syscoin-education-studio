"""Real native-cache integrity and cold/warm repair in a disposable schema."""
import os
from struct import pack
from unittest import TestCase
from unittest.mock import patch

from psycopg import IntegrityError
from psycopg.errors import InvalidTextRepresentation
from studio import org_knowledge, org_semantic as semantic, pg_vectors
from tests.native_pg_fixture import native_workspace, reopen_workspace


class NativeRepair(TestCase):
    model = "fixture-384"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, STUDIO_PGVECTOR="1"))
        self.site = self.enterContext(native_workspace("demo", now=100))
        with self.site.org_database(write=True) as db:
            self.assertIsNotNone(db.vectors, "Native repair requires disposable pgvector.")
            self.refs = [org_knowledge.remember(db, sector="engineering", member_id="auxpow",
                kind="note", title=f"Note {i}", body="body", source="Fixture", now=102)
                for i in range(1, 9)]
        self.raw = pack("=f", 1).ljust(1536, b"\0")

    def link(self, db, ref, doc, *, count=1, model=None, family="note"):
        db.execute("INSERT INTO org_vectors VALUES(%s,%s,%s,%s,%s)", (family, str(ref),
            pg_vectors.PART + str(count), pg_vectors.PREFIX + (model or self.model), doc))

    def window(self, db, doc, ref, *, part="title", family="note", model=None):
        db.execute("""INSERT INTO studio_vectors(doc,family,source,model,part,embedding)
            VALUES(%s,%s,%s,%s,%s,%s::studio_extensions.vector)""",
            (doc, family, str(ref), model or self.model, part, pg_vectors._literal(self.raw)))

    def links(self, db):
        return {int(ref): doc for ref, doc in db.execute(
            "SELECT ref,vector FROM org_vectors WHERE family='note'")}

    def pending(self, db):
        return [r["id"] for r in semantic._pending(db, "note", 50, None)]

    def docs(self, db):
        return {r[0] for r in db.execute("SELECT DISTINCT doc FROM studio_vectors")}

    def test_cold_prepare_retains_actual_owner_repairs_misbound_and_orphaned_docs(self):
        first, second, third, fourth, fifth, sixth, seventh, eighth = self.refs
        kept_other_families = {90, 91}
        with self.site.org_database(write=True) as db:
            db.vectors.prepare(db, False)
            # The native constraints prevent aliases, duplicate ownership,
            # malformed opaque IDs and orphan windows at write time.
            self.link(db, second, 12)
            self.window(db, 12, second)
            for ref, doc, error in ((first, 12, IntegrityError),
                                    ("0" + str(second), 13, IntegrityError),
                                    (second, 14, IntegrityError),
                                    (eighth, "broken", InvalidTextRepresentation)):
                with self.assertRaises(error), db.transaction():
                    self.link(db, ref, doc)
            with self.assertRaises(IntegrityError), db.transaction():
                self.window(db, 88, 999)
            # A partial backup can still retain logically mismatched windows
            # behind a valid native link. These are all legal physical rows.
            self.link(db, third, 33)
            self.window(db, 33, third, model="other")
            self.link(db, fourth, 44)
            self.window(db, 44, fourth, family="person")
            self.link(db, fifth, 55, count=2)
            self.window(db, 55, fifth)
            self.window(db, 55, eighth, part="0")
            self.link(db, sixth, 66, count=2)
            self.window(db, 66, sixth)
            self.link(db, seventh, 77)
            self.window(db, 77, seventh)
            self.link(db, "auxpow", 90, family="person")
            self.window(db, 90, "auxpow", family="person")
            self.link(db, 0, 91, family="guide")
            self.window(db, 91, 0, family="guide")

        cold = reopen_workspace(self, self.site)
        with cold.org_database(write=True) as db:
            db.vectors.prepare(db, False)
            self.assertEqual(self.links(db), {second: 12, seventh: 77})
            # Foreign ownership was rejected at insert, and repair's actual
            # cascading deletes must not remove retained canonical documents.
            self.assertEqual(self.docs(db), {12, 77} | kept_other_families)
            self.assertEqual(self.pending(db), [first, third, fourth, fifth, sixth, eighth])
            db.vectors.publish(db, [("note", ref, [("title", self.model, self.raw)])
                                   for ref in self.pending(db)])
            expected = self.links(db)
            self.assertEqual(expected[second], 12)
            self.assertEqual(expected[seventh], 77)
            self.assertEqual(set(expected), set(self.refs))
            self.assertEqual(self.docs(db), set(expected.values()) | kept_other_families)
            self.assertFalse(self.pending(db))
        with reopen_workspace(self, self.site).org_database(write=True) as db:
            db.vectors.prepare(db, False)
            self.assertEqual(self.links(db), expected)
            self.assertEqual(self.docs(db), set(expected.values()) | kept_other_families)
            self.assertFalse(self.pending(db))
