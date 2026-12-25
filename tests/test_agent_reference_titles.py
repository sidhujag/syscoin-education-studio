"""Cold, signed searches across departments with overlapping public titles."""
from struct import pack
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_agent_library as library, org_knowledge, org_peer_access, org_peer_tasks, org_peers
from studio.agent import Agent
from studio.agent_resources import Client
from tests import test_peer_tasks as placement
from tests.test_org_guide_catalog import share
from tests.test_peer_records import evidence, need, recipe


TITLE = "Falcon compiler"
PURPOSE = "Check which compiler instructions apply."


class ReferenceTitles(TestCase):
    def setUp(self):
        f = self.f = placement.Tasks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p = f.p
        self.reader = Client(f.dan.agent, self.p.exchange)
        self.grant = self.reader.catalog()["resources"]["knowledge"]
        self.writer = Client(f.bob.agent, self.p.exchange)
        self.auth = self.writer.catalog()

    def history(self, query):
        mark = len(self.p.sent)
        result = Agent(self.reader.agent.path).history(query, transport=self.p.exchange, limit=20)
        self.assertEqual([p["action"] for p in self.p.sent[mark:]], ["history"])
        return result["studio"]["library"]

    def note(self, db, title, *, shared=True, text="Install the archive."):
        return org_knowledge.remember(db, sector="engineering", title=title, body=text, kind="note",
                                      source="Build log", now=self.p.now, shared=shared)

    def report(self, title, i):
        return self.writer.lesson(title, "Install the archive.", operation=f"lesson-{i}",
                                  grant=self.auth["grant"], knowledge=self.auth["resources"]["knowledge"])["id"]

    def test_exact_titles_before_each_shortlist_in_one_request(self):
        with self.p.db() as db:
            note = self.note(db, TITLE)
            for i in range(org_knowledge.MAX_RESULTS + 1):
                last = self.note(db, f"{TITLE} bulletin {i}")
            self.note(db, TITLE, shared=False, text="Other sector.")
        item = self.f.post(self.f.bob, dict(recipe(self.f.key), title=TITLE))
        report = self.report(TITLE, 0)
        for i in range(1, 10):
            longer = f"{TITLE} bulletin {i}"
            newer = self.f.post(self.f.ada, dict(recipe(self.f.key), title=longer))
            latest = self.report(longer, i)
        def heads(query):
            result = self.history(query)
            self.assertTrue(result["truncated"])
            self.assertNotIn("Other sector.", str(result))
            return tuple(result[k][0]["id"] for k in ("notes", "contributions", "lessons"))
        with patch.object(org_peer_tasks, "attach", side_effect=AssertionError("Read only references")):
            self.assertEqual(heads(TITLE), (note, item, report))
            self.assertEqual(heads('"FALCON   compiler"'), (note, item, report))
            self.assertEqual(heads("Falcon"), (last, newer, latest))

    def test_complete_titles_without_index_terms_share_the_same_lookup(self):
        from tests import historical_hosted_receipts as archived
        self.p._large_chart_backend()  # exercise the same SQLite/real PG path
        with self.p.db() as db:
            exact = self.note(db, "HTTPS")
            spaced = self.note(db, "HTTP   HTTPS", text="Transport setup.")
            unicode = self.note(db, "É"*65, text="Technical title.")
            folded = self.note(db, "ß"*40, text="Casefolded title.")
            self.note(db, "HTTPS", shared=False, text="Private note.")
            retired = self.note(db, "HTTPS", text="Withdrawn note.")
            org_knowledge.withdraw(db, retired, now=self.p.now)
            project = self.note(db, "HTTPS", text="Source-linked note.")
            job = archived.brief(db, self.p.now, dict(track="joint", title="Release", body="Review build"))
            db.execute("INSERT INTO org_brief_links VALUES('note',?,?)", (project, job["project_id"]))
        pairs = (("HTTPS", exact), ('"HTTP HTTPS"', spaced),
                 ("e\u0301"*65, unicode), ("SS"*40, folded))
        for query, expected in pairs:
            with self.subTest(query=query):
                self.assertEqual([r["id"] for r in self.history(query)["notes"]], [expected])
                page = self.reader.knowledge(grant=self.grant, query=query, purpose=PURPOSE)
                self.assertEqual([r["id"] for r in page["notes"]], [expected])
        # Every public lookup uses the same source rights: an exact label,
        # numeric selection, ordinary topic and unfiltered current shelf.
        for key in (retired, project):
            for query in ("HTTPS", "", f"knowledge:{key}", "Source-linked"):
                self.assertFalse(self.reader.knowledge(grant=self.grant, query=query, purpose=PURPOSE,
                                                      ids=[key])["notes"])
            self.assertFalse(self.history(f"knowledge:{key}")["notes"])
        self.assertFalse(self.history("Source-linked")["notes"])
        page = self.reader.knowledge(grant=self.grant, query="", purpose=PURPOSE)
        self.assertEqual({r["id"] for r in page["notes"]}, {exact, spaced, unicode, folded})
        with self.p.db() as db:
            self.assertIn(project, {r["id"] for r in org_knowledge.search(db, "")})  # owner audit
        # Semantic blending retains exact title priority and the same audience.
        index = self.p.service.swarm.org_index = Mock()
        vector = index.query.return_value = ("fixture", pack("=ff", 1, 0))
        with self.p.db() as db:
            related = self.note(db, "Related title")
            db.executemany("INSERT INTO org_vectors VALUES('note',?,'0',?,?)",
                           [(key, *vector) for key in (related, project)])
        self.assertEqual([r["id"] for r in self.history("HTTPS")["notes"]], [exact, related])
        page = self.reader.knowledge(grant=self.grant, query="HTTPS", purpose=PURPOSE)
        self.assertEqual([r["id"] for r in page["notes"]], [exact, related])

    def test_field_report_title_uses_the_same_normalized_lookup(self):
        self.p._large_chart_backend()
        pairs = (("HTTP   HTTPS", '"HTTP HTTPS"'), ("É"*65, "e\u0301"*65),
                 ("ß"*40, "SS"*40))
        for i,(title,query) in enumerate(pairs):
            with self.subTest(query=query):
                report = self.report(title,f"normalized-{i}")
                self.assertEqual([r["id"] for r in self.history(query)["lessons"]],[report])
                page = self.reader.guides(query,operation=f"normalized-{i}",grant=self.grant,purpose=PURPOSE)
                self.assertIn(report,{r["id"] for r in page["cards"] if "id" in r})
                chronological = self.reader.lessons(query,operation=f"dated-{i}",grant=self.grant,purpose=PURPOSE)
                self.assertEqual([r["id"] for r in chronological["cards"]],[report])

    def test_direct_knowledge_access_supersession_and_restriction(self):
        with self.p.db() as db:
            old = self.note(db, TITLE)
            current = org_knowledge.supersede(db, old, title=TITLE, body="Try the new archive.",
                                               source="Release note", now=self.p.now)
            for i in range(12):
                self.note(db, f"{TITLE} bulletin {i}")
        def read():
            return self.reader.knowledge(grant=self.grant, query=TITLE, purpose=PURPOSE)
        page = read()
        self.assertEqual(page["notes"][0]["id"], current)
        self.assertNotIn(old, [n["id"] for n in page["notes"]])
        manager = Client(self.f.cam.agent, self.p.exchange)
        manager.restrict(page["use"], operation="restrict", reason="Check compiler instructions.")
        self.assertRaises(ValueError, read)
        self.assertFalse(self.history(TITLE)["notes"])

    def test_exact_title_survives_a_full_page_of_semantic_matches(self):
        index = self.p.service.swarm.org_index = Mock()
        vector = index.query.return_value = ("fixture", pack("=ff", 1, 0))
        with self.p.db() as db:
            exact = self.note(db, TITLE)
            related = [self.note(db, f"Related topic {i}") for i in range(7)]
            db.executemany("INSERT INTO org_vectors VALUES('note',?,'0',?,?)",
                           [(key, *vector) for key in related])
        self.assertEqual([r["id"] for r in self.history(TITLE)["notes"]], [exact, *related[::-1][:5]])
        index.query.assert_called_once_with(TITLE)
        self.assertEqual([r["id"] for r in self.history("Other")["notes"]], related[::-1][:6])

    def test_guide_search_preserves_chronological_lesson_pages_and_receipts(self):
        ids = [self.report(TITLE, 0)]
        for i in range(1, 14):
            ids.append(self.report(f"{TITLE} bulletin {i}", i))
        access = dict(grant=self.grant, purpose=PURPOSE)
        found = self.reader.guides(TITLE, operation="lookup", **access)
        self.assertEqual(found["cards"][0]["id"], ids[0])
        first = self.reader.lessons(TITLE, operation="first", **access)["cards"]
        more = self.reader.lessons(TITLE, operation="older", before=first[-1]["id"], **access)["cards"]
        self.assertEqual([r["id"] for r in first + more], ids[::-1])
        self.writer.withdraw(ids[0], grant=self.auth["grant"], operation="withdraw")
        check = self.reader.resource(dict(action="guide_check", reference=found["reference"]))
        self.assertEqual(check, {"current": False})
        self.assertEqual(self.history(TITLE)["lessons"][0]["id"], ids[-1])

    def test_current_guides_precede_partial_titles_on_the_public_shelf(self):
        actor = self.f.bob.sync()["actor"]
        manager = self.f.cam.sync()["actor"]
        with self.p.db() as db:
            for i in range(10):
                title = TITLE if i == 0 else f"{TITLE} bulletin {i}"
                self.assertIn("Shared Studio", share(db, actor, title, url=f"https://docs.example.org/build/{i}"))
            self.assertIn("Shared team", share(db, manager, TITLE.upper(), studio=False))
        page = self.reader.guides(TITLE, operation="lookup", grant=self.grant, purpose=PURPOSE)
        self.assertEqual(page["cards"][0]["title"], TITLE)
        self.assertEqual(self.history(TITLE)["guides"][0]["title"], TITLE)
        self.assertNotIn(TITLE.upper(), [r["title"] for r in page["cards"]])

    def test_current_public_versions_and_evidence_match_full_board(self):
        f = self.f
        first = f.post(f.bob, dict(recipe(f.key), title=TITLE))
        current = f.post(f.bob, dict(recipe(f.key, replaces=first), title=TITLE, body="Check the version."))
        other = f.post(f.ada, dict(recipe(f.key), title=TITLE))
        f.post(f.dan, evidence(other, "fail", "missing file"))
        private = f.post(f.ada, need(audience="team"))
        f.post(f.ada, dict(recipe(private), title=TITLE))
        actor = f.dan.sync()["actor"]
        with self.p.db() as db:
            scope = org_peer_access.Scope(db, self.p.now, actor)
            full = org_peers.Board(scope)
            subset = org_peers.Board(scope, references=True)
            self.assertEqual([subset.records[k] for k in (current, other)],
                             [full.records[k] for k in (current, other)])
        rows = self.history(TITLE)["contributions"]
        self.assertEqual([(r["id"], r["contested"]) for r in rows], [(current, False), (other, True)])
        self.writer.withdraw(current, grant=self.auth["grant"], operation="withdraw")
        self.assertEqual([r["id"] for r in self.history(TITLE)["contributions"]], [other])


class TitleKey(TestCase):
    def test_whitespace_quotes_and_unicode_preserve_technical_names(self):
        self.assertEqual(library.title_key("  “FA\u0301LCON   Compiler”  "), library.title_key("Fálcon compiler"))
        self.assertNotEqual(library.title_key("C++"), library.title_key("C#"))
        self.assertNotEqual(library.title_key("Bob's guide"), library.title_key("Bobs guide"))
