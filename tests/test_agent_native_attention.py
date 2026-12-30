"""Natural private attention and optional actual memory without a disposition vector."""
from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from studio import agent_observation_turn as attention, agent_recall
from studio.agent import Agent
from tests import test_agent_native_conversation as native
ROUTE=native.ROUTE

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
        offer=functions['manage_observations']['properties']['discard']['items']['enum']
        self.assertEqual(set(offer),page)  # Context does not authorize another disposition.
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
