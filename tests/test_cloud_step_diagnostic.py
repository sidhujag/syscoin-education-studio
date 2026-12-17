"""Held private checks keep one safe status for the owner, even after reopening."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_anthropic, cloud_provider, org_dispatch, org_runtime, org_store as store
from tests import test_cloud_anthropic as fake, test_cloud_infer as base


SECRET="private explanation which must never be saved"


class StepDiagnostic(TestCase):
    def setUp(self):
        self.worker=fake.Worker()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()
        self.j=self.worker.j
        self.j.start(fake.ROUTE)

    def detail(self,key):
        now=self.j.f.f.now+901
        store.init(self.j.f.path,now)
        with store.database(self.j.f.path) as db:
            item,=org_dispatch.held(db,now)
            self.assertEqual(item["turn_id"],key)
            self.assertEqual(org_runtime.allowance(db,now)["calls"],key)
            self.assertFalse(org_dispatch.answers(db,now))
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
            saved=" ".join(db.iterdump())
            for private in (SECRET,fake.KEY,base.PRIVATE,base.PROMPT["system"],base.PROMPT["input"]):
                self.assertNotIn(private,saved+str(item))
        self.assertLess(len(item["detail"]),300)
        return item["detail"]

    def rejection(self,issue,known=True):
        rows=self.j.send(fake.ROUTE)
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(1,"failed")])
        last=rows[-1]
        self.assertEqual((last["input_tokens"],last["output_tokens"]),(12,17) if known else (None,None))
        self.assertEqual(last["result"],issue.value+("" if known else " Token usage was not reported."))
        usage="Reported 12 input and 17 output tokens." if known else "Token usage unknown."
        self.assertEqual(self.detail(2),f"{issue.value} {fake.ROUTE.id} · {usage}")
        with store.database(self.j.f.path) as db:
            config=store.settings(db)
            self.assertEqual(config["failures"],1)
            self.assertEqual(config["issue"],last["result"])
        self.worker.http.request.assert_called_once()
        self.assertEqual(len(self.j.f.wire()),1)

    def test_rate_limit_preserves_hold_and_unknown_usage(self):
        self.worker.http.getresponse.return_value=base.http.reply(dict(error=SECRET),429)
        self.rejection(cloud_provider.PrivateIssue.RATE,known=False)

    def test_rate_limit_with_measured_tokens_keeps_usage(self):
        self.worker.http.getresponse.return_value=base.http.reply(dict(error=SECRET,usage=fake.USAGE),429)
        self.rejection(cloud_provider.PrivateIssue.RATE)

    def test_rate_limit_with_no_error_document(self):
        self.worker.http.getresponse.return_value=base.http.reply(SECRET.encode(),429)
        self.rejection(cloud_provider.PrivateIssue.RATE,known=False)

    def test_private_timeout_does_not_retain_exception_text(self):
        self.worker.http.getresponse.side_effect=TimeoutError(SECRET)
        self.rejection(cloud_provider.PrivateIssue.TIMEOUT,known=False)

    def test_late_output(self):
        with patch.object(cloud_anthropic,"monotonic",side_effect=[0,91]):
            self.rejection(cloud_provider.PrivateIssue.LATE)

    def test_declined_output(self):
        self.worker.http.getresponse.return_value=base.http.reply(fake.message(stop_reason="refusal"))
        self.rejection(cloud_provider.PrivateIssue.DECLINED)

    def test_cutoff_output(self):
        self.worker.http.getresponse.return_value=base.http.reply(fake.message(stop_reason="max_tokens"))
        self.rejection(cloud_provider.PrivateIssue.LIMIT)

    def test_final_reply_failure_identifies_the_parent_not_the_private_check(self):
        self.j.f.replies=[base.invocation(dict(base.PROMPT,route=fake.ROUTE.id)),TimeoutError(SECRET)]
        self.j.f.send()
        self.worker.http.request.assert_called_once()
        self.assertEqual(len(self.j.f.wire()),2)
        detail=self.detail(3)
        self.assertIn("Final reply · openai:"+base.MODEL,detail)
        self.assertIn("timed out",detail)
        self.assertIn("Token usage unknown",detail)
        self.assertNotIn(fake.MODEL,detail)

    def test_same_model_private_check_is_not_the_final_reply(self):
        self.j.f.replies=[base.invocation(dict(base.PROMPT,route="")),TimeoutError(SECRET)]
        self.j.f.send()
        self.worker.http.request.assert_not_called()
        self.assertIn("Private check · openai:"+base.MODEL,self.detail(2))

    def test_arbitrary_legacy_result_does_not_become_a_diagnostic(self):
        self.worker.http.getresponse.side_effect=TimeoutError(SECRET)
        self.j.send(fake.ROUTE)
        with store.database(self.j.f.path,write=True) as db:
            db.execute("UPDATE org_turns SET result=? WHERE id=2",(cloud_provider._RATE+" "+SECRET,))
            item,=org_dispatch.held(db,self.j.f.f.now)
        self.assertNotIn(SECRET,str(item))
        self.assertIn("No confirmed result.",item["detail"])
