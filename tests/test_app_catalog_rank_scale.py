"""First-page ranking keeps only the required already authorized App rows."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch
from weakref import ref

from studio import agent_store, app_discovery, app_semantics, pg_workspace
from tests import test_app_directory


class AppCatalogSelection(TestCase):
    def _selection(self, postgres=False):
        fixture = test_app_directory.SharedApps()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        if postgres:
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace, "_initial_image", return_value=fixture.p.path.read_bytes()):
                fixture.p.path = fixture.service.swarm.db_path = pg_workspace.Workspace(pool, None)
        fixture.entry.pop("managed", None)
        fixture.entry.pop("coordinator", None)
        fixture.t.install(*(dict(fixture.entry, id=f"parcel-{i:03}", name="Café parcel" if i%2 else "Cafe\u0301 parcel",
                                description="Public parcel catalogue.") for i in range(200)))
        fixture.reopen()
        data = dict(action="catalog", query="parcel", cursor=0)
        # Explicitly selected pins still belong to each caller and keep the
        # same current profile and ordering across the limited ranking.
        owner = fixture.api(data, "owner")
        item = owner["items"][0]
        fixture.api(dict(action="preferences", app=item["id"], revision=item["revision"],
                         preference_stamp=item["preference_stamp"], enabled=True, pinned=True), "owner")

        full_rank = app_discovery._rank

        def unbounded(items, query, semantic, inputs, **_):
            return full_rank(items, query, semantic, inputs)

        for actor in ("owner", "member"):
            for query, cursor in (("parcel", 0), ("Café parcel", 0), ("parcel-017", 0),
                                  ("parcel", 12), ("parcel", 188), ("parcel", 10000), ("", 0)):
                request = dict(data, query=query, cursor=cursor)
                with patch.object(app_discovery, "_rank", unbounded):
                    expected = fixture.api(request, actor)
                self.assertEqual(agent_store.encode(fixture.api(request, actor)), agent_store.encode(expected))

        hub = fixture.service.apps.read()
        with fixture.p.db() as db:
            with patch.object(app_discovery, "_rank", unbounded):
                expected = hub.catalog(db, fixture.p.now, "owner", data)
            original = hub.listings
            seen = []
            peak = 0

            class Observed(dict):
                pass

            def listing(*args, **kwargs):
                nonlocal peak
                for row in original(*args, **kwargs):
                    item = Observed(row)
                    seen.append(ref(item))
                    peak = max(peak, sum(r() is not None for r in seen))
                    yield item

            with patch.object(hub, "listings", listing):
                actual = hub.catalog(db, fixture.p.now, "owner", data)
            self.assertEqual(agent_store.encode(actual), agent_store.encode(expected))
            self.assertEqual(len(seen), 201)  # the fixture also retains its original app
            self.assertLessEqual(peak, 15)  # twelve entries, one lookahead, transient current rows
            self.assertTrue(actual["pins"])

            # Synthetic score metadata, not an inference request. The same
            # hybrid cursor and exact stable ranking must survive both pages.
            rows = list(hub.listings(db, fixture.p.now, "owner", data))
            semantic = {app_semantics.key(rows[-1], data["query"]): 0.93}
            with patch.object(app_discovery, "_rank", unbounded):
                expected = hub.catalog(db, fixture.p.now, "owner", data, semantic=semantic)
            actual = hub.catalog(db, fixture.p.now, "owner", data, semantic=semantic)
            self.assertEqual(agent_store.encode(actual), agent_store.encode(expected))
            self.assertGreater(actual["next"], app_discovery._HYBRID)
            next_page = dict(data, cursor=actual["next"])
            with patch.object(app_discovery, "_rank", unbounded):
                expected = hub.catalog(db, fixture.p.now, "owner", next_page, semantic=semantic)
            self.assertEqual(agent_store.encode(hub.catalog(db, fixture.p.now, "owner", next_page,
                                                           semantic=semantic)), agent_store.encode(expected))
        fixture.t.discovery.assert_not_called()
        fixture.t.transport.assert_not_called()

    def test_first_catalog_page(self):
        self._selection()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_first_catalog_page_postgres(self):
        self._selection(postgres=True)
