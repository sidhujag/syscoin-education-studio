"""Offline signed generic event scheduling under actual worker capacity."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio import (agent_arrival as wire, agent_cloud, agent_context, agent_inference,
                    agent_local, agent_messages, agent_models, agent_online, agent_store)
from studio.agent import Agent
from tests.activity_fixture import track_activity_reporters


ROUTE="llama:spare-worker"
OBJECTIVE="Finish the independent release measurement"
MESSAGE="The coordinator has a new question on the separate discussion."


class QueueTake(TestCase):
    def test_bounded_take_preserves_fifo_replay_and_lock_without_tail_walk(self):
        inbox=agent_online.Inbox()

        class Counted(dict):
            visits=0
            def __iter__(self):
                for key in super().__iter__():
                    self.visits+=1
                    self_test.assertTrue(inbox.lock.locked())
                    yield key
            def items(self):
                for item in super().items():
                    self.visits+=1
                    self_test.assertTrue(inbox.lock.locked())
                    yield item
            def __delitem__(self,key):
                self_test.assertTrue(inbox.lock.locked())
                return super().__delitem__(key)
            def pop(self,key):
                self_test.assertTrue(inbox.lock.locked())
                return super().pop(key)

        self_test=self
        for i in range(1000):
            inbox.wake(str(i),"chat")
            inbox.continue_replay("replay-"+str(i),str(i),"more")
        inbox.pending=Counted(inbox.pending)
        inbox.replay=Counted(inbox.replay)
        self.assertEqual(inbox.take(1,{"0"}),{"1":"chat"})
        self.assertTrue(inbox.event.is_set())
        self.assertEqual((len(inbox.pending),len(inbox.replay)),(999,1000))
        self.assertLess(inbox.pending.visits+inbox.replay.visits,10,
                        "Bounded take traversed unrelated backlog")

        inbox=agent_online.Inbox()
        for key,area in (("a","chat"),("b","work"),("c","personal-mail"),("d","chat")):
            inbox.wake(key,area)
        inbox.wake("a","work")
        for key in ("a","x","b","y"):
            inbox.continue_replay(key,key+"-stamp","more")
        for limit in (0,-1,float("nan")):
            self.assertEqual(inbox.take(limit),{})
            self.assertTrue(inbox.event.is_set())
        for limit in ("wrong",[],complex(1,0)):
            self.assertEqual(inbox.take(limit,{"a","b","c","d","x","y"}),{})
            with self.assertRaises(TypeError):
                inbox.take(limit)
            self.assertEqual((tuple(inbox.pending),tuple(inbox.replay)),(("a","b","c","d"),("a","x","b","y")))
            self.assertTrue(inbox.event.is_set())
        self.assertEqual(list(inbox.take(True,{"a"}).items()),[("b","work")])
        self.assertEqual(list(inbox.take(2,{"a","c"}).items()),[("d","chat"),("x",("replay","x-stamp"))])
        self.assertEqual(list(inbox.take().items()),[("a","all"),("c","personal-mail"),
                         ("b",("replay","b-stamp")),("y",("replay","y-stamp"))])
        self.assertTrue(inbox.event.is_set())
        self.assertEqual(inbox.take(),{"a":("replay","a-stamp")})
        self.assertFalse(inbox.event.is_set())
        self.assertEqual(inbox.take("wrong"),{})


class SpareWake(TestCase):
    def run_capacity(self, parallel, count, *, events=1, steps=None):
        home=Path(self.enterContext(TemporaryDirectory()))
        fleet=agent_cloud.Fleet(None,None)
        fleet.slot=lambda name:home/name
        names=["worker", *["other"+str(n) for n in range(count-1)]]
        signer=Ed25519PrivateKey.generate()
        actor_keys={}
        agents={}
        goals={}
        for name in names:
            a=agents[name]=Agent.create(fleet.slot(name),name)
            with a.store(write=True) as db:
                actor_keys[name]=wire.seed(db)
                db.execute("""UPDATE arrival_link SET workspace=?,reference=?,serial=10,id=1,
                    state='placed',origin='https://synthetic.invalid',member=?""",(wire._public(signer),("a" if name=="worker" else "b")*32,name))
                agent_inference.grant(db,a.actor,route=ROUTE,private=True,calls=30,payer="own")
            a.prefer(ROUTE)
            a.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
                                observation_sources=["studio_chat"],observation_wake=True))
            goals[name]=a.goal(OBJECTIVE+" "+name)
        a=agents["worker"]
        entered={name:Event() for name in names}
        release=Event()
        cognition=[Event() for _ in range(events)]
        available=[0]
        stop=Event()
        signed=[]
        packets=[]
        errors=[]
        run_bounds=[]
        actual_run=Agent.run
        def run_goal(agent,*args,**kwargs):
            run_bounds.append((kwargs.get("goal"),kwargs.get("steps")))
            return actual_run(agent,*args,**kwargs)
        lock=Lock()
        moment=agent_local.now()
        items=[dict(id=i,kind="group",thread="group:4",sender="coordinator",name="Coordinator",
                    title="Current conversation",text=MESSAGE if i==1 else "A second independent discussion.",at=moment+i)
               for i in range(1,events+1)]
        def exchange(request):
            name="worker" if request["reference"]=="a"*32 else names[1]
            wire._verify(actor_keys[name],b"request",request)
            self.assertEqual(request["workspace"],wire._public(signer))
            action=request["action"]
            with lock:
                signed.append((name,action))
            if action=="events":
                after=request["data"]["after"]
                selected=[item for item in items[:available[0]] if item["id"]>after] if name=="worker" else []
                through=selected[-1]["id"] if selected else after
                cursor=agent_messages.issue_event_cursor(signer,request["reference"],name,after,through,selected)
                result=dict(events=selected,cursor=cursor,more=False)
            elif action=="presence":
                result=dict(accepted=True)
            else:
                raise AssertionError("Unexpected synthetic Studio action: "+action)
            return wire._signed(signer,b"reply",dict(request=agent_store.digest(request),id=1,
                    state="placed",member=name,result=result))
        exchange.studio_origin="https://synthetic.invalid"
        def model(route,prompt,**kw):
            packet=json.loads(prompt)
            objective=packet["objective"]
            if objective.startswith(OBJECTIVE):
                entered[objective.rsplit(" ",1)[-1]].set()
                if not release.wait(15):
                    raise AssertionError("Timed worker not released.")
                return agent_models.NativeTurn("Original task complete."),(3,2)
            with lock:
                index=len(packets)
                packets.append((packet,kw["instructions"],not release.is_set()))
            cognition[index].set()
            if index+1==events:
                stop.set()
            return agent_models.NativeTurn("The separate question can wait."),(3,2)

        inbox=agent_online.Inbox()
        links=Mock()
        links.take_mail.return_value=None
        links.sync.return_value=None
        links.mailboxes.return_value=None
        def run():
            try:
                argv=[*names,"--parallel",str(parallel)]
                if steps is not None:
                    argv.extend(("--steps",str(steps)))
                outcome=agent_online.serve(argv,3600,stop)
                if outcome!=0:
                    errors.append(outcome)
            except Exception as exc:
                errors.append(exc)

        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(fleet)))
        self.enterContext(patch.object(wire,"https",return_value=exchange))
        self.enterContext(patch.object(agent_online,"Inbox",return_value=inbox))
        self.enterContext(patch.object(agent_online.agent_stream,"Connections",return_value=nullcontext(links)))
        self.enterContext(patch.object(Path,"write_text"))
        self.enterContext(patch.object(agent_models,"complete",side_effect=model))
        self.enterContext(patch.object(Agent,"run",run_goal))
        track_activity_reporters(self)
        worker=Thread(target=run)
        worker.start()
        try:
            for event in entered.values():
                self.assertTrue(event.wait(5),"ordinary model not reached")
            with a.store() as db:
                self.assertEqual(agent_context.self_status(db,a.actor,agent_local.now())["status"],"working")
                self.assertTrue(db.execute("SELECT lease FROM goals WHERE id=?",(goals["worker"],)).fetchone()[0])
            available[0]=1
            inbox.wake("worker","chat")
            if parallel>count:
                self.assertTrue(cognition[0].wait(5),"free worker lane did not consider signed event")
                self.assertFalse(release.is_set())
                with a.store() as db:
                    self.assertTrue(db.execute("SELECT lease FROM goals WHERE id=?",(goals["worker"],)).fetchone()[0])
                self.assertIn(OBJECTIVE+" worker",packets[0][1])
                self.assertIn('"status":"working"',packets[0][1])
                for index in range(1,events):
                    available[0]=index+1
                    inbox.wake("worker","chat")
                    self.assertTrue(cognition[index].wait(5),"later independent event was not considered during ongoing work")
                    self.assertFalse(release.is_set())
            else:
                self.assertFalse(cognition[0].wait(.3),"new model exceeded configured lanes")
                self.assertNotIn(("worker","events"),signed)
            release.set()
            self.assertTrue(cognition[-1].wait(5),"queued event never considered after capacity freed")
        finally:
            release.set()
            stop.set()
            worker.join(15)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors,errors)
        self.assertEqual(len(packets),events)
        for index,(packet,guide,overlapped) in enumerate(packets):
            self.assertEqual(overlapped,parallel>count)
            self.assertEqual([i["body"]["text"] if "body" in i else i["text"] for i in packet["local_observations"]],
                             [items[index]["text"]])
        with a.store() as db:
            states=dict(db.execute("SELECT id,state FROM goals"))
            attention=[r[0] for r in db.execute("SELECT goal FROM goal_operations WHERE operation LIKE 'attention:%'")]
            self.assertEqual(len(attention),events)
            self.assertTrue(all(states[g]=="completed" for g in attention))
            self.assertCountEqual([(g,bound) for g,bound in run_bounds if g in attention],
                                  [(g,steps) for g in attention])
            self.assertEqual(states[goals["worker"]],"completed")
        self.assertEqual(agent_messages.observations(a)["acknowledged"],events)

    def test_spare_lane_considers_signed_event_while_original_task_remains_active(self):
        self.run_capacity(2,1)

    def test_later_independent_signed_events_use_same_available_lane(self):
        self.run_capacity(2,1,events=2,steps=1)

    def test_single_lane_does_not_interrupt_active_work(self):
        self.run_capacity(1,1)

    def test_saturated_two_lanes_do_not_exceed_capacity(self):
        self.run_capacity(2,2)


class ManagedSpare(TestCase):
    def test_managed_team_uses_same_spare_lane_for_signed_independent_group_event(self):
        from studio import agent_hiring, org_chat
        from tests import test_agent_team as team, test_agent_hiring as hiring
        from tests.borrowed_fixture import setup_fixture
        t=setup_fixture(self,team.Team())
        t.cohort(1,memory=True)
        child=t.workers[0]
        track_activity_reporters(self,owns=lambda agent:agent.identity==child.identity)
        slot=t.slots[0]
        child.prefer(hiring.LOCAL["route"])
        child.continuation(dict(route=hiring.LOCAL["route"],effort="low",steps=2,budget_micros=0,
                                observation_sources=["studio_chat"],observation_wake=True))
        objective=OBJECTIVE+" managed"
        goal=child.goal(objective,text="The independent local evidence is ready.")
        with t.f.db() as db:
            member=wire.receipt(child)["member"]
            room=org_chat.change(db,hiring.NOW,dict(action="create_group",title="Independent discussion",
                members=[member]))["group_id"]
        from tests.native_work_fixture import actual_functions
        entered,release,cognition,delivered,duplicate=Event(),Event(),Event(),Event(),Event()
        packets=[]
        def exchange(packet):
            result=t.send(packet)
            if packet["action"]=="deliver":
                delivered.set()
            return result
        exchange.studio_origin=t.send.studio_origin
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            if body.get("objective")==objective:
                entered.set()
                if not release.wait(15):
                    raise AssertionError("Managed work not released.")
                return agent_models.NativeTurn("Original managed task complete."),(3,2)
            if packets:
                duplicate.set()
            packets.append((body,kw["instructions"],not release.is_set()))
            self.assertEqual(body["message"],MESSAGE)
            self.assertEqual(body["sender"]["id"],"owner")
            self.assertEqual(body["as_member"]["name"],child.name)
            self.assertIn("listen",actual_functions(kw))
            cognition.set()
            return agent_models.NativeTurn("",dict(id="listen-choice",name="listen",arguments={})),(3,2)
        inbox=agent_online.Inbox()
        argv=[hiring.PARENT,"--parallel","2","--serve-resources",str(t.f.root/"team.json")]
        outcomes=[]
        worker=Thread(target=lambda:outcomes.append(agent_hiring.run_team(
            t.f.fleet,t.cfg,transport=exchange,parallel=2,online=inbox,argv=argv)))
        with (patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(t.f.fleet)),
              patch.object(wire,"https",return_value=exchange),
              patch.object(agent_models,"complete",side_effect=model)):
            worker.start()
            try:
                self.assertTrue(entered.wait(10))
                with t.f.db() as db:
                    event=org_chat.post(db,hiring.NOW,dict(group_id=room,revision=1,body=MESSAGE))["event_id"]
                inbox.wake(slot,"chat")
                self.assertTrue(cognition.wait(10))
                self.assertFalse(release.is_set())
                self.assertIn(objective,packets[0][1])
                self.assertIn('"status":"working"',packets[0][1])
                self.assertEqual(packets[0][0]["message"],MESSAGE)
                self.assertTrue(delivered.wait(5),"exact signed group listen did not settle")
                self.assertFalse(duplicate.wait(.3),"a settled group event triggered duplicate cognition")
                with child.store() as db:
                    self.assertTrue(db.execute("SELECT lease FROM goals WHERE id=?",(goal,)).fetchone()[0])
            finally:
                release.set()
                worker.join(20)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes,[["completed"]])
        self.assertEqual(len(packets),1)
        self.assertTrue(packets[0][2])
        delivery,=[p["data"] for p in t.f.sent if p["action"]=="deliver"]
        self.assertEqual((delivery["event"],delivery["body"]),(event,""))
        cold=Agent(child.path)
        self.assertFalse(agent_messages.observations(cold)["items"])
        remembered,=[row for row in agent_messages.observations(cold,pending=False)["items"]
                     if row["id"]==event]
        self.assertEqual((remembered["kind"],remembered["thread"],remembered["sender"],
                          remembered["text"],remembered["source"],remembered["pending"]),
                         ("group",f"group:{room}","owner",MESSAGE,delivery["source"],False))
        from studio import agent_observation_turn, agent_recall
        with cold.store() as db:
            ident=agent_observation_turn.qualify("studio_chat",event,agent_messages._scope(db),remembered)
            recalled,=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[ident]))["items"]
        self.assertEqual((recalled["id"],recalled["source"],recalled["text"],recalled["pending"]),
                         (ident,"studio_chat",MESSAGE,False))
        with child.store() as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"completed")
            self.assertFalse(db.execute("SELECT 1 FROM goals WHERE objective=?",
                                        (agent_observation_turn.OBJECTIVE,)).fetchone())
            # Operation bindings are installed lazily by create_local_goal.
            # Absence of the table is valid evidence of no generated goal.
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='goal_operations'").fetchone():
                self.assertFalse(db.execute("SELECT 1 FROM goal_operations WHERE operation LIKE 'attention:%'").fetchone())
