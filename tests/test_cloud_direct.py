"""Current owner DM boundary and historical quote reads; no central reply engine."""
from unittest import TestCase
from studio import org_store as store
from tests import test_cloud_portal_requests as portal
API=portal.API
# Existing pure historical readers share this neutral pool fixture.
from tests.neutral_portal_fixture import Pool  # noqa: F401


class OwnerMessages(TestCase):
    def setUp(self):
        self.web=portal.PortalRequests()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.count=0

    def post(self,body,actor="coordinator",**fields):
        self.count+=1
        payload=dict(member_id=actor,request_id=f"dm-{self.count}",body=body,version=1,**fields)
        reply=self.web.post("message",payload)
        return payload,reply

    def page(self,actor):
        response=self.web.client.get(API+"messages&member="+actor)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_owner_message_without_hosted_start_is_private_idempotent_and_does_not_infer(self):
        before=self.web.state()
        data,receipt=self.post("Explicit private question")
        self.web.client=self.web.open()
        self.assertEqual(self.web.post("message",data),receipt)
        self.web.post("message",dict(data,body="Different question"),409)
        self.assertEqual([(row["id"],row["body"]) for row in self.page("coordinator")["items"]],
                         [(receipt["event_id"],data["body"])])
        self.assertNotIn(data["body"],str(self.page("engineering")))
        self.assertNotIn(data["body"],self.web.client.get(API+"snapshot").text)
        for retired in ("reply","direct"):
            self.web.post(retired,dict(member_id="coordinator",event_id=receipt["event_id"],confirm_spend=True),404)
        self.assertEqual(before,self.web.state())

    def test_exact_old_reply_remains_readable_and_never_crosses_another_dm(self):
        for subject in ("Review Project #41", "Check https://example.invalid/guide"):
            _,first=self.post(subject)
            for i in range(20):
                self.post(f"Different discussion {i}.")
            self.post("Separate engineering message",actor="engineering")
            _,last=self.post("Please explain this.",reply_to=first["event_id"])
            item=next(i for i in self.page("coordinator")["items"] if i["id"]==last["event_id"])
            self.assertEqual(item["reply"]["body"],subject)
            self.assertNotIn("Separate engineering message",str(self.page("coordinator")))
            self.web.post("message",dict(member_id="engineering",request_id=f"foreign-{last['event_id']}",
                version=1,body="Wrong thread",reply_to=first["event_id"]),409)

    def test_historical_owner_answer_kept_without_synthetic_hosted_reply(self):
        data,receipt=self.post("What is the saved check?")
        with store.database(self.web.service.swarm.db_path,write=True) as db:
            from studio import org_chat
            report=store.event(db,1_800_000_001,"coordinator","progress","Archived answer","The documented check passed.")
            org_chat.answer(db,"coordinator",report,[dict(id=receipt["event_id"],body=data["body"])])
        self.web.client=self.web.open()
        page=self.page("coordinator")
        self.assertIn("The documented check passed.",str(page))
        self.assertNotIn("The documented check passed.",str(self.page("engineering")))
        self.assertEqual(self.web.state()[2],0)
