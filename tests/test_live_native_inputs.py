"""Typed actor-local native read inputs preserve the existing live-key boundary."""
import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock

from studio import agent_live_sdk as sdk


class NativeInputProtection(IsolatedAsyncioTestCase):
    async def test_decoded_inputs_check_known_local_keys_before_native_dispatch(self):
        # These markers are synthetic; neither is a real provider credential.
        key, renderer = "fixture-local-model-marker", 'fixture "renderer" \\ Ω marker'
        grant = SimpleNamespace(api_key=key,anam_account=SimpleNamespace(key=renderer),
                                current=lambda:True,observer_current=lambda:True,context="private")
        frames=[]
        async def send(event):
            frames.append(event)
        native=SimpleNamespace(choose=Mock(return_value=dict(state="read",observations=[],choices=[])),
            current_results=lambda ids:ids,close=Mock(),finish_delivery=Mock())
        relay=sdk._Relay(grant,SimpleNamespace(send=send),None,{"studio_native"},"fixture",native=native)

        def wire(selection,choice="operation"):
            return json.dumps(dict(choice=choice,arguments=json.dumps(selection,ensure_ascii=True)))

        normal=wire({"query":key})
        outer=normal.replace(key,"\\u0066"+key[1:])
        inner=wire({"query":key}).replace(key,"\\\\u0066"+key[1:])
        inner_key=wire({"items":[{key:"value"}]}).replace(key,"\\\\u0066"+key[1:])
        cases=(
            ("plain",normal),
            ("outer-escaped",outer),
            ("inner-escaped",inner),
            ("decoded-map-key",inner_key),
            ("decoded-choice",wire({},choice=key).replace(key,"\\u0066"+key[1:])),
            ("renderer-nested-value",wire({"items":[{"query":renderer}]})),
            ("renderer-nested-key",wire({"items":[{renderer:"value"}]})),
        )

        async def invoke(name, raw):
            call="call-"+name
            before=len(frames)
            event=dict(type="response.output_item.done",item=dict(type="function_call",name="studio_native",
                                                                  call_id=call,arguments=raw))
            parsed=await relay.delegation(event)
            self.assertIsNotNone(parsed)
            relay._native_call=call
            await relay._native_read(parsed["item"])
            self.assertEqual([f["type"] for f in frames[before:]],["response.item.create","response.create"])
            self.assertEqual(frames[before]["item"]["call_id"],call)
            self.assertNotIn(call,relay.pending)
            self.assertIsNone(relay._native_call)
            self.assertFalse(native.close.called)
            return json.loads(frames[before]["item"]["output"])

        for name,raw in cases:
            with self.subTest(name=name):
                native.choose.reset_mock()
                self.assertEqual(await invoke(name,raw),{"state":"unavailable"})
                native.choose.assert_not_called()
        selected={"query":'普通 "quoted" \\ details',"filters":[{"count":2}]}
        native.choose.reset_mock()
        self.assertEqual((await invoke("ordinary",wire(selected)))["state"],"read")
        native.choose.assert_called_once_with("operation","call-ordinary",selected)
