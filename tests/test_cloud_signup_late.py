"""An overlapping expiry must neither lose a submitted key nor resume registration."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_resources as vault, cloud_signup as worker, org_store as store
from tests import test_org_enrollment_signup as flow, test_signup_returns as returns
from tests.test_org_enrollment_signup import ACTOR, SLOT, provider


class LateSignup(TestCase):
    def setUp(self):
        t=self.t=flow.Enrollment()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.allow()
        t.stage("engineering")

    def overlap(self,after=None,response=provider.CREATED):
        t=self.t
        t.now=t.card()["expires_at"]-1
        original=t.adapter.getresponse
        ticks=[]
        def delayed():
            t.now+=2
            ticks.append(t.tick())  # Separate transactions while the POST is in flight.
            if after:
                after()
            return original()
        t.adapter.responses.append(response)
        with patch.object(t.adapter,"getresponse",delayed):
            self.assertTrue(t.tick())
        self.assertEqual(ticks,[True])
        store.init(t.path,t.now)
        self.assertFalse(t.tick())
        self.assertEqual(t.adapter.events,["reserve","POST"])
        self.assertFalse(t.rows("SELECT * FROM org_accounts"))
        self.assertFalse(t.rows("SELECT * FROM org_mail_pool"))
        self.assertEqual(t.card()["status"],"unknown")
        self.assertFalse(t.card()["can_approve"])

    def test_permission_expires_after_dispatch(self):
        t=self.t
        t.inventory.save(revision=0,value=b"")
        self.overlap()
        with t.inventory.connection() as (db,cipher):
            row=vault._locked(db,SLOT)
            self.assertEqual(row[1],1)
            self.assertEqual(vault._open(cipher,row),provider.KEY.encode())
            self.assertNotIn(provider.KEY.encode(),row[4])
        self.assertEqual(t.rows("SELECT receipt,seal FROM org_agent_signup"),
            [(worker.adapter.public(provider.SAVED)["receipt"],worker._seal(row))])
        with t.db() as db:
            self.assertTrue(worker.ledger.reserved(db,SLOT))
            self.assertNotIn(provider.KEY.encode(),db.serialize())
        with self.assertRaises(store.Conflict):
            t.decide("attach",human_email=provider.HUMAN)
        self.assertEqual(t.adapter.events,["reserve","POST"])

    def test_competing_key_is_never_replaced(self):
        t=self.t
        self.overlap(lambda:t.inventory.save(value=b"replacement"))
        with t.inventory.connection() as (db,cipher):
            self.assertEqual(vault._open(cipher,vault._locked(db,SLOT)),b"replacement")
        self.assertEqual(t.rows("SELECT receipt,seal FROM org_agent_signup"),[("","")])

    def test_cleared_slot_is_not_the_original_empty_slot(self):
        t=self.t
        self.overlap(lambda:t.inventory.save(revision=2,value=b""))
        with t.inventory.connection() as (db,cipher):
            row=vault._locked(db,SLOT)
            self.assertEqual((row[1],vault._open(cipher,row)),(2,b""))
        self.assertEqual(t.rows("SELECT receipt,seal FROM org_agent_signup"),[("","")])

    def test_other_private_provider_wins(self):
        t=self.t
        other="botsinbox:"+ACTOR
        self.overlap(lambda:t.inventory.save(slot=other))
        with t.inventory.connection() as (db,cipher):
            self.assertEqual(db.execute("SELECT slot FROM studio_resources").fetchall(),[(other,)])
            self.assertEqual(vault._open(cipher,vault._locked(db,other)),b"synthetic")
        self.assertEqual(t.rows("SELECT receipt,seal FROM org_agent_signup"),[("","")])

    def test_revoked_then_reapproved_does_not_accept_unsent_claim(self):
        t=self.t
        t.decide("revoke")
        t.allow()
        t.stage("engineering")
        with patch.object(worker,"_execute") as dispatch:
            self.assertTrue(t.tick())
        service,claim,clock=dispatch.call_args.args
        t.now+=worker._LEASE
        self.assertTrue(t.tick())
        self.assertEqual(t.card()["status"],"expired")
        self.assertFalse(worker._store(service,claim,provider.KEY,provider.SAVED,clock))
        self.assertEmpty()
        self.assertEqual(t.adapter.events,[])

    def test_invalid_response_is_not_stored(self):
        self.overlap(response=dict(provider.CREATED,inbox_id=""))
        self.assertEmpty()

    def assertEmpty(self):
        with self.t.inventory.connection() as (db,_):
            self.assertFalse(db.execute("SELECT 1 FROM studio_resources").fetchone())
        self.assertEqual(self.t.rows("SELECT receipt,seal FROM org_agent_signup"),[("","")])

    def test_only_the_original_claim_can_seal_after_expiry(self):
        with patch.object(worker,"_store",return_value=False) as save:
            self.overlap()
        service,claim,key,receipt,clock=save.call_args.args
        for change in (dict(revision=claim["revision"]-1),dict(path="changed"),
                       dict(requester=ACTOR),dict(deadline=claim["deadline"]-1)):
            with self.subTest(change=change):
                self.assertFalse(worker._store(service,dict(claim,**change),key,receipt,clock))
                self.assertEmpty()

    def test_finished_unknown_is_not_a_sibling_expiry(self):
        t=self.t
        t.adapter.responses.append(provider.CREATED)
        with patch.object(worker,"_store",return_value=False) as save:
            self.assertTrue(t.tick())
        self.assertEqual(t.card()["status"],"unknown")
        t.now+=worker._LEASE
        self.assertFalse(worker._store(*save.call_args.args))
        self.assertEmpty()

    def interrupt(self,step,change):
        """Apply a change while either the POST or the organization GET is in flight."""
        t=self.t
        deadline=t.card()["expires_at"]
        t.now=deadline-2
        original=t.adapter.getresponse
        responses=[]
        def delayed():
            if t.adapter.events[-1]==step:
                responses.append(change(deadline))
            return original()
        t.adapter.responses.append(provider.CREATED)
        if step=="GET":
            t.adapter.responses.append(provider.ORG)
        with patch.object(t.adapter,"getresponse",delayed):
            self.assertTrue(t.tick())
        self.assertEqual(len(responses),1)
        self.assertEqual(t.adapter.events,["reserve","POST"]+(["GET"] if step=="GET" else []))
        t.now=deadline+1
        store.init(t.path,t.now)
        self.assertEqual(t.card()["status"],"unknown")
        self.assertFalse(t.tick())
        self.assertFalse(t.rows("SELECT * FROM org_accounts"))
        self.assertFalse(t.rows("SELECT * FROM org_mail_pool"))
        self.assertEqual(t.rows("SELECT receipt FROM org_agent_signup"),
                         [(worker.adapter.public(provider.SAVED)["receipt"],)])
        return responses[0]

    def sweep_ahead(self,deadline):
        self.t.now=deadline-.020
        return worker.tick(self.t.service,clock=lambda:deadline+.020)

    def test_durable_expiry_beats_slightly_slower_dispatch_clock(self):
        self.assertTrue(self.interrupt("POST",self.sweep_ahead))
        with self.t.inventory.connection() as (db,cipher):
            row=vault._locked(db,SLOT)
            self.assertEqual(vault._open(cipher,row),provider.KEY.encode())
            self.assertEqual(self.t.rows("SELECT seal FROM org_agent_signup"),[(worker._seal(row),)])

    def test_durable_expiry_between_reads_stops_inbox_lookup(self):
        self.assertTrue(self.interrupt("GET",self.sweep_ahead))

    def test_local_deadline_alone_stops_inbox_lookup(self):
        self.interrupt("GET",lambda deadline:setattr(self.t,"now",deadline))

    def test_rollback_before_dispatch_time_grants_no_reads(self):
        self.interrupt("POST",lambda deadline:setattr(self.t,"now",deadline-3))

    def test_rotated_slot_stops_inbox_lookup(self):
        self.interrupt("GET",lambda _:self.t.inventory.save(revision=2,value=b"replacement"))
        with self.t.inventory.connection() as (db,cipher):
            self.assertEqual(vault._open(cipher,vault._locked(db,SLOT)),b"replacement")

    def test_stop_between_reads_stops_inbox_lookup(self):
        self.interrupt("GET",lambda _:self.t.swarm.org_shutdown.set())

    def test_expiry_during_attachment_readback_stops_second_read_and_write(self):
        t=self.t
        t.adapter.responses.extend([provider.CREATED,provider.ORG,provider.INBOX])
        self.assertTrue(t.tick())
        original=t.adapter.getresponse
        def delayed():
            t.now+=worker._LEASE
            return original()
        t.adapter.responses.append(provider.ORG)
        with patch.object(t.adapter,"getresponse",delayed):
            self.assertEqual(t.decide("attach",human_email=provider.HUMAN)["status"],"held")
        self.assertEqual(t.adapter.events,["reserve","POST","GET","GET","GET"])
        self.assertFalse(t.rows("SELECT * FROM org_accounts"))


class LateSignupReturn(TestCase):
    def test_lease_expiry_returns_exactly_one_unconfirmed_status(self):
        case=returns.SignupReturns()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.queue()
        original=case.adapter.getresponse
        ticks=[]
        def delayed():
            case.f.now+=worker._LEASE
            case.h.t.now=case.f.now
            ticks.append(worker.tick(case.h.service,clock=lambda:case.f.now))
            return original()
        with patch.object(case.adapter,"getresponse",delayed):
            self.assertTrue(case.dispatch(provider.CREATED))
        self.assertEqual(ticks,[True])
        case.restart()
        self.assertEqual(case.state(),"unknown")
        case.status("unconfirmed outcome")
        case.inactive()
        self.assertEqual(case.adapter.events,["reserve","POST"])
        self.assertEqual(case.f.one("SELECT receipt FROM org_agent_signup")[0],
                         worker.adapter.public(provider.SAVED)["receipt"])
