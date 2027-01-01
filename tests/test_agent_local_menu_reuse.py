"""Local menu and mission reuse, keeping each current exact source and grant."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_discovery, agent_iterative, agent_mission, agent_studio_turn, agent_synthesis
from studio import cloud_services, org_peer_services
from studio.agent import Agent
from studio.agent_store import digest, encode


class StudioMenu(TestCase):
    def test_each_current_service_operation_uses_one_typed_snapshot(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        agent=Agent.create(root/"worker","Synthetic worker")
        with agent.store(write=True) as db:
            agent_arrival.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,serial=10,id=1,
                state='placed',origin='https://synthetic.invalid',member='worker'""",("a"*64,"b"*32))
        # Build complete operation descriptors through the current catalogue,
        # then use the actual signed-page projection and continuation cursor.
        # Synthetic grants are exact integer IDs for those eight targets.
        profiles=[];env={}
        for c in range(8):
            name=f"synthetic{c}"
            paths={};allow={}
            for index in range(16):
                op=f"read-{index:02d}"
                paths[f"/items/{index:02d}"]={"get":dict(operationId=op,
                    parameters=[dict(name="query",required=True,**{"in":"query"},schema={"type":"string"})],
                    responses={"200":{"description":"OK"}})}
                allow[op]=dict(action="service_read",fields=["state"],max_micros=index%3)
            profiles.append(dict(name=name,root="https://api.example.invalid/v1",auth="bearer",
                spec=dict(openapi="3.1.1",info=dict(title=name,version="1"),paths=paths),allow=allow))
            env[f"STUDIO_CONNECTION_{name.upper()}_KEY"]=f"synthetic-offline-fixture-{c}"
        env["CLOUD_SERVICE_CONNECTIONS"]=json.dumps(profiles)
        with patch.dict("os.environ",env,clear=True):
            catalogue=list(cloud_services.catalogue().values())
        self.assertEqual(len(catalogue),8)
        services=[];inputs={}
        for grant,service in enumerate(catalogue,1):
            self.assertEqual(len(service["operations"]),16)
            service=dict(service,grant_id=grant,revision=1,remaining=100,available_micros=5,
                expires_at=1800003600,evidence="Synthetic approved result",remedy="Review the receipt.")
            services.append(service)
            for op in service["operations"]:
                inputs[agent_studio_turn.service_key(service,op["operation"])]=dict(
                    arguments={"query":f"fixture {grant} {op['operation']}"},
                    purpose="Check synthetic result",max_micros=4)
        seat=digest(["synthetic-seat","worker"]);deployment="synthetic-build"
        records=[];pages=[];request={}
        while True:
            value=org_peer_services._page(services,seat,deployment,request)
            plan=dict(studio="services",**request)
            recorded=agent_studio_turn._compact(plan,value)
            records.append(dict(kind="services",plan=plan,value=recorded));pages.append(recorded)
            if not value["after"]:
                break
            self.assertRegex(value["after"],r"^[a-f0-9]{64}$")
            request=dict(after=value["after"],grant=seat)
        self.assertEqual(sum(len(s["operations"]) for page in pages for s in page["services"]),128)
        expected=[(service,op) for page in reversed(pages) for service in page["services"]
                  for op in service["operations"]][:30]
        row=dict(arguments=encode(dict(studio_inputs=inputs)))
        self.assertLess(len(row["arguments"].encode()),64000)
        with agent.store() as db:
            config=dict(studio_scope=agent_studio_turn.scope(db),studio_actions=["services"])
            with patch.object(agent_studio_turn,"_typed",wraps=agent_studio_turn._typed) as parsed:
                menu=agent_studio_turn.menu(db,row,config,records)
                self.assertEqual(parsed.call_count,1)
            plans=[p for p in menu.values() if p["studio"]=="service_preview"]
            self.assertEqual(len(menu),32)
            self.assertEqual(len(plans),30)
            for p,(service,op) in zip(plans,expected,strict=True):
                self.assertEqual(p["request"],dict(grant=seat,grant_id=service["grant_id"],
                    revision=1,target=service["target"],method=op["operation"],
                    arguments={"query":f"fixture {service['grant_id']} {op['operation']}"},
                    purpose="Check synthetic result"))
                self.assertEqual(p["max_micros"],4)
            # Mutation of a returned local dictionary must not alter the
            # immutable goal arguments or a later independently built menu.
            plans[0]["request"]["arguments"]["query"]="changed output"
            fresh=agent_studio_turn.menu(db,row,config,records)
            actual=next(p for p in fresh.values() if p["studio"]=="service_preview")
            self.assertEqual(actual["request"]["arguments"],{"query":f"fixture {expected[0][0]['grant_id']} {expected[0][1]['operation']}"})
            empty=agent_studio_turn.menu(db,dict(arguments='{"studio_inputs":{}}'),config,records)
            self.assertFalse(any(p["studio"]=="service_preview" for p in empty.values()))
            with patch.object(agent_studio_turn,"_typed",wraps=agent_studio_turn._typed) as parsed:
                lost=agent_studio_turn.menu(db,row,dict(config,studio_scope=["withdrawn"]),records)
                self.assertEqual(parsed.call_count,0)
            self.assertFalse(any(p["studio"]=="service_preview" for p in lost.values()))
            invalid=json.loads(row["arguments"])
            for item in invalid["studio_inputs"].values():
                item["max_micros"]=0
            plans=[p for p in agent_studio_turn.menu(db,dict(arguments=encode(invalid)),config,records).values()
                   if p["studio"]=="service_preview"]
            self.assertTrue(plans)
            self.assertTrue(all(int(p["request"]["method"].split("-")[-1])%3==0 and p["max_micros"]==0 for p in plans))


class KnowledgePages(TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from studio import app_knowledge, org_store
        root=Path(self.enterContext(TemporaryDirectory()))
        self.agent=Agent.create(root/"worker","Synthetic worker")
        with self.agent.store(write=True) as db:
            agent_arrival.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,serial=10,id=1,
                state='placed',origin='https://synthetic.invalid',member='worker'""",("a"*64,"b"*32))
            self.config=dict(studio_scope=agent_studio_turn.scope(db),studio_actions=["apps"],steps=11)
        row=dict(sponsor="",member="worker",identity="local",reference="b"*32)
        scope=SimpleNamespace(direction=True,grant="c"*64,_arrivals={"worker":("local",row["reference"],"placed")})
        self.ctx=SimpleNamespace(owner=False,agent=True,actor="worker",row=row,shared=scope,db=None,now=1)
        with patch.object(app_knowledge.library,"binding",side_effect=org_store.Conflict()):
            self.tool=next(t for t in app_knowledge.offer(self.ctx) if t.name=="opportunities")
        app=agent_studio_turn._pin(app_knowledge.APP.profile())
        plan=dict(studio="describe",app=app,tool=self.tool.describe())
        self.desc=dict(kind="describe",plan=plan,value=agent_studio_turn._compact(plan,dict(plan["tool"],source_check=True)))
        self.first,=self.calls([])

    def calls(self,records,inputs=None,**config):
        with self.agent.store() as db:
            methods=agent_studio_turn.menu(db,dict(arguments=encode(inputs)),dict(self.config,**config),[self.desc,*records])
        return [p for p in methods.values() if p["studio"]=="call"]

    def page(self,plan,before):
        from studio import agent_apps, org_peers
        args=plan["arguments"]
        self.ctx.signed=agent_apps.domain(dict(action="apps",data=dict(action="call",app=plan["app"]["id"],
            protocol=plan["tool"]["protocol"],arguments=args)))
        packet=dict(records=[dict(kind="opportunity",audience="studio",state="closed")],
                    grant=self.ctx.shared.grant,before=before)
        with patch.object(org_peers,"exchange",return_value=packet):
            reply=self.tool.handler(self.ctx,args)
        self.assertEqual(reply.data["items"],[])
        result=dict(state="succeeded",data=reply.data,source_stamp=digest(reply.sources))
        return dict(kind="call",plan=plan,value=agent_studio_turn._compact(plan,result))

    def test_empty_filtered_pages_offer_only_the_exact_unspent_board_cursor(self):
        records=[]
        plan=self.first
        for cursor in (913,57):
            records.append(self.page(plan,cursor))
            plan,=self.calls(records)
            self.assertEqual(plan,dict(self.first,arguments={"before":cursor}))
            self.assertIsNone(agent_studio_turn.selection_schema(plan))
            with self.assertRaises(ValueError):
                agent_studio_turn.select(plan,{"before":cursor+1})
        for end in (0,57,91):
            self.assertEqual(self.calls([*records,self.page(plan,end)]),[])
        self.assertEqual(self.calls(records,dict(studio_inputs={})),[])
        self.assertEqual(self.calls(records,studio_actions=[]),[])
        self.assertEqual(self.calls(records,studio_scope=["moved"]),[])

    def test_navigation_follows_the_described_board_read_across_names(self):
        from studio import agent_apps
        app=dict(self.first["app"],id="studio.public")
        def describe(spec):
            tool=agent_apps.native_tool_profile("earlier","Older requests","Read an earlier page.",
                inputs={"before":spec},channel="board",command="sync")
            plan=dict(studio="describe",app=app,tool=tool)
            self.desc=dict(kind="describe",plan=plan,value=agent_studio_turn._compact(plan,dict(tool,source_check=True)))
            first,=self.calls([])
            return first,dict(kind="call",plan=first,value=dict(data=dict(items=[],before=73)))
        first,page=describe(dict(type="integer",minimum=0))
        self.assertEqual(self.calls([page]),[dict(first,arguments={"before":73})])
        changed,other=describe(dict(type="string"))
        self.assertEqual(self.calls([page]),[changed])
        self.assertEqual(self.calls([other]),[])

    def test_interrupted_native_read_is_spent_without_offering_an_unseen_cursor(self):
        reader=agent_studio_turn.NativeReader(self.agent,None,self.config,current=lambda db:True,
            observer=None,ticket="local",snapshot=None)
        reader.records=[dict(self.desc,call_id="inspect"),dict(self.page(self.first,71),call_id="page")]
        reader.finish_delivery("inspect",True)
        reader.finish_delivery("page",False)
        self.assertFalse(any(p["studio"]=="call" for p in reader._menu().values()))
        reader.finish_delivery("page",True)
        self.assertIn(dict(self.first,arguments={"before":71}),reader._menu().values())


def uncached(row,cards,values,created=()):
    methods={}
    for label,value in values.items():
        ranked=agent_discovery.rank(list(cards.values()),row,value,choosing=True)
        if created:
            ranked.sort(key=lambda pair:agent_iterative._tool_version(pair[1]) not in created)
        for card,binding in agent_discovery.offered(row,ranked,value):
            methods[f"use:{len(methods)+1}"]=dict(source=label,digest=digest(value),
                tool=agent_discovery.pin(card),contract=card["contract"],purpose=card["purpose"],**binding)
    return methods


class IterativeMenu(TestCase):
    def test_repeated_compatible_cards_keep_each_exact_value_binding(self):
        cards={}
        for i in range(400):
            kind=("string","integer","boolean","strings")[i%4]
            cards[str(i)]=dict(id=str(i),version=1,digest=f"{i:064x}",name=f"tool {i}",
                purpose=f"Evaluate result {i%9}",contract=dict(input=kind,output="string"))
        reader=agent_synthesis.reader(dict(contract=dict(input="string",output="string"),
            source=agent_synthesis._compile([("field[","]")],field=True)))
        cards["0"]=dict(cards["0"],name="field",purpose="Evaluate result",reader=reader)
        row=dict(objective="Evaluate result",tool="auto",phase="plan",brief="")
        created=(agent_iterative._tool_version(cards["0"]),)
        same={str(i):f"field[case{i}]" for i in range(8)}
        expected=uncached(row,cards,same,created)
        with patch.object(agent_discovery,"_terms",wraps=agent_discovery._terms) as terms:
            actual=agent_iterative._menu(row,cards,same,created)
            self.assertEqual(terms.call_count,102)
        self.assertEqual(actual,expected)
        self.assertEqual(len(actual),48)
        for offered in actual.values():
            self.assertEqual(offered["digest"],digest(same[offered["source"]]))
            self.assertEqual(agent_iterative._input(row,cards,same,offered),same[offered["source"]])
        # Unique compatible input kinds remain independent; a second exact
        # value that fails its byte contract gets no borrowed offer.
        values={"a":"field[α]","b":1,"c":False,"d":["x"],"oversize":"x"*32769,
            "ambiguous":"field[x] field[y]","missing":"other[x]"}
        expected=uncached(row,cards,values,created)
        actual=agent_iterative._menu(row,cards,values,created)
        self.assertEqual(actual,expected)
        self.assertNotIn("oversize",{p["source"] for p in actual.values()})
        for p in actual.values():
            if p["source"] in ("ambiguous","missing"):
                self.assertNotEqual(p["tool"]["id"],"0")
        changed=dict(cards);del changed["0"]
        self.assertEqual(agent_iterative._menu(row,changed,same,created),uncached(row,changed,same,created))


class MissionHistory(TestCase):
    def test_retained_history_reuse_keeps_exact_parent_operation_and_disposition(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        agent=Agent.create(root/"coordinator","Synthetic coordinator")
        mission=agent_mission.Mission(agent,"mission")
        mission.start("Check synthetic reports.",goals=["parent","child"],limit=1000,
            participants={"worker":["parent","child"]},reviewers={"reviewer":["parent","child"]},
            requires={"child":["parent"]})
        Offer=agent_mission.Offer
        def complete(offer):
            selected=mission.select([offer],version=mission.inspect()["version"])
            self.assertIsNotNone(selected)
            self.assertTrue(mission.begin(selected["operation"]))
            return mission.finish(selected["operation"],reviewer="reviewer",outcome="verified",
                evidence=digest(selected),note="Synthetic independently checked result.",calls=1,peak=1,elapsed_ms=1)
        retired=complete(Offer("worker","parent","retired-parent",1,"Earlier synthetic parent"))
        old_child=complete(Offer("worker","child","method-0",1,"Earlier synthetic child"))
        self.assertEqual(old_child["inputs"],{"parent":retired["operation"]})
        self.assertEqual(set(mission.withdraw(retired["operation"],"Earlier result corrected.")),
            {retired["operation"],old_child["operation"]})
        parent=complete(Offer("worker","parent","current-parent",1,"Current synthetic parent"))
        with agent.store(write=True) as db:
            plan=mission._load(db)
            for i in range(1,400):
                old=Offer("worker","child",f"method-{i}",1,"Retained synthetic report")
                plan["jobs"].append(dict(old.record(),inputs={"parent":parent["operation"]},
                    state=("withdrawn","rejected","inconclusive")[i%3],operation=f"old-{i}",measured_peak=1))
            mission._save(db,plan)
        version=mission.inspect()["version"]
        previous=mission.inspect()["jobs"]
        offers=[Offer("worker","child",f"method-{i}",1,"Synthetic candidate") for i in range(100)]
        offers+=[Offer("worker","child",f"decline-{i}",0,"Declined synthetic offer",decline=True) for i in range(30)]
        count=0
        class Counted(dict):
            def __getitem__(self,key):
                nonlocal count
                if key=="member":
                    count+=1
                return super().__getitem__(key)
        load=mission._load
        def tracked(db):
            p=load(db);p["jobs"]=[Counted(j) for j in p["jobs"]];return p
        with patch.object(mission,"_load",side_effect=tracked):
            selected=mission.select(offers,version=version)
        self.assertLess(count,1000)
        self.assertEqual((selected["member"],selected["method"],selected["inputs"]),
            ("worker","method-0",{"parent":parent["operation"]}))
        after=mission.inspect()
        self.assertEqual(after["jobs"][:-1],previous)
        self.assertEqual(len(after["considered"]),30)
        self.assertTrue(all(row["disposition"]=="declined" for row in after["considered"]))
        self.assertEqual(after["available"],597)
        self.assertEqual(after["active"],selected)
        with self.assertRaises(ValueError):
            mission.select(offers,version=version)
