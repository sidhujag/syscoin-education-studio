"""Deterministic sentence-search fixtures. No model files, subprocesses or network."""
import os
from struct import pack
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge as knowledge, org_semantic as semantic, org_store as store
from tests.native_pg_fixture import native_workspace, SyntheticVectorEncoder as Vectors


class OptionalSemantic(TestCase):
    def test_missing_optional_extension_leaves_lexical_search(self):
        from unittest.mock import Mock
        db=Mock()
        db.vectors=None
        self.assertEqual(semantic.possible_notes(db, "n.id=%s", (7,),
                                                 ("fixture", pack("=ff",1,0).ljust(1536,b"\0"))),set())
        db.execute.assert_not_called()


class NativeThreshold(TestCase):
    def test_opaque_links_return_only_a_superset_and_prefilter_failure_is_retryable(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        from studio import pg_vectors
        pg = Mock()
        pg.transaction.side_effect = nullcontext
        pg.execute.return_value.fetchall.return_value = [(12,), (77,)]
        local = Mock()
        # Duplicate links (for example a partially restored cache) must not
        # exclude either current reference at this unranked prefilter step.
        local.execute.return_value = [(1, "@windows:2", 12), (2, "@windows:1", 12), (3, "@windows:1", 34)]
        vector = ("fixture-384", pack("<f", 1).ljust(1536, b"\0"))
        store = pg_vectors.Store(pg)
        self.assertEqual(store.possible(local, "note", "source selector", (7,), vector, .28), {1, 2})
        local.execute.assert_called_once_with("source selector", ("pgvector:fixture-384", 7))
        sql, params = pg.execute.call_args.args
        self.assertNotIn("ORDER BY", sql.upper())
        self.assertNotIn("LIMIT", sql.upper())
        self.assertEqual(params[:3], ([12, 34], "fixture-384", "note"))
        self.assertAlmostEqual(params[-1], -.2799)
        pg.execute.side_effect = RuntimeError("unavailable")
        with self.assertLogs(pg_vectors.LOG):
            self.assertIsNone(store.possible(local, "note", "source selector", (7,), vector, .28))


class NativeSemanticFixture(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        self.path=self.enterContext(native_workspace("demo",now=100))
        with self.path.pool.connection() as pg:
            self.assertTrue(pg.execute("SELECT to_regtype('studio_extensions.vector') IS NOT NULL").fetchone()[0],
                            "Native semantic tests require disposable pgvector")
        self.index=semantic.Index(Vectors())

    def note(self,title,body="stronghit",sector="engineering",**scope):
        with store.database(self.path,write=True) as db:
            return knowledge.remember(db,sector=sector,kind="note",title=title,body=body,
                                      source="Fixture",now=101,**scope)

    def update(self,limit=500):
        return self.index.update(self.path,limit=limit)

    def ids(self,actor="auxpow",**options):
        with store.database(self.path) as db:
            who=store.member(db,actor)
            rows=knowledge.search(db,"needleword",sector=who["sector"],member_id=actor,
                                  group_ids=store.ancestors(db,who),vector=self.index.query("needleword"),**options)
            return [row["id"] for row in rows]

    def read(self,query,args=()):
        with store.database(self.path) as db:
            return db.execute(query,args).fetchall()

    def write(self,query,args=()):
        with store.database(self.path,write=True) as db:
            db.execute(query,args)


class NativeRankScope(NativeSemanticFixture):
    def test_duplicate_opaque_links_rejected_and_private_rows_never_rank(self):
        from psycopg import IntegrityError
        visible=self.note("Weak visible","weakhit",member_id="auxpow")
        other=self.note("Misbound candidate","ordinary",member_id="auxpow")
        hidden=self.note("Private high","stronghit",member_id="rpc")
        self.update()
        with store.database(self.path,write=True) as db:
            doc,=db.execute("SELECT vector FROM org_vectors WHERE family='note' AND ref=%s",(str(hidden),)).fetchone()
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_vectors SET vector=%s WHERE family='note' AND ref=%s",(doc,str(other)))
            # Native ranking must retain a weaker eligible result without ever
            # passing the private source through the selected relation.
            query=self.index.query("needleword")
            self.assertEqual(list(semantic.notes(db,"n.member_id=%s",("auxpow",),query,1)),[visible])
            # Even a faulty candidate row from the index cannot become an
            # authorized result at the final exact link check.
            original=db.vectors._rank
            with patch.object(db.vectors,"_rank",side_effect=lambda *a: [(doc,str(hidden),"0",b"ignored"),*original(*a)]):
                self.assertEqual(list(semantic.notes(db,"n.member_id=%s",("auxpow",),query,1)),[visible])

    def test_malformed_opaque_links_fail_native_constraints_and_keep_valid_neighbor(self):
        from psycopg import Error
        note=self.note("Visible",member_id="auxpow")
        self.update()
        with store.database(self.path,write=True) as db:
            for bad in ("not-a-bigint",0,-4,b"bad"):
                with self.subTest(bad=bad),self.assertRaises(Error),db.transaction():
                    db.execute("UPDATE org_vectors SET vector=%s WHERE family='note' AND ref=%s",(bad,str(note)))
            for bad in ("0"+str(note),"9223372036854775808","bad"):
                with self.subTest(ref=bad),self.assertRaises(Error),db.transaction():
                    db.execute("UPDATE org_vectors SET ref=%s WHERE family='note' AND ref=%s",(bad,str(note)))
            self.assertEqual(list(semantic.notes(db,"n.id=%s",(note,),self.index.query("needleword"),1)),[note])

    def test_vector_source_statement_error_leaves_outer_workspace_usable(self):
        from studio import pg_vectors
        note=self.note("Current lexical note",member_id="auxpow")
        self.update()
        query=self.index.query("needleword")
        # A real native error occurs in the authoritative selector, rather
        # than the optional vector table. Both fallbacks must restore the
        # outer transaction before the caller can read anything else.
        active="n.id=%s AND n.id/(n.id-n.id)=1"
        with store.database(self.path) as db:
            with self.assertLogs(pg_vectors.LOG):
                self.assertIsNone(semantic.possible_notes(db,active,(note,),query))
            self.assertEqual(db.execute("SELECT 1").fetchone()[0],1)
            with self.assertLogs(pg_vectors.LOG):
                self.assertEqual(semantic.notes(db,active,(note,),query,1),{})
            self.assertEqual(db.execute("SELECT 1").fetchone()[0],1)
            lexical=knowledge.search(db,"Current lexical note",sector="engineering",member_id="auxpow")
            self.assertIn(note,[row["id"] for row in lexical])
            self.assertEqual(semantic.possible_notes(db,"n.id=%s",(note,),query),{note})
            self.assertEqual(list(semantic.notes(db,"n.id=%s",(note,),query,1)),[note])

    def test_native_link_batches_preserve_exact_rank_and_authority(self):
        from studio import pg_vectors
        with store.database(self.path,write=True) as db:
            def add(title,body,member):
                return knowledge.remember(db,sector="engineering",kind="note",title=title,
                    body=body,source="Fixture",now=101,member_id=member)
            valid=[add(f"Weak visible {i}","weakhit","auxpow") for i in range(520)]
            hidden=add("Private strong","stronghit","rpc")
            damaged=add("Damaged strong","stronghit","auxpow")
        self.update(600)
        query=self.index.query("needleword")
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_vectors SET part='@windows:99' WHERE family='note' AND ref=%s",(str(damaged),))
            # Independent exhaustive Python ranking of every exact valid
            # stored window. No candidate shortlist or new batching helper.
            rows=db.execute("""SELECT source,part,studio_extensions.vector_send(embedding)
                FROM studio_vectors WHERE family='note' AND source=ANY(%s::text[]) AND model=%s""",
                ([str(ref) for ref in valid],query[0]))
            expected=semantic._best(((int(ref),part,pg_vectors._binary(raw)) for ref,part,raw in rows),query,520)
            self.assertEqual(list(expected),valid[::-1])
            with patch.object(db,"execute",wraps=db.execute) as executed:
                actual=semantic.notes(db,"n.member_id=%s",("auxpow",),query,520)
            self.assertEqual(list(actual.items()),list(expected.items()))
            self.assertNotIn(hidden,actual)
            self.assertNotIn(damaged,actual)
            # One authorized selector, two pre-ranking canonical probes and
            # two fresh returned-window probes. No per-reference N+1.
            self.assertLessEqual(executed.call_count,5)

    def test_final_exact_marker_rechecked_after_ranking(self):
        note=self.note("Visible",member_id="auxpow")
        self.update()
        with store.database(self.path,write=True) as db:
            original=db.vectors._rank
            def changed(*args):
                results=list(original(*args))
                db.execute("UPDATE org_vectors SET part='@windows:99' WHERE family='note' AND ref=%s",(str(note),))
                return results
            with patch.object(db.vectors,"_rank",side_effect=changed):
                self.assertEqual(semantic.notes(db,"n.id=%s",(note,),self.index.query("needleword"),1),{})


class SemanticMemory(NativeSemanticFixture):
    def test_stronger_private_decoys_do_not_displace_visible_notes_or_change_counts(self):
        expected = {"personal": self.note("Personal", "weakhit", member_id="auxpow"),
                    "team": self.note("Team", "weakhit", group_id="protocol"),
                    "sector": self.note("Sector", "weakhit"),
                    "shared": self.note("Shared", "weakhit", sector="marketing", shared=True)}
        for i in range(45):
            self.note(f"needleword {i}", member_id="rpc")
        self.note("Wrong sector", sector="marketing", member_id="auxpow")
        self.note("Other team", group_id="engineering-team")
        self.update()
        self.assertCountEqual(self.ids(), expected.values())
        for scope, ident in expected.items():
            with self.subTest(scope=scope):
                self.assertEqual(self.ids(only_scope=scope, limit=1), [ident])
                options = dict(only_scope=scope, sector="engineering", member_id="auxpow", group_ids=["protocol"])
                with store.database(self.path) as db:
                    state = semantic.status(db, self.index, self.index.query("needleword"), options=options)
                self.assertEqual(state, dict(mode="hybrid", used=True, indexed=1, total=1))

    def test_idle_checks_probe_indexed_records_without_rescanning_each_family(self):
        ids = [self.note(f"Already indexed {i}", member_id="auxpow") for i in range(256)]
        self.update()
        options = dict(only_scope="personal", sector="engineering", member_id="auxpow")
        with store.database(self.path) as db:
            self.assertEqual(semantic._pending(db, "note", 6, 0), [])
            state=semantic.status(db,self.index,None,options=options)
            self.assertTrue(db.execute("""SELECT 1 FROM pg_indexes
                WHERE schemaname=current_schema() AND tablename='org_vectors'
                AND indexdef LIKE '%%(family, ref, part)%%'""").fetchone())
        self.assertEqual((state["total"], state["indexed"]), (256, 256))
        missing=self.note("Still needs indexing",member_id="auxpow")
        with store.database(self.path) as db:
            pending=semantic._pending(db,"note",6,0)
            self.assertEqual([r["id"] for r in pending],[missing])
        self.assertEqual(self.update(), 1)

    def test_lexical_and_semantic_hits_merge_once_and_locate_late_windows(self):
        lexical = self.note("needleword", "unrelated")
        both = self.note("needleword combined")
        tail = self.note("Long example", "plain " * 340 + "stronghit")
        self.update()
        with store.database(self.path) as db:
            rows = knowledge.search(db, "needleword", vector=self.index.query("needleword"))
        self.assertEqual([row["id"] for row in rows], [both, tail, lexical])
        self.assertGreater(rows[1]["match_offset"], 1500)
        self.assertEqual(self.ids(limit=1), [both])
        with patch.object(self.index.encoder, "encode", side_effect=RuntimeError), self.assertLogs(semantic.LOG):
            self.assertEqual(self.ids(), [both, lexical])

    def test_changed_model_discards_old_vectors_but_same_model_resumes(self):
        first, second = self.note("First"), self.note("Second")
        self.update()
        self.index = semantic.Index(Vectors())
        self.assertEqual(self.update(), 0)
        self.assertTrue(self.index.ready)
        self.index = semantic.Index(Vectors("fixture-b"))
        self.update(1)
        self.assertEqual(self.ids(), [first])
        self.assertFalse(self.read("SELECT 1 FROM org_vectors WHERE model='pgvector:fixture-a'"))
        self.update()
        self.assertEqual(self.ids(), [second, first])
        old = Vectors().encode(["stronghit"])[0]
        with store.database(self.path) as db:
            self.assertEqual(knowledge.search(db, "needleword", vector=old), [])

    def test_old_worker_cannot_replace_vectors_from_a_newer_model(self):
        note = self.note("Indexed during upgrade")
        replacement = semantic.Index(Vectors("fixture-b"))
        encode = self.index.encoder.encode

        def delayed(texts):
            replacement.update(self.path, limit=500)
            return encode(texts)

        with patch.object(self.index.encoder, "encode", side_effect=delayed):
            self.assertEqual(self.update(), 0)
        self.index = replacement
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.ids(), [note])
        self.assertFalse(self.read("SELECT 1 FROM org_vectors WHERE model='pgvector:fixture-a'"))

    def test_unsupported_part_does_not_occupy_a_slot_forever_or_block_other_families(self):
        skipped = self.note("First", "unsupported stronghit")
        second = self.note("Second")
        self.update(1)
        # Private historical outlook/trait stores were never current; only
        # the public person profile and notes are indexed here.
        families={r[0] for r in self.read("SELECT DISTINCT family FROM org_vectors")}
        self.assertEqual(families,{"person"})
        self.update(1)
        self.assertEqual(self.ids(),[second])
        self.index.encoder.blocked=False
        self.update(1)
        self.assertEqual(self.ids(),[second,skipped])
        self.assertEqual(self.read("SELECT count(*) FROM studio_vectors WHERE family='note' AND source=%s",(str(skipped),))[0][0],2)

    def test_directory_never_matches_private_notes_or_removed_people(self):
        self.note("Private", member_id="rpc")
        self.write("UPDATE org_members SET interests='weakhit' WHERE id='protocol'")
        self.write("UPDATE org_members SET role='stronghit' WHERE id='auxpow'")
        self.update()
        query = self.index.query("needleword")

        def find(visible=None):
            with store.database(self.path) as db:
                return semantic.people(db, "needleword", query, visible=visible, limit=1)

        self.assertEqual(find()[0]["id"], "auxpow")
        self.assertEqual(find(["protocol", "rpc"]), [{"id":"protocol", "reason":"Interests · weakhit"}])
        self.assertEqual(find([]), [])
        with store.database(self.path,write=True) as db:
            store.retire(db,102,store.member(db,"auxpow"),"Fixture.",False,owner=True)
        self.assertEqual(find()[0]["id"], "protocol")
        self.assertEqual(find(["rpc"]), [])

    def test_merger_preserves_team_scope_then_replacement_and_withdrawal_remove_vectors(self):
        team = self.note("Methods", group_id="protocol")
        self.note("Private journal", member_id="protocol")
        self.update()
        with store.database(self.path,write=True) as db:
            store.retire(db,102,store.member(db,"protocol"),"Merge.",False,owner=True)
        self.assertEqual(self.ids("engineering"), [team])
        self.assertEqual(self.ids("auxpow"), [team])
        self.assertEqual(self.ids("rpc"), [])
        with store.database(self.path,write=True) as db:
            updated=knowledge.supersede(db,team,title="Revision",body="stronghit",source="Fixture",now=103)
        self.assertEqual(self.ids(), [])
        self.update()
        self.assertEqual(self.ids(), [updated])
        self.assertEqual(self.ids("rpc"), [])
        with store.database(self.path,write=True) as db:
            knowledge.withdraw(db,updated,now=104)
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.read("SELECT 1 FROM org_vectors WHERE family='note' AND ref IN (%s,%s)",(str(team),str(updated))))

    def test_withdrawal_and_profile_edit_during_encoding_cannot_commit_stale_parts(self):
        note = self.note("A note")
        encode = self.index.encoder.encode

        def changed(texts):
            with store.database(self.path, write=True) as db:
                knowledge.withdraw(db, note, now=102)
                db.execute("UPDATE org_members SET role='stronghit' WHERE id='rpc'")
            return encode(texts)

        with patch.object(self.index.encoder, "encode", side_effect=changed):
            self.update()
        self.assertFalse(self.read("""SELECT 1 FROM org_vectors WHERE family='note'
                                         OR (family='person' AND ref='rpc')"""))
        self.update()
        with store.database(self.path) as db:
            people = semantic.people(db, "needleword", self.index.query("needleword"))
        self.assertEqual([p["id"] for p in people], ["rpc"])
