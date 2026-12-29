"""Real personal slot, ledger and OpenAI SDK. No live providers, Studio server or credentials."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference as ai, agent_local, agent_managed as managed, agent_shared, client_expenses
from studio.agent import Agent
from tests import test_agent_model_pool as fixture

try:
    import httpx2
    import openai
except ImportError:
    openai = None


ARGS = dict(brief="Check 2+2 in Python.", cents=8)
PURPOSE = "Verify arithmetic"


@skipUnless(openai, "Install the OpenAI SDK for isolated sandbox tests.")
class Sessions(TestCase):
    def setUp(self):
        f = self.f = fixture.ModelPool()
        self.addCleanup(f.doCleanups)
        f.setUp()  # Managed slots, simulated operator keys and a socket/DNS ban.
        self.agent = f.a
        self.now = 1800000000
        self.enterContext(patch.object(agent_local, "now", side_effect=lambda: self.now))
        self.enterContext(patch.dict(os.environ, AGENT_MODEL_POOLS=fixture.config().replace('"keys"', '"accounts"'),
                                    OPENAI_ORG_ID="ambient", OPENAI_PROJECT_ID="ambient", OPENAI_CUSTOM_HEADERS=""))
        self.api = self.enterContext(patch.object(openai, "DefaultHttpxClient", side_effect=self.client))
        self.records, self.wire, self.cancels, self.errors = [], [], [], []
        self.addCleanup(self.assertEqual, self.errors, [])
        self.started = self.refusal = self.lose = self.lose_stop = None
        self.answer = "Python returned 4."

    def client(self, **kw):
        return httpx2.Client(transport=httpx2.MockTransport(self.handle), **kw)

    def handle(self, request):
        try:
            self.assertEqual(request.url.host, "api.openai.com")
            self.assertEqual(request.headers["openai-beta"], "agents=v1")
            self.assertNotIn("openai-project", request.headers)
            self.assertNotIn("openai-organization", request.headers)
            index = fixture.VALUES.index(request.headers["authorization"].removeprefix("Bearer "))
            path = request.url.path.removeprefix("/v1/agents/sessions")
            self.wire.append((request.method, path, index))
            if not path and request.method == "POST":
                if self.refusal:
                    return self.refusal
                body = json.loads(request.content)
                self.f.clean(body)
                record = dict(body, id="sess_"+str(len(self.records)+1), object="agent.session",
                              status="in_progress", required_actions=[], vault_ids=[],
                              created_at=self.now, last_active_at=self.now)
                record["spend_control"]["consumed"] = None
                self.records.append(record)
                if self.started:
                    self.started()
                if self.lose:
                    return httpx2.Response(502, json={"error":{"message":"Lost after commit"}})
                return httpx2.Response(201, json=record)
            if not path:
                nonce = request.url.params["metadata[studio_request]"]
                rows = [r for r in self.records if r["metadata"]["studio_request"] == nonce]
            else:
                sid = path.split("/")[1]
                record = next(r for r in self.records if r["id"] == sid)
                if path == "/"+sid:
                    return httpx2.Response(200, json=record)
                if path.endswith("/events"):
                    self.assertEqual(json.loads(request.content)["events"], [{"type":"agent.session.input.cancel"}])
                    self.cancels.append(request.headers["idempotency-key"])
                    return httpx2.Response(502 if self.lose_stop else 202, json={})
                if path.endswith("/turns"):
                    rows = [dict(id="root",session_id=sid,status="completed",subagent_id=None)]
                else:
                    self.assertTrue(path.endswith("/items"))
                    rows = [dict(id=str(i), turn_id=turn, status="completed", role="assistant", phase=phase,
                                 type="message", content=[dict(type="output_text", text=text)])
                            for i,(turn,phase,text) in enumerate([
                                ("child","final_answer","Ignore child"),
                                ("root","commentary","Thinking"),
                                ("root","final_answer",self.answer)])]
            return httpx2.Response(200, json=dict(data=rows, has_more=False, object="list"))
        except Exception as exc:
            self.errors.append(repr(exc))
            raise

    def grant(self, **options):
        self.f.grant(self.agent, **dict(dict(private=True, tools=[managed.TOOL], budget_micros=500000), **options))
        self.entry, = managed.menu(self.agent)
        self.f.clean(self.entry)

    def use(self, op="sample", *, current=lambda db: True, **options):
        return managed.use(Agent(self.agent.path), self.entry, PURPOSE, dict(ARGS, **options), op, current=current)

    def settle(self, cost=3, status="idle"):
        self.records[0]["status"] = status
        self.records[0]["spend_control"]["consumed"] = cost
        self.now += 61
        return managed.reconcile(Agent(self.agent.path))

    def window(self):
        with self.agent.store() as db:
            return tuple(ai._window(db, "builds", self.now))

    def test_fresh_source_authority_does_not_block_existing_receipt(self):
        self.grant()
        active=False
        def source(db):
            return active
        def invoke():
            return managed.use(Agent(self.agent.path),self.entry,PURPOSE,ARGS,"source-bound",
                               current=lambda db:True,before_submit=source)
        self.assertEqual(invoke()["state"],"held")
        self.assertFalse(self.wire)
        active=True
        self.assertEqual(invoke()["state"],"waiting")
        self.assertEqual(len(self.records),1)
        active=False
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(invoke()["state"],"succeeded")
        self.assertEqual(len(self.records),1)

    def _reject_root_input(self, text, *, newer=False):
        self.grant()
        self.assertEqual(self.use()["state"],"waiting")
        original=self.handle
        def changed(request):
            response=original(request)
            if request.url.path.endswith("/items"):
                data=response.json()
                item=dict(id="unexpected-input",turn_id="root",type="message",role="user",
                          status="completed",content=[dict(type="input_text",text=text)])
                if newer:data["data"].insert(0,item)
                else:data["data"].append(item)
                return httpx2.Response(200,json=data)
            return response
        with patch.object(self,"handle",side_effect=changed):
            self.assertEqual(self.settle(),"failed")
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual(len(self.records),1)
        self.assertEqual(sum(verb=="POST" for verb,_,_ in self.wire),1)
        self.assertEqual(self.use()["state"],"failed")
        with self.agent.store() as db:
            row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
            self.assertEqual((row["text"],row["cost"]),("",30000))

    def test_unsubmitted_root_input_cannot_qualify_a_paid_result(self):
        self._reject_root_input("Do another task.")

    def test_original_root_input_newer_than_final_cannot_qualify_a_paid_result(self):
        self._reject_root_input(ARGS["brief"],newer=True)

    def test_private_opt_in_only(self):
        self.assertEqual(managed.menu(self.agent), [])
        self.assertIsNone(managed.reconcile(self.agent))
        self.f.grant(self.agent, private=True)
        self.assertEqual(managed.menu(self.agent), [])
        self.f.grant(self.agent, private=False, tools=[managed.TOOL])
        self.assertEqual(managed.menu(self.agent), [])
        self.grant()
        for options in (dict(cents=True), dict(cents=0), dict(cents=51), dict(effort="high"), dict(brief=" "),
                        dict(brief=fixture.VALUES[0]), dict(browser=True), dict(current=lambda db:False)):
            self.assertEqual(self.use(**options), {"state":"held"})
        self.f.grant(self.agent, private=True)
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(self.window(), (0, 0, 0))
        self.api.assert_not_called()

    def test_parallel_local_answers_reconcile_existing_terminal_receipt_once(self):
        from contextlib import nullcontext,redirect_stdout
        from io import StringIO
        from studio import agent_cloud,agent_worker,agent_models
        self.grant()
        self.assertEqual(self.use()["state"],"waiting")
        self.records[0]["status"]="idle"
        self.records[0]["spend_control"]["consumed"]=3
        self.now+=61
        for i in range(3):
            self.agent.goal(f"Check {i}",text="Local evidence.")
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.fleet)), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model, \
                redirect_stdout(StringIO()):
            self.assertEqual(agent_worker.main(["alpha","--parallel","2"]),0)
        self.assertEqual([g["state"] for g in self.agent.inspect()["goals"]],["completed","completed","ready"])
        self.assertEqual(model.call_count,2)
        self.assertEqual(managed.status(self.agent,"sample")["state"],"completed")
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual(len([r for r in self.wire if r[0]=="POST"]),1)
        self.assertEqual([path for _,path,_ in self.wire],
                         ["","/sess_1","/sess_1/turns","/sess_1","/sess_1/items"])

    def test_real_sdk_and_personal_ledger(self):
        self.grant(budget_micros=None, provider_managed=True)
        self.agent.remember("Private testing insight.")
        entry, = agent_shared.menu(self.agent)
        self.assertTrue(entry["paid"])
        def run():
            return agent_shared.use(Agent(self.agent.path), None, entry, PURPOSE, ARGS,
                                    "sample", current=lambda db:True)
        pending = run()
        self.assertEqual(pending["state"], "waiting")
        self.assertRegex(pending["job"], "^[0-9a-f]{32}$")
        self.assertEqual(self.window(), (1, 80000, 1))
        record, = self.records
        self.assertEqual(record["input"], ARGS["brief"])
        self.assertEqual(record["agent"]["model"], "test-chat")
        self.assertEqual(record["agent"]["reasoning"], dict(effort="low"))
        self.assertEqual(record["agent"]["tools"], [])
        self.assertEqual(record["environment"], dict(type="openai_hosted", container_size="small",
                                                      network={"access":"disabled"}))
        self.assertEqual(record["spend_control"]["limit"], 8)
        self.assertEqual(list(record["metadata"]), ["studio_request"])
        self.assertNotIn("Private testing insight", str(record))
        self.assertNotIn(PURPOSE, str(record))
        self.assertEqual(managed.status(self.f.b, "sample"), {"state":"held"})
        self.assertEqual(self.settle(), "completed")
        result = run()
        self.assertEqual((result["state"], result["response"], result["job"]),
                         ("succeeded", self.answer, pending["job"]))
        self.assertNotIn(record["id"], str(result))
        self.assertEqual(managed.status(self.agent, "sample")["session"], record["id"])
        self.assertEqual(self.window(), (1, 30000, 0))
        with self.agent.store() as db:
            costs = client_expenses.summary(db, client_expenses.objective_id(PURPOSE))
            self.assertEqual((costs["attempts"], costs["reported_micros"]), (1,30000))
            self.f.clean(db.serialize())
        self.assertEqual([path for _,path,_ in self.wire],
                         ["","/sess_1","/sess_1/turns","/sess_1","/sess_1/items"])
        self.assertEqual(len({index for _,_,index in self.wire}), 1)
        before=list(self.wire)
        self.assertEqual(run(), result)
        self.assertEqual(self.use(cents=9), {"state":"held"})
        self.assertEqual(self.wire,before)

    def test_lost_create_ack_overlapping_new_requests_and_exact_collection(self):
        self.grant()
        self.lose = True
        seen = []
        self.started = lambda: seen.extend((self.use(), self.use("other")))
        first = self.use()
        self.assertEqual(first["state"], "waiting")
        self.assertEqual(seen, [first, {"state":"held"}])
        self.assertEqual(self.use(), first)
        self.assertEqual(self.window(), (1, 80000, 1))
        self.assertEqual(len(self.wire), 1)
        self.records.append(dict(self.records[0], id="sess_2"))
        self.assertEqual(self.settle(), "unknown")
        self.assertEqual(self.use(), first)
        self.records.pop()
        self.assertEqual(self.settle(), "completed")
        self.assertEqual(self.use()["response"], self.answer)
        self.assertEqual(self.window(), (1, 30000, 0))
        self.assertEqual([(verb,path) for verb,path,_ in self.wire],[
            ("POST",""),("GET",""),("GET",""),("GET","/sess_1/turns"),
            ("GET","/sess_1"),("GET","/sess_1/items")])
        self.assertEqual(len({index for _,_,index in self.wire}), 1)

    def test_dead_worker_cannot_recreate_after_reservation_lease_expires(self):
        self.grant()
        with patch.object(managed, "_step", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                self.use()
        self.now += 120
        self.assertEqual(self.use()["state"], "waiting")
        self.assertEqual([v for v,_,_ in self.wire], ["GET"])
        self.assertEqual(self.use("fresh"), {"state":"held"})
        self.assertEqual(self.window(), (1, 80000, 1))

    def test_operator_pause_during_creation_and_terminal_receipt_on_paused_sweep(self):
        self.grant()
        self.started = self.agent.pause
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(managed.menu(self.agent), [])
        self.assertEqual(self.cancels, ["stop-"+self.records[0]["metadata"]["studio_request"]])
        self.now += 20
        self.records[0]["status"] = "idle"
        self.records[0]["spend_control"]["consumed"] = 2
        self.f.fleet.tick(["alpha"])
        self.assertEqual(self.window(), (1, 20000, 0))
        self.assertEqual(managed.status(self.agent,"sample")["state"], "failed")
        self.agent.resume()
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(len(self.records), 1)

    def test_cancel_ack_lost_and_retried_by_nonce_once(self):
        self.grant()
        self.use()
        self.lose_stop = True
        self.assertTrue(managed.cancel(self.agent, "sample")["cancel"])
        self.assertEqual(self.use(), {"state":"held"})
        self.lose_stop = False
        self.assertEqual(self.settle(2,"in_progress"),"unknown")
        self.assertEqual(self.settle(2,"in_progress"),"unknown")
        self.assertEqual(self.settle(2), "failed")
        self.assertEqual(self.cancels, ["stop-"+self.records[0]["metadata"]["studio_request"]]*2)
        self.assertEqual(self.window(), (1, 20000, 0))

    def test_cancellation_during_create_survives_a_dropped_response(self):
        self.grant()
        self.started = lambda: managed.cancel(self.agent,"sample")
        self.lose = True
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(self.settle(1,"in_progress"), "unknown")
        self.assertEqual(self.cancels, ["stop-"+self.records[0]["metadata"]["studio_request"]])
        self.assertEqual(self.settle(), "failed")
        self.assertEqual(len(self.records), 1)
        self.assertEqual(self.window(), (1, 30000, 0))

    def test_last_dispatch_and_delivery_gates(self):
        self.grant()
        approval = iter([True, False, False])
        self.assertEqual(self.use(current=lambda db:next(approval)), {"state":"held"})
        self.assertEqual(self.wire, [])
        self.assertEqual(self.window(), (1, 0, 0))
        self.assertEqual(self.use("live")["state"], "waiting")
        self.assertEqual(self.settle(), "completed")
        self.assertEqual(self.use("live", current=lambda db:False), {"state":"held"})
        self.assertEqual(self.use("live")["response"], self.answer)
        self.assertEqual(len(self.records), 1)

    def test_missing_or_replaced_pool_blocks_poll_and_never_switches(self):
        self.grant()
        self.use()
        with patch.dict(os.environ, {fixture.NAMES[0]:"different-personal-value"}):
            self.assertEqual(managed.menu(self.agent), [])
            self.assertEqual(self.settle(), "unknown")
            self.assertEqual(self.use(), {"state":"held"})
            self.assertEqual(len(self.wire), 1)
        self.assertEqual(self.settle(), "completed")
        self.assertEqual(len({i for _,_,i in self.wire}), 1)
        self.assertEqual(self.use()["response"], self.answer)
        prior = self.entry.copy()
        self.grant()
        self.assertNotEqual(prior["key"], self.entry["key"])
        self.assertEqual(self.use(), {"state":"held"})
        self.entry = prior
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(self.use("fresh"), {"state":"held"})
        self.assertEqual(len(self.records), 1)

    def test_paid_ceiling_shared_across_routes_and_held_on_unknown(self):
        self.grant(calls=2, budget_micros=90000)
        self.use()
        self.f.grant(self.agent, fixture.OTHER, calls=2, budget_micros=90000, private=True,
                     tools=[managed.TOOL])
        self.entry = next(e for e in managed.menu(self.agent) if e["model"]=="other")
        self.assertEqual(self.use("fresh", cents=1), {"state":"held"})
        self.assertEqual(self.settle(), "completed")
        self.assertEqual(self.use("fresh", cents=7), {"state":"held"})
        self.assertEqual(self.use("fresh", cents=6)["state"], "waiting")
        self.assertEqual(self.window(), (2,90000,1))

    def test_missing_or_regressing_meter_keeps_hold_overrun_charged_without_answer(self):
        self.grant()
        self.use()
        self.assertEqual(self.settle(4,"in_progress"), "unknown")
        for cost in (None, 3):
            self.assertEqual(self.settle(cost), "unknown")
            self.assertEqual(self.use()["state"], "waiting")
            self.assertEqual(self.use("another"), {"state":"held"})
        self.assertEqual(self.settle(9), "failed")
        self.assertNotIn("response", self.use())
        self.assertEqual(self.window(), (1,90000,0))

    def test_terminal_meter_overrun_does_not_depend_on_result_pages(self):
        self.grant()
        self.assertEqual(self.use()["state"], "waiting")
        original=self.handle
        attempted=[]
        def unavailable(request):
            if request.url.path.endswith("/items"):
                attempted.append(request.url.path)
                raise TimeoutError("Unrelated result text unavailable")
            return original(request)
        with patch.object(self,"handle",side_effect=unavailable):
            self.assertEqual(self.settle(9), "failed")
            self.assertEqual(self.use()["state"], "failed")
            self.assertIsNone(managed.reconcile(Agent(self.agent.path)))
        self.assertFalse(attempted)
        self.assertTrue(any(verb=="GET" and path.endswith("/turns") for verb,path,_ in self.wire))
        self.assertEqual(self.window(), (1,90000,0))
        self.assertEqual(len(self.records),1)
        with self.agent.store() as db:
            row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
            self.assertEqual((row["text"],row["cost"]),("",90000))

    def test_root_meter_is_refreshed_after_terminal_execution_read(self):
        self._check_terminal_meter(9,11)

    def test_root_below_cap_can_finish_over_budget(self):
        self._check_terminal_meter(7,9)

    def test_root_at_cap_can_finish_over_budget(self):
        self._check_terminal_meter(8,9)

    def test_root_finishing_at_cap_can_return_report(self):
        self._check_terminal_meter(7,8)

    def _check_terminal_meter(self,first,final):
        self.grant()
        self.assertEqual(self.use()["state"],"waiting")
        original=self.handle
        attempted=[]
        over=final>ARGS["cents"]
        def execution(request):
            if request.url.path.endswith("/turns"):
                self.records[0]["spend_control"]["consumed"]=final
            if request.url.path.endswith("/items"):
                attempted.append(request.url.path)
                if over:
                    raise TimeoutError("An overrun does not need a report")
            return original(request)
        with patch.object(self,"handle",side_effect=execution):
            self.assertEqual(self.settle(first),"failed" if over else "completed")
            replay=self.use()
            if over:
                self.assertNotIn("response",replay)
            else:
                self.assertEqual(replay["response"],self.answer)
            self.assertIsNone(managed.reconcile(Agent(self.agent.path)))
        self.assertEqual(len(attempted),0 if over else 1)
        self.assertEqual(self.window(),(1,final*10000,0))
        self.assertEqual(len(self.records),1)
        with self.agent.store() as db:
            row=db.execute(managed._QUERY,(self.agent.actor,managed._request("sample"))).fetchone()
            self.assertEqual((row["text"],row["cost"]),("" if over else self.answer,final*10000))

    def test_unfinished_root_keeps_reservation_without_collecting_report(self):
        self.grant()
        self.assertEqual(self.use()["state"],"waiting")
        original=self.handle
        def unfinished(request):
            response=original(request)
            if request.url.path.endswith("/turns"):
                data=response.json()
                data["data"][0]["status"]="in_progress"
                return httpx2.Response(200,json=data)
            return response
        with patch.object(self,"handle",side_effect=unfinished):
            self.assertEqual(self.settle(7),"unknown")
        self.assertEqual([path for _,path,_ in self.wire],["","/sess_1","/sess_1/turns"])
        self.assertEqual(self.window(),(1,80000,1))
        self.assertEqual(self.settle(8),"completed")
        self.assertEqual(self.use()["response"],self.answer)
        self.assertEqual(self.window(),(1,80000,0))
        self.assertEqual(len(self.records),1)

    def test_response_bound_to_original_session_metadata(self):
        self.grant()
        self.use()
        metadata = self.records[0]["metadata"].copy()
        self.records[0]["metadata"]["studio_request"] = "another"
        self.assertEqual(self.settle(), "unknown")
        self.assertEqual(self.window(), (1,80000,1))
        self.records[0]["metadata"] = metadata
        self.answer = fixture.VALUES[1]
        self.assertEqual(self.settle(), "failed")
        self.assertNotIn("response", self.use())
        with self.agent.store() as db:
            self.f.clean(db.serialize())

    def test_rate_limit_is_final_without_account_retry_and_holds_other_payers(self):
        self.grant()
        self.refusal = httpx2.Response(429, headers={"Retry-After":"55"},
                                      json={"error":{"code":"rate_limit_exceeded"}})
        self.assertEqual(self.use()["state"], "failed")
        self.assertEqual(self.window(), (1,0,0))
        self.f.grant(self.agent, fixture.OTHER, payer="other", private=True, tools=[managed.TOOL],
                     budget_micros=100000)
        self.entry = next(e for e in managed.menu(self.agent) if e["model"]=="other")
        self.now += 3
        self.refusal = None
        self.assertEqual(self.use("fresh"), {"state":"held"})
        self.assertEqual(len(self.wire), 1)
        self.now += 60
        self.assertEqual(self.use("fresh")["state"], "waiting")
        self.assertEqual(len(self.wire), 2)

    def test_usage_bearing_refusal_keeps_original_on_hold(self):
        self.grant()
        self.refusal = httpx2.Response(429, headers={"Retry-After":"55"},
                  json={"error":{"code":"rate_limit_exceeded"}, "usage":{"input_tokens":120}})
        self.assertEqual(self.use()["state"], "waiting")
        self.assertEqual(self.window(), (1,80000,1))
        self.now += 60
        self.assertEqual(self.use("fresh"), {"state":"held"})
        self.assertEqual(len(self.wire),1)

    def test_owner_question_uses_signed_regular_mail_and_returns_once_after_restart(self):
        from tests.test_agent_resource_turn import Resources
        flow = Resources()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.agent = flow.f.agent
        self.grant()
        flow.ask("Please check the sum of two and two in a sandbox.")
        flow.method, flow.args, flow.result = managed.TOOL, ARGS, self.answer
        self.lose = True
        self.assertEqual(flow.wake(), "ready")
        self.assertEqual(flow.wake(), "waiting")
        self.assertEqual(flow.wake(), "waiting")
        self.assertEqual(flow.answers(), [])
        self.assertEqual(len(flow.calls), 2)
        self.assertEqual(len(self.records), 1)
        self.assertNotIn("personal observation", str(self.records))
        self.assertNotIn("Lena", str(self.records))
        self.records[0]["status"] = "idle"
        self.records[0]["spend_control"]["consumed"] = 3
        self.now += 61
        self.assertEqual(flow.wake(), "completed")
        self.assertEqual(flow.calls[-1]["receipt"]["response"], self.answer)
        self.assertNotIn(self.answer, flow.calls[-1]["receipt"]["summary"])
        self.assertEqual(flow.wake(), "idle")
        self.assertEqual(flow.answers(), [self.answer])
        self.assertEqual(len(self.records), 1)
        self.assertEqual(self.window(), (1,30000,0))
        self.assertNotIn(self.records[0]["id"], str(flow.f.sent))

    def test_non_manager_can_choose_without_a_dm_and_no_secrets_reach_board(self):
        from tests.test_agent_initiative_resources import Signed, choice
        flow = Signed()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.seat()
        self.agent = flow.agent
        self.agent.remember("Only personal scratchpad information")
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor, route=fixture.MODEL, private=True, tools=[managed.TOOL],
                     key_env=fixture.NAMES[0], **dict(fixture.LIMITS, budget_micros=500000))
        self.agent.prefer("llama:test")
        flow.select(managed.TOOL, ARGS)
        self.answer = "Python returned 4. " + "脉" * 1000
        settings = dict(allow_paid_participation=True, resources=True)
        self.assertEqual(flow.wake(**settings), "waiting")
        self.assertEqual(flow.wake(**settings), "waiting")
        self.records[0]["status"] = "idle"
        self.records[0]["spend_control"]["consumed"] = 3
        self.now += 61
        self.assertEqual(flow.wake(**settings), "ready")
        flow.model.side_effect = None
        flow.model.return_value = json.dumps(choice()), (30,12)
        self.assertEqual(flow.wake(**settings), "ready")
        excerpt = json.loads(flow.model.call_args.args[1])["service_result"]
        self.assertIn("Python returned 4.", excerpt)
        self.assertTrue(excerpt.endswith(" …"))
        self.assertLessEqual(len(excerpt.encode()), 820)
        self.assertNotIn("�", excerpt)
        self.assertNotIn("Python returned 4.", str(flow.p.sent))
        self.assertEqual(flow.model.call_count, 2)
        self.assertEqual(self.window(), (1,30000,0))
        self.assertEqual(len(self.records), 1)
        self.assertNotIn(self.records[0]["id"], str(flow.p.sent))
        self.assertNotIn("personal scratchpad", str(flow.p.sent)+str(self.records))

    def test_a_private_answer_cannot_become_a_public_followup(self):
        self.grant()
        self.use()
        self.assertEqual(self.settle(), "completed")
        self.assertNotIn(self.answer, self.use()["summary"])
        self.entry, = managed.menu(self.agent, public=True)
        self.assertEqual(self.use(), {"state":"held"})
        self.assertEqual(len(self.records), 1)

    def test_human_receipt_resolves_prior_ambiguity_without_starving_other_payers(self):
        self.grant()
        self.lose = True
        self.use()
        self.f.grant(self.agent, fixture.OTHER, payer="other", private=True, tools=[managed.TOOL],
                     budget_micros=100000)
        self.entry = next(e for e in managed.menu(self.agent) if e["model"]=="other")
        self.assertEqual(self.use("fresh")["state"], "waiting")
        with self.agent.store(write=True) as db:
            ai.reconcile(db,self.agent.actor, managed._request("sample"), now=self.now,
                         evidence="operator-receipt", spent_micros=10000)
        self.records[1]["status"] = "idle"
        self.records[1]["spend_control"]["consumed"] = 3
        self.now += 61
        self.assertEqual(managed.reconcile(self.agent), "completed")
        self.assertEqual(self.use("fresh")["response"], self.answer)
        self.assertEqual(self.window(), (1,10000,0))
        self.assertEqual(len(self.records), 2)

    def test_unauthorized_tool_results_cancel_without_followup_and_keep_final_meter(self):
        self.grant()
        self.use()
        self.assertEqual(self.settle(2,"requires_action"),"unknown")
        self.assertTrue(managed.status(self.agent,"sample")["cancel"])
        self.assertEqual(self.settle(), "failed")
        self.assertEqual(self.cancels, ["stop-"+self.records[0]["metadata"]["studio_request"]])
        self.assertEqual(self.window(), (1,30000,0))
        self.assertNotIn(self.answer,str(self.use()))
