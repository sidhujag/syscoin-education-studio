"""Authorized owner Storyboard review uses the exact work's retained decisions."""
from contextlib import contextmanager
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud, org_storyboard as media, org_store as store
from tests import test_storyboard as fixture


class ReviewHistory(TestCase):
    def exercise(self, postgres):
        b = fixture.Board()
        self.addCleanup(b.doCleanups)
        b.setUp()
        if postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace, "_initial_image", return_value=b.swarm.db_path.read_bytes()):
                b.swarm.db_path = pg_workspace.Workspace(pool,None)
        # The fixtures supply retained historical storyboard attachments. All
        # modern approvals, holds, releases and reads use the actual owner route.
        service = cloud.Service.__new__(cloud.Service)
        service.swarm = b.swarm
        users = {role: SimpleNamespace(role=role) for role in ("owner", "viewer")}
        service.identity = SimpleNamespace(validate=lambda session,fresh=False: users.get(session))
        index = "org_story_review_work"

        def route(op, data):
            reply = service.handle(op,data,"owner",None,"")
            self.assertEqual(reply.status_code,200,reply.body)
            return reply.body

        def details(project):
            return json.loads(route("briefing",dict(item=f"project:{project}")))["work"]["media"]

        def fields(project, action, **extra):
            item = details(project)
            return dict({key:item[key] for key in ("project_id","work_id","pin","review_id")},
                        action=action,**extra)

        def decide(project, action, **extra):
            return json.loads(route("storyboard",fields(project,action,**extra)))

        def state():
            with store.database(b.swarm.db_path) as db:
                indexed = db.execute("SELECT 1 FROM pragma_index_list('org_story_reviews') WHERE name=?",
                                     (index,)).fetchone()
                rows = db.execute("SELECT count(*) FROM org_story_reviews").fetchone()[0]
            return bool(indexed),rows

        def measured(op, data, *, writing=False):
            ticks,statements = [],[]
            original = store.database

            @contextmanager
            def counted(path,write=False):
                self.assertEqual(write,writing)
                with original(path,write=write) as db:
                    changes = db.total_changes
                    version = db.execute("PRAGMA schema_version").fetchone()[0]
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    db.set_trace_callback(statements.append)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
                        db.set_trace_callback(None)
                        if not write:
                            self.assertEqual(db.total_changes,changes)
                            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)
            with patch.object(store,"database",counted):
                result = route(op,data)
            return result,len(ticks),statements

        b.save()
        current = b.project
        self.assertEqual(decide(current,"approve",rights=True,claims=True)["review"],"owner")
        small_indexed,_ = state()
        first = dict(item=f"project:{current}")
        preview = fields(current,"export",language="es")
        small = [measured(op,data) for op,data in (("briefing",first),("storyboard",preview))]
        b.project,b.work = None,0
        # Historic approved/held work retains stable pins across revisions.
        b.save(title="Earlier training material")
        other = b.project
        for i in range(6):
            if i:
                b.save(title=f"Earlier training revision {i+1}")
            self.assertEqual(decide(other,"hold")["review"],"held")
            self.assertEqual(decide(other,"release")["review"],"pending")
        with b.db() as db:
            records = db.execute("""SELECT project,work,pin,actor,decision,created_at
                FROM org_story_reviews WHERE project=? ORDER BY id""",(other,)).fetchall()
            self.assertEqual(len(records),12)
            self.assertEqual(len({r["work"] for r in records}),6)
            # Exact retained alternating decisions for each genuine prior
            # pinned work, not reviews fabricated for another work's pin.
            db.execute(f"DROP INDEX IF EXISTS {index}")
            db.executemany("""INSERT INTO org_story_reviews(project,work,pin,actor,decision,created_at)
                VALUES(?,?,?,?,?,?)""",(tuple(r) for j in range(0,12,2) for _ in range(999) for r in records[j:j+2]))
            db.execute("ANALYZE")
        legacy = [measured(op,data) for op,data in (("briefing",first),("storyboard",preview))]
        self.assertEqual([r[0] for r in legacy],[r[0] for r in small])
        self.assertEqual(state(),(False,12001))
        for session,status in (("viewer",403),("anonymous",401)):
            self.assertEqual(service.handle("storyboard",preview,session,None,"").status_code,status)
        hold = fields(other,"hold")
        # The index and receipt both belong to the writer's atomic transaction.
        with patch.object(media,"readiness",side_effect=RuntimeError("Rollback before confirmation")):
            with self.assertRaisesRegex(RuntimeError,"Rollback"):
                route("storyboard",hold)
        self.assertEqual(state(),(False,12001))
        held,_,statements = measured("storyboard",hold,writing=True)
        self.assertEqual(json.loads(held)["review"],"held")
        with b.db() as db:
            db.execute("ANALYZE")
        bounded = [measured(op,data) for op,data in (("briefing",first),("storyboard",preview))]
        for old,new in zip(legacy,bounded):
            self.assertEqual(new[0],old[0])
            self.assertLess(new[1],old[1]//2)
        self.assertTrue(small_indexed)
        self.assertEqual(state(),(True,12002))
        self.assertEqual(sum(f"CREATE INDEX {index}" in sql for sql in statements),1)
        release = fields(other,"release")
        cleared,_,statements = measured("storyboard",release,writing=True)
        self.assertEqual(json.loads(cleared)["review"],"pending")
        self.assertFalse(any(f"CREATE INDEX {index}" in sql for sql in statements))
        self.assertEqual(state(),(True,12003))
        with self.assertRaises(store.Conflict):
            route("storyboard",release)
        self.assertEqual(details(current)["review"],"owner")
        print("STORY_REVIEW_WORK",[(r[1],s[1]) for r,s in zip(legacy,bounded)],flush=True)

    def test_owner_review_history_index_uses_existing_writer(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_owner_review_history_index_uses_existing_writer_postgres(self):
        self.exercise(True)
