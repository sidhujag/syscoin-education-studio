"""Deterministic sentence-search fixtures. No model files, subprocesses or network."""
from contextlib import closing
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_knowledge as knowledge, org_semantic as semantic, org_store as store
from studio.org_store import connect
from tests import seeded_roster


class Vectors:
    def __init__(self, tag="fixture-a"):
        self.tag = tag
        self.blocked = True

    def encode(self, texts, *, query=False):
        def vector(text):
            if self.blocked and "unsupported" in text:
                return None
            xy = (1, 0) if query or "stronghit" in text else (.6, .8) if "weakhit" in text else (0, 1)
            return self.tag, pack("=ff", *xy)
        return [vector(text) for text in texts]


class SQLiteThreshold(TestCase):
    def test_statement_failure_requests_full_screen(self):
        import sqlite3
        from unittest.mock import Mock
        db = Mock()
        db.vectors = None
        db.execute.side_effect = sqlite3.OperationalError("temporary fixture failure")
        with self.assertLogs(semantic.LOG):
            self.assertIsNone(semantic.possible_notes(
                db, "n.id=?", (7,), ("fixture", pack("=ff", 1, 0))))
        db.execute.assert_called_once()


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


class NativeRankScope(TestCase):
    def test_corrupt_duplicate_link_never_ranks_unauthorized_source(self):
        import sqlite3
        from contextlib import nullcontext
        from unittest.mock import Mock
        from studio import pg_vectors

        pg = Mock()
        pg.transaction.side_effect = nullcontext
        pgvector = pg_vectors.Store(pg)
        model = "fixture-384"
        raw = pack("=f", 1).ljust(1536, b"\0")
        vector = (model, raw)
        binary = b"\x01\x80\0\0" + pack(">f", 1).ljust(1536, b"\0")
        weaker = b"\x01\x80\0\0" + pack(">ff", .6, .8).ljust(1536, b"\0")
        with closing(sqlite3.connect(":memory:", factory=pg_vectors.Snapshot)) as db:
            db.execute("CREATE TABLE org_notes(id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE org_vectors(family,ref,part,model,vector)")
            db.executemany("INSERT INTO org_notes VALUES(?)", [(1,), (2,), (3,)])
            # The malformed cache links authorized 1 and excluded 2 to the
            # same document; PostgreSQL's actual source for doc 12 is 2.
            db.executemany("INSERT INTO org_vectors VALUES('note',?,'@windows:1',?,?)",
                           [(1, "pgvector:" + model, 12), (2, "pgvector:" + model, 12),
                            (3, "pgvector:" + model, 34)])
            db.vectors = pgvector

            # The native metadata confirms exact owner and canonical count
            # before ranking. Still simulate a faulty result from that scan:
            # current-but-unauthorized (2,12) and a changed link (3,12)
            # cannot influence hybrid rank or become results.
            pg.execute.return_value = [(12, "note", "2", model, 1), (34, "note", "3", model, 1)]
            with patch.object(pgvector, "_rank", return_value=[
                (12, "2", "0", binary), (12, "3", "0", binary), (34, "3", "0", weaker)
            ]):
                hits = semantic.notes(db, "n.id IN (1,3)", (), vector, 4)
                self.assertEqual(semantic.notes(db, "n.id=1", (), vector, 4), {})
            self.assertEqual(list(hits), [3])
            self.assertAlmostEqual(hits[3][0], .6, places=5)

            # The native query must bind *both* selected IDs and sources
            # before calculating its leading windows. Mock the real SQL
            # filtering contract, including the leading result limit.
            def executed(sql, params, **options):
                response = Mock()
                if "GROUP BY doc,family,source,model" in sql:
                    self.assertEqual(params, ([12, 34],))
                    return [(12, "note", "2", model, 1), (34, "note", "3", model, 1)]
                if "ORDER BY d LIMIT" in sql:
                    candidates = [(12, "2", "0", -1.), (34, "3", "0", -.6)]
                    if "USING(doc,source)" in sql and isinstance(params[1], list):
                        pairs = set(zip(params[1], params[2]))
                        self.assertEqual(pairs, {(34, "3")})
                        rows = [c for c in candidates if c[:2] in pairs]
                    else:
                        # Model the prior doc-only query.
                        rows = [(doc, part, d) for doc, source, part, d in candidates]
                    response.fetchall.return_value = rows[:params[-1]]
                elif "vector_send" in sql:
                    response.fetchall.return_value = [(34, "3", "0", weaker)]
                    self.assertIn("USING(doc,source,part)", sql)
                else:
                    raise AssertionError("Unexpected native rank SQL")
                return response
            pg.execute.side_effect = executed
            hits = semantic.notes(db, "n.id IN (1,3)", (), vector, 1)
            self.assertEqual(list(hits), [3])
            self.assertAlmostEqual(hits[3][0], .6, places=5)

            # A final lookup must actually revalidate the exact marker rather
            # than reuse the pre-rank SQLite authorization result.
            def invalidated(*args):
                db.execute("UPDATE org_vectors SET part='@windows:2' WHERE family='note' AND ref=3")
                return [(34, "3", "0", weaker)]
            with patch.object(pgvector, "_rank", side_effect=invalidated):
                self.assertEqual(semantic.notes(db, "n.id IN (1,3)", (), vector, 1), {})

    def test_malformed_opaque_links_do_not_poison_valid_native_ranking(self):
        import sqlite3
        from contextlib import nullcontext
        from unittest.mock import Mock
        from studio import pg_vectors

        pg = Mock()
        pg.transaction.side_effect = nullcontext
        model = "fixture-384"
        raw = pack("=f", 1).ljust(1536, b"\0")
        binary = b"\x01\x80\0\0" + pack(">f", 1).ljust(1536, b"\0")
        with closing(sqlite3.connect(":memory:", factory=pg_vectors.Snapshot)) as db:
            db.execute("CREATE TABLE org_notes(id INTEGER PRIMARY KEY)")
            db.execute("CREATE TABLE org_vectors(family,ref,part,model,vector)")
            db.executemany("INSERT INTO org_notes VALUES(?)", [(1,), (2,), (3,), (4,), (5,)])
            db.executemany("INSERT INTO org_vectors VALUES('note',?,'@windows:1',?,?)",
                           [(i, "pgvector:" + model, link) for i, link
                            in enumerate((12, "not-a-bigint", 0, -4, b"bad"), 1)])
            db.vectors = pg_vectors.Store(pg)

            def executed(sql, params, **options):
                reply = Mock()
                if "GROUP BY doc,family,source,model" in sql:
                    self.assertEqual(params, ([12],))
                    return [(12, "note", "1", model, 1)]
                if "ORDER BY d LIMIT" in sql:
                    # Old group_concat emitted "12,not-a-bigint,...", a
                    # PostgreSQL bigint[] cast failure that dropped note 1.
                    if not isinstance(params[1], list) or params[1:3] != ([12], ["1"]):
                        raise ValueError("Invalid opaque cache link")
                    reply.fetchall.return_value = [(12, "1", "0", -1.)]
                else:
                    self.assertEqual(params[:3], ([12], ["1"], ["0"]))
                    reply.fetchall.return_value = [(12, "1", "0", binary)]
                return reply
            pg.execute.side_effect = executed
            self.assertEqual(semantic.notes(db, "1=1", (), (model, raw), 4), {1: (1.0, "0")})


class SemanticMemory(TestCase):
    def setUp(self):
        for operation in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(operation, side_effect=AssertionError("Offline only")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "memory.db"
        seeded_roster.init(self.path, 100)
        self.db = self.enterContext(closing(connect(self.path)))
        self.db.execute("PRAGMA foreign_keys=ON")
        self.index = semantic.Index(Vectors())

    def note(self, title, body="stronghit", sector="engineering", **scope):
        return knowledge.remember(self.db, sector=sector, kind="note", title=title,
                                  body=body, source="Fixture", now=101, **scope)

    def update(self, limit=500):
        self.db.commit()
        return self.index.update(self.path, limit=limit)

    def ids(self, actor="auxpow", **options):
        who = store.member(self.db, actor)
        rows = knowledge.search(self.db, "needleword", sector=who["sector"], member_id=actor,
                                group_ids=store.ancestors(self.db, who),
                                vector=self.index.query("needleword"), **options)
        return [row["id"] for row in rows]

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
                state = semantic.status(self.db, self.index, self.index.query("needleword"), options=options)
                self.assertEqual(state, dict(mode="hybrid", used=True, indexed=1, total=1))

    def test_idle_checks_probe_indexed_records_without_rescanning_each_family(self):
        ids = [self.note(f"Already indexed {i}", member_id="auxpow") for i in range(256)]
        self.update()
        self.db.execute("UPDATE org_vectors SET ref=CAST(ref AS TEXT) WHERE family='note' AND ref=?",
                        (ids[0],))
        options = dict(only_scope="personal", sector="engineering", member_id="auxpow")
        # Count approximate SQLite VM instructions, not wall time. A family
        # scan for each note uses over 300k per query on this fixture.
        ticks = []
        self.db.set_progress_handler(lambda: ticks.append(1), 1000)
        try:
            self.assertEqual(semantic._pending(self.db, "note", 6, 0), [])
            state = semantic.status(self.db, self.index, None, options=options)
        finally:
            self.db.set_progress_handler(None, 0)
        self.assertLess(len(ticks), 100)
        self.assertEqual((state["total"], state["indexed"]), (256, 256))
        missing = self.note("Still needs indexing", member_id="auxpow")
        pending = semantic._pending(self.db, "note", 6, 0)
        self.assertEqual([r["id"] for r in pending], [missing])
        self.assertEqual(self.update(), 1)

    def test_lexical_and_semantic_hits_merge_once_and_locate_late_windows(self):
        lexical = self.note("needleword", "unrelated")
        both = self.note("needleword combined")
        tail = self.note("Long example", "plain " * 340 + "stronghit")
        self.update()
        rows = knowledge.search(self.db, "needleword", vector=self.index.query("needleword"))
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
        self.assertFalse(self.db.execute("SELECT 1 FROM org_vectors WHERE model='fixture-a'").fetchone())
        self.update()
        self.assertEqual(self.ids(), [second, first])
        old = Vectors().encode(["stronghit"])[0]
        self.assertEqual(knowledge.search(self.db, "needleword", vector=old), [])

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
        self.assertFalse(self.db.execute("SELECT 1 FROM org_vectors WHERE model='fixture-a'").fetchone())

    def test_unsupported_part_does_not_occupy_a_slot_forever_or_block_other_families(self):
        skipped = self.note("First", "unsupported stronghit")
        second = self.note("Second")
        self.db.execute("""INSERT INTO org_turns(id,member_id,epoch,started_at,deadline,model,status)
                           VALUES (1,'rpc',1,100,101,'fixture','done')""")
        self.db.execute("INSERT INTO org_outlooks VALUES(1,'rpc','stronghit',101)")
        self.db.execute("""INSERT INTO org_traits(id,member_id,kind,text,why,at)
                           VALUES(1,'rpc','habit','stronghit','Fixture',101)""")
        self.update(1)
        families = {r[0] for r in self.db.execute("SELECT DISTINCT family FROM org_vectors")}
        self.assertEqual(families, {"person", "outlook", "trait"})
        self.update(1)
        self.assertEqual(self.ids(), [second])
        self.index.encoder.blocked = False
        self.update(1)
        self.assertEqual(self.ids(), [second, skipped])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_vectors WHERE family='note' AND ref=?",
                                         (skipped,)).fetchone()[0], 2)

    def test_directory_never_matches_private_notes_or_removed_people(self):
        self.note("Private", member_id="rpc")
        self.db.execute("UPDATE org_members SET interests='weakhit' WHERE id='protocol'")
        self.db.execute("UPDATE org_members SET role='stronghit' WHERE id='auxpow'")
        self.update()
        query = self.index.query("needleword")

        def find(visible=None):
            return semantic.people(self.db, "needleword", query, visible=visible, limit=1)

        self.assertEqual(find()[0]["id"], "auxpow")
        self.assertEqual(find(["protocol", "rpc"]), [{"id":"protocol", "reason":"Interests · weakhit"}])
        self.assertEqual(find([]), [])
        store.retire(self.db, 102, store.member(self.db, "auxpow"), "Fixture.", False, owner=True)
        self.assertEqual(find()[0]["id"], "protocol")
        self.assertEqual(find(["rpc"]), [])

    def test_merger_preserves_team_scope_then_replacement_and_withdrawal_remove_vectors(self):
        team = self.note("Methods", group_id="protocol")
        self.note("Private journal", member_id="protocol")
        self.update()
        store.retire(self.db, 102, store.member(self.db, "protocol"), "Merge.", False, owner=True)
        self.assertEqual(self.ids("engineering"), [team])
        self.assertEqual(self.ids("auxpow"), [team])
        self.assertEqual(self.ids("rpc"), [])
        updated = knowledge.supersede(self.db, team, title="Revision", body="stronghit", source="Fixture", now=103)
        self.assertEqual(self.ids(), [])
        self.update()
        self.assertEqual(self.ids(), [updated])
        self.assertEqual(self.ids("rpc"), [])
        knowledge.withdraw(self.db, updated, now=104)
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_vectors WHERE family='note' AND ref IN (?,?)",
                                         (team, updated)).fetchone())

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
        self.assertFalse(self.db.execute("""SELECT 1 FROM org_vectors WHERE family='note'
                                         OR (family='person' AND ref='rpc')""").fetchone())
        self.update()
        people = semantic.people(self.db, "needleword", self.index.query("needleword"))
        self.assertEqual([p["id"] for p in people], ["rpc"])
