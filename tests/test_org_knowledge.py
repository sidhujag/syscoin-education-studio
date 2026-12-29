"""Synthetic organization notes. No existing Studio or provider is used."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge as knowledge, org_store, org_team_plan
from tests.native_pg_fixture import native_workspace, reopen_workspace


class OrganizationKnowledge(TestCase):
    def setUp(self):
        self.path=self.enterContext(native_workspace(now=0))
        with org_store.database(self.path,write=True) as db:
            org_team_plan.replace(db,[dict(name=name,purpose="Synthetic shelf.")
                                      for name in ("engineering","marketing","community","developers")],initial=True)

    def note(self,title="AuxPoW",**options):
        fields=dict(sector="engineering",member_id="",kind="note",title=title,
                    body="A test observation.",source="Local fixture",now=100)
        return self.mutate(knowledge.remember,**(fields|options))

    def find(self,query="",**scope):
        with org_store.database(self.path) as db:
            return knowledge.search(db,query,**scope)

    def mutate(self,method,*args,**kwargs):
        with org_store.database(self.path,write=True) as db:
            return method(db,*args,**kwargs)

    def rows(self,sql,args=()):
        with org_store.database(self.path) as db:
            return db.execute(sql,args).fetchall()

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
        with org_store.database(self.path,write=True) as db:
            db.executemany("INSERT INTO org_inherited_groups VALUES ('engineering',%s,'former',%s)",
                           (("parent",0),("worker",0),("branch",1)))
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
        cold=reopen_workspace(self,self.path)
        with org_store.database(cold) as db:
            for title, query in examples:
                with self.subTest(query=query):
                    hit = knowledge.search(db, query, limit=1)[0]
                    self.assertEqual(hit["title"], title)
                    self.assertIn("Matched", hit["reason"])
                    self.assertGreater(hit["score"], 0)
                    self.assertEqual(json.loads(json.dumps(hit)), hit)
            self.assertEqual(knowledge.search(db,"secuenciador"),[])

    def test_cold_literal_index_read_never_rebuilds_current_corpus(self):
        literal=self.note("DA hearing")
        recent=self.note("Data availability")
        with org_store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_notes(sector,kind,title,title_key,body,source,shared,fingerprint,created_at)
                SELECT 'engineering','note','Older reference '||i,'older reference '||i,
                'Archive note','Public log',1,'older-'||i,1 FROM generate_series(1,12000) i""")
            db.execute("""INSERT INTO org_note_terms(term,note_id,weight)
                SELECT terms.term,n.id,terms.weight FROM org_notes n CROSS JOIN
                    (VALUES('older',12),('reference',12),('archive',8),('note',8),('public',4),('log',4)) terms(term,weight)
                WHERE n.fingerprint LIKE 'older-%%'""")
        revision=self.path.revision()
        cold=reopen_workspace(self,self.path)
        with patch.object(knowledge,"_index",side_effect=AssertionError("No corpus rebuild")):
            for _ in range(3):
                with org_store.database(cold) as db:
                    self.assertEqual(knowledge.search(db,"",limit=1)[0]["id"],recent)
                    self.assertEqual([r["id"] for r in knowledge.search(db,"DA",rank_titles=True)],[literal])
        self.assertEqual(cold.revision(),revision)
        self.assertEqual([r["id"] for r in self.find("DA")],[literal])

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
        from psycopg import IntegrityError
        with self.assertRaises(InterruptedError), org_store.database(self.path,write=True) as db:
            db.execute("CREATE TABLE unrelated(item TEXT)")
            db.execute("INSERT INTO unrelated VALUES('private-content')")
            self.assertEqual(knowledge.search(db,"private-content"),[])
            original=knowledge.remember(db,sector="engineering",kind="note",title="AuxPoW",
                                        body="A test observation.",source="Local fixture",now=100)
            db.execute("""CREATE FUNCTION fail_index() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.term='breakindex' THEN RAISE EXCEPTION 'test failure' USING ERRCODE='23514';
                END IF; RETURN NEW; END $$""")
            db.execute("""CREATE TRIGGER fail_index BEFORE INSERT ON org_note_terms
                       FOR EACH ROW EXECUTE FUNCTION fail_index()""")
            with self.assertRaises(IntegrityError):
                knowledge.supersede(db,original,title="AuxPoW breakindex",body="replacement",source="review",now=150)
            self.assertEqual([r["id"] for r in knowledge.search(db,"auxpow")],[original])
            self.assertEqual(db.execute("SELECT count(*) FROM org_notes").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM unrelated").fetchone()[0],1)
            raise InterruptedError
        self.assertEqual(self.find(),[])
        self.assertEqual(self.rows("SELECT count(*) FROM org_note_terms")[0][0],0)
        with org_store.database(self.path) as db:
            self.assertFalse(db.table_exists("unrelated"))

    def test_retries_cannot_change_audience_or_revive_superseded_or_withdrawn_notes(self):
        old = self.note(kind="core", group_id="lead")
        self.assertEqual(self.note(kind="core", group_id="lead", now=200), old)
        self.assertEqual(self.find()[0]["created_at"], 100)
        update = dict(title="Bridge review", body="Revised guidance.", source="Second review", now=300)
        new = self.mutate(knowledge.supersede, old, **update)
        self.assertNotEqual(old, new)
        self.assertEqual(self.mutate(knowledge.supersede, old, **update), new)
        self.assertEqual(self.note(kind="core", group_id="lead", now=400), old)
        self.assertEqual(self.find("auxpow"), [])
        self.assertEqual(self.find(sector="engineering"), [])
        row, = self.find("bridge", sector="engineering", group_ids=["lead"])
        self.assertEqual((row["kind"],row["group_id"],row["shared"]), ("core","lead",False))
        with self.assertRaises(ValueError):
            self.mutate(knowledge.supersede, old, **{**update, "title":"Stale change"})
        with self.assertRaises(ValueError):
            self.mutate(knowledge.withdraw, old, now=400)
        self.assertTrue(self.mutate(knowledge.withdraw, new, now=500))
        self.assertFalse(self.mutate(knowledge.withdraw, new, now=501))
        self.assertEqual(self.note(kind="core", group_id="lead", **update), new)
        self.assertEqual(self.find(), [])
        self.assertEqual(self.find("bridge"), [])
        with self.assertRaises(ValueError):
            self.mutate(knowledge.supersede, new, **{**update, "now":600})
        history = self.rows("SELECT id,superseded_by,withdrawn_at FROM org_notes ORDER BY id")
        self.assertEqual([tuple(row) for row in history], [(old,new,None),(new,None,500)])
        self.assertEqual(self.rows("SELECT count(*) FROM org_note_terms")[0][0], 0)

    def test_thousands_of_notes_do_not_hide_an_old_hit_or_expand_the_result_cap(self):
        original = self.note("Unique calibration", body="Merge mining", now=1)
        with org_store.database(self.path,write=True) as db:
            for i in range(2000):
                knowledge.remember(db,sector="engineering",kind="note",title=f"Release candidate {i}",
                                   body="A test observation.",source="Local fixture",now=i+2)
        self.assertEqual(self.find("Merge mining", sector="engineering")[0]["id"], original)
        for query in ("", "release"):
            rows = self.find(query, limit=10000)
            self.assertEqual(len(rows), knowledge.MAX_RESULTS)
            self.assertEqual(rows[0]["title"], "Release candidate 1999")

    def test_corrections_keep_authors_and_explicit_later_credit(self):
        original=self.note(group_id="protocol")
        with org_store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_authors VALUES(%s,%s)",(original,"protocol"))
        chain=[original]
        for i in range(4):
            edit=dict(title="Correction",body=f"Evidence revision {i}",source="New reference",now=110+i)
            key=self.mutate(knowledge.supersede,chain[-1],**edit)
            self.assertEqual(self.mutate(knowledge.supersede,chain[-1],**edit),key)
            self.assertEqual(self.rows("SELECT author FROM org_authors WHERE note_id=%s",(key,))[0][0],
                             "protocol" if i<3 else "reviewer")
            chain.append(key)
            if i==2:
                with org_store.database(self.path,write=True) as db:
                    db.execute("UPDATE org_authors SET author='reviewer' WHERE note_id=%s",(key,))
        cold=reopen_workspace(self,self.path)
        with org_store.database(cold) as db:
            self.assertEqual(dict(db.execute("SELECT note_id,author FROM org_authors")),
                             dict(zip(chain,["protocol"]*3+["reviewer"]*2)))

    def test_simultaneous_retries_converge_and_stale_edits_cannot_branch(self):
        start = Barrier(2, timeout=5)

        def edit(revision):
            start.wait()
            with org_store.database(self.path,write=True) as db:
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
        self.assertEqual(self.rows("SELECT count(*) FROM org_notes")[0][0], 2)
