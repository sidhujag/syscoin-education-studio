"""One fixed registration, synthetic credentials, disposable native PostgreSQL and offline HTTP."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import cloud_learning, cloud_services as services, org_requests, org_store as store
from studio.org_private_records import Records
from tests import test_org_requests as fixture
from tests.native_pg_fixture import native_workspace, reopen_workspace


ACTOR = fixture.ACTOR
SLOT = "personal-sample"
ACCOUNT = "c4" * 16
VALUE = b"synthetic-dedicated-example"
LABEL = "Private desk"


class MemberServices(TestCase):
    def setUp(self):
        self.transport = services._exchange
        self.f = fixture.Requests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()  # Blocks sockets and installs a synthetic project credential as a decoy.
        self.cipher = AESGCM(AESGCM.generate_key(bit_length=256))
        self.config = fixture.profile("service_read")
        self.config["member"] = dict(actor=ACTOR, slot=SLOT, account=ACCOUNT, revision=1)
        self.deploy()
        self.f.target, = services.catalogue()
        self.bind()

    def deploy(self):
        os.environ["CLOUD_SERVICE_CONNECTIONS"] = json.dumps([self.config])

    def bind(self, namespace="workspace"):
        self.records = self.f.service.private_records = Records(
            self.cipher, namespace=namespace, adapters=services.member_adapters())

    def permit(self, **kwargs):
        with patch.object(fixture, "profile", return_value=self.config):
            self.f.permit(**kwargs)

    def put(self, revision=0, *, actor=ACTOR, value=VALUE, binding=None):
        with store.database(self.f.path, write=True) as db:
            self.records.put_credential(db, actor, SLOT, revision, LABEL,
                binding or services.member_binding(self.f.target), value)

    def queued(self):
        # Fixture-only old ledger row. The current runtime has no authorized
        # route for a member's provider credential to dispatch centrally.
        self.assertIn("queued", self.f.seed())

    def held(self):
        self.f.update("UPDATE org_control SET enabled=0")
        self.assertTrue(self.f.tick())
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.calls, 0)
        self.assertEqual(self.f.rows("SELECT state,plan,receipt FROM org_service_requests"), [("held","","")])
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros FROM org_grant_claims"), [("failed",0)])

    def test_one_fixed_member_even_under_team_grant_and_after_restart(self):
        f = self.f
        self.put(actor="rpc", value=b"synthetic-other-example")
        self.assertNotIn("services", f.inventory("rpc"))
        self.assertNotIn("services", f.inventory())
        self.put()
        self.permit(actor="engineering", team=True)
        self.assertNotIn("services", f.inventory("rpc"))
        self.assertIn("held", f.seed(actor="rpc"))
        question = f.ask()
        packet = f.inventory()
        self.assertIn("queued", f.seed(question=question["id"]))
        plan, = f.rows("SELECT plan FROM org_service_requests")
        f.path=f.swarm.db_path=reopen_workspace(self,f.path)
        self.bind()
        with patch.object(services, "_exchange", side_effect=AssertionError("Retired request sent")) as send:
            self.held()
            send.assert_not_called()
        row, = f.status()
        self.assertEqual((row["response"],row["spent_micros"]), (None,0))
        self.assertFalse(f.status("rpc"))
        with store.database(f.path) as db:
            board = cloud_learning._scope(db, f.now)
        visible = (packet, plan, services.catalogue(), board, row,
                   f.rows("SELECT * FROM org_service_requests"), f.rows("SELECT * FROM org_grant_claims"),
                   f.rows("SELECT title,body FROM org_events"), f.rows("SELECT title,body FROM org_work"))
        for private in (VALUE.decode(), ACCOUNT, SLOT, LABEL, "synthetic-offline-example"):
            self.assertNotIn(private, str(visible))

    def test_plain_execute_and_unbound_use_cannot_select_a_member_key(self):
        self.put()
        self.permit()
        plan = services.prepare(self.f.target, "check", {"id":"private-input"})
        self.assertFalse(services.execute(plan, authorized=lambda:True)["dispatched"])
        with store.database(self.f.path) as db:
            self.assertFalse(self.records.use_credential(db, ACTOR, SLOT, 1, services.member_binding(self.f.target)))
        self.assertEqual(self.f.calls, 0)

    def test_owner_scope_requires_present_record_and_included_operator(self):
        f = self.f
        with store.database(f.path) as db:
            self.assertEqual(services.targets(db, f.now), [])
        self.put()
        with store.database(f.path, write=True) as db:
            board = cloud_learning._scope(db, f.now)
            target, = board["targets"]
            self.assertEqual(target["operator"], ACTOR)
            data = dict(action="grant", operation="service_read", target=target["target"], actor="rpc",
                        team=False, day_limit=1, expires_at=f.now+3600, max_micros=80, limit_micros=80,
                        evidence="Check response", remedy="Hold and check", confirm=True, scope=board["scope"])
            with self.assertRaises(ValueError):
                cloud_learning._grant(db, f.now, dict(data))
            cloud_learning._grant(db, f.now, dict(data, actor=ACTOR))
        self.assertIn("services", f.inventory())
        self.assertNotIn("services", f.inventory("rpc"))
        self.assertFalse(f.tick())

    def test_existing_project_grant_cannot_activate_a_dedicated_account(self):
        self.put()
        member = self.f.target
        self.f.permit()  # Original deployment and grant.
        self.assertNotEqual(self.f.target, member)
        self.assertIn("services", self.f.inventory())
        self.deploy()
        self.assertNotIn("services", self.f.inventory())
        self.assertFalse(self.f.tick())

    def test_missing_adapter_cannot_fall_back(self):
        self.put()
        self.permit()
        self.queued()
        del self.f.service.private_records
        self.held()

    def test_wrong_workspace_cannot_fall_back(self):
        self.put()
        self.permit()
        self.queued()
        self.bind("other-workspace")
        self.held()

    def test_another_account_cannot_fall_back(self):
        service, _ = services.member_binding(self.f.target)
        self.put(binding=(service,"a7"*16))
        self.permit()
        self.queued()
        self.held()

    def test_invalid_credential_cannot_fall_back(self):
        self.put(value=b"bad\r\nheader-auth-value")
        self.permit()
        self.queued()
        self.held()

    def test_removed_binding_cannot_reinterpret_pending_request_as_project(self):
        self.put()
        self.permit()
        self.queued()
        self.config.pop("member")
        self.deploy()
        self.assertNotIn(self.f.target, services.catalogue())
        self.held()

    def test_contract_change_requires_matching_credential_even_with_new_grant(self):
        self.put()
        self.permit()
        old = self.f.target
        self.config["root"] += "/v2"
        self.deploy()
        self.assertNotIn("services", self.f.inventory())
        self.permit()
        self.bind()
        self.assertNotEqual(self.f.target, old)
        self.queued()
        self.held()

    def test_invalid_member_profile_never_becomes_project(self):
        m = self.config["member"]
        for invalid in (None, {}, dict(m,revision=True), dict(m,revision=0), dict(m,slot="../x"),
                        dict(m,account="login"), dict(m,header="other")):
            self.config["member"] = invalid
            self.deploy()
            self.assertFalse(services.catalogue())
            self.assertFalse(services.member_adapters())

    def test_retired_member_cannot_dispatch_or_assign_to_replacement(self):
        self.put()
        self.permit(actor="engineering", team=True)
        self.queued()
        with store.database(self.f.path, write=True) as db:
            successor = store.retire(db, self.f.now, store.member(db, ACTOR),"Seat changed",True,owner=True)
        self.put(actor=successor)
        self.assertNotIn("services", self.f.inventory(successor))
        self.held()

    def test_rotate_between_offer_and_dispatch_requires_new_approval(self):
        self.put()
        self.permit()
        old = self.f.target
        self.assertIn("services", self.f.inventory())
        self.queued()
        self.put(1, value=b"synthetic-rotated-example")
        self.assertNotIn("services", self.f.inventory())
        self.assertIn("held", self.f.seed())
        self.held()
        self.config["member"]["revision"] = 2
        self.deploy()
        self.bind()
        self.assertNotIn("services", self.f.inventory())
        self.assertFalse(self.f.tick())
        self.assertFalse(self.f.calls)

    def test_forgotten_credential_before_prior_reservation_settlement(self):
        self.put()
        self.permit()
        self.queued()
        with store.database(self.f.path,write=True) as db:
            self.records.forget(db, ACTOR, SLOT, 1)
        with patch.object(services,"HTTPSConnection") as tls:
            self.held()
            tls.assert_not_called()

    def test_late_receipt_after_registration_change_still_settles_original_cost(self):
        self.put()
        self.permit()
        self.queued()
        # Historic dispatch lost its receipt; settle the original exact claim,
        # not a new provider request. No new account receives its response.
        self.f.update("UPDATE org_service_requests SET state='dispatch',deadline=%s",
                      self.f.now-1)
        self.f.update("UPDATE org_control SET enabled=0")
        self.assertTrue(self.f.tick())
        self.config["member"]["account"]="d7"*16
        self.deploy()
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests").fetchone()
            org_requests.report(db,row,self.f.now,"unknown",spent=32,receipt="a"*64)
            org_requests.report(db,row,self.f.now,"unknown",spent=32,receipt="a"*64)
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros,length(receipt) FROM org_grant_claims"),
                         [("unknown",32,64)])
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE kind='service'")),1)
        self.assertFalse(self.f.calls)

    def test_forgotten_after_success_retires_access_not_original_settlement(self):
        self.put()
        self.permit()
        self.queued()
        # Explicit earlier successful receipt from the retired installation.
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_service_requests").fetchone()
            org_requests.report(db,row,self.f.now,"succeeded",spent=25,receipt="a"*64,response='{"state":"ok"}')
        row,=self.f.status()
        self.assertEqual((row["state"],row["spent_micros"],row["response"]),("succeeded",25,{"state":"ok"}))
        self.assertIn("services",self.f.inventory())
        with store.database(self.f.path,write=True) as db:
            from studio import org_service_receipts
            self.records.forget(db,ACTOR,SLOT,1)
            # The retained owner review queue is receipt metadata only, not
            # a route back to the completed member response.
            self.assertFalse(org_service_receipts.reviews(db))
        self.assertNotIn("services",self.f.inventory())
        self.assertIn("held",self.f.seed())
        self.assertEqual(self.f.status(),[row])
        self.assertFalse(self.f.tick())
        self.assertFalse(self.f.calls)


class NativeRecordCustody(TestCase):
    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=fixture.NOW))
        self.key=AESGCM.generate_key(bit_length=256)
        self.records=Records(AESGCM(self.key),namespace="native-custody")

    def test_concurrent_first_create_and_exact_revision_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier=Barrier(2)
        def first(actor):
            barrier.wait(timeout=5)
            with store.database(self.path,write=True) as db:
                return self.records.put_note(db,actor,"first",0,"Local note","Private "+actor)
        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual([r["revision"] for r in workers.map(first,("auxpow","rpc"))],[1,1])
        barrier=Barrier(2)
        def revision(label):
            barrier.wait(timeout=5)
            try:
                with store.database(self.path,write=True) as db:
                    return self.records.put_note(db,"auxpow","first",1,"Local note",label)["revision"]
            except store.Conflict:
                return "held"
        with ThreadPoolExecutor(max_workers=2) as workers:
            result=list(workers.map(revision,("Private updated A","Private updated B")))
        self.assertCountEqual(result,[2,"held"])
        with store.database(self.path) as db:
            self.assertIn(self.records.read_note(db,"auxpow","first",2),("Private updated A","Private updated B"))
            self.assertEqual(self.records.read_note(db,"rpc","first",1),"Private rpc")
            self.assertEqual(db.execute("SELECT count(*) FROM org_private_records").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM org_private_index").fetchone()[0],3)
            for row in db.execute("SELECT label,value FROM org_private_records"):
                self.assertNotIn(b"Private",row[1])
                self.assertNotIn(b"Local note",row[0])

    def test_present_damaged_guard_does_not_reinitialize_or_accept_wrong_key(self):
        from studio import org_private_records as private
        with store.database(self.path,write=True) as db:
            self.records.put_note(db,"auxpow","first",0,"Local note","Private evidence")
        wrong=Records(AESGCM(AESGCM.generate_key(bit_length=256)),namespace="native-custody")
        with store.database(self.path,write=True) as db:
            with self.assertRaises(private.Unavailable):
                wrong.put_note(db,"rpc","first",0,"Other note","No authority")
            self.assertEqual(self.records.read_note(db,"auxpow","first",1),"Private evidence")
            db.execute("UPDATE org_private_index SET seal=%s WHERE actor=''",(bytes(32),))
            before=tuple(db.execute("SELECT actor,seal FROM org_private_index ORDER BY actor"))
            with self.assertRaises(private.Unavailable):
                self.records.put_note(db,"rpc","first",0,"Other note","No rekey")
            self.assertEqual(tuple(db.execute("SELECT actor,seal FROM org_private_index ORDER BY actor")),before)
            self.assertEqual(db.execute("SELECT count(*) FROM org_private_records").fetchone()[0],1)
