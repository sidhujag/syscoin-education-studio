"""An owner message to a cold independent worker, a real server offer and signed results."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_cloud, agent_hiring, agent_inference, agent_models, agent_placement
from studio import org_store, org_team_plan
from tests import strict_schema
from tests.native_mail_fixture import native_mail_fixture
from tests.native_work_fixture import actual_functions
from tests import test_agent_host as hosts, test_agent_hiring as team
from tests.independent_fixtures import place


class Resources(TestCase):
    def setUp(self):
        h = self.h = hosts.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.f = f = h.f
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route="llama:personal",calls=40,private=True)
        f.agent.prefer("llama:personal")
        self.model = self.enterContext(patch.object(agent_models,"complete",side_effect=self.model_answer))
        self.method = "capacity"
        self.args = {}
        self.result = "I checked the result."
        self.requests = []
        self.calls = []
        # Trace both decision prompts and the local signed report. model.call_count
        # counts only inference, so a receipt must not consume another call.
        from studio import agent_resource_turn
        confirmed = agent_resource_turn._confirmed
        def record(outcome):
            self.calls.append(dict(receipt=outcome, local=True))
            return confirmed(outcome)
        self.enterContext(patch.object(agent_resource_turn, "_confirmed", record))
        self.placement = None
        self.read = ""
        self.selector = ""
        self.intermediate_text=""

    def model_answer(self, route, prompt, *args, **kw):
        body = json.loads(prompt)
        self.calls.append(body)
        if "applications" in body:
            # Separate placement adapter; the owner resource turn is native.
            response = dict(placements=self.placement(body["applications"]))
            if kw["schema"]:
                strict_schema.check(kw["schema"])
                return json.dumps(response),(60,35)
            from tests.native_work_fixture import native_fixture
            return native_fixture((json.dumps(response),(60,35)),kw)
        self.assertIsNone(kw["schema"])
        for function in agent_models.strict_functions(kw.get("functions",())):
            strict_schema.check(function["parameters"])
        if "resources" in body:
            method=next(row for row in body["resources"] if row["method"]==self.method)
            arguments=self.args if isinstance(self.args,str) else json.dumps(self.args or {})
            return agent_models.NativeTurn(self.intermediate_text,dict(id="resource-operation",name="use_resource",
                arguments=dict(choice=method["key"],purpose="Coordinate the release.",arguments_json=arguments))),(60,35)
        if "receipt" in body:
            return (agent_models.NativeTurn(self.result) if actual_functions(kw) else self.result),(60,35)
        action,text=(self.read,"") if self.read and "lookup" not in body else ("resources",self.selector)
        return native_mail_fixture((json.dumps(dict(action=action,text=text)),(60,35)),kw)

    def ask(self, text):
        with self.f.db() as db:
            return org_store.event(db,team.NOW,"owner","message","Studio question",text,
                                   peer="coordinator",notify=True)

    def wake(self, *, send=None, allow=True):
        fleet = agent_cloud.Fleet(self.f.personal,self.f.key)
        return fleet.tick([team.PARENT],peers={team.PARENT:send or self.h.send},mail_tools=True,
                          owner_resources=allow)[team.PARENT]

    def answers(self):
        with self.f.db() as db:
            return [r[0] for r in db.execute("SELECT body FROM org_events WHERE member_id='coordinator' "
                                             "AND kind='progress' AND reply_to IS NOT NULL ORDER BY id")]

    def test_new_local_source_in_private_decisions_not_service_arguments_and_stale_reply_held(self):
        from tests.received_speech_fixture import received,SPEECH
        self.h.sweep()
        self.f.agent.memory(enabled=True)
        self.ask("How much capacity can we use?")
        self.assertEqual(self.wake(),"ready")
        source=received(self.f.agent)
        self.assertEqual(self.wake(),"waiting")
        self.assertIn(SPEECH,str(self.calls[-1]["your_memory"]))
        self.assertNotIn(SPEECH,str(self.f.sent))
        self.assertEqual(self.h.sweep(),"completed")
        original=agent_inference.infer
        def infer(*args,**kwargs):
            result=original(*args,**kwargs)
            if kwargs["request_id"].startswith("mail-result-"):
                self.assertIn(SPEECH,str(self.calls[-1]))
                self.f.agent.consume_observations([source],retain=False)
            return result
        with patch.object(agent_inference,"infer",side_effect=infer):
            self.assertEqual(self.wake(),"held")
        self.assertEqual(self.answers(),[])
        self.assertEqual(self.model.call_count,3)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)
        with self.f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)

    def test_native_resource_own_text_is_private_continuation_not_operation_input(self):
        self.assertEqual(self.h.sweep(),"idle")
        self.intermediate_text=prose="I'll check the available capacity before reporting."
        self.ask("Can we take on a few more people?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        prior=self.calls[-1]["previous_action_text"]
        self.assertTrue(prior["source_id"].startswith("model:mail-"))
        self.assertEqual(prior,dict(speaker="you",basis="your past words only",text=prose,source_id=prior["source_id"]))
        self.assertEqual(str(self.calls[-1]).count(prose),1)
        self.assertNotIn(prose,str(self.f.sent))
        self.assertEqual(self.answers(),[self.result])
        self.assertTrue(any(row.get("source_kind")=="authored_text" and prose in row["text"]
                           for row in self.f.agent.history("available capacity")["personal"]["items"]))

    def _forget_during_connection(self, *, keep_other):
        from studio import agent_local, agent_memory, agent_observation_turn
        from studio.agent import Agent

        self.assertEqual(self.h.sweep(), "idle")
        self.f.agent.memory(enabled=True)
        if keep_other:
            with self.f.agent.store(write=True) as db:
                self.assertTrue(agent_memory._remember(db, "independent", "personal",
                    dict(topic="Available capacity", insight="Check the current roster first.",
                         importance=2, summary="", parents=[], origins={}), agent_local.now()))
        event = self.ask("How much capacity is still available?")
        prepared = []

        def model(route, prompt, **kw):
            body = json.loads(prompt)
            if "resources" in body:
                reminders = body["your_memory"]["reminders"]
                fields = actual_functions(kw)["remember_reflection"]["properties"]
                prepared.append(([r["number"] for r in reminders], fields))
                if len(prepared) == 1:
                    worker = Agent(self.f.agent.path)
                    with worker.store() as db:
                        ident = next(r["id"] for r in agent_observation_turn.iter_observations(
                            db, worker, ["studio_chat"]) if r["source_id"] == event)
                    worker.consume_observations([ident], retain=False)
            kw["before_post"]()
            if "resources" in body or "receipt" in body:
                return self.model_answer(route, prompt, **kw)
            fields = actual_functions(kw)["remember_reflection"]["properties"]
            draft = dict(topic="Available capacity", insight="Take a fresh measurement.",
                         importance="high", summary="", feeling="", performance=None, used=[], replaces=0)
            calls = (dict(id="list", name="list_resources", arguments={}),
                     dict(id="learn", name="remember_reflection", arguments={k:draft[k] for k in fields}))
            return agent_models.NativeTurn("I will check.", calls), (60, 35)

        self.model.side_effect = model
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        original, rebuilt = prepared
        visible, fields = rebuilt
        self.assertEqual(original[0], [1, 2] if keep_other else [1])
        self.assertEqual(visible, [2] if keep_other else [])
        self.assertEqual(fields.get("used", {}).get("items", {}).get("enum", []), visible)
        self.assertEqual(fields.get("replaces", {}).get("enum"), [0, 2] if keep_other else None)
        self.assertEqual("used" in fields, keep_other)
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), [self.result])

    def test_rebuilt_request_preserves_the_surviving_reminder_number(self):
        self._forget_during_connection(keep_other=True)

    def test_rebuilt_request_omits_empty_reminder_choices(self):
        self._forget_during_connection(keep_other=False)

    def test_current_capacity_reply_across_cold_starts(self):
        self.assertEqual(self.h.sweep(),"idle")
        self.ask("Can we take on a few more people?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.calls[-1]["receipt"]["response"]["remaining"],2)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.answers(),[self.result])
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)

    def observe_running(self, *, lost):
        start = team.NOW
        self.enterContext(patch.object(team, "NOW", start))
        self.h.second_host()
        self.assertEqual(self.h.sweep(),"idle")
        self.ask("How many worker slots are available?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(send=self.drop_submit(after=True) if lost else None),"waiting")

        def send(packet):
            action = packet["data"].get("action")
            if action=="host_check":
                team.NOW=start+179
            if action=="host_finish":
                for second in (180,181):
                    team.NOW=start+second
                    self.assertEqual(self.wake(),"waiting")
                    self.assertFalse(self.answers())
                team.NOW=start+182
            return self.h.send(packet)

        send.studio_origin=self.h.cfg.origin
        self.assertEqual(self.h.sweep(send=send),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.calls[-1]["receipt"]["response"]["remaining"],2)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.answers(),[self.result])
        self.assertEqual(len(self.calls),3)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)

    def test_pending_read_during_expiry_keeps_the_owner_answer_open(self):
        self.observe_running(lost=False)

    def test_exact_retry_during_expiry_keeps_the_owner_answer_open(self):
        self.observe_running(lost=True)

    def test_partial_launch_after_lost_second_invitation_is_reported_per_person(self):
        from studio import org_arrivals
        self.enterContext(patch.object(team, "NOW", team.NOW))
        self.h.sweep()
        self.method = "launch_workers"
        self.args = {"people":[hosts.PROFILE, team.OTHER]}
        self.ask("Invite two workers and tell me what happened to each.")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        def lose(packet):
            answer = self.h.send(packet)
            if packet["data"].get("action") == "fulfill" and packet["data"]["index"] == 1:
                raise TimeoutError
            return answer
        lose.studio_origin = self.h.cfg.origin
        self.assertEqual(self.h.sweep(send=lose), "held")
        team.NOW += org_arrivals.TTL + 1
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.wake(), "completed")
        receipt = self.calls[-1]["receipt"]
        self.assertIn("partial", receipt["summary"].lower())
        person, expired = receipt["response"]["people"]
        self.assertEqual(person["name"], hosts.PROFILE["name"])
        self.assertIn("application", person)
        self.assertEqual(expired, {"name":team.OTHER["name"],"state":"expired"})
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.answers(), [f"Request {receipt['job']}\n{person['name']} — application "
                                          f"#{person['application']} recorded\n{expired['name']} — invitation expired"])
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(len(self.calls), 3)

    def test_pre_upgrade_success_without_an_answer_is_reported_as_withheld(self):
        self.h.second_host()
        self.h.sweep()
        self.method="launch_workers"
        self.args={"people":[hosts.PROFILE]}
        self.ask("Start one worker.")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.h.sweep(),"completed")
        with self.f.db() as db:
            # Older versions kept the digest but dropped the response on expiry.
            self.assertEqual(db.execute("""UPDATE org_peer_host_jobs SET response=NULL
                WHERE state='succeeded' AND outcome IS NOT NULL""").rowcount,1)
        self.assertEqual(self.wake(),"completed")
        receipt=self.calls[-1]["receipt"]
        self.assertEqual(receipt["state"],"withheld")
        self.assertIn("succeeded",receipt["summary"])
        self.assertNotIn("response",receipt)
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(self.answers(), [receipt["summary"]])
        self.assertEqual(self.wake(),"idle")
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0],1)

    def test_failed_launch_never_promises_that_a_worker_joined(self):
        self.h.second_host()
        self.h.sweep()
        self.method = "launch_workers"
        self.args = {"people": [hosts.PROFILE, team.OTHER]}
        self.result = "Both workers joined the team."
        self.ask("Invite both reviewers.")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        def lose(packet):
            if packet["data"].get("action") == "fulfill":
                raise TimeoutError
            return self.h.send(packet)
        lose.studio_origin = self.h.cfg.origin
        self.assertEqual(self.h.sweep(send=lose), "held")
        with self.f.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.assertEqual(self.h.sweep(), "failed")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)
        reply, = self.answers()
        self.assertIn("failed", reply)
        self.assertNotIn("joined", reply)

    def test_lost_access_after_host_launch_cannot_fabricate_a_success(self):
        self.h.second_host()
        self.h.sweep()
        self.method = "launch_workers"
        self.args = {"people": [hosts.PROFILE, team.OTHER]}
        self.result = "Both workers joined the team."
        self.ask("Invite both reviewers.")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.h.sweep(), "completed")
        self.h.cfg = self.f.load(parent="provider", audience=[])
        self.h.sweep()
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)
        reply, = self.answers()
        self.assertIn("couldn't confirm", reply)
        self.assertNotIn("joined", reply)
        self.assertNotIn("application #", reply)
        self.assertEqual(sum(r["data"].get("action") == "host_request" for r in self.f.sent), 1)

    def test_changed_outcome_after_interrupted_delivery_frees_the_next_message(self):
        from studio.agent_store import digest
        self.h.second_host()
        self.h.sweep()
        self.method = "launch_workers"
        self.args = {"people": [hosts.PROFILE, team.OTHER]}
        event = self.ask("Invite both reviewers.")
        self.assertEqual([self.wake(), self.wake(), self.h.sweep()], ["ready", "waiting", "completed"])
        attempts = []

        def interrupt(packet):
            if packet["action"] == "deliver":
                attempts.append(packet["data"])
                raise TimeoutError("reply lost")
            return self.h.send(packet)

        interrupt.studio_origin = self.h.cfg.origin
        self.assertEqual(self.wake(send=interrupt), "check slot")
        original, = attempts
        self.assertIn("application #", original["body"])
        self.h.cfg = self.f.load(parent="provider", audience=[])
        self.h.sweep()
        self.assertEqual(self.wake(), "held")
        self.ask("Which month follows March?")
        self.model.side_effect = None
        self.model.return_value = agent_models.NativeTurn("April."), (38, 4)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), ["April."])
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(sum(r["data"].get("action") == "host_request" for r in self.f.sent), 1)
        with self.f.agent.store() as db:
            row = db.execute("SELECT checksum,reply FROM arrival_outgoing WHERE event=?", (event,)).fetchone()
            self.assertEqual(tuple(row), (digest(original), None))

    def test_queued_invitations_and_screened_names_reach_owner_once_without_reinference(self):
        self.h.second_host()
        self.h.cfg = self.f.load(team.EMAIL, parent=self.h.cfg.parent, max_agents=2,
                                 audience=list(self.h.cfg.audience))
        self.assertEqual(self.h.sweep(), "idle")
        self.method = "launch_workers"
        self.args = {"people": [dict(hosts.PROFILE, name="Faith Lane"), dict(team.OTHER, name="Pin Chen")]}
        self.ask("Invite both reviewers and tell me what happened.")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)
        reply, = self.answers()
        self.assertIn("Invitation queued — 1, 2", reply)
        self.assertNotIn("Faith Lane", reply)
        self.assertNotIn("Pin Chen", reply)

    def test_launch_report_includes_late_positions_and_never_uses_unmatched_host_text(self):
        from studio.agent_shared import _launch_report
        people = [dict(hosts.PROFILE, name=f"Team member {n}") for n in range(1, 100)]
        data = dict(people=[dict(name=p["name"], application=i) for i, p in enumerate(people, 1)])
        data["people"][-1] = dict(name=people[-1]["name"], state="expired")
        text = _launch_report(4, dict(people=people), data)
        self.assertLessEqual(len(text), 1200)
        self.assertIn("Invitation expired — 99", text)
        self.assertIn(", ".join(map(str, range(1, 99))), text)
        data["people"].reverse()
        self.assertIn("couldn't confirm", _launch_report(4, dict(people=people), data))
        data["people"] = [dict(name=people[0]["name"], state="Both people joined.")]
        self.assertNotIn("joined", _launch_report(4, dict(people=people[:1]), data))

    def test_read_then_discover_then_act_keeps_private_input_out_of_the_request(self):
        self.h.sweep()
        secret = "Use Cedar shorthand for the private summary."
        self.f.agent.memory(enabled=True,profile="Be precise.",core=[self.f.agent.remember(secret)])
        self.read = "worklog"
        self.ask("Check our work and the worker capacity we can use.")
        self.assertEqual(self.wake(),"ready")
        self.assertIn(secret, str(self.calls[0]))
        self.assertEqual(self.wake(),"ready")
        self.assertIn(secret, str(self.calls[1]))
        self.assertEqual(self.calls[1]["lookup"],{"action":"worklog"})
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(self.calls),3)
        self.assertNotIn("lookup",self.calls[2])
        self.assertIn(secret,str(self.calls[2]["your_memory"]))
        self.assertNotIn(secret,str({k:v for k,v in self.calls[2].items() if k!="your_memory"}))
        submitted = [r["data"] for r in self.f.sent if r["data"].get("action")=="host_request"]
        self.assertEqual(len(submitted),1)
        self.assertNotIn(secret,str(submitted))
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.calls[3]["receipt"]["response"]["remaining"],2)
        self.assertIn(secret,str(self.calls[3]))
        self.assertNotIn(secret,str(self.f.sent))
        self.assertEqual(self.answers(),[self.result])
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(len(self.calls),4)

    def test_unnecessary_selector_for_a_resource_list_is_never_used(self):
        self.h.sweep()
        self.selector=dict(query="test selector", person="a member", direction="both",group="",limit=10,before=0)
        self.ask("What capacity do we have?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertNotIn("test selector",str(self.calls[-1]))
        self.assertNotIn("test selector",str(self.f.sent))
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.answers(),[self.result])

    def drop_submit(self, *, after, receipts=False):
        def drop(packet):
            if packet["data"].get("action") == "host_request" or (
                    receipts and packet["data"].get("action") == "host_result"):
                if after:
                    self.h.send(packet)
                raise TimeoutError()
            return self.h.send(packet)
        drop.studio_origin=self.h.cfg.origin
        return drop

    def test_lost_request_and_committed_but_lost_response_recover_the_exact_operation(self):
        self.h.sweep()
        self.ask("Can we add people?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(send=self.drop_submit(after=False)),"waiting")
        self.assertEqual(self.h.sweep(),"idle")
        self.assertEqual(self.wake(send=self.drop_submit(after=True)),"waiting")
        self.assertEqual(self.h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.answers(),[self.result])
        submitted = [r["data"] for r in self.f.sent if r["data"].get("action")=="host_request"]
        self.assertEqual(len(submitted),1)
        receipts=[r["data"] for r in self.f.sent if r["data"].get("action")=="host_result"]
        self.assertEqual(len(receipts),2)
        self.assertTrue(all(r["operation"]==submitted[0]["operation"] for r in receipts))
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(len(self.calls),3)

    def test_permanent_loss_stops_without_claiming_delivery(self):
        self.h.sweep()
        self.ask("Can we add people?")
        self.assertEqual(self.wake(),"ready")
        for expected in ("waiting","waiting","unknown"):
            self.assertEqual(self.wake(send=self.drop_submit(after=True,receipts=True)),expected)
        self.assertEqual(self.answers(),[])
        self.assertEqual(len(self.calls),2)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)

    def test_excess_arguments_report_failure_without_a_server_request(self):
        self.h.sweep()
        self.method = "launch_workers"
        self.args = {"people":[dict(name="Lou", role="Builder",region="Local",
                                    qualifications="New", introduction="x"*1190)]*19}
        self.ask("Set up the team.")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"completed")
        self.assertIn("22,000",self.answers()[0])
        self.assertFalse([r for r in self.f.sent if r["data"].get("action")=="host_request"])

    def _reopen_rejected_operation(self, words):
        from studio import agent_arrival, agent_resource_turn
        from studio.agent import Agent
        self.h.sweep()
        self.intermediate_text = words
        self.method = "launch_workers"
        self.args = {"people":[{"introduction":"x"*1190}]*19}
        self.ask("Set up the team.")
        self.assertEqual(self.wake(),"ready")
        advance = agent_resource_turn.advance
        captured = []
        def interrupt(agent, transport, task, choice, options, request, **kwargs):
            captured.append((request,advance(agent,transport,task,choice,options,request,**kwargs)))
            raise agent_arrival.Superseded()
        with patch.object(agent_resource_turn,"advance",interrupt):
            self.assertEqual(self.wake(),"busy")
        (request,notice), = captured
        self.assertIn("22,000",notice["text"])
        reopened = Agent(self.f.agent.path)
        with reopened.store() as db:
            receipt = agent_inference.receipt(db,reopened.actor,request)
        self.assertEqual(receipt["text"],words)
        self.assertNotIn("x"*1190,str(receipt))
        history = reopened.open_observations(["model:"+request])
        self.assertNotIn("22,000",str(history))
        if words:
            self.assertIn(words,str(history))
        calls = self.model.call_count
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.model.call_count,calls)
        self.assertEqual(self.answers(),["Request not submitted. Inputs exceeded 22,000 bytes."])
        self.assertEqual(self.answers(),[notice["text"]])
        sent, = Agent(reopened.path).history("22,000")["personal"]["items"]
        self.assertEqual((sent["source"],sent["direction"],sent["audience"]),
                         ("studio_chat","outgoing","direct"))
        self.assertEqual(sent["text"].splitlines()[-1],notice["text"])
        self.assertFalse([r for r in self.f.sent if r["data"].get("action")=="host_request"])

    def test_rejected_operation_without_words_does_not_invent_own_text(self):
        self._reopen_rejected_operation("")

    def test_rejected_operation_preserves_own_words_across_restart(self):
        self._reopen_rejected_operation("I am checking the current draft.")

    def test_role_planning_without_starting_anyone(self):
        self.ask("I am thinking of adding a lab, put that in the plan for later.")
        self.method = "plan_departments"
        self.args = dict(departments=[dict(name="Applied ecology",purpose="Compare soil samples")])
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.wake(),"completed")
        with self.f.db() as db:
            self.assertEqual(org_team_plan.planned(db),self.args["departments"])
        self.assertEqual(self.answers(),[self.result])
        self.assertEqual(self.wake(),"idle")

    def test_operator_removes_access_during_choice(self):
        self.h.sweep()
        self.ask("Check worker capacity.")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(allow=False),"held")
        self.assertEqual(len(self.calls),1)
        self.assertFalse([r for r in self.f.sent if r["data"].get("action")=="host_request"])

    def form(self, departments, counts):
        h,f = self.h,self.f
        h.cfg = f.load(max_agents=25)
        h.sweep()
        agent_placement.approve(f.agent,operation="onboarding",objective="Verify the build",
                                calls=10,transport=h.send,review=True)
        self.assertEqual(self.wake(),"idle")
        people = []
        teams = {}
        for i,(department,staff) in enumerate(zip(departments,counts)):
            for j in range(staff+int(bool(department))):
                name = f"Person {i+1} of group {j+1}"
                entry = dict(name=name,role="Lead" if j==0 and department else "Contributor",
                             region="Remote",qualifications="Review evidence",
                             introduction="Interested in " + (department or "the shared objective"))
                people.append(entry)
                teams[name] = (department,entry["role"])
        def chart(rows):
            self.assertEqual(len(rows),len(people))
            leaders = {teams[p["name"]][0]:p["application"] for p in rows if p["role"]=="Lead"}
            return [place(p["application"],
                          "founder" if p["role"]=="Lead" or not (d:=teams[p["name"]][0]) else leaders[d],
                          teams[p["name"]][0] or "studio","manager" if p["role"]=="Lead" else "staff",
                          p["role"]) for p in rows]
        self.placement = chart
        self.ask("Bring people in using our agent template. Choose the names and how they fit.")
        self.method = "launch_workers"
        self.args = dict(people=people)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertIn("personal insight",self.calls[-1]["agent_template"])
        self.assertEqual(h.sweep(),"completed")
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(len(self.calls[-1]["receipt"]["response"]["people"]),len(people))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(h.sweep(),"idle")
        self.assertEqual(agent_hiring.run_team(h.fleet,h.cfg,transport=h.send),["placed"]*len(people))
        self.assertEqual(len(self.calls),4)
        self.assertEqual(self.model.call_count,3)
        for person in people:
            self.assertIn(person["name"] + " — application #", self.answers()[0])
        with f.db() as db:
            data = list(db.execute("SELECT * FROM org_members WHERE active=1 AND id!='coordinator'"))
            self.assertEqual(len(data),len(people))
            for row in data:
                sector,role = teams[row["name"]]
                self.assertEqual(row["sector"],sector or "studio")
                if role=="Lead" or not sector:
                    self.assertEqual(row["parent_id"],"coordinator")
                else:
                    self.assertTrue(any(m["id"]==row["parent_id"] and m["sector"]==sector and
                                        m["rank"]=="manager" for m in data))

    def test_four_teams_three_reports_per_lead(self):
        self.form(["Movement","Stories","Repair","Testing"],[3,3,3,3])

    def test_flat_team(self):
        self.form([""],[2])

    def test_different_sizes(self):
        self.form(["Regional services","Mobile"],[1,4])

    def test_large_authorized_menu_stays_bounded_and_selects_relevant_owner_resource(self):
        from studio import sdk,org_arrivals,agent_arrival,agent_shared,agent_store
        from tests.test_agent_arrival import PROFILE
        providers=[]
        for index in range(5):
            with self.f.db() as db:
                token=org_arrivals.invite(db,team.NOW,batch=self.f.batch)
            candidate=sdk.Client.create(self.f.root/f"catalog-{index}",self.h.send)
            self.assertEqual(candidate.join(token,dict(PROFILE,name=f"Catalogue {index}"))["state"],"submitted")
            providers.append(candidate)
        self.f.place()
        audience=[agent_arrival.public_key(self.f.agent)]
        for index,candidate in enumerate(providers):
            methods=[dict(name=f"other-{j:02d}",description="𠮷"*240) for j in range(16)]
            if index==4:
                methods[-1]=dict(name="capacity",description="Report available worker capacity.")
            offer=candidate.work.resource(dict(action="host_offer",label=f"Host {index}",
                audience=audience,methods=methods,version="a"*64))
        entries=agent_shared.menu(self.f.agent,self.h.send,public=False,owner=True)
        self.assertGreater(len(agent_store.encode(entries).encode()),63000)
        self.assertEqual(entries,agent_shared.fit_menu(entries,100000,query="capacity"))
        self.ask("How much capacity can we use?")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        prompt=self.calls[-1]
        self.assertLessEqual(len(agent_store.encode(prompt).encode()),63000)
        count=prompt["resource_inventory"]
        self.assertEqual(count["shown"],len(prompt["resources"]))
        self.assertEqual(count["available"],len(entries))
        self.assertLess(count["shown"],count["available"])
        match,=[x for x in prompt["resources"] if x["method"]=="capacity"]
        self.assertEqual(match["server"],"Host 4")
        self.assertTrue(all(x in entries for x in prompt["resources"]))
        selected=providers[-1].work
        job,=selected.resource(dict(action="host_pull",host=offer["host"]))["jobs"]
        self.assertEqual(job["method"],"capacity")
        key=dict(host=offer["host"],id=job["id"])
        self.assertTrue(selected.resource(dict(action="host_check",**key))["current"])
        selected.resource(dict(action="host_finish",**key,state="succeeded",response={"remaining":7}))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.answers(),[self.result])
        self.assertEqual(self.model.call_count,3)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],1)
