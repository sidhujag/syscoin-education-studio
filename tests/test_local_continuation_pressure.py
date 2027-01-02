"""Current exact history and brief precede an optional earlier local result."""
import json
from studio import agent_context,agent_files,agent_models,agent_recall
from studio.agent import Agent
from tests.test_agent_final_context_bytes import FinalContextBytes,practice
from tests.native_work_fixture import NativeMemoryFixture
from tests.test_agent_files import args
from unittest.mock import patch

class LocalOutcomeBudget(FinalContextBytes):
    def pressure(self,selected):
        a=self.agent
        raw="OLDER-SELECTED-315003 "+"r"*7800
        item=a.file("create",name="older.txt",text=raw)
        ids=[self.note,self.incoming,self.outgoing,self.tool]
        selector=dict(query="",cursor="",open=ids)
        with a.store() as db:
            page,pin=agent_recall.capture_page(db,a,selector)
        brief="Current work detail. "*(54000//21)
        goal=a.goal("Current investigation",text=brief,
                    loop=dict(route=practice.ROUTE,effort="low",steps=5,budget_micros=0))
        seen=[]
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            n=len(seen)+1
            seen.append(packet)
            self.assertLessEqual(len(prompt.encode()),64000)
            if n==1:
                if selected:
                    return agent_models.native_turn("",dict(id="read-selected",name=agent_files.NAME,
                        arguments=args("read",id=item["id"],sha256=item["sha256"])),kw["functions"]),(30,8)
                return practice.response("reconsider","Continue.")
            if n==2:
                if selected:
                    self.assertIn("OLDER-SELECTED-315003",prompt)
                return practice.response("reconsider",selector)
            self.assertEqual(n,3)
            current=packet.get("brief","")
            visible=current.get("text","") if isinstance(current,dict) else current
            print("LOCAL_OUTCOME_BUDGET",selected,"fresh",len(brief.encode()),"visible",len(visible.encode()),
                  "excerpt",isinstance(current,dict),"older","earlier_local_results" in packet,
                  "packet",len(prompt.encode()),"keys",list(packet),flush=True)
            # Mandatory selected page is always the exact requested records,
            # either carried raw or as the existing reflection wrappers.
            if "items" in packet.get("local_history",{}):
                self.assertEqual(packet["local_history"],page)
            else:
                self.assertEqual(packet["local_history"],{k:v for k,v in page.items() if k!="items"})
                records=[card["record"] for card in packet["your_memory"]["reminders"] if card["kind"]=="history"]
                self.assertEqual(records,page["items"])
            self.assertTrue(brief.startswith(visible))
            self.assertEqual(visible,brief)
            if selected:
                self.assertNotIn(raw,prompt)
                self.assertEqual(kw["instructions"].count(agent_context.HISTORY_HINT),1)
            return practice.response("answer","Reviewed the selected page.")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as m:
            self.assertEqual(a.run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(a.path).run(goal=goal,steps=1)["state"],"ready")
            result=Agent(a.path).run(goal=goal,steps=1)
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(result["text"],"Reviewed the selected page.")
            self.assertEqual(m.call_count,3)
        self.assertEqual(len(seen),3)

    def test_no_earlier_result_keeps_full_brief(self):self.pressure(False)
    def test_earlier_result_cannot_clip_current_brief(self):self.pressure(True)
