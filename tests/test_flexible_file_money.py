"""Qualification: actual flexible file-result continuation and current revision."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_files,agent_inference as ai,agent_iterative,agent_models
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_semantic import SemanticFiles,ROUTE
from tests.test_agent_iterative import native_reply

class FlexibleFileMoney(TestCase):
    def run_case(self,body,rate,budget,expect):
        f=setup_fixture(self,SemanticFiles())
        route="openai:gpt-5.4-mini"
        with f.a.store(write=True) as db:
            ai.grant(db,f.a.actor,route=route,payer="semantic-payer",private=True,calls=12,
                     key_env="OPENAI_API_KEY",input_rate=rate,output_rate=rate,budget_micros=100000)
        f.grant(payer="semantic-payer",calls=12,input_rate=3000,budget_micros=100000)
        item=f.file(body)
        goal=f.a.goal("Inspect the specified file.",text="Review this file.",
             loop=dict(route=route,effort="low",steps=4,budget_micros=budget))
        original=agent_models.complete
        seen=[];posted=[];changed=[]
        def model(selected,prompt,**kw):
            if selected==ROUTE:return original(selected,prompt,**kw)
            self.assertEqual(selected,route)
            packet=json.loads(prompt)
            seen.append((packet,kw["limit"]))
            if len(seen)==1:
                kw["before_post"]()
                posted.append(1)
                return agent_models.native_turn("",f.call(item),kw["functions"]),(30,8)
            result=packet["previous_local_results"][agent_files.NAME]["result"]
            self.assertEqual(result["sha256"],item["sha256"])
            if expect=="stale":
                self.assertTrue(result["text_omitted"])
                changed.append(Agent(f.a.path).file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text=" updated"))
            kw["before_post"]()
            posted.append(2)
            return native_reply("answer","Considered the selected file.")
        with patch.object(agent_models,"complete",side_effect=model):
            self.assertEqual(f.a.run(goal=goal,steps=1)["state"],"ready")
            result=Agent(f.a.path).run(goal=goal,steps=1)
        with f.a.store() as db:
            rows=[dict(r) for r in db.execute("""SELECT r.kind,r.state,r.reserve,r.cost,r.proposed
              FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
        self.assertEqual(len(f.posts),1)
        self.assertEqual(len(seen),2)
        effect=next(e["result"] for e in json.loads(rows[0]["proposed"])["own_effects"] if e["name"]==agent_files.NAME)
        original_matches=effect["matches"]
        for match in original_matches:
            self.assertEqual(body.encode()[match["offset"]:match["end_offset"]].decode(),match["text"])
        projection=seen[1][0]["previous_local_results"][agent_files.NAME]["result"]
        if expect=="stale":
            self.assertEqual(posted,[1])
            self.assertNotEqual(changed[0]["sha256"],item["sha256"])
            self.assertNotEqual(result["state"],"completed")
        else:
            self.assertEqual(posted,[1,2])
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual([r["kind"] for r in rows],["ordinary","helper","ordinary"])
            self.assertLessEqual(sum(max(r["reserve"] or 0,r["cost"] or 0) for r in rows),budget)
        if expect in ("full","flex-full"):
            self.assertEqual(projection["matches"],original_matches)
            self.assertNotIn("text_omitted",projection)
        else:
            self.assertTrue(projection["text_omitted"])
            self.assertEqual(projection["matches"],[{k:v for k,v in m.items() if k!="text"} for m in original_matches])
        if expect=="flex-full":
            self.assertLess(seen[1][1],1024)
        print("FLEX_FILE_MONEY",rate,budget,expect,[n for _,n in seen],posted,
              [(r["kind"],r["state"],r["reserve"],r["cost"]) for r in rows],flush=True)
        return rows

    @staticmethod
    def tight(rows):
        first,helper,answer=rows
        return max(first["reserve"],first["cost"] or 0)+max(helper["reserve"],helper["cost"] or 0)+first["reserve"]

    def test_short_full_result_uses_exact_flexible_output(self):
        body="ocean vessel"
        rows=self.run_case(body,1,100000,"full")
        self.run_case(body,1,self.tight(rows),"flex-full")

    def test_multilingual_compact_and_actual_current_dispatch(self):
        body="ocean vessel"+" 海洋资料 "*480
        rows=self.run_case(body,5,100000,"full")
        self.run_case(body,5,self.tight(rows),"compact")
        body="ocean vessel "*650
        rows=self.run_case(body,1,100000,"full")
        self.run_case(body,1,self.tight(rows),"stale")
