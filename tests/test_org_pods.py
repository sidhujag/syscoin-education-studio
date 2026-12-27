"""Member configuration and workload boundaries, using the shipped roster."""
from dataclasses import FrozenInstanceError
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_view, cloud_voice, org_pods, org_store as store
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
            self.assertTrue(db.table_exists("org_pod_settings"))
            self.assertFalse(db.execute("SELECT 1 FROM org_pod_settings").fetchone())
            queries=[]
            with measured(db,sql=queries):
                for actor in ids:
                    prefs=org_pods.preferences(db,actor)
                    self.assertEqual(prefs,org_pods.Settings(actor))
                    self.assertEqual(prefs.speaker,
                        org_pods.VOICES[int(sha256(actor.encode()).hexdigest()[:8],16)%len(org_pods.VOICES)])
            assert_read_only(queries)
            self.assertEqual((schema(db),stored_text(db)),prior)
            self.assertFalse(db.execute("SELECT 1 FROM org_pod_settings").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        self.assertEqual(cloud_view.snapshot(self.w.swarm,self.w.now)["usage"]["calls"],0)

    def test_personal_settings_apply_to_private_and_meet_only_for_this_identity(self):
        actor="rpc"
        with store.database(self.w.path,write=True) as db:
            current=org_pods.settings(db,actor)
            voice=next(v for v in org_pods.VOICES if v!=current.speaker)
            chosen=org_pods.configure(db,actor,revision=0,voice=voice,recall=3)
            self.assertEqual(chosen.revision,1)
        self.w.restart()
        with store.database(self.w.path,write=True) as db:
            self.assertEqual(org_pods.preferences(db,actor),chosen)
            self.assertEqual(org_pods.preferences(db,"auxpow"),org_pods.Settings("auxpow"))
            for shared in (False,True):
                packet=cloud_voice.setup(db,store.member(db,actor),self.w.now,"offline",shared=shared)
                self.assertEqual(packet["audio"]["output"]["voice"],voice)
            successor=store.retire(db,self.w.now,store.member(db,actor),"Moving on",True)
            self.assertNotEqual(successor,actor)
            self.assertIsNone(org_pods.preferences(db,actor))
            self.assertEqual(org_pods.preferences(db,successor),org_pods.Settings(successor))
            with self.assertRaises(store.Conflict):
                org_pods.configure(db,actor,revision=1,voice="marin",recall=6)
        self.assertEqual(cloud_view.snapshot(self.w.swarm,self.w.now)["usage"]["calls"],0)
        with store.database(self.w.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
