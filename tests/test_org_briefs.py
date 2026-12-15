from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from studio import org_briefs as briefs, research_feed


NOW = 1_796_420_000
CORE = "syscoin/syscoin"
SERVER = "syscoin/zksync-os-server"
UPSTREAM = "matter-labs/zksync-os-server"
SPANISH = "Spanish-speaking communities"


def pull(repo, number, *, kind="open", title="Update tests", age=300):
    return {"kind": kind, "title": title, "at": NOW - age,
            "url": f"https://github.com/{repo}/pull/{number}"}


def release(repo, tag):
    return {"kind": "release", "title": tag, "at": NOW - 86_400,
            "url": f"https://github.com/{repo}/releases/tag/{tag}"}


class OrgBriefTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local #1?.sqlite"
        for name in ("socket.socket.connect", "subprocess.Popen"):
            guard = patch(name, side_effect=AssertionError("The evidence reader must stay offline"))
            guard.start()
            self.addCleanup(guard.stop)

    def save(self, repo, entries, *, route="pulls", checked=NOW - 1, problem=""):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(research_feed.SCHEMA)
            db.execute("""INSERT INTO research_activity(repo,route,last_success,problem,items)
                          VALUES(?,?,?,?,?)""", (repo, route, checked, problem,
                                                entries if isinstance(entries, str) else json.dumps(entries)))

    def all_briefs(self):
        return [briefs.engineering(self.path, NOW), briefs.developers(self.path, NOW),
                briefs.marketing(self.path, NOW), briefs.community(self.path, NOW, SPANISH)]

    def test_missing_cache_is_read_only_and_uses_pinned_public_material(self):
        results = self.all_briefs()
        self.assertEqual(results, self.all_briefs())
        self.assertEqual([], list(self.path.parent.iterdir()))
        for item in results:
            self.assertEqual({"title", "body", "sources", "attention"}, set(item))
            self.assertIs(item["attention"], False)
            self.assertEqual(item, json.loads(json.dumps(item)))
            source, = item["sources"]
            self.assertEqual({"title", "url"}, set(source))
            self.assertRegex(source["url"], r"^https://github\.com/syscoin/sys-docs/blob/[a-f0-9]{40}/docs/.*\.mdx$")
        for item in results[:2]:
            self.assertIn("No fresh", item["body"])

    def test_engineering_prioritizes_upstream_release_and_its_local_counterpart(self):
        self.save(UPSTREAM, [release(UPSTREAM, "v1.2.3")], route="releases")
        self.save(UPSTREAM, [pull(UPSTREAM, 85)])
        self.save(SERVER, [pull(SERVER, 42, title="Update blob encoding")])
        self.save(CORE, [pull(CORE, 7, kind="merged", age=60)])
        self.save("bitcoin/bitcoin", [pull("bitcoin/bitcoin", 99)])
        result = briefs.engineering(self.path, NOW)
        self.assertEqual([link["url"] for link in result["sources"]],
                         [release(UPSTREAM, "v1.2.3")["url"], pull(SERVER, 42)["url"], pull(CORE, 7)["url"]])
        for word in ("UTC", "open PR updated", "PR merged", "release published", "activation", "unverified"):
            self.assertIn(word, result["body"])
        self.assertNotIn("#85", result["body"])

    def test_developers_returns_specific_public_pr_and_related_reference_without_claiming_tests(self):
        self.save(UPSTREAM, [pull(UPSTREAM, 1001, kind="merged")])
        self.save(SERVER, [pull(SERVER, 42, title="Blob fixtures by @EXAMPLE tester@example.invalid")])
        self.save(CORE, [release(CORE, "v1.0.0")], route="releases")
        result = briefs.developers(self.path, NOW)
        primary, reference = result["sources"]
        self.assertEqual(primary["url"], pull(SERVER, 42)["url"])
        self.assertTrue(reference["url"].endswith("/architecture/data-availability.mdx"))
        self.assertIn("test results are unverified", result["body"])
        self.assertIn("5 MiB", result["body"])
        self.assertNotIn("example.invalid", json.dumps(result))
        self.assertNotIn("@EXAMPLE", json.dumps(self.all_briefs()))

    def test_old_failed_or_future_checks_cannot_be_reported_as_current(self):
        self.save(UPSTREAM, [pull(UPSTREAM, 101)], checked=NOW - 2 * research_feed.INTERVAL)
        self.save(SERVER, [pull(SERVER, 102)], problem="untrusted error")
        self.save(CORE, [pull(CORE, 103)], checked=NOW + 1)
        for result in self.all_briefs()[:2]:
            self.assertIn("No fresh", result["body"])
            self.assertNotIn("untrusted", json.dumps(result))
            self.assertNotIn("/pull/", json.dumps(result))

    def test_empty_or_malformed_data_does_not_supply_unchecked_urls(self):
        self.save(CORE, [pull(CORE, 1, age=-1), pull(CORE, 2, age=15 * briefs.DAY),
                         pull(SERVER, 3), pull(CORE, "4?skip=1"), pull(CORE, "5#private"), None])
        self.save(UPSTREAM, "bad JSON")
        self.save(SERVER, [release(SERVER, "v1.2.3/../../extra")], route="releases")
        self.save("unknown/repo", [pull("unknown/repo", 55)])
        self.save("bitcoin/bitcoin", [pull("bitcoin/bitcoin", 6)], route="releases")
        self.save("ethereum/go-ethereum", [])
        for result in self.all_briefs()[:2]:
            self.assertIn("no usable items", result["body"])
            self.assertEqual(len(result["sources"]), 1)
            self.assertIn("/syscoin/sys-docs/blob/", result["sources"][0]["url"])

    def test_only_public_cache_is_read_no_schema_or_private_media_access(self):
        self.save(CORE, [pull(CORE, 609)])
        connect = sqlite3.connect
        with closing(connect(self.path)) as db, db:
            for table in ("owner_attention", "learning_notes", "media_jobs", "runs", "managed_research_sources"):
                db.execute(f"CREATE TABLE {table}(value TEXT)")
                db.execute(f"INSERT INTO {table} VALUES('unpublished')")
        before = self.path.read_bytes()
        calls = []

        def reader(path, **kwargs):
            self.assertTrue(path.endswith("?mode=ro"))
            db = connect(path, **kwargs)

            def record(code, table, column, *unused):
                if code == sqlite3.SQLITE_READ:
                    calls.append((table, column))
                return sqlite3.SQLITE_OK
            db.set_authorizer(record)
            return db

        with patch.object(briefs.sqlite3, "connect", side_effect=reader):
            self.assertNotIn("unpublished", json.dumps(self.all_briefs()))
        self.assertEqual({"research_activity"}, {table for table, _ in calls})
        self.assertEqual(before, self.path.read_bytes())

    def test_active_wal_commits_are_visible(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            self.save(CORE, [pull(CORE, 609)])
            self.assertIn("#609", briefs.engineering(self.path, NOW)["body"])

    def test_reading_guides_vary_by_day_and_distinguish_localized_terms_from_feedback(self):
        readings = set()
        for day in range(7):
            now = NOW + day * briefs.DAY
            note = briefs.marketing(self.path, now)
            readings.add(note["title"])
            self.assertIn("Pinned", note["body"])
            spanish = briefs.community(self.path, now, SPANISH)
            self.assertIn("Traducciones sugeridas", spanish["body"])
            self.assertIn("Referencia en inglés", spanish["body"])
            self.assertIn("Sin datos", spanish["body"])
        self.assertEqual(len(readings), 7)
        for region in ("Africa", "India", "North America", "Europe", "Emerging markets", "Global"):
            note = briefs.community(self.path, NOW, region)
            self.assertIn(region, note["body"])
            self.assertIn("unknown", note["body"])
        self.assertEqual(briefs.community(self.path, NOW, "Global"),
                         briefs.community(self.path, NOW, "private@example.invalid"))

    def test_missing_document_pin_is_not_presented_as_a_checked_source(self):
        with patch.object(briefs, "ROOT", self.path.parent):
            for item in self.all_briefs():
                self.assertEqual([], item["sources"])
                self.assertIn("No pinned", item["body"])
