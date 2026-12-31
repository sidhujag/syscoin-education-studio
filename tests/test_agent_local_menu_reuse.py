"""Local menu and mission reuse, keeping each current exact source and grant."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_discovery, agent_iterative, agent_mission, agent_studio_turn, agent_synthesis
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
        service=dict(grant_id="grant-1",revision=1,target="target-1",available_micros=5,
            remaining=100,connection="Synthetic service",operations=[])
        inputs={}
        for index in range(128):
            op=dict(operation=f"read-{index}",max_micros=index%3)
            service["operations"].append(op)
            inputs[agent_studio_turn.service_key(service,op["operation"])]=dict(
                arguments={"query":f"fixture {index}"},purpose="Check synthetic result",max_micros=4)
        plan=dict(studio="services",after="page-1",grant="signed-fixture")
        value=agent_studio_turn._compact(plan,dict(grant="signed-fixture",services=[service],after=""))
        records=[dict(kind="services",plan=plan,value=value)]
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
            for index,p in enumerate(plans):
                self.assertEqual(p["request"],dict(grant="signed-fixture",grant_id="grant-1",
                    revision=1,target="target-1",method=f"read-{index}",
                    arguments={"query":f"fixture {index}"},purpose="Check synthetic result"))
                self.assertEqual(p["max_micros"],4)
            # Mutation of a returned local dictionary must not alter the
            # immutable goal arguments or a later independently built menu.
            plans[0]["request"]["arguments"]["query"]="changed output"
            fresh=agent_studio_turn.menu(db,row,config,records)
            actual=next(p for p in fresh.values() if p["studio"]=="service_preview")
            self.assertEqual(actual["request"]["arguments"],{"query":"fixture 0"})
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
        parent=Offer("worker","parent","current-parent",1,"Current synthetic parent")
        with agent.store(write=True) as db:
            plan=mission._load(db)
            plan["jobs"]=[dict(parent.record(),inputs={},state="verified",operation="current-parent",measured_peak=1)]
            for i in range(400):
                old=Offer("worker","child",f"method-{i}",1,"Retained synthetic report")
                plan["jobs"].append(dict(old.record(),inputs={"parent":"current-parent" if i else "retired-parent"},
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
            ("worker","method-0",{"parent":"current-parent"}))
        after=mission.inspect()
        self.assertEqual(after["jobs"][:-1],previous)
        self.assertEqual(len(after["considered"]),30)
        self.assertTrue(all(row["disposition"]=="declined" for row in after["considered"]))
        self.assertEqual(after["available"],598)
        self.assertEqual(after["active"],selected)
        with self.assertRaises(ValueError):
            mission.select(offers,version=version)
