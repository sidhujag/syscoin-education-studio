"""Scripted HTTPS only. No account, key store, subprocess or network."""

from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_provider as api, org_brain, org_runtime, org_store, organization
from studio.model import StepError
from tests.hosted_fixture import hosted


RESULT = {"title": "Checked"}
USAGE = {"input_tokens": 125, "output_tokens": 34}


def response(result=RESULT, **fields):
    return dict({"status": "completed", "usage": USAGE,
                 "output": [{"type": "reasoning", "summary": []},
                            {"type": "message", "role": "assistant", "status": "completed",
                             "content": [{"type": "output_text", "text": json.dumps(result)}]}]},
                **fields)


def reply(value, status=200, **headers):
    stream = BytesIO(value if isinstance(value, bytes) else json.dumps(value).encode())
    stream.status = status
    stream.headers = headers
    return stream


class HostedProvider(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        self.connection = self.enterContext(patch.object(api, "HTTPSConnection"))
        self.http = self.connection.return_value
        self.key = Mock(return_value="fixture-key")
        self.provider = api.Provider(self.key)
        self.gate = Mock(return_value=None)
        self.settings = dict(name="organization_turn", model="example-model.2",
                             context={"goal": "Compare two readings — ask before releasing."},
                             schema=org_brain._object(title={"type": "string"}),
                             instructions="Review only.", output_tokens=3400, timeout=230,
                             effort="high", before_send=self.gate)

    def call(self, **changes):
        return self.provider(**{**self.settings, **changes})

    def error(self, **changes):
        with self.assertRaises(StepError) as caught:
            self.call(**changes)
        self.assertIn(str(caught.exception), api.SAFE_ERRORS)
        self.assertNotIn("fixture", str(caught.exception))
        return caught.exception

    def test_astra_reuses_guidance_on_lookup_and_answer_without_caching_messages_or_images(self):
        from studio.cloud_media import Preview
        from studio.cloud_tools import Search
        common="Choose the useful next action.\n"*190
        self.http.getresponse.side_effect=[reply(response()) for _ in range(5)]
        for images in ([],[Preview(5,0,"image/png",b"example")]):
            first=None
            for extra in (dict(lookup=True),dict(continuation=(Search("q","call",[]),[]))):
                self.call(model="gpt-6.3-astra",instructions=common,images=images,**extra)
                data=json.loads(self.http.request.call_args.kwargs["body"])
                self.assertNotIn("instructions",data)
                self.assertFalse(data["store"])
                self.assertEqual(data["prompt_cache_options"],{"mode":"explicit"})
                prefix,user,*rest=data["input"]
                self.assertEqual(prefix,first or {"role":"developer","content":[dict(
                    type="input_text",text=common,prompt_cache_breakpoint={"mode":"explicit"})]})
                first=prefix
                self.assertEqual(user["role"],"user")
                self.assertNotIn("prompt_cache_breakpoint",json.dumps([user,*rest]))
                self.assertEqual(json.loads(user["content"][0]["text"] if images else user["content"]),
                                 self.settings["context"])
                if images:
                    self.assertEqual(user["content"][-1]["type"],"input_image")
            self.assertEqual(rest[-1]["type"],"function_call_output")
        self.call(instructions=common)
        self.assertIn("instructions",json.loads(self.http.request.call_args.kwargs["body"]))

    def test_visible_media_survives_search_without_original_files_or_urls(self):
        from studio.cloud_media import Preview
        from studio.cloud_tools import Search
        photos = [Preview(5,0,"image/png",b"abc"),Preview(6,2,"video/mp4",b"xyz")]
        self.http.getresponse.side_effect = [reply(response()),reply(response())]
        for extra in (dict(lookup=True),dict(continuation=(Search("query","c",[]),[]))):
            self.call(images=photos,**extra)
            data = json.loads(self.http.request.call_args.kwargs["body"])
            self.assertFalse(data["store"])
            parts=data["input"][0]["content"]
            self.assertEqual(json.loads(parts[0]["text"]),self.settings["context"])
            self.assertIn("message 5",parts[1]["text"])
            self.assertEqual(parts[2],{"type":"input_image","image_url":"data:image/jpeg;base64,YWJj"})
            self.assertIn("Video stills",parts[3]["text"])
            self.assertIn("attachment 3",parts[3]["text"])
            self.assertTrue(parts[4]["image_url"].endswith("eHl6"))
        self.assertEqual(data["input"][-1]["type"],"function_call_output")

    def test_only_completed_final_after_progress_is_used(self):
        final=response()["output"][-1]
        progress=dict(type="message",role="assistant",phase="commentary",status="completed",
                      content=[dict(type="output_text",text="I am checking that.")])
        self.http.getresponse.return_value=reply(response(output=[progress,final]))
        self.assertEqual(self.call()[0],RESULT)
        for invalid in ([final,progress],[dict(progress,role="user"),final],[progress,progress]):
            self.http.getresponse.return_value=reply(response(output=invalid))
            self.error()

    def test_pacing_write_failure_keeps_successful_remote_receipt(self):
        observe = Mock(side_effect=RuntimeError("private database detail"))
        self.provider = self.provider.routed("marketing",observe)
        self.http.getresponse.return_value = reply(response(), **{"retry-after":"75"})
        error = self.error()
        self.assertEqual(error.usage,(125,34))
        self.assertEqual(error.wait,75)
        self.assertTrue(error.fatal)
        self.assertFalse(error.unspent)
        self.http.request.assert_called_once()
        observe.assert_called_once_with(75)

    def test_fixed_destination_gate_order_request_and_key_rotation(self):
        sequence = []
        self.key.side_effect = ["fixture-one", "fixture-two"]
        self.gate.side_effect = lambda: sequence.append("gate")
        self.http.request.side_effect = lambda *a, **kw: sequence.append("send")
        self.http.getresponse.side_effect = [reply(response()), reply(response())]
        for i, suffix in enumerate(("one", "two"), 1):
            self.assertEqual(self.call(), (RESULT, (125, 34)))
            self.connection.assert_called_with("api.openai.com", timeout=230)
            args, options = self.http.request.call_args
            self.assertEqual(args, ("POST", "/v1/responses"))
            self.assertEqual(options["headers"]["Authorization"], "Bearer fixture-" + suffix)
            self.assertEqual(options["headers"]["Content-Type"], "application/json")
            self.assertNotIn(b"fixture-", options["body"])
            data = json.loads(options["body"])
            self.assertEqual(json.loads(data.pop("input")), self.settings["context"])
            self.assertEqual(data, {"model": "example-model.2", "store": False,
                "max_output_tokens": 3400, "reasoning": {"effort": "high"},
                "instructions": "Review only.", "text": {"format": {"name": "organization_turn",
                    "type": "json_schema", "strict": True, "schema": self.settings["schema"]}}})
            self.assertEqual(self.http.close.call_count, i)
        self.assertEqual(sequence, ["gate", "send", "gate", "send"])

    def test_real_manager_schema_with_group_actions_stays_strict(self):
        schema = org_brain.schema(True, ["library"])
        with patch.object(org_brain.org_chat, "prepare"):
            org_brain._group_replies(None, {}, {"group_chats": [{"id": 9}]}, schema)
        original = deepcopy(schema)
        item = dict(title="Update", report="Details", focus="", outlook="", memory="",
                    signal="waiting", revisit_minutes=60, read="", reference="", team_lesson="",
                    management=dict(action="", member_id="", rank="", role="", region="", reason=""),
                    deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0),
                    messages=[dict(action="group_message", group_id=9, body="Hello")])
        self.http.getresponse.return_value = reply(response(item))
        self.assertEqual(self.call(schema=schema, effort="xhigh"), (item, (125, 34)))
        self.assertEqual(schema, original)
        data = json.loads(self.http.request.call_args.kwargs["body"])
        choices = data["text"]["format"]["schema"]["properties"]["messages"]["items"]["anyOf"]
        self.assertEqual(len(choices),5)
        self.assertEqual(len({next(iter(c["properties"])) for c in choices}),len(choices))
        item["messages"][0]["group_id"] = 10
        self.http.getresponse.return_value = reply(response(item))
        self.assertEqual(self.error(schema=schema).usage, (125, 34))

    def test_overlapping_group_actions_reach_provider_and_decode_leaving_the_right_room(self):
        # One completed room plus another ready to close used to stop the entire
        # worker before the first request, even when answering a private message.
        for vote,archive,check in ((True,True,False),(True,False,True),
                                   (False,True,True),(True,True,True),(True,False,False)):
            with self.subTest(vote=vote,archive=archive,check=check):
                context = dict(group_chats=[
                    dict(id=9,status=dict(can_agree=vote),posts=[dict(id=90,body="Done")]),
                    dict(id=10,status=dict(can_archive=archive))],
                    group_review=[dict(action="check_group",group_id=11,member_id="library")] if check else [])
                full = org_brain.schema(True, ["library"])
                with patch.object(org_brain.org_chat, "prepare"):
                    org_brain._group_replies(None, {}, context, full)
                schema = org_brain._object(messages=full["properties"]["messages"])
                original = deepcopy(schema)
                alias = sum((vote,archive,check)) >= 2
                field = "leave_group_id" if alias else "group_id"
                leave = {"action":"leave_group",field:9}
                self.http.getresponse.return_value = reply(response(dict(messages=[leave])))
                expected = dict(messages=[dict(action="leave_group",group_id=9)])
                self.assertEqual(self.call(schema=schema,effort="xhigh"), (expected,(125,34)))
                data = json.loads(self.http.request.call_args.kwargs["body"])
                choices = data["text"]["format"]["schema"]["properties"]["messages"]["items"]["anyOf"]
                self.assertEqual(len({next(iter(c["properties"])) for c in choices}),len(choices))
                self.assertEqual(schema,original)
                for wrong in (dict(leave_group_id=9,action="archive_group"),
                              dict(leave_group_id=11,action="leave_group"),
                              dict(leave_group_id=True,action="leave_group"),
                              dict(leave_group_id=10,group_id=9,action="leave_group"),
                              dict(leave_group_id=9,action="leave_group",body="unexpected")):
                    self.http.getresponse.return_value = reply(response(dict(messages=[wrong])))
                    self.assertEqual(self.error(schema=schema).usage,(125,34))
                if not alias:
                    unexpected = dict(messages=[dict(leave_group_id=9,action="leave_group")])
                    self.http.getresponse.return_value = reply(response(unexpected))
                    self.assertEqual(self.error(schema=schema).usage,(125,34))

    def test_combined_optional_actions_are_explicit_on_wire_only(self):
        schema=deepcopy(self.settings["schema"])
        schema["properties"].update(correspondence={"anyOf":[{"type":"null"},{"type":"string"}]},
                                   signup={"type":"string"},future_action={"type":"boolean"})
        self.http.getresponse.return_value=reply(response({"title":"Good"}))
        self.assertEqual(self.call(schema=schema),({"title":"Good"},(125,34)))
        wire=json.loads(self.http.request.call_args.kwargs["body"])["text"]["format"]["schema"]
        self.assertCountEqual(wire["required"],wire["properties"])
        self.assertEqual(schema["required"],["title"])

    def test_study_choice_is_required_on_wire_but_old_receipts_still_decode(self):
        from studio import org_experiments
        for info in (dict(task=dict(step="review"), challenge=[1]),
                     dict(task=dict(step="decide", verified=False), challenge=[2]),
                     dict(task=dict(step="resolve", candidates=["a","b"], required_reviews=1)),
                     dict(can_propose=True,cohorts=[dict(metrics=["returns"],subject="quickstart")],
                          methods=[dict(id=1,subjects=["quickstart"])],challenge=[3])):
            with self.subTest(info=info):
                schema=deepcopy(self.settings["schema"])
                schema["properties"]["study"]=org_experiments._schema(info)
                self.http.getresponse.return_value=reply(response({"title":"Good"}))
                self.assertEqual(self.call(schema=schema),({"title":"Good"},(125,34)))
                wire=json.loads(self.http.request.call_args.kwargs["body"])["text"]["format"]["schema"]
                self.assertIn("study",wire["required"])
                self.assertNotIn("study",schema["required"])
                options=wire["properties"]["study"]["anyOf"]
                keys=[next(iter(o["properties"])) for o in options if "properties" in o]
                self.assertEqual(len(set(keys)),len(keys))
                if info.get("can_propose"):
                    added={"lead_id","collaborators","tools","cases"}
                    proposals=[o for o in options if "method" in o.get("properties",{})]
                    self.assertEqual(len(proposals),2)
                    for proposal in proposals:
                        self.assertTrue(added.issubset(proposal["required"]))
                    repeat,=[o for o in options if o.get("properties",{}).get("action",{}).get("enum")==["reuse"]]
                    self.assertTrue({"lead_id","collaborators"}.issubset(repeat["required"]))
                    self.assertTrue({"tools","cases"}.isdisjoint(repeat["properties"]))
                    for prior in schema["properties"]["study"]["anyOf"]:
                        self.assertTrue(added.isdisjoint(prior.get("required",())))

    def test_group_dependency_is_explicit_on_the_wire_without_breaking_old_receipts(self):
        schema=deepcopy(self.settings["schema"])
        schema["properties"].update(group_reply={"type":"string"},
            messages={"type":"array","items":{"type":"object","additionalProperties":False,
                "properties":{"body":{"type":"string"},"needs_reply":{"type":"boolean"}},"required":["body"]}})
        schema["required"].extend(["group_reply","messages"])
        for fields in ({},{"needs_reply":False},{"needs_reply":True}):
            item=dict(title="Good",group_reply="Ready.",messages=[dict(body="Update.",**fields)])
            self.http.getresponse.return_value=reply(response(item))
            self.assertEqual(self.call(schema=schema),(item,(125,34)))
            wire=json.loads(self.http.request.call_args.kwargs["body"])["text"]["format"]["schema"]
            self.assertEqual(wire["properties"]["messages"]["items"]["required"],["body","needs_reply"])
        self.assertEqual(schema["properties"]["messages"]["items"]["required"],["body"])

    def test_local_configuration_rejected_before_key_or_send(self):
        for bad in (dict(name="organization_reply"), dict(model="a/b"), dict(images=(b"x",)),
                    dict(output_tokens=True), dict(output_tokens=1), dict(timeout=float("nan")),
                    dict(effort="max"), dict(before_send=None), dict(schema={"type": "string"}),
                    dict(schema={"type": "object", "properties": {}, "required": []}),
                    dict(context={"level": float("inf")}), dict(context={"large": "A"*320001})):
            with self.subTest(field=next(iter(bad))):
                self.assertTrue(self.error(**bad).unspent)
        self.key.assert_not_called()
        self.gate.assert_not_called()
        self.connection.assert_not_called()

    def test_no_credential_and_vault_failure_never_authorize(self):
        self.key.side_effect = [None, "", "fixture-key\r\nx", RuntimeError("fixture secret")]
        for _ in range(4):
            self.assertTrue(self.error().unspent)
        self.gate.assert_not_called()
        self.connection.assert_not_called()

    def test_gate_can_abort_after_preparation_without_a_request(self):
        self.gate.return_value = False
        self.assertTrue(self.error().unspent)
        self.gate.side_effect = InterruptedError("withdrawn")
        with self.assertRaises(InterruptedError):
            self.call()
        self.http.request.assert_not_called()
        self.assertEqual(self.http.close.call_count, 2)

    def test_local_tls_setup_failure_is_unspent_but_send_failure_is_unknown(self):
        self.connection.side_effect = OSError("fixture details")
        self.assertTrue(self.error().unspent)
        self.gate.assert_not_called()
        self.connection.side_effect = None
        self.http.request.side_effect = OSError("fixture details")
        failure = self.error()
        self.assertFalse(failure.unspent)
        self.assertIsNone(failure.usage)
        self.http.set_debuglevel.assert_called_once_with(0)
        self.http.request.assert_called_once()
        self.gate.assert_called_once()

    def test_no_relaunch_or_refund_on_uncertain_transport(self):
        self.http.getresponse.side_effect = [TimeoutError("fixture"), OSError("fixture"),
                                             api.HTTPException("fixture")]
        for _ in range(3):
            failure = self.error()
            self.assertFalse(failure.unspent)
            self.assertTrue(failure.uncertain)
            self.assertIsNone(failure.usage)
        self.assertEqual(self.gate.call_count, 3)
        self.assertEqual(self.http.request.call_count, 3)
        self.assertEqual(self.http.close.call_count, 3)

    def test_ambiguous_result_is_distinct_from_a_definite_refusal(self):
        for raw,status in ((b'{"status":"comp',200), (response(usage=None),200),
                           ({"status":"in_progress"},200), (b"gateway",504), (b"upstream",503)):
            with self.subTest(status=status):
                self.http.getresponse.return_value = reply(raw,status)
                self.assertTrue(self.error().uncertain)
        for status in (400,401,403,429):
            self.http.getresponse.return_value = reply({},status)
            self.assertFalse(self.error().uncertain)

    def test_error_receipts_are_not_discarded_or_replayed(self):
        for status, code, wait, fatal in [(302, "redirect", None, False),
                                        (401, "invalid_api_key", None, True),
                                        (429, "insufficient_quota", None, True),
                                        (429, "rate_limit_exceeded", 18, False),
                                        (503, "service_error", None, False)]:
            with self.subTest(status=status, code=code):
                self.http.getresponse.return_value = reply(
                    {"error": {"message": "fixture details", "code": code}, "usage": USAGE},
                    status, **{"Retry-After": "17.5", "Location": "https://example.invalid"})
                failure = self.error()
                self.assertFalse(failure.unspent)
                self.assertEqual((failure.wait, failure.fatal, failure.usage), (wait, fatal, (125, 34)))
        self.assertEqual(self.http.request.call_count, 5)

    def test_refusal_incomplete_or_malformed_answer_retains_charged_usage(self):
        refusal = [{"type": "message", "content": [{"type": "refusal", "refusal": "fixture"}]}]
        self.http.getresponse.return_value = reply(response(output=refusal))
        self.assertTrue(self.error().fatal)
        message = response()["output"][-1]
        for data in (response(status="incomplete", incomplete_details={"reason": "max_output_tokens"}),
                     response(error={"message": "fixture"}), response(output=refusal),
                     response(output=[message, message]), response(output=[{"type": "function_call"}, message]),
                     response(output=[dict(message, phase="commentary")]),
                     response(output=[dict(message, role="user")]), response(output=[dict(message, status="incomplete")]),
                     response(output=[dict(message, content=[{"type": "output_text", "text": "{"}])]),
                     response(output=[dict(message, content=[{"type": "output_text", "text": '{"title":"a","title":"b"}'}])]),
                     response([]), response({"title": True}), response({**RESULT, "extra": "fixture"})):
            with self.subTest(data=data):
                self.http.getresponse.return_value = reply(data)
                self.assertEqual(self.error().usage, (125, 34))
        self.http.getresponse.return_value = reply(response())
        self.assertEqual(self.error(output_tokens=33).usage, (125, 34))

    def test_unknown_usage_distinct_from_explicit_zero(self):
        for data in [b"{", b"x"*(api.MAX_RESPONSE_BYTES+1), response(usage=None),
                     response(usage={"input_tokens": 12})] + [
                     response(usage={**USAGE, "output_tokens": n}) for n in (True, -1, 2**63, 0.3, "2")]:
            self.http.getresponse.return_value = reply(data)
            failure = self.error()
            self.assertFalse(failure.unspent)
            self.assertIsNone(failure.usage)
        self.http.getresponse.return_value = reply(response(usage={"input_tokens": 0, "output_tokens": 0}))
        self.assertEqual(self.call(), (RESULT, (0, 0)))

    def started(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        self.now = 1_800_000_000
        path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        swarm = hosted(path, Path(__file__).resolve().parents[1] / "sources")
        swarm.org_api_model = "example-model.2"
        swarm.org_api_request = self.provider
        org_store.init(path, self.now)
        with org_store.database(path) as db:
            version = org_store.settings(db)["version"]
        receipt = organization.act(swarm, dict(action="start", version=version,
                                   request_id="begin", budget=1), now=self.now)
        self.version = receipt["version"]
        return swarm

    def test_worker_commits_real_role_schema_receipt_and_observes_budget(self):
        swarm = self.started()
        result = dict(title="Checked", report="Ready for review.", focus="Review the findings.",
                      outlook="", memory="", signal="progress", revisit_minutes=60,
                      messages=[], read="", reference="", team_lesson="",
                      management=dict(action="", member_id="", rank="", role="", region="", reason=""),
                      project=dict(action="", id=0, title="", body="", status="", lead_id=""),
                      deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0))
        self.http.getresponse.return_value = reply(response(result))
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: self.now))
        self.assertFalse(org_runtime.process_one(swarm, clock=lambda: self.now + 120))
        self.http.request.assert_called_once()
        data = json.loads(self.http.request.call_args.kwargs["body"])
        self.assertEqual(data["model"], swarm.org_api_model)
        fields = data["text"]["format"]["schema"]["properties"]
        self.assertIn("decision_work",data["text"]["format"]["schema"]["required"])
        private = next(item for item in fields["messages"]["items"]["anyOf"] if "to" in item["properties"])
        for destination in (private,fields["project"]):
            self.assertIn("attach_work",destination["required"])
            self.assertEqual(destination["properties"]["attach_work"]["enum"],[0,-1])
        self.assertIn(data["reasoning"]["effort"], ("high", "xhigh"))
        with org_store.database(swarm.db_path) as db:
            turn, = db.execute("SELECT * FROM org_turns")
            self.assertEqual(turn["status"], "completed", turn["result"])
            self.assertEqual((turn["charged"], turn["input_tokens"], turn["output_tokens"]), (1, 125, 34))

    def test_worker_stop_during_key_load_does_not_send(self):
        swarm = self.started()
        def stop():
            organization.act(swarm, dict(action="stop", version=self.version, request_id="halt"), now=self.now)
            return "fixture-key"
        self.key.side_effect = stop
        self.assertTrue(org_runtime.process_one(swarm, clock=lambda: self.now))
        self.key.assert_called_once()
        self.http.request.assert_not_called()
        with org_store.database(swarm.db_path) as db:
            self.assertEqual(org_runtime.allowance(db, self.now)["calls"], 0)
