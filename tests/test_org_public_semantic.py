"""Offline vectors over public sources only, including a real signed placement."""
from hashlib import sha256
from struct import pack
from unittest import TestCase
import os
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_resources, agent_shared
from studio import guide_sources, org_field_reports, org_guide_catalog as catalog, org_guides as guides
from studio import org_multilingual, org_peers, org_semantic as semantic, org_store as store
from tests import test_peer_placement
from tests.native_pg_fixture import reopen_workspace
from tests.native_pg_fixture import SyntheticVectorEncoder as Vectors


GUIDE = dict(title="Sound measurements", summary="A stronghit frequency example.",
             example="Measure the signal twice.", version="1", checked="2026-12-19",
             url="https://docs.example.invalid/audio")
OTHER = dict(GUIDE, title="OpenAI SDK", summary="A weakhit example.",
             url="https://docs.example.invalid/SDK")
QUERY = "¿Cómo se comprueba el tono?"


class Encoder(Vectors):
    def __init__(self, tag="fixture-a"):
        super().__init__(tag)
        self.documents = []
        self.queries = []

    def encode(self, texts, *, query=False):
        (self.queries if query else self.documents).append(list(texts))
        return super().encode(texts, query=query)


class PublicIndex(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,STUDIO_PGVECTOR="1"))
        self.enterContext(patch.object(guide_sources, "OFFICIAL", (GUIDE, OTHER)))
        self.f = f = test_peer_placement.Placement()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.path = f.path
        with self.path.pool.connection() as pg:
            self.assertTrue(pg.execute("SELECT to_regtype('studio_extensions.vector') IS NOT NULL").fetchone()[0],
                            "Native public semantic tests require local pgvector")
        self.encoder = Encoder()
        self.index = semantic.Index(self.encoder, public=True)
        self.vector = self.index.query(QUERY)
        # Mark the ordinary families current so the next batch is entirely public.
        personal = semantic.Index(Vectors())
        personal.update(self.path, limit=500)
        self.assertEqual(personal.update(self.path), 0)

    def read(self, query=QUERY, **kw):
        with store.database(self.path) as db:
            return guides.references(db, self.f.now, "coordinator", query, **kw)

    def reports(self, *bodies):
        with self.f.db() as db:
            for body in bodies:
                key = db.execute("""INSERT INTO org_peer_entries(
                    goal,actor,seat,name,created,kind,target,audience,circle,details,state)
                    VALUES('knowledge','coordinator','seat','Aster',%s,'lesson',0,'studio','{}','{}','active') RETURNING id""",
                    (self.f.now,)).fetchone()[0]
                db.execute("""INSERT INTO org_field_reports(id,topic,title,title_key,body,body_hash,author,identity,created,withdrawn)
                    VALUES(%s,'Acoustics','A recording','a recording',%s,%s,'coordinator',%s,%s,NULL)""",
                    (key, body, sha256(body.encode()).digest(), "Hidden identity "+str(key), self.f.now))

    def test_signed_history_uses_one_query_for_both_sources_and_rechecks_authority(self):
        f = self.f
        other = f.submit("Lin")
        f.call(f.decision())
        f.service.swarm.org_index = self.index
        author = agent_resources.Client(f.agent, f.exchange)
        grant = author.sync()["grant"]
        key = next(m["key"] for m in agent_shared.menu(f.agent, f.exchange)
                   if m["method"] == "reference_guides")
        item = dict(kind="lesson", title="Field observation", body="A stronghit response during calibration.")
        target = author.publish(item, grant=grant, operation="publish", knowledge=key)["id"]
        self.index.update(self.path, limit=500)
        self.encoder.queries.clear()

        def page(agent, query):
            return agent_arrival.call(agent, "history", agent_history.selector(query), f.exchange)["result"]["library"]

        result = page(other, QUERY)
        self.assertEqual([g["title"] for g in result["guides"]], [GUIDE["title"],OTHER["title"]])
        row, = result["lessons"]
        self.assertEqual((row["id"],row["body"],row["verified"]), (target,item["body"],False))
        self.assertNotIn("identity", row)
        literal = page(other, "@guides:"+QUERY)
        self.assertNotIn("lessons", literal)
        self.assertNotIn("guides", literal)
        self.assertEqual(page(other, "@guides:Field observation")["lessons"], [row])
        self.assertEqual(self.encoder.queries, [[QUERY]])

        reader = agent_resources.Client(other, f.exchange)
        event = reader.knowledge(grant=reader.catalog()["resources"]["knowledge"],
                                 purpose="Check the reported source", query="Calibration")["use"]
        author.restrict(event, operation="hold", reason="Check the source")
        self.encoder.queries.clear()
        held = page(other, QUERY)
        self.assertNotIn("lessons", held)
        self.assertNotIn("guides", held)
        self.assertEqual(page(other, "@guides:OpenAI")["guides"][0]["title"], OTHER["title"])
        self.assertEqual(self.encoder.queries, [])
        self.assertEqual(page(f.agent, QUERY)["lessons"], [row])
        author.withdraw(target, grant=grant, operation="withdraw")
        self.assertNotIn("lessons", page(f.agent, QUERY))
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='lesson'").fetchone())

    def test_public_report_listing_and_literal_hits_keep_their_position(self):
        f = self.f
        author = agent_resources.Client(f.agent, f.exchange)
        grant = author.sync()["grant"]
        key = next(m["key"] for m in agent_shared.menu(f.agent, f.exchange)
                   if m["method"] == "reference_guides")
        ids = []
        for title, body in (("Frequency", "A stronghit response."),
                            ("Calibration", "A weakhit response."), ("Recordings", "An ordinary test.")):
            item = dict(kind="lesson", title=title, body=body)
            ids.append(author.publish(item, grant=grant, operation=title, knowledge=key)["id"])
        self.index.update(self.path)
        with store.database(self.path) as db:
            scope = org_peers._current(db, "coordinator", f.now)

            def matches(query, limit=6):
                rows = org_field_reports.matches(scope, query, limit, vector=self.vector)
                return [row["id"] for row in rows]

            self.assertEqual(matches(""), ids[::-1])
            self.assertEqual(matches("@guides:Calibration"), [ids[1]])
            self.assertEqual(matches("Calibration", 1), [ids[1]])
            self.assertEqual(matches("Calibration"), [ids[1], ids[0]])
            self.assertEqual(matches(QUERY), ids[:2])

    def test_hosted_opt_in_uses_one_existing_batch_and_empty_report_catalog(self):
        with self.f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_field_reports").fetchone())
            self.assertEqual(semantic.lessons(db, self.vector), [])
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='guide'").fetchone())
            for action in ("share", "share_studio"):
                row = dict(title="Member "+action, summary="Member text", example="", url=GUIDE["url"],
                           action=action, id=0, revision=0, source_note=0)
                result = guides.apply(db, store.member(db, "coordinator"), {}, dict(guide=row), self.f.now)
                self.assertIn("Shared", result)
        with patch.object(org_multilingual, "location", return_value=self.f.root), \
             patch.object(org_multilingual, "Multilingual", return_value=self.encoder):
            hosted = semantic.hosted_index()
        self.assertEqual(hosted.update(self.path), 2)
        self.assertEqual(hosted.update(self.path), 0)
        self.assertEqual(self.encoder.documents, [[c[k] for c in (GUIDE, OTHER)
                                                   for k in ("title", "summary", "example")]])
        self.assertEqual(self.encoder.queries, [[QUERY]])
        with store.database(self.path) as db:
            self.assertEqual(semantic.guides(db, self.vector), [0, 1])
            self.assertFalse(db.execute("SELECT 1 FROM org_field_reports").fetchone())
        self.reports("stronghit signal")
        self.assertEqual(hosted.update(self.path), 1)
        self.assertEqual(self.encoder.documents[-1], ["Acoustics A recording", "stronghit signal"])
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [1])

    def test_exact_first_fallback_deduplicated_and_explicit_selectors_ignore_vectors(self):
        self.index.update(self.path)
        self.assertEqual(self.read(), [])
        hit, other = self.read(vector=self.vector, shared=False)
        self.assertEqual([hit["title"],other["title"]], [GUIDE["title"],OTHER["title"]])
        self.assertNotIn("position", hit)
        self.assertEqual(self.read("OpenAI", vector=self.vector), [other,hit])
        self.assertEqual(self.read("OpenAI", vector=self.vector, limit=1), [other])
        self.assertEqual(self.read(vector=("other-model", self.vector[1])), [])
        self.assertEqual(self.read(vector=(self.vector[0], pack("=ff", .4, -.916515).ljust(1536,b"\0"))), [])
        with patch.object(semantic, "guides", side_effect=AssertionError("Literal selector")):
            self.assertEqual(self.read("@guides:OpenAI", vector=self.vector), [other])
            self.assertEqual(self.read("@guides:"+QUERY, vector=self.vector), [])
            self.assertEqual(self.read("@guides", vector=self.vector), [hit,other])
            self.assertEqual(self.read("", vector=self.vector), [])
        self.assertEqual(self.encoder.queries, [[QUERY]])

    def test_changed_catalog_and_concurrent_report_withdrawal_cannot_publish_stale_windows(self):
        self.reports("stronghit recorded outcome")
        encode = self.encoder.encode
        def delayed(texts):
            with patch.object(guide_sources, "OFFICIAL", (dict(GUIDE, summary="No match"),)), \
                 patch.object(catalog, "REVISION", catalog.REVISION+1), self.f.db() as db:
                catalog.upgrade(db)
                db.execute("UPDATE org_field_reports SET withdrawn=%s", (self.f.now,))
            return encode(texts)
        with patch.object(self.encoder, "encode", side_effect=delayed):
            self.assertEqual(self.index.update(self.path), 0)
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family IN ('guide','lesson')").fetchone())
            self.assertEqual(semantic.lessons(db, self.vector), [])
        self.assertEqual(self.index.update(self.path), 1)
        self.assertEqual(self.read(vector=self.vector), [])

    def test_removing_or_replacing_a_source_retires_canonical_refs(self):
        self.reports("stronghit", "weakhit", "stronghit")
        self.index.update(self.path)
        with self.f.db() as db:
            from psycopg import IntegrityError
            with self.assertRaises(IntegrityError), db.transaction():
                db.execute("UPDATE org_vectors SET ref='0'||ref WHERE family='lesson'")
            self.assertEqual(semantic.lessons(db, self.vector), [3, 1, 2])
            self.assertEqual(semantic.lessons(db, self.vector, limit=1), [3])
            db.execute("UPDATE org_field_reports SET withdrawn=12 WHERE id=2")
            db.execute("DELETE FROM org_field_reports WHERE id=1")
            db.execute("UPDATE org_field_reports SET body='A correction' WHERE id=3")
            self.assertEqual(semantic.lessons(db, self.vector), [])
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='lesson'").fetchone())
        with patch.object(guide_sources, "OFFICIAL", ()):
            self.assertEqual(self.read(vector=self.vector), [])
            with patch.object(catalog, "REVISION", catalog.REVISION+1), self.f.db() as db:
                catalog.upgrade(db)
                self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='guide'").fetchone())
        self.assertEqual(self.index.update(self.path), 1)
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [])

    def test_partial_windows_retry_and_wrap_to_position_zero_after_an_unsupported_part(self):
        self.reports("plain " * 100 + "unsupported stronghit", "weakhit")
        with self.f.db() as db:
            db.execute("UPDATE org_guide_catalog SET example='unsupported' WHERE position=0")
        self.assertEqual(self.index.update(self.path, limit=1), 0)
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family IN ('guide','lesson')").fetchone())
        self.assertEqual(self.index.update(self.path, limit=1), 2)
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [2])
            self.assertEqual(semantic.guides(db, self.vector), [1])
        self.encoder.blocked = False
        self.assertEqual(self.index.update(self.path, limit=1), 2)
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [1,2])
            self.assertEqual(semantic.guides(db, self.vector), [0,1])

    def test_old_encoder_cannot_publish_over_new_generation(self):
        self.reports("stronghit")
        current = semantic.Index(Encoder("newer"), public=True)
        encode = self.encoder.encode
        def replace(texts):
            current.update(self.path, limit=500)
            return encode(texts)
        with patch.object(self.encoder, "encode", side_effect=replace):
            self.assertEqual(self.index.update(self.path), 0)
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [])
            self.assertEqual(semantic.lessons(db, current.query(QUERY)), [1])
            self.assertEqual(semantic.guides(db, current.query(QUERY)), [0,1])

    def test_removed_report_during_encode_cannot_publish_stale_vector(self):
        self.reports("stronghit")
        encode = self.encoder.encode
        def remove(texts):
            with self.f.db() as db:
                db.execute("DELETE FROM org_field_reports")
            return encode(texts)
        with patch.object(self.encoder, "encode", side_effect=remove):
            self.assertEqual(self.index.update(self.path), 2)
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_field_reports").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='lesson'").fetchone())
        self.reports("No match")
        self.assertEqual(self.index.update(self.path), 1)
        with store.database(self.path) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [])

    def test_native_workspace_rolls_back_withdrawal_and_its_vectors_together(self):
        self.reports("stronghit")
        self.assertEqual(self.index.update(self.path), 3)
        cold = reopen_workspace(self, self.path)
        with self.assertRaises(InterruptedError), store.database(self.path,write=True) as db:
            db.execute("UPDATE org_field_reports SET withdrawn=1")
            self.assertEqual(semantic.lessons(db, self.vector), [])
            self.assertFalse(db.execute("SELECT 1 FROM org_vectors WHERE family='lesson'").fetchone())
            raise InterruptedError
        with store.database(cold) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [1])
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_field_reports SET withdrawn=2")
        with store.database(cold) as db:
            self.assertEqual(semantic.lessons(db, self.vector), [])

    def test_idle_and_ranked_reads_do_not_rescan_each_source_per_part(self):
        self.reports(*(["stronghit"]*256))
        self.assertEqual(self.index.update(self.path, limit=500), 258)
        with self.f.db() as db:
            self.assertEqual(semantic._pending(db, "lesson", 6, 0), [])
            self.assertEqual(semantic._pending(db, "guide", 6, None), [])
            self.assertEqual(semantic.lessons(db, self.vector), [256,255,254,253,252,251])
            # Native canonical reference lookup has a concrete composite index.
            # Inspect only this workspace relation's ordered, valid index
            # keys. pg_indexes invokes pg_get_indexdef on catalog relations,
            # including other concurrently disposed test schemas.
            self.assertTrue(db.execute("""SELECT 1 FROM pg_index i
                CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum,pos)
                JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.attnum
                WHERE i.indrelid=to_regclass('org_vectors') AND i.indisvalid
                AND i.indnkeyatts=3 AND k.pos<=i.indnkeyatts
                GROUP BY i.indexrelid
                HAVING array_agg(a.attname::text ORDER BY k.pos)=ARRAY['family','ref','part']""").fetchone())
        self.assertEqual(self.index.update(self.path), 0)
        self.assertEqual(semantic.Index(Encoder(), public=True).update(self.path), 0)
