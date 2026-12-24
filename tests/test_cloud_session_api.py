"""Bounded private managed-session read route grammar; no hosted dispatcher."""
from types import SimpleNamespace as NS
from unittest import TestCase
from studio import cloud_session_api as reads

SESSION="/v1/agents/sessions/$SESSION_ID"
BASE=SESSION+"/subagents"
SCOPE="/v1/agents/sessions/sess_one"
HELPER=SCOPE+"/subagents"
TURN=SCOPE+"/turns/root"


def call(path=BASE,ident="read_1",**arguments):
    return dict(name=reads.NAME,type="function_call",call_id=ident,turn_id="root",
                arguments=dict({"method":"GET","path":path},**arguments))


class Contract(TestCase):
    def test_discovered_templates_match_parser_and_exclude_writes_or_broader_reads(self):
        group=NS(enabled=True,max_concurrent_subagents=1)
        remote=NS(id="sess_one",agent=NS(id="parent",multi_agent=group,tools=[NS(**reads.schema())]))
        names={op["path"] for op in reads.operations()}
        self.assertEqual(names,{SESSION,BASE,BASE+"/$SUBAGENT_ID",
            *(prefix+suffix for prefix in (SESSION,BASE+"/$SUBAGENT_ID")
              for suffix in ("/turns","/turns/<turn_id>","/items","/turns/<turn_id>/items"))})
        for op in reads.operations():
            self.assertEqual(op["method"],"GET")
            path=op["path"].replace("<turn_id>","example")
            result=reads.arguments(remote,1,call(path)["arguments"])
            self.assertEqual(result.path,path)
        for path in (SESSION+"/artifacts",SESSION+"/turns/x/items/other",SESSION+"/traces",
                     SESSION+"/turns/answer?after=x",SESSION+"/events",SESSION+"/memory",
                     SESSION+"/items/",SESSION+"/turns/other%2Fitems",SESSION+"/turns/../items",
                     "/v1/agents/sessions/another/turns",BASE+"/child/turns/t/items/extra"):
            with self.subTest(path=path),self.assertRaises(ValueError):
                reads.arguments(remote,1,call(path)["arguments"])

    def test_exact_relative_route_allowlist(self):
        group=NS(enabled=True,max_concurrent_subagents=1)
        remote=NS(id="sess_one",agent=NS(id="parent",multi_agent=group,tools=[NS(**reads.schema())]))
        for path in (BASE,BASE+"/$SUBAGENT_ID",HELPER+"/child",BASE[3:]+"/child/turns/t2",
                     BASE+"/child/turns",BASE+"/child/items"):
            result=reads.arguments(remote,1,call(path)["arguments"])
            self.assertEqual(result,reads.Request("sess_one","parent",path))
        for path in ("https://api.openai.com"+BASE,"//elsewhere.invalid"+BASE,BASE+"?after=private",
                     BASE+"#id",BASE+"/../sessions",BASE+"/%2e",BASE+"/a%2fb",BASE+"/child/messages",
                     BASE+"/child/items/all",BASE+"/child/turns/t1/events",BASE+"/child/turns//t1",
                     BASE+"/child\n",BASE+"/child/",HELPER.replace("sess_one","other"),"/v1/agents/sessions",
                     "/v1/agents/memory_stores","/v1/responses",BASE+"/"+("a"*181),None):
            with self.subTest(path=path),self.assertRaises(ValueError):
                reads.arguments(remote,1,call(path)["arguments"])
        for kw in (dict(method="POST"),dict(method="DELETE"),dict(method="get"),dict(headers={}),
                   dict(body=""),dict(limit=100),dict(api_key="private"),dict(url=BASE)):
            with self.assertRaises(ValueError):
                reads.arguments(remote,1,call(**kw)["arguments"])
        for helpers in (0,2):
            with self.assertRaises(ValueError):
                reads.arguments(remote,helpers,call()["arguments"])
        remote.agent.tools=[]
        with self.assertRaises(ValueError):
            reads.arguments(remote,1,call()["arguments"])
