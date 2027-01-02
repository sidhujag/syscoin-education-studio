"""Adapted from PR #2081 voluntary group timer, comparing both sides of one poll."""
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

class GroupReadFreshness(TestCase):
    def run_case(self,after_poll,*,three=True,legacy_read=False):
        from tests import test_peer_placement as placement_fixture
        self.enterContext(patch.object(placement_fixture.Placement.exchange,"studio_origin",ORIGIN,create=True))
        f=IndependentMail()
        self.addCleanup(f.doCleanups)
        f.setUp()
        send=f.place(origin=ORIGIN)
        third=None
        if three:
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
        now=f.p.now+1
        due=now+600
        f.p.now=now
        first=founder.post(founder.get(group),EARLIER,operation="audit-earlier")["event_id"]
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
            print("DECISION",n,"after_poll",after_poll,"old_seen",EARLIER in prompt,"resolution_seen",NEW in prompt,
                  "inside_tool_result",NEW in str(packet.get("previous_local_results",{})),flush=True)
            if n==4:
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
                self.assertIn(EARLIER,prompt)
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
            f.p.now=now+599
            clock.return_value=now+599
            if after_poll:
                self.assertEqual(wake(),"idle")
            event=founder.post(founder.get(group),NEW,operation="audit-new")["event_id"]
            if not after_poll:
                self.assertEqual(wake(),"idle")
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

        self.assertFalse(relevant,"A question about the resolved issue was posted because the model never saw the resolution.")
    def test_after_poll(self):self.run_case(True)
    def test_before_poll(self):self.run_case(False)
    def test_existing_work_inspection_after_poll(self):self.run_case(True,legacy_read=True)
    def test_existing_work_inspection_before_poll(self):self.run_case(False,legacy_read=True)
