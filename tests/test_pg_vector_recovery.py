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
        index = f.new_index()
        index.encoder.encode = lambda texts: [(index.encoder.tag, encode(t)) for t in texts]
        index.update(f.site, 1200)
        vector=index.encoder.tag, query
        # Exhaustive Python reference over the exact authorized source windows,
        # independent of native ranking/prefilter/cache.
        with f.site.org_database() as db:
            rows=list(db.execute("SELECT id,title,body FROM org_notes WHERE member_id=%s AND withdrawn_at IS NULL AND superseded_by IS NULL",("auxpow",)))
            expected=list(semantic._best(((r["id"],part,encode(body)) for r in rows
                for part,body in semantic._parts("note",r)),vector,limit).items())
            self.assertEqual(list(semantic.notes(db,"n.member_id=%s",("auxpow",),vector,limit).items()),expected)
        from tests.native_pg_fixture import reopen_workspace
        with patch.dict(os.environ,STUDIO_PGVECTOR="1"):
            cold=reopen_workspace(self,f.site)
        with cold.org_database() as db:
            self.assertEqual(list(semantic.notes(db,"n.member_id=%s",("auxpow",),vector,limit).items()),expected)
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
                db.execute("UPDATE org_notes SET withdrawn_at=106 WHERE id=%s", (key,))
            self.assertEqual(list(workers.map(f.ids, (f.site, other))), [[], []])
            self.assertEqual(f.rows(), 0)

    def test_cold_repair_preserves_the_native_owner_and_rebuilds_an_alias(self):
        f = self.f
        visible = f.note("Visible", "avalanche")
        owner = f.note("Private", member="rpc")
        self.assertEqual(f.index.update(f.site), 2)
        with f.site.org_database(write=True) as db:
            links = dict(db.execute("SELECT ref,vector FROM org_vectors WHERE family='note'"))
            from psycopg import IntegrityError
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_vectors SET vector=%s WHERE family='note' AND ref=%s",
                           (links[str(owner)], str(visible)))
            db.execute("DELETE FROM studio_vectors WHERE doc=%s",(links[str(visible)],))
        self.assertEqual(f.rows(), 2)
        self.assertEqual(f.new_index().update(f.open()), 1)
        with f.site.org_database() as db:
            repaired = dict(db.execute("SELECT ref,vector FROM org_vectors WHERE family='note'"))
            self.assertEqual(repaired[str(owner)], links[str(owner)])
            self.assertNotIn(repaired[str(visible)], links.values())
        self.assertEqual(f.ids(), [visible])
        self.assertEqual(f.rows(), 4)
        self.assertEqual(f.new_index().update(f.open()), 0)
        self.assertEqual(f.rows(), 4)

    def test_warm_native_worker_after_rollback(self):
        f = self.f
        first = f.note("Summit")
        self.assertEqual(f.index.update(f.site), 1)
        old = f.open()
        with old.org_database(write=True) as db:
            db.execute("UPDATE org_notes SET body='sleet' WHERE id=%s", (first,))
        self.assertEqual(f.ids(), [])
        second = f.note("Snowfall")
        rotated=f.new_index()
        rotated.encoder.tag += "-next"
        self.assertEqual(rotated.update(old), 2)
        with old.org_database() as db:
            self.assertEqual([r["id"] for r in org_knowledge.search(db,"iceberg",sector="engineering",member_id="auxpow",vector=rotated.query("iceberg"))],[second])
        # The other native format worker has drained. No documents remain pending in its
        # format, yet the surviving native worker must still rebuild once.
        self.assertEqual(f.index.update(f.site), 0)
        self.assertEqual(f.index.update(f.site), 2)
        self.assertEqual(f.ids(), [second])
        self.assertEqual(f.rows(), 4)

    def test_rollback_during_encoding_never_publishes_stale_batch(self):
        f = self.f
        key = f.note("Mountain")
        old = f.open()
        encode = f.index.encoder.encode
        published=[]
        def snapshot():
            with old.org_database() as db:
                links=list(map(tuple,db.execute("""SELECT family,ref,part,model,vector
                    FROM org_vectors WHERE family='note' AND ref=%s""",(str(key),))))
                windows=list(map(tuple,db.execute("""SELECT doc,family,source,model,part,
                    studio_extensions.vector_send(embedding) FROM studio_vectors
                    WHERE family='note' AND source=%s ORDER BY part""",(str(key),))))
                identity=tuple(db.execute("SELECT last_value,is_called FROM studio_vector_id").fetchone())
                note=tuple(db.execute("SELECT title,body FROM org_notes WHERE id=%s",(key,)).fetchone())
                return links,windows,identity,note
        def rollback(texts):
            with old.org_database(write=True) as db:
                db.execute("UPDATE org_notes SET body='sleet' WHERE id=%s", (key,))
            current=f.new_index()
            self.assertEqual(current.update(old),1)
            # The competing native worker really published the current note.
            # Independently verify both binary windows and exact link identity
            # before allowing the stale encoder to resume.
            links,windows,identity,note=snapshot()
            self.assertEqual(note,("Mountain","sleet"))
            self.assertEqual(len(links),1)
            doc=links[0][-1]
            self.assertEqual(len(windows),2)
            self.assertTrue(all(row[:4]==(doc,"note",str(key),current.encoder.tag) for row in windows))
            from studio.pg_vectors import _binary
            expected=dict(zip(("title","0"),(raw for _,raw in current.encoder.encode(list(note))),strict=True))
            self.assertEqual({row[4]:_binary(row[5]) for row in windows},expected)
            self.assertNotEqual(expected["0"],current.encoder.encode(["alpine"])[0][1])
            published.append((links,windows,identity,note))
            return encode(texts)
        with patch.object(f.index.encoder, "encode", side_effect=rollback):
            self.assertEqual(f.index.update(f.site), 0)
        self.assertEqual(len(published),1)
        self.assertEqual(snapshot(),published[0])
        self.assertEqual(f.rows(),2)
        self.assertEqual(f.index.update(f.site),0)
        self.assertEqual(snapshot(),published[0])
        self.assertEqual(f.ids(),[])
        self.assertEqual(f.ids(query="Mountain"),[key])



@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback PostgreSQL")
class MissingExtension(TestCase):
    def test_missing_type_preserves_workspace_and_retries_after_recovery(self):
        import psycopg
        from tests.pg_fixture import pg_pool
        f = test_pg_vectors.Vectors()
        f.pool = self.enterContext(pg_pool(shared=True))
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
