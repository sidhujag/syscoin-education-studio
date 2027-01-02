"""Signed checks derived from tests/test_agent_group_freshness.py on 799d617e."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_arrival,agent_chat,agent_inference,agent_local,agent_messages,agent_models,agent_reminders,agent_studio_turn
from studio.agent import Agent
from tests.test_agent_worker_mail import IndependentMail
from tests.native_work_fixture import NativeMemoryFixture

ORIGIN="https://studio.example"
ROUTE="llama:test"
EARLIER="Release check NEPTUNE-2901 was waiting for the final checksum."
NEW="NEPTUNE-2901 checksum is now verified; release notes can proceed."
OTHER="NEPTUNE-2901 cafeteria lunch moved to noon."
PRIVATE="Private draft IVORY-4111 must stay local."
REASON="Revisit the release group's final checksum before deciding whether to help."
UPDATE="Is the final NEPTUNE-2901 checksum still outstanding?"

class RoomFixture:
    def setup_room(self,noise=32):
        from tests import test_peer_placement as placement_fixture
        self.enterContext(patch.object(placement_fixture.Placement.exchange,"studio_origin",ORIGIN,create=True))
        f=IndependentMail()
        self.addCleanup(f.doCleanups)
        f.setUp()
        send=f.place(origin=ORIGIN)
        third=f.p.submit("Sage Moore")
        f.p.call(f.p.decision("audit-third"))
        agent_arrival.call(third,"status",{},send)
        agent_arrival.call(f.a,"status",{},send)
        founder=agent_chat.Client(f.p.agent,send)
        recipient=agent_chat.Client(f.a,send)
        group=founder.create("Release audit",operation="audit-group")["group_id"]
        contact,=[c for c in founder.contacts()["items"] if c["id"]==recipient.member]
        invitation=founder.invite(founder.get(group),contact,operation="audit-invite")["invitation"]
        current,=[c for c in recipient.invitations()["items"] if c["id"]==invitation]
        recipient.accept(current,operation="audit-join")
        if third:
            colleague=agent_chat.Client(third,send)
            contact,=[c for c in founder.contacts()["items"] if c["id"]==colleague.member]
            invitation=founder.invite(founder.get(group),contact,operation="audit-invite-third")["invitation"]
            current,=[c for c in colleague.invitations()["items"] if c["id"]==invitation]
            colleague.accept(current,operation="audit-join-third")
        adjacent=refs=None
        if noise:
            adjacent=founder.create("Lunch rota",operation="audit-neighbour")["group_id"]
            contact,=[c for c in founder.contacts()["items"] if c["id"]==recipient.member]
            invitation=founder.invite(founder.get(adjacent),contact,operation="audit-invite-neighbour")["invitation"]
            current,=[c for c in recipient.invitations()["items"] if c["id"]==invitation]
            recipient.accept(current,operation="audit-join-neighbour")
            refs=founder.get(adjacent)
        expected_channel=recipient.get(group)
        audience={founder.member,recipient.member}
        if third:
            audience.add(colleague.member)
        self.assertEqual({m["id"] for m in expected_channel["members"]},audience)
        with f.a.store(write=True) as db:
            agent_inference.grant(db,f.a.actor,route=ROUTE,private=True,calls=20,payer="own")
        f.a.prefer(ROUTE)
        private=f.a.remember(PRIVATE)
        f.a.memory(enabled=True,core=[private])
        f.a.continuation(dict(route=ROUTE,effort="low",steps=11,budget_micros=0,
                              studio_actions=["channels","changes"]))
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=send))
        return f,send,founder,recipient,third,colleague,group,adjacent,refs,expected_channel,audience


class Busy(RoomFixture,TestCase):
    def run_case(self,body,*,linked=True,noise=0,legacy_read=False,when="before"):
        NEW=body
        after_poll=True
        f,send,founder,recipient,third,colleague,group,adjacent,refs,expected_channel,audience=self.setup_room(noise)
        now=f.p.now+1
        due=now+600
        f.p.now=now
        first=founder.post(founder.get(group),EARLIER,operation="audit-earlier")["event_id"]
        event=None
        def resolve():
            nonlocal event
            self.assertIsNone(event)
            event=founder.post(founder.get(group),NEW,operation="audit-new",reply_to=first if linked else None)["event_id"]
        refresh=agent_studio_turn.refresh_observations
        def boundary(*args,**kwargs):
            if when=="during":resolve()
            result=refresh(*args,**kwargs)
            if when=="after":resolve()
            with f.a.store() as db:
                print("INSPECTION",when,"unrelated",noise,"catchup",result,"present in local store",any(NEW in r[0] for r in db.execute("SELECT payload FROM arrival_observations")),flush=True)
            return result
        self.enterContext(patch.object(agent_studio_turn,"refresh_observations",side_effect=boundary))
        calls=[]
        actions=[]
        final=[]
        initial_read=None
        def choose(route,prompt,**kw):
            nonlocal initial_read
            packet=json.loads(prompt)
            calls.append(packet)
            methods=packet.get("methods",{})
            names={v["name"] for v in methods.values()}
            tools={v["name"] for v in kw.get("functions",())}
            n=len(calls)
            if n==1:
                self.assertIn(EARLIER,prompt)
                self.assertIn(PRIVATE,prompt)
                self.assertIn("schedule_reminder",tools)
                timer=dict(id="later-audit",name="schedule_reminder",arguments=dict(at=due,
                    after_seconds=None,reason=REASON))
                return agent_models.NativeTurn("I'll revisit the release audit later.",timer),(30,8)
            if n==2:
                self.assertIn(REASON,prompt)
                return agent_models.NativeTurn("Current evidence review is done; timer retained."),(30,8)
            if n==3:
                self.assertIn("Unrelated computation",prompt)
                return agent_models.NativeTurn("Unrelated computation complete."),(30,8)
            self.assertIn(REASON,prompt)
            self.assertIn("studio_message",tools)
            # The model explicitly discovers current groups before choosing a destination.
            def message(action,**values):
                actions.append(action)
                return agent_models.NativeTurn("",dict(id=f"communication-{n}",name="studio_message",
                    arguments=dict(operation=dict(action=action,**values)))),(30,8)
            if n==6:
                print("LINKED",linked,"text",NEW,"sections",[k for k,v in packet.items() if NEW in str(v) or EARLIER in str(v)],flush=True)
            print("DECISION",n,"after_poll",after_poll,"old_seen",EARLIER in prompt,"resolution_seen",NEW in prompt,
                  "inside_tool_result",NEW in str(packet.get("previous_local_results",{})),flush=True)
            if n==4:
                self.assertIn(REASON,prompt)
                if noise<=60:
                    self.assertIn(EARLIER,prompt)
                self.assertIn(PRIVATE,prompt)
                schema=next(t["parameters"] for t in kw["functions"] if t["name"]=="studio_message")
                variants={v["properties"]["action"]["enum"][0] for v in schema["properties"]["operation"]["anyOf"]}
                if "groups" in variants and not legacy_read:
                    initial_read="groups"
                    return message("groups",before=0)
                initial_read="channels"
                key,=[k for k,v in methods.items() if v["name"]=="channels"]
                actions.append("channels")
                return json.dumps(dict(action=key,text="",next="keep")),(30,8)
            if n==5:
                if initial_read=="groups":
                    view=packet["previous_local_results"]["studio_message"]
                    self.assertTrue(view["ok"])
                    self.assertEqual(view["result"]["state"],"read")
                    page=view["result"]["result"]
                else:
                    page=next(r["result"] for r in packet["studio_observations"] if r["kind"]=="channels")
                chosen,=[item for item in page["items"] if item["title"]=="Release audit"]
                self.assertEqual(chosen["group_id"],group)
                if legacy_read:
                    key,=[k for k,v in methods.items() if v["name"]=="inspect_channel" and v["group_id"]==group]
                    actions.append("inspect_channel")
                    return json.dumps(dict(action=key,text="",next="keep")),(30,8)
                return message("group",group_id=chosen["group_id"])
            if n==6:
                if legacy_read:
                    current=next(r["result"] for r in packet["studio_observations"] if r["kind"]=="channel")
                else:
                    view=packet["previous_local_results"]["studio_message"]
                    self.assertTrue(view["ok"])
                    self.assertEqual(view["result"]["state"],"read")
                    current=view["result"]["result"]
                for field in ("group_id","revision","audience"):
                    self.assertEqual(current[field],expected_channel[field])
                self.assertEqual({m["id"] for m in current["members"]},audience)
                print("PROMPT",len(prompt),"side messages",prompt.count("Cafeteria lunch line"),"prior",EARLIER in prompt,"resolved",NEW in prompt,flush=True)
                if not noise:self.assertIn(EARLIER,prompt)
                if NEW not in prompt:
                    return message("post",group_id=current["group_id"],revision=current["revision"],
                                   audience=current["audience"],body=UPDATE)
                final.append("declined")
                return agent_models.NativeTurn("Checksum resolved. No group message needed."),(30,8)
            self.assertEqual(n,7)
            view=packet["previous_local_results"]["studio_message"]
            self.assertTrue(view["ok"])
            self.assertEqual(view["result"]["state"],"sent")
            self.assertTrue(view["result"]["result"].get("event_id") or view["result"]["result"].get("event"))
            final.append("sent")
            return agent_models.NativeTurn("Asked about the checksum."),(30,8)
        def wake():
            return f.fleet.tick(["agent"],peers={"agent":send},mail=True,mail_tools=True,
                               decide=True)["agent"]
        with patch.object(agent_local,"now",return_value=now) as clock,patch.object(agent_models,"complete",
                new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(wake(),"idle")
            self.assertEqual(model.call_count,0)
            initial=f.a.goal("Review the earlier release evidence.")
            self.assertEqual(wake(),"completed")
            self.assertEqual(model.call_count,2)
            with f.a.store() as db:
                timer,=agent_reminders.pending(db)
                self.assertEqual((timer["at"],timer["reason"]),(due,REASON))
                self.assertNotEqual(timer["id"],initial)
            other=f.a.goal("Unrelated computation")
            self.assertEqual(wake(),"completed")
            self.assertEqual(model.call_count,3)
            f.p.now=now+10
            clock.return_value=now+10
            if after_poll:
                self.assertEqual(wake(),"idle")
            if when=="before":resolve()
            for k in range(noise):
                f.p.now=now+15+(k*min(15,570//max(1,noise)))
                clock.return_value=f.p.now
                founder.post(refs,f"Cafeteria lunch line {k} is delayed.",operation=f"side-{k}")
            f.p.now=now+599
            clock.return_value=f.p.now
            if when=="last":resolve()
            if not after_poll or noise>60:
                self.assertEqual(wake(),"idle")
                if noise>60:
                    # This witness is specifically about captured local history.
                    # Multiple ordinary idle polls can catch up a bounded replay.
                    for _ in range(3): self.assertEqual(wake(),"idle")
            self.assertEqual(model.call_count,3)
            with f.a.store() as db:
                self.assertEqual(agent_reminders.pending(db),[timer])
                self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(other,)).fetchone()[0],"completed")
            cold=Agent(f.a.path)
            self.assertEqual(cold.run(goal=timer["id"])["retry_at"],due)
            self.assertEqual(model.call_count,3)
            f.p.now=due
            clock.return_value=due
            self.assertEqual(wake(),"completed")
            relevant="post" in actions
            self.assertEqual(model.call_count,7 if relevant else 6)
            self.assertEqual([wake(),wake(),wake()],["idle"]*3)
            self.assertEqual(model.call_count,7 if relevant else 6)
            with cold.store() as db:
                self.assertFalse(agent_reminders.pending(db))
                row=db.execute("SELECT state,result,arguments FROM goals WHERE id=?",(timer["id"],)).fetchone()
                self.assertEqual(row["state"],"completed")
                self.assertEqual(json.loads(row["arguments"]),REASON)
                self.assertIn("Asked about the checksum" if relevant else "No group message needed",row["result"])
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE state='completed'").fetchone()[0],7 if relevant else 6)
            self.assertIn(initial_read,("groups","channels"))
            self.assertEqual(actions,[initial_read,"inspect_channel" if legacy_read else "group"]+(["post"] if relevant else []))
            self.assertEqual(len(final),1)
            received=f.history("group:"+str(group))
            posted=[r for r in received if r.get("body")==UPDATE or r.get("text")==UPDATE]
            self.assertEqual(len(posted),1 if relevant else 0)
            self.assertEqual([i["body"] for i in received], [EARLIER,NEW]+([UPDATE] if relevant else []))
            with cold.store() as db:
                if when!="after":
                    self.assertTrue(any(NEW in row[0] for row in db.execute("SELECT payload FROM arrival_observations")))
            if third and relevant:
                page=agent_messages.events(third,send,after=event)["events"]
                exact,=[item for item in page if item["id"]==posted[0]["id"]]
                self.assertIn(UPDATE,str(exact))
                self.assertNotIn(PRIVATE,str(exact))
            self.assertEqual(model.call_count,7 if relevant else 6)
        signed=[r for r in f.p.sent if r["action"] in ("chat","deliver","post")]
        self.assertFalse(any(PRIVATE in str(r) for r in signed))
        outbound=[r["data"] for r in signed if r["action"]=="chat" and r["data"].get("action")=="post"
                  and r["data"].get("body")==UPDATE]
        self.assertEqual(len(outbound),1 if relevant else 0)
        if relevant:
            for field in ("group_id","revision","audience"):
                self.assertEqual(outbound[0][field],expected_channel[field])
            self.assertNotIn("mentions",outbound[0])
        print("RESULT after_poll",after_poll,"event",event,"calls",len(calls),
              "native_post",relevant,"members",len(audience),"actions",actions,"final",final,flush=True)

        self.assertEqual(relevant,when=="after","Exact explicit source resolution availability")
    def test_01_32_chat(self):self.run_case("All sorted, thanks!",noise=32)
    def test_02_32_specific(self):self.run_case("NEPTUNE-2901 checksum is now verified; release notes can proceed.",noise=32)
    def test_03_96_chat(self):self.run_case("All sorted, thanks!",noise=96)
    def test_04_96_legacy(self):self.run_case("NEPTUNE-2901 checksum is now verified; release notes can proceed.",noise=96,legacy_read=True)
    def test_05_low_traffic(self):self.run_case("All sorted, thanks!",noise=4)
    def test_06_during_read(self):self.run_case("All sorted, thanks!",when="during")
    def test_07_after_read(self):self.run_case("All sorted, thanks!",when="after")


class SelectedSourceControls(RoomFixture,TestCase):
    def test_membership_leave_rejoin_exact_source(self):
        from studio import agent_observation_turn as attention,org_store
        f,send,founder,recipient,third,colleague,group,adjacent,refs,old,audience=self.setup_room()
        f.p.now+=1
        first=founder.post(founder.get(group),EARLIER,operation="first-visible")["event_id"]
        agent_messages.catch_up(f.a,send)
        recipient.leave(recipient.get(group),operation="leave-audit")
        f.p.now+=1
        hidden="PRIVATE ROOM DURING ABSENCE 39302"
        absent=founder.post(founder.get(group),hidden,operation="while-away")["event_id"]
        with self.assertRaises(org_store.Conflict):
            recipient.get(group)
        agent_messages.catch_up(f.a,send)
        contact,=[c for c in founder.contacts()["items"] if c["id"]==recipient.member]
        invitation=founder.invite(founder.get(group),contact,operation="invite-again")["invitation"]
        current,=[c for c in recipient.invitations()["items"] if c["id"]==invitation]
        recipient.accept(current,operation="join-again")
        current=recipient.get(group)
        self.assertNotEqual(old["audience"],current["audience"])
        with self.assertRaisesRegex(ValueError,"audience changed"):
            agent_studio_turn.recheck(f.a,[dict(kind="channel",plan=dict(studio="channel",group_id=group),value=old)],current=lambda db:True)
        f.p.now+=1
        last=founder.post(founder.get(group),NEW,operation="after-rejoin")["event_id"]
        for n in range(32):
            founder.post(refs,f"Unrelated room record {n}",operation=f"away-side-{n}")
        for _ in range(4): agent_messages.catch_up(f.a,send)
        with f.a.store() as db:
            rows=attention.thread_observations(db,f.a,["studio_chat"],"studio_chat",f"group:{group}",limit=12)
            ids=[item["source_id"] for item in rows]
            self.assertIn(last,ids)
            self.assertIn(first,ids) # already-authorized local experience persists
            self.assertNotIn(absent,ids)
            self.assertNotIn(hidden,str(rows))
            self.assertTrue(all(item["body"]["thread"]==f"group:{group}" for item in rows))
        print("MEMBERSHIP_SOURCE",first,absent,last,ids,flush=True)

    def test_large_current_work_keeps_explicit_source_if_it_fits(self):
        f,send,founder,recipient,third,colleague,group,adjacent,refs,old,audience=self.setup_room()
        f.p.now+=1
        first=founder.post(founder.get(group),EARLIER,operation="pressure-first")["event_id"]
        last=founder.post(founder.get(group),NEW,operation="pressure-last",reply_to=first)["event_id"]
        for n in range(32):
            founder.post(refs,"Cafeteria lunch line "+str(n)+" "+("ordinary planning detail "*20),operation=f"pressure-side-{n}")
        for _ in range(4): agent_messages.catch_up(f.a,send)
        # Real current task input; no fake prompt budget or opaque injected metadata.
        brief=(f"Inspect current release group {group}. " + "Review current implementation detail. "*1510)[:58000]
        goal=f.a.goal("Inspect exact current release evidence",text=brief)
        calls=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            calls.append(packet)
            self.assertLessEqual(len(prompt.encode()),64000)
            if len(calls)==1:
                self.assertIn("studio_message",{v["name"] for v in kw["functions"]})
                return agent_models.NativeTurn("",dict(id="pressure-read",name="studio_message",
                    arguments=dict(operation=dict(action="group",group_id=group)))),(30,8)
            self.assertEqual(len(calls),2)
            result=packet["previous_local_results"]["studio_message"]["result"]
            self.assertEqual((result["state"],result["result"]["group_id"]),("read",group))
            current=packet.get("brief","")
            visible=current.get("text","") if isinstance(current,dict) else current
            print("SELECTED_SOURCE_BYTES",len(brief.encode()),len(visible.encode()),len(prompt.encode()),
                  "focus",NEW in prompt,"side",prompt.count("Cafeteria lunch line"),flush=True)
            self.assertEqual(visible,brief)
            self.assertIn(NEW,prompt)
            return agent_models.NativeTurn("Current release evidence reviewed."),(30,8)
        with patch.object(agent_local,"now",return_value=f.p.now),patch.object(agent_models,"complete",
            new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(f.a.run(goal=goal,steps=1)["state"],"ready")
            result=Agent(f.a.path).run(goal=goal,steps=1)
            self.assertEqual(result["state"],"completed",result)
            self.assertEqual(model.call_count,2)

    def test_retained_other_room_latest_survives_selected_source(self):
        from studio import agent_context,agent_observation_turn as attention
        f,send,founder,recipient,third,colleague,group,adjacent,refs,old,audience=self.setup_room()
        focus=[]
        for n in range(8):
            f.p.now+=1
            focus.append(founder.post(founder.get(group),f"Selected room history {n}",operation=f"retained-selected-{n}")["event_id"])
        f.p.now+=1
        unrelated=founder.post(refs,"Newer unrelated retained observation",operation="retained-unrelated")["event_id"]
        for _ in range(3): agent_messages.catch_up(f.a,send)
        with f.a.store() as db:
            rows=attention.observations(db,f.a,["studio_chat"],limit=32)
            ids=[item["id"] for item in rows if item["source_id"] in (*focus,unrelated) and item["pending"]]
        self.assertEqual(len(ids),9)
        f.a.consume_observations(ids,retain=True)
        with f.a.store() as db:
            rows,omitted=agent_context.recent(db,f.a,["studio_chat"],limit=6,
                selected_thread=("studio_chat",f"group:{group}"))
            visible=[item["source_id"] for item in rows]
            self.assertEqual(visible[0],focus[-1])
            self.assertEqual(len(visible),len(set(visible)))
            self.assertTrue(all(not item["pending"] for item in rows if item["source_id"] in (*focus,unrelated)))
        print("RETAINED_FAIRNESS",focus[-1],unrelated,visible,flush=True)
        self.assertIn(unrelated,visible)
