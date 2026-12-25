"""Reuse an exact, current Storyboard only within its authorized preview read."""
import os
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_storyboard as media, org_store as store
from tests import test_storyboard as fixture


class Projection:
    def setUp(self):
        self.board=b=fixture.Board()
        self.addCleanup(b.doCleanups)
        b.setUp()
        if self.postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool=self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=b.swarm.db_path.read_bytes()):
                b.swarm.db_path=pg_workspace.Workspace(pool,None)

    def measured(self,run):
        original=media._load
        loads=[]
        def observe(db,*args,**kwargs):
            statements=[]
            db.set_trace_callback(statements.append)
            start=time.process_time_ns()
            try:
                return original(db,*args,**kwargs)
            finally:
                loads.append((len(statements),time.process_time_ns()-start))
                db.set_trace_callback(None)
        with patch.object(media,"_load",side_effect=observe):
            result=run()
        return result,loads

    def test_current_owner_and_direct_previews_load_exact_revision_once(self):
        b=self.board
        b.save()
        fields=b.args()
        small,first=self.measured(lambda:b.action(fields,language="es"))
        self.assertEqual(len(small["frames"]),3)
        for i in range(1,13):
            b.save(title=f"Teach setup revision {i}")
        fields=b.args()
        preview,owner=self.measured(lambda:b.action(fields,language="es"))
        with store.database(b.swarm.db_path) as db:
            db.execute("PRAGMA query_only=ON")
            packet,direct=self.measured(lambda:media.export(db,fixture.NOW+15,b.project,
                fields["work_id"],fields["pin"],"es"))
        self.assertEqual(preview,packet)
        self.assertEqual(preview["source"]["version"],13)
        self.assertEqual(preview["pin"],fields["pin"])
        self.assertIn("¿Qué",preview["vtt"])
        print("STORYBOARD_PREVIEW_LOADS",[(len(rows),sum(n for n,_ in rows),sum(t for _,t in rows))
                                          for rows in (first,owner,direct)],flush=True)
        self.assertEqual([len(rows) for rows in (first,owner,direct)],[1,1,1])

    def test_public_readiness_review_mutations_and_stale_source_still_recheck(self):
        b=self.board
        b.save()
        original=b.args()
        with store.database(b.swarm.db_path) as db:
            self.assertRaisesRegex(ValueError,"Specify an exact revision",media.export,db,fixture.NOW+15,
                                  b.project,original["work_id"],None)
            self.assertRaisesRegex(ValueError,"Specify an exact revision",media.readiness,db,fixture.NOW+15,
                                  b.project,original["work_id"],None)
            readiness,checks=self.measured(lambda:media.readiness(db,fixture.NOW+15,b.project,
                original["work_id"],original["pin"]))
            self.assertFalse(readiness["ready"])
            self.assertEqual(len(checks),1)
        approved,checks=self.measured(lambda:b.approve(original))
        self.assertTrue(approved["ready"])
        self.assertEqual(len(checks),2,"approval must reload its changed receipt")
        current=b.args()
        self.assertRaisesRegex(store.Conflict,"The review changed",b.action,original,language="es")
        packet=b.action(current,language="es")
        with store.database(b.swarm.db_path) as db:
            self.assertEqual(media.export(db,fixture.NOW+15,b.project,current["work_id"],current["pin"],"es",
                                          for_publication=True),packet)
        held,checks=self.measured(lambda:b.action(current,"hold"))
        self.assertEqual(held["review"],"held")
        self.assertEqual(len(checks),2,"hold must reload its changed receipt")
        self.assertRaisesRegex(store.Conflict,"The review changed",b.action,current,language="es")
        held_fields=b.args()
        self.assertRaisesRegex(store.Conflict,"needs review",b.publish,held_fields)
        self.assertEqual(b.action(held_fields,language="es"),packet)
        released,checks=self.measured(lambda:b.action(held_fields,"release"))
        self.assertFalse(released["ready"])
        self.assertEqual(len(checks),2,"release must reload its changed receipt")
        self.assertRaisesRegex(store.Conflict,"needs review",b.publish,b.args())
        b.save(title="New reviewed draft")
        self.assertRaisesRegex(store.Conflict,"no longer current",b.action,held_fields,language="es")


class SQLite(Projection,TestCase):
    postgres=False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL workspace")
class Postgres(Projection,TestCase):
    postgres=True
