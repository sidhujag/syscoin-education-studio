"""Current signed service receipts are independent of unrelated note revisions."""
from unittest import TestCase
from studio import org_knowledge, org_store as store
from tests import test_peer_services as signed


class ServiceSources(TestCase):
    def setUp(self):
        self.t=t=signed.SignedServices()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.prepare()
        self.item=t.call(t.request)
        # An ordinary note is not the signed service request's authority.
        with t.w.db(write=True) as db:
            now=t.w.now-2
            self.source=org_knowledge.remember(db,sector=store.member(db,t.actor)["sector"],
                kind="note",title="Compatibility finding",body="Red v12 returned a block hash.",
                source="Checked example",now=now,shared=True)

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

    def test_explicitly_unrelated_note_revision_does_not_change_request(self):
        self.correct()
        self.assertEqual(self.run_once("succeeded",1)["response"],{"state":"worker-only"})

    def test_unknown_request_is_not_replayed_after_unrelated_note_revision(self):
        def lost(*a,**k):
            self.correct()
            raise TimeoutError()
        self.t.transport.side_effect=lost
        result=self.run_once("unknown",1)
        self.assertIsNone(result["spent_micros"])
        self.t.w.now+=180
        self.assertFalse(self.t.tick())
        self.t.transport.assert_called_once()
