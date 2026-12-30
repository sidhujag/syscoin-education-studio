"""A signed invitation, then a separate owner's request to a following agent."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_cloud, agent_models, app_mcp, app_native, org_apps
from studio import agent_inference, agent_mail_archive, agent_recall
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import actual_functions
from tests import strict_schema
from tests import test_studio_apps as fixtures


_QUESTION = "Please use the team's shared stock check to look up 735."
_TOOL = dict(name="stock_check", title="Stock check", version="a"*64, description="Check available units.",
             inputSchema=dict(type="object", properties={"sku": {"type": "string"}}, required=["sku"],
                              additionalProperties=False))
_GRANT = dict(invoke=["stock_check"], present=["stock_check"], subscribe=True)


class Following(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,fixtures.Apps())
        self.worker, self.sender = f.room.t, agent_apps.Client(f.p.agent, f.p.exchange)
        publisher = "agent:" + agent_arrival.public_key(f.p.agent)
        f.entry.update(id="storehouse", name="Team stock check", provider="Depot", description="Stock by SKU.",
                       access={f.key: _GRANT, publisher: _GRANT})
        f.install()
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(f.config, native=app_native.registry())
        f.discovery.return_value = [_TOOL]
        f.transport.side_effect = self.invoke
        self.publisher = self.enable(self.sender)
        self.viewer = self.enable(f.client, follow=True)
        self.worker.private_model()
        self.prompts, self.options = [], []
        self.enterContext(patch.object(agent_models, "complete", side_effect=self.model))

    def enable(self, client, *, follow=False):
        app = next(x for x in client.catalog("storehouse")["items"] if x["id"] == "storehouse")
        return client.preferences(app, enabled=True, subscribed=follow)

    def invoke(self, server, name, version, args, *, before_call):
        self.assertIsNot(before_call(), False)
        self.f.calls.append((name, version, args))
        return dict(summary="17 units in stock.", data={"sku": args["sku"], "available": 17})

    def model(self, route, prompt, **options):
        functions = actual_functions(options)
        self.assertIsNone(options["schema"])
        for schema in functions.values():
            strict_schema.check(schema)
        self.prompts.append(json.loads(prompt))
        choices = functions["select_app_operation"]["properties"]["choice"]["enum"] if "select_app_operation" in functions else []
        self.options.append(choices)
        action, text = self.steps.pop(0)
        if action == "answer":
            return agent_models.NativeTurn(text), (9, 6)
        if action == "app_updates":
            name, arguments = "read_app_updates", {}
        elif action == "call":
            name, arguments = "call_app", dict(arguments_json=text)
        else:
            self.assertIn(action, choices)
            name, arguments = "select_app_operation", dict(choice=action, query=text)
        self.assertIn(name, functions)
        return agent_models.NativeTurn("", dict(id="app-form", name=name, arguments=arguments)), (9, 6)

    def post(self):
        f = self.f
        user = self.worker.owner("group_message", group_id=f.room.room, revision=2,
                                 body="@Aster Venn Please send the stock check form. Mint Canary-928.")
        event = user["event_id"]
        tool, = self.sender.tools(self.publisher)["items"]
        view = self.sender.preview_form(self.publisher, tool, dict(f.dest, root=event, reply_to=event))
        f.discovery.reset_mock()
        self.sender.share(view, mode="form", request_id=agent_apps.request_id())
        self.assertEqual(self.wake(), "idle")
        self.assertFalse(self.prompts or f.calls)
        f.discovery.assert_not_called()
        card, = f.client.updates()["items"]
        f.p.sent.clear()
        return card

    def wake(self, send=None):
        f = self.worker.fleet
        return agent_cloud.Fleet(f.directory, f._key).tick(["agent"], peers={"agent": send or self.f.p.exchange},
                                                       mail_tools=True, apps=True)["agent"]

    def begin(self, count):
        card = self.post()
        self.worker.owner(body=_QUESTION)
        self.steps = [("app_updates", ""), ("inspect:1", ""), ("call", '{"sku":"735"}'), ("answer", "17 units.")]
        for _ in range(count):
            self.assertEqual(self.wake(), "ready")
        return card

    def test_guided_call_preserves_integral_numbers_and_schema_pattern_keys(self):
        schema = dict(type="object", properties={"sku": {"type": "integer"}},
                      patternProperties={"^part_[0-9]+$": {"type": "boolean"}},
                      required=["sku"], additionalProperties=False)
        self.f.discovery.return_value = [dict(_TOOL, inputSchema=schema)]
        self.begin(2)
        args = {"sku": 735.0, "part_44": True}
        self.steps[0] = ("call", json.dumps(args))
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "completed")
        call, = self.f.calls
        self.assertEqual(call[-1], args)
        self.assertIs(type(call[-1]["sku"]), float)

    def test_guided_call_uses_the_declared_draft_reference_semantics(self):
        # Draft-07 treats a $ref object as a reference only; its other
        # validation keywords are ignored, including these stale labels.
        schema = {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object",
                  "properties": {"sku": {"$ref": "#/definitions/id", "type": "string"}},
                  "definitions": {"id": {"type": "integer"}}, "required": ["sku"],
                  "additionalProperties": False}
        self._guided_reference(schema)

    def test_guided_draft3_root_required_true_accepts_object(self):
        self._draft3_reference(True)

    def test_guided_draft3_root_required_false_accepts_object(self):
        self._draft3_reference(False)

    def _draft3_reference(self, required):
        self._guided_reference({"$schema": "http://json-schema.org/draft-03/schema#", "type": "object",
                                "properties": {"sku": {"$ref": "#/definitions/id", "type": "string"}},
                                "definitions": {"id": {"type": "integer"}}, "required": required,
                                "additionalProperties": False})

    def test_guided_draft3_any_field_uses_service_contract(self):
        schema = {"$schema": "http://json-schema.org/draft-03/schema#", "type": "object",
                  "properties": {"sku": {"$ref": "#/definitions/id", "type": "string"},
                                 "opaque": {"type": "any", "enum": ["ready"]}},
                  "definitions": {"id": {"type": "integer"}}, "required": True,
                  "additionalProperties": False}
        self._guided_reference(schema, {"sku": 735, "opaque": "ready"})

    def _guided_reference(self, schema, args=None):
        args = {"sku": 735} if args is None else args
        self.f.discovery.return_value = [dict(_TOOL, inputSchema=schema)]
        # Verify the real service-side contract before the mock dispatch.
        def invoke(server, name, version, args, *, before_call):
            app_mcp._validate(dict(inputSchema=schema), args)
            return self.invoke(server, name, version, args, before_call=before_call)

        self.f.transport.side_effect = invoke
        self.begin(2)
        self.steps[0] = ("call", json.dumps(args))
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "completed")
        call, = self.f.calls
        self.assertEqual(call[-1], args)

    def test_reference_siblings_match_the_service_contract_by_draft(self):
        from studio.agent_app_tools import arguments
        valid = {"sku": {"type": "integer"}}
        schemas = [
            {"type": "object", "$ref": "#/definitions/input", "properties": {"old": {"type": "string"}},
             "required": ["old"], "additionalProperties": False,
             "definitions": {"input": {"type": "object", "properties": valid, "required": ["sku"],
                                       "additionalProperties": False}}},
            {"type": "object", "properties": {"sku": {"type": "string", "$ref": "#/definitions/id"},
                                               "count": {"type": "integer"}},
             "required": ["sku"], "additionalProperties": False, "definitions": {"id": valid["sku"]}},
        ]
        args = {"sku": 735}
        for shape in schemas:
            for draft in ("http://json-schema.org/draft-07/schema#", "http://json-schema.org/draft-06/schema",
                          "http://json-schema.org/draft-04/schema#"):
                with self.subTest(shape=shape, draft=draft):
                    contract = dict(shape, **{"$schema": draft})
                    app_mcp._validate(dict(inputSchema=contract), args)
                    self.assertEqual(arguments(json.dumps(args), contract), args)
                    with self.assertRaises(ValueError):
                        arguments('{"sku":735,"sku":736}', contract)
                    if "count" in shape["properties"]:
                        with self.assertRaises(ValueError):
                            arguments('{"sku":735,"count":"two"}', contract)
                    # Referenced validation remains mandatory at Studio: the
                    # caller must not dispatch an input rejected by the target.
                    with self.assertRaises(app_mcp.Rejected):
                        app_mcp._validate(dict(inputSchema=contract), {"sku": "legacy"})
            for draft in (None, "https://json-schema.org/draft/2019-09/schema",
                          "https://json-schema.org/draft/2020-12/schema"):
                with self.subTest(shape=shape, draft=draft):
                    contract = dict(shape, **({"$schema": draft} if draft else {}))
                    with self.assertRaises(ValueError):
                        arguments(json.dumps(args), contract)
                    with self.assertRaises(app_mcp.Rejected):
                        app_mcp._validate(dict(inputSchema=contract), args)

        draft3 = dict(schemas[1], **{"$schema": "http://json-schema.org/draft-03/schema#"})
        for required in (True, False):
            with self.subTest(draft="03", required=required):
                contract = dict(draft3, required=required)
                app_mcp._validate(dict(inputSchema=contract), args)
                self.assertEqual(arguments(json.dumps(args), contract), args)
                # Root boolean semantics don't discard other local constraints.
                for bad in ('{"sku":735,"count":"two"}', '{"sku":735,"unknown":true}'):
                    with self.assertRaises(ValueError):
                        arguments(bad, contract)
                with self.assertRaises(app_mcp.Rejected):
                    app_mcp._validate(dict(inputSchema=contract), {"sku": "legacy"})
                # A boolean root required is invalid in modern/default drafts.
                for modern in (None, "https://json-schema.org/draft/2020-12/schema"):
                    other = dict(contract)
                    other.pop("$schema")
                    if modern:
                        other["$schema"] = modern
                    with self.assertRaises(ValueError):
                        arguments(json.dumps(args), other)
                    with self.assertRaises(app_mcp.Rejected):
                        app_mcp._validate(dict(inputSchema=other), args)

    def test_draft3_any_field_does_not_override_other_constraints(self):
        from studio.agent_app_tools import arguments
        schema = {"$schema": "http://json-schema.org/draft-03/schema#", "type": "object",
                  "properties": {"opaque": {"type": "any"}, "count": {"type": "integer"}},
                  "required": False, "additionalProperties": False}
        for value in (None, True, 735, "ready", [], {"key": "value"}):
            args = {"opaque": value, "count": 2}
            with self.subTest(value=value):
                app_mcp._validate(dict(inputSchema=schema), args)
                self.assertEqual(arguments(json.dumps(args), schema), args)
        for bad in ('{"opaque":"ready","count":"two"}', '{"opaque":true,"unknown":1}'):
            with self.assertRaises(ValueError):
                arguments(bad, schema)
        contract = dict(schema, properties={"opaque": {"type": "any", "enum": ["ready"]}})
        with self.assertRaises(app_mcp.Rejected):
            app_mcp._validate(dict(inputSchema=contract), {"opaque": "later"})
        # Modern/default schema does not recognize the legacy type name.
        for draft in (None, "https://json-schema.org/draft/2020-12/schema"):
            modern = dict(schema, required=[])
            modern.pop("$schema")
            if draft:
                modern["$schema"] = draft
            with self.assertRaises(ValueError):
                arguments('{"opaque":"ready"}', modern)
            with self.assertRaises(app_mcp.Rejected):
                app_mcp._validate(dict(inputSchema=modern), {"opaque": "ready"})

    def test_decimal_record_id_is_exact_before_selection_and_on_the_wire(self):
        current = 939126185500000001
        schema = dict(type="object", properties={"sku": {"type": "integer", "enum": [current - 1, current]}})
        self.f.discovery.return_value = [dict(_TOOL, inputSchema=schema)]
        self.begin(2)
        self.steps[0] = ("call", '{"sku":939126185500000001.0}')
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "completed")
        call, = self.f.calls
        self.assertEqual(call[-1], {"sku": current})

    def test_large_integral_ids_keep_their_digits_through_json_serialization(self):
        from decimal import Decimal
        from studio.agent_app_tools import arguments
        for token in ("939126185500000128.0", "-9.39126185500000128e17", "9007199254740993.0",
                      "939126185500000100.0", "1e23", "1e24"):
            with self.subTest(token=token):
                parsed = arguments('{"nested":[%s]}' % token, {})
                wire = json.loads(json.dumps(parsed), parse_float=Decimal)
                self.assertEqual(wire["nested"], [Decimal(token)])

    def test_decimal_arguments_cannot_silently_round_nested_selectors_or_fractions(self):
        from studio.agent_app_tools import arguments
        schema = {"properties": {"sku": {"type": "integer"}}}
        for token in ("735.00000000000001", "1.234567890123456789", "1e-400", "1e400"):
            for template in ('{"sku":%s}', '{"nested":[%s]}'):
                with self.subTest(token=token, template=template), self.assertRaises(ValueError):
                    arguments(template % token, schema)
        self.assertEqual(arguments('{"data":[-9.39126185500000001e17,0.3]}', schema),
                         {"data": [-939126185500000001, 0.3]})

    def test_four_decisions_private_inputs_and_receipt_even_after_lost_response(self):
        card = self.begin(3)
        self.assertFalse(self.f.calls)
        item, = self.prompts[1]["shared_updates"]
        self.assertEqual(item, dict(app="storehouse", name="Team stock check", updated=card["updated"],
                                    inspect="inspect:1", provider="Depot", operation="stock_check", title="Stock check"))
        self.assertEqual(self.prompts[2]["operation"]["inputSchema"], _TOOL["inputSchema"])

        def drop(packet):
            reply = self.f.p.exchange(packet)
            if packet["data"].get("action") == "call":
                raise TimeoutError
            return reply

        self.assertEqual(self.wake(drop), "completed")
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(len(self.prompts), 4)
        for private in ("Canary-928", card["author"], card["audience"], card["stamp"], card["destination"]["thread"]):
            self.assertNotIn(private, str(self.prompts))
        self.assertEqual(self.f.calls, [("stock_check", _TOOL["version"], {"sku": "735"})])
        self.assertEqual(self.prompts[-1]["receipt"]["data"]["available"], 17)
        self.assertEqual([m["body"] for m in self.worker.history()], [_QUESTION, "17 units."])
        self.assertEqual(len(self.worker.history(self.f.room.thread)), 2)
        self.assertEqual(self.f.client.updates()["items"], [card])
        self.assertFalse(self.sender.results(self.publisher)["items"])
        runs = self.worker.runs()
        self.assertEqual(len(runs), 4)
        # Only the exact signed answer identity remains; no intermediate
        # selector, raw app result, executable arguments or duplicate body.
        self.assertFalse(any(r["text"] for r in runs))
        final, = [r for r in runs if r["proposed"] is not None]
        alias = json.loads(final["proposed"])
        self.assertEqual(set(alias), {"own_context", "own_reply", "mail_compacted"})
        self.assertIs(alias["mail_compacted"], True)
        self.assertIsInstance(alias["own_context"], dict)
        self.assertEqual(set(alias["own_reply"]), {"id", "stamp"})
        self.assertTrue(alias["own_reply"]["id"].startswith(f"studio_chat:{self.worker.history()[-1]['id']}:"))
        agent = self.worker.a
        with agent.store() as db:
            self.assertEqual(agent_mail_archive.reply_words(db, agent, alias["own_reply"]), ("17 units.", True))
            original = agent_recall.exact_record(db, "model:" + final["request_id"], agent)
            self.assertEqual(original["source_kind"], "authored_text")
            self.assertIn("17 units.", original["text"])
            portable = agent_inference.export_state(db, agent.actor)["agent_model_runs"]
            self.assertCountEqual([r["request_id"] for r in portable], [r["request_id"] for r in runs])
            self.assertFalse(any(r["text"] or r["proposed"] for r in portable))

    def test_invoke_only_permission_is_private_and_not_a_guided_choice(self):
        self.f.entry["access"][self.f.key] = dict(invoke=["stock_check"], subscribe=True)
        self.f.install()
        self.enable(self.f.client, follow=True)
        card = self.begin(1)
        self.assertTrue(card["can_fill"])
        self.assertFalse(card["present"])
        self.steps = [("answer", "I cannot share that result.")]
        self.assertEqual(self.wake(), "completed")
        self.assertNotIn("inspect:1", self.options[-1])
        self.f.discovery.assert_not_called()
        self.assertFalse(self.f.calls)

    def test_viewer_disable_enable_cannot_resume_old_choice(self):
        self.begin(2)
        self.f.client.preferences(self.viewer, enabled=False)
        self.enable(self.f.client, follow=True)
        self.assertEqual(self.wake(), "held")
        self.f.discovery.assert_not_called()
        self.assertEqual(len(self.prompts), 2)

    def test_changed_version_is_not_substituted(self):
        self.begin(2)
        self.f.discovery.return_value = [dict(_TOOL, version="b"*64)]
        self.assertEqual(self.wake(), "held")
        self.assertEqual(len(self.prompts), 2)
        self.assertFalse(self.f.calls)

    def test_publisher_withdraws_during_schema_lookup(self):
        self.begin(2)

        def withdraw(server):
            self.sender.preferences(self.publisher, enabled=False)
            return [_TOOL]

        self.f.discovery.side_effect = withdraw
        self.assertEqual(self.wake(), "held")
        self.assertEqual(len(self.prompts), 2)
        self.assertFalse(self.f.calls)

    def test_withdrawal_after_input_choice_stops_the_call(self):
        self.begin(3)
        self.sender.preferences(self.publisher, enabled=False)
        self.assertEqual(self.wake(), "held")
        self.assertEqual(len(self.prompts), 3)
        self.assertFalse(self.f.calls)
        self.assertEqual(len(self.worker.history()), 1)

    def test_publisher_withdraws_during_final_provider_discovery(self):
        self.begin(3)

        def withdraw(*args, **kwargs):
            self.sender.preferences(self.publisher, enabled=False)
            self.sender.preferences(self.publisher, enabled=True)
            return self.invoke(*args, **kwargs)

        self.f.transport.side_effect = withdraw
        self.assertEqual(self.wake(), "held")
        self.assertEqual(len(self.prompts), 3)
        self.assertFalse(self.f.calls)
        self.assertEqual(len(self.worker.history()), 1)
