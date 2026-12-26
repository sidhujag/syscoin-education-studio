"""Keep signed Library/Find authority while reusing one current placement."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_native, org_agent_history, org_agent_library as library
from studio import org_apps, org_knowledge, org_peer_resources as resources, org_store
from tests import test_peer_records


def _previous_access(db, now, actor):
    """The former two independent current-scope checks in one transaction."""
    org_agent_history._placement(db, now, actor)
    scope = resources._scope(db, now, actor)
    live = scope if scope and scope.direction else None
    return scope, {key: resources._token(db, live, key) for key in ("knowledge", "tools")}


class ScopeChecks:
    def setUp(self):
        fixture = self.fixture = test_peer_records.SignedRecords()
        self.addCleanup(fixture.doCleanups)
        fixture.start()
        self.w = w = fixture.w
        self.actor, self.colleague = w.members
        w.service.apps = w.service.swarm.org_apps = org_apps.Hub(native=(
            app_native.App("studio.fixture", "Fixture", "Test", lambda ctx: iter(())),))
        w.service.swarm.org_index = object()
        self.client = agent_apps.Client(fixture.a.agent, w.transport)

    def test_reuses_the_validated_placement_and_preserves_inactive_history(self):
        w, actor = self.w, self.actor
        with w.db() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            placements = []
            original = org_agent_history._placement_scope

            def validate(*args, **kwargs):
                result = original(*args, **kwargs)
                placements.append(result[1])
                return result

            with patch.object(org_agent_history, "_placement_scope", validate):
                scope, grants = library._access(db, w.now, actor)
            self.assertEqual(len(placements), 1)
            self.assertIs(scope, placements[0])
            self.assertEqual(grants, _previous_access(db, w.now, actor)[1])
            self.assertTrue(grants["knowledge"] and grants["tools"])
        # A legacy workspace can still validate the independent placement
        # even when its assembly does not provide shared resources.
        with w.db(write=True) as db:
            db.execute("UPDATE org_assembly SET state='held' WHERE batch=%s", (w.batch,))
        with w.db() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(library._access(db, w.now, actor), (None, {"knowledge": None, "tools": None}))
            self.assertEqual(library._access(db, w.now, actor), _previous_access(db, w.now, actor))

    def test_signed_find_retains_exact_results_and_current_permission(self):
        w, actor = self.w, self.actor
        with w.db(write=True) as db:
            notes = [org_knowledge.remember(db, sector="engineering", title=f"Orchard report {i}",
                       body="Public build reference.", kind="note", source="Build example", now=w.now,
                       shared=True) for i in range(15)]
            org_knowledge.remember(db, sector="engineering", title="Orchard report private",
                body="This observation is local.", kind="note", source="Build example", now=w.now, shared=False)

        def compare(query, kinds, cursor=0):
            with patch.object(library, "_access", _previous_access):
                prior = self.client.discover(query, kinds=kinds, cursor=cursor)
            current = self.client.discover(query, kinds=kinds, cursor=cursor)
            self.assertEqual(current, prior)
            return current

        def browse():
            first = compare("Orchard", ["note"])
            self.assertEqual(len(first["items"]), 12)
            self.assertIsNotNone(first["next"])
            second = compare("Orchard", ["note"], first["next"])
            self.assertEqual({r["id"] for r in first["items"] + second["items"]},
                             {f"knowledge:{id}" for id in notes})
            self.assertEqual(len(second["items"]), 3)

        browse()
        self.assertTrue(compare(self.colleague, ["person"])["items"])
        with w.db() as db:
            old_binding = library.binding(db, w.now, actor)
            use = db.execute("SELECT id FROM org_peer_use WHERE actor=%s AND resource='knowledge' ORDER BY id DESC LIMIT 1",
                             (actor,)).fetchone()[0]
        with w.db(write=True) as db:
            resources.restrict(db, None, w.now, use, "capacity-hold", "Review the original usage")
        self.assertFalse(compare("Orchard", ["note"])["items"])
        with w.db(write=True) as db:
            resources.restrict(db, None, w.now, use, "capacity-restore", "Review complete", restore=True)
            self.assertNotEqual(library.binding(db, w.now, actor), old_binding)
        browse()
        w.share(False)
        with w.db() as db, self.assertRaises(org_store.Conflict):
            library._access(db, w.now, actor)
        self.assertFalse(compare(self.colleague, ["person"])["items"])
        w.share(True)
        browse()
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)", (actor,))
        self.assertFalse(compare("Orchard", ["note"])["items"])
        with w.db(write=True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id=%s", (actor,))
        agent_arrival.call(self.fixture.a.agent, "leave", {}, w.transport)
        with w.db() as db, self.assertRaises(org_store.Conflict):
            library._access(db, w.now, actor)


class SQLiteScope(ScopeChecks, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
class PostgresScope(ScopeChecks, TestCase):
    postgres = True
