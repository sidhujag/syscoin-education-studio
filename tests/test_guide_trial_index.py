"""Actual signed guide cards and owner reads across a restored trial index."""
import json
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import guide_sources, org_guides, org_learning as studies, org_library_view, org_store as store
from studio.agent_resources import Client
from tests import test_org_learning as fixtures, test_peer_tasks
from tests.independent_fixtures import CARD


class CurrentGuideTrialIndex(TestCase):
    def fixture(self, postgres):
        f = self.f = test_peer_tasks.Tasks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p = p = f.p
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
                p.path = p.service.swarm.db_path = pg_workspace.Workspace(pool,None)
        self.author = f.ada.sync()["actor"]
        self.volunteer = f.bob.sync()["actor"]
        self.reviewer = f.dan.sync()["actor"]
        self.viewer = Client(f.bob.agent,p.exchange)
        self.enterContext(patch.object(guide_sources,"OFFICIAL",()))
        p.now += store.DAY
        with p.db() as db:
            studies.install(db)
            self.design = fixtures.with_control(db,p.now,fixtures.DESIGN,actor=self.volunteer)
            self.assertIn("Shared Studio",org_guides.apply(db,store.member(db,self.author),{},
                dict(guide=dict(CARD,action="share_studio",id=0,revision=0,source_note=0)),p.now))
        self.first = self.adopt(1)
        with p.db() as db:
            self.assertIn("v2",org_guides.apply(db,store.member(db,self.author),{},
                dict(guide=dict(CARD,action="trial_revision",id=1,revision=1,source_note=0,summary="Revised candidate")),p.now))
        self.second = self.adopt(2,prior_id=self.first["id"])
        self.grant = self.viewer.catalog()["resources"]["knowledge"]

    def propose(self, db, revision, **extra):
        return studies.act(db,self.p.now,self.volunteer,
            dict(self.design,action="propose",artifact=f"guide:1/v:{revision}",**extra))

    def act(self, db, row, action, actor, **fields):
        return studies.act(db,self.p.now,actor,dict(id=row["id"],revision=row["revision"],action=action,**fields))

    def adopt(self, revision, **extra):
        with self.p.db() as db:
            row = self.propose(db,revision,**extra)
            row = self.act(db,row,"start",self.volunteer)
            row = self.act(db,row,"observe","owner",**dict(fixtures.SAMPLE,source_ref=f"synthetic-observation-{row['id']}"))
            self.p.now = row["end"]
            row = studies.get(db,self.p.now,row["id"])
            row = self.act(db,row,"review",self.reviewer,decision="verify",reason="Synthetic independent counts checked.",
                           receipt=row["receipt"],evidence_ref=f"synthetic-review-{row['id']}")
            verdict = self.act(db,row,"decide",self.volunteer,**fixtures.LEARN)
            self.assertTrue(verdict["shared"])
            return verdict

    def indexes(self, db):
        return {r[0] for r in db.execute("""SELECT name FROM sqlite_master WHERE type='index'
            AND name IN ('org_guide_trials','org_guide_trials_artifact')""")}

    def check(self, receipt):
        ticks = []
        database = store.database
        @contextmanager
        def counted(path, write=False):
            with database(path,write=write) as db:
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
        with patch.object(store,"database",counted):
            result = self.viewer.resource(dict(action="guide_check",reference=receipt["reference"]))
        self.assertEqual(result,dict(cards=receipt["cards"]))
        return len(ticks)

    def owner(self):
        with store.database(self.p.path) as db:
            db.execute("PRAGMA query_only=ON")
            return org_library_view.page(db,self.p.now,item="guide:1:2")

    def page(self, query, operation):
        return self.viewer.guides(query,grant=self.grant,purpose="Review the public reference.",operation=operation)

    def archive(self, db, *, relevant):
        rows=[dict(db.execute("SELECT * FROM org_studies WHERE id=?",(r["id"],)).fetchone())
              for r in (self.first,self.second)]
        columns=[key for key in rows[0] if key!="id"]
        def values(i):
            row=rows[i%2] if relevant else rows[0]
            design=json.loads(row["design"])
            artifact=design["artifact"] if relevant else f"guide:1/v:{i+3}"
            # Keep the valid current verdict newest, except for one equal-end
            # withdrawn tie per artifact: its newer ID must not erase approval.
            end=row["end"]-(int(i>1) if relevant else 0)
            row=dict(row,design=store.compact(dict(design,artifact=artifact,end=end)),end=end,status="withdrawn")
            return tuple(row[key] for key in columns)
        db.executemany("INSERT INTO org_studies("+",".join(columns)+") VALUES("+",".join("?" for _ in columns)+")",
                       (values(i) for i in range(12000)))

    def exercise(self, postgres):
        self.fixture(postgres)
        p = self.p
        with p.db() as db:
            open_trial = self.propose(db,2)
            # Older restored workspace, including a legitimate open trial.
            db.execute("DROP INDEX IF EXISTS org_guide_trials_artifact")
            db.execute("""CREATE INDEX IF NOT EXISTS org_guide_trials ON org_studies(end DESC,id DESC)
                WHERE json_extract(design,'$.guide_author') IS NOT NULL""")
        exact = self.page("guide:1:2","exact")
        topic = self.page("@guides","topic")
        self.assertEqual(exact["cards"][0]["verified_study"]["id"],self.second["id"])
        owner = self.owner()
        small = self.check(exact)

        with p.db() as db:
            first = db.execute("SELECT max(id) FROM org_studies").fetchone()[0]
            self.archive(db,relevant=False)
            db.execute("ANALYZE")
        legacy = self.check(exact)
        self.assertGreater(legacy,small+1000)
        legacy_topic = self.check(topic)
        self.assertEqual(self.owner(),owner)
        with store.database(p.path) as db:
            self.assertEqual(self.indexes(db),{"org_guide_trials"})
            count = db.execute("SELECT count(*) FROM org_studies").fetchone()[0]

        # A duplicate ordinary proposal fails after the index replacement.
        # Savepoint rollback must retain both original rows and old index.
        with p.db() as db:
            with self.assertRaisesRegex(store.Conflict,"already has an open trial"):
                self.propose(db,2)
            self.assertEqual(self.indexes(db),{"org_guide_trials"})
            self.assertEqual(db.execute("SELECT count(*) FROM org_studies").fetchone()[0],count)
            self.act(db,open_trial,"stop_study","owner",reason="Synthetic duplicate trial closed.")
            self.assertEqual(self.indexes(db),{"org_guide_trials"})
            fresh = self.propose(db,2)
            self.assertEqual(fresh["status"],"proposed")
            self.assertEqual(self.indexes(db),{"org_guide_trials_artifact"})

        for analyze in (False,True):
            if analyze:
                with p.db() as db:
                    db.execute("ANALYZE")
            self.assertLess(self.check(exact),legacy//2)
            self.assertLess(self.check(topic),legacy_topic//2)
            self.assertEqual(self.owner(),owner)

        # Relevant history differs from obsolete revisions: all retained
        # trials qualify, so a cross-artifact sort would regress dense reads.
        # Compare the same real signed cards against the old chronological index.
        with p.db() as db:
            db.execute("DELETE FROM org_studies WHERE id>? AND id<=?",(first,first+12000))
            self.archive(db,relevant=True)
            db.execute("DROP INDEX org_guide_trials_artifact")
            db.execute("""CREATE INDEX org_guide_trials ON org_studies(end DESC,id DESC)
                WHERE json_extract(design,'$.guide_author') IS NOT NULL""")
            db.execute("ANALYZE")
        relevant_exact = self.check(exact)
        relevant_topic = self.check(topic)
        self.assertEqual(self.owner(),owner)
        with p.db() as db:
            self.act(db,fresh,"stop_study","owner",reason="Synthetic next trial closed.")
            self.propose(db,2)
            db.execute("ANALYZE")
        self.assertLessEqual(self.check(exact),relevant_exact+20)
        self.assertLessEqual(self.check(topic),relevant_topic+20)
        self.assertEqual(self.owner(),owner)

        # Withdrawal still removes the exact verified revision and selects
        # the separately adopted base; no retained obsolete verdict is revived.
        with p.db() as db:
            self.act(db,self.second,"stop_study","owner",reason="Synthetic verdict withdrawn.")
            db.execute("DROP INDEX org_guide_trials_artifact")
        self.assertEqual(self.viewer.resource(dict(action="guide_check",reference=exact["reference"])),{"current":False})
        fallback = self.page("guide:1:1","fallback")
        self.assertEqual(fallback["cards"][0]["verified_study"]["id"],self.first["id"])
        with store.database(p.path) as db:
            self.assertEqual(self.indexes(db),set())

    def test_signed_trial_index_upgrade(self):
        self.exercise(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires isolated loopback Postgres.")
    def test_signed_trial_index_upgrade_postgres(self):
        self.exercise(postgres=True)
