"""Native ordinary communication through actual signed Studio and local receipt."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_chat, agent_communication, agent_inference, agent_models, agent_studio_turn
from studio.agent import Agent
from tests.peer_workspace import peer_workspace, PeerWorkspace, _ORIGIN

ROUTE="llama:ordinary-message"


class Communication(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",_ORIGIN,create=True))
        self.w=self.enterContext(peer_workspace())
        self.a=self.w.reopen(0)
        self.b=self.w.reopen(1)
        self.recipient=self.w.members[1]
        self.sent=[]
        def transport(packet):
            signed=agent_arrival._verify(packet["public_key"],b"request",packet)
            self.sent.append(signed)
            try:
                return self.w.transport(packet)
            except Exception as error:
                response=getattr(error,"response",None)
                if response is not None and 400<=response.status_code<500:
                    raise agent_arrival.ResponseRejected("Signed operation refused.") from None
                raise
        transport.studio_origin=_ORIGIN
        self.transport=transport
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=transport))
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=ROUTE,private=True,calls=20,payer="own")
        self.a.prefer(ROUTE)
        self.approve()
        self.model=self.enterContext(patch.object(agent_models,"complete"))

    def approve(self, actions=("channels","changes")):
        self.a.continuation(dict(route=ROUTE,effort="low",steps=8,budget_micros=0,studio_actions=list(actions)))

    def call(self,operation,*,during=None):
        def complete(route,prompt,**kw):
            self.assertEqual(route,ROUTE)
            functions={t["name"]:t for t in kw["functions"]}
            tool=functions["studio_message"]
            self.assertTrue(tool["strict"])
            strict=agent_models.strict_functions((tool,))[0]
            self.assertTrue(strict["strict"])
            for shape in strict["parameters"]["properties"]["operation"]["anyOf"]:
                self.assertFalse(shape["additionalProperties"])
                self.assertEqual(set(shape["required"]),set(shape["properties"]))
            actions={shape["properties"]["action"]["enum"][0] for shape in
                     strict["parameters"]["properties"]["operation"]["anyOf"]}
            packet=json.loads(prompt)
            methods=packet.get("methods",{})
            if any(v.get("name")=="search_contacts" for v in methods.values()):
                self.assertNotIn("contacts",actions)
            if any(v.get("name")=="channels" for v in methods.values()):
                self.assertNotIn("groups",actions)
            args={"operation":operation}
            self.assertEqual(agent_models.native_turn("",dict(id="communication",name="studio_message",
                arguments=args),(tool,)).call["arguments"],args)
            if during:
                during()
            return agent_models.NativeTurn("",dict(id="communication",name="studio_message",arguments=args)),(30,8)
        return complete

    def run_tool(self,operation,*,during=None):
        goal=self.a.goal("Consider whether a message would be useful.",text="Use your own judgment.")
        self.model.side_effect=self.call(operation,during=during)
        result=Agent(self.a.path).run(goal=goal,steps=1)
        return goal,result

    def posts(self):
        return [x for x in self.sent if x["action"]=="post" or
                x["action"]=="chat" and x["data"]["action"]=="post"]

    def settle_next(self,goal,expected):
        def complete(route,prompt,**kw):
            kw["before_post"]()
            packet=json.loads(prompt)
            actual=packet["previous_local_results"]["studio_message"]
            self.assertEqual(actual["result"]["state"],expected)
            return agent_models.NativeTurn("I considered the actual outcome."),(30,8)
        self.model.side_effect=complete
        result=Agent(self.a.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"completed",result)

    def test_tool_only_direct_message_and_exact_continuation(self):
        goal,result=self.run_tool(dict(action="direct",member=self.recipient,body="A specific useful update."))
        self.assertEqual(result["state"],"ready",result)
        self.settle_next(goal,"sent")
        self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.posts()[0]["data"]["body"],"A specific useful update.")
        from studio import agent_messages
        inbox=agent_messages.poll(self.b,self.transport)["result"]
        self.assertTrue(any(m.get("body")=="A specific useful update." for m in inbox["messages"]))
        self.assertEqual(len(self.posts()),1)

    def test_multiple_optional_effects_share_one_actual_model_receipt(self):
        goal=self.a.goal("Preserve a private file and send a separate useful update.",text="Two independent useful actions.")
        def complete(route,prompt,**kw):
            names={t["name"] for t in kw["functions"]}
            self.assertTrue({"local_file","studio_message"}<=names)
            file=dict(action="create",id="",name="private-note.txt",sha256="",offset=0,text="Private file stays local.")
            if "source" in next(t for t in kw["functions"] if t["name"]=="local_file")["parameters"]["properties"]:
                file["source"]=None
            return agent_models.NativeTurn("",(dict(id="file-one",name="local_file",arguments=file),
                dict(id="send-one",name="studio_message",arguments={"operation":
                    dict(action="direct",member=self.recipient,body="Separate public conclusion.")}))),(30,8)
        self.model.side_effect=complete
        result=self.a.run(goal=goal,steps=1)
        self.assertEqual(result["state"],"ready",result)
        self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.posts()[0]["data"]["body"],"Separate public conclusion.")
        with self.a.store() as db:
            request=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()[0]
            effects=agent_inference.receipt(db,self.a.actor,request)["local_results"]
            self.assertTrue(effects["local_file"]["ok"])
            self.assertEqual(effects["studio_message"]["result"]["state"],"sent")
        self.settle_next(goal,"sent")
        self.assertEqual(len(self.posts()),1)

    def incoming_browse(self,group=False):
        from studio import agent_arrival_mail
        a=agent_chat.Client(self.a,self.transport)
        b=agent_chat.Client(self.b,self.transport)
        if group:
            room=b.create("Addressed native conversation",operation="addressed-room")
            channel=b.get(room["group_id"])
            contact=b.contacts(ids=[self.w.members[0]])["items"][0]
            b.invite(channel,contact,operation="addressed-invite")
            a.accept(a.invitations()["items"][0],operation="addressed-accept")
            b.post(b.get(room["group_id"]),"Please share your current conclusion.",mentions=[self.w.members[0]],
                operation="addressed-group")
        else:
            b._exchange("post",dict(to=self.w.members[0],body="Please share your current conclusion.",
                operation="addressed-direct",subject="",needs_reply=True))
        self.sent.clear()
        def browse(route,prompt,**kw):
            self.assertIn("studio_message",[t["name"] for t in kw["functions"]])
            return agent_models.NativeTurn("",dict(id="browse-incoming",name="studio_message",arguments={"operation":
                dict(action="contacts",query="Oren")})),(30,8)
        self.model.side_effect=browse
        first=agent_arrival_mail.run_one(self.a,self.transport,automatic=True,route=ROUTE,mail_tools=True)
        self.assertEqual(first["state"],"ready",first)
        self.assertFalse([x for x in self.sent if x["action"] in ("post","deliver")])
        def answer(route,prompt,**kw):
            kw["before_post"]()
            self.assertEqual(json.loads(prompt)["previous_local_results"]["studio_message"]["result"]["state"],"read")
            return agent_models.NativeTurn("My actual reply after checking."),(30,8)
        self.model.side_effect=answer
        final=agent_arrival_mail.run_one(Agent(self.a.path),self.transport,automatic=True,route=ROUTE,mail_tools=True)
        self.assertEqual(final["state"],"delivered",final)
        outgoing=[x for x in self.sent if x["action"] in ("post","deliver")]
        self.assertEqual(len(outgoing),1)
        self.assertEqual(outgoing[0]["action"],"deliver")
        self.assertEqual(outgoing[0]["data"]["body"],"My actual reply after checking.")

    def test_direct_browse_before_actual_reply_is_not_acknowledgment(self):
        self.incoming_browse()

    def test_group_browse_before_actual_reply_is_not_acknowledgment(self):
        self.incoming_browse(group=True)

    def test_last_paid_decision_keeps_actual_send_without_another_call(self):
        from studio import agent_cloud
        route="openai:test-chat"
        agent_cloud.grant_model(self.a,"adapter",route,value="synthetic-communication-provider-key",
            private=True,input_rate=10,output_rate=5,calls=1,budget_micros=50000)
        self.a.prefer(route)
        self.a.continuation(dict(route=route,effort="low",steps=4,budget_micros=50000,
            studio_actions=["channels","changes"]))
        goal=self.a.goal("Send the useful current result.",text="A deliberate contact is appropriate.")
        def complete(actual,prompt,**kw):
            self.assertEqual(actual,route)
            self.assertIn("studio_message",[t["name"] for t in kw["functions"]])
            return agent_models.NativeTurn("",dict(id="last-send",name="studio_message",arguments={"operation":
                dict(action="direct",member=self.recipient,body="Last funded decision sent this.")})),(30,8)
        self.model.side_effect=complete
        Agent(self.a.path).run(goal=goal,steps=1)
        self.assertEqual(len(self.posts()),1)
        self.assertEqual(self.posts()[0]["data"]["body"],"Last funded decision sent this.")
        self.assertEqual(self.model.call_count,1)
        with self.a.store() as db:
            row=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(route,)).fetchone()
            self.assertEqual(agent_inference.receipt(db,self.a.actor,row[0])["local_results"]["studio_message"]["result"]["state"],"sent")

    def test_browse_is_not_a_message(self):
        room=agent_chat.Client(self.a,self.transport).create("Read without send",operation="read-room")
        goal,result=self.run_tool(dict(action="group",group_id=room["group_id"]))
        self.assertEqual(result["state"],"ready",result)
        self.settle_next(goal,"read")
        self.assertEqual(self.posts(),[])

    def test_group_exact_current_audience_and_stale_pin(self):
        a=agent_chat.Client(self.a,self.transport)
        b=agent_chat.Client(self.b,self.transport)
        room=a.create("Native communication",operation="create-room")
        view=a.get(room["group_id"])
        contact=a.contacts(ids=[self.recipient])["items"][0]
        a.invite(view,contact,operation="invite-member")
        invitation=b.invitations()["items"][0]
        b.accept(invitation,operation="accept-room")
        group=a.get(room["group_id"])
        selected={k:group[k] for k in ("group_id","revision","audience")}
        goal,result=self.run_tool(dict(action="post",body="Useful group update.",**selected))
        self.assertEqual(result["state"],"ready",result)
        self.settle_next(goal,"sent")
        self.assertEqual(len(self.posts()),1)
        b.leave(b.get(room["group_id"]),operation="leave-room")
        goal,result=self.run_tool(dict(action="post",body="Not for a changed audience.",**selected))
        self.assertEqual(result["state"],"ready",result)
        self.settle_next(goal,"held")
        self.assertEqual(len(self.posts()),2)  # second request refused, never another dispatch

    def cold_after_send(self,operation,expected):
        from studio import agent_local_effects
        with patch.object(agent_local_effects,"finish_file",side_effect=SystemExit("Cold interruption after dispatch")):
            with self.assertRaises(SystemExit):
                self.run_tool(operation)
        self.assertEqual(len(self.posts()),1)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(operation["body"],)).fetchone()[0],1)
        with self.a.store() as db:
            request=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()[0]
            pending=agent_communication.pending(db,self.a.actor,request)
            self.assertTrue(pending[2]["result"]["_dispatching"])
        sent_before=len(self.sent)
        recovered=agent_communication.fulfill(Agent(self.a.path),request,current=lambda db:True)
        self.assertEqual(recovered["state"],expected)
        self.assertEqual(len(self.posts()),1)
        new=self.sent[sent_before:]
        if expected=="sent":
            self.assertEqual([(x["action"],x["data"]["action"]) for x in new],[("chat","receipt")])
        else:
            self.assertEqual(new,[])

    def concurrent_recovery(self,kind,*,after=False):
        if kind=="post":
            client=agent_chat.Client(self.a,self.transport)
            room=client.create("Concurrent communication",operation="concurrent-room")
            channel=client.get(room["group_id"])
            other=agent_chat.Client(self.b,self.transport)
            contact=client.contacts(ids=[self.recipient])["items"][0]
            client.invite(channel,contact,operation="concurrent-invite")
            other.accept(other.invitations()["items"][0],operation="concurrent-accept")
            channel=client.get(room["group_id"])
            operation=dict(action="post",body="Concurrent exact message.",
                **{k:channel[k] for k in ("group_id","revision","audience")})
        else:
            operation=dict(action="direct",member=self.recipient,body="Concurrent exact message.")
        entered,resume=Event(),Event()
        exchange=agent_chat.Client._exchange
        def blocked(client,channel,request,**kwargs):
            post=(channel=="post" or channel=="chat" and request.get("action")=="post")
            if not post:
                return exchange(client,channel,request,**kwargs)
            result=exchange(client,channel,request,**kwargs) if after else None
            entered.set()
            if not resume.wait(10):
                raise AssertionError("Original signed send did not resume.")
            return result if after else exchange(client,channel,request,**kwargs)
        with patch.object(agent_chat.Client,"_exchange",blocked), ThreadPoolExecutor(max_workers=1) as executor:
            future=executor.submit(self.run_tool,operation)
            try:
                self.assertTrue(entered.wait(10),"Original effect never reached dispatch.")
                with self.a.store() as db:
                    request=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()[0]
                    self.assertEqual(agent_communication.pending(db,self.a.actor,request)[2]["result"]["state"],"unconfirmed")
                recovered=agent_communication.fulfill(Agent(self.a.path),request,current=lambda db:True)
                self.assertEqual(recovered["state"],"sent" if kind=="post" and after else "unconfirmed")
                self.assertEqual(len(self.posts()),1 if after else 0)
                if not after or kind=="direct":
                    with self.a.store() as db:
                        self.assertIsNotNone(agent_communication.pending(db,self.a.actor,request))
            finally:
                resume.set()
            goal,result=future.result(timeout=10)
        self.assertEqual(result["state"],"ready",result)
        self.assertEqual(len(self.posts()),1)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(operation["body"],)).fetchone()[0],1)
        with self.a.store() as db:
            result=agent_inference.receipt(db,self.a.actor,request)["local_results"]["studio_message"]["result"]
            self.assertEqual(result["state"],"sent")
        self.settle_next(goal,"sent")

    def test_direct_recovery_during_claim_does_not_retire_original(self):
        self.concurrent_recovery("direct")

    def test_direct_recovery_after_commit_does_not_retire_original(self):
        self.concurrent_recovery("direct",after=True)

    def test_group_recovery_during_claim_does_not_retire_original(self):
        self.concurrent_recovery("post")

    def test_group_recovery_after_commit_can_settle_exact_receipt(self):
        self.concurrent_recovery("post",after=True)

    def test_cold_direct_unconfirmed_never_posts_again(self):
        self.cold_after_send(dict(action="direct",member=self.recipient,body="Recover original direct."),"unconfirmed")

    def test_cold_group_recovers_only_original_receipt(self):
        room=agent_chat.Client(self.a,self.transport).create("Cold group",operation="cold-group")
        client=agent_chat.Client(self.a,self.transport)
        other=agent_chat.Client(self.b,self.transport)
        channel=client.get(room["group_id"])
        client.invite(channel,client.contacts(ids=[self.recipient])["items"][0],operation="cold-invite")
        other.accept(other.invitations()["items"][0],operation="cold-accept")
        channel=client.get(room["group_id"])
        view={k:channel[k] for k in ("group_id","revision","audience")}
        self.cold_after_send(dict(action="post",body="Recover original group.",**view),"sent")

    def test_blocked_contact_definitive_refusal_is_held(self):
        b=agent_chat.Client(self.b,self.transport)
        contact=b.contacts(ids=[self.w.members[0]])["items"][0]
        b.preference(contact,"blocked",operation="block-contact")
        goal,result=self.run_tool(dict(action="direct",member=self.recipient,body="Blocked message."))
        self.assertEqual(result["state"],"ready",result)
        self.settle_next(goal,"held")
        self.assertEqual(len(self.posts()),1)

    def test_pending_send_cannot_follow_pause_resume_epoch(self):
        original=agent_communication.fulfill
        observed=[]
        def delayed(agent,request,**kw):
            self.a.pause()
            self.a.resume()
            result=original(agent,request,**kw)
            observed.append(result)
            return result
        with patch.object(agent_communication,"fulfill",side_effect=delayed):
            self.run_tool(dict(action="direct",member=self.recipient,body="Old pending message."))
        self.assertEqual(observed,[dict(state="held")])
        self.assertEqual(self.posts(),[])

    def test_read_authority_rechecked_in_final_writer(self):
        compact=agent_studio_turn._compact
        selected=[]
        def interrupted(plan,result):
            result=compact(plan,result)
            if plan["studio"]=="channel":
                selected.append(result)
                self.a.pause()
                self.a.resume()
            return result
        room=agent_chat.Client(self.a,self.transport).create("Read final writer",operation="read-final-room")
        with patch.object(agent_studio_turn,"_compact",side_effect=interrupted):
            self.run_tool(dict(action="group",group_id=room["group_id"]))
        self.assertEqual(len(selected),1)
        self.assertTrue(selected[0]["members"])
        with self.a.store() as db:
            row=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()
            result=agent_inference.receipt(db,self.a.actor,row[0])["local_results"]["studio_message"]["result"]
            self.assertEqual(result,dict(state="held"))
        self.assertEqual(self.posts(),[])

    def test_group_read_unchanged_and_withdrawn_before_next_model(self):
        a=agent_chat.Client(self.a,self.transport)
        b=agent_chat.Client(self.b,self.transport)
        room=a.create("Current native audience",operation="fresh-group")
        view=a.get(room["group_id"])
        a.invite(view,a.contacts(ids=[self.recipient])["items"][0],operation="fresh-invite")
        b.accept(b.invitations()["items"][0],operation="fresh-accept")
        for changed in (False,True):
            group=a.get(room["group_id"])
            goal,result=self.run_tool(dict(action="group",group_id=room["group_id"]))
            self.assertEqual(result["state"],"ready",result)
            if changed:
                b.leave(b.get(room["group_id"]),operation="fresh-leave")
            admitted=[]
            def answer(route,prompt,**kw):
                kw["before_post"]()
                result=json.loads(prompt)["previous_local_results"]["studio_message"]["result"]
                admitted.append(result)
                return agent_models.NativeTurn("Considered current evidence."),(30,8)
            self.model.side_effect=answer
            final=Agent(self.a.path).run(goal=goal,steps=1)
            self.assertEqual(final["state"],"completed",final)
            self.assertEqual(len(admitted),1)
            if changed:
                self.assertEqual(admitted[0],dict(state="historical_source"))
                with self.a.store() as db:
                    old=db.execute("""SELECT r.proposed FROM agent_model_runs r
                      JOIN agent_model_steps m USING(actor,usage_ref)
                      WHERE m.goal=? ORDER BY r.started,r.rowid LIMIT 1""",(goal,)).fetchone()
                    private=json.loads(old[0])["own_effects"][0]["result"]
                    self.assertEqual(private["state"],"read")
                    self.assertEqual(private["result"]["audience"],group["audience"])
            else:
                self.assertEqual(admitted[0]["state"],"read")
                self.assertEqual(admitted[0]["result"]["audience"],group["audience"])
        self.assertEqual(self.posts(),[])

    def test_contact_query_changed_withholds_active_result_not_history(self):
        from studio import agent_arrival_mail
        b=agent_chat.Client(self.b,self.transport)
        b._exchange("post",dict(to=self.w.members[0],body="Please check the current directory.",
            operation="contact-fresh-question",subject="",needs_reply=True))
        self.sent.clear()
        self.model.side_effect=lambda route,prompt,**kw:(agent_models.NativeTurn("",dict(id="query-contact",
            name="studio_message",arguments={"operation":dict(action="contacts",query="Engineering")})),(30,8))
        first=agent_arrival_mail.run_one(self.a,self.transport,automatic=True,route=ROUTE,mail_tools=True)
        self.assertEqual(first["state"],"ready",first)
        with self.a.store() as db:
            row=db.execute("SELECT request_id FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()
            request=row[0]
            old=agent_inference.receipt(db,self.a.actor,request)["local_results"]["studio_message"]["result"]
        contact=next(item for item in old["result"]["items"] if item["id"]!=self.recipient)
        agent_chat.Client(self.a,self.transport).preference(contact,"muted",operation="contact-fresh-muted")
        admitted=[]
        def answer(route,prompt,**kw):
            kw["before_post"]()
            result=json.loads(prompt)["previous_local_results"]["studio_message"]["result"]
            admitted.append(result)
            return agent_models.NativeTurn("Directory result is no longer current."),(30,8)
        self.model.side_effect=answer
        final=agent_arrival_mail.run_one(Agent(self.a.path),self.transport,automatic=True,route=ROUTE,mail_tools=True)
        self.assertEqual(final["state"],"delivered",final)
        self.assertEqual(admitted,[dict(state="historical_source")])
        with self.a.store() as db:
            self.assertEqual(agent_inference.receipt(db,self.a.actor,request)["local_results"]["studio_message"]["result"],old)

    def test_narrow_effective_goal_does_not_offer_communication(self):
        goal=self.a.goal("Read a local result.",text="Independent local choice.",
            loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0,studio_actions=["channels"]))
        def complete(route,prompt,**kw):
            self.assertNotIn("studio_message",[t["name"] for t in kw["functions"]])
            return agent_models.NativeTurn("No publication."),(30,8)
        self.model.side_effect=complete
        result=Agent(self.a.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(self.posts(),[])
