"""From a signed owner message to an independently chosen app. All services are local fixtures."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
import time
from unittest import TestCase
from unittest.mock import patch

from studio import agent_app_turn, agent_apps, agent_arrival, agent_cloud, agent_inference, agent_models, agent_worker
from studio import agent_local, agent_mail_archive, app_mcp, app_native, client_dialogue, org_apps, org_store, organization
from tests import strict_schema
from tests.native_mail_fixture import native_mail_fixture
from tests.native_work_fixture import actual_functions
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_apps, test_agent_mail_archive


def guided(team, app_id, question):
    """Sign native tool calls for a pending private owner question."""
    event = team.owner("message", member_id="coordinator", body=question)["event_id"]
    inbox = agent_arrival.call(team.agent, "poll", {}, team.send)["result"]
    message = next(m for m in inbox["messages"] if m["id"] == event)
    sdk = agent_apps.Client(team.agent, team.send, owner_dm=message)
    app = next(a for a in sdk.catalog()["items"] if a["id"] == app_id)

    def read(name, **args):
        item = next(i for i in sdk.tools(app)["items"] if i["name"] == name)
        tool = sdk.describe(app, item)
        request = agent_apps.request_id()
        reply = sdk.call(app, tool, args, request_id=request)
        assert reply["state"] == "succeeded"
        return dict(app=app_id, revision=app["revision"], request_id=request, approval=tool["approval"])
    return sdk, read


class AppTurn(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self, test_agent_apps.SignedApps())
        self.agent = f.agent
        self.hub()
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route="llama:personal", private=True, calls=50)
        self.agent.prefer("llama:personal")
        self.app, self.tool = f.choose()
        self.inputs, self.prompts, self.schemas = [], [], []
        self.intermediate_text=""
        self.enterContext(patch.object(agent_models, "complete", side_effect=self.model))
        self.f.sent.clear()

    def hub(self):
        f = self.f
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(f.config, native=app_native.registry())

    def model(self, route, prompt, **options):
        data = json.loads(prompt)
        self.prompts.append(data)
        functions=actual_functions(options)
        self.assertIsNone(options["schema"])
        for schema in functions.values():
            strict_schema.check(schema)
        self.schemas.append(functions)
        action, text = self.inputs.pop(0)
        if callable(action):
            action = action(data)
        elif ":" in action:
            prefix, _, target = action.partition(":")
            action, = [k for k, row in data["choices"].items() if k.startswith(prefix + ":")
                       and target in (row.get("app"), row.get("operation"), row.get("target"))]
        if options["instructions"].startswith("Reply naturally to the current sender"):
            return native_mail_fixture((json.dumps(dict(action=action,text=text)),(32,11)),options)
        if action=="answer":
            return agent_models.NativeTurn(text),(32,11)
        if action=="remember":
            spec=functions["remember_reflection"]["properties"]
            reflection=dict(topic="Build",insight="Check the matching app again for current information.",
                summary="",importance="normal",feeling="",performance=None,used=[],replaces=0)
            return agent_models.NativeTurn(text,dict(id="app-memory",name="remember_reflection",
                arguments={k:reflection[k] for k in spec})),(32,11)
        if action=="call":
            name,args="call_app",dict(arguments_json=text)
        else:
            name,args="select_app_operation",dict(choice=action,query=text)
        prose,self.intermediate_text=self.intermediate_text,""
        return agent_models.NativeTurn(prose,dict(id="app-operation",name=name,arguments=args)),(32,11)

    def ask(self, body="What does build_status say about build 735?"):
        with org_store.database(self.f.path) as db:
            version = org_store.settings(db)["version"]
        return organization.act(self.f.service.swarm, dict(action="message", member_id=self.f.client.member,
            body=body, version=version, request_id=agent_apps.request_id()), now=int(time.time()))["event_id"]

    def start(self, *, remember=False, browse=False):
        self.ask()
        self.inputs = [("apps", "" if browse else "build_status")]
        if browse:
            self.inputs.append(("open:forge", ""))
        self.inputs.extend([("inspect:build_status", ""), ("call", '{"build":"735"}'),
                            ("remember" if remember else "answer", "The check passed.")])

    def wake(self, *, send=None, enabled=True):
        fleet = agent_cloud.Fleet(None, None)
        fleet.slot = lambda _: self.agent.path
        return fleet.tick(["test"], mail_tools=True, apps=enabled, peers={"test": send or self.f.exchange})["test"]

    def ready(self, count):
        for _ in range(count):
            self.assertEqual(self.wake(), "ready")

    def actions(self):
        return [m["data"]["action"] for m in self.f.sent if m["action"] == "apps"]

    def answers(self):
        with org_store.database(self.f.path) as db:
            return [r[0] for r in db.execute("SELECT body FROM org_events WHERE member_id=%s AND kind='progress'"
                                            " AND reply_to IS NOT NULL ORDER BY id", (self.f.client.member,))]

    def test_report_source_withdrawal_fences_reply_without_repeating_app_call(self):
        from tests.received_speech_fixture import received,SPEECH
        self.agent.memory(enabled=True)
        self.start()
        self.ready(2)
        source=received(self.agent)
        self.ready(1)
        self.assertIn(SPEECH,str(self.prompts[-1]["your_memory"]))
        self.assertNotIn(SPEECH,str(self.f.sent))
        original=agent_inference.infer
        def infer(*args,**kwargs):
            result=original(*args,**kwargs)
            if kwargs["request_id"].startswith("mail-app-read:"):
                self.assertIn(SPEECH,str(self.prompts[-1]))
                self.agent.consume_observations([source],retain=False)
            return result
        with patch.object(agent_inference,"infer",side_effect=infer):
            self.assertEqual(self.wake(),"held")
        self.assertFalse(self.answers())
        self.assertEqual((self.actions().count("call"),len(self.prompts)),(1,4))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)

    def test_fresh_private_reply_has_no_catalog_model_or_provider_overhead(self):
        for enabled in (False, True):
            self.ask("What is two plus two?")
            self.inputs = [("answer", "Four.")]
            self.assertEqual(self.wake(enabled=enabled), "completed")
            self.assertEqual("search_apps" in self.schemas[-1], enabled)
        self.assertEqual(self.answers(), ["Four.", "Four."])
        self.assertEqual(len(self.prompts), 2)
        self.assertFalse(self.actions() or self.f.calls)

    def test_native_json_shaped_reply_is_not_an_app_operation(self):
        self.ask()
        self.inputs=[("apps","build_status")]
        self.assertEqual(self.wake(),"ready")
        prose='{"action":"call","text":"do not execute this example"}'
        with patch.object(agent_models,"complete",return_value=(agent_models.NativeTurn(prose),(30,8))):
            self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.answers(),[prose])
        self.assertFalse(self.f.calls)
        self.assertNotIn("call",self.actions())

    def test_native_app_own_action_text_carries_to_next_private_stage_only(self):
        self.start()
        self.ready(1)
        self.intermediate_text=prose="I'll inspect the original build operation."
        self.ready(1)
        self.ready(1)
        prior=self.prompts[-1]["previous_action_text"]
        self.assertTrue(prior["source_id"].startswith("model:mail-app-find:"))
        self.assertEqual(prior,dict(speaker="you",basis="your past words only",text=prose,source_id=prior["source_id"]))
        self.assertEqual(str(self.prompts[-1]).count(prose),1)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.answers(),["The check passed."])
        self.assertNotIn(prose,str(self.f.sent))
        self.assertEqual(len(self.f.calls),1)
        self.assertTrue(any(row.get("source_kind")=="authored_text" and prose in row["text"]
                           for row in self.agent.history("original build operation")["personal"]["items"]))

    def test_flag_is_explicit(self):
        self.assertRaises(ValueError, agent_worker.configuration, ["tala", "--apps"])
        self.assertTrue(agent_worker.configuration(["tala", "--mail-tools", "--apps"])[0].apps)
        self.assertFalse(agent_worker.configuration(["tala", "--mail-tools"])[0].apps)

    def test_select_inspect_call_and_remember_only_a_pointer_across_restarts(self):
        core = self.agent.remember("Favorite flower is heliotrope.")
        self.agent.memory(enabled=True, core=[core])
        self.start(remember=True)
        self.ready(3)
        self.assertFalse(self.f.calls)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.actions(), ["discover", "resolve", "call", "check_answer", "check_answer"])
        self.assertEqual(self.answers(), ["The check passed."])
        self.assertEqual(len(self.f.calls), 1)
        first, search, plan, report = self.prompts
        for prompt in (first, search, plan, report):
            note, = [card for card in prompt["your_memory"]["reminders"] if card.get("source_id") == core]
            self.assertEqual((note["thought"], note["source_kind"], note["origin"], note["audience"]),
                             ("Favorite flower is heliotrope.", "note", "internal", "agent_private"))
        self.assertNotIn("heliotrope", str([self.f.sent, self.f.calls]))
        self.assertNotIn("inputSchema", str(search))
        self.assertEqual(plan["operation"]["inputSchema"], self.f.tool["inputSchema"])
        self.assertEqual(report["receipt"]["data"]["build"], "735")
        self.assertEqual(plan["app"]["provider"], "QA lab")
        notes = self.agent.reflections()
        self.assertEqual(len(notes), 1)
        content = " ".join(notes[0].get(k, "") for k in ("insight", "topic", "summary"))
        self.assertTrue(content)
        self.assertNotIn("735", content)
        self.assertNotIn("early guess", content)
        # The recorded answer is a link to the exact signed chat event.
        # No intermediate selector, raw app result or second body survives.
        rows = test_agent_mail_archive.runs(self.agent)
        self.assertEqual(len(rows), 4)
        for r in rows[:-1]:
            self.assertFalse(r["text"] or r["proposed"])
        self.assertEqual(rows[-1]["text"], "")
        saved = json.loads(rows[-1]["proposed"])
        self.assertEqual(set(saved), {"own_context", "own_reply", "mail_compacted"})
        self.assertIs(saved["mail_compacted"], True)
        self.assertEqual(set(saved["own_reply"]), {"id", "stamp"})
        with self.agent.store() as db:
            self.assertEqual(agent_mail_archive.reply_words(db, self.agent, saved["own_reply"]),
                             ("The check passed.", True))
            portable = agent_inference.export_state(db, self.agent.actor)["agent_model_runs"]
        self.assertEqual([r["request_id"] for r in portable], [r["request_id"] for r in rows])
        for r in portable:
            self.assertFalse(r["text"] or r["proposed"])
        self.start()
        self.ready(2)
        self.assertTrue(any(x.get("used_before") for x in self.prompts[-1]["choices"].values()))
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(len(self.f.calls), 2)

    def test_browse_from_blank_phrase_preserves_selected_provider_and_id(self):
        self.start(browse=True)
        self.ready(4)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.actions(), ["catalog", "tools", "describe", "call", "check_answer", "check_answer"])
        self.assertEqual(self.prompts[-2]["app"]["id"], "forge")
        self.assertEqual(len(self.f.calls), 1)

    def test_private_phrase_cannot_be_copied_to_directory(self):
        self.ask()
        self.inputs = [("apps", "heliotrope"), ("answer", "Which service?")]
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        self.assertNotIn("heliotrope", str(self.f.sent))
        self.assertEqual(self.actions(), ["catalog"])

    def test_unapproved_change_is_not_a_model_option(self):
        from studio import agent_app_tools
        for item in (dict(effect="change"), dict(effect="read", fresh=True),
                     dict(effect="read", protocol=dict(operation=True))):
            self.assertFalse(agent_app_tools.readable(item))
        self.assertTrue(agent_app_tools.readable({"effect":"read"}))

    def test_native_search_and_exact_continuation_do_not_expose_write_options(self):
        self.ask("Please search Knowledge for the agent startup guide. What comes first?")
        selected = []
        def open_first(data):
            name, detail = next(iter(data["choices"].items()))
            selected.append(data["receipt"]["data"][detail["group"]][detail["row"]]["key"])
            return name
        self.inputs = [("apps", "search Knowledge"), ("inspect:search", ""),
                       ("call", '{"query":"@guides:startup"}'), (open_first, ""),
                       ("answer", "Start with the operator and placement.")]
        self.ready(4)
        self.assertEqual(self.wake(), "completed")
        requests = [r["data"] for r in self.f.sent if r["data"].get("action") == "call"]
        self.assertEqual([r["arguments"]["query"] for r in requests], ["@guides:startup", *selected])
        self.assertEqual(self.prompts[-1]["receipt"]["app"], "studio.knowledge")
        self.assertFalse(self.f.calls)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_app_runs").fetchone()[0], 0)
        with org_store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_sources").fetchone()[0], 0)

    def inventory(self):
        from studio import org_knowledge
        with org_store.database(self.f.path, write=True) as db:
            self.stock, self.other = [org_knowledge.remember(db, sector="studio", kind="note",
                title=title, body=body, source="Inventory desk", shared=True, now=int(time.time()))
                for title, body in (("Cargo lift", "Use the east entrance."), ("Pallets", "Bay six."))]
        self.event = self.ask("Please search Knowledge for Cargo lift. Where can I enter?")
        self.inputs = [("apps", "search Knowledge"), ("inspect:search", ""),
                       ("call", '{"query":"Cargo lift"}'), ("answer", "Use the east entrance.")]
        self.ready(3)

    def withdraw(self, key):
        from studio import org_knowledge
        with org_store.database(self.f.path, write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db, key, now=int(time.time())))

    def test_withdrawn_source_is_checked_before_reporting_without_storing_the_query_or_answer(self):
        self.inventory()
        def changed(req):
            result = self.f.exchange(req)
            if req["data"].get("action") == "call":
                self.assertIn("east entrance", str(result))
                self.withdraw(self.stock)
            return result
        self.assertEqual(self.wake(send=changed), "held")
        self.assertEqual(len(self.prompts), 3)
        self.assertFalse(self.answers())
        with org_store.database(self.f.path) as db:
            row, = db.execute("SELECT event,refs,data FROM org_app_sources s JOIN org_app_results r ON r.id=s.receipt")
            self.assertEqual(row["event"], self.event)
            self.assertIn(f"knowledge:{self.stock}", row["refs"])
            self.assertNotIn("Cargo lift", row["refs"])
            self.assertNotIn("east entrance", row["refs"])
            self.assertEqual(row["data"], "null")

    def test_source_withdrawn_after_precheck_stops_delivery_and_a_cold_retry(self):
        self.inventory()
        def race(req):
            if req["action"] == "deliver":
                self.withdraw(self.stock)
            return self.f.exchange(req)
        self.assertIn(self.wake(send=race), ("held", "check slot"))
        self.assertEqual(self.wake(), "held")
        self.assertFalse(self.answers())
        self.assertEqual((self.actions().count("call"), len(self.prompts)), (1, 4))

    def add_note(self, title):
        from studio import org_knowledge
        with org_store.database(self.f.path, write=True) as db:
            org_knowledge.remember(db, sector="studio", kind="note", title=title,
                body="Park outside.", source="Inventory desk", shared=True, now=int(time.time()))

    def after_empty_search(self, title):
        self.ask("Please search Knowledge for Cedarwood. How many notes match?")
        self.inputs = [("apps", "search Knowledge"), ("inspect:search", ""),
                       ("call", '{"query":"Cedarwood"}'), ("answer", "No matches.")]
        self.ready(3)
        def added(req):
            reply = self.f.exchange(req)
            if req["data"].get("action") == "call":
                self.add_note(title)
            return reply
        return self.wake(send=added)

    def test_new_match_after_empty_search_stops_report(self):
        self.assertEqual(self.after_empty_search("Cedarwood"), "held")
        self.assertEqual(len(self.prompts), 3)
        self.assertFalse(self.answers())
        with org_store.database(self.f.path) as db:
            self.assertNotIn("Cedarwood", db.execute("SELECT refs FROM org_app_sources").fetchone()[0])

    def test_unrelated_addition_preserves_empty_search(self):
        self.assertEqual(self.after_empty_search("Freight"), "completed")
        self.assertEqual(self.answers(), ["No matches."])

    def test_second_match_changes_count_at_delivery_and_on_cold_retry(self):
        self.inventory()
        self.inputs[-1] = ("answer", "One note matches.")
        def added(req):
            if req["action"] == "deliver":
                self.add_note("Cargo lift schedule")
            return self.f.exchange(req)
        self.assertIn(self.wake(send=added), ("held", "check slot"))
        self.assertEqual(self.wake(), "held")
        self.assertFalse(self.answers())
        self.assertEqual((self.actions().count("call"), len(self.prompts)), (1, 4))

    def test_http_transport_conflict_at_delivery_does_not_block_a_later_question(self):
        from types import SimpleNamespace
        self.inventory()

        def changed(req):
            if req["action"] == "deliver":
                self.add_note("Cargo lift schedule")
                error = RuntimeError("Conflict")
                error.response = SimpleNamespace(status_code=409)
                raise error
            return self.f.exchange(req)

        self.assertEqual(self.wake(send=changed), "check slot")
        self.assertEqual(self.wake(), "held")
        self.assertFalse(self.answers())
        self.ask("What is two plus two?")
        self.inputs = [("answer", "Four.")]
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), ["Four."])
        self.assertEqual(self.actions().count("call"), 1)

        def broken(req):
            raise RuntimeError("unexpected")
        with self.assertRaisesRegex(RuntimeError, "unexpected"):
            self.wake(send=broken)

    def test_unrelated_withdrawal_preserves_the_answer_and_the_exact_receipt(self):
        self.inventory()
        def changed(req):
            if req["action"] == "deliver":
                self.withdraw(self.other)
                self.f.exchange(req)
                raise TimeoutError
            return self.f.exchange(req)
        self.assertEqual(self.wake(send=changed), "check slot")
        self.withdraw(self.stock)
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.answers(), ["Use the east entrance."])
        self.assertEqual(self.actions().count("call"), 1)

    def test_only_readable_menu_items_and_a_subscribe_only_app(self):
        self.ask("Please check Tools and Knowledge for me.")
        self.inputs = [("apps", "Tools and Knowledge"), ("answer", "I can search the library.")]
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        operations = {v["operation"] for v in self.prompts[-1]["choices"].values() if "operation" in v}
        self.assertIn("search", operations)
        self.assertFalse(operations & {"claim", "publish_method", "acquire_tool", "release", "withdraw"})
        settings = json.loads(self.f.config.read_text())
        settings["installations"][0]["access"][self.f.access] = dict(subscribe=True)
        self.f.config.write_text(json.dumps(settings))
        app, = self.f.reopen().catalog("forge")["items"]
        self.f.reopen().preferences(app, enabled=True)
        self.ask("Can you follow Forge for me?")
        self.inputs = [("apps", "Forge"), ("follow:forge", "")]
        self.ready(2)
        shown = [k.partition(":")[0] for k, v in self.prompts[-1]["choices"].items() if v["app"] == "forge"]
        self.assertEqual(shown, ["follow"])
        self.assertEqual(self.wake(), "completed")
        self.assertFalse(self.f.calls)

    def test_stale_unfollow_cannot_remove_a_new_subscription(self):
        self.f.client.preferences(self.app, subscribed=True)
        self.ask("Stop following Forge, please.")
        self.inputs = [("apps", ""), ("unfollow:forge", "")]
        self.ready(2)
        self.f.client.preferences(self.app, subscribed=False)
        self.f.client.preferences(self.app, subscribed=True)
        self.assertEqual(self.wake(), "held")
        self.assertTrue(self.f.client.catalog("forge")["items"][0]["subscribed"])
        self.ask("What is two plus two?")
        self.inputs = [("answer", "Four.")]
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), ["Four."])

    def test_next_page_is_an_explicit_choice_and_never_an_unselected_call(self):
        settings = json.loads(self.f.config.read_text())
        forge = settings["installations"][0]
        fillers = [dict(forge, id=f"a{i:02}", name=f"Alternate {i}") for i in range(12)]
        self.f.config.write_text(json.dumps(dict(installations=[*fillers, forge])))
        for item in fillers:
            found = self.f.client.catalog(item["id"])["items"][0]
            self.f.client.preferences(found, enabled=True)
        self.f.sent.clear()
        self.start(browse=True)
        self.inputs.insert(1, ("more", ""))
        self.ready(2)
        self.assertTrue(self.prompts[-1]["more"])
        self.assertEqual(self.actions(), ["catalog"])
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.actions(), ["catalog", "catalog"])
        self.ready(2)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.prompts[-1]["receipt"]["app"], "forge")
        self.assertEqual(len(self.f.calls), 1)
        self.check_delivery(6, 1, 1)

    def test_targeted_discovery_keeps_later_usable_match_after_private_only_first_page(self):
        # The ordinary SDK can discover private operations. The owner turn's
        # page budget covers only choices it can use to answer the question.
        settings = json.loads(self.f.config.read_text())
        forge = settings["installations"][0]
        private = [dict(forge, id=f"private{i:02}", name=f"Private build checker {i}",
                        access={self.f.access: dict(invoke=["build_status"])}) for i in range(12)]
        unrelated = [dict(forge, id=f"manual{i:02}", name=f"Documentation {i}",
                          access={self.f.access: dict(invoke=["read_manual"], present=["read_manual"])})
                     for i in range(36)]
        self.f.config.write_text(json.dumps(dict(installations=[*private, *unrelated, forge])))
        for item in (*private, *unrelated):
            profile = self.f.client.catalog(item["id"])["items"][0]
            self.assertEqual(profile["id"], item["id"])
            self.f.client.preferences(profile, enabled=True)
        event = self.ask()
        messages = agent_arrival.call(self.agent, "poll", {}, self.f.exchange)["result"]["messages"]
        question = next(m for m in messages if m["id"] == event)
        client = agent_apps.Client(self.agent, self.f.exchange, owner_dm=question)
        app_mcp.discovery.reset_mock()
        first = self.f.client.discover("build_status", kinds=["operation", "app"])
        self.assertEqual(len(first["items"]), 12)
        self.assertTrue(all(r["kind"] == "operation" and r["app"].startswith("private") for r in first["items"]))
        self.assertIsNotNone(first["next"])
        guided = client.discover("build_status", kinds=["operation", "app"])
        self.assertTrue(any(r.get("usable") and r["app"] == "forge" for r in guided["items"]))
        self.assertFalse(any(r["app"].startswith("private") for r in guided["items"]))
        self.assertFalse(any(r["id"].startswith("private") for r in client.catalog(filter="enabled")["items"]))
        app_mcp.discovery.assert_not_called()
        self.assertFalse(self.f.calls)
        self.f.sent.clear()
        self.inputs = [("apps", "build_status"), ("inspect:build_status", ""),
                       ("call", '{"build":"735"}'), ("answer", "The check passed.")]
        self.ready(2)
        self.assertEqual(self.actions(), ["discover"])
        self.assertFalse(self.f.calls)
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), ["The check passed."])
        self.assertEqual(self.f.calls, [("build_status", self.tool["version"], {"build": "735"})])

    def test_empty_exhausted_targeted_search_still_offers_the_enabled_directory(self):
        self.ask("Do you have an app for quartzunlistedfixture?")
        self.inputs = [("apps", "quartzunlistedfixture"), ("answer", "I couldn't find that app.")]
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.actions(), ["discover", "catalog"])
        self.assertEqual(self.answers(), ["I couldn't find that app."])
        self.assertFalse(self.f.calls)

    def test_lost_service_result_reopens_exact_receipt_and_lost_delivery_does_not_repeat_it(self):
        self.start()
        self.ready(3)
        def interrupted(request):
            response = self.f.exchange(request)
            if request["action"] == "deliver" or request["data"].get("action") == "call":
                raise TimeoutError
            return response
        self.assertEqual(self.wake(send=interrupted), "check slot")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.answers(), ["The check passed."])
        self.assertEqual(len(self.f.calls), 1)
        self.assertEqual(len(self.prompts), 4)
        action, receipt = [x["data"] for x in self.f.sent if x["action"] == "apps"
                            and x["data"]["action"] in ("call", "receipt")]
        self.assertEqual(action["request_id"], receipt["request_id"])

    def test_no_redispatch_even_when_provider_outcome_is_unknown(self):
        self.start()
        self.ready(3)
        def interrupted(*args, before_call, **kwargs):
            before_call()
            raise TimeoutError
        with patch.object(app_mcp, "invoke", side_effect=interrupted) as provider:
            self.assertEqual(self.wake(), "completed")
            self.assertEqual(self.wake(), "idle")
            self.assertEqual(provider.call_count, 1)
        self.assertIn("couldn't confirm", self.answers()[0])
        self.assertEqual(len(self.prompts), 3)
        self.check_delivery(3, 0, 0)

    def test_failed_app_status_is_delivered_but_does_not_credit_the_model(self):
        from studio.agent import Agent
        self.start()
        self.ready(3)
        def lose_confirmation(request):
            response = self.f.exchange(request)
            if request["action"] == "deliver":
                raise TimeoutError
            return response
        with patch.object(app_mcp, "invoke", side_effect=app_mcp.Rejected("invalid inputs")) as provider:
            self.assertEqual(self.wake(send=lose_confirmation), "check slot")
            self.assertEqual(self.wake(), "idle")
            self.assertEqual(provider.call_count, 1)
        self.assertEqual(self.answers(), [agent_app_turn._OUTCOMES["failed"]])
        self.check_delivery(3, 0, 0)
        archive = self.f.home / "after-refusal.json"
        self.agent.export(archive)
        restored = Agent.restore(self.f.home / "after-refusal", archive)
        with restored.store(write=True) as db:
            agent_inference.grant(db, restored.actor, route="llama:personal", private=True, calls=50)
        self.check_delivery(3, 0, 0, agent=restored)
        with restored.store() as db:
            objective, = db.execute("SELECT objective FROM agent_model_runs LIMIT 1").fetchone()
            score, = agent_inference.measurements(db, restored.actor, objective)
            self.assertEqual(score["completed"], 1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!=''").fetchone())

    def test_a_status_without_a_native_body_can_answer_an_ordinary_dm(self):
        message = "Please search Knowledge for the agent startup guide. What comes first?"
        for reply in agent_app_turn._OUTCOMES.values():
            self.assertEqual(client_dialogue.mail_text(reply,1200),reply)
        self.ask(message)
        self.inputs = [("apps", "search Knowledge"), ("inspect:search", ""),
                       ("call", '{"query":"@guides:startup"}')]
        self.ready(3)
        def lost(request):
            response = self.f.exchange(request)
            if request["data"].get("action") == "call":
                self.assertEqual(response["result"]["item"]["state"], "succeeded")
                raise TimeoutError
            return response
        self.assertEqual(self.wake(send=lost), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.answers(), [agent_app_turn._OUTCOMES["private"]])
        self.check_delivery(3, 0, 0)
        with org_store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_app_sources").fetchone()[0], 0)
        self.assertEqual((self.actions().count("call"), self.actions().count("receipt"), len(self.prompts)),
                         (1, 1, 3))

    def test_suspended_worker_returns_after_recovery_and_compaction(self):
        self.start()
        self.ready(3)
        committed, resume = Event(), Event()
        now = int(time.time())
        def delayed(request):
            result = self.f.exchange(request)
            if request["data"].get("action") == "call":
                committed.set()
                self.assertTrue(resume.wait(15))
                raise TimeoutError
            return result
        with ThreadPoolExecutor(1) as pool, patch.object(agent_local, "now", return_value=now) as clock:
            earlier = pool.submit(self.wake, send=delayed)
            try:
                self.assertTrue(committed.wait(5))
                clock.return_value = now + 60
                self.assertEqual(self.wake(), "completed")
            finally:
                resume.set()
            self.assertEqual(earlier.result(10), "busy")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.answers(), ["The check passed."])
        self.assertEqual((len(self.f.calls), len(self.prompts)), (1, 4))

    def test_inflight_operation_never_blocks_the_event_permanently(self):
        self.start()
        self.ready(3)
        started, resume = Event(), Event()
        def hold(*args, **kwargs):
            answer = self.f.invoke(*args, **kwargs)
            started.set()
            if not resume.wait(10):
                raise TimeoutError
            return answer
        with ThreadPoolExecutor(1) as pool, patch.object(app_mcp, "invoke", side_effect=hold):
            first = pool.submit(self.wake)
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.wake(), "busy")
            finally:
                resume.set()
            self.assertEqual(first.result(10), "busy")
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual((len(self.f.calls), len(self.prompts)), (1, 4))

    def cycle(self):
        # Exercise the settings transaction without also invalidating the
        # pending worker serial. Only the approval generation changes.
        with org_store.database(self.f.path, write=True) as db:
            hub = self.f.service.apps.read()
            for enabled in (False, True):
                hub.preferences(db, int(time.time()), self.f.client.member, dict(action="preferences",
                    app=self.app["id"], revision=self.app["revision"], enabled=enabled,
                    preference_stamp=self.app["preference_stamp"]))

    def test_off_on_between_inspection_and_invocation_is_not_the_same_grant(self):
        self.start()
        self.ready(3)
        self.cycle()
        self.assertEqual(self.wake(), "held")
        self.assertFalse(self.f.calls or self.answers())

    def test_withdrawal_after_call_and_before_report_keeps_details_out_of_model(self):
        self.start()
        self.ready(3)
        def revoke(request):
            response = self.f.exchange(request)
            if request["action"] == "apps" and request["data"]["action"] == "call":
                self.cycle()
            return response
        self.assertEqual(self.wake(send=revoke), "held")
        self.assertEqual(len(self.f.calls), 1)
        self.assertEqual(len(self.prompts), 3)
        self.assertFalse(self.answers())

    def test_withdrawal_at_delivery_prevents_a_published_answer(self):
        self.start()
        self.ready(3)
        def revoke(request):
            if request["action"] == "deliver":
                self.assertIn("app_evidence", request["data"])
                self.cycle()
            return self.f.exchange(request)
        self.assertIn(self.wake(send=revoke), ("held", "check slot"))
        self.assertEqual(len(self.prompts), 4)
        self.assertEqual(len(self.f.calls), 1)
        self.assertFalse(self.answers())
        self.assertEqual(self.wake(), "held")
        self.ask("What comes after Tuesday?")
        self.inputs = [("answer", "Wednesday.")]
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.answers(), ["Wednesday."])

    def test_follow_only_on_demand_and_check_updates_without_automatic_consumption(self):
        self.ask("Please follow Forge.")
        self.inputs = [("apps", ""), ("follow:forge", "")]
        self.ready(2)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.actions(), ["catalog", "preferences"])
        result = self.f.client.call(self.app, self.tool, {"build":"735"}, request_id=agent_apps.request_id())
        card = self.f.client.share(self.f.client.preview(result, self.f.question()), mode="live",
                                   request_id=agent_apps.request_id())
        card = self.f.client.vote(card, 1, request_id=agent_apps.request_id())
        self.ask("Any app updates?")
        self.inputs = [("app_updates", ""), ("answer", "The build check changed.")]
        self.ready(1)
        self.assertEqual(self.wake(), "completed")
        self.assertEqual(len(self.f.reopen().updates()["items"]), 1)
        self.ask("Mark these updates read.")
        self.inputs = [("app_updates", ""), ("acknowledge", "")]
        self.ready(2)
        outgoing = []
        def interrupt(request):
            if request["action"] == "deliver":
                outgoing.append(request["data"])
                raise TimeoutError
            return self.f.exchange(request)
        self.assertEqual(self.wake(send=interrupt), "check slot")
        self.assertFalse(self.f.reopen().updates()["items"])
        self.assertEqual(self.wake(), "completed")
        self.assertEqual([r["data"] for r in self.f.sent if r["action"] == "deliver"][-1:], outgoing)
        self.assertFalse(self.f.reopen().updates()["items"])
        self.f.client.vote(card, None, request_id=agent_apps.request_id())
        self.assertEqual(len(self.f.reopen().updates()["items"]), 1)

    def check_delivery(self, calls, ranked, delivered, *, agent=None):
        from studio import agent_outcomes
        agent = agent or self.agent
        with agent.store() as db, patch.object(agent_outcomes, "_SAMPLE_LIMIT", 1):
            objective, = db.execute("SELECT objective FROM agent_model_runs LIMIT 1").fetchone()
            score, = agent_inference.measurements(db, agent.actor, objective)
            raw, = agent_inference.request_measurements(db, agent.actor, objective)
        self.assertEqual((score["attempts"], score["charges"], score["ranked_attempts"],
                          score["ranked_completed"], raw["attempts"]), (1, calls, ranked, delivered, calls))

    def test_one_answer_across_all_app_steps_and_private_backup(self):
        from studio.agent import Agent
        self.start(browse=True)
        for calls in range(1, 5):
            self.ready(1)
            self.check_delivery(calls, 0, 0)
        self.assertEqual(self.wake(), "completed")
        self.check_delivery(5, 1, 1)
        archive = self.f.home / "apps-backup.json"
        self.agent.export(archive)
        restored = Agent.restore(self.f.home / "restored", archive)
        with restored.store(write=True) as db:
            agent_inference.grant(db, restored.actor, route="llama:personal", private=True, calls=50)
        self.check_delivery(5, 1, 1, agent=restored)

    def test_unconfirmed_delivery_does_not_rank_until_exact_acknowledgment(self):
        self.start()
        self.ready(3)
        def interrupted(request):
            response = self.f.exchange(request)
            if request["action"] == "deliver":
                raise TimeoutError
            return response
        self.assertEqual(self.wake(send=interrupted), "check slot")
        self.check_delivery(4, 0, 0)
        self.assertEqual(self.wake(), "idle")
        self.check_delivery(4, 1, 1)
        self.assertEqual(len(self.answers()), 1)

    def test_failed_app_decision_counts_once_with_all_prior_charges(self):
        from studio import model
        self.start()
        self.ready(2)
        with patch.object(agent_models, "complete", side_effect=model.StepError("Declined", usage=(2, 1))):
            self.assertEqual(self.wake(), "failed")
        self.check_delivery(3, 1, 0)
        self.assertFalse(self.f.calls or self.answers())

class AppReportSourcePost(TestCase):
    """Recheck the exact signed report evidence at the actual model POST boundary."""
    def exercise(self, change="", *, native=False):
        import os
        from studio import client_provider
        from tests import provider_fixtures as http
        actual=agent_models.complete
        f=setup_fixture(self,AppTurn())
        route="openai:report-source-fixture"
        self.enterContext(patch.dict(os.environ,APP_REPORT_FIXTURE_KEY="synthetic-app-report-credential"))
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=route,key_env="APP_REPORT_FIXTURE_KEY",
                private=True,payer="synthetic-report",budget_micros=100000,input_rate=1,output_rate=2,
                efforts=["low"],calls=25)
        f.agent.prefer(route)
        if native:
            f.inventory()
        else:
            f.start();f.ready(3)
        connection=self.enterContext(patch.object(client_provider,"HTTPSConnection")).return_value
        phase="before-connect";checks=[]
        def connect():
            nonlocal phase
            phase="connected"
            if change=="withdraw":f.withdraw(f.stock)
            if change=="renew":f.cycle()
        def post(*args,**kwargs):
            nonlocal phase
            self.assertEqual(phase,"connected")
            phase="posted"
        connection.connect.side_effect=connect
        connection.request.side_effect=post
        answer="Use the east entrance." if native else "The check passed."
        connection.getresponse.return_value=http.reply(dict(status="completed",
            usage=dict(input_tokens=30,output_tokens=8,cost_micros=7),output=[dict(type="message",
                role="assistant",status="completed",content=[dict(type="output_text",text=answer)])]))
        def send(packet):
            data=packet["data"]
            if packet["action"]=="apps" and data.get("action")=="check_answer":
                checks.append((phase,data["evidence"]))
                if phase=="connected" and change=="lost":
                    f.f.exchange(packet)
                    raise TimeoutError("Lost the checked source receipt.")
            return f.f.exchange(packet)
        with patch.object(agent_models,"complete",wraps=actual) as model:
            state=f.wake(send=send)
            connection.connect.assert_called_once()
            self.assertEqual(model.call_count,1)
            self.assertEqual(f.actions().count("call"),1)
            self.assertEqual(len(f.f.calls),0 if native else 1)
            with f.agent.store() as db:
                run,=db.execute("""SELECT route,state,reason,cost,inputs,outputs FROM agent_model_runs
                    WHERE request_id LIKE 'mail-app-read:%'""")
            if change:
                connection.request.assert_not_called();connection.getresponse.assert_not_called()
                self.assertEqual([e for when,e in checks if when=="connected"],[checks[0][1]])
                self.assertEqual(tuple(run),(route,"failed",agent_inference.SOURCE_REFUSED,0,0,0))
                self.assertFalse(f.answers())
            else:
                connection.request.assert_called_once()
                self.assertIn("Passed build 735",connection.request.call_args.kwargs["body"].decode())
                self.assertEqual(tuple(run),(route,"completed","",7,30,8))
                self.assertEqual(state,"completed")
                self.assertEqual(f.answers(),[answer])
            f.wake()  # A cold wake is not a new report or app invocation.
            self.assertEqual(model.call_count,1)
            self.assertEqual(f.actions().count("call"),1)
            self.assertEqual(connection.request.call_count,0 if change else 1)

    def test_current_app_result_reaches_model_and_owner_once(self):self.exercise()
    def test_reapproved_app_cannot_share_old_result_after_connect(self):self.exercise("renew")
    def test_withdrawn_native_source_cannot_reach_model_after_connect(self):self.exercise("withdraw",native=True)
    def test_lost_exact_source_read_does_not_dispatch(self):self.exercise("lost")
