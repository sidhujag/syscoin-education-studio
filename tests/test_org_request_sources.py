"""Review corrections reach service requests and recipes before the next use."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_services, org_knowledge, org_requests, org_store as store
from tests import test_org_requests as services, test_org_review_memory as review


class ServiceSources(TestCase):
    def fixture(self, case):
        item=case()
        self.addCleanup(item.doCleanups)
        item.setUp()
        return item

    def setUp(self):
        self.r=r=self.fixture(review.ReviewMemory)
        self.t=t=self.fixture(services.Requests)
        job,self.source=r.result()
        r.turn(r.boss,"Review the compatibility check.",quality=review.q.vote(job),memory=review.NOTE)
        t.path,t.now=r.f.path,r.f.now
        profile=services.profile("service_write")
        op=profile["spec"]["paths"]["/items/{id}"]["post"]
        op["requestBody"]=dict(required=True,content={"application/json":dict(schema=dict(
            type="object",properties=dict(observation=dict(type="string")),required=["observation"]))})
        with patch.object(services,"profile",return_value=profile):
            t.permit("service_write",actor=r.boss,expires_at=t.now+3600)

    def use(self,text=review.FACT,*,share=False):
        r,t=self.r,self.t
        item=dict(action="share" if share else "send",target=t.target,operation="check",question=0,
                  arguments="{}" if share else json.dumps(dict(id="comparison",observation=text)),
                  recipe=text if share else "")
        packet=r.turn(r.boss,"Which Red v12 compatibility check comes next?",service_request=item)
        self.assertIn(review.FACT,str(packet["memory"]))
        r.f.restart()
        t.service.swarm=r.f.swarm
        t.now=r.f.now+1

    def correct(self):
        with store.database(self.t.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Retest",body="Red failed verification.",
                                    now=self.t.now,source="New result")

    def run_once(self,state,calls):
        self.assertTrue(self.t.tick())
        self.assertFalse(self.t.tick())
        self.assertEqual(self.t.calls,calls)
        self.assertEqual(self.t.status(self.r.boss)[0]["state"],state)

    def test_correction_after_enqueue_holds_the_quoted_request(self):
        self.use()
        self.correct()
        self.run_once("held",0)

    def test_source_withdrawn_during_dispatch_keeps_receipt_but_withholds_response(self):
        self.use()
        self.t.callback=lambda:self.r.withdraw(self.source)
        self.run_once("withheld",1)
        item=self.t.status(self.r.boss)[0]
        self.assertEqual(item["spent_micros"],25)
        self.assertIsNone(item["response"])

    def test_correction_at_final_authorization_releases_unspent_claim(self):
        self.use()
        execute=cloud_services.execute
        def pending(plan,*,authorized):
            self.assertTrue(authorized())
            self.correct()
            self.assertFalse(authorized())
            return execute(plan,authorized=authorized)
        with patch.object(cloud_services,"execute",side_effect=pending):
            self.run_once("held",0)
        self.assertEqual(self.t.status(self.r.boss)[0]["spent_micros"],0)

    def test_unrelated_request_still_runs(self):
        self.use("Prepare a separate release checklist.")
        self.correct()
        self.run_once("succeeded",1)

    def test_receipt_after_later_correction_preserves_cost_without_reoffering_response(self):
        self.use()
        self.run_once("succeeded",1)
        row=self.t.status(self.r.boss)[0]
        with store.database(self.t.path) as db:
            self.assertIn("response",org_requests.receipt(db,self.r.boss,self.t.now,row))
        self.correct()
        with store.database(self.t.path) as db:
            item=org_requests.receipt(db,self.r.boss,self.t.now,row)
            self.assertEqual(item["spent_micros"],25)
            self.assertNotIn("response",item)

    def test_shared_recipe_follows_only_quoted_evidence(self):
        self.use(share=True)
        self.assertTrue(self.r.active(review.FACT))
        self.r.withdraw(self.source)
        self.assertFalse(self.r.active(review.FACT))
        self.assertFalse(self.t.tick())

    def test_unknown_write_is_never_replayed_after_source_correction(self):
        self.use()
        def lost():
            self.correct()
            raise TimeoutError
        self.t.callback=lost
        self.run_once("unknown",1)
        self.assertIsNone(self.t.status(self.r.boss)[0]["spent_micros"])
        self.r.f.restart()
        self.t.service.swarm=self.r.f.swarm
        self.t.now+=180
        self.assertFalse(self.t.tick())
        self.assertEqual(self.t.calls,1)

    def test_independent_recipe_survives_correction(self):
        text="Send the project code in the reference field."
        self.use(text,share=True)
        self.correct()
        self.assertTrue(self.r.active(text))
        self.assertFalse(self.t.tick())
