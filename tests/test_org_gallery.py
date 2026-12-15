"""Offline coverage of the gallery's item and revision cursors."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from studio import organization, org_store as store, org_work as work
from studio.capabilities import connect


class GalleryPages(TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "gallery.db"
        self.swarm = SimpleNamespace(db_path=path)
        store.init(path, 1000)
        self.db = self.enterContext(closing(connect(path)))
        self.db.execute("PRAGMA foreign_keys=ON")

    def test_filter_applies_before_paging_and_excludes_replaced_versions(self):
        spec = dict(kind="funding",title="App pilot",body="Costs to compare.",revision_of=0,code="",fixture="")
        plan = work.prepare(spec,{})
        self.assertIsNone(plan["ok"])
        author = store.member(self.db,"wallet-dev")
        first = work.save(self.db,1000,author,plan,[])
        second = work.save(self.db,1001,author,{**plan,"revision_of":first},[])
        for _ in range(40):
            self.save()
        for query in ({"sector":"all","kind":"funding"},{"sector":"developers","kind":"funding"}):
            self.assertEqual([x["id"] for x in work.gallery(self.db,**query)["items"]],[second])
        self.assertFalse(work.gallery(self.db,kind="funding")["items"])
        with self.assertRaises(ValueError):
            work.gallery(self.db,kind="payment")
        with self.assertRaises(ValueError):
            work.prepare({**spec,"code":"return 1"},{})
        with self.assertRaises(ValueError):
            work.save(self.db,1002,author,{**plan,"revision_of":second,"kind":"brief"},[])
        with self.assertRaises(ValueError):
            work.save(self.db,1002,store.member(self.db,"protocol"),{**plan,"revision_of":second},[])


    def save(self, member="protocol", previous=0):
        spec = dict(title="Sample", body="Example only.", kind="brief", source_code="", input_data="",
                    output="", ok=None, chart=None, revision_of=previous)
        return work.save(self.db, 1000, store.member(self.db, member), spec, [])

    def pages(self, **scope):
        before = None
        found = []
        while True:
            page = work.gallery(self.db, **scope, before=before)
            ids = [row["id"] for row in page["items"]]
            self.assertLessEqual(len(ids), 30)
            if before is not None:
                self.assertTrue(all(key < before for key in ids))
            found.extend(ids)
            before = page["next_before"]
            if before is None:
                break
            self.assertEqual(len(ids), 30)
            self.assertEqual(before, ids[-1])
        self.assertEqual(len(found), len(set(found)))
        return found

    def test_sector_pages_never_restore_superseded_work(self):
        original = self.save()
        engine = []
        all_ids = []
        for _ in range(67):
            engine.append(self.save())
            all_ids.extend((engine[-1], self.save("marketing")))
        revision = self.save(previous=original)
        self.assertEqual(self.pages(), [revision] + engine[::-1])
        self.assertEqual(self.pages(sector="all"), [revision] + all_ids[::-1])
        self.assertEqual(self.pages(sector="marketing"), all_ids[1::2][::-1])
        self.assertEqual(self.pages(sector="developers"), [])

    def test_history_pins_exact_revision_without_gaps_or_repeats(self):
        ids = []
        for _ in range(94):
            ids.append(self.save(previous=ids[-1] if ids else 0))
            self.save()
        for linked in (ids[0], ids[31], ids[-31], ids[-30], ids[-1]):
            with self.subTest(linked=linked):
                keys = self.pages(history=linked)
                self.assertEqual(keys, [linked] + [key for key in ids[::-1] if key != linked])
        self.assertEqual(self.pages(history=ids[-1] + 100), [])

    def test_exact_page_boundary_and_new_work_between_reads(self):
        ids = [self.save() for _ in range(30)]
        self.assertIsNone(work.gallery(self.db)["next_before"])
        self.save()
        before = work.gallery(self.db)["next_before"]
        self.assertEqual(before, ids[1])
        self.save()
        self.assertEqual([row["id"] for row in work.gallery(self.db, before=before)["items"]], [ids[0]])
        self.save(previous=ids[0])
        self.assertEqual(work.gallery(self.db, before=before), {"items": [], "next_before": None})

    def test_simulation_marker_persists_across_pages(self):
        role = self.db.execute("SELECT id FROM org_members WHERE sector='community' AND rank='staff' LIMIT 1").fetchone()
        simulated = self.save(role[0])
        for _ in range(30):
            self.save("community")
        first = work.gallery(self.db, sector="community")
        self.assertTrue(all(row["simulated"] is False for row in first["items"]))
        old = work.gallery(self.db, sector="community", before=first["next_before"])["items"]
        self.assertEqual([(row["id"], row["simulated"]) for row in old], [(simulated, True)])
        self.assertIs(work.gallery(self.db, history=simulated)["items"][0]["simulated"], True)

    def test_reject_bad_cursor_for_both_queries(self):
        for value in (-1, 0, True, 1.5, "10", 2**63):
            for scope in ({"history": 1}, {"sector": "all"}):
                with self.subTest(before=value, scope=scope), self.assertRaises(ValueError):
                    work.gallery(self.db, before=value, **scope)

    def test_route_parses_before_for_sectors_and_linked_items(self):
        roots = [self.save() for _ in range(32)]
        versions = [roots[-1]]
        for _ in range(33):
            versions.append(self.save(previous=versions[-1]))
        self.db.commit()
        for scope, expected in (({"sector":"engineering"}, roots[:2]),
                                ({"history":str(versions[0])}, versions[1:5])):
            initial = organization.read(self.swarm, "work", scope)
            page = organization.read(self.swarm, "work", {**scope, "before":str(initial["next_before"])})
            self.assertEqual([item["id"] for item in page["items"]], expected[::-1])
        for bad in ("", "-1", "0", "1.0", " 1"):
            with self.assertRaises(ValueError):
                organization.read(self.swarm, "work", {"before":bad})
