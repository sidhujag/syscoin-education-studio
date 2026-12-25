"""Postgres vector parity during partial availability and rolling upgrades."""
from concurrent.futures import ThreadPoolExecutor
from math import hypot
import os
from struct import pack
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import org_knowledge, org_semantic as semantic
from tests import test_pg_vectors


def unit(values):
    norm = hypot(*values)
    return pack("=384f", *(x / norm for x in values))


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class Recovery(TestCase):
    def setUp(self):
        self.f = test_pg_vectors.Vectors()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def compare(self, query, encode, limit):
        f = self.f
        def top(site):
            index = f.new_index()
            index.encoder.encode = lambda texts: [(index.encoder.tag, encode(t)) for t in texts]
            index.update(site, 1200)
            with site.org_database() as db:
                vector = index.encoder.tag, query
                hits = semantic.notes(db, "n.member_id=?", ("auxpow",), vector, limit)
                return list(hits.items())
        expected = top(f.open(False))
        self.assertEqual(top(f.site), expected)
        return [key for key, _ in expected]

    def test_dense_reordered_equal_scores(self):
        # Identical Python scores. A left-to-right float64 SQL sum can break
        # the tie and exclude the most recent record before exact scoring.
        for i in range(10):
            self.f.note(f"Chart {i}", "Standard")
        newest = self.f.note("Reversed", "Reversed")
        forward = unit([2]*192 + [5]*192)
        reverse = unit([5]*192 + [2]*192)
        hits = self.compare(unit([1]*384), lambda t: reverse if t == "Reversed" else forward, 1)
        self.assertEqual(hits, [newest])

    def test_dense_threshold_and_duplicate_windows(self):
        # More distinct near misses than a single batch of the server cursor.
        with self.f.site.org_database(write=True) as db:
            for i in range(1025):
                org_knowledge.remember(db, sector="engineering", member_id="auxpow", kind="note",
                    title=f"Candidate {i}", body=f"below {i}", source="Fixture", now=102)
        edge = self.f.note("Edge", "threshold")
        first = self.f.note("First", "above")
        second = self.f.note("Second", "above " * 300)
        self.f.note("Opposite", "negative")

        def encode(text):
            if text.startswith("below "):
                return unit([.279999, int(text[6:]) * .000001, (1-.279999**2)**.5] + [0]*381)
            x = .280001 if "above" in text else .28 if text == "threshold" else -.8
            return unit([x, (1-x*x)**.5] + [0]*382)

        self.assertEqual(self.compare(unit([1] + [0]*383), encode, 4), [second, first, edge])

    def test_overlapping_publishers_and_cold_readers(self):
        f = self.f
        self.assertEqual(f.index.update(f.site), 0)
        self.assertEqual(f.rows(), 0)
        other = f.open()
        key = f.note("New arrival")
        ready = Barrier(2)
        def publish(site):
            index = f.new_index()
            encode = index.encoder.encode
            def concurrent(texts):
                ready.wait(10)
                return encode(texts)
            index.encoder.encode = concurrent
            return index.update(site)
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(list(workers.map(publish, (f.site, other))), [1, 1])
            self.assertEqual(f.rows(), 2)
            self.assertEqual(list(workers.map(f.ids, (f.site, other))), [[key], [key]])
            with other.org_database(write=True) as db:
                db.execute("UPDATE org_notes SET withdrawn_at=106 WHERE id=?", (key,))
            self.assertEqual(list(workers.map(f.ids, (f.site, other))), [[], []])
            self.assertEqual(f.rows(), 0)

    def test_cold_repair_preserves_the_native_owner_and_rebuilds_an_alias(self):
        f = self.f
        visible = f.note("Visible", "avalanche")
        owner = f.note("Private", member="rpc")
        self.assertEqual(f.index.update(f.site), 2)
        with f.site.org_database(write=True) as db:
            links = dict(db.execute("SELECT ref,vector FROM org_vectors WHERE family='note'"))
            db.execute("UPDATE org_vectors SET vector=? WHERE family='note' AND ref=?",
                       (links[owner], visible))
        self.assertEqual(f.rows(), 4)
        self.assertEqual(f.new_index().update(f.open()), 1)
        with f.site.org_database() as db:
            repaired = dict(db.execute("SELECT ref,vector FROM org_vectors WHERE family='note'"))
            self.assertEqual(repaired[owner], links[owner])
            self.assertNotIn(repaired[visible], links.values())
        self.assertEqual(f.ids(), [visible])
        self.assertEqual(f.rows(), 4)
        self.assertEqual(f.new_index().update(f.open()), 0)
        self.assertEqual(f.rows(), 4)

    def test_warm_native_worker_after_rollback(self):
        f = self.f
        first = f.note("Summit")
        self.assertEqual(f.index.update(f.site), 1)
        old = f.open(False)
        with old.org_database(write=True) as db:
            db.execute("UPDATE org_notes SET body='sleet' WHERE id=?", (first,))
        self.assertEqual(f.ids(), [])
        second = f.note("Snowfall")
        self.assertEqual(f.new_index().update(old), 2)
        self.assertEqual(f.ids(old), [second])
        # The legacy worker has drained. No documents remain pending in its
        # format, yet the surviving native worker must still rebuild once.
        self.assertEqual(f.index.update(f.site), 0)
        self.assertEqual(f.index.update(f.site), 2)
        self.assertEqual(f.ids(), [second])
        self.assertEqual(f.rows(), 4)

    def test_rollback_during_encoding_never_publishes_stale_batch(self):
        f = self.f
        key = f.note("Mountain")
        old = f.open(False)
        encode = f.index.encoder.encode
        def rollback(texts):
            with old.org_database(write=True) as db:
                db.execute("UPDATE org_notes SET body='sleet' WHERE id=?", (key,))
            self.assertEqual(f.new_index().update(old), 1)
            return encode(texts)
        with patch.object(f.index.encoder, "encode", side_effect=rollback):
            self.assertEqual(f.index.update(f.site), 0)
        self.assertEqual(f.rows(), 0)
        self.assertEqual(f.index.update(f.site), 1)
        self.assertEqual(f.ids(), [])
        self.assertEqual(f.ids(query="Mountain"), [key])


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class MissingExtension(TestCase):
    def test_missing_type_preserves_workspace_and_retries_after_recovery(self):
        import psycopg
        from tests.pg_fixture import pg_pool
        f = test_pg_vectors.Vectors()
        f.pool = self.enterContext(pg_pool())
        f.site = f.open()
        f.index = f.new_index()
        key = f.note("Summit")
        with f.pool.connection() as pg:
            schema, present = pg.execute("""SELECT current_schema(),
                to_regtype('studio_extensions.vector') IS NOT NULL""").fetchone()

        # Use our empty schema when the server has pgvector installed. Exercise
        # a real database error without modifying a shared extension or grants.
        execute = psycopg.Connection.execute
        def missing(pg, sql, *args, **kwargs):
            if present and isinstance(sql, str):
                sql = sql.replace("studio_extensions.vector(384)", schema + ".vector(384)")
            return execute(pg, sql, *args, **kwargs)

        stop = Mock()
        stop.is_set.side_effect = (False, True)
        f.index.encoder.close = Mock()
        with patch.object(psycopg.Connection, "execute", missing), self.assertLogs(semantic.LOG):
            f.index.run(f.site, stop)
        self.assertFalse(f.index.prepared)
        self.assertEqual(f.ids(query="Summit"), [key])
        self.assertEqual(f.ids(), [])
        with f.pool.connection() as pg:
            self.assertIsNone(pg.execute("SELECT to_regclass('studio_vectors')").fetchone()[0])
        if present:
            self.assertEqual(f.new_index().update(f.site), 1)
            self.assertEqual(f.ids(), [key])
