"""Native reads need current source authority, not just a historical receipt."""
import json
import time
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_inference, agent_models, agent_studio_turn, app_knowledge, org_apps, org_knowledge, org_store
from studio.agent import Agent
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests import test_agent_apps

ROUTE = "llama:private-studio"
ORIGIN = "https://studio.example"


class NativeSource(TestCase):
    def setUp(self):
        self.enterContext(patch.object(test_agent_apps.SignedApps.exchange,"studio_origin",ORIGIN,create=True))
        self.f = test_agent_apps.SignedApps()
        setup_fixture(self,self.f)
        self.agent = self.f.agent
        self.f.service.apps = self.f.service.swarm.org_apps = org_apps.Hub(str(self.f.config), native=(app_knowledge.APP,))
        with org_store.database(self.f.path, write=True) as db:
            self.note = org_knowledge.remember(db, sector="studio", kind="note", title="Cargo lift",
                body="Use the east entrance.", source="Inventory desk", shared=True, now=int(time.time()))
        self.client = agent_apps.Client(self.agent,self.f.exchange)
        self.app, = [a for a in self.client.catalog()["items"] if a["id"] == "studio.knowledge"]
        self.tool = self.client.describe(self.app, next(t for t in self.client.tools(self.app)["items"] if t["name"] == "search"))

    def withdraw(self):
        with org_store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,self.note,now=int(time.time())))

    def test_withdrawn_native_result_never_reenters_ordinary_model(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=13,budget_micros=0,studio_actions=["apps"]))
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=self.f.exchange))
        model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        pin = digest([self.app["id"],self.app["revision"],self.tool["name"],self.tool["version"]])
        goal = self.agent.goal("Check shared inventory.",args={"studio_inputs":{pin:{"query":"Cargo lift"}}})
        def select(name,predicate=lambda item:True):
            def choice(_route,prompt,**_kwargs):
                packet=json.loads(prompt)
                key,=[k for k,item in packet["methods"].items() if item["name"]==name and predicate(item)]
                return json.dumps(dict(action=key,text="",next="keep")),(40,12)
            model.side_effect=choice
            self.assertEqual(Agent(self.agent.path).run(goal=goal,steps=1)["state"],"ready")
            self.assertEqual(Agent(self.agent.path).run(goal=goal,steps=1)["state"],"ready")
        select("catalog")
        select("inspect_app",lambda item:"knowledge" in str(item).lower())
        select("inspect_operation",lambda item:"search" in str(item).lower())
        select("search")
        with self.agent.store() as db:
            row,=[r for r in db.execute("SELECT plan,value FROM agent_studio_turn WHERE goal=?",(goal,)) if json.loads(r["plan"])["studio"]=="call"]
            prior=json.loads(row["value"])
        self.assertIn("east entrance",str(prior))
        self.withdraw()
        self.assertEqual(self.client.receipt(self.app,prior["request_id"])["state"],"succeeded")
        self.assertEqual(self.client.describe(self.app,self.tool)["version"],self.tool["version"])
        before=model.call_count
        model.side_effect=lambda *_a,**_kw:(json.dumps(dict(action="answer",text="Model saw withdrawn source",next="keep")),(25,9))
        result=Agent(self.agent.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"held")
        self.assertEqual(model.call_count,before)

    def test_signed_checked_read_binds_exact_query_and_live_page_without_plaintext(self):
        tool=self.client.describe(self.app,self.tool,source_check=True)
        self.assertTrue(tool["source_check"])
        result=self.client.call(self.app,tool,{"query":"Cargo lift"},request_id="read-checked-0001",source_check=True)
        stamp=result["source_stamp"]
        self.assertIn("east entrance",str(result))
        self.assertTrue(self.client.check_source(self.app,result["request_id"],stamp,query="Cargo lift"))
        with self.assertRaises(ValueError):
            self.client.check_source(self.app,result["request_id"],stamp,query="Pallets")
        self.withdraw()
        self.assertEqual(self.client.receipt(self.app,result["request_id"])["state"],"succeeded")
        with self.assertRaises(ValueError):
            self.client.check_source(self.app,result["request_id"],stamp,query="Cargo lift")
        with org_store.database(self.f.path) as db:
            row,=db.execute("SELECT event,refs,data FROM org_app_sources s JOIN org_app_results r ON r.id=s.receipt")
            self.assertEqual(row["event"],0)
            self.assertNotIn("Cargo lift",row["refs"])
            self.assertNotIn("east entrance",row["refs"])
            self.assertEqual(row["data"],"null")
