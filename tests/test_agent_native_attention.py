"""Natural private attention and optional actual memory without a disposition vector."""
from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from studio import agent_observation_turn as attention, agent_recall
from studio.agent import Agent
from tests import test_agent_native_conversation as native
ROUTE=native.ROUTE

class CompactObservationContract(TestCase):
    def test_all_native_providers_accept_only_current_exact_local_dispositions(self):
        import json
        from studio import agent_iterative, agent_models
        scope=("workspace","reference","actor")
        good=attention.qualify("studio_chat",1,scope,{})
        foreign=attention.qualify("studio_chat",1,("workspace","reference","different-actor"),{})
        self.assertNotEqual(good,foreign)
        choice=agent_iterative.Choice({}, {}, {},0,0,"fixture",local_ids=(good,))
        tools=choice.native_contract()
        self.assertEqual(tools[0]["parameters"]["properties"]["discard"]["items"],{"type":"string"})
        cases=(({"discard":[good],"defer":[]},{"discard":[good]}),
               ({"discard":[],"defer":[good]},{"defer":[good]}),
               ({"discard":[foreign],"defer":[]},{"management_held":True}),
               ({"discard":["unoffered"],"defer":[]},{"management_held":True}),
               ({"discard":[good,good],"defer":[]},{"management_held":True}),
               ({"discard":[good],"defer":[good]},{"management_held":True}),
               ({"discard":[42],"defer":[]},{}))
        message="Independent private consideration."
        for args,expected in cases:
            openai=[dict(type="message",role="assistant",content=[dict(type="output_text",text=message)]),
                     dict(type="function_call",call_id="native-id",name="manage_observations",arguments=json.dumps(args))]
            anthropic=dict(type="message",role="assistant",stop_reason="tool_use",
                content=[dict(type="text",text=message),dict(type="tool_use",id="native-id",
                    name="manage_observations",input=args)])
            llama=dict(choices=[dict(finish_reason="tool_calls",message=dict(role="assistant",content=message,
                tool_calls=[dict(type="function",id="native-id",function=dict(name="manage_observations",
                    arguments=json.dumps(args)))]))])
            for turn in (agent_models._openai_native(openai,tools),
                         agent_models._generated_native(anthropic,"anthropic",tools),
                         agent_models._generated_native(llama,"llama",tools)):
                with self.subTest(args=args,turn=turn):
                    words,selection,_=choice.native_unpack(turn)
                    self.assertEqual(words,message)
                    self.assertEqual(selection,dict(action="answer",next="keep",**expected))


class NativeAttention(TestCase):
    setUp=native.Conversations.setUp
    fresh=native.Conversations.fresh
    complete=native.Conversations.complete
    reflection=native.Conversations.reflection
    def test_local_attention_natural_text_and_optional_reflection_without_disposition(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        thought='I noticed routine weather updates, private ALDER-9142.'
        lesson='The routine weather reports did not require a response.'
        def choose(payload,functions):
            self.assertIn('Routine unrelated weather 3.',str(payload))
            return thought,[self.reflection(f,functions,'Routine weather',lesson)]
        packets=self.complete(f,choose)
        result=f.agent.run()
        self.assertEqual((result['state'],result['text']),('completed',''))
        self.assertEqual(len(packets),1)
        self.assertNotIn('response_format',packets[0])
        self.assertIn(lesson,str(Agent(f.agent.path).reflections()))
        self.assertFalse(f.delivered)
        self.assertEqual(attention.wake(f.agent),'ready')  # later different unseen page remains eligible
        # Actual local thought stays private: no invented outgoing report and
        # no raw attention text in the portable transfer archive.
        with f.agent.store() as db:
            self.assertEqual(tuple(db.execute('SELECT state,result FROM goals WHERE id=?',(result['goal'],)).fetchone()),('completed',''))
            original=db.execute('SELECT value FROM checkpoints WHERE goal=?',(result['goal'],)).fetchall()
            self.assertNotIn('Local consideration complete.',str([r[0] for r in original]))
            request,=db.execute('SELECT request_id FROM agent_model_runs WHERE text=?',(thought,)).fetchone()
            own=agent_recall.exact_record(db,'model:'+request,f.agent,current_work=True)
            self.assertEqual(own['audience'],'agent_private')
            self.assertIn(thought,own['text'])
        with TemporaryDirectory() as folder:
            archive=Path(folder)/'copy.json';f.agent.export(archive)
            exported=archive.read_text()
            self.assertNotIn(thought,exported)
            self.assertNotIn('Local consideration complete.',exported)

    def test_chat_attention_uses_same_private_context_without_widening_selected_page(self):
        import json
        from tests.received_speech_fixture import received,SPEECH
        f=self.fresh()
        call=received(f.agent)
        prompts=[]
        def choose(payload,functions):
            prompts.append((json.loads(payload['messages'][-1]['content']),functions))
            return 'I considered the available context privately.',[]
        packets=self.complete(f,choose)
        ordinary=f.agent.goal('An independent worksheet',text='Review the available evidence.')
        self.assertEqual(f.agent.run(goal=ordinary,route=ROUTE)['state'],'completed')
        old=[row for row in prompts[-1][0]['your_memory']['recent_observations'] if row['id']==call]
        self.assertEqual(len(old),1)
        self.assertIn(SPEECH,str(old[0]))
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        result=f.agent.run()
        self.assertEqual((result['state'],result['text']),('completed',''))
        packet,functions=prompts[-1]
        page={row['id'] for row in packet['local_observations']}
        self.assertEqual({row['source'] for row in packet['local_observations']},{'studio_chat'})
        self.assertEqual(functions['manage_observations']['properties']['discard']['items'],{'type':'string'})
        # Exact current source IDs are in the packet, not repeated in a schema.
        self.assertEqual(set(attention.managed_ids(page,list(page),[])[0]),page)
        with self.assertRaises(ValueError):
            attention.managed_ids(page,[call],[])
        recent=packet['your_memory']['recent_observations']
        self.assertTrue(page.isdisjoint(row['id'] for row in recent))
        selected=[row for row in recent if row['id']==call]
        self.assertEqual(selected,old)  # same identity, recorded source, speaker, audience and text
        # A reminder may refer to the exact selected page, but not duplicate its body.
        for card in packet['your_memory']['reminders']:
            if card.get('source_id') in page and card.get('kind')=='observation':
                self.assertNotIn('thought',card)
            self.assertTrue(page.isdisjoint(item['id'] for item in card.get('sources',())))
        self.assertTrue(f.agent.open_observations([call])['items'][0]['pending'])
        self.assertEqual(len(packets),2)
        self.assertFalse(f.delivered)
        # An explicitly discarded cross-channel source is ineligible on the next
        # attention turn just as it is for ordinary work or conversation.
        f.agent.consume_observations([call],retain=False)
        self.assertEqual(attention.wake(f.agent),'ready')
        self.assertEqual(f.agent.run()['state'],'completed')
        self.assertNotIn(SPEECH,str(prompts[-1][0]))
        self.assertFalse(f.agent.open_observations([call])['items'])
        self.assertEqual(len(packets),3)

    def test_native_study_management_and_resource_use_same_private_context(self):
        import json
        from studio import agent_inference as ai, agent_resource_turn, agent_peer_choice, agent_placement
        from studio.agent_store import database, digest, encode
        from studio.client_expenses import objective_id
        root=Path(self.enterContext(TemporaryDirectory()))
        agent=Agent.create(root/'worker','Rae')
        with agent.store(write=True) as db:
            ai.grant(db,agent.actor,route=ROUTE,private=True,calls=8)
        note='My private calibration technique is ALDER-1749.'
        key=agent.remember(note)
        agent.memory(enabled=True,core=[key])
        words=['I tested the independent method. MAPLE-86479.',
               'I considered the current appearance. ORCHID-7132.',
               'I will keep the existing study for now.', '',
               'I can consider only my own new observations.', 'I considered the current evidence.']
        recorded=[]
        entry=dict(key='capacity',kind='host',method='capacity',description='Check current capacity')
        def choose(payload,functions):
            recorded.append((json.loads(payload['messages'][-1]['content']),functions))
            i=len(recorded)-1
            calls=[('use_resource',dict(choice='capacity',purpose='Read capacity',arguments_json='{}'))] if i==3 else []
            return words[i],calls
        packets=self.complete(None,choose)
        study=agent_peer_choice._Options({'wait':None},{},{},0,0,digest('study'))
        review=agent_placement._AppearanceReview({'defer':None},{},{},0,0,digest('appearance'))
        operation=agent_resource_turn._Use({'capacity':entry},{},{},0,0,digest(entry))
        def run(i,offer,*,worker=agent):
            with database(worker.path,detached=True) as db:
                return ai.infer(db,worker.actor,encode(dict(subject='Current decision')),objective=objective_id('Current decision'),
                    request_id='native-private-context:'+str(i),now=1800000000+i,route=ROUTE,context='private',
                    personal=offer)
        replies=[run(i,offer) for i,offer in enumerate((study,review,study,operation))]
        self.assertEqual([r['state'] for r in replies],['completed']*4)
        self.assertEqual([r['text'] for r in replies[:3]],words[:3])
        for i in (1,2,3):
            body,functions=recorded[i]
            previous='model:native-private-context:'+str(i-1)
            self.assertIn('your_memory',body)
            rows=[row for row in body['your_memory']['recent_observations'] if row['id']==previous]
            self.assertEqual(len(rows),1)
            self.assertEqual((rows[0]['source_kind'],rows[0]['audience']),('authored_text','agent_private'))
            self.assertIn(words[i-1],rows[0]['text'])
            self.assertEqual(str(body).count(words[i-1]),1)
            self.assertIn(note,str(body))
            self.assertEqual(set(functions),{'remember_reflection','write_notepad','local_file',('review_appearance','study_operation','use_resource')[i-1]})
        self.assertEqual(replies[1]['proposal'],dict(action='defer',text=''))
        self.assertEqual(replies[2]['proposal'],dict(action='wait'))
        # Same private cognition does not add any field to the actual operation.
        self.assertEqual(replies[3]['proposal'],dict(action='use',entry=entry,purpose='Read capacity',arguments={}))
        self.assertEqual(len(packets),4)
        with agent.store() as db:
            rows=list(agent_recall._model_observations(db,agent))
            self.assertEqual({row[4][-1] for row in rows},set(words[:3]))
        # A separate actor on the same approved model route cannot inherit the
        # first actor's observations, even for the same decision subject.
        other=Agent.create(root/'another-worker','Lin')
        with other.store(write=True) as db:
            ai.grant(db,other.actor,route=ROUTE,private=True,calls=2)
        other.memory(enabled=True)
        self.assertEqual(run(4,study,worker=other)['state'],'completed')
        self.assertNotIn(note,str(recorded[4][0]))
        self.assertTrue(all(value not in str(recorded[4][0]) for value in words[:3]))
        # Explicit note withdrawal retires current source eligibility, not the
        # original paid record; a new decision does not revive that context.
        from studio.agent_connector import Binding
        agent._binding=Binding('fictional-offline-workspace',agent.actor,agent.identity,1)
        share=agent.share('memory',key)
        self.assertFalse(Agent(agent.path).withdraw(share))
        self.assertEqual(run(5,study)['state'],'completed')
        self.assertNotIn(note,str(recorded[5][0]))
        self.assertTrue(all(value not in str(recorded[5][0]) for value in words[:3]))
        self.assertEqual(len(packets),6)
        with agent.store() as db:
            self.assertEqual(ai.receipt(db,agent.actor,'native-private-context:0')['text'],words[0])

    def test_standalone_native_replacement_learns_once_without_blocking_its_own_review(self):
        import json
        from studio import agent_inference as ai,agent_memory,agent_placement,agent_store
        from studio.client_expenses import objective_id
        root=Path(self.enterContext(TemporaryDirectory()))
        worker=Agent.create(root/'worker','Rae')
        with worker.store(write=True) as db:
            ai.grant(db,worker.actor,route=ROUTE,private=True,calls=4)
        worker.memory(enabled=True)
        first='My prior calibration approach.';second='My revised calibration approach.'
        seen=[];actual='Exact approved review note.'
        def choose(payload,functions):
            body=json.loads(payload['messages'][-1]['content']);seen.append(body)
            n=len(seen)
            note=self.reflection(None,functions,'Calibration',first if n==1 else second)
            if n==2:
                card=next(row for row in body['your_memory']['reminders'] if row.get('thought')==first)
                note[1]['replaces']=card['number']
            return 'Actual private words '+str(n),[note,('review_appearance',dict(choice='defer',text=actual))]
        packets=self.complete(None,choose)
        for n in range(2):
            offer=agent_placement._AppearanceReview({'defer':None},{},{},0,0,agent_store.digest('review'))
            key='standalone-review:'+str(n)
            with agent_store.database(worker.path,detached=True) as db:
                reply=ai.infer(db,worker.actor,agent_store.encode(dict(subject='Calibration')),
                    objective=objective_id('Calibration'),request_id=key,now=1800000000+n,route=ROUTE,
                    context='private',personal=offer,bind_context=True)
            self.assertEqual((reply['state'],reply['text']),('completed','Actual private words '+str(n+1)))
            self.assertEqual(reply['proposal'],dict(action='defer',text=actual))
            worker=Agent(worker.path)
            # This is the actual local pending context gate used before
            # placement/appearance and initiative operations, not a new one.
            with worker.store() as db:
                self.assertTrue(agent_memory.pending_context_current(db,key))
        with worker.store() as db:
            self.assertEqual([tuple(row) for row in db.execute('SELECT insight,revised,uses FROM agent_insights ORDER BY rowid')],
                             [(first,1,0),(second,0,0)])
            self.assertEqual(len(list(agent_recall._model_observations(db,worker))),2)
        self.assertEqual(len(packets),2)

    def test_native_reminder_replacement_settles_once_after_local_disposition(self):
        import json
        from studio import agent_messages
        for retain,interrupted in ((True,False),(False,False),(True,True)):
            with self.subTest(retain=retain,interrupted=interrupted):
                f=self.fresh()
                first='Routine weather should be checked before any conclusions.'
                second='Routine weather changes should be compared.'
                # Keep the original source independent of a future observation.
                with f.agent.store() as db:
                    prior=attention.observations(db,f.agent,['studio_chat'],limit=128)
                keep=attention.qualify('studio_chat',3,f.scope,f.rows[2])
                f.agent.consume_observations([row['id'] for row in prior if row['id']!=keep],retain=False)
                f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                            observation_sources=['studio_chat'],observation_wake=True))
                seen=[];new=None
                def choose(payload,functions):
                    body=json.loads(payload['messages'][-1]['content']);seen.append(body)
                    action=self.reflection(f,functions,'Routine weather',first if len(seen)==1 else second)
                    if len(seen)==2:
                        card=next(row for row in body['your_memory']['reminders'] if row.get('thought')==first)
                        action[1]['replaces']=card['number']
                        if not retain:
                            return '',[('manage_observations',dict(discard=[new],defer=[])),action]
                    return '',[action]
                packets=self.complete(f,choose)
                self.assertEqual(attention.wake(f.agent),'ready')
                original=f.agent.run()
                self.assertEqual((original['state'],original['text']),('completed',''))
                row=f.event(27,'message','dm:worker','owner','Owner','Daily note','Routine weather new independent report.')
                f.rows.append(row)
                self.assertEqual(agent_messages.catch_up(f.agent,f.send),'caught_up')
                new=attention.qualify('studio_chat',27,f.scope,row)
                self.assertEqual(attention.wake(f.agent),'ready')
                cold=Agent(f.agent.path)
                if interrupted:
                    from studio import agent_iterative
                    from unittest.mock import patch
                    with patch.object(agent_iterative.Iterative,'_commit',side_effect=RuntimeError('Lost local checkpoint')):
                        with self.assertRaisesRegex(RuntimeError,'Lost local checkpoint'):
                            cold.run()
                    self.assertEqual(len(packets),2)
                    with cold.store() as db:
                        self.assertEqual([tuple(r) for r in db.execute('SELECT insight,revised,uses FROM agent_insights ORDER BY rowid')],[(first,0,0)])
                    cold.consume_observations([new],retain=False)
                    cold=Agent(f.agent.path)
                    with cold.store() as db:
                        self.assertEqual([tuple(r) for r in db.execute('SELECT insight,revised,uses FROM agent_insights ORDER BY rowid')],[(first,0,0)])
                    self.assertFalse(f.delivered)
                    continue
                result=cold.run()
                self.assertEqual((result['state'],result['text']),('completed',''))
                self.assertEqual(cold.run(goal=result['goal']),result)
                self.assertEqual(len(packets),2)
                self.assertFalse(f.delivered)
                with cold.store() as db:
                    self.assertEqual([tuple(r) for r in db.execute('SELECT insight,revised,uses FROM agent_insights ORDER BY rowid')],
                        [(first,1,0),(second,0,0)] if retain else [(first,0,0)])
                    self.assertFalse(db.execute('SELECT 1 FROM agent_pending_insights').fetchone())
                self.assertEqual(bool(cold.open_observations([new])['items']),retain)

    def test_native_explicit_delivery_cue_settles_once_without_inventing_text(self):
        import json
        from studio import agent_memory,agent_local
        for discard in (False,True):
            with self.subTest(discard=discard):
                f=self.fresh()
                f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                            observation_sources=['studio_chat'],observation_wake=True))
                def choose(payload,functions):
                    body=json.loads(payload['messages'][-1]['content'])
                    action=self.reflection(f,functions,'','')
                    action[1].update(feeling='curious',performance=dict(speaking=['warm smile'],
                                    listening=['attentive'],expressivity=.6))
                    # A genuine no-prose local consideration explicitly
                    # manages the current page, with or without discard.
                    calls=[action,('manage_observations',dict(
                        discard=[body['local_observations'][0]['id']] if discard else [],defer=[]))]
                    return '',calls
                packets=self.complete(f,choose)
                self.assertEqual(attention.wake(f.agent),'ready')
                result=f.agent.run()
                self.assertEqual((result['state'],result['text']),('completed',''))
                cold=Agent(f.agent.path)
                self.assertEqual(cold.run(goal=result['goal']),result)
                with cold.store() as db:
                    self.assertEqual(agent_memory.recent_mood(db,agent_local.now())['feeling'],'curious')
                    self.assertEqual(agent_memory.performance(db),dict(speaking='warm smile',listening='attentive',expressivity=.6))
                    run,=db.execute('SELECT rowid FROM agent_model_runs').fetchone()
                    self.assertEqual(db.execute('SELECT turn FROM agent_delivery_style').fetchone()[0],run)
                    self.assertEqual(db.execute('SELECT turn FROM agent_performance_style').fetchone()[0],run)
                self.assertFalse(cold.reflections())
                self.assertFalse(f.delivered)
                self.assertEqual(len(packets),1)

    def test_native_local_attention_can_recall_within_original_allowance(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        source=attention.qualify('studio_chat',2,f.scope,f.rows[1])
        seen=[]
        def choose(payload,functions):
            seen.append(payload)
            if len(seen)==1:
                return 'I should reread the warehouse report.',[('local_recall',dict(query='',cursor='',open=[source]))]
            self.assertIn('Juniper warehouse batches are 17.',str(payload))
            self.assertIn('I should reread the warehouse report.',str(payload))
            return 'I recalled the warehouse evidence privately.',[]
        packets=self.complete(f,choose)
        self.assertEqual(f.agent.run(steps=1)['state'],'ready')
        self.assertEqual(len(packets),1)
        self.assertEqual(Agent(f.agent.path).run()['state'],'completed')
        self.assertEqual(len(packets),2)
        self.assertFalse(f.delivered)

    def test_native_discard_is_explicit_and_never_resurrects_owned_thought(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        seen=[]
        thought='The discarded private weather item is CEDAR-30417.'
        def choose(payload,functions):
            import json
            packet=json.loads(payload['messages'][-1]['content'])
            seen.extend(r['id'] for r in packet['local_observations'])
            return thought,[('manage_observations',dict(discard=[seen[0]],defer=[])),
                            self.reflection(f,functions,'Routine weather','Learned from the explicitly discarded source.')]
        self.complete(f,choose)
        self.assertEqual(f.agent.run()['state'],'completed')
        cold=Agent(f.agent.path)
        self.assertFalse(cold.open_observations([seen[0]])['items'])
        self.assertEqual(len(cold.open_observations(seen[1:])['items']),len(seen)-1)
        self.assertNotIn('Learned from the explicitly discarded source.',str(cold.reflections()))
        with cold.store() as db:
            request,=db.execute('SELECT request_id FROM agent_model_runs WHERE text=?',(thought,)).fetchone()
            self.assertIsNone(agent_recall.exact_record(db,'model:'+request,cold,current_work=True))
        self.assertFalse(f.delivered)

    def test_valid_empty_words_local_consideration_completes_without_fabricated_answer(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        pages=[]
        def choose(payload,functions):
            import json
            self.assertIn('manage_observations',functions)
            pages.append([r['id'] for r in json.loads(payload['messages'][-1]['content'])['local_observations']])
            # Explicitly choose no discard, no defer and no external action.
            # The settled native tool call is a valid private consideration.
            return '',[('manage_observations',dict(discard=[],defer=[]))]
        packets=self.complete(f,choose)
        result=f.agent.run()
        self.assertEqual((result['state'],result['text']),('completed',''))
        self.assertEqual(len(packets),1)
        self.assertFalse(f.delivered)
        self.assertFalse(f.agent.reflections())
        records=f.agent.open_observations(pages[0])['items']
        self.assertEqual({r['id'] for r in records},set(pages[0]))
        self.assertTrue(all(not r['pending'] for r in records))
        replay=Agent(f.agent.path).run(goal=result['goal'])
        self.assertEqual((replay['state'],replay['text']),('completed',''))
        self.assertEqual(len(packets),1)
        with f.agent.store() as db:
            self.assertEqual(tuple(db.execute('SELECT state,result FROM goals WHERE id=?',(result['goal'],)).fetchone()),('completed',''))
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!=''").fetchone())
        self.assertFalse(f.delivered)

    def test_empty_provider_response_is_not_a_completed_consideration(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        pages=[]
        def choose(payload,functions):
            import json
            pages.append([r['id'] for r in json.loads(payload['messages'][-1]['content'])['local_observations']])
            return '',[]  # No native operation or actual text: unusable provider turn.
        packets=self.complete(f,choose)
        result=f.agent.run()
        self.assertEqual(result['state'],'failed')
        self.assertEqual(len(packets),1)
        self.assertFalse(f.delivered)
        self.assertTrue(all(r['pending'] for r in f.agent.open_observations(pages[0])['items']))
        with f.agent.store() as db:
            self.assertEqual(db.execute('SELECT result FROM goals WHERE id=?',(result['goal'],)).fetchone()[0],'')

    def test_optional_defer_preserves_pending_sources_without_repeated_wake(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort='low',steps=4,budget_micros=0,
                    observation_sources=['studio_chat'],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),'ready')
        pages=[]
        def choose(payload,functions):
            import json
            page=[r['id'] for r in json.loads(payload['messages'][-1]['content'])['local_observations']]
            pages.append(page)
            return '',[('manage_observations',dict(discard=[],defer=page))]
        self.complete(f,choose)
        self.assertEqual(f.agent.run()['state'],'completed')
        self.assertEqual(attention.wake(f.agent),'ready')
        self.assertEqual(f.agent.run()['state'],'completed')
        self.assertTrue(set(pages[0]).isdisjoint(pages[1]))
        self.assertEqual(attention.wake(f.agent),'idle')
        self.assertTrue(all(r['pending'] for r in f.agent.open_observations(pages[0])['items']))

    def test_optional_defer_and_remember_can_accompany_actual_recall(self):
        f=self.fresh()
        f.agent.continuation(dict(route=ROUTE,effort="low",steps=4,budget_micros=0,
                    observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(f.agent),"ready")
        source=attention.qualify("studio_chat",2,f.scope,f.rows[1]);pages=[]
        lesson="Keep the observed weather context while reopening the warehouse report."
        def choose(payload,functions):
            import json
            packet=json.loads(payload["messages"][-1]["content"])
            pages.append(packet["local_observations"])
            if len(pages)==1:
                return "I will revisit the warehouse source.",[
                    ("local_recall",dict(query="",cursor="",open=[source])),
                    ("manage_observations",dict(discard=[],defer=[pages[0][0]["id"]])),
                    self.reflection(f,functions,"Weather context",lesson)]
            self.assertIn("Juniper warehouse batches are 17.",str(payload))
            self.assertIn("I will revisit the warehouse source.",str(payload))
            return "I have read the earlier warehouse report.",[]
        self.complete(f,choose)
        self.assertEqual(f.agent.run(steps=1)["state"],"ready")
        self.assertIn(lesson,str(f.agent.reflections()))
        self.assertTrue(f.agent.open_observations([pages[0][0]["id"]])["items"][0]["pending"])
        self.assertEqual(Agent(f.agent.path).run()["state"],"completed")
        self.assertEqual(len(pages),2)
        self.assertFalse(f.delivered)
