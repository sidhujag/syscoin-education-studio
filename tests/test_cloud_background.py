"""Hosted workflow tests with real Git, disposable Postgres and offline OpenAI SDK transports."""
import json
from unittest import TestCase, SkipTest
from unittest.mock import patch

from studio import cloud_background as bg, org_store
from tests import test_cloud_maintenance as private
from tests.test_cloud_builder import TEST,REGRESSION
from tests.test_cloud_provider import response

try:
    import httpx2
    import openai
except ImportError:
    raise SkipTest("Install the worker SDK for background transport tests.")


class Responses(TestCase):
    def setUp(self):
        fixture=self.fixture=private.Maintenance()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.approval.update(background=True)
        self.f=fixture.f
        self.rows=fixture.rows
        self.wire=[]
        self.payloads=[]
        self.after=20
        self.mode="ready"
        self.on_send=self.on_read=None
        self.proposal=dict(changes=[dict(path="example.py",before="n+1",content="n*2"),
                    dict(path=TEST,before="",content=REGRESSION)],tests=[TEST],title="Fix double",
                    summary="Double the input.",drafts=[],read=[],search=[])
        self.enterContext(patch.object(openai,"DefaultHttpxClient",side_effect=self.client))
        fixture.start()
        fixture.signal()
        self.assertTrue(self.f.tick(self.f.cold(),after=self.after))
        self.assertEqual(self.rows("SELECT status FROM org_coding"),[("queued",)])

    def client(self,**kw):
        return httpx2.Client(transport=httpx2.MockTransport(self.respond),**kw)

    def respond(self,request):
        self.assertEqual(request.url.host,"api.openai.com")
        path=request.url.path
        self.wire.append((request.method,path))
        if path=="/v1/responses":
            packet=json.loads(request.content)
            self.payloads.append(packet)
            if self.on_send:
                self.on_send()
            if self.mode=="lost":
                raise httpx2.ReadTimeout("Acknowledgment lost",request=request)
            if self.mode=="quota":
                return httpx2.Response(429,json=dict(error=dict(code="insufficient_quota")))
            return httpx2.Response(200,json=dict(id="resp_"+str(len(self.payloads)),status="queued"))
        if self.on_read:
            self.on_read()
        ident=path.split("/")[3]
        if self.mode=="pollquota":
            return httpx2.Response(429,json={"error":{"code":"insufficient_quota"}})
        if self.mode=="busy":
            return httpx2.Response(429,json=dict(error={"code":"rate_limit_exceeded"}),headers={"Retry-After":"80"})
        if self.mode=="poll_lost":
            raise httpx2.ReadTimeout("Network interrupted",request=request)
        if self.mode=="working":
            return httpx2.Response(200,json=dict(id=ident,status="in_progress"))
        if self.mode=="cancel":
            return httpx2.Response(200,json=dict(id=ident,status="cancelled",usage={"input_tokens":32,"output_tokens":0}))
        if self.mode=="mismatch":
            ident="resp_wrong"
        return httpx2.Response(200,json=response(self.proposal,id=ident))

    def launch(self):
        self.after+=25
        self.assertTrue(self.f.tick(self.f.cold(),after=self.after))

    def poll(self,delta=10):
        self.after+=delta
        return bg.tick(self.f.cold(),clock=lambda:self.f.now+self.after)

    def test_delayed_response_survives_restart_and_applies_once(self):
        self.launch()
        self.assertEqual(self.wire,[("POST","/v1/responses")])
        p,=self.payloads
        self.assertEqual((p["background"],p["store"],p["stream"]),(True,False,False))
        self.assertNotIn("completion_window",p)
        self.assertEqual(self.rows("SELECT remote,status FROM org_response_steps"),[("resp_1","poll")])
        self.mode="working"
        self.assertTrue(self.poll())
        self.mode="poll_lost"
        self.assertTrue(self.poll())
        self.mode="busy"
        self.assertTrue(self.poll())
        self.assertFalse(self.poll(79))
        self.mode="ready"
        self.assertTrue(self.poll(1))
        self.assertFalse(self.poll())
        self.launch()
        self.assertEqual(self.rows("SELECT status,calls FROM org_coding"),[("ready",1)])
        self.assertEqual(self.rows("SELECT charged,input_tokens,output_tokens FROM org_turns t "
                                   "JOIN org_response_steps r ON t.id=r.turn"),[(1,125,34)])
        self.assertEqual(self.rows("SELECT result FROM org_response_steps"),[(None,)])
        self.assertEqual(len(self.payloads),1)
        self.assertEqual(len(self.fixture.sandbox.destroyed),5)

    def test_lost_creation_is_not_sent_twice(self):
        self.mode="lost"
        self.launch()
        self.assertEqual(self.wire,[("POST","/v1/responses")])
        self.assertFalse(self.poll(180))
        self.assertIn("No confirmed response",self.rows("SELECT detail FROM org_coding")[0][0])
        self.assertEqual(self.rows("SELECT status,calls FROM org_coding"),[("failed",1)])
        self.assertEqual(self.wire,[("POST","/v1/responses")])

    def test_confirmed_quota_refusal_stops_other_workers(self):
        self.mode="quota"
        self.launch()
        self.assertFalse(self.f.owner.settings()["enabled"])
        self.assertFalse(self.poll())
        self.assertEqual(len(self.wire),1)

    def test_stop_after_post_cancels_even_on_a_different_worker(self):
        self.on_send=self.f.stop
        self.launch()
        self.mode="cancel"
        self.assertTrue(self.poll())
        self.assertEqual(self.wire,[("POST","/v1/responses"),("POST","/v1/responses/resp_1/cancel")])
        self.assertFalse(self.poll())
        self.assertEqual(self.rows("SELECT length(patch) FROM org_coding"),[(0,)])
        self.assertEqual(self.rows("SELECT input_tokens FROM org_turns t JOIN org_response_steps r ON t.id=r.turn"),[(32,)])
        self.assertFalse(self.fixture.sandbox.creations)

    def test_stop_after_completion_discards_cached_answer_before_builder(self):
        self.launch()
        self.assertTrue(self.poll())
        self.assertEqual(self.rows("SELECT result IS NOT NULL FROM org_response_steps"),[(1,)])
        self.f.stop()
        self.assertEqual(self.rows("SELECT result FROM org_response_steps"),[(None,)])
        self.assertFalse(self.fixture.sandbox.creations)

    def test_restart_after_deadline_still_cancels_known_response(self):
        self.launch()
        self.mode="cancel"
        self.assertTrue(self.poll(2000))
        self.assertEqual(self.wire[-1],("POST","/v1/responses/resp_1/cancel"))
        self.assertEqual(self.rows("SELECT status,result FROM org_response_steps"),[("interrupted",None)])

    def test_quota_refusal_on_poll_stops_spending(self):
        self.launch()
        self.mode="pollquota"
        self.assertTrue(self.poll())
        self.assertFalse(self.poll())
        self.assertFalse(self.f.owner.settings()["enabled"])

    def test_concurrent_stop_retains_terminal_usage_and_discards_payload(self):
        self.launch()
        self.on_read=self.f.stop
        self.assertTrue(self.poll())
        self.assertEqual(self.rows("SELECT status,result FROM org_response_steps"),[("interrupted",None)])
        self.assertEqual(self.rows("SELECT input_tokens FROM org_turns t JOIN org_response_steps r ON t.id=r.turn"),[(125,)])
        self.assertFalse(self.fixture.sandbox.creations)

    def test_followup_replays_only_the_first_answer_and_requests_missing_context(self):
        self.launch()
        solution=self.proposal
        self.proposal=dict(solution,changes=[],tests=[],read=[dict(path="example.py",line=1)])
        self.poll()
        self.launch()
        self.assertEqual(len(self.payloads),2)
        self.assertNotEqual(self.payloads[0]["input"],self.payloads[1]["input"])
        self.proposal=solution
        self.poll()
        self.launch()
        self.assertEqual(self.rows("SELECT status,calls FROM org_coding"),[("ready",2)])
        self.assertEqual(len(self.payloads),2)
        self.assertEqual(len(self.fixture.sandbox.destroyed),5)

    def test_different_remote_response_is_never_used(self):
        self.launch()
        self.mode="mismatch"
        self.poll()
        self.assertEqual(self.rows("SELECT status FROM org_coding"),[("failed",)])
        self.assertFalse(self.fixture.sandbox.creations)

    def test_changed_input_rejects_replay_before_sending_or_testing(self):
        self.launch()
        self.poll()
        with org_store.database(self.f.cold().swarm.db_path,write=True) as db:
            db.execute("UPDATE org_cases SET criteria='Changed while away.'")
        self.launch()
        self.assertFalse(self.fixture.sandbox.creations)
        self.assertEqual(self.rows("SELECT status,calls FROM org_coding"),[("failed",1)])
        self.assertEqual(len(self.payloads),1)

    def test_repair_after_failing_test_does_not_repeat_the_failed_attempt(self):
        original=self.proposal
        self.proposal=dict(original,changes=[dict(path="example.py",before="n+1",content="n*3"),
                    dict(path=TEST,before="",content=REGRESSION)])
        self.launch()
        self.poll()
        self.launch()
        self.assertEqual(self.rows("SELECT attempt FROM org_async_jobs"),[(2,)])
        first=len(self.fixture.sandbox.destroyed)
        self.assertGreater(first,0)
        self.assertIn("Previous proposal",self.payloads[1]["input"])
        self.proposal=original
        self.poll()
        self.launch()
        self.assertEqual(len(self.fixture.sandbox.destroyed),first+5)
        self.assertEqual(self.rows("SELECT status,calls FROM org_coding"),[("ready",2)])
        self.assertEqual(self.rows("SELECT feedback FROM org_async_jobs"),[("",)])
