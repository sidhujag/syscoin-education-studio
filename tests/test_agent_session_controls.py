"""Real SDK on an in-memory wire, managed personal slots and no provider, DNS or sockets."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cli, agent_cloud, agent_managed as managed
from studio import agent_session_controls as control, agent_shared
from studio.agent import Agent
from tests import test_agent_managed as base, test_agent_model_pool as pool


UPDATE = "Also check the subtraction in Python."


class _Wire:
    client = base.Sessions.client
    use = base.Sessions.use
    grant = base.Sessions.grant
    settle = base.Sessions.settle
    window = base.Sessions.window

    def setUp(self):
        base.Sessions.setUp(self)
        self.grant()
        self.posts, self.delivered = [], {}
        self.ack = 202
        self.cooling_on_read = False
        self.during = None
        self.discard = self.preceding = False

    def handle(self, request):
        path = request.url.path.removeprefix("/v1/agents/sessions")
        if path.endswith("/events"):
            event, = json.loads(request.content)["events"]
            if event["type"]=="agent.session.input.message":
                try:
                    key = request.headers["idempotency-key"]
                    index = pool.VALUES.index(request.headers["authorization"].removeprefix("Bearer "))
                    self.wire.append((request.method,path,index))
                    self.assertEqual(request.method,"POST")
                    self.assertEqual(path, "/"+self.records[0]["id"]+"/events")
                    self.assertNotIn("openai-project",request.headers)
                    self.assertNotIn("openai-organization",request.headers)
                    self.assertEqual(request.headers["openai-beta"],"agents=v1")
                    self.assertEqual(set(event), {"type","input"})
                    message, = event["input"]
                    self.assertEqual(message["role"], "user")
                    block, = message["content"]
                    self.assertEqual(block["type"],"input_text")
                    self.posts.append((key,block["text"]))
                    if not self.discard:
                        self.assertEqual(self.delivered.setdefault(key,block["text"]),block["text"])
                    if self.during:
                        self.during()
                    delay = {"Retry-After":"120"} if self.ack==429 else {}
                    return base.httpx2.Response(self.ack,json={"error":{"message":"synthetic"}},headers=delay)
                except Exception as exc:
                    self.errors.append(repr(exc))
                    raise
        response = base.Sessions.handle(self,request)
        if self.cooling_on_read and request.method=="GET" and path.endswith("/sess_1"):
            response.headers.update({"x-ratelimit-remaining-requests":"0","retry-after":"120"})
        if path.endswith("/items"):
            data = response.json()
            for i, text in enumerate([*reversed(self.delivered.values()),base.ARGS["brief"]]):
                item = dict(type="message", id="owner"+str(i), turn_id="root", role="user",
                            status="completed", content=[dict(type="input_text",text=text)])
                if self.preceding:
                    data["data"].insert(0,item)
                else:
                    data["data"].append(item)
            return base.httpx2.Response(200,json=data)
        return response

    def steer(self, job="sample", text=UPDATE, key="adjust"):
        return control.steer(Agent(self.agent.path),job,text,request_id=key)

    def receipt(self, job="sample"):
        return control.status(Agent(self.agent.path),job)

    def sweep(self):
        return managed.reconcile(Agent(self.agent.path))


@skipUnless(base.openai, "Requires the OpenAI SDK with managed sessions.")
class Worker(_Wire,TestCase):
    def test_status_steer_retry_final_answer_and_one_charge(self):
        job = self.use()["job"]
        self.assertEqual(control.status(self.agent)["sessions"][0]["job"],job)
        self.assertEqual(self.receipt()["state"],"waiting")
        queued = self.steer(job)
        self.assertEqual(queued["state"],"queued")
        self.assertEqual(self.steer(),queued)
        self.assertEqual(self.steer(text="A change"),dict(state="held"))
        self.assertEqual(len(self.wire),1)
        self.assertEqual(self.sweep(),"unknown")
        self.assertEqual(self.steer()["state"],"accepted")
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.steer()["state"],"confirmed")
        self.assertEqual(self.receipt(job)["updates"],[dict(state="confirmed",update=queued["update"])])
        self.assertEqual(self.steer(key="more"),dict(state="held"))
        self.assertEqual(self.use()["response"],self.answer)
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual(len({idx for verb,path,idx in self.wire}),1)
        self.assertEqual(len(self.records),1)
        self.assertEqual(len(self.posts),1)
        self.assertTrue(self.posts[0][1].endswith(UPDATE))
        for private in (self.records[0]["id"],self.records[0]["metadata"]["studio_request"],
                        base.ARGS["brief"],UPDATE,self.answer):
            self.assertNotIn(private,str(self.receipt()))
        self.f.clean(self.receipt())
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT body FROM agent_session_updates").fetchone()[0],"")

    def test_lost_acknowledgement_reuses_key_and_identical_body(self):
        job = self.use()["job"]
        self.steer(job)
        self.ack = 502
        self.sweep()
        self.assertEqual(self.steer()["state"],"sending")
        self.ack = 202
        self.assertEqual(self.settle(1,"in_progress"),"unknown")
        self.assertEqual(self.posts,[self.posts[0]]*2)
        self.assertEqual(len(self.delivered),1)
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual(self.steer()["state"],"confirmed")

    def test_lost_acknowledgement_then_idle_confirms_without_repost(self):
        self.steer(self.use()["job"])
        self.ack = 502
        self.sweep()
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.steer()["state"],"confirmed")

    def test_no_ack_or_evidence_does_not_return_an_obsolete_answer(self):
        self.steer(self.use()["job"])
        self.discard, self.ack = True,502
        self.sweep()
        self.assertEqual(self.settle(),"failed")
        self.assertEqual(self.steer()["state"],"unconfirmed")
        self.assertNotIn(self.answer,str(self.use()))
        self.assertEqual(self.window(),(1,30000,0))

    def test_final_before_update_is_not_a_response_to_it(self):
        self.steer(self.use()["job"])
        self.sweep()
        self.preceding = True
        self.assertEqual(self.settle(),"failed")
        self.assertEqual(self.steer()["state"],"confirmed")
        self.assertNotIn(self.answer,str(self.use()))

    def test_original_input_between_approved_directions_cannot_qualify_result(self):
        job = self.use()["job"]
        self.assertEqual(self.steer(job)["state"],"queued")
        self.assertEqual(self.sweep(),"unknown")
        self.assertEqual(self.steer(job,key="two",text="Then multiply.")["state"],"queued")
        self.assertEqual(self.settle(2,"in_progress"),"unknown")
        original=self.handle
        def reordered(request):
            response=original(request)
            if request.url.path.endswith("/items"):
                data=response.json()
                items=data["data"]
                # The actual initial input was submitted before both approved
                # corrections, never between them in newest-first history.
                initial=next(i for i in items if i["id"]=="owner2")
                items.remove(initial)
                items.insert(next(i for i,item in enumerate(items) if item["id"]=="owner1"),initial)
                return base.httpx2.Response(200,json=data)
            return response
        with patch.object(self,"handle",side_effect=reordered):
            self.assertEqual(self.settle(),"failed")
        self.assertEqual(self.use()["state"],"failed")
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual((len(self.records),len(self.posts)),(1,2))
        self.assertNotIn(self.answer,str(self.use()))

    def test_byte_identical_original_and_approved_direction_remain_distinct(self):
        reference=control.digest([self.agent.identity,"adjust"])
        brief=control._message(dict(reference=reference,body=UPDATE))
        job=self.use(brief=brief)["job"]
        self.assertEqual(self.steer(job)["state"],"queued")
        self.assertEqual(self.sweep(),"unknown")
        self.assertEqual(self.posts[0][1],self.records[0]["input"])
        original=self.handle
        def actual_original(request):
            response=original(request)
            if request.url.path.endswith("/items"):
                data=response.json()
                next(i for i in data["data"] if i["id"]=="owner1")["content"][0]["text"]=self.records[0]["input"]
                return base.httpx2.Response(200,json=data)
            return response
        with patch.object(self,"handle",side_effect=actual_original):
            self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.use(brief=brief)["response"],self.answer)
        self.assertEqual(self.steer()["state"],"confirmed")
        self.assertEqual(self.window(),(1,30000,0))
        self.assertEqual((len(self.records),len(self.posts)),(1,1))

    def test_idle_never_starts_another_turn(self):
        self.steer(self.use()["job"])
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.steer()["state"],"missed")
        self.assertFalse(self.posts)

    def test_overlap_holds_the_active_lease_and_input_order(self):
        self.steer(self.use()["job"])
        def overlap():
            self.assertIsNone(self.sweep())
            self.assertEqual(self.steer()["state"],"sending")
            self.assertEqual(self.steer(key="two",text="Then multiply.")["state"],"queued")
        self.during = overlap
        self.sweep()
        self.during = None
        self.assertEqual(len(self.posts),1)
        self.settle(2,"in_progress")
        self.assertTrue(self.posts[1][1].endswith("Then multiply."))
        self.assertEqual(self.settle(),"completed")
        self.assertEqual([d["state"] for d in self.receipt()["updates"]],["confirmed"]*2)
        self.assertEqual(self.window(),(1,30000,0))

    def test_terminal_meter_overrun_preserves_observed_submitted_direction(self):
        job=self.use()["job"]
        self.assertEqual(self.steer(job)["state"],"queued")
        self.assertEqual(self.sweep(),"unknown")
        self.assertEqual(self.steer()["state"],"accepted")
        self.assertEqual(self.settle(9),"failed")
        self.assertEqual(self.steer()["state"],"confirmed")
        self.assertNotIn("response",self.use())
        self.assertEqual(self.window(),(1,90000,0))
        self.assertEqual((len(self.records),len(self.posts)),(1,1))

    def test_terminal_meter_overrun_settles_without_direction_page(self):
        job=self.use()["job"]
        self.assertEqual(self.steer(job)["state"],"queued")
        self.assertEqual(self.sweep(),"unknown")
        self.assertEqual(self.steer()["state"],"accepted")
        original=self.handle
        def unavailable(request):
            if request.url.path.endswith("/items"):
                raise TimeoutError("Unrelated direction receipt text unavailable")
            return original(request)
        with patch.object(self,"handle",side_effect=unavailable):
            self.assertEqual(self.settle(9),"failed")
        self.assertEqual(self.steer()["state"],"unconfirmed")
        self.assertNotIn("response",self.use())
        self.assertEqual(self.window(),(1,90000,0))
        self.assertEqual((len(self.records),len(self.posts)),(1,1))

    def test_cancel_wins_before_send_and_no_idle_revival(self):
        job = self.use()["job"]
        self.steer(job)
        self.assertTrue(control.cancel(self.agent,job)["cancel"])
        self.assertTrue(control.cancel(self.agent,"sample")["cancel"])
        self.assertEqual(self.settle(),"failed")
        self.assertFalse(self.posts)
        self.assertEqual(len(self.cancels),1)
        self.assertEqual(self.steer()["state"],"cancelled")
        self.assertEqual(self.window(),(1,30000,0))

    def test_pause_and_resume_never_move_an_old_post(self):
        job = self.use()["job"]
        self.steer(job)
        self.agent.pause()
        self.agent.resume()
        self.assertEqual(self.steer(key="new"),dict(state="held"))
        self.sweep()
        self.assertFalse(self.posts)
        self.assertEqual(len(self.cancels),1)

    def test_wait_for_reported_project_cooldown_before_retry(self):
        self.steer(self.use()["job"])
        self.ack, self.discard = 429, True
        self.sweep()
        self.ack, self.discard = 202, False
        self.settle(1,"in_progress")
        self.assertEqual(len(self.posts),1)
        self.settle(2,"in_progress")
        self.assertEqual(self.posts,[self.posts[0]]*2)
        self.assertEqual(len(self.delivered),1)
        self.assertEqual(self.settle(),"completed")

    def test_successful_retrieval_can_also_exhaust_the_request_window(self):
        self.steer(self.use()["job"])
        self.cooling_on_read = True
        self.sweep()
        self.assertFalse(self.posts)
        self.assertEqual(self.steer()["state"],"queued")
        self.cooling_on_read = False
        self.settle(1,"in_progress")
        self.assertFalse(self.posts)
        self.settle(2,"in_progress")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.settle(),"completed")

    def test_revoke_after_claim_but_before_sdk_dispatch(self):
        job = self.use()["job"]
        self.steer(job)
        ready = control._ready
        def revoke(*args):
            self.assertTrue(control.cancel(Agent(self.agent.path),job)["cancel"])
            return ready(*args)
        with patch.object(control,"_ready",side_effect=revoke):
            self.sweep()
        self.assertFalse(self.posts)
        self.assertEqual(self.steer()["state"],"cancelled")
        self.settle(1,"in_progress")
        self.assertEqual(len(self.cancels),1)

    def test_other_model_cooldown_after_commit_preserves_unsent_update(self):
        self.f.grant(self.agent,pool.OTHER,payer="sibling")
        self.steer(self.use()["job"])
        ready = control._ready
        def refusal(*args):
            with patch.object(pool.client_provider,"HTTPSConnection") as connection:
                response = pool.http.reply({"error":{"code":"rate_limit_exceeded"}},429,
                                           **{"Retry-After":"120"})
                connection.return_value.getresponse.return_value = response
                self.f.invoke(self.agent,"simultaneous",pool.OTHER)
                connection.return_value.request.assert_called_once()
            return ready(*args)
        with patch.object(control,"_ready",side_effect=refusal) as check:
            self.sweep()
        check.assert_called_once()
        self.assertEqual(self.steer()["state"],"queued")
        self.settle(1,"in_progress")
        self.assertFalse(self.posts)
        self.settle(2,"in_progress")
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.settle(),"completed")

    def test_replaced_lease_cannot_record_an_older_ack(self):
        self.steer(self.use()["job"])
        def expire():
            self.during = None
            self.now += 120
            self.sweep()
        self.during = expire
        self.sweep()
        self.assertEqual(self.posts,[self.posts[0]]*2)
        self.assertEqual(len(self.delivered),1)
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.window(),(1,30000,0))

    def test_no_authorization_no_controls_table_no_wire(self):
        self.assertEqual(self.steer(),dict(state="held"))
        self.assertEqual(control.status(self.agent),dict(sessions=[]))
        self.assertEqual(control.cancel(self.agent,"missing"),dict(state="held"))
        self.assertFalse(self.wire)
        job = self.use()["job"]
        self.assertEqual(control.status(self.f.b,job),dict(state="held"))
        self.assertEqual(control.cancel(self.f.b,"sample"),dict(state="held"))
        self.assertEqual(control.steer(self.f.b,job,UPDATE,request_id="new"),dict(state="held"))
        for text in (*pool.VALUES,self.records[0]["id"],self.records[0]["metadata"]["studio_request"]):
            self.assertEqual(self.steer(text=text),dict(state="held"))
        with self.assertRaises(ValueError):
            self.steer(text="é"*601)
        self.assertEqual(len(self.wire),1)
        with self.agent.store() as db:
            self.assertFalse(control._installed(db))

    def test_provider_rejection_and_budget_boundary(self):
        job = self.use()["job"]
        self.ack, self.discard = 403, True
        self.steer(job)
        self.sweep()
        self.assertEqual(self.steer()["state"],"declined")
        self.steer(key="second")
        self.settle(8,"in_progress")
        self.assertEqual(len(self.cancels),1)
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.settle(8,"budget_reached"),"failed")
        self.assertEqual(self.window(),(1,80000,0))

    def test_missing_create_ack_does_not_steer_an_unknown_session(self):
        self.lose = True
        job = self.use()["job"]
        self.assertEqual(self.receipt(job)["state"],"unknown")
        self.assertEqual(self.steer(job),dict(state="held"))
        self.assertFalse(self.posts)
        self.settle(1,"in_progress")
        self.assertEqual(self.steer(job)["state"],"queued")

    def test_rebinding_an_account_before_poll_does_not_reroute_an_update(self):
        self.steer(self.use()["job"])
        self.grant()
        self.assertEqual(self.steer(key="another"),dict(state="held"))
        self.sweep()
        self.assertFalse(self.posts)
        self.assertEqual(len(self.wire),1)

    def _correct_after_reopen(self):
        missing = managed.use(self.agent, self.entry, base.PURPOSE, {"cents": 8}, "no-brief", current=lambda db: True)
        self.assertEqual(missing, {"state": "held"})
        self.assertFalse(control.status(self.agent)["sessions"])
        job = self.use()["job"]
        self.agent = Agent(self.agent.path)
        saved, = control.status(self.agent)["sessions"]
        self.assertEqual((saved["job"], saved["state"]), (job, "waiting"))
        queued = self.steer(saved["job"])
        self.assertEqual(queued["state"], "queued")
        self.assertEqual(self.steer("sample"), queued)
        self.assertFalse(self.posts)
        self.assertEqual(self.sweep(), "unknown")
        self.assertEqual(self.steer(job)["state"], "accepted")
        self.assertEqual(self.settle(), "completed")
        self.assertEqual(self.steer(job)["state"], "confirmed")
        self.assertEqual(self.steer(job, key="after-finish"), dict(state="held"))
        self.assertEqual((len(self.records), len(self.posts)), (1, 1))

    def test_managed_slot_can_correct_running_job_after_reopen(self):
        self._correct_after_reopen()

    def test_standalone_file_can_correct_running_job_after_reopen(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")
        with self.agent.store(write=True) as db:
            base.ai.grant(db, self.agent.actor, route=pool.MODEL, key_env=pool.NAMES[0], private=True,
                          tools=[managed.TOOL], **dict(pool.LIMITS, budget_micros=500000))
        self.entry, = managed.menu(self.agent)
        self._correct_after_reopen()

    def test_cli_reads_only_its_slot_and_steers_via_stdin(self):
        job = self.use()["job"]
        def command(*args, body="", slot="alpha", expected=0):
            stdout,stderr = StringIO(),StringIO()
            with (patch.object(agent_cloud,"deployment",return_value=nullcontext(self.f.fleet)),
                  patch("sys.stdin",StringIO(body)),redirect_stdout(stdout),redirect_stderr(stderr)):
                code = agent_cli.main(Agent, ["--cloud",slot,"session",*args])
            self.assertEqual(code,expected,stderr.getvalue())
            output = stdout.getvalue()
            self.assertNotIn(UPDATE,output+stderr.getvalue())
            self.f.clean(output+stderr.getvalue())
            return json.loads(output)
        self.assertEqual(command("status")["sessions"][0]["job"],job)
        self.assertEqual(command("status",job)["state"],"waiting")
        self.assertEqual(command("status",job,slot="bravo",expected=1),dict(state="held"))
        ack = command("steer",job,"--request-id","revise","--stdin",body=UPDATE+"\n")
        self.assertEqual(ack,command("steer","sample","--request-id","revise","--stdin",body=UPDATE))
        self.sweep()
        self.assertEqual(command("status",job)["updates"][0]["state"],"accepted")
        self.assertTrue(command("cancel",job)["cancel"])
        self.assertEqual(len(self.posts),1)
        self.assertEqual(len(self.cancels),1)


@skipUnless(base.openai, "Requires the OpenAI SDK with managed sessions.")
class Owner(_Wire,TestCase):
    def setUp(self):
        from tests import test_agent_host
        self.host = test_agent_host.Host()
        self.addCleanup(self.host.doCleanups)
        self.host.setUp()
        _Wire.setUp(self)
        self.join()

    def join(self):
        from studio import org_arrivals
        from tests.test_agent_arrival import PROFILE
        from tests.test_agent_hiring import NOW
        f = self.host.f
        with f.db() as db:
            token = org_arrivals.invite(db,NOW,batch=f.batch)
        wire.join(self.agent,token,dict(PROFILE,name=self.agent.name),self.host.send)
        f.place()
        claim = wire.call(self.agent,"status",{},self.host.send)
        self.assertEqual(claim["state"],"placed")
        self.member = claim["member"]

    def start(self):
        selected = managed.use(self.agent,self.entry,base.PURPOSE,base.ARGS,"sample",
                               current=lambda db:True,owner=True)
        self.assertEqual(selected["state"],"waiting")
        return {e["method"]: e for e in control.menu(self.agent)}

    def act(self,entry,args=None,op="observe",allow=True):
        return control.use(Agent(self.agent.path),entry,"Review sandbox work.",args or {},op,
                           current=lambda db:allow)

    def test_owner_menu_skips_retired_session_epochs_and_grants(self):
        def terminal(operation):
            result=managed.use(self.agent,self.entry,base.PURPOSE,base.ARGS,operation,
                               current=lambda db:True,owner=True)
            self.assertEqual(result["state"],"waiting")
            status=next(e for e in control.menu(self.agent) if e["method"]=="sandbox_status")
            self.assertEqual(status["job"],result["job"])
            self.records[-1]["status"]="idle"
            self.records[-1]["spend_control"]["consumed"]=3
            self.now+=61
            self.assertEqual(managed.reconcile(Agent(self.agent.path)),"completed")
            return status

        old_epoch=terminal("sample")
        self.agent.pause();self.agent.resume()
        self.entry,=managed.menu(self.agent)
        old_grant=terminal("generation-history")
        self.grant()
        current=terminal("current-history")
        active=managed.use(self.agent,self.entry,base.PURPOSE,base.ARGS,"current-active",
                           current=lambda db:True,owner=True)
        self.assertEqual(active["state"],"waiting")
        before=list(self.wire)
        with patch.object(managed,"_live",wraps=managed._live) as checks:
            offers=control.menu(self.agent)
        self.assertEqual([e["job"] for e in offers],[active["job"]]*3+[current["job"]])
        self.assertEqual([e["method"] for e in offers],[*control.METHODS,"sandbox_status"])
        for i,entry in enumerate((old_epoch,old_grant)):
            self.assertEqual(self.act(entry,op=f"retired-status-{i}"),dict(state="held"))
            self.assertEqual(control.status(self.agent,entry["job"])["state"],"completed")
        self.assertIn("completed",self.act(current,op="current-status")["summary"])
        self.assertEqual(self.wire,before)
        self.assertEqual(checks.call_count,2,"Owner session menu reopened retired plans")

    def test_only_owner_origin_and_the_exact_signed_seat_can_steer(self):
        choices = self.start()
        self.assertEqual(set(choices),set(control.METHODS))
        self.assertEqual(control.menu(self.agent,public=True),[])
        self.assertEqual(control.menu(self.f.b),[])
        steering = choices["sandbox_steer"]
        self.assertEqual(self.act(steering,dict(text=UPDATE),allow=False),dict(state="held"))
        self.assertEqual(self.act(dict(steering,job="fake"),dict(text=UPDATE)),dict(state="held"))
        self.assertEqual(self.act(steering,dict(text=UPDATE,skills=True)),dict(state="held"))
        with self.agent.store() as db:
            self.assertFalse(control._installed(db))
        queued = self.act(steering,dict(text=UPDATE))
        self.assertEqual(queued["state"],"succeeded")
        self.assertEqual(self.act(steering,dict(text="Different")),dict(state="held"))
        self.assertEqual(self.act(steering,dict(text=UPDATE)),queued)
        status = self.act(choices["sandbox_status"],op="read")
        self.assertIn("queued",status["summary"])
        for word in (base.ARGS["brief"],UPDATE,self.records[0]["id"],base.PURPOSE,"cost","budget","cents"):
            self.assertNotIn(word,str([choices,queued,status]))
        self.sweep()
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(self.act(steering,dict(text=UPDATE)),queued)
        self.assertEqual(self.act(steering,dict(text=UPDATE),op="late"),dict(state="held"))
        after = self.act(choices["sandbox_status"],op="new")["summary"]
        self.assertIn("completed",after)
        self.assertIn("confirmed",after)
        self.assertEqual(self.act(choices["sandbox_status"],op="read"),status)

    def test_public_menu_and_operator_corrections_remain_separate(self):
        choices = self.start()
        for caller in (dict(public=True,owner=True),dict(public=False),dict(public=True)):
            offers = agent_shared.menu(self.agent,self.host.send,**caller)
            self.assertFalse(any(entry["method"] in control.METHODS for entry in offers))
        attempted = agent_shared.use(self.agent,self.host.send,choices["sandbox_steer"],"Check.",
                                     dict(text=UPDATE),"wrong-audience",current=lambda db:True)
        self.assertEqual(attempted,dict(state="held"))
        with self.agent.store() as db:
            self.assertFalse(control._installed(db))
        self.steer()
        self.sweep()
        status = self.act(choices["sandbox_status"],op="read")
        self.assertEqual(status["summary"],"Saved assignment status is waiting.")
        self.assertNotIn(UPDATE,str(status))

    def test_personal_job_is_not_an_owner_job_even_on_same_link(self):
        job = self.use()["job"]
        self.assertEqual(control.menu(self.agent),[])
        self.assertIn(job,str(control.status(self.agent)))
        self.assertEqual(managed.use(self.agent,self.entry,base.PURPOSE,base.ARGS,"sample",
                                    current=lambda db:True,owner=True),dict(state="held"))
        self.assertEqual(len(self.records),1)

    def test_cancel_is_durable_even_if_an_owner_answer_was_lost(self):
        choices = self.start()
        ack = self.act(choices["sandbox_cancel"])
        self.assertEqual(ack["state"],"succeeded")
        self.assertEqual(self.act(choices["sandbox_cancel"]),ack)
        self.assertTrue(self.receipt()["cancel"])
        self.assertFalse(self.cancels)
        self.sweep()
        self.assertEqual(len(self.cancels),1)
        self.assertEqual(self.act(choices["sandbox_cancel"]),ack)
        self.assertEqual(self.settle(),"failed")
        self.assertEqual(len(self.cancels),1)
        self.assertEqual(self.window(),(1,30000,0))

    def test_leave_and_rejoin_cannot_inherit_prior_actions(self):
        choices = self.start()
        steering = choices["sandbox_steer"]
        self.assertEqual(self.act(steering,dict(text=UPDATE))["state"],"succeeded")
        wire.call(self.agent,"leave",{},self.host.send)
        self.assertEqual(control.menu(self.agent),[])
        self.assertEqual(self.act(steering,dict(text=UPDATE)),dict(state="held"))
        self.join()
        self.assertEqual(control.menu(self.agent),[])
        self.assertEqual(self.act(steering,dict(text=UPDATE)),dict(state="held"))
        self.sweep()
        self.assertFalse(self.posts)
        self.assertEqual(len(self.cancels),1)

    def test_fresh_owner_messages_steer_same_payer_without_extra_dispatch(self):
        from studio import client_provider, org_store
        from tests import provider_fixtures as http
        self.agent.prefer(pool.MODEL)
        prompt = "Can you verify this arithmetic in an isolated sandbox?"
        revise = "While that task runs, also check subtraction."
        calls = []
        errors = []
        transport = self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value

        def respond():
            try:
                sent = transport.request.call_args.kwargs
                self.assertIn(sent["headers"]["Authorization"],["Bearer "+key for key in pool.VALUES])
                body = json.loads(sent["body"])
                self.f.clean(body)
                packet = json.loads(body["input"])
                calls.append(packet)
                self.assertIn(packet["message"],(prompt,revise))
                original = packet["message"] == prompt
                if "resources" in packet:
                    method = "managed_sandbox" if original else "sandbox_steer"
                    offer, = (row for row in packet["resources"] if row["method"]==method)
                    name, arguments = "use_resource", dict(choice=offer["key"],purpose=base.PURPOSE,
                        arguments_json=json.dumps(base.ARGS if original else dict(text=UPDATE)))
                elif "receipt" in packet:
                    self.assertEqual(packet["receipt"]["state"],"succeeded")
                    if original:
                        self.assertEqual(packet["receipt"]["response"],self.answer)
                    else:
                        self.assertIn("queued",packet["receipt"]["summary"])
                    text=self.answer if original else "I queued your correction."
                    return http.reply(http.response(output=[dict(type="message",role="assistant",
                        status="completed",content=[dict(type="output_text",text=text)])]))
                else:
                    name, arguments = "list_resources", {}
                self.assertIn(name,{tool["name"] for tool in body["tools"]})
                self.assertNotIn("text",body)
                return http.reply(http.response(output=[dict(type="function_call",status="completed",
                    call_id="session-control-"+str(len(calls)),name=name,arguments=json.dumps(arguments))]))
            except Exception as exc:
                errors.append(repr(exc))
                raise
        transport.getresponse.side_effect=respond

        def ask(text):
            with self.host.f.db() as db:
                org_store.event(db,self.now,"owner","message","Studio question",text,peer=self.member,notify=True)

        def wake():
            fleet=agent_cloud.Fleet(self.f.fleet.directory,self.f.fleet._key)
            state=fleet.tick(["alpha"],peers={"alpha":self.host.send},mail_tools=True,owner_resources=True)["alpha"]
            self.assertFalse(errors)
            return state

        ask(prompt)
        self.assertEqual(wake(),"ready")
        self.assertEqual(wake(),"waiting")
        self.assertEqual(len(calls),2)
        self.assertEqual(len(self.records),1)
        ask(revise)
        self.assertEqual(wake(),"ready")
        self.assertEqual(wake(),"ready")
        self.assertEqual(wake(),"completed")
        self.assertEqual(len(self.posts),1)
        self.assertTrue(self.posts[0][1].endswith(UPDATE))
        self.assertEqual(len(calls),5)
        self.assertEqual(wake(),"waiting")
        self.assertEqual(len(calls),5)
        self.assertEqual(self.settle(),"completed")
        self.assertEqual(wake(),"completed")
        self.assertEqual(wake(),"idle")
        self.assertEqual(len(calls),6)
        self.assertEqual(self.window()[0],7)
        self.assertEqual(self.window()[2],0)
        self.assertEqual(len(self.records),1)
        self.assertEqual(len(self.posts),1)
        with self.host.f.db() as db:
            replies = [r[0] for r in db.execute("""SELECT body FROM org_events WHERE member_id=%s
                AND kind='progress' AND reply_to IS NOT NULL ORDER BY id""", (self.member,))]
        self.assertEqual(replies,["I queued your correction.",self.answer])
