"""Scoped meaning search on a disposable Postgres workspace. No model or remote service."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_history, agent_resources, agent_shared, guide_sources
from studio import org_episodes, org_semantic, org_store, pg_workspace
from tests import test_org_public_semantic as public
from tests import seeded_roster, historical_workspace_fixture as hosted


class Encoder(public.Encoder):
    def encode(self, texts, *, query=False):
        # Preserve the normalized fixture's inner products in vector(384).
        return [(tag, raw.ljust(384 * 4, b"\0")) for tag, raw in super().encode(texts, query=query)]


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable loopback Postgres")
class VectorSources(TestCase):
    def setUp(self):
        from tests import test_pg_apps
        self.enterContext(patch.dict(os.environ, STUDIO_PGVECTOR="1"))
        self.apps = test_pg_apps.Apps()
        self.addCleanup(self.apps.doCleanups)
        self.apps.setUp()
        self.f = self.apps.f
        with self.f.pool.connection() as pg:
            if not pg.execute("SELECT to_regtype('studio_extensions.vector') IS NOT NULL").fetchone()[0]:
                self.skipTest("Requires studio_extensions.vector")
        self.enterContext(patch.object(guide_sources, "OFFICIAL", (public.GUIDE,)))
        self.index = org_semantic.Index(Encoder(), public=True)

    def indexed(self):
        with self.f.pool.connection() as pg:
            return {r[0] for r in pg.execute("SELECT DISTINCT family FROM studio_vectors")}

    def turn(self, db, member):
        return db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
            VALUES(?,1,1,2,'test','completed')""", (member,)).lastrowid

    def test_scoped_profiles_traits_and_past_outlooks(self):
        with seeded_roster.workspace():
            path = pg_workspace.Workspace(self.f.pool, None)
        with path.org_database(write=True) as db:
            for member, marker in (("auxpow", "weakhit"), ("rpc", "stronghit")):
                db.execute("UPDATE org_members SET interests=? WHERE id=?", (marker, member))
                hosted.seed_trait(db,member,self.turn(db,member),2,marker+" habit","A recent test",marker+" outlook")
            message = "The stronghit spindle arrived at noon."
            org_store.event(db, 3, "owner", "message", "An inquiry", message, peer="rpc")
        self.index.update(path, limit=500)
        self.assertFalse(any(message in batch for batch in self.index.encoder.documents))
        vector = self.index.query(public.QUERY)
        cold = pg_workspace.Workspace(self.f.cold_pool(), None)
        self.assertTrue({"person", "trait", "outlook"} <= self.indexed())
        with cold.org_database() as db:
            self.assertEqual(org_semantic.people(db, public.QUERY, vector, limit=1)[0]["id"], "rpc")
            hit, = org_semantic.people(db, public.QUERY, vector, visible=["auxpow"])
            self.assertEqual(hit["id"], "auxpow")
            # Preserve exact vector source scope on the retained rows, without
            # reconstructing an actor's now-local cognitive context centrally.
            trait, = db.execute("SELECT id FROM org_traits WHERE member_id=? AND ended_by IS NULL",("auxpow",)).fetchall()
            traits = org_semantic.matches(db, "trait", """SELECT t.id,v.part,v.vector AS link FROM org_traits t
                JOIN org_vectors v ON v.family='trait' AND v.ref=t.id AND v.model=?
                WHERE t.member_id=? AND t.ended_by IS NULL""", ("auxpow",), vector, 8)
            self.assertEqual(set(traits), {trait["id"]})
            outlooks = org_semantic.matches(db, "outlook", """SELECT o.id,v.part,v.vector AS link FROM org_outlooks o
                JOIN org_vectors v ON v.family='outlook' AND v.ref=o.id AND v.model=?
                WHERE o.member_id=?""", ("auxpow",), vector, 8)
            self.assertEqual([db.execute("SELECT body FROM org_outlooks WHERE id=?",(key,)).fetchone()[0]
                              for key in outlooks], ["weakhit outlook"])
            # A private DM is searchable by its recipient in memory, never in studio_vectors.
            episode, = org_episodes.statements(db, public.QUERY, 4, self.index, vector, member="rpc")
            self.assertEqual(episode["text"], message)
            self.assertTrue(any(message in batch for batch in self.index.encoder.documents))
            self.assertFalse(org_episodes.statements(db, public.QUERY, 4, self.index, vector, member="auxpow"))
        with path.org_database(write=True) as db:
            org_store.retire(db, 5, org_store.member(db, "rpc"), "Role ended", False)
            ended=self.turn(db,"auxpow")
            db.execute("""UPDATE org_traits SET ended_by=?,ended_at=5,ending_reason='No longer needed'
                          WHERE id=? AND member_id='auxpow' AND ended_by IS NULL""",(ended,trait["id"]))
        with cold.org_database() as db:
            self.assertEqual(tuple(db.execute("SELECT text,ended_by FROM org_traits WHERE id=?",(trait["id"],)).fetchone()),
                             ("weakhit habit",ended))
            self.assertEqual(db.execute("SELECT count(*) FROM org_traits WHERE member_id='rpc'").fetchone()[0],1)
            self.assertFalse(org_semantic.people(db, public.QUERY, vector, visible=["rpc"]))
        with self.f.pool.connection() as pg:
            self.assertFalse(pg.execute("""SELECT 1 FROM studio_vectors WHERE family='episode'
                OR (family='person' AND source='rpc') OR (family='trait' AND source=%s)""",
                (str(trait["id"]),)).fetchone())

    def test_signed_library_rechecks_model_and_withdrawal(self):
        self.apps.claim()
        agent, send = self.apps.agent, self.f.send
        author = agent_resources.Client(agent, send)
        grant = author.sync()["grant"]
        key = next(m["key"] for m in agent_shared.menu(agent, send) if m["method"] == "reference_guides")
        item = dict(kind="lesson", title="Field observation", body="A stronghit response during calibration.")
        target = author.publish(item, grant=grant, operation="publish", knowledge=key)["id"]
        self.f.service.swarm.org_index = self.index

        def page():
            result = agent_arrival.call(agent, "history", agent_history.selector(public.QUERY), send)
            return result["result"]["library"]

        self.index.update(self.f.workspace, limit=500)
        self.assertTrue({"guide", "lesson"} <= self.indexed())
        answer = page()
        self.assertEqual([g["title"] for g in answer["guides"]], [public.GUIDE["title"]])
        self.assertEqual([r["id"] for r in answer["lessons"]], [target])
        newer = org_semantic.Index(Encoder("next"), public=True)
        newer.update(self.f.workspace, limit=500)
        stale = page()
        self.assertNotIn("guides", stale)
        self.assertNotIn("lessons", stale)
        self.f.service.swarm.org_index = newer
        self.assertEqual(page(), answer)
        author.withdraw(target, grant=grant, operation="withdraw")
        current = page()
        self.assertNotIn("lessons", current)
        self.assertEqual(current["guides"], answer["guides"])
        access = self.f.api()["access"]
        self.f.api(dict(action="access", enabled=False, goal="Check builds", preview=access["preview"]))
        newer.encoder.queries.clear()
        request = agent_arrival._request(agent, "history", agent_history.selector(public.QUERY), "")
        self.assertEqual(self.f.worker.post("/api/studio?op=arrival", json=request).status_code, 409)
        self.assertFalse(newer.encoder.queries)
        with self.f.pool.connection() as pg:
            self.assertFalse(pg.execute("""SELECT 1 FROM studio_vectors
                WHERE family='lesson' OR model<>'next'""").fetchone())
