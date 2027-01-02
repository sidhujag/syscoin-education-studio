"""Pro R5: shared payer room and separate standing goal money must both leave a decision."""
import json,os
from unittest import TestCase
from unittest.mock import patch
from studio import agent_files,agent_inference as ai,agent_models,agent_semantic as semantic,agent_iterative,agent_assignment,agent_local
from studio.agent import Agent
from tests import test_agent_semantic as sem,test_agent_assignment as assigned
from tests.borrowed_fixture import setup_fixture

class LargeGoalMoney(TestCase):
    connection=sem.SemanticFiles.connection
    grant=sem.SemanticFiles.grant
    call=sem.SemanticFiles.call
    file=sem.SemanticFiles.file
    def execute(self,budget,expect,*,read=False):
        case=setup_fixture(self,assigned.Assigned())
        approve=case.approve
        case.approve=lambda **kw:approve(allow_paid=True,**kw)
        case.prepare(calls=8,model_calls=12)
        self.a=case.agent
        self.posts=[]
        self.on_connect=lambda:None
        self.on_read=lambda:None
        self.bad=""
        self.dynamic_usage=False
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":sem.KEY},clear=False))
        self.enterContext(patch.object(semantic,"HTTPSConnection",self.connection))
        route="openai:gpt-5.4-mini"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer="self",private=True,calls=20,budget_micros=100000,
                     key_env="OPENAI_API_KEY",input_rate=1,output_rate=1)
        self.grant(payer="self",calls=20,budget_micros=100000,input_rate=3000)
        self.a.prefer(route,effort="low")
        self.a.continuation(dict(route=route,effort="low",steps=5,budget_micros=budget))
        body_text="ocean vessel "*650
        item=self.file(body_text)
        goal=case.start()
        views=[]
        def choose(selected,prompt,**kw):
            if selected==sem.ROUTE:return assigned._native_complete(selected,prompt,**kw)
            self.assertEqual(selected,route)
            body=json.loads(prompt)
            tool=next(f for f in kw["functions"] if f["name"]==agent_files.NAME)
            actions=tool["parameters"]["properties"]["action"]["enum"]
            views.append(body.get("previous_local_results",{}))
            if len(views)==1:
                self.assertIn("semantic",actions)
                return agent_models.native_turn("",self.call(item),kw["functions"]),(30,8)
            result=body["previous_local_results"][agent_files.NAME]["result"]
            if result.get("state")=="held":
                self.assertFalse(self.posts)
                return assigned.task_update("The selected helper was held."),(30,8)
            self.assertEqual(result["sha256"],item["sha256"])
            if read and len(views)==2:
                match=result["matches"][0]
                self.assertIn("ocean vessel",match["text"])
                action=self.call(item,"read-selected")
                action["arguments"].update(action="read",name="",text="",offset=match["offset"])
                return agent_models.native_turn("",action,kw["functions"]),(30,8)
            if read:
                self.assertIn("ocean vessel",result["text"])
            return assigned.task_update("Checked the exact selected reference."),(30,8)
        case.model.side_effect=choose
        states=[]
        for _ in range(5):
            state=case.wake()
            states.append(state)
            if state in ("waiting","completed","held","unknown","failed"):break
        def snapshot():
            with self.a.store() as db:
                rows=[dict(r) for r in db.execute("""SELECT r.kind,r.route,r.state,r.reserve,r.cost,r.request_id,r.proposed,r.text
                  FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
                  WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
                state=db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0]
                used,unknown=agent_assignment._counts(db,self.a.actor,goal)
            self.assertFalse(unknown)
            return rows,state
        rows,state=snapshot()
        helper=[r for r in rows if r["kind"]=="helper"]
        if helper:
            self.assertEqual(len(helper),1)
            self.assertEqual(len(self.posts),1)
            effect=next(e["result"] for e in json.loads(rows[0]["proposed"])["own_effects"] if e["name"]==agent_files.NAME)
            self.assertEqual(effect["state"],"completed")
            self.assertEqual((effect["id"],effect["sha256"]),(item["id"],item["sha256"]))
            self.assertGreater(sum(len(m["text"]) for m in effect["matches"]),3000)
            raw=body_text.encode()
            for match in effect["matches"]:
                self.assertEqual(raw[match["offset"]:match["end_offset"]].decode(),match["text"])
            match=effect["matches"][0]
            local=Agent(self.a.path).file("read",id=item["id"],sha256=item["sha256"],offset=match["offset"])
            self.assertTrue(local["text"].startswith(match["text"]))
            if read and hasattr(agent_files,"compact_result_prompt"):
                packet=json.dumps(dict(previous_local_results={agent_files.NAME:dict(ok=True,result=effect)}))
                with self.a.store() as db:
                    self.assertIsNotNone(agent_files.compact_result_prompt(db,self.a.actor,packet))
                changed=self.a.file("append",id=item["id"],sha256=item["sha256"],offset=item["bytes"],text=" changed")
                self.assertNotEqual(changed["sha256"],item["sha256"])
                with self.a.store() as db:
                    self.assertIsNone(agent_files.compact_result_prompt(db,self.a.actor,packet))
                with self.assertRaises(ValueError):
                    self.a.file("read",id=item["id"],sha256=item["sha256"],offset=match["offset"])
        else:
            self.assertFalse(self.posts)
        if expect=="baseline-held":
            self.assertEqual(state,"held")
            self.assertEqual(case.history()["task"]["state"],"working")
            before=[r["request_id"] for r in rows]
            at=agent_local.now()
            with patch.object(agent_local,"now",return_value=at+86401):
                case.wake()
            after,state=snapshot()
            self.assertEqual(state,"held")
            self.assertEqual([r["request_id"] for r in after],before)
            self.assertEqual(len(self.posts),1)
        else:
            self.assertEqual(state,"completed")
            self.assertEqual(case.history()["task"]["state"],"submitted")
            self.assertEqual(len(self.posts),0 if expect=="helper-held" else 1)
            if expect=="compact":
                self.assertEqual(len(views),2)
                projected=views[1][agent_files.NAME]["result"]
                self.assertTrue(projected["text_omitted"])
                self.assertEqual(projected["matches"],[{k:v for k,v in m.items() if k!="text"} for m in effect["matches"]])
            elif expect=="full":
                result=views[1][agent_files.NAME]["result"]
                self.assertGreater(sum(len(m["text"]) for m in result["matches"]),3000)
        self.assertNotIn("ocean vessel",str(case.history()["events"]))
        compact=[{k:v for k,v in r.items() if k not in ("proposed","text")} for r in rows]
        print("LARGE_GOAL_MONEY",expect,budget,states,state,len(self.posts),[len(json.dumps(v)) for v in views],json.dumps(compact),flush=True)
        return compact

    def test_large_result_current_allowance(self):
        full=self.execute(100000,"full")
        first,helper,answer=full
        self.assertEqual([r["kind"] for r in full],["ordinary","helper","ordinary"])
        cost=lambda row:max(row["reserve"] or 0,row["cost"] or 0)
        tight=cost(first)+cost(helper)+first["reserve"]
        self.assertGreater(cost(first)+cost(helper)+answer["reserve"],tight)
        self.execute(tight-1,"helper-held")
        self.execute(tight,"baseline-held" if os.environ["LARGE_GOAL_LANE"]=="baseline" else "compact")
        self.execute(100000,"full",read=True)
