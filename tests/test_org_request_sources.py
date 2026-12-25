"""Current signed service receipts respect withdrawn prior evidence references."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_services, org_knowledge, org_reference_sources, org_requests, org_sessions, org_store as store
from tests import test_peer_services as signed


class ServiceSources(TestCase):
    def setUp(self):
        self.t=t=signed.SignedServices()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.prepare()
        self.item=t.call(t.request)
        # Synthetic prior completed evidence only. Never construct a
        # hosted dispatch opportunity or infer a dependency from a prompt.
        with t.w.db(write=True) as db:
            now=t.w.now-2
            who=store.member(db,t.actor)
            self.source=store.remember(db,now,t.actor,"personal",who,"note","Compatibility finding",
                "Red v12 returned a block hash.","Historical reviewed result")
            event=store.event(db,now,t.actor,"progress","Historical result")
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,0,?,?,'historical','completed')""",(t.actor,now,now+1)).lastrowid
            historical_sessions.install(db)
            self.job=db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,
                title,kind,brief,helpers,cents,created,updated,state,event_id,note)
                VALUES(?,?,?,'historical','prior-fixture',0,0,'Compatibility','research','Prior result',0,0,
                ?,?,'completed',?,?)""",(turn,t.actor,who["sector"],now,now,event,self.source)).lastrowid

    def bind(self):
        with self.t.w.db(write=True) as db:
            org_reference_sources.bind(db,"service",self.item["id"],1,[("arg0",self.job,self.source)])
            self.assertTrue(org_requests.source_current(db,self.item["id"]))

    def correct(self):
        t=self.t
        with t.w.db(write=True) as db:
            org_knowledge.supersede(db,self.source,title="Retest",body="Red failed verification.",
                    now=t.w.now,source="New result")

    def run_once(self,state,calls):
        t=self.t
        self.assertTrue(t.tick())
        self.assertFalse(t.tick())
        self.assertEqual(t.transport.call_count,calls)
        result=t.call(t.lookup)
        self.assertEqual(result["state"],state)
        return result

    def test_correction_after_enqueue_holds_exact_linked_request(self):
        self.bind()
        self.correct()
        self.assertEqual(self.run_once("held",0)["spent_micros"],0)

    def test_correction_during_dispatch_keeps_receipt_but_withholds_response(self):
        self.bind()
        def transport(*a,**k):
            self.correct()
            return 200,b'{"state":"worker-only","cost":25}'
        self.t.transport.side_effect=transport
        result=self.run_once("withheld",1)
        self.assertEqual(result["spent_micros"],25)
        self.assertNotIn("response",result)

    def test_correction_at_final_authorization_releases_unspent_claim(self):
        self.bind()
        original=cloud_services.dispatcher
        def dispatcher(*a,**k):
            send,verify=original(*a,**k)
            def pending(plan,*,authorized):
                self.assertTrue(authorized())
                self.correct()
                self.assertFalse(authorized())
                return send(plan,authorized=authorized)
            return pending,verify
        with patch.object(cloud_services,"dispatcher",side_effect=dispatcher):
            self.assertEqual(self.run_once("held",0)["spent_micros"],0)

    def test_explicitly_unrelated_request_still_runs(self):
        self.correct()
        self.assertEqual(self.run_once("succeeded",1)["response"],{"state":"worker-only"})

    def test_receipt_after_later_correction_retains_cost_without_response(self):
        self.bind()
        self.assertIn("response",self.run_once("succeeded",1))
        self.correct()
        result=self.t.call(self.t.lookup)
        self.assertEqual(result["spent_micros"],25)
        self.assertNotIn("response",result)
        self.assertFalse(self.t.tick())
        self.t.transport.assert_called_once()

    def test_unknown_request_is_not_replayed_after_source_correction(self):
        self.bind()
        def lost(*a,**k):
            self.correct()
            raise TimeoutError()
        self.t.transport.side_effect=lost
        result=self.run_once("unknown",1)
        self.assertIsNone(result["spent_micros"])
        self.t.w.now+=180
        self.assertFalse(self.t.tick())
        self.t.transport.assert_called_once()
