"""Check the fallback voice on a fresh workspace and after member changes."""
from hashlib import sha256
from unittest import TestCase

from studio import client_live, cloud_inspection, cloud_view, cloud_voice, org_store as store
from tests.native_signed_checks import schema, stored_text, measured, assert_read_only
from tests import historical_workspace_fixture as workers


class Pods(TestCase):
    def setUp(self):
        self.w=workers.History()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()

    def test_first_use_keeps_existing_voices_and_needs_no_settings_rows_or_calls(self):
        with store.database(self.w.path) as db:
            ids=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")]
            self.assertEqual(len(ids),42)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            prior=schema(db),stored_text(db)
            self.assertFalse(db.table_exists("org_pod_settings"))
            queries=[]
            with measured(db,sql=queries):
                for actor in ids:
                    index=int(sha256(actor.encode()).hexdigest()[:8],16)%len(client_live.VOICES)
                    packet=cloud_voice.setup(db,store.member(db,actor),self.w.now,"offline")
                    self.assertEqual(packet["audio"]["output"]["voice"],client_live.VOICES[index])
            assert_read_only(queries)
            self.assertEqual((schema(db),stored_text(db)),prior)
            self.assertFalse(db.table_exists("org_turns"))
        self.assertNotIn("usage",cloud_view.snapshot(self.w.swarm,self.w.now))

    def test_call_fallback_survives_restart_and_profile_follows_current_identity(self):
        actor="rpc"
        expected=cloud_voice.voice(actor)
        self.w.restart()
        with store.database(self.w.path,write=True) as db:
            for shared in (False,True):
                packet=cloud_voice.setup(db,store.member(db,actor),self.w.now,"offline",shared=shared)
                self.assertEqual(packet["audio"]["output"]["voice"],expected)
            successor=store.retire(db,self.w.now,store.member(db,actor),"Moving on",True)
            self.assertNotEqual(successor,actor)
            with self.assertRaises(store.Conflict):
                cloud_inspection.view(db,self.w.swarm,actor,self.w.now)
            view=cloud_inspection.view(db,self.w.swarm,successor,self.w.now)
            self.assertEqual(view["member"],successor)
            self.assertNotIn("settings",view)
        self.assertNotIn("usage",cloud_view.snapshot(self.w.swarm,self.w.now))
        with store.database(self.w.path) as db:
            self.assertFalse(db.table_exists("org_turns"))
