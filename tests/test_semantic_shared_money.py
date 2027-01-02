"""Signed synthetic browser → private worker → exact source → model → sender, offline."""
import json,os
from unittest import TestCase
from unittest.mock import patch
from studio import agent_files,agent_arrival_mail as mail,agent_models,agent_semantic,agent_inference as ai,org_store
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_worker_mail as worker, test_agent_shared_documents as docs,test_agent_semantic as sem

class RoundTrip(TestCase):
    _owner=docs.Documents._owner
    _send_owner=docs.Documents._send_owner
    _body=docs.Documents._body
    connection=sem.SemanticFiles.connection
    grant=sem.SemanticFiles.grant
    def fixture(self,cap,helper,budget,helper_budget,*,free=False,cross_payer=False):
        f=setup_fixture(self,worker.IndependentMail())
        send=f.place(docs.ORIGIN)
        self.a=f.a
        self.team=f.p
        self._owner()
        self.enterContext(patch.dict(os.environ,{"OPENAI_API_KEY":sem.KEY},clear=False))
        self.posts=[]
        self.on_connect=lambda:None
        self.on_read=lambda:None
        self.bad=""
        self.dynamic_usage=False
        self.enterContext(patch.object(agent_semantic,"HTTPSConnection",self.connection))
        route="llama:semantic-native" if free else "openai:gpt-5.4-mini"
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route=route,payer="semantic-payer",private=True,calls=cap,budget_micros=budget,
                     **({} if free else dict(key_env="OPENAI_API_KEY",input_rate=1,output_rate=1)))
        self.grant(calls=helper,input_rate=3000,budget_micros=helper_budget,
                   payer="unrelated-payer" if cross_payer else "semantic-payer")
        self.a.prefer(route,effort="low")
        self.a.continuation(dict(route=route,effort="low",steps=8,budget_micros=100000))
        return f,send

    def case(self,cap,helper,group=False,*,budget=100,helper_budget=100000,free=False,cross_payer=False,expected_posts=None):
        f,send=self.fixture(cap,helper,budget,helper_budget,free=free,cross_payer=cross_payer)
        room=f.owner("create_group",title="Limit test",members=["coordinator",f.member])["group_id"] if group else None
        data=self._body(b"ocean vessel","schedule.txt")
        self._send_owner("upload",data)
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        payload=dict(version=version,request_id="search-doc",media=[data["id"]],body="Find the transport type in this attachment.")
        if group:payload.update(group_id=room,revision=1,body="@Leo Grey "+payload["body"])
        else:payload["member_id"]=f.member
        event=self._send_owner("group-message" if group else "message",payload)["event_id"]
        original=agent_models.complete
        turns=[]
        enabled=[]
        local_item={}
        def complete(route,prompt,**options):
            if route==sem.ROUTE:return original(route,prompt,**options)
            payload=json.loads(prompt)
            turns.append(payload)
            if len(turns)==1:
                item,=payload["shared_files"]["files"]
                return agent_models.NativeTurn("",dict(id="read-file",name="import_shared_file",arguments=dict(slot=0,sha256=item["sha256"]))),(30,8)
            if len(turns)==2:
                local=payload["local_history"]["imported_file"]
                local_item.update(local)
                menu=next(o for o in options["functions"] if o["name"]=="local_file")["parameters"]["properties"]["action"]["enum"]
                self.assertIn("read",menu)
                use="semantic" in menu
                enabled.append(use)
                args=dict(action="semantic" if use else "read",id=local["id"],sha256=local["sha256"],offset=0,
                    text="transportation" if use else "",name=sem.ROUTE if use else "")
                return agent_models.native_turn("",dict(id="find",name="local_file",arguments=args),options["functions"]),(30,8)
            result=payload["previous_local_results"]["local_file"]["result"]
            if result.get("state")=="held":
                self.assertFalse(self.posts)
                args=dict(action="read",id=local_item["id"],sha256=local_item["sha256"],offset=0,text="",name="")
                return agent_models.native_turn("",dict(id="read-after-hold",name="local_file",arguments=args),options["functions"]),(30,8)
            self.assertIn("ocean vessel",json.dumps(result))
            return agent_models.NativeTurn("An ocean vessel."),(30,8)
        states=[]
        with patch.object(agent_models,"complete",side_effect=complete):
            for _ in range(5):
                out=mail.run_one(Agent(self.a.path),send,automatic=True,mail_tools=True,decide=True)
                states.append(out["state"])
                if states[-1]=="delivered":break
        sent=[r["data"] for r in self.team.sent if r["action"]=="deliver"]
        with self.a.store() as db:
            ledger=[tuple(row) for row in db.execute("SELECT kind,state,inputs,outputs,estimate,reserve,cost FROM agent_model_runs ORDER BY rowid")]
        print("calls",cap,helper,"budgets",budget,helper_budget,"offered",enabled,"states",states,"POST",len(self.posts),"sent",len(sent),"ledger",ledger,flush=True)
        self.assertEqual(len(sent),1)
        self.assertEqual((sent[0]["event"],sent[0]["body"]),(event,"An ocean vessel."))
        self.assertEqual(len(self.posts),int(budget>=331) if expected_posts is None else expected_posts)
        self.assertNotIn("held",states)
        if cross_payer:
            self.assertEqual(enabled,[False])
        if free:
            self.assertTrue(all(row[-2]==0 for row in ledger if row[0]=="ordinary"))
    def test_dm(self):self.case(8,8)
    def test_group(self):self.case(8,8,True)
    def test_generous(self):self.case(8,8,budget=2000)
    def test_equal_budgets(self):self.case(8,8,budget=323,helper_budget=323)
    def test_slack_8(self):self.case(8,8,budget=331,helper_budget=331)

    def test_free_original_exact_zero_money_after_helper(self):self.case(8,8,budget=306,helper_budget=306,free=True,expected_posts=1)
    def test_free_original_uncapped(self):self.case(8,8,budget=None,helper_budget=306,free=True,expected_posts=1)
    def test_cross_payer_not_offered(self):self.case(8,8,budget=2000,helper_budget=2000,cross_payer=True,expected_posts=0)
