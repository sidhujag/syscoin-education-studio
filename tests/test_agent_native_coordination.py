"""Real provider-wire completion over an isolated signed Studio workspace."""
import json
from unittest import TestCase
from studio import agent_inference, agent_memory, agent_models, agent_recall
from tests import provider_fixtures as http
from tests import test_agent_initiative as fixture
LOCAL,NEED=fixture.LOCAL,fixture.NEED


class NativeCoordination(TestCase):
    setUp=fixture.Initiative.setUp
    grant=fixture.Initiative.grant
    approve=fixture.Initiative.approve
    status=fixture.Initiative.status
    wake=fixture.Initiative.wake

    def respond(self,text="",calls=()):
        msg=dict(role="assistant",content=text)
        if calls:
            msg["tool_calls"]=[dict(id=f"native-{i}",type="function",
                function=dict(name=name,arguments=json.dumps(args))) for i,(name,args) in enumerate(calls)]
        self.local.getresponse.return_value=http.reply(dict(model="offline",choices=[dict(
            finish_reason="tool_calls" if calls else "stop",message=msg)],
            usage=dict(prompt_tokens=93,completion_tokens=17)))

    def test_natural_board_text_stays_local_and_is_recalled_by_next_private_turn(self):
        self.grant()
        a=self.w.reopen(0);a.memory(enabled=True)
        self.approve()
        marker='VIOLET-1982 is my own thought about {"action":"new_need"}; no board post.'
        self.respond(marker)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(self.b.sync()["records"],[])
        wire=json.loads(self.local.request.call_args.kwargs["body"])
        self.assertNotIn("response_format",wire)
        self.assertIn("board_action",[t["function"]["name"] for t in wire["tools"]])
        a=self.w.reopen(0)
        with a.store() as db:
            rows=list(agent_recall._model_observations(db,a))
            self.assertEqual(len(rows),1,rows)
            self.assertEqual(rows[0][4][-1],marker)
            self.assertIsNotNone(agent_recall.record_pin(db,rows[0][0],a))
            request=rows[0][0].removeprefix("model:")
            raw=db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0]
            self.assertIn("own_context",json.loads(raw))
            self.assertNotIn("own_context",agent_inference.receipt(db,a.actor,request)["proposal"])
        self.assertIn("VIOLET-1982",str(a.history("VIOLET-1982")))
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from studio.agent import Agent
        with TemporaryDirectory() as folder:
            archive=Path(folder)/"export.json"
            a.export(archive)
            self.assertNotIn("VIOLET-1982",archive.read_text())
            self.assertNotIn("own_context",archive.read_text())
            restored=Agent.restore(Path(folder)/"restored.db",archive)
            request=rows[0][0].removeprefix("model:")
            with a.store() as db:
                original=agent_inference.receipt(db,a.actor,request)
            with restored.store() as db:
                receipt=agent_inference.receipt(db,restored.actor,request)
                self.assertEqual((receipt["state"],receipt["usage_ref"],receipt["tokens"]),
                    (original["state"],original["usage_ref"],original["tokens"]))
                self.assertEqual((receipt["text"],receipt["proposal"]),("",None))
                self.assertEqual(list(agent_recall._model_observations(db,restored)),[])
            self.assertIn("VIOLET-1982",str(a.history("VIOLET-1982")))
        self.respond("I remember it.")
        g=a.goal("VIOLET-1982",text="Recall your earlier experience.")
        self.assertEqual(a.run(goal=g,route=LOCAL)["state"],"completed")
        prompt=json.loads(self.local.request.call_args.kwargs["body"])["messages"][-1]["content"]
        projected=str(json.loads(prompt))
        self.assertIn(marker,projected)
        self.assertEqual(projected.count(marker),1)
        self.assertEqual(self.local.request.call_count,2)

    def test_native_board_action_only_explicit_shared_content_and_private_reason(self):
        self.grant();a=self.w.reopen(0);a.memory(enabled=True);self.approve()
        thought="MAPLE-3087 is my own private planning context."
        args=dict(NEED);args["choice"]=args.pop("action")
        self.respond(thought,[("board_action",args)])
        self.assertEqual(self.wake(),"ready");self.assertEqual(self.status()["last"],"posted")
        record,=self.b.sync()["records"]
        self.assertEqual((record["kind"],record["title"],record["body"]),("opportunity",NEED["title"],NEED["text"]))
        self.assertNotIn("MAPLE-3087",str(record))
        self.assertIn(thought,str(a.history("MAPLE-3087")))
        self.assertEqual(self.local.request.call_count,1)

    def test_native_optional_own_reflection_needs_no_board_effect(self):
        self.grant();a=self.w.reopen(0);a.memory(enabled=True);self.approve()
        note=dict(topic="ORCHID observer",insight="I should compare the checked artifact against the observed run.",
            summary="Compare actual artifact.",feeling="",performance=None,importance="normal")
        self.respond("",[("remember_reflection",note)])
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"local")
        self.assertEqual(self.b.sync()["records"],[])
        self.assertEqual(self.wake(),"waiting")
        lesson,=a.reflections("ORCHID observer")
        self.assertEqual(lesson["insight"],note["insight"])
        with a.store() as db:
            self.assertEqual(list(agent_recall._model_observations(db,a)),[])
        self.assertEqual(self.local.request.call_count,1)

    def test_own_recorded_text_and_explicit_reflection_retire_with_original_discard(self):
        self.grant()
        a,source=fixture.Initiative._local_speech(self)
        self.approve(calls=1)
        own="BIRCH-4691 is my conclusion from the observed partial source."
        note=dict(topic="BIRCH remembered",insight="The earlier observation suggests an independent guard.",
            summary="Guard derived from observation.",feeling="",performance=None,importance="normal")
        self.respond(own,[("remember_reflection",note)])
        from studio import agent_initiative
        self.assertEqual(agent_initiative.idle(a,transport=self.w.transport),"completed")
        wire=json.loads(self.local.request.call_args.kwargs["body"])
        self.assertIn("Tentative local speech datum",str(wire))
        self.assertIn(own,str(a.history("BIRCH-4691")))
        self.assertTrue(a.reflections("BIRCH remembered"))
        with a.store() as db:
            rows=list(agent_recall._model_observations(db,a)); self.assertEqual(len(rows),1)
            ident=rows[0][0]; request=ident.removeprefix("model:")
            original=agent_inference.receipt(db,a.actor,request)["text"]
        a.consume_observations([source],retain=False)
        a=self.w.reopen(0)
        with a.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,ident,a))
            self.assertEqual(agent_inference.receipt(db,a.actor,request)["text"],original)
        self.assertNotIn(own,str(a.history("BIRCH-4691")))
        self.assertFalse(a.reflections("BIRCH remembered"))
        self.assertEqual(self.b.sync()["records"],[])
        self.assertEqual(self.local.request.call_count,1)
