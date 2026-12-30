"""One fixed registration, synthetic credentials, disposable native PostgreSQL and offline HTTP."""
import json
import os
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import cloud_learning, cloud_services as services, org_grants, org_store as store
from studio.org_private_records import Records, Unavailable
from tests import test_org_requests as fixture
from tests.native_pg_fixture import native_workspace, reopen_workspace


ACTOR = fixture.ACTOR
SLOT = "personal-sample"
ACCOUNT = "c4" * 16
VALUE = b"synthetic-dedicated-example"
LABEL = "Private desk"


class MemberServices(TestCase):
    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=fixture.NOW))
        self.now=fixture.NOW
        self.enterContext(patch.dict(os.environ,{"STUDIO_CONNECTION_SAMPLE_KEY":"synthetic-offline-example"},clear=True))
        for name in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            offline=self.enterContext(patch(name,side_effect=AssertionError("Offline only")))
            self.addCleanup(offline.assert_not_called)
        self.transport=self.enterContext(patch.object(services,"_exchange",side_effect=AssertionError("No shared dispatch")))
        self.addCleanup(self.transport.assert_not_called)
        self.cipher=AESGCM(AESGCM.generate_key(bit_length=256))
        self.config=fixture.profile("service_read")
        self.config["member"]=dict(actor=ACTOR,slot=SLOT,account=ACCOUNT,revision=1)
        self.deploy()
        self.bind()

    def deploy(self):
        os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([self.config])
        self.target,=services.catalogue()

    def bind(self,namespace="workspace"):
        self.records=Records(self.cipher,namespace=namespace,adapters=services.member_adapters())

    def put(self,revision=0,*,actor=ACTOR,value=VALUE,binding=None):
        with store.database(self.path,write=True) as db:
            self.records.put_credential(db,actor,SLOT,revision,LABEL,
                binding or services.member_binding(self.target),value)

    def available(self,actor,target=None):
        with store.database(self.path) as db:
            return (target or self.target) in services.catalogue(db,actor)

    def permit(self,target=None):
        target=target or self.target
        with store.database(self.path,write=True) as db:
            targets=services.targets(db,self.now)
            data=dict(action="grant",operation="service_read",target=target,actor=ACTOR,team=False,day_limit=3,
                expires_at=self.now+3600,max_micros=80,limit_micros=120,evidence="Current receipt",
                remedy="Inspect before another attempt",confirm=True)
            return org_grants.manage(db,self.now,data,targets)

    def grant(self,target=None,actor=ACTOR):
        with store.database(self.path) as db:
            return org_grants.find(db,self.now,actor,"service_read",target or self.target)

    def plan(self):
        return services.prepare(self.target,"check",{"id":"private-input"})

    def rejected(self,plan=None,*,records=True,actor=ACTOR):
        # The fixed private-record adapter still rejects mismatched custody.
        # This unit intentionally authorizes no dispatch or provider request.
        with store.database(self.path) as db:
            with self.assertRaises((ValueError,Unavailable,store.Conflict)):
                services.dispatcher(db,actor,plan or self.plan(),self.records if records else None)
            self.assertFalse(db.execute("SELECT 1 FROM org_service_requests").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def test_one_fixed_member_even_under_owner_grant_and_after_restart(self):
        self.put(actor="rpc",value=b"synthetic-other-example")
        self.assertFalse(self.available("rpc"))
        self.assertFalse(self.available(ACTOR))
        self.put()
        self.permit()
        self.assertTrue(self.available(ACTOR))
        self.assertFalse(self.available("rpc"))
        self.assertFalse(self.available(""))
        self.assertIsNone(self.grant(actor="rpc"))
        self.path=reopen_workspace(self,self.path)
        self.bind()
        with store.database(self.path) as db:
            plan=self.plan()
            sender,_=services.dispatcher(db,ACTOR,plan,self.records)
            board=cloud_learning._scope(db,self.now)
            visible=(services.catalogue(),board,plan,list(db.execute("SELECT title,body FROM org_events")))
            for private in (VALUE.decode(),ACCOUNT,SLOT,LABEL,"synthetic-offline-example"):
                self.assertNotIn(private,str(visible))
        # Preparing a bound adapter is not a grant to execute it.
        self.assertFalse(sender(plan,authorized=lambda:False)["dispatched"])
        self.rejected(actor="rpc")

    def test_plain_execute_and_unbound_use_cannot_select_a_member_key(self):
        self.put()
        self.permit()
        plan=self.plan()
        self.assertFalse(services.execute(plan,authorized=lambda:True)["dispatched"])
        with store.database(self.path) as db:
            self.assertFalse(self.records.use_credential(db,ACTOR,SLOT,1,services.member_binding(self.target)))

    def test_owner_scope_requires_present_record_and_included_operator(self):
        with store.database(self.path) as db:
            self.assertEqual(services.targets(db,self.now),[])
        self.put()
        with store.database(self.path,write=True) as db:
            board=cloud_learning._scope(db,self.now)
            target,=board["targets"]
            self.assertEqual(target["operator"],ACTOR)
            data=dict(action="grant",operation="service_read",target=target["target"],actor="rpc",
                team=False,day_limit=1,expires_at=self.now+3600,max_micros=80,limit_micros=80,
                evidence="Check response",remedy="Hold and check",confirm=True,scope=board["scope"])
            with self.assertRaises(ValueError):
                cloud_learning._grant(db,self.now,dict(data))
            cloud_learning._grant(db,self.now,dict(data,actor=ACTOR))
        self.assertIsNotNone(self.grant())
        self.assertIsNone(self.grant(actor="rpc"))
        self.assertFalse(self.available(""))

    def test_existing_project_grant_cannot_activate_a_dedicated_account(self):
        self.put()
        member=self.target
        dedicated=self.config.pop("member")
        self.deploy()
        self.permit()
        project=self.target
        self.assertNotEqual(project,member)
        self.config["member"]=dedicated
        self.deploy()
        self.assertEqual(self.target,member)
        self.assertIsNone(self.grant())
        self.assertFalse(self.available(""))

    def test_missing_adapter_cannot_fall_back(self):
        self.put()
        self.rejected(records=False)
        self.records=Records(self.cipher,namespace="workspace",adapters={})
        self.rejected()

    def test_wrong_workspace_cannot_fall_back(self):
        self.put()
        self.bind("other-workspace")
        self.rejected()

    def test_another_account_cannot_fall_back(self):
        service,_=services.member_binding(self.target)
        self.put(binding=(service,"a7"*16))
        self.rejected()

    def test_invalid_credential_cannot_fall_back(self):
        self.put(value=b"bad\r\nheader-auth-value")
        self.rejected()

    def test_removed_binding_cannot_reinterpret_original_plan_as_project(self):
        self.put()
        plan=self.plan()
        self.config.pop("member")
        self.deploy()
        self.assertNotIn(plan["target"],services.catalogue())
        self.rejected(plan)

    def test_contract_change_requires_matching_credential_even_with_new_grant(self):
        self.put()
        self.permit()
        old=self.target
        self.config["root"]+="/v2"
        self.deploy()
        self.assertNotEqual(self.target,old)
        self.assertIsNone(self.grant())
        self.permit()
        self.bind()
        self.rejected()

    def test_invalid_member_profile_never_becomes_project(self):
        m=self.config["member"]
        for invalid in (None,{},dict(m,revision=True),dict(m,revision=0),dict(m,slot="../x"),
                        dict(m,account="login"),dict(m,header="other")):
            self.config["member"]=invalid
            os.environ["CLOUD_SERVICE_CONNECTIONS"]=json.dumps([self.config])
            self.assertFalse(services.catalogue())
            self.assertFalse(services.member_adapters())

    def test_retired_member_cannot_assign_credential_to_replacement(self):
        self.put()
        self.permit()
        with store.database(self.path,write=True) as db:
            successor=store.retire(db,self.now,store.member(db,ACTOR),"Seat changed",True,owner=True)
        self.put(actor=successor)
        self.assertFalse(self.available(successor))
        self.assertFalse(self.available(ACTOR))
        with store.database(self.path) as db:
            with self.assertRaises(ValueError):
                services.prepare(self.target,"check",{"id":"private-input"},db=db,actor=ACTOR)

    def test_rotate_between_offer_and_dispatch_requires_new_approval(self):
        self.put()
        self.permit()
        old=self.target
        plan=self.plan()
        self.assertTrue(self.available(ACTOR))
        self.put(1,value=b"synthetic-rotated-example")
        self.assertFalse(self.available(ACTOR))
        self.rejected(plan)
        self.config["member"]["revision"]=2
        self.deploy()
        self.assertNotEqual(old,self.target)
        self.bind()
        self.assertIsNone(self.grant())
        self.assertFalse(self.available(""))

    def test_forgotten_credential_cannot_bind_original_plan(self):
        self.put()
        self.permit()
        plan=self.plan()
        with store.database(self.path,write=True) as db:
            self.records.forget(db,ACTOR,SLOT,1)
        self.assertFalse(self.available(ACTOR))
        self.rejected(plan)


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
