"""Member configuration and workload boundaries, using the shipped roster."""
from dataclasses import FrozenInstanceError
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_voice, org_pods, org_runtime, org_store as store
from tests import test_org_runtime as workers


class Pods(TestCase):
    def setUp(self):
        self.w=workers.OrganizationRuntime()
        self.addCleanup(self.w.doCleanups)
        self.w.setUp()

    def test_first_use_keeps_existing_voices_and_needs_no_settings_rows_or_calls(self):
        with store.database(self.w.path) as db:
            ids=[r[0] for r in db.execute("SELECT id FROM org_members WHERE active")]
            self.assertEqual(len(ids),42)
            changes=db.total_changes
            for actor in ids:
                prefs=org_pods.preferences(db,actor)
                self.assertEqual(prefs,org_pods.Settings(actor))
                self.assertEqual(prefs.speaker,
                    org_pods.VOICES[int(sha256(actor.encode()).hexdigest()[:8],16)%len(org_pods.VOICES)])
            self.assertEqual(db.total_changes,changes)
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_pod_settings'").fetchone())
        self.assertEqual(self.w.usage()["calls"],0)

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
        self.assertEqual(self.w.usage()["calls"],0)

    def test_worker_reuses_the_executor_without_reusing_another_members_context(self):
        opened=[]
        run=org_runtime._run_pod
        def observe(pod,*args):
            opened.append(pod)
            return run(pod,*args)
        with patch.object(org_runtime,"_run_pod",side_effect=observe):
            for actor in ("rpc","auxpow","rpc"):
                self.w.ask(actor,"Which team are you on?")
                self.assertTrue(self.w.tick(after=5))
                self.assertEqual(opened[-1].identity.actor,actor)
                self.assertEqual(self.w.sent[-1]["you"]["id"],actor)
        self.assertEqual(len({p.turn for p in opened}),3)
        self.assertEqual(len({p.request for p in opened}),3)
        self.assertEqual(opened[0].identity,opened[2].identity)
        with self.assertRaises(FrozenInstanceError):
            opened[0].identity=opened[1].identity
        self.assertEqual(self.w.usage()["calls"],3)
