"""Signed native capabilities chosen from an ordinary private continuation."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_local, agent_models, agent_studio_turn, app_native, org_apps, org_store
from studio.agent import Agent
from studio.agent_store import digest
from tests import test_agent_apps

ROUTE="llama:private-studio"
ORIGIN="https://studio.example"


class Turn(TestCase):
    def setUp(self):
        self.enterContext(patch.object(test_agent_apps.SignedApps.exchange,"studio_origin",ORIGIN,create=True))
        f=self.f=test_agent_apps.SignedApps()
        f.setUp()
        self.addCleanup(f.doCleanups)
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
        self.model=self.enterContext(patch.object(agent_models,"complete"))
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
            self.assertNotIn("reflection",kw["schema"]["properties"])
            self.assertNotIn("Personal note",prompt)
            self.assertEqual(data["studio_observations"][-1]["result"]["data"]["count"],42)
            self.assertNotIn("forest-quartz-7",str(self.seen))
            return json.dumps(dict(action="answer",text="42",next="keep")),(25,9)
        self.assertEqual(self.step(goal,answer)["text"],"42")
        self.assertEqual(self.calls,[{"batch":"forest-quartz-7"}])
        self.assertFalse(self.f.calls)  # no external MCP provider invocation
        self.assertEqual(self.agent.reflections(),[])
        with self.agent.store() as db:
            checkpoints=list(db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(goal,)))
            self.assertNotIn("Blue oak count",str([tuple(c) for c in checkpoints]))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_studio_turn WHERE goal=?",(goal,)).fetchone()[0],4)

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

    def test_model_selected_signed_catalog_and_tool_pages(self):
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


class ChannelCard(TestCase):
    def test_explicit_card_response_is_selected_from_current_card_in_a_normal_goal(self):
        from studio import agent_arrival, agent_chat, agent_messages
        from tests import test_peer_placement
        self.enterContext(patch.object(test_peer_placement.Placement.exchange,"studio_origin",ORIGIN,create=True))
        team=test_peer_placement.Placement()
        team.setUp()
        self.addCleanup(team.doCleanups)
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
        provider=self.enterContext(patch.object(agent_models,"complete",side_effect=select))
        for _ in range(4):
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


class AssignedStudio(TestCase):
    def test_accepted_team_assignment_can_discover_a_signed_native_capability(self):
        from tests import test_agent_assignment as assignments, test_agent_initiative as base, test_peer_participation as peers
        from tests.peer_workspace import PeerWorkspace
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",ORIGIN,create=True))
        assigned=assignments.Assigned()
        assigned.setUp()
        self.addCleanup(assigned.doCleanups)
        assigned.prepare(calls=15,model_calls=15)
        worker=assigned.agent
        worker.continuation(dict(route=base.LOCAL,effort="low",steps=11,budget_micros=0,studio_actions=["apps","channels","changes"]))
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=assigned.w.transport))
        called=[]
        def read(ctx,args):
            called.append(args)
            return app_native.Reply("A private measurement.",dict(rows=18))
        app=app_native.App("studio.measurement","Measurement","Measure the current count.",
            lambda ctx:[app_native.Tool("measure","Measure","Return a private count.",read,recheck=lambda _ctx,stamp:stamp==digest({"rows":18}))] if ctx.agent else [])
        assigned.w.service.apps=assigned.w.service.swarm.org_apps=org_apps.Hub(native=(app,))
        state=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            fields=kw["schema"]["properties"]
            actions=fields["action"]["enum"]
            if "accept_1" in actions:
                value=peers.decision("accept","I can investigate.")
            elif "work_1" in actions:
                value=dict(action="work_1",title="",text="Consider current capabilities.")
            else:
                names=[v["name"] for v in packet["methods"].values()]
                step=next((n for n in ("catalog","inspect_app","inspect_operation","measure")
                           if n in names),None)
                observed=packet.get("studio_observations",[])
                if observed and observed[-1]["kind"]=="call":
                    self.assertEqual(fields["delivery"]["enum"],["retain"])
                    self.assertEqual(observed[-1]["result"]["data"]["rows"],18)
                    value=dict(action="answer",text="Retain the private count.",next="keep",delivery="retain")
                else:
                    self.assertIn(step,names)
                    key=next(k for k,v in packet["methods"].items() if v["name"]==step)
                    state.append(step)
                    value=dict(action=key,text="",next="keep",delivery="retain")
            return json.dumps(value),(30,8)
        assigned.model.side_effect=choose
        goal=assigned.start()
        for i in range(12):
            assigned.wake()
            if worker.inspect()["goals"][0]["state"]=="completed":
                break
        self.assertEqual(worker.inspect()["goals"][0]["state"],"completed")
        self.assertEqual(state,["catalog","inspect_app","inspect_operation","measure"])
        self.assertEqual(called,[{}])
        self.assertNotIn("Retain the private count",str(assigned.history()))
        with worker.store() as db:
            config=json.loads(db.execute("SELECT config FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0])
            self.assertEqual(config["studio_actions"],["apps","channels"])
