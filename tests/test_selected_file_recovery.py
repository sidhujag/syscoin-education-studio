"""Consume a shortened file result by reading the exact requested bytes across cold restarts."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_semantic as sem
from tests.test_agent_iterative import native_reply
from studio import agent_inference as ai,agent_models,agent_iterative,agent_files
from studio.agent import Agent

class Compact(TestCase):
    def execute(self,label,cap=100000,interrupt=False,expect_compact=False):
        f=setup_fixture(self,sem.SemanticFiles())
        route="openai:gpt-5.4-mini"
        with f.a.store(write=True) as db:
            ai.grant(db,f.a.actor,route=route,payer="semantic-payer",private=True,calls=12,
                     key_env="OPENAI_API_KEY",input_rate=1,output_rate=1,budget_micros=100000)
        f.grant(calls=12,input_rate=1000,budget_micros=100000)
        tail="海洋 vessel"
        body='"\\'*2000+"ocean vessel "+tail
        item=f.file(body)
        goal=f.a.goal("Quote the ending.",text=f"Identify the last {len(tail.encode())} bytes of the selected file.",
             loop=dict(route=route,effort="low",steps=5,budget_micros=cap))
        original=agent_models.complete
        modes=[]
        def choose(selected,prompt,**kw):
            if selected==sem.ROUTE:return original(selected,prompt,**kw)
            packet=json.loads(prompt);print("PROMPT",len(prompt.encode()),tuple(packet),kw.get("limit"),flush=True)
            kw["before_post"]()
            if not modes:
                modes.append(label)
                call=f.call(item,"selection")
                if label=="read":call["arguments"].update(action="read",name="",text="")
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            result=packet["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(result["sha256"],item["sha256"])
            if result.get("text_omitted"):
                modes.append("compact")
                self.assertNotIn("text",result)
                self.assertTrue(all("text" not in match for match in result.get("matches",())))
                self.assertEqual(len(modes),2)
                call=f.call(item,"get-tail")
                self.assertEqual((result["bytes"]-len(tail.encode()),len(tail.encode())),(4013,13))
                call["arguments"].update(action="read",name="",text="",offset=4013)
                return agent_models.native_turn("",call,kw["functions"]),(30,8)
            if "compact" in modes:
                from studio.agent_context import HISTORY_HINT
                self.assertNotIn("earlier_local_results",packet)
                self.assertEqual((result["offset"],result["next_offset"],result["text"]),(4013,4026,tail))
                self.assertIn(HISTORY_HINT,kw["instructions"])
            modes.append("exact")
            self.assertIn(tail,json.dumps(result,ensure_ascii=False))
            return native_reply("answer",tail)
        states=[]
        with patch.object(agent_models,"complete",side_effect=choose):
            for k in range(6):
                if interrupt and k==1:
                    with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("lost checkpoint")):
                        with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                            Agent(f.a.path).run(goal=goal,steps=1)
                    states.append("interrupted")
                    continue
                out=Agent(f.a.path).run(goal=goal,steps=1)
                states.append(out["state"]);print("STEP",k,out.get("reason"),flush=True)
                if out["state"]!="ready":break
        with f.a.store() as db:
            rows=[tuple(r) for r in db.execute("SELECT kind,state,reserve FROM agent_model_runs ORDER BY rowid")]
            local=[ai.receipt(db,f.a.actor,r[0]).get("local_results",{}).get(agent_files.NAME)
                for r in db.execute("SELECT request_id FROM agent_model_runs WHERE kind=\'ordinary\' AND state=\'completed\' ORDER BY rowid")]
        selected=[r["result"] for r in local if r]
        self.assertEqual(len(selected),2 if expect_compact else 1)
        self.assertEqual(selected[0]["sha256"],item["sha256"])
        self.assertTrue(selected[0].get("text") or selected[0].get("matches"))
        if expect_compact:
            self.assertEqual((selected[1]["offset"],selected[1]["next_offset"],selected[1]["text"]),(4013,4026,tail))
        print("goal",cap,"states",states,"views",modes,"embedding posts",len(f.posts),"ledger",rows,flush=True)
        self.assertEqual(states[-1],"completed")
        self.assertEqual(out["text"],tail)
        self.assertEqual(len(f.posts),int(label=="semantic"))
        self.assertEqual(modes,[label,*(["compact"] if expect_compact else []),"exact"])
        self.assertLessEqual(sum(r[2] for r in rows),cap)
        return sum(r[2] for r in rows)
    def check(self,label):
        broad=self.execute(label)
        for delta,interrupt in [(2,False),(2,True),(1,False)]:
            with self.subTest(delta=delta,restart=interrupt):
                self.execute(label,broad-delta,interrupt,expect_compact=delta==2)
    def test_read_resume(self):self.check("read")
    def test_semantic_resume(self):self.check("semantic")
