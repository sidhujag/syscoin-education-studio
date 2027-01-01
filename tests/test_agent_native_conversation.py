"""Natural provider responses across signed communication and private attention."""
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

    def test_short_owner_mail_keeps_full_menu_and_prices_the_entire_request(self):
        from studio import agent_inference as ai, cloud_usage
        f = self.fresh(memory=False)
        f.msg.update(body="Which batch was tested?", recipient_rank="coordinator", reply_card="b"*64)
        f.rows[-1]["text"] = f.msg["body"]
        route = "openai:quick"
        self.enterContext(patch.dict("os.environ", TEST_MAIL_MODEL="synthetic-local-fixture-only"))
        f.model.side_effect = None
        f.model.return_value = agent_models.NativeTurn("Amber."), cloud_usage.Usage((32,11), {}, cost_micros=40)

        def wake():
            return agent_arrival_mail.run_one(Agent(f.agent.path), f.send, mail_tools=True, apps=True)["state"]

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
        self.assertEqual(wake(), "delivered")
        self.assertEqual(wake(), "idle")
        f.model.assert_called_once()
        self.assertEqual(len(f.delivered), 1)
        _, prompt = f.model.call_args.args
        options = f.model.call_args.kwargs
        tools = options["functions"]
        self.assertEqual({t["name"] for t in tools}, {"read_worklog", "read_task", "read_studio_history",
                         "search_conversations", "read_conversation", "search_apps", "read_app_updates", "reply_card"})
        self.assertTrue(all(t["strict"] for t in tools))
        for term in ("local_checks", "local_uses", "contested", "untrusted", "private notes"):
            self.assertIn(term, options["instructions"])
        payload = json.dumps([prompt, options["instructions"], tools], ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(options["limit"], 1024)
        with f.agent.store() as db:
            row, = db.execute("SELECT reserve,cost FROM agent_model_runs")
        # Retain the original allowance ceiling. Future reductions are welcome.
        self.assertLessEqual(row["reserve"], 134)
        self.assertEqual(row["cost"], 40)
        self.assertEqual(row["reserve"], ((len(payload.encode()) + 512 + 1024) * 20 + 999) // 1000)

    def test_card_guidance_names_the_wire_fields_even_for_action_only_replies(self):
        from studio.agent_mail_context import _Mail
        offer = _Mail(methods={"task": True, "worklog": True}, peers={}, preferences={},
                      practice=0, lines=0, pin="fixture", card="a"*64)
        descriptions = {t["name"]: t["description"] for t in offer.native_contract()}
        # A JSON string bypasses provider-side verification of its inner keys.
        card = descriptions["reply_card"]
        self.assertRegex(card, r"(?i)required.*title.*text.*data")
        for prefix in ("peer:", "project:"):
            self.assertIn(prefix, descriptions["read_worklog"])
            self.assertIn("task:" + prefix, descriptions["read_task"])
        for data in ([4,1,3,2], {"columns":["City","Total"],"rows":[["Madrid",3]]}, {}):
            body = dict(title="Forecast", text="", data=data)
            if not data:
                schema = dict(type="object", properties={}, required=[], additionalProperties=False)
                body["actions"] = [dict(id="details", label="More", inputSchema=schema)]
            turn = agent_models.NativeTurn("", dict(name="reply_card", arguments=dict(card_json=json.dumps(body))))
            self.assertEqual(offer.native_unpack(turn)[1]["attachment"], body)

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
