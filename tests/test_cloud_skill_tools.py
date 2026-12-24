"""Scripted Responses and managed-session transports over real synthetic workspaces."""
import json
from unittest import TestCase

from studio import client_provider, cloud_skill_tools as wire
from tests import provider_fixtures as http
from tests.test_org_skills import PUBLIC

MODEL = "gpt-6.3-astra"
SKILL = dict(id=1,revision=1,field="source_words",steps=["delta","absolute","max"])
END = dict(title="Checked",report="Compared the public excerpts.",focus="Review the findings.",
           outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",reference="",
           team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""),
           project=dict(action="",id=0,title="",body="",status="",lead_id=""),
           deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))


def loaded():
    return [dict(type="reasoning",id="rs_1",summary=[],encrypted_content="opaque"),
            dict(type="tool_search_call",id="ts_1",execution="server",status="completed",
                 call_id=None,arguments={"paths":[wire.NAMESPACE]}),
            dict(type="tool_search_output",id="tso_1",execution="server",status="completed",
                 call_id=None,tools=wire.tools([SKILL])[:1])]


def program():
    return dict(type="program",id="prog_1",call_id="call_prog",fingerprint="opaque",
                code="text(await tools.studio_skills.skill_1_v1({refs:['aida-memory','architecture']}))")


def finished():
    return dict(type="program_output",id="out_1",call_id="call_prog",result='{"ok":true}',status="completed")


def function(n=1, nested=True):
    data = dict(type="function_call",id=f"fc_{n}",call_id=f"call_{n}",namespace=wire.NAMESPACE,
                name="skill_1_v1",arguments=json.dumps({"refs":PUBLIC}))
    if nested:
        data["caller"] = {"type":"program","caller_id":"call_prog"}
    return data


def final():
    value = http.response(END)
    value["output"].insert(0,finished())
    return value


class CloudSkillTools(TestCase):
    def parse(self,items,*,continuation=None,allow=True):
        return wire.parse(items,[SKILL],client_provider._unique,continuation=continuation,allow=allow)

    def test_native_deferred_search_only_when_supported_and_authorized(self):
        tools=wire.tools([SKILL])
        self.assertEqual([t["type"] for t in tools],["namespace","tool_search","programmatic_tool_calling"])
        fn=tools[0]["tools"][0]
        self.assertTrue(fn["defer_loading"] and fn["strict"])
        self.assertEqual(fn["allowed_callers"],["direct","programmatic"])
        self.assertEqual(wire.offered(dict(skills=[SKILL]),MODEL),[SKILL])
        for context,model in ((dict(skills=[SKILL]),"test"),(dict(skills=[SKILL],simulation=True),MODEL),({},MODEL)):
            self.assertFalse(wire.offered(context,model))
        with self.assertRaises(ValueError):
            self.parse([*loaded(),function(nested=False)],allow=False)

    def test_direct_call_preserves_exact_output_and_call_identity(self):
        output=[*loaded(),function(nested=False)]
        batch=self.parse(output)
        self.assertFalse(batch.another_batch)
        self.assertEqual(batch.items,output)
        returned=batch.follow_up("context",[{"ok":True}])
        self.assertEqual(returned[1:-1],output)
        self.assertEqual(returned[-1]["call_id"],"call_1")
        self.assertEqual(json.loads(returned[-1]["output"]),{"ok":True})

    def test_reject_unknown_version_missing_inventory_unexpected_arguments_or_caller(self):
        for output in ([function(nested=False)], [*loaded(),function()],
                       [*loaded(),program(),dict(function(),caller={"type":"program","caller_id":"wrong"})],
                       [*loaded(),program(),dict(function(),arguments='{"refs":["a"],"actor":"marketing"}')],
                       [*loaded(),program(),dict(function(),arguments='{"refs":["a"],"refs":["b"]}')],
                       [*loaded(),program(),dict(function(),name="skill_1_v2")],
                       [*loaded(),program(),dict(function(),name="search_studio")],
                       [*loaded(),program(),function(),function()],
                       [*loaded(),program(),*[function(i) for i in range(5)]],
                       [*loaded(),dict(program(),fingerprint=""),function()],
                       [*loaded(),program(),dict(finished(),status="incomplete"),*http.response()["output"]]):
            with self.subTest(count=len(output)),self.assertRaises(ValueError):
                self.parse(output)

    def test_program_continuation_depth_and_receipt_identity_remain_bounded(self):
        first=self.parse([*loaded(),program(),function(1)])
        self.assertTrue(first.another_batch)
        second=self.parse([function(2)],continuation=(first,[{"ok":True}]))
        self.assertFalse(second.another_batch)
        self.assertEqual(second.depth,2)
        self.assertEqual(second.outputs([{"ok":True}])[0]["caller"],function(2)["caller"])
        with self.assertRaises(ValueError):
            self.parse([function(3)],continuation=(second,[{"ok":True}]))
        with self.assertRaises(ValueError):
            self.parse([function(1)],continuation=(first,[{"ok":True}]))
