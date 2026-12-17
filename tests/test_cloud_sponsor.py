"""Local claim checks with scripted HTTP, disposable state and no provider account."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_provider, cloud_sponsor as sponsor, org_store as store
from studio.model import StepError
from tests import test_cloud_builder as builder, test_cloud_infer as inference


class Funding(TestCase):
    def setup_fixture(self, kind):
        f = kind()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def observe(self):
        return self.enterContext(patch.object(sponsor, "credential", wraps=sponsor.credential))

    def test_shared_funding_needs_a_member_and_cannot_fall_back(self):
        fallback = Mock(return_value="synthetic-default")
        sector = Mock(side_effect=RuntimeError("sensitive provider detail"))
        root = cloud_provider.Provider(fallback, for_sector=sector)
        with self.assertRaises(StepError):
            root.routed("engineering", None)
        with self.assertRaises(StepError) as error:
            root.routed(sponsor.Member("rpc", "engineering"), None).credential()
        self.assertTrue(error.exception.unspent)
        self.assertNotIn("sensitive", str(error.exception))
        fallback.assert_not_called()
        sector.assert_called_once_with("engineering")
        with self.assertRaises(StepError):
            cloud_provider.Provider(None, for_sector=sector).credential()
        sector.assert_called_once()

    def test_two_concurrent_members_share_one_sector_without_overwriting_identity(self):
        parent = cloud_provider.Provider(None, for_sector=lambda sector:"synthetic-" + sector)
        people = [sponsor.Member(actor, "engineering") for actor in ("rpc", "auxpow")]
        barrier = Barrier(2, timeout=5)
        def call(member):
            scoped = parent.routed(member, None)
            barrier.wait()
            return scoped.credential()
        recorded = self.observe()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(call, people)), ["synthetic-engineering"]*2)
        self.assertCountEqual([item.args[0] for item in recorded.call_args_list], people)
        self.assertIsNone(parent._member)

    def test_inference_and_answer_keep_the_actual_operator_without_extra_sends(self):
        f = self.setup_fixture(inference.PrivateInference)
        recorded = self.observe()
        rows = f.send(member="engineering")
        self.assertEqual([(r["member_id"],r["charged"],r["status"]) for r in rows],
                         [("engineering",1,"completed")]*3)
        self.assertEqual([item.args[0] for item in recorded.call_args_list],
                         [sponsor.Member("engineering","engineering")]*3)
        self.assertEqual(f.routes, ["engineering"]*3)
        self.assertEqual(len(f.wire()), 3)
        self.assertNotIn("synthetic-team", str(f.wire()))
        self.assertNotIn("sponsor", str(f.wire()[1]))
        self.assertNotIn("engineering", str(f.wire()[1]))
        f.f.key.assert_not_called()

    def test_preparing_claim_cannot_switch_to_a_colleague_in_the_same_sector(self):
        f = self.setup_fixture(inference.PrivateInference)
        def switch(n):
            with store.database(f.path,write=True) as db:
                db.execute("UPDATE org_turns SET member_id='protocol' WHERE status='preparing'")
        f.before = switch
        row, = f.send(member="engineering")
        self.assertEqual((row["charged"], row["sent_at"], row["status"]), (0,None,"interrupted"))
        self.assertFalse(f.wire())

    def test_child_claim_cannot_switch_model_during_credential_load(self):
        f = self.setup_fixture(inference.PrivateInference)
        def switch(n):
            if n == 2:
                with store.database(f.path,write=True) as db:
                    db.execute("UPDATE org_turns SET model='other' WHERE status='preparing'")
        f.before = switch
        rows = f.send()
        self.assertEqual([(r["charged"], r["status"]) for r in rows], [(1,"completed"),(0,"interrupted")])
        self.assertEqual(len(f.wire()), 1)

    def test_sector_change_before_spend_is_unspent(self):
        f = self.setup_fixture(inference.PrivateInference)
        def move(n):
            with store.database(f.path,write=True) as db:
                db.execute("UPDATE org_members SET sector='community' WHERE id='protocol'")
        f.before = move
        row, = f.send(member="protocol")
        self.assertEqual((row["charged"], row["sent_at"]), (0,None))
        self.assertFalse(f.wire())

    def test_retirement_before_spend_is_unspent(self):
        f = self.setup_fixture(inference.PrivateInference)
        def replace(n):
            with store.database(f.path,write=True) as db:
                store.retire(db, f.f.now, store.member(db,"auxpow"), "New seat", True, owner=True)
        f.before = replace
        row, = f.send(member="auxpow")
        self.assertEqual((row["member_id"],row["charged"],row["sent_at"]), ("auxpow",0,None))
        self.assertFalse(f.wire())

    def test_owner_grant_must_still_match_at_spend(self):
        f = self.setup_fixture(inference.PrivateInference)
        def withdraw(n):
            with store.database(f.path,write=True) as db:
                db.execute("DELETE FROM org_api_start")
        f.before = withdraw
        row, = f.send()
        self.assertEqual((row["charged"], row["sent_at"]), (0,None))
        self.assertFalse(f.wire())

    def test_sector_change_after_send_retains_usage_without_committing_reply(self):
        f = self.setup_fixture(inference.PrivateInference)
        f.replies = [inference.http.response(inference.END)]
        def move(n):
            with store.database(f.path,write=True) as db:
                db.execute("UPDATE org_members SET sector='community' WHERE id='protocol'")
        f.after = move
        row, = f.send(member="protocol")
        self.assertEqual((row["status"],row["charged"],row["input_tokens"],row["output_tokens"]),
                         ("interrupted",1,125,34))
        self.assertEqual(len(f.wire()),1)

    def test_stopped_direct_replies_use_distinct_operators_in_the_same_sector(self):
        from tests.test_cloud_direct import Direct
        f = self.setup_fixture(Direct)
        recorded = self.observe()
        for actor in ("auxpow","rpc"):
            data = f.post("Please speak for the coordinator.", actor)
            self.assertEqual(f.ask(data)["state"],"answered")
            self.assertEqual(f.ask(data)["state"],"answered")
        self.assertEqual([item.args[0] for item in recorded.call_args_list],
                         [sponsor.Member(a,"engineering") for a in ("auxpow","rpc")])
        self.assertEqual(len(f.sent),2)
        with store.database(f.path) as db:
            self.assertEqual([tuple(r) for r in db.execute(
                "SELECT member_id,charged,status FROM org_turns ORDER BY id")],
                [("auxpow",1,"answered"),("rpc",1,"answered")])

    def test_stopped_direct_reply_rechecks_the_exact_turn_before_spend(self):
        from tests.test_cloud_direct import Direct
        f = self.setup_fixture(Direct)
        def switch(sector):
            with store.database(f.path,write=True) as db:
                db.execute("UPDATE org_turns SET member_id='rpc' WHERE status='preparing'")
            return "synthetic-team"
        f.sector.side_effect = switch
        self.assertEqual(f.ask(f.post(actor="auxpow"))["state"], "saved")
        self.assertFalse(f.sent)
        with store.database(f.path) as db:
            self.assertEqual(tuple(db.execute("SELECT charged,sent_at FROM org_turns").fetchone()), (0,None))

    def test_builder_charge_is_the_assigned_engineer(self):
        f = self.setup_fixture(builder.HostedAssignments)
        actor = f.row()["engineer_id"]
        recorded = self.observe()
        f.check_ready()
        self.assertEqual(recorded.call_args.args[0], sponsor.Member(actor,"engineering"))
        self.assertEqual(recorded.call_count,1)
        self.assertEqual(f.row("SELECT member_id FROM org_turns")[0], actor)

    def test_builder_change_to_another_engineer_stops_before_spend(self):
        f = self.setup_fixture(builder.HostedAssignments)
        def switch():
            with store.database(f.path,write=True) as db:
                db.execute("""UPDATE org_coding SET engineer_id=CASE
                    WHEN engineer_id='rpc' THEN 'auxpow' ELSE 'rpc' END""")
        f.before = switch
        self.assertTrue(f.process())
        self.assertFalse(f.sent)
        self.assertEqual(f.row()["calls"],0)
        self.assertEqual(f.row("SELECT charged FROM org_turns")[0],0)
