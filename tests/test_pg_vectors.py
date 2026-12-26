"""Worker-indexed Studio memory over a fresh, restricted disposable Postgres schema."""
import os
from struct import pack
from psycopg import Error, IntegrityError
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_knowledge as knowledge, org_semantic as semantic, pg_workspace
from tests import seeded_roster


class Encoder:
    tag = "fixed-multilingual-384"

    def encode(self, texts, *, query=False):
        def item(text):
            x = 1 if query or "alpine" in text else .6 if "avalanche" in text else 0
            return self.tag, pack("<ff", x, (1 - x*x)**.5).ljust(1536, b"\0")
        return [item(text) for text in texts]


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class Vectors(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool(shared=True))
        with self.pool.connection() as pg:
            if not pg.execute("SELECT to_regtype('studio_extensions.vector') IS NOT NULL").fetchone()[0]:
                self.skipTest("Requires studio_extensions.vector")
        self.site = self.open()
        self.index = self.new_index()

    def open(self, native=True):
        with seeded_roster.workspace(), patch.dict(os.environ, STUDIO_PGVECTOR=str(int(native))):
            if getattr(self,"site",None) is not None:
                from tests.native_pg_fixture import reopen_workspace
                return reopen_workspace(self,self.site)
            return pg_workspace.Workspace(self.pool, None)

    def new_index(self):
        index = semantic.Index(Encoder())
        index.families = ("note",)
        return index

    def note(self, title, body="alpine", member="auxpow"):
        with self.site.org_database(write=True) as db:
            return knowledge.remember(db, sector="engineering", member_id=member, kind="note",
                                      title=title, body=body, source="Fixture", now=102)

    def ids(self, path=None, query="iceberg", **opts):
        with (path or self.site).org_database() as db:
            return [row["id"] for row in knowledge.search(db, query, sector="engineering",
                    member_id="auxpow", vector=self.index.query(query), **opts)]

    def rows(self):
        with self.pool.connection() as pg:
            return pg.execute("SELECT count(*) FROM studio_vectors").fetchone()[0]

    def test_eligible_before_shortlist_and_stable_numeric_ties(self):
        visible = [self.note(f"Glacier {i}", "avalanche") for i in range(13)]
        # Signed eligibility precedes the exact native ranking.
        for i in range(12):
            self.note(f"Private {i}", member="rpc")
        self.assertEqual(self.index.update(self.site, 100), 25)
        with self.site.org_database() as db:
            pred = "n.member_id=%s AND n.withdrawn_at IS NULL"
            hits = semantic.notes(db, pred, ("auxpow",), self.index.query("iceberg"), 2)
            self.assertEqual(list(hits), visible[-1:-3:-1])
            self.assertEqual(db.execute("SELECT count(*) FROM org_vectors").fetchone()[0], 25)
        self.assertEqual(self.rows(), 50)
        self.assertEqual(self.ids(ids=[visible[0],visible[-1]]), [visible[-1],visible[0]])

    def test_uncapped_threshold_candidates_and_recovery(self):
        visible = [self.note(f"Glacier {i}", "avalanche") for i in range(13)]
        no_match = self.note("Ordinary", "ordinary")
        hidden = self.note("Private", member="rpc")
        self.index.update(self.site, 100)
        query = self.index.query("iceberg")
        pred = "n.member_id=%s AND n.withdrawn_at IS NULL"
        with self.site.org_database() as db:
            self.assertEqual(semantic.possible_notes(db, pred, ("auxpow",), query), set(visible))
            self.assertNotIn(hidden, semantic.possible_notes(db, pred, ("auxpow",), query))
            self.assertNotIn(no_match, semantic.possible_notes(db, pred, ("auxpow",), query))
        with self.pool.connection() as pg:
            pg.execute("ALTER TABLE studio_vectors RENAME TO temporarily_off")
        try:
            with self.site.org_database() as db:
                self.assertIsNone(semantic.possible_notes(db, pred, ("auxpow",), query))
                self.assertEqual(semantic.notes(db, pred, ("auxpow",), query, 2), {})
                self.assertEqual(db.execute("SELECT 1").fetchone()[0], 1)
        finally:
            with self.pool.connection() as pg:
                pg.execute("ALTER TABLE temporarily_off RENAME TO studio_vectors")
        with self.site.org_database() as db:
            self.assertEqual(semantic.possible_notes(db, pred, ("auxpow",), query), set(visible))

    def test_partial_cache_duplicate_link_cannot_rank_another_source(self):
        visible = self.note("Visible weak result", "avalanche")
        changed = self.note("Misbound visible cache", "ordinary")
        malformed = self.note("Malformed visible cache", "ordinary")
        hidden = self.note("Private high result", "alpine", member="rpc")
        self.index.update(self.site, 100)
        query = self.index.query("iceberg")
        # The native schema prevents misbinding or nonnumeric document IDs
        # before optional ranking can see them.
        with self.site.org_database(write=True) as db:
            doc,=db.execute("SELECT vector FROM org_vectors WHERE family='note' AND ref=%s",(str(hidden),)).fetchone()
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_vectors SET vector=%s WHERE family='note' AND ref=%s",(doc,str(changed)))
            with self.assertRaises(Error),db.transaction():
                db.execute("UPDATE org_vectors SET vector='not-a-bigint' WHERE family='note' AND ref=%s",(str(malformed),))
        with self.site.org_database() as db:
            pred = "n.member_id=%s AND n.withdrawn_at IS NULL"
            hits = semantic.notes(db, pred, ("auxpow",), query, 1)
            self.assertEqual(list(hits), [visible])
            self.assertEqual(semantic.notes(db, "n.id=%s", (changed,), query, 2), {})
            self.assertNotIn(hidden, hits)
        self.assertEqual(self.ids(), [visible])

    def test_invalid_native_link_marker_or_ref_cannot_displace_valid_neighbor(self):
        weak = self.note("Valid weak neighbor", "avalanche")
        damaged = self.note("Damaged high match", "alpine")
        self.index.update(self.site, 100)
        query = self.index.query("iceberg")
        pred = "n.member_id=%s AND n.withdrawn_at IS NULL"
        with self.site.org_database() as db:
            marker, doc = db.execute("SELECT part,vector FROM org_vectors WHERE family='note' AND ref=%s", (str(damaged),)).fetchone()
            self.assertEqual(marker, "@windows:2")
            self.assertEqual(list(semantic.notes(db, pred, ("auxpow",), query, 1)), [damaged])
        for ref, part in ((str(damaged), "restored-bad-marker"), (str(damaged), "@windows:02"),
                          (str(damaged), "@windows:1")):
            with self.subTest(ref=ref, part=part):
                with self.site.org_database(write=True) as db:
                    db.execute("UPDATE org_vectors SET ref=%s,part=%s WHERE family='note' AND vector=%s", (ref, part, doc))
                with self.site.org_database() as db:
                    hits = semantic.notes(db, pred, ("auxpow",), query, 1)
                    self.assertEqual(list(hits), [weak])
                    self.assertAlmostEqual(hits[weak][0], .6, places=5)
                self.assertEqual(self.ids(limit=1), [weak])
        with self.site.org_database(write=True) as db:
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_vectors SET ref=%s WHERE vector=%s",("0"+str(damaged),doc))
        # Reinstating the exact original link restores the original ranking.
        with self.site.org_database(write=True) as db:
            db.execute("UPDATE org_vectors SET ref=%s,part=%s WHERE family='note' AND vector=%s", (str(damaged), marker, doc))
        with self.site.org_database() as db:
            self.assertEqual(list(semantic.notes(db, pred, ("auxpow",), query, 1)), [damaged])

    def test_incomplete_or_mixed_native_document_cannot_displace_valid_neighbor(self):
        weak = self.note("Valid weak neighbor", "avalanche")
        damaged = self.note("Damaged high match", "alpine")
        self.index.update(self.site, 100)
        query = self.index.query("iceberg")
        pred = "n.member_id=%s AND n.withdrawn_at IS NULL"
        with self.site.org_database() as db:
            doc, = db.execute("SELECT vector FROM org_vectors WHERE family='note' AND ref=%s", (str(damaged),)).fetchone()
        model = self.index.encoder.tag
        # The strong body window remains. A mixed owner, family or model
        # makes the whole opaque document ineligible *before* top-k ranking.
        for family, source, tag in (("note", str(weak), model), ("guide", str(damaged), model),
                                    ("note", str(damaged), "different-model")):
            with self.subTest(family=family, source=source, tag=tag):
                with self.pool.connection() as pg:
                    pg.execute("UPDATE studio_vectors SET family=%s,source=%s,model=%s WHERE doc=%s AND part='title'",
                               (family, source, tag, doc))
                with self.site.org_database() as db:
                    self.assertEqual(list(semantic.notes(db, pred, ("auxpow",), query, 1)), [weak])
        # A partial restore with one missing native window also fails the
        # original canonical part-count marker until repaired by the indexer.
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_vectors WHERE doc=%s AND part='title'", (doc,))
        with self.site.org_database() as db:
            self.assertEqual(list(semantic.notes(db, pred, ("auxpow",), query, 1)), [weak])
        self.assertEqual(self.new_index().update(self.open()), 1)
        with self.site.org_database() as db:
            self.assertEqual(list(semantic.notes(db, pred, ("auxpow",), query, 1)), [damaged])

    def test_optional_disabled_never_creates_alternate_embedding_storage(self):
        disabled=self.open(False)
        first=self.note("Old")
        self.assertEqual(self.new_index().update(disabled),0)
        self.assertEqual(self.ids(disabled),[])
        self.assertEqual(self.index.update(self.site),1)
        self.assertEqual(self.ids(self.open()),[first])
        second=self.note("New")
        self.assertEqual(self.index.update(self.site),1)
        self.assertEqual(self.ids(disabled),[])
        self.assertEqual(self.new_index().update(disabled),0)
        self.assertEqual(self.new_index().update(self.site),0)
        self.assertEqual(self.rows(),4)
        self.assertEqual(self.ids(),[second,first])

    def test_rolled_back_publication_and_durable_withdrawal(self):
        key = self.note("Summit")
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with self.pool.connection():
                self.assertEqual(self.index.update(self.site), 1)
                self.assertEqual(self.ids(), [key])
                raise RuntimeError("cancel")
        self.assertEqual(self.ids(), [])
        self.index = self.new_index()
        self.index.update(self.site)
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with self.pool.connection():
                with self.site.org_database(write=True) as db:
                    db.execute("UPDATE org_notes SET withdrawn_at=104 WHERE id=%s", (key,))
                self.assertEqual(self.rows(), 0)
                raise RuntimeError("cancel")
        self.assertEqual(self.rows(), 2)
        self.assertEqual(self.ids(self.open()), [key])
        with self.site.org_database(write=True) as db:
            db.execute("UPDATE org_notes SET withdrawn_at=105 WHERE id=%s", (key,))
        self.assertEqual(self.rows(), 0)
        self.assertEqual(self.ids(self.open()), [])

    def test_changed_source_while_encoding_and_cold_model_replacement(self):
        key = self.note("Glacier")
        encode = self.index.encoder.encode
        def interrupt(texts):
            with self.site.org_database(write=True) as db:
                db.execute("UPDATE org_notes SET body='sleet' WHERE id=%s", (key,))
            return encode(texts)
        with patch.object(self.index.encoder, "encode", side_effect=interrupt):
            self.assertEqual(self.index.update(self.site), 0)
        self.assertEqual(self.rows(), 0)
        self.assertEqual(self.index.update(self.site), 1)
        self.assertEqual(self.ids(), [])
        self.note("New")
        newer = self.new_index()
        newer.encoder.tag = "newer"
        self.assertEqual(newer.update(self.site), 2)
        self.assertEqual(self.ids(), [])
        self.index = newer
        self.assertEqual(len(self.ids()), 1)

    def test_missing_relation_keeps_lexical_read_and_withdrawal_usable(self):
        key = self.note("Summit")
        self.index.update(self.site)
        with self.pool.connection() as pg:
            pg.execute("ALTER TABLE studio_vectors RENAME TO temporarily_off")
        self.assertEqual(self.ids(query="Summit"), [key])
        self.assertEqual(self.ids(), [])
        with self.site.org_database(write=True) as db:
            db.execute("UPDATE org_notes SET withdrawn_at=123")
        with self.pool.connection() as pg:
            pg.execute("ALTER TABLE temporarily_off RENAME TO studio_vectors")
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.new_index().update(self.open()), 0)
        self.assertEqual(self.rows(), 0)

    def test_long_windows_survive_restart_and_partial_index_loss(self):
        key = self.note("Peak", "frozen "*145 + "alpine")
        self.assertEqual(self.index.update(self.site), 1)
        parts = self.rows()
        self.assertGreater(parts, 3)
        self.assertEqual(self.ids(), [key])
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_vectors WHERE part NOT IN ('title','0')")
        self.assertEqual(self.new_index().update(self.open()), 1)
        self.assertEqual(self.rows(), parts)
        self.assertEqual(self.ids(), [key])
