"""One fixed registration, synthetic credentials, disposable SQLite and offline HTTP."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import cloud_learning, cloud_services as services, org_requests, org_store as store
from studio.org_private_records import Records
from tests import test_org_requests as fixture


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
        self.assertIn("queued", self.f.submit())

    def held(self):
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.calls, 0)
        self.assertEqual(self.f.rows("SELECT state,plan,receipt FROM org_service_requests"), [("held","","")])
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros FROM org_grant_claims"), [("failed",0)])

    def test_one_fixed_member_even_under_team_grant_and_after_restart(self):
        f = self.f
        self.put(actor="rpc", value=b"synthetic-other-example")
        self.assertNotIn("services", f.offer("rpc"))
        self.assertNotIn("services", f.offer())
        self.put()
        self.permit(actor="engineering", team=True)
        self.assertNotIn("services", f.offer("rpc"))
        self.assertIn("held", f.submit(f.offer(), actor="rpc"))
        question = f.ask()
        packet = f.offer(messages=[question])
        self.assertIn("queued", f.submit(packet, question=question["id"]))
        plan, = f.rows("SELECT plan FROM org_service_requests")
        store.init(f.path, f.now)
        self.bind()
        with patch.object(services, "_exchange", self.transport), patch.object(services, "HTTPSConnection") as tls:
            conn = tls.return_value
            response = conn.getresponse.return_value.__enter__.return_value
            response.status, response.length = 200, 0
            response.read.return_value = json.dumps(dict(state="ok", cost=25, ignored=VALUE.decode())).encode()
            self.assertTrue(f.tick())
            self.assertFalse(f.tick())
            conn.request.assert_called_once()
            method, path, payload, headers = conn.request.call_args.args
            self.assertEqual((method, path, payload), ("GET","/v1/items/private-input",None))
            self.assertEqual(headers["Authorization"], "Bearer " + VALUE.decode())
        row, = f.status()
        self.assertEqual((row["response"],row["spent_micros"]), ({"state":"ok"},25))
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
        self.assertIn("services", f.offer())
        self.assertNotIn("services", f.offer("rpc"))
        self.assertFalse(f.tick())

    def test_existing_project_grant_cannot_activate_a_dedicated_account(self):
        self.put()
        member = self.f.target
        self.f.permit()  # Original deployment and grant.
        self.assertNotEqual(self.f.target, member)
        self.assertIn("services", self.f.offer())
        self.deploy()
        self.assertNotIn("services", self.f.offer())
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
        self.assertNotIn("services", self.f.offer())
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
        self.assertNotIn("services", self.f.offer(successor))
        self.held()

    def test_rotate_between_offer_and_dispatch_requires_new_approval(self):
        self.put()
        self.permit()
        old = self.f.target
        offer = self.f.offer()
        self.queued()
        self.put(1, value=b"synthetic-rotated-example")
        self.assertNotIn("services", self.f.offer())
        self.assertIn("held", self.f.submit(offer))
        self.held()
        self.config["member"]["revision"] = 2
        self.deploy()
        self.bind()
        self.assertNotIn("services", self.f.offer())
        self.permit()
        self.assertNotEqual(old, self.f.target)
        self.f.update("UPDATE org_minds SET turns=turns+1 WHERE id=?",ACTOR)
        self.queued()
        with patch.object(services, "_exchange", wraps=self.f.exchange) as send:
            self.assertTrue(self.f.tick())
            self.assertEqual(send.call_args.args[1], "synthetic-rotated-example")
        self.assertEqual(self.f.status()[0]["state"], "succeeded")

    def test_forgotten_during_connect_is_held_before_write(self):
        self.put()
        self.permit()
        self.queued()
        def forget():
            with store.database(self.f.path, write=True) as db:
                self.records.forget(db, ACTOR, SLOT, 1)
        with patch.object(services, "_exchange", self.transport), patch.object(services, "HTTPSConnection") as tls:
            tls.return_value.connect.side_effect = forget
            self.held()
            tls.return_value.request.assert_not_called()

    def test_rotate_after_write_withholds_response_but_retains_authenticated_spend(self):
        self.put()
        self.permit()
        self.queued()
        self.f.callback = lambda:self.put(1, value=b"synthetic-rotated-example")
        self.assertTrue(self.f.tick())
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.calls, 1)
        self.assertEqual(self.f.rows("SELECT state,response,length(receipt) FROM org_service_requests"),
                         [("withheld",None,64)])
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros FROM org_grant_claims"), [("succeeded",25)])
        self.assertFalse(self.f.rows("SELECT * FROM org_work"))

    def test_late_receipt_after_registration_change_still_settles_original_cost(self):
        self.put()
        self.permit()
        self.queued()
        def pending(*args):
            self.f.expire_dispatch()
            self.config["member"]["account"] = "d7"*16
            self.deploy()
            return 202,b'{"cost":32}'
        with patch.object(services, "_exchange", side_effect=pending) as send:
            self.assertTrue(self.f.tick())
            self.assertFalse(self.f.tick())
            send.assert_called_once()
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros,length(receipt) FROM org_grant_claims"),
                         [("unknown",32,64)])
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE kind='service'")), 1)

    def test_forgotten_after_success_retires_private_detail(self):
        self.put()
        self.permit()
        self.queued()
        self.assertTrue(self.f.tick())
        row, = self.f.status()
        with store.database(self.f.path, write=True) as db:
            self.assertIn("response", org_requests.receipt(db, ACTOR, self.f.now, row))
            self.records.forget(db, ACTOR, SLOT, 1)
            receipt = org_requests.receipt(db, ACTOR, self.f.now, row)
            self.assertEqual(receipt["spent_micros"],25)
            self.assertNotIn("response", receipt)

    def test_echoed_credential_never_reaches_receipt(self):
        self.put()
        self.permit()
        self.queued()
        raw = json.dumps(dict(state="echo " + VALUE.decode(), cost=12)).encode()
        with patch.object(services, "_exchange", return_value=(200,raw)):
            self.assertTrue(self.f.tick())
        self.assertEqual(self.f.rows("SELECT state,response FROM org_service_requests"), [("unknown",None)])
        self.assertEqual(self.f.rows("SELECT spent_micros FROM org_grant_claims"), [(12,)])
