"""Historical perception reads without a central model-writer or schema install."""
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from studio import org_knowledge,org_perspective,org_store as store
from tests.historical_workspace_fixture import History, seed_influence


class PerspectiveRead(TestCase):
    def exercise(self,postgres=False):
        f=History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=f.path.read_bytes()):
                f.path=pg_workspace.Workspace(pool,None)
        actor,other="auxpow","marketing"

        def read():
            with store.database(f.path) as db:
                db.execute("PRAGMA query_only=ON")
                schema=db.execute("PRAGMA schema_version").fetchone()[0]
                result=(org_perspective.foreground(db,actor),
                        org_perspective.describe(db,actor,[prior,note]),
                        org_perspective.changes(db,actor,f.now),
                        org_perspective.describe(db,other,[prior,note]))
                self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
                return result

        prior,note=1,2
        self.assertEqual(read(),([],{},[],{}))
        with store.database(f.path) as db:
            self.assertFalse(org_perspective.installed(db))
        with store.database(f.path,write=True) as db:
            # Archived table shape is an explicit fixture, not a callable
            # producer or a new migration in the coordination server.
            db.execute("""CREATE TABLE org_perspectives(
                note_id INTEGER PRIMARY KEY REFERENCES org_notes(id),
                member_id TEXT NOT NULL REFERENCES org_members(id),
                turn_id INTEGER UNIQUE NOT NULL REFERENCES org_turns(id),
                category TEXT NOT NULL,topic TEXT NOT NULL,attention TEXT NOT NULL,
                confidence TEXT NOT NULL,evidence TEXT NOT NULL,
                changed_from INTEGER REFERENCES org_notes(id))""")
            who=store.member(db,actor)
            source=store.remember(db,f.now,actor,"personal",who,"note",
                                  "Reviewed result","Original evidence","Archive")
            prior=store.remember(db,f.now,actor,"personal",who,"note",
                                 "Goal · Checklist","Old interpretation","Archive")
            note=org_knowledge.supersede(db,prior,title="Goal · Checklist",body="Corrected interpretation",
                                       source="Archive",now=f.now)
            for key,replaces in ((prior,None),(note,prior)):
                turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                    VALUES(?,1,?,?,'fixture','completed')""",(actor,f.now,f.now+60)).lastrowid
                db.execute("INSERT INTO org_perspectives VALUES(?,?,?,?,?,?,?,?,?)",
                           (key,actor,turn,"goal","checklist","active","likely","",replaces))
            seed_influence(db,actor,turn,f.now,note,"Review the checklist",lesson=note)
            org_knowledge.depends_on(db,note,[source])
        front,description,changes,foreign=read()
        self.assertEqual(front,[note])
        self.assertEqual(description[note]["replaces"],prior)
        self.assertEqual(changes[0]["body"],"Corrected interpretation")
        self.assertEqual(changes[0]["previous"],"Old interpretation")
        self.assertEqual(changes[0]["action"],dict(step="Review the checklist",at=f.now,lesson=note,applied=0))
        self.assertEqual(foreign,{})
        with store.database(f.path,write=True) as db:
            org_knowledge.withdraw(db,source,now=f.now+1)
        self.assertEqual(read()[0],[])
        self.assertEqual(read()[2],[])
        with store.database(f.path) as db:
            self.assertTrue(org_perspective.installed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_perspectives").fetchone()[0],2)
            self.assertEqual(tuple(db.execute("SELECT member_id,origin,step,lesson FROM org_influences").fetchone()),
                             (actor,note,"Review the checklist",note))

    def test_clean_independent_workspace_has_no_hosted_writer_schema(self):
        import sqlite3
        from contextlib import closing
        from studio import org_founder
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(org_founder.initial(None))
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            version=db.execute("PRAGMA schema_version").fetchone()[0]
            self.assertFalse(org_perspective.installed(db))
            self.assertEqual(org_perspective.foreground(db,"coordinator"),[])
            self.assertEqual(org_perspective.describe(db,"coordinator",[1]),{})
            self.assertEqual(org_perspective.changes(db,"coordinator",0),[])
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)

    def test_optional_archived_reader_sqlite(self):
        self.exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_optional_archived_reader_postgres(self):
        self.exercise(postgres=True)
