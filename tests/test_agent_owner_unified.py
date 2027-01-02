"""Signed owner conversation, private cognition independent of outward receipt."""
from tests.local_result_fixture import local_status
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions,reflection_fields

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio.agent import Agent
from studio import (agent_arrival as wire, agent_arrival_mail, agent_inference as ai, agent_memory, agent_messages,
                    agent_models, agent_observation_turn as attention, agent_recall, agent_store)

ROUTE = "llama:attention"


class OwnerUnified(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = a = Agent.create(root/"slot", "Rae")
        self.signer = Ed25519PrivateKey.generate()
        self.scope = (wire._public(self.signer), "a"*32, "worker")
        with a.store(write=True) as db:
            wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin='',id=1,
                state='placed',member=?""", self.scope)
            ai.grant(db,a.actor,route=ROUTE,private=True,calls=30,payer="own")
        a.prefer(ROUTE)
        a.memory(enabled=True,profile="I preserve source-labelled experience.")
        self.requests=[]
        self.turn=0
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=self.answer))
        # Retain two earlier sources beyond the most recent replay page.
        self.rows = [self.event(1,"coordination","card:101","colleague","Colleague",
            "Coordination update","card response",coordination=dict(type="card.response",
                object="card:101",revision=1,facts=dict(button="status",
                values=dict(status="Artifact Atlas checked")),expires=0)),
            self.event(2,"message","dm:worker","owner","Owner","Direct message","Juniper warehouse batches are 17.")]
        self.rows.extend(self.event(i,"message","dm:worker","owner","Owner","Daily note",
            f"Routine unrelated weather {i}.") for i in range(3,25))
        self.assertEqual(agent_messages.catch_up(a,self.send),"caught_up")
        ids=[attention.qualify(source,i,self.scope,self.rows[i-1])
             for i,source in enumerate(("studio_callbacks","studio_chat"),1)]
        a.consume_observations(ids,retain=True)
        self.assertEqual([r["pending"] for r in a.open_observations(ids)["items"]],[False,False])
        self.assertEqual(self.model.call_count,0)

        self.question="Review the Marigold controller calibration."
        self.lesson="Marigold controller requires the alternate calibration sequence."
        self.msg=dict(id=25,kind="message",sender="owner",subject="Calibration",
                      body=self.question,source="e"*64,can_reply=True,
                      observation=dict(at=1800000025,title="Rae",name="Owner",event_subject="Calibration"))
        self.rows.append(self.event(25,"message","dm:worker","owner","Owner","Rae",self.question,event_subject="Calibration"))
        self.delivered=[]
        self.drop=False
        self.lookup=False
        self.hide_anchor=False
        self.first_action=None
        self.app_calls=[]
        self.provider_body="Source body: synthetic provider sample 735."

    @staticmethod
    def event(i,kind,thread,sender,name,title,text,**extra):
        return dict(id=i,at=1800000000+i,kind=kind,thread=thread,sender=sender,
                    name=name,title=title,text=text,**extra)

    def answer(self, route, prompt, **kw):
        self.assertEqual(route,ROUTE)
        self.prompt=prompt
        if ("remember_reflection" not in actual_functions(kw) and
                "reflection" not in (kw.get("schema") or {}).get("properties",{})):
            return "I considered earlier context.",(30,10)
        props=reflection_fields(kw)
        draft=dict(topic="",insight="",summary="",importance="normal",
                   feeling="",performance=None,replaces=0,used=[])
        if self.reflect:
            draft.update(topic="Artifact Atlas",insight="Keep the Atlas artifact check in mind.",
                         summary="A colleague reported the checked artifact.",used=[1])
        return json.dumps(dict(text="I considered earlier context.",
            reflection={k:v for k,v in draft.items() if k in props})),(30,10)

    def ask(self,topic,*,reflect=False):
        self.reflect=reflect
        self.turn+=1
        fresh=Agent(self.agent.path)
        goal=fresh.goal(topic,text="Recall the earlier source if useful.",
                        operation=f"recall-{self.turn}")
        result=fresh.run(goal=goal,route=ROUTE)
        self.assertEqual(result["state"],"completed",result)
        return self.prompt

    def send(self,packet):
        req=wire._verify(packet["public_key"],b"request",packet)
        action,data=req["action"],req["data"]
        self.assertEqual((req["workspace"],req["reference"]),self.scope[:2])
        self.requests.append(req)
        if action=="events":
            start=(data["after"] if "after" in data else
                   agent_messages.event_cursor(data["cursor"],*self.scope)["through"])
            tail=[r for r in self.rows if r["id"]>start]
            selected=tail[:data["limit"]]
            through=selected[-1]["id"] if selected else start
            result=dict(events=selected,cursor=agent_messages.issue_event_cursor(
                self.signer,*self.scope[1:],start,through,selected),more=len(tail)>len(selected))
        elif action=="apps":
            self.assertEqual(data["owner_dm"],dict(event=self.msg["id"],source=self.msg["source"]))
            if data["action"]=="call":
                self.app_calls.append(data)
                result=dict(item=dict(state="succeeded",app=data["app"],revision=data["revision"],
                    tool=data["tool"],version=data["version"],request_id=data["request_id"],
                    present=True,data=dict(body=self.provider_body)))
            elif data["action"]=="check_answer":
                self.assertEqual(data["evidence"][0]["request_id"],self.app_calls[-1]["request_id"])
                result={"current":True}
            else:
                self.fail(data)
        elif action=="poll":
            if "recall" in data:
                items=[r for key in data["recall"] for r in self.rows if r["id"]==key
                       and not (self.hide_anchor and key==self.msg["id"])]
                result=dict(items=items,check=agent_store.digest([data["source"],data["recall"],items]))
            elif "lookup" in data:
                items=[r for r in self.rows if r["id"]==2]
                page=dict(items=items,before=0)
                result=dict(page=page,check=agent_store.digest([data["source"],data["lookup"],page]))
            elif "checksum" in data:
                result=dict(event=self.delivered[-1]["id"]) if self.delivered else {}
            else:
                result=dict(enabled=True,messages=[] if self.delivered else [self.msg],
                            private_text=[self.msg["id"]],contacts=[])
        else:
            self.assertEqual(action,"deliver")
            self.assertEqual(data["event"],self.msg["id"])
            self.assertEqual(data["source"],self.msg["source"])
            if self.hide_anchor:
                self.assertNotIn("recall",data)
                self.assertNotIn("recall_check",data)
            else:
                self.assertEqual(data["recall"],[self.msg["id"]])
            self.assertNotIn(self.lesson,str(data))
            if self.drop:
                raise OSError("synthetic unavailable outward receipt")
            item=self.event(self.msg["id"]+1,"progress","dm:worker","worker","Rae","Rae",
                            data["body"],reply_to=self.msg["id"])
            self.delivered.append(item)
            self.rows.append(item)
            result=dict(state="delivered",event=item["id"],observation=item)
        return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                            state="placed",member=self.scope[2],result=result))

    def private_answer(self,route,prompt,**kw):
        self.assertEqual(route,ROUTE)
        self.prompt=prompt
        fields=reflection_fields(kw)
        draft=dict(topic="Marigold controller",insight=self.lesson,summary=self.lesson,
                   importance="high",feeling="",performance=None,replaces=0,used=[])
        if self.first_action:
            action=self.first_action
            self.first_action=None
            value=dict(action=action,text="")
            draft.update(topic="",insight="",summary="")  # A read alone is not a native remember function.
        elif self.lookup:
            self.lookup=False
            value=dict(action="history",text=dict(query="Atlas",person="owner",group="",direction="received",limit=2,before=0))
            draft.update(topic="",insight="",summary="")  # A read alone is not a native remember function.
        else:
            value=dict(action="answer",text="I have considered the calibration.")
        value["reflection"]={k:v for k,v in draft.items() if k in fields}
        return json.dumps(value),(30,10)

    def teach(self,*,drop=False,lookup=False):
        self.drop=drop
        self.lookup=lookup
        self.model.side_effect=self.private_answer
        if drop:
            try:
                result=agent_arrival_mail.idle(self.agent,self.send,mail_tools=True)
            except OSError:
                result="unknown"
            self.assertNotEqual(result,"completed")
        else:
            if lookup:
                self.assertEqual(agent_arrival_mail.idle(self.agent,self.send,mail_tools=True),"ready")
                self.assertEqual(self.agent.reflections("Marigold"),[])
            self.assertIn(agent_arrival_mail.idle(self.agent,self.send,mail_tools=True),("completed","answered"))
        self.model.side_effect=self.answer

    def assert_learning(self):
        row,=[r for r in self.agent.reflections("Marigold") if r["insight"]==self.lesson]
        with self.agent.store() as db:
            scope,origins=db.execute("SELECT scope,origins FROM agent_insights WHERE id=?",(row["id"],)).fetchone()
            self.assertEqual(scope,"personal")
            self.assertNotIn("events",json.loads(origins))
            record=agent_recall.exact_record(db,"reflection:"+row["id"],self.agent)
            self.assertIn(self.lesson,record["text"])
            self.assertIn("studio_chat",record["provenance"])
        packet=json.loads(self.ask("Marigold controller"))
        self.assertIn(self.lesson,str(packet["your_memory"]))
        return row

    def test_signed_owner_lesson_before_external_receipt_and_after_canonical_replay(self):
        self.teach(drop=True)
        self.assertEqual(self.delivered,[])
        row=self.assert_learning()
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        self.assert_learning()
        self.assertEqual(len([r for r in self.agent.reflections("Marigold") if r["id"]==row["id"]]),1)
        key=attention.qualify("studio_chat",25,self.scope,self.rows[-1])
        self.agent.consume_observations([key],retain=False)
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+row["id"],self.agent))
        self.assertNotIn(self.lesson,str(self.agent.reflections()))

    def test_current_signed_inbox_is_memory_even_if_optional_history_omits_it(self):
        # The actual signed current message is observed, even if current
        # Studio reference policy does not return it on a history read.
        self.hide_anchor=True
        self.teach()
        self.assertEqual(len(self.delivered),1)
        self.assert_learning()
        source=attention.qualify("studio_chat",25,self.scope,{})
        self.agent.consume_observations([source],retain=False)
        self.assertNotIn(self.lesson,str(self.agent.reflections()))

    def test_later_actual_signed_history_read_learns_on_final_model(self):
        self.teach(lookup=True)
        self.assert_learning()
        self.assertEqual(len(self.delivered),1)
        self.assertNotIn("An unexecuted lookup",str(self.agent.reflections()))

    def test_correction_retires_old_learned_experience(self):
        self.teach(drop=True)
        row=self.assert_learning()
        self.rows.append(self.event(26,"message","dm:worker","owner","Owner","Rae",
                             "Marigold controller needs the primary sequence instead.",supersedes=25))
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+row["id"],self.agent))
        packet=json.loads(self.ask("Marigold controller"))
        self.assertNotIn(self.lesson,str(packet["your_memory"]))
        self.assertIn("primary sequence",str(packet["your_memory"]))


    def test_descendant_and_current_private_grant(self):
        self.teach(drop=True)
        original=self.assert_learning()
        self.ask("Marigold controller",reflect=True)
        descendants=[r for r in self.agent.reflections() if original["id"] in r["parents"]]
        self.assertTrue(descendants)
        from studio import agent_inference
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,ROUTE)
        count=self.model.call_count
        goal=self.agent.goal("Marigold controller",text="Consider the earlier source.",operation="revoked")
        result=self.agent.run(goal=goal,route=ROUTE)
        self.assertNotEqual(result["state"],"completed")
        self.assertEqual(self.model.call_count,count)
        # Revoking a grant doesn't delete the actor's own learned context.
        self.assertIn(self.lesson,str(self.agent.reflections()))
        key=attention.qualify("studio_chat",25,self.scope,self.rows[-1])
        self.agent.consume_observations([key],retain=False)
        with self.agent.store() as db:
            for row in [original,*descendants]:
                self.assertIsNone(agent_recall.exact_record(db,"reflection:"+row["id"],self.agent))

    def mixed_identity(self,duplicate):
        work="Marigold controller engineering check."
        lesson="I learned from the independent Marigold engineering check."
        def prior(route,prompt,**opts):
            fields=reflection_fields(opts)
            draft=dict(topic="Marigold controller",insight=lesson,summary="",importance="high",
                       feeling="",performance=None,replaces=0,used=[])
            return json.dumps(dict(text="Completed the private check.",reflection={k:draft[k] for k in fields})),(30,10)
        self.model.side_effect=prior
        goal=self.agent.goal(work,text=self.question if duplicate else "Marigold controller fasteners are verified.",operation="mixed-work")
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE)["state"],"completed")
        self.teach(drop=True)
        self.assert_learning()
        offered=[]
        def identity(route,prompt,**opts):
            fields=reflection_fields(opts)
            cards=json.loads(prompt)["your_memory"]["reminders"]
            numbers={card["thought"]:card["number"] for card in cards}
            self.assertIn(lesson,numbers,cards)
            self.assertIn(self.lesson,numbers,cards)
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            allowed=True
            offered.append(allowed)
            draft=dict(topic="Marigold controller",insight="My engineering approach has changed." if allowed else "",
                       summary="",importance="high",
                       feeling="",performance=None,replaces=0,
                       used=[])
            return json.dumps(dict(text="Considered the evidence.",reflection={k:draft[k] for k in fields})),(30,10)
        self.model.side_effect=identity
        goal=self.agent.goal("Marigold controller engineering approach",text="Consider the two reports.",operation="mixed-identity")
        result=self.agent.run(goal=goal,route=ROUTE)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(offered,[True])
        self.assertTrue(any(r["insight"]=="My engineering approach has changed." for r in self.agent.reflections()))

    def test_distinct_owner_and_work_experience_support_identity(self):
        self.mixed_identity(False)

    def test_same_owner_and_work_report_is_not_two_independent_experiences(self):
        self.mixed_identity(True)


    def begin_tool(self,action):
        self.first_action=action
        self.model.side_effect=self.private_answer
        state=agent_arrival_mail.idle(self.agent,self.send,mail_tools=True,apps=action=="apps",
                                     resources=action=="resources")
        self.assertEqual(state,"ready")
        with self.agent.store() as db:
            request,=db.execute("SELECT request FROM agent_pending_insights WHERE event=25").fetchone()
        self.assertEqual(self.agent.reflections("Marigold"),[])
        return request

    def test_actual_signed_app_report_learns_without_raw_provider_body(self):
        from contextlib import ExitStack
        from studio import agent_app_turn,agent_memory_mail
        request=self.begin_tool("apps")
        key=request.split(":",1)[1]
        def current(db,destination=None):
            return agent_memory_mail.current(db,request)
        turn=agent_app_turn.Turn(self.agent,self.send,self.msg,dict(route=ROUTE,effort="low"),
                               dict(objective="owner-calibration"),key,current)
        app=dict(id="forge",revision=1,native=False)
        tool=dict(name="build_status",version="b"*64,approval="a"*64)
        plan=dict(app=app,tool=tool,arguments={})
        turn.evidence.append(dict(app=app["id"],revision=app["revision"],
                                  request_id="app-"+agent_store.digest([key,"read"]),approval=tool["approval"]))
        with ExitStack() as running:
            reply=turn._decide("read",lambda:turn._read("read",plan,running))
        self.assertEqual(reply["state"],"completed",reply)
        self.assertEqual(len(self.app_calls),1)
        self.assertIn(self.provider_body,self.prompt)
        self.assertEqual(self.delivered,[])
        self.model.side_effect=self.answer
        row=self.assert_learning()
        self.assertIn("studio_app",row["provenance"])
        with self.agent.store() as db:
            saved=db.execute("SELECT insight,origins FROM agent_insights WHERE id=?",(row["id"],)).fetchone()
            self.assertNotIn(self.provider_body,str(tuple(saved)))
        count=self.model.call_count
        self.assertEqual(turn._decide("read",lambda:self.fail("repeated app read"))["state"],"completed")
        self.assertEqual(self.model.call_count,count)

    def test_only_local_actions_after_app_discovery_can_inform_the_reply(self):
        self._local_after_lookup(app=True)

    def test_only_local_actions_after_resource_discovery_can_inform_the_reply(self):
        self._local_after_lookup(app=False)

    def _local_after_lookup(self,*,app):
        from studio import agent_apps,agent_shared
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0))
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        page=dict(items=[dict(id="forge",revision=1,name="Forge",provider="Lab",description="Calibration",
                              enabled=True,permissions=dict(invoke=True))],next=None)
        def wake():
            return agent_arrival_mail.idle(Agent(self.agent.path),self.send,mail_tools=True,
                                           apps=app,resources=not app)
        def model(route,prompt,**kw):
            task=json.loads(prompt)
            if self.model.call_count==1:
                action=dict(id="menu",name="search_apps",arguments=dict(query="")) if app else (
                    dict(id="menu",name="list_resources",arguments={}))
                return agent_models.native_turn("",action,kw["functions"]),(30,8)
            if self.model.call_count==2:
                self.assertTrue(task["choices" if app else "resources"])
                note=dict(id="note",name="write_notepad",arguments=dict(text="Private draft."))
                timer=dict(id="timer",name="schedule_reminder",arguments=dict(at=1,reason="Private attempt."))
                return agent_models.native_turn("",(note,timer),kw["functions"]),(30,8)
            self.assertEqual(local_status(task["previous_local_results"]),
                             dict(write_notepad=dict(ok=True),schedule_reminder=dict(ok=False)))
            self.assertNotIn("Private attempt.",prompt)
            return agent_models.NativeTurn("The note was saved. The reminder failed."),(30,8)
        self.model.side_effect=model
        with patch.object(agent_apps.Client,"catalog",return_value=page),patch.object(agent_shared,"menu",return_value=[entry]), \
                patch.object(agent_shared,"use",side_effect=AssertionError("No service was selected.")):
            self.assertEqual(wake(),"ready")
            self.assertEqual(wake(),"ready")
            self.assertEqual(self.model.call_count,2)
            self.assertFalse(self.delivered)
            self.assertEqual(wake(),"completed")
            self.assertEqual(wake(),"idle")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual([r["text"] for r in self.delivered],["The note was saved. The reminder failed."])
        self.assertNotIn("Private draft.",str(self.requests))
        self.assertNotIn("Private attempt.",str(self.requests))
        self.assertFalse(self.app_calls)

    def test_resource_between_local_only_turns_survives_lost_ack_and_export(self):
        self._resource_after_local_results(with_note=False)

    def test_resource_report_after_expired_timer_and_saved_note(self):
        self._resource_after_local_results(with_note=True)

    def test_replaced_grant_retires_resource_context_with_resources_off(self):
        self._resource_after_local_results(with_note=False,replace_grant=True)

    def _resource_after_local_results(self,*,with_note,replace_grant=False):
        import os
        from studio import agent_local,agent_reminders,agent_shared,cloud_usage
        from tests.test_agent_mail_memory_accounting import LocalHistoryAccounting,ROUTES,totals
        route=ROUTES[0]
        self.enterContext(patch.dict(os.environ,FIXTURE_MODEL_KEY="synthetic-test-only"))
        with self.agent.store(write=True) as db:
            LocalHistoryAccounting.grant(db,self.agent.actor,route)
        self.agent.prefer(route,effort="low")
        self.agent.continuation(dict(route=route,effort="low",steps=8,budget_micros=30000))
        entry,binding=agent_shared._offer("calibrate","Calibration check",
            dict(kind="host",grant="b"*64,host="lab"),server="Lab")
        self.enterContext(patch.object(agent_shared,"_catalog",return_value=[(entry,binding)]))
        now=1800000040
        self.enterContext(patch.object(agent_local,"now",return_value=now))
        reply="Calibration checked. Only the first reminder was set."
        def model(selected,prompt,**kw):
            self.assertEqual(selected,route)
            data=json.loads(prompt)
            n=self.model.call_count
            self.assertNotIn("local_history",data)
            self.assertNotIn("Private expired request",prompt)
            if n==1:
                call=dict(id="menu",name="list_resources",arguments={})
            elif n in (2,3):
                self.assertIn(entry["key"],[r["key"] for r in data["resources"]])
                if n==2:
                    call=dict(id="later",name="schedule_reminder",arguments=dict(at=now+3600,reason="Private calibration follow-up"))
                else:
                    self.assertEqual(local_status(data["previous_local_results"]),dict(schedule_reminder=dict(ok=True)))
                    call=dict(id="run",name="use_resource",arguments=dict(
                        choice=entry["key"],purpose="Check calibration",arguments_json="{}"))
            else:
                self.assertIn(self.provider_body,str(data["receipt"]))
                if n==4:
                    call=dict(id="past",name="schedule_reminder",arguments=dict(at=1,reason="Private expired request"))
                    if with_note:
                        call=(call,dict(id="pad",name="write_notepad",arguments=dict(text="Private working draft.")))
                else:
                    self.assertEqual(n,5)
                    expected=dict(schedule_reminder=dict(ok=False))
                    if with_note:
                        expected["write_notepad"]=dict(ok=True)
                    self.assertEqual(local_status(data["previous_local_results"]),expected)
                    call=None
            return agent_models.native_turn("" if call else reply,call,kw["functions"]),cloud_usage.Usage((8,2),{},cost_micros=10)
        self.model.side_effect=model
        operations=[]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]=="resource":
                self.requests.append(req)
                data=req["data"]
                if data["action"]=="host_request":
                    self.assertEqual((data["method"],data["arguments"]),("calibrate",{}))
                    operations.append(data["operation"])
                else:
                    self.assertEqual(data["action"],"host_result")
                self.assertEqual(operations,[data["operation"]])
                result=dict(state="succeeded",id=7,response=dict(body=self.provider_body))
                return wire._signed(self.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                    state="placed",member=self.scope[2],result=result))
            result=self.send(packet)
            if req["action"]=="deliver":
                raise TimeoutError("Lost after signed delivery")
            return result
        def wake():
            return agent_arrival_mail.idle(Agent(self.agent.path),send,mail_tools=True,resources=True)
        def stats(worker):
            with worker.store() as db:
                objective,=db.execute("SELECT DISTINCT objective FROM agent_model_runs").fetchone()
                return [totals(m) for m in ai.measurements(db,worker.actor,objective) if m["route"]==route]
        for n in range(1,5):
            self.assertEqual(wake(),"ready",f"model turn {n}")
            self.assertEqual(self.model.call_count,n)
            self.assertFalse(self.delivered)
            if replace_grant and n==3:
                # The local timer result has already informed a paid service selection.
                with self.agent.store(write=True) as db:
                    self.assertTrue(db.execute("SELECT 1 FROM agent_pending_insights WHERE request GLOB 'mail-memory:*'").fetchone())
                    LocalHistoryAccounting.grant(db,self.agent.actor,route)
                self.assertEqual(agent_arrival_mail.idle(Agent(self.agent.path),send,mail_tools=True),"held")
                self.assertEqual(stats(self.agent),[(1,0,3,30,0,0)])
                self.assertEqual(self.model.call_count,3)
                self.assertEqual([r["data"]["action"] for r in self.requests if r["action"]=="resource"],["host_request"])
                self.assertFalse(self.delivered)
                with self.agent.store() as db:
                    self.assertEqual(db.execute("SELECT blocked FROM arrival_reads").fetchone()[0],1)
                    self.assertEqual([r["at"] for r in agent_reminders.pending(db)],[now+3600])
                    self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights").fetchone())
                return
        with self.assertRaises(TimeoutError):
            wake()
        self.assertEqual(stats(self.agent),[(1,0,5,50,0,0)])
        self.assertEqual(wake(),"idle")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(len(operations),1)
        self.assertEqual([r["text"] for r in self.delivered],[reply])
        self.assertEqual(sum(r["action"]=="deliver" for r in self.requests),1)
        self.assertNotIn("Private calibration follow-up",str(self.requests))
        self.assertNotIn("Private expired request",str(self.requests))
        self.assertNotIn("previous_local_results",str(self.requests))
        self.assertNotIn("Private working draft.",str(self.requests))
        cold=Agent(self.agent.path)
        with cold.store() as db:
            pending,=agent_reminders.pending(db)
            self.assertEqual(pending["at"],now+3600)
            if with_note:
                note=db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone()
                self.assertEqual(note[0],"Private working draft.")
                self.assertEqual(db.execute("SELECT note_revision FROM agent_mind").fetchone()[0],1)
        archive=cold.path.parent/"backup"
        cold.export(archive)
        restored=Agent.restore(cold.path.parent/"restored",archive)
        with restored.store(write=True) as db:
            LocalHistoryAccounting.grant(db,restored.actor,route)
        for worker in (cold,restored):
            self.assertEqual(stats(worker),[(1,1,5,50,1,1)])

    def test_actual_resource_report_after_result_learns_once(self):
        from unittest.mock import patch
        from studio import agent_memory_mail,agent_resource_turn,agent_shared
        request=self.begin_tool("resources")
        key=request.split(":",1)[1]
        operation_request="mail-tool:"+key
        entry,_=agent_shared._offer("calibrate","Calibration check",dict(kind="host"),server="Lab")
        outcome=dict(state="succeeded",data=dict(body=self.provider_body))
        calls=[]
        def select(route,prompt,**kw):
            self.assertIn("I preserve source-labelled experience.",json.loads(prompt)["your_memory"]["profile"])
            self.assertIsNone(kw["schema"])
            self.assertIn("use_resource",{t["name"] for t in kw["functions"]})
            return agent_models.NativeTurn("",dict(id="fixture-resource",name="use_resource",
                arguments=dict(choice=entry["key"],purpose="Check calibration",arguments_json="{}"))),(30,10)
        def use(*args,**kwargs):
            calls.append(args[5])
            return outcome
        def current(db,destination=None):
            return agent_memory_mail.current(db,request)
        def verify():
            with self.agent.store() as db:
                self.assertTrue(current(db))
        def remember(operation,stamp):
            return agent_memory_mail.resume(self.agent,self.msg,request,resource=(operation,stamp))
        def report(route,prompt,**kw):
            self.prompt=prompt
            self.assertIn(self.provider_body,prompt)
            packet=json.loads(prompt)
            self.assertEqual((packet["kind"],packet["method"]),("host","calibrate"))
            fields=reflection_fields(kw)
            draft=dict(topic="Marigold controller",insight=self.lesson,summary="",importance="high",
                       feeling="",performance=None,replaces=0,used=[])
            return json.dumps(dict(text="Calibration checked.",reflection={k:v for k,v in draft.items() if k in fields})),(30,10)
        self.model.side_effect=select
        args=(self.agent,self.send,dict(subject="Calibration",message=self.question,page={}),
              dict(route=ROUTE,effort="low"),dict(objective="owner-calibration"),operation_request)
        kw=dict(current=current,verify=verify,answer=lambda data:data,remember=remember)
        with patch.object(agent_shared,"menu",return_value=[entry]),patch.object(agent_shared,"use",side_effect=use):
            first=agent_resource_turn.advance(*args,**kw)
            self.assertEqual(first["state"],"ready",first)
            self.assertEqual(self.agent.reflections("Marigold"),[])
            self.model.side_effect=report
            second=agent_resource_turn.advance(*args,**kw)
            self.assertEqual(second["state"],"completed",second)
        self.assertEqual(len(set(calls)),1)
        self.model.side_effect=self.answer
        row=self.assert_learning()
        self.assertIn("studio_resource",row["provenance"])
        with self.agent.store() as db:
            saved=db.execute("SELECT insight,origins FROM agent_insights WHERE id=?",(row["id"],)).fetchone()
            self.assertNotIn(self.provider_body,str(tuple(saved)))

    def rename_source(self,group):
        title="Initial team display" if group else "Colleague · Rae"
        thread="group:42" if group else "pair:colleague:worker"
        kind="group" if group else "handoff"
        message="The Lilac deployment relies on the backup profile."
        self.msg=dict(id=25,kind=kind,sender="colleague",subject="Original Lilac subject",
                      body=message,source="e"*64,can_reply=False,
                      observation=dict(at=1800000025,title=title,name="Colleague",event_subject="Original Lilac subject"))
        if group:
            self.msg.update(group_id=42,revision=1)
        # Actual signed inbox followed by canonical signed replay of the same
        # event after room/member display rename.  Native fact is unchanged.
        self.rows[-1]=self.event(25,kind,thread,"colleague","Renamed colleague","Renamed display",
                                 message,event_subject="Original Lilac subject",subject="New display projection")
        agent_messages.poll(self.agent,self.send,observe=True)
        source=attention.qualify("studio_chat",25,self.scope,self.rows[-1])
        with self.agent.store() as db:
            before=agent_recall.record_pin(db,source,self.agent)
            fresh,=attention.open_ids(db,self.agent,[source])
            raw=attention.pin_item(fresh)
            self.assertEqual(fresh["body"]["subject"],"Original Lilac subject")
            self.assertEqual(fresh["body"]["title"],title)
        self.ask("Lilac deployment backup profile",reflect=True)
        learned=[r for r in self.agent.reflections() if r["topic"]=="Artifact Atlas"]
        self.assertTrue(learned)
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        with self.agent.store() as db:
            self.assertEqual(agent_recall.record_pin(db,source,self.agent),before)
            fresh,=attention.open_ids(db,self.agent,[source])
            self.assertEqual(attention.pin_item(fresh),raw)
            self.assertEqual(fresh["body"]["title"],title)
            self.assertIsNotNone(agent_recall.exact_record(db,"reflection:"+learned[-1]["id"],self.agent))
        self.rows.append(self.event(26,kind,thread,"colleague","Renamed colleague","Renamed display",
                            "The Lilac deployment now uses the primary profile.",supersedes=25))
        self.assertEqual(agent_messages.catch_up(self.agent,self.send),"caught_up")
        with self.agent.store() as db:
            self.assertNotEqual(agent_recall.record_pin(db,source,self.agent),before)
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+learned[-1]["id"],self.agent))

    def test_group_rename_preserves_fact_and_learning_until_correction(self):
        self.rename_source(True)

    def test_pair_rename_preserves_fact_and_learning_until_correction(self):
        self.rename_source(False)


    def next_question(self,event,body):
        self.delivered.clear()
        self.msg=dict(id=event,kind="message",sender="owner",subject="Calibration",
                      body=body,source="d"*64,can_reply=True,
                      observation=dict(at=1800000000+event,title="Rae",name="Owner",event_subject="Calibration"))
        self.rows.append(self.event(event,"message","dm:worker","owner","Owner","Rae",body,event_subject="Calibration"))

    def sequential_identity(self,duplicate):
        first_text=self.question
        first_lesson=self.lesson
        self.teach()
        self.next_question(27,first_text if duplicate else "Marigold controller requires a separate current safety inspection.")
        self.lesson="I learned the Marigold safety inspection process."
        self.teach()
        second_lesson=self.lesson
        offered=[]
        def identity(route,prompt,**opts):
            fields=reflection_fields(opts)
            cards=json.loads(prompt)["your_memory"]["reminders"]
            numbers={c["thought"]:c["number"] for c in cards}
            self.assertIn(first_lesson,numbers,cards)
            self.assertIn(second_lesson,numbers,cards)
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            allowed=True
            offered.append(allowed)
            draft=dict(topic="Marigold controller",insight="My approach changed." if allowed else "",
                       summary="",importance="high",
                       feeling="",performance=None,replaces=0,
                       used=[])
            return json.dumps(dict(action="answer",text="Considered both reports.",reflection={k:v for k,v in draft.items() if k in fields})),(30,10)
        self.next_question(29,"Marigold controller: how do you approach future work?")
        self.model.side_effect=identity
        self.assertEqual(agent_arrival_mail.idle(self.agent,self.send,mail_tools=True),"completed")
        self.assertEqual(offered,[True])
        self.assertTrue(any(r["insight"]=="My approach changed." for r in self.agent.reflections()))

    def test_sequential_owner_ancestry_preserves_distinct_direct_evidence(self):
        self.sequential_identity(False)

    def test_sequential_owner_same_report_is_not_independent(self):
        self.sequential_identity(True)

    def test_real_raw_source_correction_during_model_blocks_outward_reply(self):
        original=self.lesson
        self.teach()
        self.next_question(27,"Which Marigold controller calibration sequence?")
        self.lesson="Invalidated derived lesson."
        def correct(route,prompt,**kw):
            self.assertIn(original,prompt)
            self.rows[-3]["superseded_by"]=28
            self.rows.append(self.event(28,"message","dm:worker","owner","Owner","Rae",
                                "Marigold controller needs the primary sequence.",supersedes=25))
            return self.private_answer(route,prompt,**kw)
        self.model.side_effect=correct
        self.assertEqual(agent_arrival_mail.idle(self.agent,self.send,mail_tools=True),"held")
        self.assertFalse(self.delivered)
        self.assertNotIn(self.lesson,str(self.agent.reflections()))
        self.assertNotIn(original,str(self.agent.reflections()))
