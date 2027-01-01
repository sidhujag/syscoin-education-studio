"""Cold private app decisions over a signed owner exchange. No external service."""
from tests.local_result_fixture import local_status
import json
from unittest import TestCase

from studio import agent_app_turn, agent_arrival as wire, agent_arrival_mail as mail
from studio import agent_models, agent_reminders, agent_store
from studio.agent import Agent
from tests import test_agent_owner_unified as owner
from tests.borrowed_fixture import setup_fixture


class AppLocalResult(TestCase):
    def setUp(self):
        self.f=f=setup_fixture(self,owner.OwnerUnified())
        f.agent.continuation(dict(route=owner.ROUTE,effort="low",steps=4,budget_micros=0))
        self.app=dict(id="forge",revision=1,native=False,name="Forge",provider="Lab",
                      permissions=dict(invoke=True),enabled=True)
        self.tool=dict(name="build_status",version="b"*64,approval="a"*64,present=True,
                       inputSchema=dict(type="object",properties={}),title="Calibration",description="Check calibration")
        self.actions=[]
        self.stop=""
        self.drop=False
        self.expected=dict(schedule_reminder=dict(ok=False),write_notepad=dict(ok=True))
        self.stage="report"
        f.model.side_effect=self.model

    def send(self,packet):
        f=self.f
        req=wire._verify(packet["public_key"],b"request",packet)
        data=req["data"]
        if req["action"]=="poll" and "groups_after" in data:
            result=dict(enabled=True,messages=[],contacts=[])
        elif req["action"]=="apps":
            self.assertEqual(data["owner_dm"],dict(event=f.msg["id"],source=f.msg["source"]))
            f.requests.append(req)
            action=data["action"]
            self.actions.append(action)
            app,tool=self.app,self.tool
            if action=="discover":
                hit=dict(kind="operation",id="op",app=app["id"],revision=app["revision"],native=app["native"],
                         name=app["name"],provider=app["provider"],operation=tool["name"],title=tool["title"],
                         version=tool["version"],description=tool["description"],enabled=True,usable=True)
                result=dict(next=None,items=[hit])
            elif action=="resolve":
                result=dict(app=app,item=tool)
            elif action in ("call","receipt"):
                if action=="call":
                    self.assertEqual(data["arguments"],{})
                    self.assertEqual(data["approval"],tool["approval"])
                    f.app_calls.append(data)
                self.assertEqual(data["request_id"],f.app_calls[0]["request_id"])
                item=dict(state="succeeded",app=app["id"],revision=app["revision"],tool=tool["name"],
                          version=tool["version"],request_id=data["request_id"],updated=1800000000,
                          present=not app["native"],summary="Complete")
                if action=="call" or not app["native"]:
                    item["data"]=dict(body=f.provider_body)
                result=dict(item=item)
            else:
                self.assertEqual(action,"check_answer")
                self.assertEqual(data["evidence"][0]["request_id"],f.app_calls[0]["request_id"])
                result=dict(current=True)
            if action==self.stop:
                result=dict(held=True)
        else:
            reply=f.send(packet)
            if self.drop and req["action"]=="deliver":
                self.drop=False
                raise TimeoutError("Signed reply committed but acknowledgement was lost")
            return reply
        return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                            state="placed",member=f.scope[2],result=result))

    def model(self,route,prompt,**kw):
        body=json.loads(prompt)
        calls=[]
        answer=""
        def add(name,**arguments):
            calls.append(dict(id=name,name=name,arguments=arguments))
        if self.f.model.call_count==1:
            add("search_apps",query="calibration")
        elif self.f.model.call_count==2:
            add("select_app_operation",choice="inspect:1",query="")
        else:
            form="operation" in body
            if form:
                self.assertEqual(body["operation"]["name"],self.tool["name"])
                self.assertIn("call_app",{t["name"] for t in kw["functions"]})
            else:
                self.assertEqual(body["receipt"]["data"]["body"],self.f.provider_body)
            local_step=3 if self.stage=="form" else 4
            if self.f.model.call_count==local_step:
                self.assertEqual(form,self.stage=="form")
                self.assertNotIn("previous_local_results",body)
                add("schedule_reminder",at=1,reason="Private expired reminder")
                add("write_notepad",text="Private calibration draft")
            else:
                if self.f.model.call_count==local_step+1:
                    self.assertEqual(form,self.stage=="form")
                    self.assertEqual(local_status(body["previous_local_results"]),self.expected)
                if form:
                    add("call_app",arguments_json="{}")
                else:
                    answer="Calibration reviewed."
        return agent_models.native_turn(answer,calls or None,kw["functions"]),(30,8)

    def wake(self):
        return mail.idle(Agent(self.f.agent.path),self.send,mail_tools=True,apps=True)

    def pause(self,stage):
        self.stage=stage
        for n in range(1,4 if stage=="form" else 5):
            self.assertEqual(self.wake(),"ready",f"{stage} wake {n}")
            self.assertEqual(self.f.model.call_count,n)
        self.assertFalse(self.f.delivered)
        self.assertEqual(len(self.f.app_calls),int(stage=="report"))
        with self.f.agent.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            self.revision=db.execute("SELECT note_revision FROM agent_mind").fetchone()[0]
            self.assertEqual(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()[0],
                             "Private calibration draft")

    def test_form_choice_sees_results_before_authorizing_app(self):
        self.pause("form")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.f.model.call_count,4)
        self.assertFalse(self.f.app_calls)
        self.assertEqual(self.wake(),"completed")
        self.check_reply()

    def test_disabling_apps_retires_child_context_before_dispatch(self):
        self.pause("form")
        self.assertEqual(self.wake(),"ready")
        with self.f.agent.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM agent_pending_insights WHERE request GLOB 'mail-memory:*'").fetchone())
        self.assertEqual(mail.idle(Agent(self.f.agent.path),self.send,mail_tools=True),"held")
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.f.model.call_count,4)
        self.assertFalse(self.f.app_calls)
        self.assertFalse(self.f.delivered)
        with self.f.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights").fetchone())
            self.assertEqual(db.execute("SELECT note_revision FROM agent_mind").fetchone()[0],self.revision)

    def test_progress_change_checks_existing_app_without_replaying_or_publishing(self):
        from studio import agent_inference, agent_messages

        # A submitted operation and the model's proposed form have separate identities.
        agent = self.f.agent
        agent.goal("First private task.")
        for _ in range(3):
            self.assertEqual(self.wake(), "ready")

        def offline(packet):
            reply = self.send(packet)
            if packet["action"] == "apps" and packet["data"]["action"] in ("call", "receipt"):
                raise TimeoutError("Lost both acknowledgements.")
            return reply

        with self.assertRaises(TimeoutError):
            mail.idle(Agent(agent.path), offline, mail_tools=True, apps=True)
        self.assertEqual(self.actions[-2:], ["call", "receipt"])
        agent.goal("Another private task.")
        self.assertEqual(self.wake(), "held")
        self.assertEqual(self.f.model.call_count, 3)
        self.assertFalse(self.f.delivered)
        self.assertEqual(self.actions[-3:], ["call", "receipt", "receipt"])
        page = agent_messages.poll(Agent(agent.path), self.send, operator=True)
        warning, = page["unfinished_replies"]
        self.assertEqual(warning["event"], self.f.msg["id"])
        self.assertIn("succeeded", warning["reason"])
        self.assertNotIn("unfinished_replies", page["result"])
        self.assertNotIn(self.f.provider_body, str(warning))
        with agent.store() as db:
            stamp, blocked = db.execute("SELECT stamp,blocked FROM arrival_reads WHERE event=?",
                                        (self.f.msg["id"],)).fetchone()
            self.assertTrue(blocked)
            plan = agent_inference.receipt(db, agent.actor, "mail-app-form:" + stamp)["proposal"]
            request, checksum = db.execute("SELECT request,checksum FROM arrival_app_runs").fetchone()
            self.assertEqual(checksum, agent_store.digest(plan))
        self.assertEqual(request, self.f.app_calls[0]["request_id"])
        self.assertEqual(len(self.f.app_calls), 1)
        self.assertFalse(self.f.delivered)

    def test_stale_app_can_settle_after_an_unconfirmed_receipt(self):
        agent=self.f.agent
        agent.goal("First private task.")
        for _ in range(3):
            self.assertEqual(self.wake(),"ready")
        def lost(packet):
            reply=self.send(packet)
            if packet["action"]=="apps" and packet["data"]["action"] in ("call","receipt"):
                raise TimeoutError()
            return reply
        with self.assertRaises(TimeoutError):
            mail.idle(Agent(agent.path),lost,mail_tools=True,apps=True)
        agent.goal("Unrelated private task.")
        def pending(packet):
            reply=self.send(packet)
            if packet["action"]=="apps" and packet["data"]["action"]=="receipt":
                signed=wire._verify(wire._public(self.f.signer),b"reply",reply)
                item=signed["result"]["item"]
                signed["result"]["item"]=dict({key:item[key] for key in
                    ("app","revision","tool","version","request_id","updated")},state="unconfirmed")
                return wire._signed(self.f.signer,b"reply",signed)
            return reply
        first=mail.idle(Agent(agent.path),pending,mail_tools=True,apps=True,distinguish_wait=True)
        second=self.wake()
        page=mail.poll(Agent(agent.path),self.send,operator=True)
        self.assertEqual((self.f.model.call_count,len(self.f.app_calls),self.f.delivered),(3,1,[]))
        self.assertEqual(self.actions.count("receipt"),3)
        self.assertEqual((first,second),("waiting","held"))
        self.assertIn("succeeded",page["unfinished_replies"][0]["reason"])

    def _edit_during_receipt(self, state, *, after=False, stop=False):
        agent = self.f.agent
        agent.goal("First private task.")
        for _ in range(3):
            self.assertEqual(self.wake(), "ready")

        def lost(packet):
            reply = self.send(packet)
            if packet["action"] == "apps" and packet["data"]["action"] in ("call", "receipt"):
                raise TimeoutError()
            return reply

        def edited(packet):
            reply = self.send(packet)
            if packet["action"] != "apps" or packet["data"]["action"] != "receipt":
                return reply
            if not after:
                Agent(agent.path).memory(profile="Keep replies brief.")
            if state == "succeeded":
                return reply
            signed = wire._verify(wire._public(self.f.signer), b"reply", reply)
            item = signed["result"]["item"]
            signed["result"]["item"] = dict({key: item[key] for key in
                ("app", "revision", "tool", "version", "request_id", "updated")}, state=state)
            return wire._signed(self.f.signer, b"reply", signed)

        with self.assertRaises(TimeoutError):
            mail.idle(Agent(agent.path), lost, mail_tools=True, apps=True)

        def receive():
            return mail.idle(Agent(agent.path), edited, mail_tools=True, apps=True)

        if after:
            from unittest.mock import patch
            read = agent_app_turn.Turn._read

            def finished(*args):
                result = read(*args)
                if stop:
                    raise InterruptedError()
                Agent(agent.path).memory(profile="Keep replies brief.")
                return result

            with patch.object(agent_app_turn.Turn, "_read", finished):
                if stop:
                    with self.assertRaises(InterruptedError):
                        receive()
                    Agent(agent.path).memory(profile="Keep replies brief.")
                else:
                    receive()
        else:
            receive()
        if stop and state == "failed":
            self.assertEqual(receive(), "held")
        if state == "unconfirmed":
            self.assertEqual(self.wake(), "held")
        self.assertEqual(mail.idle(Agent(agent.path), self.send, mail_tools=True, apps=True,
                                   distinguish_wait=True), "inactive")
        warning, = mail.poll(Agent(agent.path), self.send, operator=True)["unfinished_replies"]
        self.assertEqual(warning["event"], self.f.msg["id"])
        self.assertIn("failed" if state == "failed" else "succeeded", warning["reason"])
        self.assertNotIn(self.f.provider_body, str(warning))
        self.assertEqual(self.actions.count("receipt"), 3 if stop or state == "unconfirmed" else 2)
        self.assertEqual((len(self.f.app_calls), self.f.model.call_count, self.f.delivered), (1, 3, []))

    def test_profile_changed_while_reading_success(self):
        self._edit_during_receipt("succeeded")

    def test_profile_changed_while_reading_failure(self):
        self._edit_during_receipt("failed")

    def test_profile_changed_while_reading_unconfirmed(self):
        self._edit_during_receipt("unconfirmed")

    def test_profile_changed_after_app_read_before_reporting(self):
        self._edit_during_receipt("succeeded", after=True)

    def test_profile_changed_after_saved_failure(self):
        self._edit_during_receipt("failed", after=True, stop=True)

    def test_profile_changed_after_saved_uncertainty(self):
        self._edit_during_receipt("unconfirmed", after=True, stop=True)

    def test_profile_changed_during_lost_call_acknowledgement(self):
        agent = self.f.agent
        agent.goal("First private task.")
        for _ in range(3):
            self.assertEqual(self.wake(), "ready")

        def lost(packet):
            reply = self.send(packet)
            if packet["action"] == "apps" and packet["data"]["action"] == "call":
                Agent(agent.path).memory(profile="Keep replies brief.")
                raise TimeoutError()
            return reply

        self.assertEqual(mail.idle(Agent(agent.path), lost, mail_tools=True, apps=True), "waiting")
        self.assertNotIn("receipt", self.actions)
        self.assertEqual(self.wake(), "held")
        self.assertEqual(self.actions[-2:], ["call", "receipt"])
        warning, = mail.poll(Agent(agent.path), self.send, operator=True)["unfinished_replies"]
        self.assertIn("succeeded", warning["reason"])
        self.assertEqual((len(self.f.app_calls), self.f.model.call_count, self.f.delivered), (1, 3, []))

    def _edit_after_app_success(self, during_model):
        self.pause("report")
        agent = self.f.agent
        def edit():
            Agent(agent.path).memory(profile="Please keep responses brief.")

        def report(*args, **kwargs):
            if during_model:
                edit()
            return self.model(*args, **kwargs)

        def exchange(packet):
            if not during_model and packet["action"] == "poll" and self.f.model.call_count == 5:
                edit()
            return self.send(packet)

        self.f.model.side_effect = report
        mail.idle(Agent(agent.path), exchange, mail_tools=True, apps=True)
        self.wake()
        warnings = mail.poll(Agent(agent.path), self.send, operator=True).get("unfinished_replies", [])
        self.assertEqual([w["event"] for w in warnings], [self.f.msg["id"]])
        self.assertIn("succeeded", warnings[0]["reason"])
        self.assertNotIn(self.f.provider_body, str(warnings))
        self.assertEqual((len(self.f.app_calls), self.f.model.call_count, self.f.delivered), (1, 5, []))
        self.assertEqual(self.actions.count("receipt"), 1)

    def test_profile_edit_during_app_report(self):
        self._edit_after_app_success(True)

    def test_profile_edit_at_final_app_reply_check(self):
        self._edit_after_app_success(False)

    def test_profile_edit_after_local_app_review_uses_verified_status(self):
        self.pause("report")
        self.f.agent.memory(profile="Please keep responses brief.")
        self.assertEqual(self.wake(), "held")
        warning, = mail.poll(Agent(self.f.agent.path), self.send, operator=True)["unfinished_replies"]
        self.assertIn("succeeded", warning["reason"])
        self.assertNotIn("receipt", self.actions)
        self.assertEqual((len(self.f.app_calls), self.f.model.call_count, self.f.delivered), (1, 4, []))

    def test_timed_out_receipt_waits_without_resubmitting_the_app(self):
        self.pause("report")
        def offline(packet):
            reply=self.send(packet)
            if packet["action"]=="apps" and packet["data"]["action"]=="receipt":
                raise TimeoutError()
            return reply
        self.assertEqual(mail.idle(Agent(self.f.agent.path),offline,mail_tools=True,apps=True),"waiting")
        self.assertEqual(self.f.model.call_count,4)
        self.assertEqual(self.wake(),"completed")
        self.check_reply()

    def test_report_reopens_same_receipt_and_recovers_lost_ack(self):
        self.pause("report")
        self.drop=True
        with self.assertRaises(TimeoutError):
            self.wake()
        self.assertEqual(self.wake(),"idle")
        self.assertIn("receipt",self.actions)
        self.check_reply()

    def check_reply(self):
        self.assertEqual(self.f.model.call_count,5)
        self.assertEqual(len(self.f.app_calls),1)
        with self.f.agent.store() as db:
            self.assertEqual(db.execute("SELECT note_revision FROM agent_mind").fetchone()[0],self.revision)
        self.assertEqual([m["text"] for m in self.f.delivered],["Calibration reviewed."])
        sent,=[r["data"] for r in self.f.requests if r["action"]=="deliver"]
        self.assertEqual(sent["app_evidence"][0]["request_id"],self.f.app_calls[0]["request_id"])
        for value in ("Private calibration draft","Private expired reminder","previous_local_results"):
            self.assertNotIn(value,str(self.f.requests))

    def test_changed_history_stops_form_before_another_model_or_app_call(self):
        self.pause("form")
        self.f.hide_anchor=True
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.f.model.call_count,3)
        self.assertFalse(self.f.app_calls)
        self.assertFalse(self.f.delivered)

    def test_withdrawn_answer_permission_stops_report(self):
        self.pause("report")
        self.stop="check_answer"
        before=self.actions.count(self.stop)
        self.assertEqual(self.wake(),"held")
        self.assertGreater(self.actions.count(self.stop),before)
        self.assertEqual(self.f.model.call_count,4)
        self.assertEqual(len(self.f.app_calls),1)
        self.assertFalse(self.f.delivered)

    def test_native_receipt_without_body_never_repeats_the_call(self):
        self.app.update(id="studio.knowledge",native=True)
        self.pause("report")
        self.assertEqual(self.wake(),"completed")
        self.assertIn("receipt",self.actions)
        self.assertEqual([m["text"] for m in self.f.delivered],[agent_app_turn._OUTCOMES["private"]])
        self.assertEqual(self.f.model.call_count,4)
        self.assertEqual(len(self.f.app_calls),1)

    def test_replacing_grant_does_not_release_interrupted_paid_app_form(self):
        import os
        from unittest.mock import patch
        from studio import agent_inference as ai, agent_local, cloud_usage

        agent, route = self.f.agent, "openai:small"
        self.enterContext(patch.dict(os.environ, TEST_MAIL_MODEL="synthetic-local-fixture-only"))

        def grant(payer):
            with agent.store(write=True) as db:
                ai.grant(db, agent.actor, route=route, payer=payer, private=True, calls=10,
                         key_env="TEST_MAIL_MODEL", input_rate=5, output_rate=5, budget_micros=100000)

        def priced(*args, **kwargs):
            turn, usage = self.model(*args, **kwargs)
            return turn, cloud_usage.Usage(usage, {}, cost_micros=10)

        grant("first")
        agent.prefer(route, effort="low")
        self.f.model.side_effect = priced
        self.assertEqual([self.wake(), self.wake()], ["ready", "ready"])
        self.f.model.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.wake()
        self.assertIn("call_app", {f["name"] for f in self.f.model.call_args.kwargs["functions"]})
        self.assertEqual(self.wake(), "unknown")
        grant("replacement")
        for _ in range(2):
            self.assertEqual(mail.idle(Agent(agent.path), self.send, mail_tools=True,
                                       apps=True, distinguish_wait=True), "held")
        with agent.store() as db:
            self.assertEqual(ai._window(db, "first", agent_local.now())[2], 1)
        self.assertEqual((self.f.model.call_count, self.f.app_calls, self.f.delivered), (3, [], []))
