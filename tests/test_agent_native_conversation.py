"""Natural provider responses across signed communication and private attention."""
from tests.local_result_fixture import local_status
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail, agent_models, agent_observation_turn as attention, agent_store
from studio.agent import Agent
from tests import provider_fixtures as http
from tests import test_agent_owner_unified as own
ROUTE=own.ROUTE

NATURAL="The literal words 'history', 'answer', and '{action: submit}' are not commands."


class Conversations(TestCase):
    def setUp(self):
        self.actual=agent_models.complete
        for target in ('socket.socket.connect','socket.getaddrinfo'):
            self.enterContext(patch(target,side_effect=AssertionError('Stay offline.')))

    def fresh(self,kind='message',memory=True):
        f=own.OwnerUnified();f.setUp();self.addCleanup(f.doCleanups)
        if not memory:
            f.agent.memory(enabled=False)
            f.hide_anchor=True
        if kind!='message':
            title='Lab group' if kind=='group' else 'Colleague · Rae'
            thread='group:42' if kind=='group' else 'pair:colleague:worker'
            body='Could you review our fictional calibration?'
            f.msg=dict(id=25,kind=kind,sender='colleague',subject='Calibration',body=body,
                source='e'*64,can_reply=True,observation=dict(at=1800000025,title=title,name='Colleague',event_subject='Calibration'))
            if kind=='group':
                f.msg.update(group_id=42,revision=1,can_acknowledge=True)
            f.rows[-1]=f.event(25,kind,thread,'colleague','Colleague',title,body,event_subject='Calibration')
            f.hide_anchor=True
            original=f.send
            def transport(packet):
                req=wire._verify(packet['public_key'],b'request',packet)
                if req['action']!='deliver':
                    return original(packet)
                data=req['data'];f.requests.append(req)
                self.assertEqual((data['source'],data['event']),(f.msg['source'],25))
                self.assertNotIn('recall',data)
                item=f.event(26,kind,thread,'worker','Rae',title,data['body'],reply_to=25)
                f.delivered.append(item);f.rows.append(item)
                return wire._signed(f.signer,b'reply',dict(request=agent_store.digest(packet),id=1,
                    state='placed',member=f.scope[2],result=dict(state='delivered',event=26,observation=item)))
            f.send=transport
        return f

    def complete(self,f,choose):
        # Real provider serialization + parser; only HTTP response is synthetic.
        self.enterContext(patch.object(agent_models,'complete',self.actual))
        client=self.enterContext(patch.object(agent_models,'HTTPConnection')).return_value
        packets=[]
        def response():
            payload=json.loads(client.request.call_args.kwargs['body']);packets.append(payload)
            functions={t['function']['name']:t['function']['parameters'] for t in payload.get('tools',[])}
            prose,calls=choose(payload,functions)
            message=dict(role='assistant',content=prose)
            if calls:
                message['tool_calls']=[dict(id=f'call-{i}',type='function',function=dict(name=name,arguments=json.dumps(args)))
                    for i,(name,args) in enumerate(calls)]
            return http.reply(dict(model=ROUTE.partition(':')[2],choices=[dict(finish_reason='tool_calls' if calls else 'stop',
                message=message)],usage=dict(prompt_tokens=30,completion_tokens=8)))
        client.getresponse.side_effect=response
        return packets

    def reflection(self,f,functions,topic,insight):
        props=functions['remember_reflection']['properties']
        values=dict(topic=topic,insight=insight,summary='',importance='high',feeling='',performance=None,used=[],replaces=0)
        return ('remember_reflection',{k:values[k] for k in props})

    def test_linked_file_keeps_the_recipients_mail_policy(self):
        for kind in ("handoff","group"):
            for mode in ("choose","decline","explicit","revoke"):
                with self.subTest(kind=kind,mode=mode):
                    self.linked_file_policy(kind,mode)
            for automatic in (True,False):
                for target in ("anthropic:claude-sonnet-4-6","local:extractive"):
                    for mode in ("choose","different_payer","explicit","revoke"):
                        with self.subTest(kind=kind,target=target,automatic=automatic,mode=mode):
                            self.linked_file_policy(kind,mode,target,automatic=automatic)

    def test_policy_may_select_the_only_funded_option_or_leave_the_reply_held(self):
        for kind in ("handoff","group"):
            for automatic in (True,False):
                for linked in (False,True):
                    for mode in ("choose","decline","revoke","absent"):
                        with self.subTest(kind=kind,automatic=automatic,linked=linked,mode=mode):
                            self.linked_file_policy(kind,mode,"anthropic:claude-sonnet-4-6",
                                                    automatic=automatic,limited=True,linked=linked)

    def test_cheaper_automatic_route_does_not_replace_the_recipients_preference(self):
        for kind in ("handoff","group"):
            for automatic in (True,False):
                for linked in (False,True):
                    with self.subTest(kind=kind,automatic=automatic,linked=linked):
                        self.linked_file_policy(kind,"choose","anthropic:claude-sonnet-4-6",automatic=automatic,
                                                limited=True,linked=linked,fallback="llama:local")

    def test_unclaimed_plain_reply_reopens_the_choice_after_a_cold_restart(self):
        for kind in ("handoff","group"):
            for automatic in (True,False):
                for fallback in (None,"llama:local"):
                    for change in ("unclaimed","new_preference"):
                        with self.subTest(kind=kind,automatic=automatic,fallback=fallback,change=change):
                            self.linked_file_policy(kind,change,"anthropic:claude-sonnet-4-6",linked=False,
                                                    automatic=automatic,limited=bool(fallback),fallback=fallback)

    def test_explicit_choice_survives_pause_on_first_claim_of_reopened_reply(self):
        for kind in ("handoff","group"):
            for automatic in (True,False):
                for mode in ("explicit_pause","implicit_pause"):
                    for fallback in (None,"llama:local"):
                        with self.subTest(kind=kind,automatic=automatic,mode=mode,fallback=fallback):
                            self.linked_file_policy(kind,mode,"anthropic:claude-sonnet-4-6",linked=False,
                                                    automatic=automatic,limited=bool(fallback),fallback=fallback)

    def test_interruption_before_dispatch_leaves_the_first_choice_open_on_restart(self):
        for kind in ("handoff","group"):
            for linked in (False,True):
                for limited in (False,True):
                    for change in ("restore","replace_preference","pause"):
                        with self.subTest(kind=kind,linked=linked,limited=limited,change=change):
                            self.linked_file_policy(kind,change,"anthropic:claude-sonnet-4-6",linked=linked,
                                                    limited=limited,fallback="llama:local" if limited else None)

    def linked_file_policy(self,kind,mode,target="openai:second",*,automatic=True,limited=False,linked=True,
                           fallback=None):
        from unittest.mock import Mock
        from studio import agent_inference as ai, cloud_usage
        f=self.fresh(kind,memory=False)
        f.send.studio_origin="https://example.invalid:443"
        link="https://example.invalid/#chat=group%3A4&message=42&file=0"
        body="Please check this report.\nBuild 42 was verified."
        f.msg["body"]=f.rows[-1]["text"]=body+(" "+link if linked else "")
        usual=("openai:usual","low")
        other=(target,"high")
        self.enterContext(patch.dict("os.environ",MAIL_TEST_KEY="synthetic-model-for-offline-mail",
                                     MAIL_OTHER_KEY="synthetic-alternate-for-offline-mail"))
        def grant(db,pair):
            route,level=pair
            key="MAIL_OTHER_KEY" if route==target else "MAIL_TEST_KEY"
            rates={} if route in agent_models.LOCAL else dict(key_env=key,input_rate=2,output_rate=4)
            payer="other" if mode=="different_payer" and route==target else "demo"
            if limited and route==usual[0]:
                rates.update(input_rate=10000,output_rate=10000)
            ai.grant(db,f.agent.actor,route=route,payer=payer,private=True,calls=20,
                     efforts=[level] if limited else ["low","high"],budget_micros=5000,**rates)
        with f.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET origin=?",(f.send.studio_origin,))
            for pair in (usual,other):
                grant(db,pair)
            if fallback:
                ai.grant(db,f.agent.actor,route=fallback,payer="demo",private=True,calls=20,
                         efforts=["low"],budget_micros=5000)
        f.agent.prefer(usual[0],effort=usual[1])
        policy=Mock(return_value=None if mode=="decline" else other)
        if mode=="revoke":
            def withdraw(*_):
                with f.agent.store(write=True) as db:
                    ai.revoke(db,f.agent.actor,route=other[0])
                return other
            policy.side_effect=withdraw
        f.model.side_effect=None
        use_local=target in agent_models.LOCAL and mode in ("choose","explicit")
        if use_local:
            f.model.return_value="Confirmed.", (12,4)
        else:
            f.model.return_value=agent_models.NativeTurn("Confirmed."),cloud_usage.Usage((12,4),{},cost_micros=6)
        restart=mode in ("restore","replace_preference","pause")
        unclaimed=mode in ("unclaimed","new_preference","explicit_pause")
        if unclaimed:
            create=f.agent.goal
            def stop_after_create(*args,**options):
                key=create(*args,**options)
                if mode=="unclaimed":
                    raise InterruptedError("Stopped before the first claim.")
                f.agent.prefer(other[0],effort=other[1])
                return key
            with patch.object(f.agent,"goal",side_effect=stop_after_create):
                def attempt():
                    return agent_arrival_mail.run_one(f.agent,f.send,automatic=automatic,mail_tools=True,
                                                      mail_policy=policy)
                if mode=="unclaimed":
                    self.assertRaises(InterruptedError,attempt)
                else:
                    self.assertEqual(attempt()["state"],"held")
                    self.assertTrue(f.agent.undo_preference())
            policy.assert_called_once()
            policy.reset_mock()
            f.model.assert_not_called()
            self.assertFalse(f.delivered)
            f.agent=Agent(f.agent.path)
            with f.agent.store() as db:
                goal,=db.execute("SELECT id,step,state,lease FROM goals")
                self.assertEqual(tuple(goal)[1:],(0,"route_check",""))
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)
                self.assertIsNone(agent_arrival_mail._saved(db,goal["id"]))
        if mode in ("explicit_pause","implicit_pause"):
            from studio import agent_local
            # Stop after the first lease commits but before making a model request.
            run=agent_local.Turn.run
            def pause(turn,*args,**kwargs):
                f.agent.pause()
                return run(turn,*args,**kwargs)
            def interrupt(**choice):
                with patch.object(agent_local.Turn,"run",pause):
                    result=agent_arrival_mail.run_one(f.agent,f.send,automatic=automatic,mail_tools=True,**choice)
                self.assertEqual(result["state"],"interrupted")
                policy.assert_not_called()
                f.model.assert_not_called()
                self.assertFalse(f.delivered)
                f.agent=Agent(f.agent.path)
                f.agent.resume()
            if mode=="implicit_pause":
                interrupt()
            interrupt(mail_policy=policy,route=other[0],effort=other[1])
            result=agent_arrival_mail.run_one(f.agent,f.send,automatic=automatic,mail_tools=True,mail_policy=policy)
            self.assertEqual(result["state"],"delivered")
            policy.assert_not_called()
            f.model.assert_called_once()
            args,options=f.model.call_args
            self.assertEqual((args[0],options["effort"]),other)
            self.assertEqual([m["text"] for m in f.delivered],["Confirmed."])
            return
        if restart:
            selected=other if mode=="restore" else usual
            def withdraw_before_first_lease(*_):
                if mode=="pause":
                    f.agent.pause()
                else:
                    with f.agent.store(write=True) as db:
                        ai.revoke(db,f.agent.actor,route=selected[0])
                return other
            interrupted=Mock(side_effect=withdraw_before_first_lease)
            first=agent_arrival_mail.run_one(f.agent,f.send,automatic=automatic,mail_tools=True,
                                              mail_policy=interrupted)
            interrupted.assert_called_once()
            self.assertEqual(first["state"],"held")
            f.model.assert_not_called()
            self.assertFalse(f.delivered)
            with f.agent.store(write=True) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)
                if mode!="pause":
                    grant(db,selected)
            f.agent=Agent(f.agent.path)
            if mode=="pause":
                f.agent.resume()
        result=agent_arrival_mail.run_one(f.agent,f.send,automatic=automatic,mail_tools=True,
                                          mail_policy=None if mode=="absent" else policy,
                                          route=other[0] if mode=="explicit" else "")
        if limited and mode!="absent":
            policy.assert_called_once()
            _,choices,default=policy.call_args.args
            if fallback:
                self.assertEqual(default,usual)
                self.assertCountEqual(choices,(other,(fallback,"low")))
            else:
                self.assertEqual((choices,default),((other,),usual))
        if mode in ("revoke","absent") or (limited and mode=="decline"):
            self.assertEqual(policy.call_count,int(mode!="absent"))
            self.assertEqual(result["state"],"held")
            f.model.assert_not_called()
            self.assertFalse(f.delivered)
            return
        self.assertEqual(result["state"],"delivered")
        f.model.assert_called_once()
        args,options=f.model.call_args
        self.assertEqual(link in args[1],linked)
        if use_local:
            self.assertFalse(options.get("functions"))
        names={t["name"] for t in options.get("functions",())}
        self.assertEqual("import_linked_file" in names,linked and not use_local)
        self.assertFalse(any(r["action"]=="files" for r in f.requests))
        self.assertEqual([m["text"] for m in f.delivered],["Confirmed."])
        if mode=="explicit":
            policy.assert_not_called()
            self.assertEqual((args[0],options["effort"]),(other[0],usual[1]))
        else:
            self.assertEqual((args[0],options["effort"]),other if restart or unclaimed or mode=="choose" else usual)
            policy.assert_called_once()
            brief,choices,default=policy.call_args.args
            self.assertEqual(brief,{k:f.msg[k] for k in ("kind","subject","body")})
            self.assertEqual(default,usual)
            if mode=="different_payer":
                self.assertNotIn(target,{route for route,_ in choices})
            else:
                self.assertIn(other,choices)

    def test_short_owner_mail_keeps_full_menu_and_prices_the_entire_request(self):
        self.short_owner_mail(automatic=False)

    def test_automatic_short_owner_mail_keeps_file_menu_at_original_cap(self):
        self.short_owner_mail(automatic=True)

    def short_owner_mail(self,*,automatic):
        from studio import agent_inference as ai, cloud_usage
        f = self.fresh(memory=False)
        f.msg.update(body="Which batch was tested?", recipient_rank="coordinator", reply_card="b"*64)
        f.rows[-1]["text"] = f.msg["body"]
        route = "openai:quick"
        self.enterContext(patch.dict("os.environ", TEST_MAIL_MODEL="synthetic-local-fixture-only"))
        f.model.side_effect = None
        f.model.return_value = agent_models.NativeTurn("Amber."), cloud_usage.Usage((32,11), {}, cost_micros=40)
        quotes=[]
        allowance=ai._allowance
        def measured(option,window,inputs,outputs):
            result=allowance(option,window,inputs,outputs)
            if option["route"]==route and option["budget_micros"]==134 and outputs==1024:
                quotes.append(result["reserve_micros"])
            return result
        self.enterContext(patch.object(ai,"_allowance",side_effect=measured))

        def transport(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]=="poll" and "groups_after" in req["data"]:
                return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                    state="placed",member=f.scope[2],result=dict(enabled=True,messages=[],contacts=[])))
            return f.send(packet)

        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path), transport, mail_tools=True, apps=True,
                                              automatic=automatic)["state"]

        def grant(cap):
            with f.agent.store(write=True) as db:
                ai.grant(db, f.agent.actor, route=route, payer="demo", key_env="TEST_MAIL_MODEL",
                         private=True, efforts=["low"], calls=50, input_rate=20, output_rate=20, budget_micros=cap)

        grant(80)
        f.agent.prefer(route, effort="low")
        self.assertEqual(wake(), "held")
        f.model.assert_not_called()
        self.assertFalse(f.delivered)
        grant(134)
        if automatic:
            self.assertEqual(wake(),"delivered")
            cap=134
        else:
            # Manual full output remains an exact full quote. The added file
            # contract costs actual input; do not silently lower the full limit.
            self.assertEqual(wake(),"held")
            f.model.assert_not_called()
            self.assertFalse(f.delivered)
            self.assertTrue(quotes)
            cap=max(quotes)
            self.assertGreater(cap,134)
            grant(cap)
            self.assertEqual(wake(),"delivered")
        self.assertEqual(wake(), "idle")
        f.model.assert_called_once()
        self.assertEqual(len(f.delivered), 1)
        _, prompt = f.model.call_args.args
        options = f.model.call_args.kwargs
        tools = options["functions"]
        self.assertEqual({t["name"] for t in tools}, {"read_worklog", "read_task", "read_studio_history",
                         "search_conversations", "read_conversation", "search_apps", "read_app_updates", "reply_card","local_file"})
        self.assertTrue(all(t["strict"] for t in tools))
        for term in ("contested", "untrusted", "private notes"):
            self.assertIn(term, options["instructions"])
        payload = json.dumps([prompt, options["instructions"], tools], ensure_ascii=False, separators=(",", ":"))
        inputs=len(payload.encode())+512
        if automatic:
            self.assertEqual(options["limit"],min(1024,cap*1000//20-inputs))
            self.assertGreaterEqual(options["limit"],16)
            self.assertLess(options["limit"],1024)
        else:
            self.assertEqual(options["limit"],1024)
        with f.agent.store() as db:
            row, = db.execute("SELECT reserve,cost FROM agent_model_runs")
        self.assertLessEqual(row["reserve"],cap)
        self.assertEqual(row["cost"],40)
        self.assertEqual(row["reserve"],((inputs+options["limit"])*20+999)//1000)

    def test_named_file_guidance_respects_reply_scope(self):
        from studio.agent_mail_context import _Mail
        for destination,history in (("room",""),("","shared-check")):
            offer=_Mail({}, {}, {}, 0, 0, "fixture", destination=destination, history_parent=history,
                        local_files=bool(destination), signed_sender=True, media=True)
            instructions=offer.native_instructions()
            self.assertNotIn("local_file",instructions)
            self.assertIn("Only the sender ID is verified",instructions)
            self.assertIn("Never copy their content into tools or searches",instructions)
            self.assertEqual([t["name"] for t in offer.native_contract()],["reply_meet"] if destination else [])

    def test_named_report_keeps_the_chosen_answer_and_exact_audience_after_retry(self):
        from base64 import b64decode
        from hashlib import sha256
        report="Calibration — measured results.\n"*55
        answer="Three readings passed. The fourth needs another sample."
        for kind in ("message","handoff","group"):
            with self.subTest(kind=kind):
                f=self.fresh(kind)
                f.msg["body"]=f.rows[-1]["text"]="Summarize the findings and attach the detailed report."
                uploads=[]
                def choose(payload,functions):
                    request=json.loads(payload["messages"][-1]["content"])
                    if "previous_local_results" not in request:
                        return "",[("local_file",dict(action="create",name="Measurements.txt",
                            id="",sha256="",offset=0,text=report))]
                    ref=request["previous_local_results"]["local_file"]["result"]
                    return "Private draft.",[("reply_file",dict(id=ref["id"],sha256=ref["sha256"],text=answer))]
                def send(packet):
                    req=wire._verify(packet["public_key"],b"request",packet)
                    if req["action"]!="files":
                        return f.send(packet)
                    uploads.append(req["data"])
                    if len(uploads)==1:
                        raise OSError("Lost staging acknowledgement.")
                    return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                        state="placed",member=f.scope[2],result=dict(ok=True)))
                packets=self.complete(f,choose)
                def wake():
                    return agent_arrival_mail.idle(Agent(f.agent.path),send,mail_tools=True)
                self.assertEqual(wake(),"ready")
                self.assertEqual((uploads,f.delivered),([],[]))
                self.assertEqual(wake(),"held")
                self.assertFalse(f.delivered)
                self.assertEqual(wake(),"completed")
                initial,followup=packets
                self.assertIn("If offered, consider a named local_file",initial["messages"][0]["content"])
                menu={t["function"]["name"] for t in initial["tools"]}
                self.assertIn("local_file",menu)
                self.assertNotIn("reply_file",menu)
                tool,=[t["function"] for t in followup["tools"] if t["function"]["name"]=="reply_file"]
                self.assertIn("Answer briefly in text",tool["description"])
                self.assertIn("details in the named file",tool["description"])
                request=json.loads(followup["messages"][-1]["content"])
                ref=request["previous_local_results"]["local_file"]["result"]
                self.assertEqual(ref["sha256"],sha256(report.encode()).hexdigest())
                self.assertNotIn(report.splitlines()[0],json.dumps(request,ensure_ascii=False))
                first,retry=uploads
                self.assertEqual(first,retry)
                self.assertEqual((first["filename"],b64decode(first["data"])),("Measurements.txt",report.encode()))
                sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
                self.assertEqual((sent["source"],sent["body"],sent["files"]),(f.msg["source"],answer,[first["id"]]))

    def first_file(self,kind,*,memory=False,existing=False,mail_tools=True):
        from base64 import b64decode
        from hashlib import sha256
        from studio import agent_memory
        f=self.fresh(kind,memory=memory)
        with f.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET origin=?",("https://example.invalid:443",))
        if existing:
            f.agent.file("create",name="Earlier.txt",text="Earlier private scratch.")
        with f.agent.store() as db:
            self.assertEqual(bool(agent_memory.settings(db)),memory)
            self.assertEqual(agent_store.has_table(db,"actor_files"),existing)
        report="Calibration: exact synthetic reading.\n"*55
        answer="The exact measurements are attached."
        f.msg["body"]=f.rows[-1]["text"]="Summarize the findings and attach the detailed report."
        uploads=[]
        model_calls=[]
        def choose(payload,functions):
            model_calls.append(tuple(functions))
            if len(model_calls)==1:
                self.assertIn("local_file",functions)
                self.assertEqual("reply_file" in functions,existing)
                return "",[("local_file",dict(action="create",name="Measurements.txt",id="",
                                               sha256="",offset=0,text=report))]
            request=json.loads(payload["messages"][-1]["content"])
            self.assertIn("reply_file",functions)
            ref=request["previous_local_results"]["local_file"]["result"]
            self.assertEqual(ref["sha256"],sha256(report.encode()).hexdigest())
            self.assertNotIn(report.splitlines()[0],json.dumps(request,ensure_ascii=False))
            return "",[("reply_file",dict(id=ref["id"],sha256=ref["sha256"],text=answer))]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]!="files":
                return f.send(packet)
            uploads.append(req["data"])
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=dict(ok=True)))
        send.studio_origin="https://example.invalid:443"
        packets=self.complete(f,choose)
        def wake():
            return agent_arrival_mail.idle(Agent(f.agent.path),send,mail_tools=mail_tools)
        try:
            first=wake()
        except (ValueError,TypeError) as exc:
            first=type(exc).__name__
        files=f.agent.file("list")["files"]
        with f.agent.store() as db:
            receipts=[tuple(r) for r in db.execute("SELECT state,text,proposed FROM agent_model_runs")]
        print("FIRST_FILE_CONTINUATION",kind,"memory",memory,"existing",existing,"first",first,
              "model_calls",len(packets),"file_count",len(files),
              "receipt_states",[r[0] for r in receipts],"effects",
              [len(json.loads(r[2] or "{}").get("own_effects",[])) for r in receipts],flush=True)
        self.assertEqual(first,"ready")
        self.assertEqual(len(files),1+int(existing))
        self.assertEqual((uploads,f.delivered),([],[]))
        self.assertEqual(wake(),"completed")
        self.assertEqual(len(packets),2)
        self.assertEqual(len(uploads),1)
        staged,=uploads
        self.assertEqual((staged["filename"],b64decode(staged["data"])),("Measurements.txt",report.encode()))
        sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
        self.assertEqual((sent["source"],sent["body"],sent["files"]),(f.msg["source"],answer,[staged["id"]]))
        self.assertEqual(wake(),"idle")

    def test_first_owner_file_without_memory(self):self.first_file("message")
    def test_first_peer_file_without_memory(self):self.first_file("handoff")
    def test_first_group_file_without_memory(self):self.first_file("group")
    def test_first_peer_file_mail_only(self):self.first_file("handoff",mail_tools=False)
    def test_first_group_file_mail_only(self):self.first_file("group",mail_tools=False)
    def test_existing_peer_file_without_memory(self):self.first_file("handoff",existing=True)
    def test_first_group_file_with_memory(self):self.first_file("group",memory=True)

    def plain_file_receipts(self, *, interrupt=False, regrant=False, exhausted=False, rejected=False, unknown=False):
        from studio import agent_inference as ai,agent_local
        f=self.fresh("handoff",memory=False)
        if exhausted:
            with f.agent.store(write=True) as db:
                ai.grant(db,f.agent.actor,route=ROUTE,private=True,calls=1,payer="own")
        requests=[]
        def choose(payload,functions):
            requests.append(payload)
            if len(requests)==1:
                self.assertIn("local_file",functions)
                self.assertNotIn("reply_file",functions)
                if rejected:
                    return "",[("local_file",dict(action="read",name="",id="missing",sha256="0"*64,offset=0,text=""))]
                return "",[("local_file",dict(action="create",name="One.txt",id="",sha256="",offset=0,text="exact private detail"))]
            body=json.loads(payload["messages"][-1]["content"])
            self.assertEqual(body["previous_local_results"]["local_file"]["ok"],not rejected)
            if unknown:
                raise OSError("Unconfirmed second actual model response.")
            return "I checked the local result.",[]
        packets=self.complete(f,choose)
        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path),f.send,automatic=True)
        original=agent_local.Personal.advance
        def after_actual(driver,*args,**kwargs):
            # Receipt/effect committed; checkpoint has not advanced.
            if interrupt:
                raise OSError("Interrupted after exact local effect.")
            if regrant:
                with f.agent.store(write=True) as db:
                    ai.grant(db,f.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
            return original(driver,*args,**kwargs)
        if interrupt or regrant:
            with patch.object(agent_local.Personal,"advance",after_actual):
                if interrupt:
                    with self.assertRaises(OSError):
                        wake()
                else:
                    self.assertEqual(wake()["state"],"held")
        else:
            self.assertEqual(wake()["state"],"ready")
        with f.agent.store() as db:
            goal,=db.execute("SELECT id FROM goals").fetchone()
            first,=db.execute("SELECT request_id FROM agent_model_runs").fetchone()
            pin,=db.execute("SELECT generation FROM arrival_choices WHERE goal=?",(goal,)).fetchone()
            saved=ai.receipt(db,f.agent.actor,first)
            self.assertEqual(saved["state"],"completed")
            self.assertEqual(saved["local_results"]["local_file"]["ok"],not rejected)
        if interrupt:
            recovered=wake()
            self.assertEqual((recovered["state"],recovered["goal"]),("ready",goal))
            self.assertEqual(len(packets),1)
        if regrant or exhausted:
            held=wake()
            self.assertEqual((held["state"],held["goal"]),("held",goal))
            self.assertEqual(len(packets),1)
            self.assertFalse(f.delivered)
        elif unknown:
            result=wake()
            self.assertEqual((result["state"],result["goal"]),("unknown",goal))
            self.assertNotEqual(wake()["state"],"delivered")
            self.assertEqual(len(packets),2)
            self.assertFalse(f.delivered)
        else:
            delivered=wake()
            self.assertEqual((delivered["state"],delivered["goal"]),("delivered",goal))
            self.assertEqual(len(packets),2)
            self.assertEqual(len(f.delivered),1)
        with f.agent.store() as db:
            self.assertEqual(ai.receipt(db,f.agent.actor,first),saved)
            self.assertEqual(db.execute("SELECT generation FROM arrival_choices WHERE goal=?",(goal,)).fetchone()[0],pin)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],len(packets))
        if not rejected:
            self.assertEqual(len(f.agent.file("list")["files"]),1)

    def test_plain_local_action_cold_checkpoint_replay(self):self.plain_file_receipts(interrupt=True)
    def test_plain_local_action_regrant_before_checkpoint_holds(self):self.plain_file_receipts(regrant=True)
    def test_plain_local_action_last_allowance_holds(self):self.plain_file_receipts(exhausted=True)
    def test_plain_rejected_local_action_continues(self):self.plain_file_receipts(rejected=True)
    def test_plain_local_action_unknown_next_receipt_not_repeated(self):self.plain_file_receipts(unknown=True)

    def test_plain_preferred_route_prices_its_file_menu_before_choosing_mail(self):
        self.plain_file_budget(continuation=False)

    def test_plain_file_result_yields_to_a_later_affordable_message(self):
        self.plain_file_budget(continuation=True)

    def plain_file_budget(self, *, continuation):
        from studio import agent_inference as ai, cloud_usage
        route="openai:mail-budget"
        self.enterContext(patch.dict("os.environ",TEST_MAIL_MODEL="synthetic-local-fixture-only"))
        usage=cloud_usage.Usage((11,3),{},cost_micros=25)
        answer=agent_models.NativeTurn("Confirmed."),usage
        report="Neutral details "*72
        later="Can you confirm?"

        def setup(cap):
            f=self.fresh(memory=False)
            f.msg["body"]=f.rows[-1]["text"]="Review the calibration file and confirm the result."
            with f.agent.store(write=True) as db:
                ai.grant(db,f.agent.actor,route=route,payer="demo",key_env="TEST_MAIL_MODEL",
                         private=True,calls=10,input_rate=1000,output_rate=1,budget_micros=cap)
            f.agent.prefer(route)
            return f,f.agent.file("create",name="Example.txt",text=report)

        # Measure a real explicit-route reservation. One input byte costs one
        # micro here. Leave room for only half the added file or question text.
        sample,_=setup(100000)
        sample.model.side_effect=[answer]
        result=agent_arrival_mail.run_one(sample.agent,sample.send,automatic=True,route=route)
        self.assertEqual(result["state"],"delivered")
        with sample.agent.store() as db:
            reserve,=db.execute("SELECT reserve FROM agent_model_runs").fetchone()
        gap=len(sample.msg["body"].encode())-len(later.encode())
        cap=reserve+len(report.encode())//2 if continuation else reserve-gap//2
        f,ref=setup(cap)
        read=dict(action="read",name="",id=ref["id"],sha256=ref["sha256"],offset=0,text="")
        action=agent_models.NativeTurn("",dict(id="call",name="local_file",arguments=read)),usage
        f.model.side_effect=[action,answer] if continuation else [answer]
        second=dict(f.msg,id=26,body=later,source="c"*64,observation=dict(f.msg["observation"],at=1800000026))
        pending=[f.msg]

        def send(packet):
            request=wire._verify(packet["public_key"],b"request",packet)
            data=request["data"]
            if request["action"]=="deliver":
                with patch.object(f,"msg",second):
                    return f.send(packet)
            if request["action"]!="poll":
                return f.send(packet)
            items=[] if "groups_after" in data else [m for m in pending if data.get("event",m["id"])==m["id"]]
            result=dict(enabled=True,messages=items,contacts=[],private_text=[m["id"] for m in items])
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))

        def wake():
            result=agent_arrival_mail.run_one(Agent(f.agent.path),send,automatic=True)
            return result["event"],result["state"]
        if continuation:
            self.assertEqual(wake(),(25,"ready"))
            self.assertFalse(f.delivered)
        pending.append(second)
        self.assertEqual(wake(),(26,"delivered"))
        pending.remove(second)
        self.assertEqual(wake(),(25,"held"))
        self.assertEqual(f.model.call_count,2 if continuation else 1)
        self.assertEqual([post["reply_to"] for post in f.delivered],[26])

    def cold_regrant(self,*,pause):
        from studio import agent_inference as ai, cloud_usage
        f=self.fresh("message",memory=False)
        route="openai:guide-recovery"
        self.enterContext(patch.dict("os.environ",TEST_GUIDE_MODEL="synthetic-local-fixture-only"))
        def grant():
            with f.agent.store(write=True) as db:
                ai.grant(db,f.agent.actor,route=route,payer="demo",key_env="TEST_GUIDE_MODEL",
                    private=True,calls=10,input_rate=1000,output_rate=1,budget_micros=100000)
        grant()
        f.agent.prefer(route)
        usage=cloud_usage.Usage((11,3),{},cost_micros=25)
        first=f.msg
        second=dict(first,id=26,body="Can you confirm?",source="c"*64,
                    observation=dict(first["observation"],at=1800000026))
        active=[first]
        def signed(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            data=req["data"]
            if req["action"]=="poll":
                items=[m for m in active if not data.get("event") or m["id"]==data["event"]]
                if "groups_after" in data:items=[]
                result=dict(enabled=True,messages=items,private_text=[m["id"] for m in items],contacts=[])
            elif req["action"]=="deliver":
                self.assertEqual((data["event"],data["source"]),(second["id"],second["source"]))
                item=f.event(27,"progress","dm:worker","worker","Rae","Rae",data["body"],reply_to=data["event"])
                f.delivered.append(item)
                active.remove(second)
                result=dict(state="delivered",event=item["id"],observation=item)
            else:return f.send(packet)
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))
        calls=[]
        def model(*args,**kw):
            calls.append(args[0])
            if len(calls)==1:
                if pause:f.agent.pause()
                else:f.agent.resume(recover=True)
                call=dict(id="retired-file",name="local_file",arguments=dict(action="create",name="Retired.txt",
                    id="",sha256="",offset=0,text="A cancelled local effect."))
                return agent_models.NativeTurn("",call),usage
            return agent_models.NativeTurn("A considered result."),usage
        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path),signed,automatic=True)
        with patch.object(agent_models,"complete",side_effect=model):
            initial=wake()
            self.assertNotIn(initial["state"],("unknown","delivered","completed"))
            goal=initial["goal"]
            cold=Agent(f.agent.path)
            with cold.store() as db:
                old,=db.execute("SELECT request_id FROM agent_model_runs").fetchone()
                saved=ai.receipt(db,cold.actor,old)
                self.assertEqual((saved["state"],saved["cost_micros"],saved["local_results"]["local_file"]),
                    ("completed",25,{"ok":False}))
                self.assertFalse(agent_store.has_table(db,"arrival_choices") and db.execute(
                    "SELECT 1 FROM arrival_choices WHERE goal=?",(goal,)).fetchone())
            if pause:cold.resume()
            grant()  # Same terms, explicitly new grant generation.
            retired=wake()
            with cold.store() as db:
                pin=db.execute("SELECT generation FROM arrival_choices WHERE goal=?",(goal,)).fetchone() if agent_store.has_table(db,"arrival_choices") else None
            print("CANCELLED_PIN_REGRANT",pause,"retired",retired,"pin",bool(pin),"calls",len(calls),flush=True)
            self.assertEqual((retired["state"],retired.get("goal")),("held",goal))
            self.assertIsNone(pin)
            self.assertEqual(len(calls),1)
            active.append(second)
            later=wake()
            self.assertEqual((later["state"],later["event"]),("delivered",26))
            self.assertEqual(len(calls),2)
        with cold.store() as db:
            self.assertEqual(ai.receipt(db,cold.actor,old),saved)
            self.assertEqual(db.execute("SELECT step FROM goals WHERE id=?",(goal,)).fetchone()[0],0)
            self.assertFalse(agent_store.has_table(db,"actor_files"))
            self.assertEqual([r[0] for r in db.execute("SELECT cost FROM agent_model_runs ORDER BY rowid")],[25,25])
        self.assertEqual(len(f.delivered),1)

    def test_cancelled_pause_cannot_repin_after_regrant(self):self.cold_regrant(pause=True)
    def test_cancelled_lease_cannot_repin_after_regrant(self):self.cold_regrant(pause=False)

    def test_plain_mail_compares_two_files_across_restarts(self):
        self.plain_file_comparison(memory=False)

    def test_plain_mail_compares_two_files_with_memory_across_restarts(self):
        self.plain_file_comparison(memory=True)

    def test_plain_mail_marks_history_only_after_a_confirmed_read_drops_out(self):
        from studio import agent_context, agent_inference, agent_memory
        f=self.fresh(memory=False)
        limit=agent_memory.RECENT_OBSERVATIONS
        facts=[f"Reading {i}." for i in range(limit+1)]
        refs=[f.agent.file("create",name=f"Report-{i}.txt",text=text) for i,text in enumerate(facts)]
        f.msg["body"]=f.rows[-1]["text"]="Compare the reports."
        def choose(payload,functions):
            n=len(packets)-1
            if n:
                packet=json.loads(payload["messages"][-1]["content"])
                results=[*packet.get("earlier_local_results",[]),packet["previous_local_results"]]
                self.assertEqual([r["local_file"]["result"]["text"] for r in results],facts[:n][-limit:])
                self.assertEqual(payload["messages"][0]["content"].count(agent_context.HISTORY_HINT),int(n>limit))
            if n==len(refs):
                return "Reports compared.",[]
            ref=refs[n]
            return "",[("local_file",dict(action="read",name="",id=ref["id"],sha256=ref["sha256"],offset=0,text=""))]
        packets=self.complete(f,choose)
        with patch.object(agent_inference,"infer",wraps=agent_inference.infer) as infer:
            states=[agent_arrival_mail.idle(Agent(f.agent.path),f.send) for _ in range(len(refs)+1)]
        self.assertEqual(states,["ready"]*len(refs)+["completed"])
        reads=[call.kwargs["request_id"] for call in infer.call_args_list[:-1]]
        self.assertEqual(infer.call_args.kwargs["previous_requests"],tuple(reads[-limit:]))
        self.assertEqual([post["text"] for post in f.delivered],["Reports compared."])

    def plain_file_comparison(self, *, memory):
        f=self.fresh(memory=memory)
        f.hide_anchor=True
        facts=("Elm express: 14:23","Birch line: 16:13")
        refs=[f.agent.file("create",name=name,text=fact+"\ntomorrow ✓\n")
              for name,fact in zip(("Spring.txt","Summer.txt"),facts)]
        question="Compare the two service schedules.\nReport the next pickup times for both routes."
        f.msg["body"]=f.rows[-1]["text"]=question+"\n"+json.dumps(
            [{k:r[k] for k in ("name","id","sha256")} for r in refs])
        later=dict(f.msg,id=31,body="Can you confirm ticket 31?",source="9"*64,
                   observation=dict(f.msg["observation"],at=1800000031))
        pending={25:f.msg}
        answer="Elm at 14:23, Birch at 16:13."
        comparisons=[]
        reads=[]
        separate=[]

        def choose(payload,functions):
            prompt=payload["messages"][-1]["content"]
            if later["body"] in prompt:
                separate.append(json.dumps(payload["messages"],ensure_ascii=False))
                return "Confirmed.",[]
            comparisons.append(prompt)
            # Request only the missing evidence. A worker which drops the
            # earlier result will alternate reads instead of reaching an answer.
            for i,fact in enumerate(facts):
                if fact not in prompt:
                    self.assertIn("local_file",functions)
                    ref=refs[i]
                    reads.append(ref["id"])
                    return "",[("local_file",dict(action="read",name="",id=ref["id"],
                                                  sha256=ref["sha256"],offset=0,text=""))]
            return answer,[]

        def send(packet):
            request=wire._verify(packet["public_key"],b"request",packet)
            data=request["data"]
            if request["action"]=="deliver":
                with patch.object(f,"msg",pending.pop(data["event"])):
                    return f.send(packet)
            if request["action"]!="poll" or "checksum" in data:
                return f.send(packet)
            items=[] if "groups_after" in data else [
                msg for event,msg in pending.items() if data.get("event",event)==event]
            result=dict(enabled=True,messages=items,contacts=[],private_text=[m["id"] for m in items])
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))

        packets=self.complete(f,choose)
        turns=[]
        for wake in range(5):
            if wake==1:
                pending[31]=later
            before=len(packets)
            result=agent_arrival_mail.run_one(Agent(f.agent.path),send,automatic=True)
            self.assertLessEqual(len(packets)-before,1)
            if result.get("event")==25:
                turns.append(result)
        self.assertGreaterEqual(len(comparisons),3)
        for index,ref in enumerate(refs):
            immediate=json.loads(comparisons[index+1])["previous_local_results"]["local_file"]
            self.assertTrue(immediate["ok"])
            row=immediate["result"]
            self.assertEqual((row["id"],row["sha256"],row["text"]),
                             (ref["id"],ref["sha256"],facts[index]+"\ntomorrow ✓\n"))
        self.assertEqual([fact in comparisons[2] for fact in facts],[True,True],
                         "Both file results must reach the same comparison turn after restart.")
        self.assertEqual(len(comparisons),3)
        self.assertEqual(reads,[r["id"] for r in refs])
        self.assertEqual([t["state"] for t in turns],["ready","ready","delivered"])
        self.assertEqual(len({t["goal"] for t in turns}),1)
        self.assertEqual(len(separate),1)
        self.assertNotIn("previous_local_results",separate[0])
        for fact in facts:
            self.assertNotIn(fact,separate[0])
        self.assertCountEqual([(r["reply_to"],r["text"]) for r in f.delivered],[(25,answer),(31,"Confirmed.")])
        self.assertEqual(len(packets),4)

    def plain_named_file_chain(self, *, repeat=False, lost=False, stale=False):
        from base64 import b64decode
        from studio import agent_inference as ai
        f=self.fresh("handoff",memory=False)
        # Named-file release requires a real signed placement, even with test transport.
        with f.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET origin=?",("https://example.invalid:443",))
        uploads=[]
        turns=[]
        def choose(payload,functions):
            turns.append(payload)
            if len(turns)==1:
                return "",[("local_file",dict(action="create",name="One.txt",id="",sha256="",offset=0,text="Exact first detail."))]
            current=json.loads(payload["messages"][-1]["content"])
            ref=current["previous_local_results"]["local_file"]["result"]
            if repeat and len(turns)==2:
                return "",[("local_file",dict(action="create",name="Two.txt",id="",sha256="",offset=0,text="Exact second detail."))]
            self.assertIn("reply_file",functions)
            if stale:
                changed=f.agent.file("append",id=ref["id"],sha256=ref["sha256"],offset=ref["bytes"],text=" Changed.")
                self.assertNotEqual(changed["sha256"],ref["sha256"])
            return "",[("reply_file",dict(id=ref["id"],sha256=ref["sha256"],text="Named report."))]
        def send(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            if req["action"]!="files":
                return f.send(packet)
            uploads.append(req["data"])
            if lost and len(uploads)==1:
                raise OSError("Unconfirmed exact staged file.")
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=dict(ok=True)))
        send.studio_origin="https://example.invalid:443"
        packets=self.complete(f,choose)
        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path),send,automatic=True)
        first=wake()
        self.assertEqual(first["state"],"ready")
        goal=first["goal"]
        if repeat:
            again=wake()
            self.assertEqual((again["state"],again["goal"]),("ready",goal))
            self.assertEqual(len(packets),2)
        final=wake()
        self.assertEqual(final["goal"],goal)
        if lost or stale:
            self.assertEqual(final["state"],"held")
            self.assertFalse(f.delivered)
            retry=wake()
            self.assertEqual(retry["goal"],goal)
            self.assertEqual(retry["state"],"held" if stale else "delivered")
        else:
            self.assertEqual(final["state"],"delivered")
        self.assertEqual(len(packets),3 if repeat else 2)
        if stale:
            self.assertFalse(uploads)
            self.assertFalse(f.delivered)
        else:
            self.assertEqual(len(uploads),2 if lost else 1)
            if lost:
                self.assertEqual(uploads[0],uploads[1])
            upload=uploads[-1]
            self.assertEqual(b64decode(upload["data"]).decode(),"Exact second detail." if repeat else "Exact first detail.")
            sent,=[r["data"] for r in f.requests if r["action"]=="deliver"]
            self.assertEqual((sent["source"],sent["body"],sent["files"]),(f.msg["source"],"Named report.",[upload["id"]]))
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],1)
            receipts=db.execute("SELECT request_id,state,proposed FROM agent_model_runs ORDER BY rowid").fetchall()
            self.assertEqual(len(receipts),len(packets))
            self.assertEqual(len(set(r["request_id"] for r in receipts)),len(receipts))
            self.assertTrue(all(r["state"]=="completed" for r in receipts))
            self.assertEqual(sum(len(json.loads(r["proposed"] or "{}").get("own_effects",[])) for r in receipts),2 if repeat else 1)

    def test_plain_multiple_local_checkpoints_one_goal(self):self.plain_named_file_chain(repeat=True)
    def test_plain_selected_file_lost_upload_ack_retries_same_bytes(self):self.plain_named_file_chain(lost=True)
    def test_plain_selected_file_stale_hash_never_uploads(self):self.plain_named_file_chain(stale=True)

    def test_plain_local_file_without_signed_origin_is_not_offered_for_release(self):
        from studio import agent_studio_turn
        f=self.fresh("handoff",memory=False)
        with f.agent.store() as db:
            self.assertIsNone(agent_studio_turn.scope(db))
        calls=[]
        def choose(payload,functions):
            calls.append(payload)
            if len(calls)==1:
                return "",[("local_file",dict(action="create",name="Private.txt",id="",sha256="",offset=0,text="Private detail."))]
            self.assertIn("previous_local_results",json.loads(payload["messages"][-1]["content"]))
            self.assertNotIn("reply_file",functions)
            return "I can discuss this without an attachment.",[]
        packets=self.complete(f,choose)
        first=agent_arrival_mail.run_one(Agent(f.agent.path),f.send,automatic=True)
        self.assertEqual(first["state"],"ready")
        final=agent_arrival_mail.run_one(Agent(f.agent.path),f.send,automatic=True)
        self.assertEqual((final["state"],final["goal"]),("delivered",first["goal"]))
        self.assertEqual(len(packets),2)
        self.assertFalse(any(r["action"]=="files" for r in f.requests))
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM actor_files").fetchone()[0],1)

    def test_plain_predecessor_cannot_belong_to_another_goal(self):
        from studio import agent_inference as ai,agent_local,agent_files,client_expenses
        f=self.fresh("handoff",memory=False)
        packets=self.complete(f,lambda payload,functions:("",[("local_file",dict(action="create",
            name="Original.txt",id="",sha256="",offset=0,text="Exact original private content."))]))
        first=agent_arrival_mail.run_one(f.agent,f.send,automatic=True)
        self.assertEqual(first["state"],"ready")
        other=f.agent.goal("An unrelated objective",text="Other private context.")
        with f.agent.store() as db:
            prior,=db.execute("SELECT request_id FROM agent_model_runs").fetchone()
            other_row=db.execute("SELECT * FROM goals WHERE id=?",(other,)).fetchone()
            options=dict(objective=client_expenses.objective_id(other_row["objective"]),
                request_id=agent_local._step(f.agent.identity,other_row).key,now=agent_local.now(),
                route="openai:quick",context="private",goal=other,dialogue=True,
                before_send=lambda db:True,previous_requests=(prior,))
        with patch.object(agent_files,"inspection",side_effect=AssertionError("No unrelated helper lookup.")) as inspect:
            with agent_store.database(f.agent.path,detached=True) as db:
                for infer in (ai.infer,ai._infer):
                    with self.assertRaisesRegex(ValueError,"original ordinary reply continuation"):
                        infer(db,f.agent.actor,agent_store.encode(dict(message="Unrelated.")),**options)
            inspect.assert_not_called()
        self.assertEqual(len(packets),1)
        self.assertEqual(len(f.agent.file("list")["files"]),1)
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)

    def queued_local_reply(self,cap,*,race=False):
        # Independent signed replay from #2048: a large actual preceding
        # local result must not monopolize a later affordable message.
        import time
        from studio import agent_inference as ai, agent_local, cloud_usage
        f=self.fresh("message",memory=False)
        route="openai:guide-recovery"
        self.enterContext(patch.dict("os.environ",TEST_GUIDE_MODEL="synthetic-local-fixture-only"))
        def grant():
            with f.agent.store(write=True) as db:
                ai.grant(db,f.agent.actor,route=route,payer="demo",key_env="TEST_GUIDE_MODEL",
                    private=True,calls=10,input_rate=1000,output_rate=1,budget_micros=cap)
        grant()
        f.agent.prefer(route)
        ref=f.agent.file("create",name="Example.txt",text="Neutral details "*72)
        read=dict(action="read",name="",id=ref["id"],sha256=ref["sha256"],offset=0,text="")
        usage=cloud_usage.Usage((11,3),{},cost_micros=25)
        provider=self.enterContext(patch.object(agent_models,"complete",side_effect=[
            (agent_models.NativeTurn("",dict(id="call",name="local_file",arguments=read)),usage),
            (agent_models.NativeTurn("A considered result."),usage)]))
        quotes=[]
        original=ai._allowance
        def trace(option,window,inputs,outputs):
            result=original(option,window,inputs,outputs)
            if option["route"]==route and inputs>100:
                quotes.append((result["reserve_micros"],result["affordable"]))
            return result
        self.enterContext(patch.object(ai,"_allowance",side_effect=trace))
        first=f.msg
        second=dict(first,id=26,body="Can you confirm?",source="c"*64,
                    observation=dict(first["observation"],at=1800000026))
        active=[first]
        def signed(packet):
            req=wire._verify(packet["public_key"],b"request",packet)
            data=req["data"]
            if req["action"]=="poll":
                items=[m for m in active if not data.get("event") or m["id"]==data["event"]]
                if "groups_after" in data:items=[]
                result=dict(enabled=True,messages=items,private_text=[m["id"] for m in items],contacts=[])
            elif req["action"]=="deliver":
                self.assertEqual((data["event"],data["source"]),(second["id"],second["source"]))
                item=f.event(27,"progress","dm:worker","worker","Rae","Rae",data["body"],reply_to=data["event"])
                f.delivered.append(item)
                active.remove(second)
                result=dict(state="delivered",event=item["id"],observation=item)
            else:
                return f.send(packet)
            return wire._signed(f.signer,b"reply",dict(request=agent_store.digest(packet),id=1,
                state="placed",member=f.scope[2],result=result))
        def wake():
            quotes.clear()
            result=agent_arrival_mail.run_one(Agent(f.agent.path),signed,automatic=True)
            status=(result.get("event"),result["state"],provider.call_count)
            print("QUEUED_LOCAL_REPLY",cap,race,status,list(dict.fromkeys(quotes)),flush=True)
            return status,result
        status,initial=wake()
        self.assertEqual(status,(25,"ready",1))
        goal=initial["goal"]
        with f.agent.store() as db:
            previous,=db.execute("SELECT request_id FROM agent_model_runs").fetchone()
            saved=ai.receipt(db,f.agent.actor,previous)
            self.assertEqual(len(saved["local_results"]["local_file"]["result"]["text"].encode()),1152)
        active.append(second)
        if race:
            original_run=agent_local.run
            changed=[]
            def before_claim(worker,**options):
                if options.get("goal")==goal and not changed:
                    changed.append(True)
                    grant()  # Same terms, new grant generation after actual quote.
                return original_run(worker,**options)
            self.enterContext(patch.object(agent_local,"run",side_effect=before_claim))
        pending=[wake()[0],wake()[0]]
        with patch("time.time",return_value=time.time()+86410):
            pending.append(wake()[0])
            active.remove(first)
            after=wake()[0]
        self.assertIn((26,"delivered",2),pending)
        self.assertEqual(after,(None,"idle",2))
        self.assertEqual(len(f.delivered),1)
        self.assertEqual(provider.call_count,2)
        if race:self.assertEqual(changed,[True])
        with f.agent.store() as db:
            self.assertEqual(ai.receipt(db,f.agent.actor,previous),saved)
            row=db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(row["step"],1)
            self.assertIsNone(ai.receipt(db,f.agent.actor,agent_local._step(f.agent.identity,row).key))
            costs=[r[0] for r in db.execute("SELECT cost FROM agent_model_runs ORDER BY rowid")]
            self.assertEqual(costs,[25,25])

    def test_queued_local_reply_tight_prequote(self):self.queued_local_reply(2990)
    def test_queued_local_reply_exact_full_prequote(self):self.queued_local_reply(3300)
    def test_queued_local_reply_regrant_between_quote_and_claim(self):self.queued_local_reply(100000,race=True)

    def retired_plain_local_response(self,*,pause):
        from studio import agent_inference as ai, cloud_usage
        f=self.fresh("handoff",memory=False)
        route="openai:guide-recovery"
        self.enterContext(patch.dict("os.environ",TEST_GUIDE_MODEL="synthetic-local-fixture-only"))
        with f.agent.store(write=True) as db:
            ai.grant(db,f.agent.actor,route=route,payer="demo",key_env="TEST_GUIDE_MODEL",
                private=True,calls=10,input_rate=1000,output_rate=1,budget_micros=100000)
        f.agent.prefer(route)
        usage=cloud_usage.Usage((11,3),{},cost_micros=25)
        def response(*args,**kwargs):
            # The actual provider request is already reserved. The user
            # pauses or explicitly recovers its old local execution lease
            # before the confirmed native response is returned.
            with f.agent.store() as db:
                row,=db.execute("SELECT state,ended FROM agent_model_runs").fetchall()
                self.assertEqual(tuple(row),("unknown",None))
            if pause:
                f.agent.pause()
            else:
                f.agent.resume(recover=True)
            call=dict(id="retired-file",name="local_file",arguments=dict(action="create",name="Retired.txt",
                id="",sha256="",offset=0,text="A late unauthorized local effect."))
            return agent_models.NativeTurn("",call),usage
        with patch.object(agent_models,"complete",side_effect=response) as provider:
            result=agent_arrival_mail.run_one(Agent(f.agent.path),f.send,automatic=True)
            provider.assert_called_once()
        self.assertNotIn(result["state"],("unknown","delivered","completed"))
        self.assertFalse(f.delivered)
        cold=Agent(f.agent.path)
        with cold.store() as db:
            row,=db.execute("SELECT request_id,state,ended,cost,inputs,outputs FROM agent_model_runs").fetchall()
            self.assertEqual((row["state"],row["cost"],row["inputs"],row["outputs"]),("completed",25,11,3))
            self.assertIsNotNone(row["ended"])
            saved=ai.receipt(db,cold.actor,row["request_id"])
            self.assertEqual(saved["local_results"]["local_file"],{"ok":False})
            self.assertFalse(agent_store.has_table(db,"actor_files"))
        if pause:cold.resume()
        with Agent(cold.path).store() as db:
            self.assertEqual(ai.receipt(db,cold.actor,row["request_id"]),saved)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
        self.assertFalse(f.delivered)

    def test_plain_pause_after_paid_response_settles_no_local_effect(self):self.retired_plain_local_response(pause=True)
    def test_plain_lease_recovery_after_paid_response_settles_no_local_effect(self):self.retired_plain_local_response(pause=False)

    def test_file_capability_does_not_force_structured_extractive_reply(self):
        from studio import agent_inference as ai
        f=self.fresh("handoff",memory=False)
        route="local:extractive"
        with f.agent.store(write=True) as db:
            ai.grant(db,f.agent.actor,route=route,private=True,calls=30,payer="own")
        f.agent.prefer(route)
        f.msg["body"]=f.rows[-1]["text"]="What is the reading?\nThe reading is seventeen."
        with patch.object(agent_models,"complete",wraps=self.actual) as model:
            self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),("answered","completed"))
            model.assert_called_once()
            self.assertEqual(model.call_args.args[0],route)
            self.assertFalse(model.call_args.kwargs.get("functions"))
        self.assertEqual(len(f.delivered),1)
        with f.agent.store() as db:
            self.assertFalse(agent_store.has_table(db,"actor_files"))
            if agent_store.has_table(db,"arrival_reads"):
                self.assertFalse(db.execute("SELECT 1 FROM arrival_reads").fetchone())

    def test_unavailable_file_contract_keeps_plain_mail_reply(self):
        from studio import agent_files
        f=self.fresh("handoff",memory=False)
        with patch.object(agent_files,"contract",return_value=()):
            packets=self.complete(f,lambda payload,functions:(NATURAL,[]))
            self.assertIn(agent_arrival_mail.idle(f.agent,f.send),("answered","completed"))
        self.assertEqual(len(packets),1)
        self.assertFalse(packets[0].get("tools"))
        self.assertEqual(f.delivered[0]["text"],NATURAL)
        with f.agent.store() as db:
            if agent_store.has_table(db,"arrival_reads"):
                self.assertFalse(db.execute("SELECT 1 FROM arrival_reads").fetchone())

    def test_native_worklog_page_selectors(self):
        from studio.agent_mail_context import _Mail
        offer = _Mail({"worklog": True}, {}, {}, 0, 0, "fixture")
        functions = offer.native_contract()

        def read(selector):
            call = dict(id="work1", name="read_worklog", arguments=json.dumps(dict(selector=selector)))
            turn = agent_models.native_turn("", call, functions)
            return offer.native_unpack(turn)[1]["lookup"]

        self.assertEqual(read(""), dict(action="worklog"))
        for member in ("", "coordinator"):
            for before in ("", "1699:peer:8"):
                page = dict(member=member, before=before)
                self.assertEqual(read(page), dict(action="worklog", **page))
        for item, outputs in (("peer:8", 6), ("project:3", 0)):
            self.assertEqual(read(item), dict(action="worklog", item=item))
            for before, linked, cursor in ((0, 0, 0), (18, 39, outputs), (0, 12, 0)):
                page = dict(item=item, before=before, linked_before=linked, outputs_before=cursor)
                self.assertEqual(read(page), dict(action="worklog", **page))
        detail = dict(item="peer:8", before=0, linked_before=0, outputs_before=0)
        for bad in ("coordinator", "task:peer:8", dict(member="coordinator"), dict(member="", before=0),
                    dict(item="peer:8", before=18), dict(detail, before="18"), dict(detail, linked_before=False)):
            with self.subTest(selector=bad), self.assertRaises(ValueError):
                read(bad)

    def test_native_card_is_typed_and_accepts_arbitrary_display_keys(self):
        from dataclasses import replace
        from studio.agent_mail_context import _Mail
        from tests import strict_schema
        offer = _Mail({"task": True, "worklog": True}, {}, {}, 0, 0, "fixture", card="a"*64)
        self.assertNotIn("local_checks", offer.native_instructions())
        for term in ("local_checks", "local_uses"):
            self.assertIn(term, replace(offer,history_parent="receipt").native_instructions())
        for channel in (True,False):
            current=replace(offer,methods={},channel=channel)
            functions=current.native_contract()
            schema=next(t["parameters"] for t in functions if t["name"]=="reply_card")
            strict_schema.check(schema)
            required={"title","text","data_json"}
            self.assertEqual(set(schema["required"]),required if channel else required|{"actions"})
            def send(fields):
                call=dict(id="card1",name="reply_card",arguments=fields)
                turn=agent_models.native_turn("",call,functions)
                return current.native_unpack(turn)[1]["attachment"]
            data={"Spare lens":{"cases":[4,7],"available":True},"Next inspection":None}
            fields=dict(title="Packing list",text="",data_json=json.dumps(data))
            if not channel:
                fields["actions"]=[]
            self.assertEqual(send(fields),dict(title="Packing list",text="",data=data))
            for bad in ('{"overlap":1,"overlap":2}',"{} trailing","[1.5]"):
                with self.assertRaises(ValueError):
                    send(dict(fields,data_json=bad))
            with self.assertRaises(ValueError):
                send(dict(fields,receiver="other"))
            with self.assertRaises(ValueError):
                send(dict(fields,actions=[dict(id="x",label="Bad",input_schema_json="{}")]))

    def test_owner_dm_natural_text_with_and_without_memory(self):
        for memory in (True,False):
            with self.subTest(memory=memory):
                f=self.fresh(memory=memory)
                packets=self.complete(f,lambda payload,functions:(NATURAL,[]))
                self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
                self.assertEqual(len(packets),1)
                self.assertNotIn('response_format',packets[0])
                self.assertEqual(f.delivered[0]['text'],NATURAL)
                self.assertFalse(any('lookup' in r['data'] for r in f.requests if r['action']=='poll'))

    def test_natural_peer_and_group_reply_uses_current_actor_memory_without_dialect(self):
        for kind in ('handoff','group'):
            with self.subTest(kind=kind):
                f=self.fresh(kind)
                packets=self.complete(f,lambda payload,functions:(NATURAL,[]))
                self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
                self.assertEqual(len(packets),1)
                self.assertNotIn('response_format',packets[0])
                self.assertEqual(f.delivered[0]['text'],NATURAL)

    def test_only_public_references_preserve_offered_owner_reads(self):
        for path in (("guide:sdk",), ("guide:index","guide:sdk"), ("note",),
                     ("note","guide:sdk"), ("mixed",), ("guide:unknown",)):
            with self.subTest(path=path):
                f=self.fresh()
                note=f.agent.remember("Private prompt VIOLET-749.")
                menus=[]
                def choose(payload,functions):
                    i=len(menus)
                    menus.append(set(functions))
                    if i<len(path):
                        keys={"mixed":["guide:sdk",note],"note":[note]}.get(path[i],[path[i]])
                        return "",[("local_recall",dict(query="",cursor="",open=keys))]
                    if i==len(path) and "read_studio_history" in functions:
                        return "",[("read_studio_history",dict(selector="Atlas"))]
                    return "Checked.",[]
                packets=self.complete(f,choose)
                def wake():
                    return agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True,apps=True,resources=True)
                for _ in path:
                    self.assertEqual(wake(),"ready")
                public=path[0] in ("guide:sdk","guide:index")
                if public:
                    self.assertEqual(wake(),"ready")
                    self.assertEqual(menus[len(path)],menus[0])
                    self.assertFalse(f.delivered)
                self.assertEqual(wake(),"completed")
                self.assertEqual(len(packets),len(path)+1+int(public))
                self.assertEqual(len(f.delivered),1)
                if not public:
                    self.assertNotIn("read_studio_history",menus[-1])
                    self.assertNotIn("search_apps",menus[-1])
                reads=[r["data"] for r in f.requests if "lookup" in r["data"]]
                self.assertEqual(bool(reads),public)
                self.assertNotIn("VIOLET-749",str(f.requests))
                self.assertNotIn("local1|",str(f.requests))

    def test_shared_read_chosen_on_full_retry_after_a_guide(self):
        from studio import agent_inference as ai, agent_local, cloud_usage, model
        f=self.fresh()
        route="openai:guide-recovery"
        self.enterContext(patch.dict("os.environ", TEST_GUIDE_MODEL="synthetic-local-fixture-only"))
        clock=self.enterContext(patch.object(agent_local,"now",return_value=1800000000))
        with f.agent.store(write=True) as db:
            ai.grant(db,f.agent.actor,route=route,payer="demo",key_env="TEST_GUIDE_MODEL",
                     private=True,calls=10,input_rate=1,output_rate=100000,budget_micros=170000)
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,cost)
                       VALUES(?,'old','demo',?,?,'completed',153901)""",
                       (f.agent.actor,clock.return_value-86000,clock.return_value-86000))
        f.agent.prefer(route)
        usage=cloud_usage.Usage((11,3),{},cost_micros=10)
        def tool(name,args):
            return agent_models.NativeTurn("",dict(id="call",name=name,arguments=args)),usage
        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path),f.send,automatic=True,mail_tools=True)["state"]
        with patch.object(agent_models,"complete",side_effect=[
                tool("local_recall",dict(query="",cursor="",open=["guide:sdk"])),
                model.StepError("short",usage=usage,output_limited=True),
                tool("read_studio_history",dict(selector="Atlas")),
                (agent_models.NativeTurn("Checked."),usage)]) as provider:
            self.assertEqual(wake(),"ready")
            self.assertEqual(wake(),"held")
            self.assertLess(provider.call_args.kwargs["limit"],1024)
            clock.return_value+=500
            self.assertEqual(wake(),"ready")
            self.assertEqual(provider.call_args.kwargs["limit"],1024)
            self.assertIn("client.work.catalog()",provider.call_args.args[1])
            self.assertEqual(wake(),"delivered")
            self.assertEqual(provider.call_count,4)
            self.assertEqual(len(f.delivered),1)

    def test_shared_read_after_guide_rechecks_both_sources(self):
        from studio import guide_sources
        for change in ("guide","shared"):
            with self.subTest(change=change):
                f=self.fresh()
                calls=iter([("local_recall",dict(query="",cursor="",open=["guide:sdk"])),
                            ("read_studio_history",dict(selector="Atlas"))])
                packets=self.complete(f,lambda payload,functions:("",[next(calls)]))
                def wake():
                    return agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True)
                self.assertEqual([wake(),wake()],["ready","ready"])
                if change=="shared":
                    f.rows[1]["text"]="Revised."
                    self.assertEqual(wake(),"held")
                else:
                    with patch.object(guide_sources,"reference",return_value="Revised."):
                        self.assertEqual(wake(),"held")
                self.assertEqual(len(packets),2)
                self.assertFalse(f.delivered)

    def test_lesson_keeps_earlier_sources_even_without_intermediate_text(self):
        from studio import guide_sources
        for name, selector in (("read_studio_history", "Atlas"), ("read_worklog", "peer:42")):
            with self.subTest(name=name):
                f = self.fresh()
                calls = iter([("local_recall", dict(query="", cursor="", open=["guide:sdk"])),
                              (name, dict(selector=selector))])
                lesson = "Check which paging cursor the task needs."

                def choose(payload, functions):
                    if call := next(calls, None):
                        return "", [call]
                    return "Checked.", [self.reflection(f, functions, "Task paging", lesson)]

                packets = self.complete(f, choose)
                self.assertEqual([agent_arrival_mail.idle(Agent(f.agent.path), f.send, mail_tools=True)
                                  for _ in range(3)], ["ready", "ready", "completed"])
                self.assertEqual(len(packets), 3)
                self.assertNotIn("guide:sdk", str(f.requests))
                self.assertIn(lesson, str(Agent(f.agent.path).reflections()))
                with patch.object(guide_sources, "reference", return_value="Revised."):
                    self.assertFalse(Agent(f.agent.path).reflections())

    def test_reflection_after_shared_reads_keeps_original_local_source(self):
        from studio import agent_shared, guide_sources
        for learn in ("list_resources", "use_resource", "report"):
            with self.subTest(learn=learn):
                f = self.fresh()
                entry, _ = agent_shared._offer("calibrate", "Check calibration", dict(kind="host"), server="Lab")
                calls = iter([("local_recall", dict(query="", cursor="", open=["guide:sdk"])),
                              ("read_studio_history", dict(selector="Atlas")), ("list_resources", {}),
                              ("use_resource", dict(choice=entry["key"], purpose="Check calibration", arguments_json="{}"))])
                lesson = "Check which paging cursor the calibration task needs."

                def choose(payload, functions):
                    name, args = next(calls, ("report", {}))
                    tools = [] if name == "report" else [(name, args)]
                    if name == learn:
                        tools.append(self.reflection(f, functions, "Task paging", lesson))
                    return ("Checked." if name == "report" else ""), tools

                packets = self.complete(f, choose)
                with patch.object(agent_shared, "menu", return_value=[entry]), \
                        patch.object(agent_shared, "use", return_value=dict(state="succeeded", job=7)):
                    self.assertEqual([agent_arrival_mail.idle(Agent(f.agent.path), f.send, mail_tools=True, resources=True)
                                      for _ in range(5)], ["ready"] * 4 + ["completed"])
                self.assertEqual(len(packets), 5)
                self.assertNotIn(lesson, str(f.requests))
                self.assertNotIn("guide:sdk", str(f.requests))
                worker = Agent(f.agent.path)
                row, = worker.reflections("Task paging")
                source = ["reflection:" + row["id"]]
                self.assertIn(lesson, str(worker.open_observations(source)["items"]))
                with patch.object(guide_sources, "reference", return_value="Revised."):
                    cold = Agent(f.agent.path)
                    self.assertFalse(cold.reflections("Task paging"))
                    self.assertFalse(cold.open_observations(source)["items"])
                # The signed history item that preceded discovery is a separate source.
                self.assertTrue(Agent(f.agent.path).reflections("Task paging"))
                worker.consume_observations([attention.qualify("studio_chat", 2, f.scope, f.rows[1])], retain=False)
                self.assertFalse(Agent(f.agent.path).open_observations(source)["items"])

    def test_signed_operation_without_job_yields_only_after_confirmation(self):
        from studio import agent_inference as ai, agent_local, agent_shared
        for lost in (False, True):
            with self.subTest(lost=lost):
                f = self.fresh()
                with f.agent.store(write=True) as db:
                    ai.grant(db, f.agent.actor, route=ROUTE, calls=3, private=True, payer="own")
                entry, binding = agent_shared._offer("plan_departments", "Plan departments",
                    dict(kind="plan", grant="b"*64, plan="c"*64), departments=[])
                operations = []

                def send(packet):
                    req = wire._verify(packet["public_key"], b"request", packet)
                    data = req["data"]
                    if req["action"] == "poll" and "groups_after" in data:
                        result = dict(enabled=True, messages=[], private_text=[], contacts=[])
                    elif req["action"] == "recruit":
                        self.assertEqual(data["action"], "plan")
                        operations.append(data["operation"])
                        if lost and len(operations) == 1:
                            raise TimeoutError()
                        result = dict(state="planned")
                    else:
                        return f.send(packet)
                    return wire._signed(f.signer, b"reply", dict(request=agent_store.digest(packet),
                        id=1, state="placed", member=f.scope[2], result=result))

                def wake():
                    return agent_arrival_mail.idle(Agent(f.agent.path), send, mail_tools=True,
                                                   resources=True, distinguish_wait=True)

                def tool(name, **arguments):
                    return agent_models.NativeTurn("", dict(id="step", name=name, arguments=arguments)), (30, 8)

                calls = [tool("read_studio_history", selector="Atlas"), tool("list_resources"),
                         tool("use_resource", choice=entry["key"], purpose="Plan", arguments_json='{"departments":[]}'),
                         (agent_models.NativeTurn("Plan saved."), (30, 8))]
                with patch.object(agent_shared, "_catalog", return_value=[(entry, binding)]), \
                     patch.object(agent_local, "now", return_value=1800000000) as clock, \
                     patch.object(agent_models, "complete", side_effect=calls) as provider:
                    self.assertEqual([wake(), wake()], ["ready", "ready"])
                    self.assertEqual(wake(), "waiting" if lost else "ready")
                    if lost:
                        self.assertEqual(wake(), "held")
                    self.assertEqual((wake(), provider.call_count), ("inactive", 3))
                    self.assertFalse(f.delivered)
                    clock.return_value += 86401
                    self.assertEqual((wake(), provider.call_count), ("completed", 4))
                    self.assertEqual((len(set(operations)), len(f.delivered)), (1, 1))

    def test_terminal_mail_decisions_remain_visible_without_repeating_operations(self):
        from studio import agent_apps, agent_shared, model
        entry, binding = agent_shared._offer("calibrate", "Calibration check",
            dict(kind="host", grant="b"*64, host="lab"), server="Lab")
        page = dict(items=[dict(id="forge", revision=1, name="Forge", provider="Lab",
            description="Calibration", enabled=True, permissions=dict(invoke=True))], next=None)

        for stage in ("app", "selection", "report", "unknown"):
            with self.subTest(stage=stage):
                f = self.fresh()
                operations = []

                def send(packet):
                    req = wire._verify(packet["public_key"], b"request", packet)
                    data = req["data"]
                    if req["action"] == "poll" and "groups_after" in data:
                        result = dict(enabled=True, messages=[], private_text=[], contacts=[])
                    elif req["action"] == "resource":
                        operations.append(data["action"])
                        result = dict(state="succeeded", id=7, response=dict(body=f.provider_body))
                    else:
                        return f.send(packet)
                    return wire._signed(f.signer, b"reply", dict(request=agent_store.digest(packet),
                        id=1, state="placed", member=f.scope[2], result=result))

                def wake():
                    return agent_arrival_mail.idle(Agent(f.agent.path), send, mail_tools=True,
                                                  apps=True, resources=True, distinguish_wait=True)

                def tool(name, **arguments):
                    return agent_models.NativeTurn("", dict(id="step", name=name, arguments=arguments)), (30, 8)

                calls = [tool("search_apps", query="")] if stage == "app" else [
                    tool("read_studio_history", selector="Atlas"), tool("list_resources")]
                if stage in ("report", "unknown"):
                    calls.append(tool("use_resource", choice=entry["key"], purpose="Check", arguments_json="{}"))
                failure = TimeoutError() if stage == "unknown" else model.StepError(
                    "cutoff", usage=(30, 1024), output_limited=True)
                with patch.object(agent_apps.Client, "catalog", return_value=page), \
                     patch.object(agent_shared, "_catalog", return_value=[(entry, binding)]), \
                     patch.object(agent_models, "complete", side_effect=[*calls, failure]) as provider:
                    self.assertEqual([wake() for _ in calls], ["ready"] * len(calls))
                    self.assertEqual(wake(), "unknown" if stage == "unknown" else "failed")
                    expected = "held" if stage == "unknown" else "inactive"
                    self.assertEqual([wake(), wake()], [expected, expected])
                    self.assertEqual(provider.call_count, len(calls) + 1)
                poll = agent_arrival_mail.poll(Agent(f.agent.path), send, operator=True)
                self.assertEqual(poll.get("unfinished_replies", []), [] if stage == "unknown" else [
                    dict(event=f.msg["id"], reason=model.FULL_OUTPUT_LIMIT_REACHED)])
                self.assertEqual(operations, ["host_request", "host_result"] if stage in ("report", "unknown") else [])
                self.assertFalse(f.delivered or f.app_calls)

    def test_app_report_reflection_stays_linked_to_the_guide_after_restart(self):
        from studio import agent_apps, guide_sources
        f = self.fresh()
        app = dict(id="lab", revision=1, native=False, name="Lab", provider="Lab")
        tool = dict(name="status", title="Status", description="Calibration", present=True,
                    version="b"*64, approval="a"*64, inputSchema=dict(type="object", properties={}))
        hit = dict(app, kind="operation", id="hit", app=app["id"], enabled=True, usable=True,
                   operation=tool["name"], version=tool["version"], title=tool["title"], description=tool["description"])
        calls = iter([("local_recall", dict(query="", cursor="", open=["guide:sdk"])),
                      ("search_apps", dict(query="calibration")),
                      ("select_app_operation", dict(choice="inspect:1", query="")),
                      ("call_app", dict(arguments_json="{}"))])
        tip = "Resolve a discovery hit to inspect its input schema."
        def choose(payload, functions):
            if call := next(calls, None):
                return "", [call]
            self.assertIn(f.provider_body, str(payload))
            return "Checked.", [self.reflection(f, functions, "SDK discovery", tip)]
        packets = self.complete(f, choose)
        def cold():
            return Agent(f.agent.path)
        with patch.object(agent_apps.Client, "discover", return_value=dict(items=[hit], next=None)), \
             patch.object(agent_apps.Client, "resolve", return_value=(app, tool)):
            states = [agent_arrival_mail.idle(cold(), f.send, mail_tools=True, apps=True) for _ in range(5)]
        self.assertEqual(states, ["ready"]*4 + ["completed"])
        self.assertEqual((len(packets), len(f.app_calls), len(f.delivered)), (5, 1, 1))
        self.assertIn("client.apps.resolve(hit)", str(packets[1]))
        lesson, = cold().reflections()
        self.assertEqual(lesson["insight"], tip)
        self.assertIn("studio_app", lesson["provenance"])
        def reopen():
            return cold().open_observations(["reflection:" + lesson["id"]])["items"]
        original, = reopen()
        with patch.object(guide_sources, "reference", return_value="Revised guide."):
            self.assertFalse(cold().reflections())
            self.assertFalse(reopen())
        self.assertEqual(cold().reflections(), [lesson])
        self.assertEqual(reopen(), [original])
        self.assertIn(dict(id="guide:sdk", relation="source"), original["links"])

        # A repeat lookup after another local read uses that selecting decision's
        # own words, local outcome and already matched app pointer.
        f.delivered.clear()
        f.msg = dict(f.msg, id=27, source="d"*64, observation=dict(f.msg["observation"], at=1800000027))
        f.rows.append(f.event(27, "message", "dm:worker", "owner", "Owner", "Rae", f.question,
                              event_subject="Calibration"))
        prior = "I will check the calibration app."

        def repeat(payload, functions):
            if len(replayed) == 1:
                return "", [("local_recall", dict(query="", cursor="", open=["guide:sdk"]))]
            if len(replayed) == 2:
                return prior, [("search_apps", dict(query="calibration")), ("write_notepad", dict(text="Private draft."))]
            return "Checked the listing.", []

        replayed = self.complete(f, repeat)
        with patch.object(agent_apps.Client, "discover", return_value=dict(items=[hit], next=None)):
            self.assertEqual([agent_arrival_mail.idle(cold(), f.send, mail_tools=True, apps=True)
                              for _ in range(3)], ["ready", "ready", "completed"])
        menu = json.loads(replayed[-1]["messages"][-1]["content"])
        self.assertTrue(menu["choices"]["inspect:1"]["used_before"])
        self.assertEqual(menu["previous_action_text"]["text"], prior)
        self.assertEqual(local_status(menu["previous_local_results"]), dict(write_notepad=dict(ok=True)))
        self.assertEqual(len(f.app_calls), 1)
        self.assertNotIn(prior, str(f.requests))
        self.assertNotIn("Private draft.", str(f.requests))

    def test_owner_local_recall_is_a_real_native_tool_not_text_dialect(self):
        f=self.fresh()
        f.msg['body']='What did the Juniper warehouse report?'
        f.rows[-1]['text']=f.msg['body']
        source=attention.qualify('studio_chat',2,f.scope,f.rows[1])
        seen=[]
        def choose(payload,functions):
            seen.append(payload)
            if len(seen)==1:
                self.assertIn('local_recall',functions)
                return 'I will check the warehouse note.',[('local_recall',dict(query='',cursor='',open=[source]))]
            self.assertIn('Juniper warehouse batches are 17.',str(payload))
            self.assertIn('I will check the warehouse note.',str(payload))
            return 'Juniper warehouse batches are 17.',[]
        packets=self.complete(f,choose)
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),'ready')
        self.assertFalse(f.delivered)
        self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
        self.assertEqual(f.delivered[0]['text'],'Juniper warehouse batches are 17.')
        self.assertEqual(len(packets),2)
        self.assertTrue(all('response_format' not in p for p in packets))

    def test_repeated_lookups_keep_earlier_sources_without_replaying_their_contents(self):
        for kind in ('message','handoff','group'):
            with self.subTest(kind=kind):
                f=self.fresh(kind)
                ids=[attention.qualify('studio_chat',i,f.scope,f.rows[i-1]) for i in (2,3,4)]
                lesson='Juniper had seventeen batches in this review.'
                steps=[]
                def choose(payload,functions):
                    steps.append(payload)
                    if len(steps)>1:
                        self.assertEqual('Juniper warehouse batches are 17.' in str(payload),len(steps)==2)
                    if len(steps)<=len(ids):
                        return 'I will check another entry.',[('local_recall',dict(
                            query='',cursor='',open=[ids[len(steps)-1]]))]
                    return 'Review done.',[self.reflection(f,functions,'Juniper',lesson)]
                self.complete(f,choose)
                for _ in ids:
                    self.assertEqual(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True),'ready')
                self.assertIn(agent_arrival_mail.idle(Agent(f.agent.path),f.send,mail_tools=True),('answered','completed'))
                self.assertEqual([row['text'] for row in f.delivered],['Review done.'])
                self.assertIn(lesson,str(Agent(f.agent.path).reflections()))
                f.agent.consume_observations([ids[0]],retain=False)
                self.assertNotIn(lesson,str(Agent(f.agent.path).reflections()))

    def test_native_recall_chain_retains_all_original_source_links_after_restart(self):
        from studio import agent_recall
        cases=(('first',3,0),('middle',3,1),('last',3,2),('unrelated',3,10),
               ('longer',9,4),('before-final',3,0))
        for label,count,cut in cases:
            with self.subTest(case=label):
                f=self.fresh()
                ids=[attention.qualify('studio_chat',i,f.scope,f.rows[i-1]) for i in range(2,14)]
                selected=ids[:count]
                marker='Combined private calibration lesson MAPLE-85631.'
                seen=[];ordinary=[]
                def choose(payload,functions):
                    body=json.loads(payload['messages'][-1]['content'])
                    if ordinary:
                        ordinary.append(body)
                        return 'An unrelated ordinary response.',[]
                    n=len(seen);seen.append(body)
                    if n:
                        self.assertEqual([row['id'] for row in body['local_history']['items']],[selected[n-1]])
                    if n<count:
                        return '',[('local_recall',dict(query='',cursor='',open=[selected[n]]))]
                    return 'I reviewed the selected sources.',[self.reflection(f,functions,'Independent synthesis',marker)]
                packets=self.complete(f,choose)
                for _ in selected:
                    f.agent=Agent(f.agent.path)
                    self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),'ready')
                f.agent=Agent(f.agent.path)
                if label=='before-final':
                    f.agent.consume_observations([ids[cut]],retain=False)
                    self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),'held')
                    self.assertEqual(len(packets),count)
                    self.assertFalse(f.delivered)
                    self.assertFalse(f.agent.reflections('Independent synthesis'))
                    continue
                self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
                self.assertEqual(len(packets),count+1)
                self.assertEqual(len(f.delivered),1)
                lesson,=f.agent.reflections('Independent synthesis')
                with f.agent.store() as db:
                    origins=json.loads(db.execute('SELECT origins FROM agent_insights WHERE id=?',(lesson['id'],)).fetchone()[0])
                    self.assertEqual(set(origins['local_records'])&set(ids),set(selected))
                    self.assertNotIn('Routine unrelated weather',str(origins))  # Exact links, never page text.
                cold=Agent(f.agent.path)
                cold.consume_observations([ids[cut]],retain=False)
                cold=Agent(f.agent.path)
                expected=label=='unrelated'
                self.assertEqual(bool(cold.reflections('Independent synthesis')),expected)
                with cold.store() as db:
                    self.assertEqual(bool(agent_recall.exact_record(db,'reflection:'+lesson['id'],cold)),expected)
                ordinary.append(None)
                goal=cold.goal('Independent synthesis',text='Review the earlier private experience.')
                self.assertEqual(cold.run(goal=goal,route=ROUTE)['state'],'completed')
                self.assertEqual(marker in str(ordinary[-1]),expected)
                self.assertEqual(len(packets),count+2)

    def test_native_recall_chain_preserves_earlier_reflection_identity_on_explicit_forget(self):
        from studio import agent_memory,agent_recall
        for cut in (0,1):
            with self.subTest(cut=cut):
                f=self.fresh()
                # Independent original private reflections are older than the
                # ambient reflection window. Only selected exact pages supply
                # their learned text; the unrelated row shares no parents.
                keys=[];now=1800000000
                for i in range(6):
                    original='Independent private observed datum '+str(i)
                    note=f.agent.remember(original)
                    key=agent_store.digest(['fictional-independent-source',i])
                    keys.append(key)
                    with f.agent.store(write=True) as db:
                        agent_memory._remember(db,key,'personal',dict(topic='Datum '+str(i),
                            insight='Independent retained evidence '+str(i),summary='',importance=2,parents=[],
                            origins={'notes':{note:agent_store.digest(original)}}),now+i)
                selected=['reflection:'+key for key in keys[:3]]
                seen=[];marker='Derived multi-read conclusion SPARROW-8751.'
                def choose(payload,functions):
                    body=json.loads(payload['messages'][-1]['content']);n=len(seen);seen.append(body)
                    if n:
                        self.assertEqual([row['id'] for row in body['local_history']['items']],[selected[n-1]])
                    if n<3:
                        return '',[('local_recall',dict(query='',cursor='',open=[selected[n]]))]
                    return 'I have reviewed the earlier records.',[self.reflection(f,functions,'Cross-source synthesis',marker)]
                packets=self.complete(f,choose)
                for _ in selected:
                    f.agent=Agent(f.agent.path)
                    self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),'ready')
                f.agent=Agent(f.agent.path)
                self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
                learned,=f.agent.reflections('Cross-source synthesis')
                self.assertTrue(set(keys[:3])<=set(learned['parents']))
                self.assertEqual(len(packets),4)
                cold=Agent(f.agent.path)
                self.assertGreaterEqual(cold.forget_reflection(keys[cut]),2)
                cold=Agent(f.agent.path)
                self.assertFalse(cold.reflections('Cross-source synthesis'))
                with cold.store() as db:
                    self.assertIsNone(agent_recall.exact_record(db,'reflection:'+learned['id'],cold))
                    self.assertTrue(agent_recall.exact_record(db,'reflection:'+keys[3],cold))
                self.assertNotIn(marker,str(cold.history('Cross-source synthesis')))

    def test_explicit_native_owner_reflection_survives_unconfirmed_outward_reply(self):
        f=self.fresh();f.drop=True
        packets=self.complete(f,lambda payload,functions:('I considered the calibration.',[
            self.reflection(f,functions,'Marigold controller',f.lesson)]))
        try:
            result=agent_arrival_mail.idle(f.agent,f.send,mail_tools=True)
        except OSError:
            result='unknown'
        self.assertNotEqual(result,'completed')
        self.assertFalse(f.delivered)
        self.assertEqual(len(packets),1)
        self.assertNotIn('response_format',packets[0])
        self.assertIn(f.lesson,str(Agent(f.agent.path).reflections()))

    def test_native_owner_memory_is_independent_of_selected_read(self):
        f=self.fresh()
        source=attention.qualify('studio_chat',2,f.scope,f.rows[1])
        count=[]
        def choose(payload,functions):
            count.append(payload)
            if len(count)==1:
                return '',[('local_recall',dict(query='',cursor='',open=[source])),
                    self.reflection(f,functions,'Marigold controller',f.lesson)]
            return 'I reviewed the original note.',[]
        self.complete(f,choose)
        self.assertEqual(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),'ready')
        self.assertFalse(f.delivered)
        self.assertIn(f.lesson,str(Agent(f.agent.path).reflections()))
        self.assertIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
        with f.agent.store() as db:
            # Both native selector-only and sent text are retired from the
            # delivery ledger; canonical outgoing and learned source remain.
            rows=db.execute("SELECT text,proposed FROM agent_model_runs ORDER BY rowid").fetchall()
            self.assertEqual([r["text"] for r in rows],["",""])
            self.assertIsNone(rows[0]["proposed"])
            alias=json.loads(rows[1]["proposed"])
            self.assertEqual(set(alias),{"own_context","own_reply","mail_compacted"})
            self.assertIs(alias["mail_compacted"],True)
            self.assertTrue(alias["own_reply"]["id"].startswith("studio_chat:"))
        self.assertIn(f.lesson,str(f.agent.reflections()))

    def test_native_owner_reflection_only_does_not_invent_a_reply(self):
        f=self.fresh()
        packets=self.complete(f,lambda payload,functions:('',[
            self.reflection(f,functions,'Marigold controller',f.lesson)]))
        self.assertNotIn(agent_arrival_mail.idle(f.agent,f.send,mail_tools=True),('answered','completed'))
        self.assertFalse(f.delivered)
        self.assertEqual(len(packets),1)
        self.assertIn(f.lesson,str(f.agent.reflections()))
        # A real native reflection is a recorded private choice, not a
        # delivered message or a successful externally answered attempt.
        from studio import agent_inference
        with f.agent.store() as db:
            objective,=db.execute("SELECT objective FROM agent_model_runs").fetchone()
            score,=agent_inference.measurements(db,f.agent.actor,objective)
            self.assertEqual((score["attempts"],score["charges"],score["ranked_attempts"],score["ranked_completed"]),(1,1,0,0))
