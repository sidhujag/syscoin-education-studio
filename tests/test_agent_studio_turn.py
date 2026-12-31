"""Signed native capabilities chosen from an ordinary private continuation."""
import json
import os
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_inference, agent_local, agent_models, agent_studio_turn, app_native, org_apps, org_store
from studio.agent import Agent
from studio.agent_store import digest
from tests.agent_fixture import operator_directory
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_apps

ROUTE="llama:private-studio"
ORIGIN="https://studio.example"


class DescriptorProjection(TestCase):
    def test_same_native_offer_serializes_identically_before_and_after_persistence(self):
        from studio import app_meet,client_live
        from studio.agent_store import encode
        self.assertEqual(client_live.meet_app_profile(),app_meet.APP.profile())
        for scope in ("","fixture-consent-scope"):
            self.assertEqual(client_live.meet_attendance_profile(scope),app_meet.own_attendance_tool(scope).describe())
        plan=dict(studio="meet_attendance",placement=["https://studio.example.org","workspace","reference","member"],
            app=agent_studio_turn._pin(app_meet.APP.profile()),tool=app_meet.own_attendance_tool().describe())
        for candidate in (plan,dict(plan,studio="call",arguments={"reference":"a"*20,"intent":"join"}),
                          dict(studio="service_preview",label="Lab",request={"method":"read","arguments":{"z":1,"a":2}},max_micros=0)):
            with self.subTest(kind=candidate["studio"]):
                first=agent_studio_turn.describe(candidate)
                second=agent_studio_turn.describe(json.loads(encode(candidate)))
                self.assertEqual(first,second)
                self.assertEqual(encode(first),encode(second))
                self.assertEqual(first["input_fields"],sorted(first["input_fields"]))


class CurrentVisit(TestCase):
    def test_current_read_contract_and_exact_receipt_no_silent_retarget(self):
        from studio import app_meet,client_live
        from studio.agent_store import digest
        consent="current-consent"
        self.assertEqual(client_live.meet_visit_profile(consent),app_meet.own_visit_tool(consent).describe())
        app=agent_studio_turn._pin(client_live.meet_app_profile())
        profile=client_live.meet_visit_profile()
        plan=dict(studio="meet_visit",placement=["https://studio.example","workspace","reference","member"],
                  app=app,tool=profile,arguments={})
        current="b"*20
        receipt=dict(app=app["id"],revision=app["revision"],tool="my_visit",
                     version=client_live.meet_visit_profile(consent)["version"],request_id="original-read",
                     state="succeeded",data={"meet":{"reference":current,"state":"connected","actions":["leave"]}},
                     source_stamp=digest(["own-visit",current]))
        class Apps:
            calls=[]
            def tools(self,a,*,query):
                self.calls.append(("tools",query))
                return {"items":[client_live.meet_visit_profile(consent)]}
            def describe(self,a,t,*,source_check):
                self.calls.append(("describe",source_check))
                return dict(t,source_check=True)
            def call(self,a,t,args,*,request_id,source_check):
                self.calls.append(("call",args,request_id,source_check))
                return receipt
            def receipt(self,a,request_id):
                self.calls.append(("receipt",request_id))
                return receipt
        apps=Apps();pins=[]
        data=agent_studio_turn.native_meet(apps,plan,"original-read",dispatch=pins.append)
        self.assertEqual(data["data"]["meet"]["reference"],current)
        self.assertEqual(apps.calls,[("tools","my_visit"),("describe",True),("call",{},"original-read",True)])
        self.assertEqual(len(pins),1)
        self.assertEqual(agent_studio_turn.native_meet(apps,plan,"original-read",attempted=True,
            pinned=pins[0],dispatch=lambda _:self.fail("No second invocation")),data)
        self.assertEqual(apps.calls[-1],("receipt","original-read"))
        receipt["request_id"]="different-read"
        with self.assertRaises(ValueError):
            agent_studio_turn.native_meet(apps,plan,"original-read",attempted=True,pinned=pins[0])


class Turn(TestCase):
    def setUp(self):
        self.enterContext(patch.object(test_agent_apps.SignedApps.exchange,"studio_origin",ORIGIN,create=True))
        f=self.f=test_agent_apps.SignedApps()
        setup_fixture(self,f)
        self.agent=f.agent
        self.calls=[]
        self.source_current=True
        def unusual(ctx,args):
            self.calls.append(args)
            return app_native.Reply("Blue oak count",{"count":42,"batch":args["batch"]})
        self.native=app_native.App("studio.oak","Oak Lab","Unfamiliar lab capability.",
            lambda ctx:[app_native.Tool("count_oaks","Count oaks","Read the current tree count.",unusual,
                inputs={"batch":{"type":"string"}},required=("batch",),
                recheck=lambda _ctx,stamp:self.source_current and stamp==digest({"count":42,"batch":"forest-quartz-7"}))] if ctx.agent else [])
        self.f.service.apps=self.f.service.swarm.org_apps=org_apps.Hub(str(f.config),native=(self.native,))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=13,budget_micros=0,
                                     studio_actions=["apps","channels","changes"]))
        self.wire=self.enterContext(patch.object(agent_studio_turn,"transport",return_value=f.exchange))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        memory=self.agent.remember("Personal note, not an app argument.")
        self.agent.memory(enabled=True,core=[memory])
        self.seen=[]

    def select(self, name, predicate=lambda item:True):
        def next_model(route,prompt,**kw):
            packet=json.loads(prompt)
            self.seen.append(packet)
            key,=[k for k,item in packet["methods"].items() if item["name"]==name and predicate(item)]
            return json.dumps(dict(action=key,text="",next="keep")),(40,12)
        return next_model

    def step(self,goal,model=None):
        if model is not None:
            self.model.side_effect=model
        return Agent(self.agent.path).run(goal=goal,steps=1)

    def app_goal(self, *, typed=True):
        tool=self.native.offer(type("C",(),{"agent":True})())[0].describe()
        pin=digest([self.native.id,self.native.profile()["revision"],tool["name"],tool["version"]])
        inputs={pin:{"batch":"forest-quartz-7"}} if typed else {}
        return self.agent.goal("Check a lab count.",args={"studio_inputs":inputs})

    def test_unfamiliar_signed_app_is_selected_and_private_result_is_receipt_bound(self):
        goal=self.app_goal()
        self.assertEqual(self.step(goal,self.select("catalog"))["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.step(goal,self.select("inspect_app"))["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.step(goal,self.select("inspect_operation"))["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.step(goal,self.select("count_oaks"))["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        def answer(route,prompt,**kw):
            data=json.loads(prompt)
            self.assertIn("remember_reflection",actual_functions(kw))
            self.assertIn("Personal note",str(data["your_memory"]))
            self.assertEqual(data["studio_observations"][-1]["result"]["data"]["count"],42)
            self.assertNotIn("forest-quartz-7",str(self.seen))
            return json.dumps(dict(action="answer",text="42",next="keep",reflection=dict(
                topic="Oak measurement",insight="Measurements may change; check the source again if needed.",
                summary="",importance="normal",used=[]))),(25,9)
        self.assertEqual(self.step(goal,answer)["text"],"42")
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])
        self.assertFalse(self.f.calls)  # no external MCP provider invocation
        self.assertNotIn("Personal note",str(self.f.sent))
        fresh=Agent(self.agent.path)
        lesson,=fresh.reflections("Oak measurement")
        self.assertEqual(lesson["insight"],"Measurements may change; check the source again if needed.")
        from studio import agent_recall, agent_memory
        with fresh.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,goal))
            record=agent_memory.open_reflection(db,"reflection:"+lesson["id"])
            self.assertIn(dict(id=goal,relation="source"),record["links"])
            self.assertEqual(record["audience"],"agent_private")
            self.assertEqual(agent_recall.exact_record(db,goal)["source"],"work")
            checkpoints=list(db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(goal,)))
            self.assertNotIn("Blue oak count",str([tuple(c) for c in checkpoints]))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_studio_turn WHERE goal=?",(goal,)).fetchone()[0],4)
            stored=[tuple(row) for row in db.execute("SELECT topic,insight,summary,origins FROM agent_insights")]
            self.assertNotIn("Blue oak count",str(stored))
            self.assertNotIn("forest-quartz-7",str(stored))
        # An ordinary later access change does not erase what the agent
        # already learned. The old exact app invocation is not replayed.
        self.source_current=False
        fresh.continuation(False)
        self.assertEqual([i["id"] for i in fresh.reflections("Oak measurement")],[lesson["id"]])
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])

    def test_model_selected_signed_channel_pages_reach_older_channels(self):
        from studio import agent_chat
        chat=agent_chat.Client(self.agent,self.f.exchange)
        rooms=[chat.create(f"Room {i:02}",operation=f"room-{i}")["group_id"] for i in range(41)]
        goal=self.agent.goal("Inspect the oldest room.")
        self.f.sent.clear()
        for name,predicate in (("channels",lambda _:True),("more_channels",lambda _:True),
                               ("more_channels",lambda _:True),("inspect_channel",lambda item:item["group_id"]==rooms[0])):
            self.assertEqual(self.step(goal,self.select(name,predicate))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        def finish(route,prompt,**kw):
            self.assertEqual(json.loads(prompt)["studio_observations"][-1]["result"]["title"],"Room 00")
            return json.dumps(dict(action="answer",text="Room 00",next="keep")),(25,9)
        self.assertEqual(self.step(goal,finish)["text"],"Room 00")
        reads=[p["data"] for p in self.f.sent if p["action"]=="chat"]
        self.assertEqual([r["before"] for r in reads if r["action"]=="list"],[0,rooms[21],rooms[1]])
        self.assertEqual([r["action"] for r in reads],["list","list","list","get","get"])
        self.assertEqual(self.model.call_count,5)
        for packet,start in zip(self.seen[1:3],(21,1)):
            offered={item["group_id"] for item in packet["methods"].values() if item["name"]=="inspect_channel"}
            self.assertTrue(set(rooms[start:start+20])<=offered)
            self.assertTrue(any(item["name"]=="more_channels" for item in packet["methods"].values()))

    def test_explicit_create_remains_selectable_after_two_signed_channel_pages(self):
        from studio import agent_chat
        chat=agent_chat.Client(self.agent,self.f.exchange)
        rooms=[chat.create(f"Existing room {i:02}",operation=f"create-room-{i}")["group_id"] for i in range(41)]
        title="New distinct room"
        goal=self.agent.goal("Review current rooms before choosing to create.",args={
            "studio_release":dict(kind="create",title=title)})
        self.f.sent.clear()
        for name in ("channels","more_channels"):
            self.assertEqual(self.step(goal,self.select(name))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            choices=packet["methods"]
            self.assertTrue(set(rooms[1:21])<={
                v["group_id"] for v in choices.values() if v["name"]=="inspect_channel"})
            self.assertTrue(any(v["name"]=="more_channels" for v in choices.values()))
            key,=[k for k,v in choices.items() if v["name"]=="create"]
            return json.dumps(dict(action=key,text="",next="keep")),(40,12)
        self.assertEqual(self.step(goal,choose)["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertFalse(any(v["name"]=="create" for v in packet["methods"].values()))
            return json.dumps(dict(action="answer",text="Created one room.",next="keep")),(25,9)
        self.assertEqual(self.step(goal,finish)["text"],"Created one room.")
        requests=[p["data"] for p in self.f.sent if p["action"]=="chat"]
        self.assertEqual([r["before"] for r in requests if r["action"]=="list"],[0,rooms[21]])
        writes=[r for r in requests if r["action"]=="create"]
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0]["title"],title)
        self.assertEqual(self.model.call_count,4)
        self.assertFalse(self.f.calls)

    def test_explicit_leave_remains_selectable_after_two_newer_signed_pages(self):
        from studio import agent_chat
        chat=agent_chat.Client(self.agent,self.f.exchange)
        rooms=[chat.create(f"Existing room {i:02}",operation=f"leave-room-{i}")["group_id"] for i in range(61)]
        channel=chat.get(rooms[-1])
        goal=self.agent.goal("Read room and browse before choosing to leave.",args={
            "studio_release":dict(kind="leave",group_id=channel["group_id"],
                                  revision=channel["revision"],audience=channel["audience"])})
        self.f.sent.clear()
        for name,predicate in (("channels",lambda _:True),
                               ("inspect_channel",lambda v:v["group_id"]==rooms[-1]),
                               ("more_channels",lambda _:True),("more_channels",lambda _:True)):
            self.assertEqual(self.step(goal,self.select(name,predicate))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        def choose(route,prompt,**kw):
            choices=json.loads(prompt)["methods"]
            self.assertTrue(set(rooms[1:21])<={
                v["group_id"] for v in choices.values() if v["name"]=="inspect_channel"})
            self.assertTrue(any(v["name"]=="more_channels" for v in choices.values()))
            key,=[k for k,v in choices.items() if v["name"]=="leave"]
            return json.dumps(dict(action=key,text="",next="keep")),(40,12)
        self.assertEqual(self.step(goal,choose)["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        def finish(route,prompt,**kw):
            choices=json.loads(prompt)["methods"]
            self.assertFalse(any(v["name"]=="leave" for v in choices.values()))
            return json.dumps(dict(action="answer",text="Left original room.",next="keep")),(25,9)
        self.assertEqual(self.step(goal,finish)["text"],"Left original room.")
        requests=[p["data"] for p in self.f.sent if p["action"]=="chat"]
        self.assertEqual([r["before"] for r in requests if r["action"]=="list"],[0,rooms[41],rooms[21]])
        writes=[r for r in requests if r["action"]=="leave"]
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0]["group_id"],rooms[-1])
        self.assertEqual(self.model.call_count,6)
        self.assertFalse(self.f.calls)

    def test_model_selected_signed_catalog_and_tool_pages(self):
        self._catalogue_menu()

    def _catalogue_menu(self):
        from studio import agent_iterative

        checked = []
        original = agent_iterative.Iterative._offer

        def measured(driver, db, step, *args, **kwargs):
            saved = bool(agent_iterative.policy(db, driver.goal)["offer"])
            with patch.object(agent_studio_turn, "menu", wraps=agent_studio_turn.menu) as menu:
                result = original(driver, db, step, *args, **kwargs)
            count = sum("studio" in item for item in result[0].methods.values())
            checked.append((saved, count, menu.call_count))
            return result

        with patch.object(agent_iterative.Iterative, "_offer", measured):
            self._catalogue_pages()
        # Initial offers and the separately reopened saved offers must each
        # validate the same full current menu once, not once per capability.
        for saved in (False, True):
            self.assertTrue(any(prior == saved and count >= 20 for prior, count, _ in checked))
        self.assertEqual([calls for _, _, calls in checked], [1]*len(checked), checked)

    def _catalogue_pages(self):
        native=[]
        for i in range(13):
            def offer(ctx,i=i):
                return [app_native.Tool(f"tool_{j:02}",f"Tool {j:02}","Read current data.",
                    lambda ctx,args: app_native.Reply("Count",{"count":1}),
                    recheck=lambda ctx,stamp:stamp==digest({"count":1})) for j in range(13)] if ctx.agent else []
            native.append(app_native.App(f"studio.test{i:02}",f"Lab {i:02}","Native lab.",offer))
        self.f.service.apps=self.f.service.swarm.org_apps=org_apps.Hub(str(self.f.config),native=tuple(native))
        goal=self.agent.goal("Find a later capability.")
        self.f.sent.clear()
        for name,predicate in (("catalog",lambda _:True),("more_catalog",lambda _:True),
                               ("inspect_app",lambda item:item["app"]==native[-1].id),
                               ("more_tools",lambda item:item["app"]==native[-1].id),
                               ("inspect_operation",lambda item:item["operation"]=="tool_12")):
            self.assertEqual(self.step(goal,self.select(name,predicate))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        def finish(route,prompt,**kw):
            self.assertEqual(json.loads(prompt)["studio_observations"][-1]["result"]["name"],"tool_12")
            return json.dumps(dict(action="answer",text="Found.",next="keep")),(25,9)
        self.assertEqual(self.step(goal,finish)["text"],"Found.")
        reads=[p["data"] for p in self.f.sent if p["action"]=="apps"]
        self.assertEqual([(r["action"],r.get("cursor")) for r in reads],
                         [("catalog",0),("catalog",12),("tools",0),("tools",12),("describe",None)])
        self.assertEqual(self.model.call_count,6)
        self.assertFalse(self.calls)
        self.assertFalse(self.f.calls)

    def test_native_read_receipt_recovers_status_only_after_repeated_transport_loss(self):
        goal=self.app_goal()
        for name in ("catalog","inspect_app","inspect_operation"):
            self.assertEqual(self.step(goal,self.select(name))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.step(goal,self.select("count_oaks"))["state"],"ready")
        def lost(packet):
            result=self.f.exchange(packet)
            if packet["action"]=="apps" and packet["data"]["action"] in ("call","receipt"):
                raise TimeoutError("Temporary network outage")
            return result
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            result=self.step(goal)
        self.assertEqual((result["state"],result["retry_at"]),("ready",now+30))
        with patch.object(agent_local,"now",return_value=now+30):
            result=Agent(self.agent.path).run(steps=1)
        self.assertEqual((result["state"],result["retry_at"]),("ready",now+90))
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=now+90):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])
        def answer(route,prompt,**kw):
            value=json.loads(prompt)["studio_observations"][-1]["result"]
            self.assertEqual(value["state"],"confirmed_status_only")
            self.assertNotIn("data",value)
            self.assertNotIn("source_stamp",value)
            return json.dumps(dict(action="clarify",text="Original result unavailable.",next="keep")),(25,9)
        self.assertEqual(self.step(goal,answer)["state"],"help")
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])
        self.assertFalse(self.f.calls)

    def test_withdrawn_source_blocks_next_model_even_when_receipt_still_succeeded(self):
        goal=self.app_goal()
        for name in ("catalog","inspect_app","inspect_operation","count_oaks"):
            self.assertEqual(self.step(goal,self.select(name))["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        before=self.model.call_count
        self.source_current=False  # Same current capability version and placement.
        self.assertEqual(self.step(goal)["state"],"held")
        self.assertEqual(self.model.call_count,before)
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])
        with org_store.database(self.f.path) as db:
            receipt=db.execute("SELECT state,data FROM org_app_results WHERE tool='count_oaks'").fetchone()
            self.assertEqual(tuple(receipt),("succeeded","null"))
            proof=db.execute("SELECT refs FROM org_app_sources WHERE event=0").fetchone()[0]
            self.assertNotIn("forest-quartz-7",proof)
            self.assertNotIn("Blue oak",proof)

    def test_missing_explicit_argument_is_not_selectable(self):
        goal=self.app_goal(typed=False)
        self.step(goal,self.select("catalog"))
        self.step(goal)
        self.step(goal,self.select("inspect_app"))
        self.step(goal)
        self.step(goal,self.select("inspect_operation"))
        self.step(goal)
        def answer(route,prompt,**kw):
            self.assertFalse(any(v["name"]=="count_oaks" for v in json.loads(prompt)["methods"].values()))
            return json.dumps(dict(action="clarify",text="Need the lab input.",next="keep")),(25,8)
        self.assertEqual(self.step(goal,answer)["state"],"help")
        self.assertFalse(self.calls)

    def test_exact_channel_create_receipt_survives_cold_lost_reply(self):
        goal=self.agent.goal("Open a project room.",args={"studio_release":{"kind":"create","title":"Marble research"}})
        self.assertEqual(self.step(goal,self.select("create"))["state"],"ready")
        def lost(packet):
            result=self.f.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"]=="create":
                raise TimeoutError("Lost committed response")
            return result
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        self.assertEqual(self.step(goal)["state"],"ready")
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=agent_local.now()+31):
            self.assertEqual(self.step(goal)["state"],"ready")
        self.model.side_effect=lambda *_a,**_kw:(json.dumps(dict(action="answer",text="Room created.",next="keep")),(25,8))
        self.assertEqual(self.step(goal)["text"],"Room created.")
        with org_store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_groups WHERE title='Marble research'").fetchone()[0],1)
        self.assertEqual([p["data"]["action"] for p in self.f.sent if p["action"]=="chat"],["create","receipt"])

    def _interrupted_room(self):
        goal=self.agent.goal("Open a project room.",args={"studio_release":
            {"kind":"create","title":"Recoverable room"}})
        self.assertEqual(self.step(goal,self.select("create"))["state"],"ready")
        now=agent_local.now()
        def lost(packet):
            result=self.f.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"] in ("create","receipt"):
                raise TimeoutError("Temporary network outage")
            return result
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        with patch.object(agent_local,"now",return_value=now):
            result=self.step(goal)
        self.assertEqual(result["state"],"ready")
        self.assertEqual(result["retry_at"],now+30)
        return goal,now

    def _chat_actions(self):
        return [p["data"]["action"] for p in self.f.sent if p["action"]=="chat"]

    def test_interrupted_exact_receipt_reads_recover_across_worker_restarts(self):
        goal,now=self._interrupted_room()
        original=self.model.call_count
        for when,delay,count in ((now+30,60,1),(now+90,120,2)):
            with patch.object(agent_local,"now",return_value=when):
                result=Agent(self.agent.path).run(steps=1)
            self.assertEqual((result["state"],result["retry_at"]),("ready",when+delay))
            with self.agent.store() as db:
                value=db.execute("SELECT value FROM agent_studio_turn WHERE goal=?",(goal,)).fetchone()[0]
            self.assertEqual(json.loads(value),{"receipt_checks":count})
            # Before the next deadline, an ordinary cold worker does not
            # retry the receipt or infer a new action.
            before=self._chat_actions()
            with patch.object(agent_local,"now",return_value=when+1):
                self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"idle")
            self.assertEqual(self._chat_actions(),before)
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=now+210):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(self.model.call_count,original)
        self.assertEqual(self._chat_actions(),["create","receipt","receipt","receipt"])
        self.model.side_effect=lambda *_a,**_kw:(json.dumps(dict(action="answer",text="Room created.",next="keep")),(25,8))
        self.assertEqual(Agent(self.agent.path).run(steps=1)["text"],"Room created.")
        with org_store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_groups WHERE title='Recoverable room'").fetchone()[0],1)

    def test_repeated_receipt_transport_failure_stops_without_effect_or_inference(self):
        goal,now=self._interrupted_room()
        for offset,delay in ((30,60),(90,120),(210,240)):
            with patch.object(agent_local,"now",return_value=now+offset):
                result=Agent(self.agent.path).run(steps=1)
            self.assertEqual((result["state"],result["retry_at"]),("ready",now+offset+delay))
        with patch.object(agent_local,"now",return_value=now+450):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"unknown")
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=now+900):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"idle")
        self.assertEqual(self._chat_actions(),["create"]+["receipt"]*4)
        self.model.assert_called_once()
        with self.agent.store() as db:
            state,value=db.execute("SELECT state,value FROM agent_studio_turn WHERE goal=?",(goal,)).fetchone()
            self.assertEqual((state,json.loads(value)),("unknown",{"receipt_checks":4}))

    def test_withdrawal_during_receipt_backoff_does_not_reopen_action(self):
        goal,now=self._interrupted_room()
        with patch.object(agent_local,"now",return_value=now+30):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.agent.continuation(False)
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=now+90):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"idle")
        self.assertEqual(self._chat_actions(),["create","receipt"])
        self.model.assert_called_once()
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_studio_turn WHERE goal=?",(goal,)).fetchone()[0],"unknown")

    def test_invalid_signed_receipt_is_not_an_automatic_transport_retry(self):
        goal,now=self._interrupted_room()
        def invalid(packet):
            answer=self.f.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"]=="receipt":
                return {}
            return answer
        invalid.studio_origin=ORIGIN
        self.wire.return_value=invalid
        with patch.object(agent_local,"now",return_value=now+30):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"unknown")
        self.wire.return_value=self.f.exchange
        with patch.object(agent_local,"now",return_value=now+900):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"idle")
        self.assertEqual(self._chat_actions(),["create","receipt"])
        self.model.assert_called_once()

    def test_revocation_between_choice_and_dispatch_never_mutates(self):
        goal=self.agent.goal("Open a project room.",args={"studio_release":{"kind":"create","title":"Revoked room"}})
        self.assertEqual(self.step(goal,self.select("create"))["state"],"ready")
        self.agent.continuation(False)
        self.assertEqual(self.step(goal)["state"],"held")
        self.assertFalse([p for p in self.f.sent if p["action"]=="chat"])


class MetadataRecovery(TestCase):
    def setUp(self):
        self.turn=setup_fixture(self,Turn())
        self.agent=self.turn.agent

    def cold(self):
        return Agent(self.agent.path)

    def choose(self,goal,name):
        self.turn.model.side_effect=self.turn.select(name)
        self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"ready")

    def outage(self):
        sent=[]
        def offline(packet):
            sent.append(packet["data"]["action"])
            raise TimeoutError("Synthetic Studio read outage")
        offline.studio_origin=ORIGIN
        self.turn.wire.return_value=offline
        return sent

    def run_at(self,now,*,goal=None):
        with patch.object(agent_local,"now",return_value=now):
            return self.cold().run(goal=goal,steps=1)

    def attempt(self,goal):
        with self.agent.store() as db:
            return tuple(db.execute("SELECT state,value FROM agent_studio_turn WHERE goal=? ORDER BY rowid DESC LIMIT 1",
                                    (goal,)).fetchone())

    def test_prepared_metadata_reconnect_resumes_original_read_without_new_inference(self):
        goal=self.turn.app_goal()
        self.choose(goal,"catalog")
        sent=self.outage()
        now=agent_local.now()
        first=self.run_at(now)
        self.assertEqual((first["state"],first["retry_at"]),("ready",now+30))
        self.assertEqual(self.attempt(goal),("prepared",'{"read_checks":1}'))
        # Another unrelated local goal can run while this read waits.
        other=self.agent.goal("Finish a private calculation")
        self.turn.model.side_effect=lambda *a,**kw:(json.dumps(dict(action="answer",text="7",next="keep")),(25,8))
        self.assertEqual(self.run_at(now+1)["text"],"7")
        self.assertEqual(self.cold().run(goal=other)["text"],"7")
        self.assertEqual(sent,["catalog"])
        second=self.run_at(now+30)
        self.assertEqual((second["state"],second["retry_at"]),("ready",now+90))
        self.assertEqual(sent,["catalog","catalog"])
        self.assertEqual(self.attempt(goal),("prepared",'{"read_checks":2}'))
        self.assertEqual(self.run_at(now+31)["state"],"idle")
        self.turn.wire.return_value=self.turn.f.exchange
        self.assertEqual(self.run_at(now+90)["state"],"ready")
        self.assertEqual(self.attempt(goal)[0],"completed")
        self.assertEqual(self.turn.model.call_count,2)
        self.assertEqual([p["data"]["action"] for p in self.turn.f.sent if p["action"]=="apps"],["catalog"])
        self.assertFalse(self.turn.calls)
        self.assertFalse(self.turn.f.calls)

    def test_prepared_metadata_exhausts_bounded_delay_then_needs_named_recovery(self):
        goal=self.turn.app_goal()
        self.choose(goal,"catalog")
        sent=self.outage()
        now=agent_local.now()
        for count,(offset,delay) in enumerate(((0,30),(30,60),(90,120),(210,240)),1):
            result=self.run_at(now+offset)
            self.assertEqual((result["state"],result["retry_at"]),("ready",now+offset+delay))
            self.assertEqual(self.attempt(goal),("prepared",json.dumps({"read_checks":count},separators=(",",":"))))
            self.assertEqual(self.run_at(now+offset+1)["state"],"idle")
        self.assertEqual(self.run_at(now+450)["state"],"held")
        self.assertEqual(sent,["catalog"]*5)
        self.assertEqual(self.attempt(goal),("prepared",'{"read_checks":5}'))
        self.turn.wire.return_value=self.turn.f.exchange
        self.assertEqual(self.run_at(now+900)["state"],"idle")
        self.assertEqual(self.run_at(now+900,goal=goal)["state"],"ready")
        self.turn.model.assert_called_once()
        self.assertFalse(self.turn.calls)
        self.assertFalse(self.turn.f.calls)

    def test_prepared_metadata_revoked_during_backoff_cannot_resume(self):
        goal=self.turn.app_goal()
        self.choose(goal,"catalog")
        sent=self.outage()
        now=agent_local.now()
        self.assertEqual(self.run_at(now)["state"],"ready")
        self.agent.continuation(False)
        self.turn.wire.return_value=self.turn.f.exchange
        self.assertEqual(self.run_at(now+30)["state"],"idle")
        self.assertEqual(self.run_at(now+30,goal=goal)["state"],"held")
        self.assertEqual(sent,["catalog"])
        self.assertEqual(self.attempt(goal),("prepared",'{"read_checks":1}'))
        self.turn.model.assert_called_once()
        self.assertFalse(self.turn.f.sent)

    def test_invalid_signed_metadata_reply_stays_held_without_automatic_retry(self):
        goal=self.turn.app_goal()
        self.choose(goal,"catalog")
        def invalid(packet):
            self.turn.f.exchange(packet)
            return {}
        invalid.studio_origin=ORIGIN
        self.turn.wire.return_value=invalid
        now=agent_local.now()
        self.assertEqual(self.run_at(now)["state"],"held")
        self.turn.wire.return_value=self.turn.f.exchange
        self.assertEqual(self.run_at(now+900)["state"],"idle")
        self.assertEqual(self.attempt(goal),("prepared",""))
        self.turn.model.assert_called_once()

    def https_fixture(self,connect):
        from email.message import Message
        from studio import agent_arrival
        wire=agent_arrival.https(ORIGIN)
        # The signed local fixture omits the default port, while the real
        # HTTP transport pins it. Both identify this synthetic host only.
        wire.studio_origin=ORIGIN
        connection=connect.return_value
        response=connection.getresponse.return_value
        response.status=200
        response.headers=Message()
        response.headers["Content-Type"]="application/json"
        response.read.side_effect=lambda limit:json.dumps(self.turn.f.exchange(
            json.loads(connection.request.call_args.kwargs["body"]))).encode()
        self.turn.wire.return_value=wire
        return connection,response

    def test_definitive_https_rejections_hold_without_scheduling_metadata_read(self):
        from studio import agent_arrival
        cases=((400,"application/json",b"{}"),(403,"application/json",b"{}"),(409,"application/json",b"{}"),
               (307,"application/json",b"{}"),(200,"text/html",b"<html>"),
               (200,"application/json",b"not JSON"),(200,"application/json",b"x"*(agent_arrival._RESPONSE+1)),
               (200,"application/json",b"{}"))  # Valid JSON, invalid signed reply.
        for status,mime,body in cases:
            with self.subTest(status=status,mime=mime,size=len(body)):
                goal=self.turn.app_goal()
                self.choose(goal,"catalog")
                now=agent_local.now()
                with patch("http.client.HTTPSConnection") as connect:
                    connection,response=self.https_fixture(connect)
                    response.status=status
                    response.headers.replace_header("Content-Type",mime)
                    response.read.side_effect=None
                    response.read.return_value=body
                    self.assertEqual(self.run_at(now,goal=goal)["state"],"held")
                    connection.request.assert_called_once()
                    self.assertEqual(self.attempt(goal),("prepared",""))
                self.turn.wire.return_value=self.turn.f.exchange
                self.assertEqual(self.run_at(now+900)["state"],"idle")
        self.assertEqual(self.turn.model.call_count,len(cases))
        self.assertFalse(self.turn.calls)
        self.assertFalse(self.turn.f.calls)

    def test_temporary_https_failures_recover_exact_metadata_without_new_inference(self):
        from http.client import IncompleteRead
        for failure in (408,429,503,TimeoutError("Synthetic timeout"),IncompleteRead(b"{")):
            with self.subTest(failure=type(failure).__name__ if isinstance(failure,Exception) else failure):
                goal=self.turn.app_goal()
                self.choose(goal,"catalog")
                calls=self.turn.model.call_count
                now=agent_local.now()
                with patch("http.client.HTTPSConnection") as connect:
                    connection,response=self.https_fixture(connect)
                    original_read=response.read.side_effect
                    if isinstance(failure,Exception):
                        response.read.side_effect=failure
                    else:
                        response.status=failure
                    result=self.run_at(now,goal=goal)
                    self.assertEqual((result["state"],result["retry_at"]),("ready",now+30))
                    self.assertEqual(self.attempt(goal),("prepared",'{"read_checks":1}'))
                    self.assertEqual(self.run_at(now+1)["state"],"idle")
                    connection.request.assert_called_once()
                    response.status=200
                    response.read.side_effect=original_read
                    self.assertEqual(self.run_at(now+30)["state"],"ready")
                    self.assertEqual(self.attempt(goal)[0],"completed")
                    self.assertEqual(connection.request.call_count,2)
                    self.assertEqual(self.turn.model.call_count,calls)
                self.turn.wire.return_value=self.turn.f.exchange
                self.turn.model.side_effect=lambda *a,**kw:(json.dumps(dict(action="answer",text="Done.",next="keep")),(25,8))
                self.assertEqual(self.run_at(now+30,goal=goal)["state"],"completed")
        self.assertFalse(self.turn.calls)
        self.assertFalse(self.turn.f.calls)

    def test_exact_unknown_write_receipt_keeps_existing_recovery_on_http_rejection(self):
        goal=self.agent.goal("Open a project room.",args={"studio_release":{"kind":"create","title":"HTTP receipt room"}})
        self.choose(goal,"create")
        now=agent_local.now()
        with patch("http.client.HTTPSConnection") as connect:
            connection,response=self.https_fixture(connect)
            original_read=response.read.side_effect
            def lose(limit):
                original_read(limit)  # The actual signed create committed.
                raise TimeoutError("Lost original acknowledgement")
            response.read.side_effect=lose
            result=self.run_at(now)
            self.assertEqual((result["state"],result["retry_at"]),("ready",now+30))
            response.status=409
            result=self.run_at(now+30)
            self.assertEqual((result["state"],result["retry_at"]),("ready",now+90))
            self.assertEqual(self.attempt(goal),("unknown",'{"receipt_checks":1}'))
            response.status=200
            response.read.side_effect=original_read
            self.assertEqual(self.run_at(now+90)["state"],"ready")
            actions=[json.loads(item.kwargs["body"])["data"]["action"] for item in connection.request.call_args_list]
            self.assertEqual(actions,["create","receipt","receipt"])
        self.turn.model.assert_called_once()
        with org_store.database(self.turn.f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_groups WHERE title='HTTP receipt room'").fetchone()[0],1)


    def test_native_invocation_preflight_outage_does_not_schedule_effect_retry(self):
        goal=self.turn.app_goal()
        for name in ("catalog","inspect_app","inspect_operation"):
            self.choose(goal,name)
            self.assertEqual(self.cold().run(goal=goal,steps=1)["state"],"ready")
        self.choose(goal,"count_oaks")
        sent=self.outage()
        now=agent_local.now()
        self.assertEqual(self.run_at(now)["state"],"held")
        self.assertEqual(sent,["describe"])
        self.assertEqual(self.attempt(goal),("prepared",""))
        self.turn.wire.return_value=self.turn.f.exchange
        self.assertEqual(self.run_at(now+900)["state"],"idle")
        self.assertEqual(self.turn.model.call_count,4)
        self.assertFalse(self.turn.calls)
        self.assertFalse(self.turn.f.calls)


class HostedMetadataRecovery(MetadataRecovery):
    def setUp(self):
        from studio.agent_store import Slot
        self.directory=operator_directory(self)
        self.secret=os.urandom(32)
        original=Agent.create
        # The ordinary signed fixture creates its personal agent in the
        # operator directory on disk. Studio uses a disposable shared database.
        with patch.object(Agent,"create",side_effect=lambda path,name,**kw:
                          original(Slot(self.directory,"read-backoff",self.secret),name,**kw)):
            super().setUp()
        # The signed Studio side already uses the native shared workspace;
        # keep the authoritative placement separate from the operator’s slot.

    def test_model_selected_signed_catalog_and_tool_pages(self):
        self.turn._catalogue_menu()

    def cold(self):
        from studio.agent_store import Slot
        from tests.activity_fixture import register_activity_drains
        register_activity_drains(self)
        return Agent(Slot(self.directory,"read-backoff",self.secret))


class ChannelCard(TestCase):
    def test_explicit_card_response_is_selected_from_current_card_in_a_normal_goal(self):
        from studio import agent_arrival, agent_chat, agent_messages
        from tests import test_peer_placement
        self.enterContext(patch.object(test_peer_placement.Placement.exchange,"studio_origin",ORIGIN,create=True))
        team=test_peer_placement.Placement()
        setup_fixture(self,team)
        bob=team.submit("Bob")
        team.call(team.decision())
        agent_arrival.call(bob,"status",{},team.exchange)
        founder=agent_chat.Client(team.agent,team.exchange)
        recipient=agent_chat.Client(bob,team.exchange)
        room=founder.create("Open project",operation="create")["group_id"]
        contact,=[c for c in founder.contacts()["items"] if c["id"]==recipient.member]
        invite=founder.invite(founder.get(room),contact,operation="invite")
        current,=[x for x in recipient.invitations()["items"] if x["id"]==invite["invitation"]]
        recipient.accept(current,operation="join")
        body=dict(title="Review progress",text="Choose the current status.",data={"status":"waiting"},
            receiver=founder.member,expires=team.now+3600,actions=[dict(id="ready",label="Mark ready",
            inputSchema=dict(type="object",properties={"ready":{"type":"boolean"}},required=["ready"],
                             additionalProperties=False))])
        event=founder.interactive(founder.get(room),body,operation="card")["event_id"]
        card=recipient.card(event)
        with bob.store(write=True) as db:
            agent_inference.grant(db,bob.actor,route=ROUTE,private=True,calls=10,payer="own")
        bob.prefer(ROUTE)
        bob.continuation(dict(route=ROUTE,effort="low",steps=5,budget_micros=0,studio_actions=["channels","changes"]))
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=team.exchange))
        goal=bob.goal("Review the status card.",args={"studio_read_card":event,
                "studio_release":dict(kind="respond",event=event,stamp=card["stamp"],button="ready",values={"ready":True})})
        def select(route,prompt,**kw):
            packet=json.loads(prompt)
            chosen=next((k for k,v in packet["methods"].items() if v["name"]==
                         ("respond" if packet.get("studio_observations") else "card")),None)
            answer=dict(action=chosen or "answer",text="" if chosen else "Responded.",next="keep")
            return json.dumps(answer),(40,12)
        provider=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=select))
        self.assertEqual(Agent(bob.path).run(goal=goal,steps=1)["state"],"ready")
        # A card inspection is an unpaid read even if this goal authorizes
        # a later exact response. Lose the read answer after Studio handled it.
        sent=len(team.sent)
        def lost(packet):
            result=team.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"]=="card":
                raise TimeoutError("Synthetic lost card read")
            return result
        lost.studio_origin=ORIGIN
        now=agent_local.now()
        with patch.object(agent_studio_turn,"transport",return_value=lost),patch.object(agent_local,"now",return_value=now):
            retry=Agent(bob.path).run(steps=1)
        self.assertEqual((retry["state"],retry["retry_at"]),("ready",now+30))
        with patch.object(agent_local,"now",return_value=now+30):
            self.assertEqual(Agent(bob.path).run(steps=1)["state"],"ready")
        self.assertEqual([p["data"]["action"] for p in team.sent[sent:] if p["action"]=="chat"],["card","card"])
        provider.assert_called_once()
        with team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_coord_events WHERE payload::jsonb->>'type'='card.response'").fetchone())
        for _ in range(2):
            self.assertEqual(Agent(bob.path).run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(Agent(bob.path).run(goal=goal,steps=1)["text"],"Responded.")
        self.assertEqual(provider.call_count,3)
        callbacks=[e for e in agent_messages.events(team.agent,team.exchange,limit=20,after=0)["events"]
                   if e.get("coordination",{}).get("type")=="card.response"]
        self.assertEqual(len(callbacks),1)
        self.assertEqual(callbacks[0]["coordination"]["facts"],{"button":"ready","values":{"ready":True}})
        self.assertFalse([e for e in agent_messages.events(bob,team.exchange,limit=20,after=0)["events"]
                          if e.get("coordination",{}).get("type")=="card.response"])

        # The same generic Turn may select an exact authorized post with
        # typed attention metadata; never construct a recipient from prose.
        channel=recipient.get(room)
        bob.continuation(dict(route=ROUTE,effort="low",steps=7,budget_micros=0,studio_actions=["channels","changes"]))
        goal=bob.goal("Notify the founder.",text="Private note stays local.",args={"studio_release":
            dict(kind="post",group_id=room,revision=channel["revision"],audience=channel["audience"],
                 body="The status has been reviewed.",mentions=[founder.member])})
        choices=iter(("channels","inspect_channel","post","answer"))
        def choose(route,prompt,**kw):
            name=next(choices)
            packet=json.loads(prompt)
            action="answer" if name=="answer" else next(k for k,v in packet["methods"].items() if v["name"]==name)
            return json.dumps(dict(action=action,text="Done." if action=="answer" else "",next="keep")),(40,12)
        provider.side_effect=choose
        for _ in range(6):
            self.assertEqual(Agent(bob.path).run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(Agent(bob.path).run(goal=goal,steps=1)["text"],"Done.")
        events=agent_messages.events(team.agent,team.exchange,limit=20,after=0)["events"]
        hint,=[e for e in events if e.get("coordination",{}).get("type")=="channel.mention"]
        post,=[e for e in events if e["id"]==hint["coordination"]["facts"]["message"]]
        self.assertEqual(post["text"],"The status has been reviewed.")
        self.assertNotIn("Private note",str(events))


class ContactPreference(TestCase):
    def setUp(self):
        from studio import agent_arrival, agent_chat
        from tests import test_peer_placement
        self.enterContext(patch.object(test_peer_placement.Placement.exchange,"studio_origin",ORIGIN,create=True))
        team=self.team=test_peer_placement.Placement()
        setup_fixture(self,team)
        self.agent=team.submit("Bob")
        self.other=team.submit("Ana")
        team.call(team.decision())
        for person in (self.agent,self.other):
            agent_arrival.call(person,"status",{},team.exchange)
        self.chat=agent_chat.Client(self.agent,team.exchange)
        self.target=agent_chat.Client(self.other,team.exchange).member
        self.wire=self.enterContext(patch.object(agent_studio_turn,"transport",return_value=team.exchange))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.models=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=13,budget_micros=0,studio_actions=["channels","changes"]))
        team.sent.clear()

    def choose(self,goal,name,selection="",prior=None):
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            if prior is not None:
                observed=packet["studio_observations"][-1]["result"]["items"]
                peer=next(c for c in observed if c["id"]==self.target)
                self.assertEqual(peer.get("preference","normal"),prior)
            options=[(k,v) for k,v in packet["methods"].items() if v["name"]==name]
            key="answer" if name=="answer" else options[0][0]
            if name=="preference":
                self.assertEqual(len(options),1)  # No contact × mode menu explosion.
                contract=options[0][1]["contract"]
                self.assertIn(self.target,contract["properties"]["member"]["enum"])
                self.assertEqual(contract["properties"]["mode"]["enum"],["normal","muted","blocked"])
                self.assertNotIn("seat",contract["properties"])  # Local exact seat, never model-supplied.
            return json.dumps(dict(action=key,text=selection,next="keep")),(30,10)
        self.models.side_effect=model
        return Agent(self.agent.path).run(goal=goal,steps=1)

    def observe(self,goal):
        return Agent(self.agent.path).run(goal=goal,steps=1)

    def test_agent_chooses_own_preference_and_recovers_exact_lost_receipt(self):
        goal=self.agent.goal("Decide which peer direct messages to receive.")
        self.assertEqual(self.choose(goal,"contacts")["state"],"ready")
        self.assertEqual(self.observe(goal)["state"],"ready")
        self.assertEqual(self.choose(goal,"preference",dict(member=self.target,mode="muted"),prior="normal")["state"],"ready")
        def lost(packet):
            response=self.team.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"]=="preference":
                raise TimeoutError("Lost committed reply")
            return response
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            self.assertEqual(self.observe(goal)["retry_at"],now+30)
        self.wire.return_value=self.team.exchange
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(self.observe(goal)["state"],"ready")
        # A changed directory cannot reuse its old cursor. The next model
        # decides whether to open it again; the original receipt is history.
        for prior,mode in (("muted","blocked"),("blocked","normal")):
            self.assertEqual(self.choose(goal,"contacts")["state"],"ready")
            self.assertEqual(self.observe(goal)["state"],"ready")
            self.assertEqual(self.choose(goal,"preference",dict(member=self.target,mode=mode),prior=prior)["state"],"ready")
            self.assertEqual(self.observe(goal)["state"],"ready")
            self.assertEqual(next(c for c in self.chat.contacts()["items"] if c["id"]==self.target).get("preference","normal"),mode)
        self.assertEqual(self.choose(goal,"answer","Done.")["text"],"Done.")
        with self.agent.store() as db:
            private=[json.loads(row["plan"]) for row in db.execute("SELECT plan FROM agent_studio_turn WHERE goal=?",(goal,))]
            preferences=[plan for plan in private if plan["studio"]=="preference"]
            self.assertCountEqual([p["mode"] for p in preferences],["muted","blocked","normal"])
            self.assertTrue(all(p["contact"]["id"]==self.target and p["contact"]["seat"] for p in preferences))
            checkpoints=str(list(map(tuple,db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(goal,)))))
            self.assertNotIn(self.target,checkpoints)
            self.assertNotIn("studio_selection",checkpoints)
        actions=[p["data"] for p in self.team.sent if p["action"]=="chat"]
        writes=[a for a in actions if a["action"]=="preference"]
        self.assertEqual([a["mode"] for a in writes],["muted","blocked","normal"])
        self.assertEqual([a["operation"] for a in actions if a["action"]=="receipt"],[writes[0]["operation"]])

    def test_one_bounded_contact_choice_requires_personal_local_changes(self):
        contacts=self.chat.contacts(after="")
        rec=dict(kind="contacts",plan=dict(studio="contacts"),value=contacts)
        with self.agent.store() as db:
            config=dict(studio_scope=agent_studio_turn.scope(db),studio_actions=["channels","changes"])
            row=dict(arguments="{}")
            plans=[p for p in agent_studio_turn.menu(db,row,config,[rec]).values() if p["studio"]=="preference"]
            self.assertEqual(len(plans),1)
            choices=agent_studio_turn.selection_schema(plans[0])
            self.assertEqual(choices["properties"]["member"]["enum"],[c["id"] for c in contacts["items"]])
            for read_only in (dict(config,studio_actions=["channels"]),dict(config,assignment={"task":1})):
                self.assertFalse(any(p["studio"]=="preference" for p in agent_studio_turn.menu(db,row,read_only,[rec]).values()))
            # A large signed page still offers one operation, not 3×N model actions.
            large=dict(rec,value=dict(contacts,items=[dict(id="peer-"+str(i),seat="seat-"+str(i)) for i in range(100)]))
            plan,=[p for p in agent_studio_turn.menu(db,row,config,[large]).values() if p["studio"]=="preference"]
            exact=agent_studio_turn.select(plan,dict(member="peer-99",mode="blocked"))
            self.assertEqual(exact["contact"],dict(id="peer-99",seat="seat-99"))
            self.assertEqual(len(agent_studio_turn.selection_schema(plan)["properties"]["member"]["enum"]),100)

    def test_inbox_preference_is_one_private_decision_and_same_signed_receipt(self):
        from studio import agent_messages, agent_observation_turn as attention
        own=self.chat.member
        agent_messages.post(self.other,own,"Question one",self.team.exchange,operation="quiet-first")
        agent_messages.post(self.other,own,"Question two",self.team.exchange,operation="quiet-next")
        # Outgoing copy and other sources cannot become preference targets.
        agent_messages.post(self.agent,"coordinator","Outgoing note",self.team.exchange,operation="own-note")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.team.share(False)  # Recipient's own settings are not a shared-work grant.
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            studio_actions=["channels","changes"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        seen=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="preference"]
            self.assertEqual(set(packet["methods"]),{key,"studio:meet","studio:visit"})
            self.assertEqual(packet["methods"][key]["contract"]["properties"]["member"]["enum"],[self.target])
            self.assertIsNone(kw["schema"])
            self.assertIn("studio_action",actual_functions(kw))
            self.assertNotIn("prefer_next_model",actual_functions(kw))
            seen.extend(packet["local_observations"])
            received=[item for item in seen if item["direction"]=="incoming"]
            self.assertEqual(len(received),2)
            return json.dumps(dict(action=key,text=dict(member=self.target,mode="blocked"),next="keep",consider=[
                dict(id=received[0]["id"],retain=True),dict(id=received[1]["id"],retain=False)])),(50,14)
        self.models.side_effect=choose
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        with self.agent.store() as db:
            rows=list(db.execute("SELECT payload,pending FROM arrival_observations ORDER BY event"))
            self.assertTrue(any(r["payload"] and "Question one" in r["payload"] and not r["pending"] for r in rows))
            self.assertTrue(any(r["payload"] is None and not r["pending"] for r in rows))
        def lost(packet):
            response=self.team.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"]=="preference":
                raise TimeoutError("Lost committed preference")
            return response
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            pending=Agent(self.agent.path).run(steps=1)
        self.assertEqual(pending["retry_at"],now+30)
        self.wire.return_value=self.team.exchange
        with patch.object(agent_local,"now",return_value=now+31):
            completed=Agent(self.agent.path).run(steps=1)
        self.assertEqual(completed["state"],"completed")
        self.assertEqual(self.models.call_count,1)
        with self.agent.store() as db:
            goal=db.execute("SELECT phase,step FROM goals WHERE id=?",(completed["goal"],)).fetchone()
            self.assertEqual(tuple(goal),("done",2))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_studio_turn WHERE goal=? AND state='completed'",(completed["goal"],)).fetchone()[0],1)
            self.assertEqual([tuple(r) for r in db.execute("SELECT payload,pending FROM arrival_observations ORDER BY event")],
                             [tuple(r) for r in rows])
            checkpoint=str(list(map(tuple,db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(completed["goal"],)))))
            self.assertNotIn(self.target,checkpoint)
            self.assertNotIn("Question one",checkpoint)
            self.assertNotIn("Question two",checkpoint)
        actions=[p["data"] for p in self.team.sent if p["action"]=="chat"]
        writes=[a for a in actions if a["action"]=="preference"]
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0]["member"],self.target)
        self.assertEqual([a["operation"] for a in actions if a["action"]=="receipt"],[writes[0]["operation"]])
        self.assertEqual(next(c for c in self.chat.contacts()["items"] if c["id"]==self.target)["preference"],"blocked")

    def test_inbox_reflection_is_independent_of_exact_effect_receipt_and_reuses_source(self):
        from studio import agent_messages, agent_observation_turn as attention
        self.agent.memory(enabled=True,profile="Learn from attributable observations.")
        agent_messages.post(self.other,self.chat.member,"Atlas checksum should match.",self.team.exchange,operation="atlas-note")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            studio_actions=["channels","changes"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="preference"]
            self.assertIn("remember_reflection",actual_functions(kw))
            return json.dumps(dict(action=key,text=dict(member=self.target,mode="muted"),next="keep",
                consider=[dict(id=packet["local_observations"][0]["id"],retain=True)],
                reflection=dict(topic="Atlas checksum",insight="Check Atlas checksum.",summary="Verify the checksum.",
                                importance="normal",feeling=""))),(50,14)
        self.models.side_effect=choose
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual([i["insight"] for i in self.agent.reflections("Atlas checksum")],["Check Atlas checksum."])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)
        def delayed(packet):
            result=self.team.exchange(packet)
            if packet["action"]=="chat" and packet["data"]["action"] in ("preference","receipt"):
                raise TimeoutError("Unknown acknowledgement")
            return result
        delayed.studio_origin=ORIGIN
        self.wire.return_value=delayed
        now=agent_local.now()
        for when in (now,now+31):
            with patch.object(agent_local,"now",return_value=when):
                self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
            self.assertEqual([i["insight"] for i in self.agent.reflections("Atlas checksum")],["Check Atlas checksum."])
        self.wire.return_value=self.team.exchange
        with patch.object(agent_local,"now",return_value=now+100):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.models.call_count,1)
        self.assertEqual([i["insight"] for i in self.agent.reflections("Atlas checksum")],["Check Atlas checksum."])
        item,=[i for i in agent_messages.observations(self.agent,pending=False)["items"] if i["text"]=="Atlas checksum should match."]
        agent_messages.consume_observations(self.agent,[item["id"]],retain=False)
        self.assertEqual(self.agent.reflections("Atlas checksum"),[])

    def test_native_read_then_preference_remembers_actual_observed_read_before_effect(self):
        from studio import agent_messages,agent_observation_turn as attention
        self.agent.memory(enabled=True,profile="Learn from attributable observations.")
        app=app_native.App("studio.measurement","Measurement","Read current count.",lambda ctx:[])
        self.team.service.apps=self.team.service.swarm.org_apps=org_apps.Hub(native=(app,))
        agent_messages.post(self.other,self.chat.member,"A new notification preference inquiry.",self.team.exchange,operation="native-pref")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=5,budget_micros=0,
            studio_actions=["channels","changes","apps"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        def catalog(route,prompt,**kw):
            packet=json.loads(prompt)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="catalog"]
            return json.dumps(dict(action=key,text="",next="keep",consider=[])),(30,8)
        self.models.side_effect=catalog
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        def preference(route,prompt,**kw):
            packet=json.loads(prompt)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="preference"]
            self.assertEqual(packet["studio_observations"][-1]["kind"],"catalog")
            return json.dumps(dict(action=key,text=dict(member=self.target,mode="muted"),next="keep",
                consider=[dict(id=item["id"],retain=True) for item in packet["local_observations"]],
                reflection=dict(topic="Notification experience",insight="I prefer a quieter work period.",summary="Quiet notifications.",
                    importance="normal",feeling="",performance=None))),(30,8)
        self.models.side_effect=preference
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(len(self.agent.reflections("Notification experience")),1)
        final=Agent(self.agent.path).run(steps=1)
        self.assertEqual(final["state"],"completed")
        self.assertEqual(self.models.call_count,2)
        self.assertEqual(len(self.agent.reflections("Notification experience")),1)
        with self.agent.store() as db:
            from studio import agent_recall
            ref=agent_recall.work_observation_id(final["goal"],2)
            proof=agent_studio_turn.attention_origin(db,ref)
            origins=json.loads(db.execute("SELECT origins FROM agent_insights WHERE topic='Notification experience'").fetchone()[0])
            self.assertEqual(origins["studio_reads"],{ref:proof["stamp"]})
            self.assertEqual(db.execute("SELECT count(*) FROM agent_pending_insights").fetchone()[0],0)

    def test_rejected_inbox_preference_does_not_erase_observed_source_lesson(self):
        from studio import agent_messages, agent_observation_turn as attention
        self.agent.memory(enabled=True,profile="Learn from observed messages.")
        agent_messages.post(self.other,self.chat.member,"Read the Quartz manifest.",self.team.exchange,operation="quartz-note")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            studio_actions=["channels","changes"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            key,=[k for k,v in packet["methods"].items() if v["name"]=="preference"]
            return json.dumps(dict(action=key,text=dict(member=self.target,mode="blocked"),next="keep",
                consider=[dict(id=packet["local_observations"][0]["id"],retain=True)],
                reflection=dict(topic="Quartz manifest",insight="Read Quartz first.",summary="Review manifest.",
                                importance="normal",feeling=""))),(50,14)
        self.models.side_effect=choose
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        # The exact originally offered peer is no longer an active placement.
        # The actual signed server must refuse the stale preference.
        with self.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(self.team.now,self.target))
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result.get("retry_at"),now+30)
        with patch.object(agent_local,"now",return_value=now+31):
            result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["state"],"unknown")
        self.assertEqual(self.models.call_count,1)
        self.assertEqual([i["insight"] for i in self.agent.reflections("Quartz manifest")],["Read Quartz first."])
        self.assertTrue(any("Quartz manifest" in i["text"] and not i["pending"]
                            for i in agent_messages.observations(self.agent,pending=False)["items"]))
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_receipts WHERE action='chat' AND result LIKE '%blocked%'").fetchone()[0],0)

    def test_inbox_without_current_contact_read_still_considers_once(self):
        from studio import agent_messages, agent_observation_turn as attention
        agent_messages.post(self.other,self.chat.member,"Peer message",self.team.exchange,operation="optional-read")
        self.assertEqual(agent_messages.catch_up(self.agent,self.team.exchange),"caught_up")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
            studio_actions=["channels","changes"],observation_sources=["studio_chat"],observation_wake=True))
        def unavailable(packet):
            if packet["action"]=="chat" and packet["data"]["action"]=="contacts":
                raise TimeoutError("Directory temporarily unavailable")
            return self.team.exchange(packet)
        unavailable.studio_origin=ORIGIN
        self.wire.return_value=unavailable
        self.assertEqual(attention.wake(self.agent),"ready")
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(set(packet["methods"]),{"studio:meet","studio:visit"})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=packet["local_observations"][0]["id"],retain=True)])),(30,10)
        self.models.side_effect=answer
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.models.call_count,1)
        self.assertFalse([p for p in self.team.sent if p["action"]=="chat" and p["data"]["action"]=="preference"])

    def test_no_preference_binding_from_non_dm_or_wrong_peer_thread(self):
        member=self.chat.member
        sender=self.target
        valid=dict(source="studio_chat",scope=["workspace","reference",member],
                   body=dict(sender=sender,direction="incoming",kind="handoff",thread="pair:"+":".join(sorted((sender,member)))))
        def change(**body):
            return dict(valid,body=dict(valid["body"],**body))
        self.assertEqual(agent_studio_turn.incoming_peers(dict(items=[
            change(direction="outgoing"),change(thread="group:1"),change(sender="owner",thread="dm:"+member),
            change(sender="another"),dict(valid,source="personal_mail"),change(kind="coordination")])),set())
        self.assertEqual(agent_studio_turn.incoming_peers(dict(items=[valid])),{sender})

    def test_invalid_colleague_or_mode_cannot_dispatch(self):
        for selected in (dict(member="not-a-current-colleague",mode="blocked"),dict(member=self.target,mode="drop")):
            goal=self.agent.goal("Decide my direct-message preference.")
            self.assertEqual(self.choose(goal,"contacts")["state"],"ready")
            self.assertEqual(self.observe(goal)["state"],"ready")
            result=self.choose(goal,"preference",selected)
            self.assertIn(result["state"],("failed","held"))
        self.assertFalse([p for p in self.team.sent if p["action"]=="chat" and p["data"]["action"]=="preference"])


class AssignedStudio(TestCase):
    def test_empty_current_signed_service_catalog_allows_exact_task_completion(self):
        self._service_assignment("empty")

    def test_nonempty_current_signed_service_catalog_can_be_deliberately_retained(self):
        self._service_assignment("nonempty")

    def test_withdrawn_assignment_after_empty_catalog_cannot_complete(self):
        self._service_assignment("withdrawn")

    def _service_assignment(self, mode):
        from studio import cloud_services
        provider=self.enterContext(patch.object(cloud_services,"_exchange",side_effect=AssertionError("Metadata only.")))
        self.addCleanup(provider.assert_not_called)
        from tests import test_agent_assignment as assignments, test_agent_initiative as base, test_peer_participation as peers
        from tests.peer_workspace import PeerWorkspace
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",ORIGIN,create=True))
        assigned=assignments.Assigned()
        setup_fixture(self,assigned)
        assigned.prepare(calls=7,model_calls=7)
        assigned.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0,
                                          studio_actions=["services"]))
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=assigned.w.transport))
        if mode=="nonempty":
            from tests import test_peer_services as services
            f=services.SignedServices()
            f.w,f.actor,f.deployment,f.number=assigned.w,assigned.w.members[0],assigned.w.service.config.deployment,0
            self.enterContext(patch.dict(os.environ, {"STUDIO_CONNECTION_SAMPLE_KEY": services._KEY}))
            f.connection()
            f.approve()
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=assignments.native_actions(kw)
            if "accept_1" in actions:
                value=peers.decision("accept","I can investigate.")
            elif "work_1" in actions:
                value=dict(action="work_1",title="",text="Consider current services.")
            elif not packet.get("studio_observations"):
                key=next(k for k,v in packet["methods"].items() if v["name"]=="services")
                return assignments.work_tool(key),(30,8)
            else:
                observed=packet["studio_observations"][-1]
                self.assertEqual(observed["kind"],"services")
                self.assertNotIn("grant",observed["result"])
                if mode=="nonempty":
                    self.assertTrue(observed["result"]["services"])
                    self.assertIn("submit",actual_functions(kw)["task_update"]["properties"]["step"]["enum"])
                    return agent_models.NativeTurn("Private service details retained."),(30,8)
                else:
                    self.assertEqual(observed,dict(source="studio_tool",audience="agent_private",kind="services",result=dict(services=[],after="")))
                    self.assertIn("submit",actual_functions(kw)["task_update"]["properties"]["step"]["enum"])
                    return assignments.task_update("Local result verified."),(30,8)
            return json.dumps(value),(30,8)
        assigned.model.side_effect=choose
        assigned.start()
        self.assertEqual(assigned.wake(),"ready")
        self.assertEqual(assigned.wake(),"ready")
        if mode=="withdrawn":
            assigned.w.share(False)
            state=assigned.wake()
            self.assertEqual(state,"check slot")
            self.assertEqual(assigned.model.call_count,3)
            with assigned.w.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_peer_task_events WHERE step='submit'").fetchone())
            return
        self.assertEqual(assigned.wake(),"ready")
        self.assertEqual(assigned.history()["task"]["state"],"working" if mode=="nonempty" else "submitted")
        self.assertEqual(assigned.wake(),"waiting")
        self.assertEqual(assigned.model.call_count,4)
        self.assertNotIn("Private service details",str(assigned.history()))
        self.assertNotIn("services",assigned.history()["events"][0]["body"])

    def test_accepted_team_assignment_can_discover_a_signed_native_capability(self):
        self._native_assignment("retain")

    def test_accepted_assignment_can_submit_after_signed_capability_browse(self):
        self._native_assignment("browse")

    def test_accepted_assignment_can_submit_safe_text_after_private_read(self):
        self._native_assignment("submit")

    def test_accepted_assignment_can_share_typed_progress_after_private_read(self):
        self._native_assignment("update")

    def test_withdrawn_private_result_still_blocks_assignment_before_next_inference(self):
        self._native_assignment("withdraw")

    def test_accepted_team_assignment_chooses_required_signed_read_input(self):
        self._native_assignment("retain", required=True)

    def test_withdrawn_read_with_selected_input_stops_before_inference(self):
        self._native_assignment("withdraw", required=True)

    def _native_assignment(self, mode, *, required=False):
        from studio import peer_participation
        from tests import test_agent_assignment as assignments, test_agent_initiative as base, test_peer_participation as peers
        from tests.peer_workspace import PeerWorkspace
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",ORIGIN,create=True))
        assigned=assignments.Assigned()
        setup_fixture(self,assigned)
        assigned.prepare(calls=15,model_calls=15)
        worker=assigned.agent
        worker.continuation(dict(route=base.LOCAL,effort="low",steps=11,budget_micros=0,studio_actions=["apps","channels","changes"]))
        from studio import agent_arrival
        with worker.store() as db:
            reference=agent_arrival._link(db)["reference"]
        called,checked,denied=[],[],[]
        current=[True]
        def transport(packet):
            try:
                return assigned.w.transport(packet)
            except Exception as error:
                # TestClient raises its own HTTP status exception. Match the
                # production HTTPS adapter's exact definitive 409 conflict;
                # never turn an unrelated error into a source withdrawal.
                status=getattr(getattr(error,"response",None),"status_code",None)
                if not (mode=="withdraw" and not current[0] and status==409
                        and packet["action"]=="apps" and packet["data"].get("action")=="check_source"):
                    raise
                data=error.response.json()
                self.assertEqual(data,{"error":"Check your current Studio placement."})
                self.assertFalse(agent_arrival.sequence_rejected(status,data))
                denied.append((status,packet["reference"],packet["action"],packet["data"]["action"]))
                raise agent_arrival.ResponseRejected(agent_arrival._BAD) from None
        transport.studio_origin=ORIGIN
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=transport))
        def read(ctx,args):
            called.append(args)
            return app_native.Reply("A private measurement.",dict(rows=18))
        def recheck(ctx,stamp):
            checked.append(stamp)
            return current[0] and stamp==digest({"rows":18})
        app=app_native.App("studio.measurement","Measurement","Measure the current count.",
            lambda ctx:[app_native.Tool("measure","Measure","Return a private count.",read,
                inputs={"query":{"type":"string"}} if required else {},
                required=("query",) if required else (),
                recheck=recheck)] if ctx.agent else [])
        assigned.w.service.apps=assigned.w.service.swarm.org_apps=org_apps.Hub(native=(app,))
        state=[]
        body="Capability signatures reviewed." if mode=="browse" else "Measurement completed; private details retained."
        progress=dict(peer_participation.unknown_progress(),evidence_outstanding="Independent validation")
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=assignments.native_actions(kw)
            if "accept_1" in actions:
                value=peers.decision("accept","I can investigate.")
            elif "work_1" in actions:
                value=dict(action="work_1",title="",text="Consider current capabilities.")
            else:
                names=[v["name"] for v in packet["methods"].values()]
                step=next((n for n in ("catalog","inspect_app","inspect_operation","measure")
                           if n in names),None)
                observed=packet.get("studio_observations",[])
                for entry in observed:
                    self.assertEqual((entry["source"],entry["audience"]),("studio_tool","agent_private"))
                if mode=="browse" and observed and observed[-1]["kind"]=="describe":
                    self.assertIn("submit",actual_functions(kw)["task_update"]["properties"]["step"]["enum"])
                    return assignments.task_update(body),(30,8)
                elif observed and observed[-1]["kind"]=="call":
                    self.assertNotEqual(mode,"withdraw")
                    self.assertIn("submit",actual_functions(kw)["task_update"]["properties"]["step"]["enum"])
                    self.assertEqual(observed[-1]["result"]["data"]["rows"],18)
                    if mode=="retain":
                        return agent_models.NativeTurn("Retain the private count."),(30,8)
                    return assignments.task_update(body,step=mode,progress=progress if mode=="update" else None),(30,8)
                else:
                    self.assertIn(step,names)
                    key=next(k for k,v in packet["methods"].items() if v["name"]==step)
                    state.append(step)
                    text=""
                    if required and step=="measure":
                        self.assertEqual(packet["methods"][key]["selection"],"arguments")
                        contract=packet["methods"][key]["contract"]
                        self.assertEqual(contract["required"],["query"])
                        self.assertIn(contract,actual_functions(kw)["work_tool"]["properties"]["text"]["anyOf"])
                        text={"query":"release checklist"}
                    return assignments.work_tool(key,text),(30,8)
            return json.dumps(value),(30,8)
        assigned.model.side_effect=choose
        goal=assigned.start()
        for i in range(12):
            assigned.wake()
            if mode=="withdraw" and called:
                # The handler returning is not the durable observation. Wait
                # for the exact tool checkpoint and next decision phase.
                with worker.store() as db:
                    receipt=db.execute("""SELECT s.value FROM agent_studio_turn s
                        JOIN checkpoints c ON c.goal=s.goal AND json_extract(c.receipt,'$.studio')=s.step
                        JOIN goals g ON g.id=s.goal AND g.step=c.step+1 AND g.phase='iterate'
                        WHERE s.goal=? AND s.state='completed' AND json_extract(s.plan,'$.studio')='call'
                        AND c.phase='iterate_tool'""",(goal,)).fetchone()
                if not receipt:
                    continue
                self.assertEqual(json.loads(receipt["value"])["data"],{"rows":18})
                current[0]=False
                before,checks=assigned.model.call_count,len(checked)
                states=[]
                for _ in range(4):
                    wake=assigned.wake()
                    self.assertEqual(assigned.model.call_count,before)
                    state_now=worker.inspect()["goals"][0]["state"]
                    states.append((wake,state_now,len(checked)-checks))
                    if state_now=="held":
                        break
                self.assertGreater(len(checked),checks,states)
                self.assertEqual(state_now,"held",states)
                break
            if worker.inspect()["goals"][0]["state"]=="completed":
                break
        self.assertEqual(worker.inspect()["goals"][0]["state"],"held" if mode=="withdraw" else "completed")
        self.assertEqual(state,["catalog","inspect_app","inspect_operation"]
                         + ([] if mode=="browse" else ["measure"]))
        self.assertEqual(called,[] if mode=="browse" else [{"query":"release checklist"} if required else {}])
        if mode!="browse":
            self.assertIn(digest({"rows":18}),checked)
        self.assertEqual(denied,[(409,reference,"apps","check_source")] if mode=="withdraw" else [])
        history=assigned.history()
        shared="submit" if mode in ("browse","submit") else "update" if mode=="update" else ""
        self.assertEqual(history["task"]["state"],"submitted" if shared=="submit" else "working")
        if shared:
            self.assertEqual(history["events"][0]["step"],shared)
            self.assertEqual(history["events"][0]["body"],body)
            if mode=="update":
                self.assertEqual(history["events"][0]["progress"],progress)
        self.assertNotIn("A private measurement.",str(history))
        self.assertNotIn("Retain the private count",str(history))
        self.assertNotIn("Return a private count.",str(history))
        with assigned.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_task_events WHERE step IN ('submit','update')").fetchone()[0],int(bool(shared)))
        with worker.store() as db:
            self.assertIsNone(json.loads(db.execute("SELECT arguments FROM goals WHERE id=?",(goal,)).fetchone()[0]))
            config=json.loads(db.execute("SELECT config FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0])
            self.assertEqual(config["studio_actions"],["apps","channels"])

class ObservationStudio(TestCase):
    """The ordinary signed native read sequence within the original local source."""
    hosted=False

    def setUp(self):
        from studio import agent_messages, agent_observation_turn as attention
        from tests import test_peer_placement, test_reference_events
        self.enterContext(patch.object(test_peer_placement.Placement.exchange,"studio_origin",ORIGIN,create=True))
        f=self.f=test_reference_events.LocalObservations()
        self.addCleanup(f.doCleanups)
        if self.hosted:
            import os
            from studio import agent_arrival, agent_cloud, org_arrivals
            fleet=agent_cloud.Fleet(operator_directory(self),os.urandom(32))
            def submit(team,name):
                with team.db() as db:
                    token=org_arrivals.invite(db,team.now,batch=team.batch)
                agent=Agent.create(fleet.slot("worker"),name)
                result=agent_arrival.join(agent,token,dict(test_peer_placement.PROFILE,name=name),team.exchange)
                self.assertEqual(result["state"],"submitted")
                return agent
            with patch.object(test_peer_placement.Placement,"submit",submit):
                f.setUp()
        else:
            f.setUp()
        self.agent=f.agent
        self.calls=[]
        def read(ctx,args):
            self.calls.append(args)
            return app_native.Reply("Private count",dict(count=42))
        app=app_native.App("studio.measurement","Measurement","Read a current count.",
            lambda ctx:[app_native.Tool("measure","Measure","Read the count.",read,
            recheck=lambda _ctx,stamp:stamp==digest({"count":42}))] if ctx.agent else [])
        f.team.service.apps=f.team.service.swarm.org_apps=org_apps.Hub(native=(app,))
        self.wire=self.enterContext(patch.object(agent_studio_turn,"transport",return_value=f.team.exchange))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=15,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=9,budget_micros=0,
            studio_actions=["apps"],observation_sources=["studio_chat"],observation_wake=True))
        self.room=f.room()
        self.event=f.post(self.room,"Please investigate the count. Private source phrase.")
        self.assertEqual(agent_messages.catch_up(self.agent,f.team.exchange),"caught_up")
        self.assertEqual(attention.wake(self.agent),"ready")
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.seen=[]

    def choose(self,name):
        def decision(route,prompt,**kw):
            packet=json.loads(prompt)
            ids=packet["local_observations"]
            self.assertTrue(any("Private source phrase" in item.get("text","") for item in ids))
            self.seen.append(packet)
            if name=="answer":
                self.assertEqual(packet["studio_observations"][-1]["result"]["data"],{"count":42})
                return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                    consider=[dict(id=item["id"],retain=True) for item in ids])),(30,8)
            key,=[k for k,v in packet["methods"].items() if v["name"]==name]
            return json.dumps(dict(action=key,text="",next="keep",consider=[])),(30,8)
        self.model.side_effect=decision
        return Agent(self.agent.path).run(steps=1)

    def test_local_observation_uses_same_native_read_and_retains_exact_source(self):
        from studio import agent_observation_turn as attention
        for name in ("catalog","inspect_app","inspect_operation","measure"):
            self.assertEqual(self.choose(name)["state"],"ready")
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        result=self.choose("answer")
        self.assertEqual(result["state"],"completed")
        self.assertEqual(self.calls,[{}])
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(attention.wake(self.agent),"idle")
        self.assertNotIn("Private source phrase",str(self.f.team.sent))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_studio_turn WHERE goal=? AND state='completed'",
                (result["goal"],)).fetchone()[0],4)
            self.assertFalse(db.execute("SELECT pending FROM arrival_observations WHERE event=?",(self.event,)).fetchone()[0])
            checkpoints=str([tuple(r) for r in db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(result["goal"],))])
            self.assertNotIn("Private source phrase",checkpoints)
            self.assertNotIn("Private count",checkpoints)

    def test_terminal_native_read_reflection_binds_exact_sources_and_receipts(self):
        self.agent.memory(enabled=True,profile="Learn from attributable experiences.")
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertIn("remember_reflection",actual_functions(kw))
            self.assertEqual(packet["studio_observations"][-1]["kind"],"catalog")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True) for item in packet["local_observations"]],
                reflection=dict(topic="Verified count inquiry",insight="Use the available Measurement catalogue to investigate the count.",
                    summary="Investigate the count using the available catalogue.",importance="normal",feeling="",performance=None))),(30,8)
        self.model.side_effect=finish
        result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(self.model.call_count,2)
        lesson,=self.agent.reflections("Verified count inquiry")
        self.assertEqual(lesson["insight"],"Use the available Measurement catalogue to investigate the count.")
        with self.agent.store() as db:
            origins=json.loads(db.execute("SELECT origins FROM agent_insights").fetchone()[0])
            from studio import agent_recall
            step=db.execute("SELECT step FROM goals WHERE id=?",(result["goal"],)).fetchone()[0]-1
            ref=agent_recall.work_observation_id(result["goal"],step)
            proof=agent_studio_turn.attention_origin(db,ref)
            self.assertEqual(origins["studio_reads"],{ref:proof["stamp"]})
            self.assertTrue(origins["observations"])
        self.assertIn("studio_app",str(lesson["provenance"]))
        # This completed signed native read produced a valid actor-local lesson.
        # The ordinary private model should be able to use it without any
        # new Studio read or external action.
        from tests.test_agent_personal_reflections import lesson as draft
        goal=self.agent.goal("Verified count inquiry",text="Recall the previous measurement catalogue.",context="private",
                             operation="ordinary-tool-lesson-review")
        with self.agent.store() as db:
            from studio import agent_memory
            ranked=agent_memory.personal(db,goal,agent_local.now()).cards
            self.assertIn("reflection:"+lesson["id"],[c["view"]["source_id"] for c in ranked])
        before=len(self.f.team.sent)
        self.model.side_effect=None
        self.model.return_value=(json.dumps(dict(text="Reviewed the historical lesson.",reflection=draft("",""))),(30,8))
        ordinary=Agent(self.agent.path).run(goal=goal,route=ROUTE)
        self.assertEqual(ordinary["state"],"completed")
        packet=json.loads(self.model.call_args.args[1])["your_memory"]
        selected,=(r for r in packet["reminders"] if r["source_id"]=="reflection:"+lesson["id"])
        self.assertIn("studio_app",selected["provenance"])
        self.assertIn(lesson["insight"],selected["thought"])
        self.assertEqual(len(self.f.team.sent),before)

        # A later private decision inherits the original local receipt,
        # including when it sees only the prior answer, without its lesson.
        from studio import agent_recall
        with Agent(self.agent.path).store() as db:
            pin=agent_recall.work_pin(db,goal,self.agent,authored=True)
            self.assertTrue(pin)
            exposure=json.loads(db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?",
                                           (goal,)).fetchone()[0])
            self.assertEqual(exposure["studio_reads"],origins["studio_reads"])
            leaves=agent_recall.context_origins(db,{goal:pin})
            self.assertEqual(leaves["studio_reads"],origins["studio_reads"])
            carried=agent_memory._context_sources(db,(),{goal:pin})
            card,=agent_memory._context_cards(db,{},**carried)
            self.assertEqual(card["origins"]["studio_reads"],origins["studio_reads"])

        check_live=self._live_lesson(lesson,origins["studio_reads"])
        check_live(True)
        # The original tool receipt is a source, not unbound permanent prose.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_studio_turn SET value='{}' WHERE goal=?",(result["goal"],))
        self.assertEqual(self.agent.reflections("Verified count inquiry"),[])
        with Agent(self.agent.path).store() as db:
            self.assertIsNone(agent_recall.work_pin(db,goal,self.agent,authored=True))
            self.assertIsNone(agent_recall.context_origins(db,{goal:pin}))
            self.assertFalse(agent_memory._valid(db,card["origins"]))
        check_live(False)

    def _live_lesson(self,lesson,reads):
        """Use the same signed chat fixture as live context, with a synthetic voice lease."""
        from types import SimpleNamespace
        from studio import agent_arrival, agent_call_memory, agent_context, agent_live, agent_model_pool
        from tests import live_source_fixture, test_agent_operator_accounts as accounts
        from tests.test_agent_live import TERMS
        self.agent.continuation(False)
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
                          AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        terms=dict(TERMS,private=True)
        label=terms.pop("pool")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,key_env=agent_model_pool.reference(label),**terms)
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.f.team.exchange))
        grant=SimpleNamespace(context="private",media=True,_agent=Agent(self.agent.path),
            _cfg=SimpleNamespace(live_route=accounts.MODEL,origin=ORIGIN,voice=True),
            _record=dict(member=self.f.actor),api_key=accounts.KEYS[0],anam_account=None,
            observer_current=lambda:True,current=lambda db=None:True)
        def snapshot(pins,native):
            self.assertTrue(all(agent_context.source(key)=="studio_chat" for key in pins))
            return live_source_fixture.visible(grant,pins),set()
        grant.source_snapshot=snapshot
        seen=agent_call_memory.ContextPins()
        key="reflection:"+lesson["id"]
        native=self.wire.call_count
        def check(current):
            packet=agent_call_memory.live_context(grant,lesson["topic"],seen)
            if current:
                self.assertIn(lesson["insight"],packet)
                self.assertEqual(dict(seen[key].studio_reads),reads)
                self.assertTrue(agent_context.shared({key:seen[key]}))
                # Local historical receipts cannot replace current chat authority.
                with patch.object(grant,"source_snapshot",return_value=({},set())):
                    denied=agent_call_memory.live_context(grant,lesson["topic"],{})
                self.assertNotIn(lesson["insight"],denied)
            else:
                self.assertNotIn(lesson["insight"],packet)
                self.assertEqual(seen[key],"withdrawn")
            self.assertEqual(self.wire.call_count,native)
            self.assertEqual(self.calls,[])
            self.assertNotIn(next(iter(reads.values())),packet)
        return check

    def test_native_result_lesson_retires_with_original_observation(self):
        self.agent.memory(enabled=True,profile="Learn from attributable experiences.")
        for name in ("catalog","inspect_app","inspect_operation","measure"):
            self.assertEqual(self.choose(name)["state"],"ready")
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        source_ids=[]
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(packet["studio_observations"][-1]["result"]["data"],{"count":42})
            source_ids.extend(item["id"] for item in packet["local_observations"])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=ident,retain=True) for ident in source_ids],
                reflection=dict(topic="Measurement experience",insight="The observed measurement was 42 at the time of that inquiry.",
                    summary="Historical observation of the measurement.",importance="normal",feeling="",performance=None))),(30,8)
        self.model.side_effect=finish
        result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(self.calls,[{}])
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(len(self.agent.reflections("Measurement experience")),1)
        with self.agent.store() as db:
            from studio import agent_recall
            step=db.execute("SELECT step FROM goals WHERE id=?",(result["goal"],)).fetchone()[0]-1
            ref=agent_recall.work_observation_id(result["goal"],step)
            proof=agent_studio_turn.attention_origin(db,ref)
            self.assertTrue(proof)
        self.agent.consume_observations(source_ids,retain=False)
        self.assertEqual(self.agent.reflections("Measurement experience"),[])
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE topic='Measurement experience'").fetchone())
            self.assertNotIn(b"The observed measurement was 42 at the time of that inquiry.",db.serialize())
            self.assertEqual(agent_studio_turn.attention_origin(db,ref),proof)
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(result["goal"],)).fetchone()[0],"completed")
        self.assertEqual(self.calls,[{}])

    def test_deferred_original_observation_may_still_support_native_lesson(self):
        self.agent.memory(enabled=True,profile="Learn from attributable experiences.")
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.model.side_effect=lambda *a,**k:(json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[],
            reflection=dict(topic="Deferred observation",insight="A lesson without retaining the original source.",summary="Do not retain.",
                importance="normal",feeling="",performance=None))),(30,8))
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual([i["insight"] for i in self.agent.reflections("Deferred observation")],["A lesson without retaining the original source."])
        with self.agent.store() as db:
            self.assertTrue(db.execute("SELECT pending FROM arrival_observations WHERE event=?",(self.event,)).fetchone()[0])

    def test_discard_before_selected_read_does_not_dispatch(self):
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(self.model.call_count,1)
        ids=[item["id"] for item in self.seen[0]["local_observations"]]
        self.agent.consume_observations(ids,retain=False)
        before=len(self.f.team.sent)
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"held")
        self.assertEqual(len(self.f.team.sent),before)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.model.call_count,1)


    def test_lost_native_result_keeps_original_receipt_without_repeating_call(self):
        for name in ("catalog","inspect_app","inspect_operation"):
            self.assertEqual(self.choose(name)["state"],"ready")
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(self.choose("measure")["state"],"ready")
        def lost(request):
            reply=self.f.team.exchange(request)
            if request["action"]=="apps" and request["data"]["action"]=="call":
                raise TimeoutError("Lost the already committed private result.")
            return reply
        lost.studio_origin=ORIGIN
        self.wire.return_value=lost
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["retry_at"],now+30)
        self.wire.return_value=self.f.team.exchange
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.assertEqual(self.calls,[{}])
        self.assertEqual(self.model.call_count,4)
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            record=packet["studio_observations"][-1]["result"]
            self.assertEqual(record["state"],"confirmed_status_only")
            self.assertNotIn("data",record)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[])),(30,8)
        self.model.side_effect=finish
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.calls,[{}])
        from studio import agent_observation_turn as attention
        self.assertEqual(attention.wake(self.agent),"idle")


    def test_new_observation_does_not_repack_the_in_progress_context(self):
        from studio import agent_messages, agent_observation_turn as attention
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.f.post(self.room,"Genuinely new source during the original consideration.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(attention.wake(self.agent),"idle")
        first=[item["id"] for item in self.seen[0]["local_observations"]]
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([i["id"] for i in packet["local_observations"]],first)
            self.assertNotIn("Genuinely new source",prompt)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=ident,retain=True) for ident in first])),(30,8)
        self.model.side_effect=finish
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        # Wake offers then revalidates the allocation in the same writer.
        # Capturing the second exact pin must not enumerate old deferred
        # observations a third time just to rediscover that page.
        with patch.object(attention,"_affordable_pages",wraps=attention._affordable_pages) as pages:
            self.assertEqual(attention.wake(self.agent),"ready")
        self.assertEqual(pages.call_count,2)
        with self.agent.store() as db:
            config=json.loads(db.execute("""SELECT l.config FROM agent_goal_loops l JOIN goals g ON g.id=l.goal
                WHERE g.state='loop_ready' AND json_extract(l.config,'$.local_attention')=1""").fetchone()[0])
            self.assertEqual(config["attention_page"],digest(config["attention_pin"]))
            self.assertTrue(attention.current(db,self.agent,config["attention_pin"],pending=True))
            self.assertNotIn("Genuinely new source",json.dumps(config["attention_pin"]))
        def new_source(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([i["text"] for i in packet["local_observations"]],
                             ["Genuinely new source during the original consideration."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[])),(30,8)
        self.model.side_effect=new_source
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_later_unknown_keeps_first_exposure_fenced_but_new_source_advances(self):
        from studio import agent_messages, agent_observation_turn as attention
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.model.side_effect=TimeoutError("Original later model receipt is unknown.")
        original=Agent(self.agent.path).run(steps=1)
        self.assertEqual(original["state"],"unknown")
        new=self.f.post(self.room,"Genuinely new group observation.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(attention.wake(self.agent),"ready")
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertNotIn("Private source phrase",prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Genuinely new group observation."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[])),(30,8)
        self.model.side_effect=answer
        result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["state"],"completed")
        self.assertNotEqual(result["goal"],original["goal"])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(attention.wake(self.agent),"idle")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(original["goal"],)).fetchone()[0],"unknown")
            self.assertTrue(db.execute("SELECT pending FROM arrival_observations WHERE event=?",(self.event,)).fetchone()[0])
            self.assertTrue(db.execute("SELECT pending FROM arrival_observations WHERE event=?",(new,)).fetchone()[0])

    def test_reviewed_new_allowance_does_not_reexpose_later_unknown_source(self):
        from studio import agent_messages, agent_observation_turn as attention
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.model.side_effect=TimeoutError("Original second decision response lost.")
        original=Agent(self.agent.path).run(steps=1)
        self.assertEqual(original["state"],"unknown")
        request=agent_local.decision_key(self.agent.identity,original["goal"],2)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,reserve,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("unknown",0,1))
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=10,budget_micros=0,
            studio_actions=["apps"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"idle")
        self.f.post(self.room,"Independent new cue after reviewing allowance.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(attention.wake(self.agent),"ready")
        def answer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Independent new cue after reviewing allowance."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True) for item in packet["local_observations"]])),(30,8)
        self.model.side_effect=answer
        result=Agent(self.agent.path).run(steps=1)
        self.assertEqual(result["state"],"completed")
        self.assertNotEqual(result["goal"],original["goal"])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(attention.wake(self.agent),"idle")
        with self.agent.store(write=True) as db:
            self.assertEqual(tuple(db.execute("SELECT state,reserve,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("unknown",0,1))
            # An independently reconciled exact zero-cost outcome now allows
            # the reviewed later allowance to consider the still-pending source.
            agent_inference.reconcile(db,self.agent.actor,request,now=agent_local.now(),
                evidence="synthetic-known-no-answer",spent_micros=0)
        self.assertEqual(attention.wake(self.agent),"ready")
        def settled(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Please investigate the count. Private source phrase."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True) for item in packet["local_observations"]])),(30,8)
        self.model.side_effect=settled
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(attention.wake(self.agent),"idle")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,reserve,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("failed",0,1))


    def test_reviewed_allowance_does_not_reexpose_completed_later_checkpoint_loss(self):
        from studio import agent_messages, agent_observation_turn as attention,agent_iterative
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        self.model.side_effect=lambda *args,**kwargs:(json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(30,8))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
            with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                Agent(self.agent.path).run(steps=1)
        with self.agent.store() as db:
            goal,step=db.execute("SELECT id,step FROM goals").fetchone()
            self.assertEqual(step,2)
            request=agent_local.decision_key(self.agent.identity,goal,step)
            self.assertEqual(tuple(db.execute("SELECT state,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("completed",1))
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=10,budget_micros=0,
            studio_actions=["apps"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"idle")
        self.f.post(self.room,"Independent cue after completed receipt checkpoint loss.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(attention.wake(self.agent),"ready")
        def finish(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Independent cue after completed receipt checkpoint loss."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(30,8)
        self.model.side_effect=finish
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"completed")
        self.assertEqual(self.model.call_count,3)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("completed",1))
            self.assertEqual(db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()[0],2)
        self.assertEqual(attention.wake(self.agent),"idle")
        # Explicit trusted settlement of the exact known result releases a
        # reviewed-generation fence, without replaying the old operation.
        with self.agent.store(write=True) as db:
            authored,=db.execute("SELECT text FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()
            self.assertEqual(authored,"I considered the local observations.")
            receipt=agent_inference.reconcile(db,self.agent.actor,request,now=agent_local.now(),
                evidence="synthetic-confirmed-completed-receipt",spent_micros=0,text=authored)
            self.assertEqual(receipt["state"],"completed")
        self.assertEqual(attention.wake(self.agent),"ready")
        def reconsider(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Please investigate the count. Private source phrase."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(30,8)
        self.model.side_effect=reconsider
        settled=Agent(self.agent.path).run(steps=1)
        self.assertEqual(settled["state"],"completed")
        self.assertNotEqual(settled["goal"],goal)
        self.assertEqual(self.model.call_count,4)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,dispatches FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()),("completed",1))
        self.assertEqual(attention.wake(self.agent),"idle")

    def test_reviewed_allowance_may_reconsider_committed_deferred_native_source(self):
        from studio import agent_observation_turn as attention
        self.assertEqual(self.choose("catalog")["state"],"ready")
        self.assertEqual(Agent(self.agent.path).run(steps=1)["state"],"ready")
        def defer(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual([item["text"] for item in packet["local_observations"]],
                             ["Please investigate the count. Private source phrase."])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(30,8)
        self.model.side_effect=defer
        old=Agent(self.agent.path).run(steps=1)
        self.assertEqual(old["state"],"completed")
        self.assertEqual(attention.wake(self.agent),"idle")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=10,budget_micros=0,
            studio_actions=["apps"],observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        current=Agent(self.agent.path).run(steps=1)
        self.assertEqual(current["state"],"completed")
        self.assertNotEqual(current["goal"],old["goal"])
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(attention.wake(self.agent),"idle")


class HostedObservationStudio(ObservationStudio):
    hosted=True
