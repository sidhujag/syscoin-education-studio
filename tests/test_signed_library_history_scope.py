"""One signed reference search uses the same fresh library scope throughout."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_history, org_arrival_context as context
from studio import org_agent_library as library, org_knowledge, org_peer_resources as resources, org_store
from tests.peer_workspace import peer_workspace


def previous(db, now, actor, query, *, limit, vector, intent, checking):
    page = library.page(db, now, actor, query, limit=limit, vector=vector)
    binding = library.binding(db, now, actor)
    if not checking:
        library.record(db, now, actor, intent, page, purpose=library.PURPOSE)
    return dict(library=page, binding=binding)


class SignedLibraryScope:
    def test_current_signed_search_and_receipt_reuse(self):
        with peer_workspace(postgres=self.postgres) as w:
            actor = w.members[0]
            with w.db(write=True) as db:
                note = org_knowledge.remember(db, sector="engineering", kind="note", title="Orchard compile",
                    body="Public compiler reference.", source="Build example", now=w.now, shared=True)
                hidden = org_knowledge.remember(db, sector="engineering", kind="note", title="Orchard local",
                    body="Local observation.", source="Build example", now=w.now, shared=False)
            original = context.history
            access = library._access
            counts = []

            def rows(db):
                if resources.seats.installed(db, "org_peer_use"):
                    return [tuple(r) for r in db.execute("SELECT * FROM org_peer_use ORDER BY id")]
                return []

            def compare(db, *args, **kw):
                def run(legacy=False):
                    calls, work, queries = [], [], []
                    def selected(*a, **k):
                        calls.append(1)
                        return access(*a, **k)
                    db.set_trace_callback(lambda _: queries.append(1))
                    db.set_progress_handler(lambda: work.append(1), 100)
                    try:
                        with patch.object(library, "_access", selected):
                            if legacy:
                                with patch.object(library, "history", previous):
                                    result = original(db, *args, **kw)
                            else:
                                result = original(db, *args, **kw)
                    finally:
                        db.set_trace_callback(None)
                        db.set_progress_handler(None, 0)
                    return result, rows(db), (len(calls), len(queries), len(work))

                db.execute("SAVEPOINT prior_library")
                try:
                    old, recorded, before = run(True)
                finally:
                    db.execute("ROLLBACK TO prior_library")
                    db.execute("RELEASE prior_library")
                result, current, after = run()
                self.assertEqual((result, current), (old, recorded))
                self.assertEqual((before[0], after[0]), (2 if kw.get("checking") else 3, 1))
                self.assertLess(after[1], before[1])
                counts.append((before, after))
                return result

            def signed(query):
                with patch.object(context, "history", compare):
                    return agent_arrival.call(w.reopen(0), "history", agent_history.selector(query, limit=3),
                                              w.transport)["result"]

            exact = signed(f"knowledge:{note}")
            self.assertEqual([r["id"] for r in exact["library"]["notes"]], [note])
            with w.db() as db:
                acquired = rows(db)
                self.assertEqual(len(acquired), 2)
                binding = library.binding(db, w.now, actor)
            self.assertEqual(exact["binding"], binding)
            self.assertEqual(signed(f"knowledge:{note}"), exact)
            with w.db() as db:
                self.assertEqual(rows(db), acquired)
            topic = signed("Orchard")
            self.assertEqual([r["id"] for r in topic["library"]["notes"]], [note])
            self.assertNotIn(hidden, [r["id"] for r in topic["library"]["notes"]])
            # The recheck path remains a read, with no new usage receipts.
            with w.db() as db:
                acquired = rows(db)
                db.execute("PRAGMA query_only=ON")
                checked = compare(db, w.now, actor, agent_history.selector("Orchard", limit=3), checking=True)
                self.assertEqual(checked, topic)
                self.assertEqual(rows(db), acquired)
            with w.db(write=True) as db:
                use = db.execute("SELECT id FROM org_peer_use WHERE actor=? AND resource='knowledge' ORDER BY id LIMIT 1",
                                 (actor,)).fetchone()[0]
                resources.restrict(db, None, w.now, use, "hold", "Review the resource use")
            held = signed(f"knowledge:{note}")
            self.assertEqual(held["library"]["notes"], [])
            self.assertNotEqual(held["binding"], binding)
            with w.db(write=True) as db:
                self.assertFalse(library.page(db, w.now, actor, f"knowledge:{note}")["notes"])
                resources.restrict(db, None, w.now, use, "restore", "Review complete", restore=True)
            restored = signed(f"knowledge:{note}")
            self.assertEqual(restored["library"], exact["library"])
            self.assertNotEqual(restored["binding"], binding)
            w.share(False)
            with w.db() as db, self.assertRaises(org_store.Conflict):
                library.binding(db, w.now, actor)
            w.service.swarm.org_api_request.assert_not_called()
            self.assertEqual(len(counts), 6)
            # A tiny exact citation still saves two full placement reads.
            self.assertLess(counts[0][1][1], counts[0][0][1] - 15)


class SQLiteScope(SignedLibraryScope, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
class PostgresScope(SignedLibraryScope, TestCase):
    postgres = True
