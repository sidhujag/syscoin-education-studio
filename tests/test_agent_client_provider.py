"""Exercise the provider modules in a package containing no Studio server files."""
from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest import TestCase
from unittest.mock import MagicMock, patch


class PlainWorker(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        source = Path(__file__).resolve().parents[1]/"studio"
        modules = ("agent_account_file","agent_model_pool","agent_models","client_agents","client_anthropic",
                   "client_dialogue","client_media","client_provider","client_session_api","client_terms","model","text_rules")
        for name in modules:
            file = name + ".py"
            (root/file).write_bytes((source/file).read_bytes())
        package = "_minimal_worker"
        sys.modules[package] = ModuleType(package)
        sys.modules[package].__path__ = [str(root)]
        for name in [package,*(package+"."+m for m in modules)]:
            self.addCleanup(sys.modules.pop,name,None)
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No internet.")))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No connections.")))
        self.worker = import_module(package+".agent_models")
        self.media = import_module(package+".client_media")
        self.responses = import_module(package+".client_provider")

    def wire(self,target,body,status=200):
        send = self.enterContext(patch.object(target,"HTTPSConnection"))
        reply = MagicMock(status=status,headers={})
        reply.read.return_value = json.dumps(body).encode()
        send.return_value.getresponse.return_value.__enter__.return_value = reply
        return send

    def test_capabilities_do_not_load_the_file_search_runtime(self):
        self.assertEqual(self.worker.capabilities("local:extractive")["modalities"],["text"])
        self.assertEqual(self.worker.capabilities("openai:gpt-5")["modalities"],["text"])
        for route in self.worker.model.EMBEDDING_ROUTES:
            with self.subTest(route=route):
                details = self.worker.capabilities(route)
                self.assertEqual(details["modalities"],["embedding"])
                self.assertFalse(details["delegate"])
                with self.assertRaises(self.worker.model.StepError) as refused:
                    self.worker.complete(route,"hello",effort="low",instructions="Reply")
                self.assertTrue(refused.exception.unspent)
        self.assertNotIn("_minimal_worker.agent_semantic",sys.modules)

    def test_responses_with_thumbnail_meter_and_no_studio_state(self):
        entry = dict(type="message",content=[dict(type="output_text",text="ready")])
        send = self.wire(self.responses,dict(status="completed",output=[entry],usage=dict(
            input_tokens=31,output_tokens=5,cost_micros=7,input_tokens_details={"cached_tokens":11})))
        photo = self.media.Preview(1,0,"image/jpeg",b"synthetic")
        text,usage = self.worker.complete("openai:test","Is the release ready?",effort="low",
                         key="simulated-operator-credential",previews=(photo,),accounts=True)
        self.assertEqual((text,usage,usage.cached,usage.cost_micros),("ready",(31,5),11,7))
        send.assert_called_once_with("api.openai.com",timeout=90)
        call = send.return_value.request.call_args
        self.assertEqual(call.args,("POST","/v1/responses"))
        packet = json.loads(call.kwargs["body"])
        self.assertFalse(packet["store"])
        self.assertEqual(packet["input"][0]["content"][-1]["type"],"input_image")
        self.assertNotIn("simulated-operator-credential",str(packet))

    def test_nonstring_error_code_keeps_http_status_usage_and_cooldown(self):
        model = import_module("_minimal_worker.model")
        usage = dict(input_tokens=31, output_tokens=5, cost_micros=7,
                     input_tokens_details={"cached_tokens":11})
        cases = ((429, {}, self.responses._RATE, 17, True, False, False),
                 (429, [], self.responses._RATE, 17, True, False, False),
                 (400, {}, self.responses._INVALID, None, False, False, False),
                 (503, [], self.responses._SERVICE, None, False, True, False),
                 (429, None, self.responses._RATE, 17, True, False, False),
                 (429, 413, self.responses._RATE, 17, True, False, False),
                 (503, "rate_limit_exceeded", self.responses._RATE, 17, True, False, False),
                 (429, "insufficient_quota", self.responses._QUOTA, None, False, False, True),
                 (401, {}, self.responses._AUTH, None, False, False, True),
                 (403, "insufficient_quota", self.responses._AUTH, None, False, False, True))
        for accounts in (False, True):
            for status,code,reason,wait,retryable,uncertain,fatal in cases:
                with self.subTest(accounts=accounts,status=status,code=code):
                    send = self.wire(self.responses,dict(error=dict(code=code),usage=usage),status)
                    send.return_value.getresponse.return_value.__enter__.return_value.headers = {"Retry-After":"17"}
                    cooldown,blocked,throttle = [],[],[]
                    api = self.responses.Provider(lambda:"simulated-operator-credential",
                                                  observe=cooldown.append,block=blocked.append)
                    with self.assertRaises(model.StepError) as raised:
                        api._send({},b"{}",{"type":"string"},128,90,lambda:True,
                                  accounts=accounts,on_throttle=throttle.append)
                    error = raised.exception
                    self.assertIs(type(error),model.StepError)
                    self.assertEqual((str(error),error.usage,error.usage.cost_micros,error.usage.cached),
                                     (reason,(31,5),7,11))
                    self.assertEqual((error.wait,error.retryable,error.uncertain,error.fatal,error.unspent),
                                     (wait,retryable,uncertain,fatal,False))
                    self.assertEqual((cooldown,blocked,throttle),
                                     ([17],[reason] if fatal else [],[17] if accounts and status==429 else []))
                    send.return_value.connect.assert_called_once()
                    send.return_value.request.assert_called_once()
                    self.assertEqual(send.return_value.request.call_args.args,("POST","/v1/responses"))
                    send.return_value.close.assert_called_once()

    def test_only_explicit_overload_can_confirm_unspent_pool_refusal(self):
        pool = import_module("_minimal_worker.agent_model_pool")
        model = import_module("_minimal_worker.model")
        for code in ("server_is_overloaded",{},[]):
            with self.subTest(code=code):
                send = self.wire(self.responses,dict(error=dict(code=code,type="service_unavailable_error",
                                 message="Unavailable",param=None)),503)
                send.return_value.getresponse.return_value.__enter__.return_value.headers = {"Retry-After":"1"}
                cooldown = []
                api = self.responses.Provider(lambda:"simulated-operator-credential",observe=cooldown.append)
                with self.assertRaises(model.StepError) as raised:
                    api._send({},b"{}",{"type":"string"},128,90,lambda:True,accounts=True)
                explicit = code=="server_is_overloaded"
                error = raised.exception
                self.assertIs(type(error),pool.Refused if explicit else model.StepError)
                self.assertEqual((error.usage,error.unspent,error.retryable,error.uncertain),
                                 (None,explicit,explicit,not explicit))
                self.assertEqual(cooldown,[1])
                send.return_value.request.assert_called_once()
                send.return_value.close.assert_called_once()

    def test_anthropic_counts_cache_usage_without_a_hosted_adapter(self):
        adapter = import_module("_minimal_worker.client_anthropic")
        model = next(iter(adapter._MODELS))
        send = self.wire(self.worker,dict(type="message",role="assistant",model=model,
                 stop_reason="end_turn",content=[dict(type="text",text="checked")],
                 usage=dict(input_tokens=14,output_tokens=5,cache_read_input_tokens=7,
                            cache_creation_input_tokens=2)))
        answer = self.worker.complete("anthropic:"+model,"Check this sentence.",effort="low",
                                     key="simulated-operator-credential",accounts=True)
        self.assertEqual(answer,("checked",(23,5)))
        self.assertEqual(send.return_value.request.call_args.args,("POST","/v1/messages"))
        send.assert_called_once_with("api.anthropic.com",timeout=90)

    def test_managed_transport_and_parent_reads_are_storage_independent(self):
        sessions = import_module("_minimal_worker.client_agents")
        reads = import_module("_minimal_worker.client_session_api")
        self.assertNotIn("search_studio",str(reads.schema()))
        self.assertTrue(all(op["method"]=="GET" for op in reads.operations()))
        initial = sessions.Observation("running","session_1")
        api = MagicMock()
        final = sessions.cancel(api,dict(nonce="first"),initial)
        self.assertEqual((initial.state,final.state),("running","stopping"))
        api.events.create.assert_called_once_with("session_1",
            events=[{"type":"agent.session.input.cancel"}],idempotency_key="stop-first")


class SharedCode(TestCase):
    def test_historical_receipt_parser_is_shared_without_hosted_executor(self):
        from studio import client_provider, cloud_provider, cloud_usage
        self.assertIs(cloud_provider._delay,client_provider._delay)
        self.assertIs(cloud_usage.Usage,client_provider.Usage)
        self.assertFalse(hasattr(cloud_provider,"Provider"))
