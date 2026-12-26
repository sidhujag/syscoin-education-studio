"""One signed reference search uses the same fresh library scope throughout."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from re import fullmatch
from psycopg import sql
from tests.native_signed_checks import measured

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
                    with measured(db,work=work,sql=queries),patch.object(library,"_access",selected):
                        if legacy:
                            with patch.object(library,"history",previous):
                                result=original(db,*args,**kw)
                        else:
                            result=original(db,*args,**kw)
                    return result, rows(db), (len(calls), len(queries), sum(work))

                # The synthetic native workspace belongs only to this
                # sequential fixture. A rolled-back alternative must not
                # consume identity values or change any shared authority rows.
                schema,=db.execute("SELECT current_schema()").fetchone()
                self.assertTrue(fullmatch(r"test_[0-9a-f]{32}",schema))
                def catalog():
                    return list(map(tuple,db.execute("""SELECT relname,relkind FROM pg_class
                        WHERE relnamespace=current_schema()::regnamespace ORDER BY relname""")))
                relations=catalog()
                names=[name for name,kind in relations if kind=="S"]
                def sequences():
                    return {name:tuple(db.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(
                        sql.Identifier(schema,name))).fetchone()) for name in names}
                tables=[name for name,kind in relations if kind in ("r","p")]
                def all_rows():
                    return {name:tuple(r[0] for r in db.execute(sql.SQL(
                        "SELECT row_to_json(t)::text FROM {} t ORDER BY row_to_json(t)::text"
                    ).format(sql.Identifier(schema,name)))) for name in tables}
                prior=all_rows()
                identities=sequences()
                with db.transaction(force_rollback=True):
                    old,recorded,before=run(True)
                self.assertEqual(catalog(),relations)
                self.assertEqual(all_rows(),prior)
                for name,value in sequences().items():
                    if value!=identities[name]:
                        self.assertTrue(db.write and not kw.get("checking"))
                        db.execute("SELECT setval(%s::regclass,%s,%s)",
                                   (sql.Identifier(schema,name).as_string(),*identities[name]))
                self.assertEqual(sequences(),identities)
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
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                checked = compare(db, w.now, actor, agent_history.selector("Orchard", limit=3), checking=True)
                self.assertEqual(checked, topic)
                self.assertEqual(rows(db), acquired)
            with w.db(write=True) as db:
                use = db.execute("SELECT id FROM org_peer_use WHERE actor=%s AND resource='knowledge' ORDER BY id LIMIT 1",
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
