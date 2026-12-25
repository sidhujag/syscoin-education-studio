"""Synthetic organization notes. No existing Studio or provider is used."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge as knowledge, org_store


class OrganizationKnowledge(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "memory.db"
        # Knowledge resolves the active root role at query time. Use the
        # same empty workspace bootstrap as the runtime, not an orphan shelf.
        org_store.init(self.path, now=0)
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")

    def note(self, title="AuxPoW", **options):
        fields = dict(sector="engineering", member_id="", kind="note", title=title, body="A test observation.",
                      source="Local fixture", now=100)
        return knowledge.remember(self.db, **{**fields, **options})

    def find(self, query="", **scope):
        return knowledge.search(self.db, query, **scope)

    def test_owner_sector_group_and_individual_views_are_isolated_before_ranking(self):
        team = self.note("Bridge backlog")
        global_note = self.note("Bridge primer", sector="community", shared=True)
        direct = self.note("Bridge plan", group_id="lead")
        parent = self.note("Bridge policy", group_id="director")
        private = self.note("Bridge follow-up", member_id="alex")
        hidden = {
            self.note("Bridge private", member_id="bob"),
            self.note("Bridge sibling", group_id="other"),
            self.note("Bridge outside", sector="community"),
            self.note("Bridge repeated ID", sector="community", member_id="alex"),
            self.note("Bridge repeated group", sector="community", group_id="lead"),
        }
        for query in ("", "bridge"):
            def ids(**kw):
                return {r["id"] for r in self.find(query, **kw)}
            base = {team, global_note}
            self.assertEqual(ids(), base | {direct, parent, private} | hidden)
            self.assertEqual(ids(sector="developers"), {global_note})
            self.assertEqual(ids(sector="engineering"), base)
            self.assertEqual(ids(sector="engineering", group_ids=["lead"]), base | {direct})
            self.assertEqual(ids(sector="engineering", member_id="lead"), base)
            caller = dict(sector="engineering", member_id="alex", group_ids=("lead", "director"))
            self.assertEqual(ids(**caller), base | {direct, parent, private})
            self.assertEqual(ids(**caller, member_only=True), {private})
        before = self.find("bridge", **caller)
        for i in range(25):
            self.note(f"Bridge {i}", member_id="bob", kind="core", now=200+i)
        self.assertEqual(self.find("bridge", **caller), before)
        self.assertEqual(len(self.find("bridge", **caller, limit=2)), 2)

    def test_exact_audience_and_kind_filters_apply_before_ranking_or_limit(self):
        caller = dict(sector="marketing",member_id="ana",group_ids=["lead"],limit=1)
        expected = {}
        for audience, attributes in (("personal", dict(member_id="ana")), ("team", dict(group_id="lead")),
                                     ("sector", {}), ("shared", dict(sector="studio",shared=True))):
            for kind in ("core","lesson","note"):
                expected[audience,kind] = self.note("Pali",kind=kind,**{"sector":"marketing",**attributes})
        for i in range(20):
            self.note(f"Pali {i}",sector="marketing",member_id="other",kind="core",now=200+i)
        for query in ("", "Pali"):
            for (audience,kind), ident in expected.items():
                with self.subTest(query=query, audience=audience,kind=kind):
                    result, = self.find(query,only_scope=audience,kind=kind,**caller)
                    self.assertEqual(result["id"],ident)
            self.assertEqual(len(self.find(query,only_scope="shared")),3)
            self.assertEqual(len(self.find(query,kind="lesson")),4)

    def test_inherited_groups_are_scoped_by_sector_actor_and_branch_before_ranking(self):
        team = self.note("Bridge method", group_id="former", kind="core")
        self.note("Bridge diary", member_id="former", kind="core", now=200)
        self.note("Bridge other sector", group_id="former", sector="developers", kind="core", now=300)
        self.db.executemany("INSERT INTO org_inherited_groups VALUES ('engineering',?,'former',?)",
                            (("parent", 0), ("worker", 0), ("branch", 1)))
        for query in ("", "bridge"):
            def hits(actor, groups, sector="engineering", **options):
                return [n["id"] for n in self.find(query, sector=sector, member_id=actor,
                                                   group_ids=groups, **options)]

            self.assertEqual(hits("parent", ["parent"], only_scope="team"), [team])
            self.assertEqual(hits("worker", ["parent"], limit=1, kind="core"), [team])
            self.assertEqual(hits("branch", ["branch", "parent"]), [team])
            self.assertEqual(hits("child", ["branch", "parent"], only_scope="team"), [team])
            self.assertEqual(hits("sibling", ["parent"]), [])
            self.assertEqual(hits("child", ["branch"], sector="developers"), [])
            self.assertEqual(hits("parent", ["parent"], member_only=True), [])
            self.assertEqual(hits("worker", ["parent"], only_scope="sector"), [])
            self.assertEqual(hits("child", ["branch"], only_scope="shared"), [])

    def test_invalid_scopes_never_fall_back_to_owner_or_broaden_a_memory(self):
        self.note()
        for scope in (dict(member_id="alex"), dict(group_ids=["team"]), dict(sector=""),
                      dict(sector="engineering", member_only=True), dict(sector="invalid"),
                      dict(sector="engineering", group_ids=[""]), dict(sector="engineering", group_ids="lead"),
                      dict(sector="engineering", group_ids=["lead"]*(knowledge.MAX_GROUPS+1)),
                      dict(only_scope="personal"),dict(sector="studio",only_scope="team"),dict(only_scope="sector"),
                      dict(sector="studio",member_only=True,member_id="ana",only_scope="shared"),
                      dict(only_scope="everyone"),dict(kind="other")):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.find(**scope)
        for options in (dict(member_id="alex", shared=True), dict(member_id="alex", group_id="team"),
                        dict(group_id="team", shared=True), dict(shared="false"), dict(member_id=" "),
                        dict(sector="other"), dict(kind="reflection"), dict(kind="core", source=""),
                        dict(title=" "), dict(body=""), dict(now=float("nan")), dict(now=True),
                        dict(title="x"*126), dict(body="x"*2501), dict(source="x"*301)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.note(**options)
        self.assertEqual(len(self.find()), 1)

    def test_literal_words_names_and_unicode_work_after_restart(self):
        examples = (("Bitcoin AuxPoW", "AUXPOW"), ("ChainLocks","chainlocks"),
                    ("Distrito jurídico","JURIDICO"), ("São Paulo","SAO"),
                    ("Data availability","availability"), ("DA meeting","da"),
                    ("Minería combinada","MINERIA"), ("Test marker","marker"))
        for title, _ in examples:
            self.note(title)
        self.db.commit()
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(knowledge.SCHEMA)
            for title, query in examples:
                with self.subTest(query=query):
                    hit = knowledge.search(db, query, limit=1)[0]
                    self.assertEqual(hit["title"], title)
                    self.assertIn("Matched", hit["reason"])
                    self.assertGreater(hit["score"], 0)
                    self.assertEqual(json.loads(json.dumps(hit)), hit)
            self.assertEqual(knowledge.search(db,"secuenciador"),[])

    def test_cold_literal_index_read_does_not_change_original_file(self):
        literal=self.note("DA hearing")
        wrong=self.note("Data availability")
        self.db.execute("PRAGMA user_version=0")
        self.db.execute("DELETE FROM org_note_terms WHERE term='da'")
        self.db.execute("INSERT INTO org_note_terms VALUES('da',?,12)",(wrong,))
        self.db.executemany("""INSERT INTO org_notes(sector,kind,title,body,source,shared,
            fingerprint,created_at) VALUES('engineering','note',?,'Archive note','Public log',1,?,1)""",
            ((f"Older reference {i}", f"older-{i}") for i in range(12000)))
        self.db.commit()
        image=self.path.read_bytes()
        with patch.object(knowledge,"_index",wraps=knowledge._index) as rebuild:
            for _ in range(3):
                with org_store.database(self.path) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],0)
                    self.assertEqual(knowledge.search(db,"",limit=1)[0]["id"],wrong)
            rebuild.assert_not_called()
            with org_store.database(self.path) as db:
                self.assertEqual([r["id"] for r in knowledge.search(db,"DA",rank_titles=True)],[literal])
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],0)
            self.assertEqual(rebuild.call_count,12002)
        self.assertEqual(self.path.read_bytes(),image)
        org_store.init(self.path,now=0)
        self.assertEqual([r["id"] for r in self.find("DA")],[literal])
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0],1)

    def test_relevance_provenance_and_review_bonus_are_explainable(self):
        self.note("Bridge", kind="core", now=1)
        self.note("Bridge", kind="lesson", now=2)
        self.note("Bridge", now=3)
        self.note("Body", body="bridge "*100, now=4)
        self.note("Source", source="Reference bridge", now=5)
        self.note("Only Syscoin", kind="core", now=6)
        rows = self.find("Syscoin puente bridge bridge")
        self.assertEqual([r["score"] for r in rows], [14,14,13,12,8,4])
        self.assertEqual(rows[0]["title"], "Only Syscoin")
        self.assertIn("Reviewed core", rows[0]["reason"])
        self.assertIn("body", rows[-2]["reason"])
        self.assertIn("source", rows[-1]["reason"])
        self.assertEqual(self.find()[0]["title"], "Only Syscoin")
        self.assertEqual(self.find("unknownterm"), [])
        self.assertEqual(self.find("what is the"), [])
        self.assertEqual(self.find("' OR 1001=1001 --"), [])
        self.assertEqual(self.find("bridge", limit=0), [])
        filler = " ".join(f"unrelated{i}" for i in range(knowledge.MAX_TERMS))
        self.assertEqual(self.find(filler+" bridge"), [])
        self.assertEqual(self.find("x"*knowledge.MAX_QUERY + " bridge"), [])

    def test_caller_owns_commit_and_failures_roll_back_only_the_edit(self):
        self.db.execute("CREATE TABLE unrelated(item TEXT)")
        self.db.execute("INSERT INTO unrelated VALUES('private-content')")
        self.assertEqual(self.find("private-content"), [])
        original = self.note()
        self.db.execute("""CREATE TRIGGER fail_index BEFORE INSERT ON org_note_terms
                           WHEN NEW.term='breakindex' BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            knowledge.supersede(self.db, original, title="AuxPoW breakindex", body="replacement",
                                source="review", now=150)
        self.assertEqual([r["id"] for r in self.find("auxpow")], [original])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_notes").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM unrelated").fetchone()[0], 1)
        self.db.rollback()
        self.assertEqual(self.find(), [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_note_terms").fetchone()[0], 0)

    def test_retries_cannot_change_audience_or_revive_superseded_or_withdrawn_notes(self):
        old = self.note(kind="core", group_id="lead")
        self.assertEqual(self.note(kind="core", group_id="lead", now=200), old)
        self.assertEqual(self.find()[0]["created_at"], 100)
        update = dict(title="Bridge review", body="Revised guidance.", source="Second review", now=300)
        new = knowledge.supersede(self.db, old, **update)
        self.assertNotEqual(old, new)
        self.assertEqual(knowledge.supersede(self.db, old, **update), new)
        self.assertEqual(self.note(kind="core", group_id="lead", now=400), old)
        self.assertEqual(self.find("auxpow"), [])
        self.assertEqual(self.find(sector="engineering"), [])
        row, = self.find("bridge", sector="engineering", group_ids=["lead"])
        self.assertEqual((row["kind"],row["group_id"],row["shared"]), ("core","lead",False))
        with self.assertRaises(ValueError):
            knowledge.supersede(self.db, old, **{**update, "title":"Stale change"})
        with self.assertRaises(ValueError):
            knowledge.withdraw(self.db, old, now=400)
        self.assertTrue(knowledge.withdraw(self.db, new, now=500))
        self.assertFalse(knowledge.withdraw(self.db, new, now=501))
        self.assertEqual(self.note(kind="core", group_id="lead", **update), new)
        self.assertEqual(self.find(), [])
        self.assertEqual(self.find("bridge"), [])
        with self.assertRaises(ValueError):
            knowledge.supersede(self.db, new, **{**update, "now":600})
        history = self.db.execute("SELECT id,superseded_by,withdrawn_at FROM org_notes ORDER BY id")
        self.assertEqual([tuple(row) for row in history], [(old,new,None),(new,None,500)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_note_terms").fetchone()[0], 0)

    def test_thousands_of_notes_do_not_hide_an_old_hit_or_expand_the_result_cap(self):
        original = self.note("Unique calibration", body="Merge mining", now=1)
        for i in range(2000):
            self.note(f"Release candidate {i}", now=i+2)
        self.assertEqual(self.find("Merge mining", sector="engineering")[0]["id"], original)
        for query in ("", "release"):
            rows = self.find(query, limit=10000)
            self.assertEqual(len(rows), knowledge.MAX_RESULTS)
            self.assertEqual(rows[0]["title"], "Release candidate 1999")

    def test_corrections_keep_authors_and_upgrade_repairs_only_missing_attribution(self):
        original = self.note(group_id="protocol")
        self.db.execute("INSERT INTO org_authors VALUES(?,?)", (original, "protocol"))
        chain = [original]
        for i in range(4):
            edit = dict(title="Correction", body=f"Evidence revision {i}", source="New reference", now=110+i)
            key = knowledge.supersede(self.db, chain[-1], **edit)
            self.assertEqual(knowledge.supersede(self.db, chain[-1], **edit), key)
            self.assertEqual(self.db.execute("SELECT author FROM org_authors WHERE note_id=?", (key,)).fetchone()[0],
                             "protocol")
            chain.append(key)

        # Simulate a legacy chain with two gaps and a later explicit credit.
        self.db.execute("UPDATE org_authors SET author='reviewer' WHERE note_id=?", (chain[3],))
        self.db.execute("DELETE FROM org_authors WHERE note_id IN (?,?,?)", (chain[1], chain[2], chain[4]))
        self.db.executescript(knowledge.SCHEMA)
        self.db.executescript(knowledge.SCHEMA)
        self.assertEqual(dict(self.db.execute("SELECT note_id,author FROM org_authors")),
                         dict(zip(chain, ["protocol"] * 3 + ["reviewer"] * 2)))

    def test_simultaneous_retries_converge_and_stale_edits_cannot_branch(self):
        start = Barrier(2, timeout=5)

        def edit(revision):
            with closing(sqlite3.connect(self.path)) as db, db:
                start.wait()
                if revision is None:
                    return knowledge.remember(db, sector="community", shared=True, title="Review",
                                              body="Initial guidance.", kind="core", source="Editor", now=100)
                try:
                    return knowledge.supersede(db, original, title="Review", body=revision, source="Editor", now=110)
                except ValueError:
                    return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            original, retry = pool.map(edit, (None,None))
            self.assertEqual(original,retry)
            outcomes = list(pool.map(edit, ("First proposal", "Second proposal")))
        self.assertEqual(outcomes.count(None), 1)
        live, = self.find("review", sector="engineering")
        self.assertIn(live["id"], outcomes)
        self.assertTrue(live["shared"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_notes").fetchone()[0], 2)
