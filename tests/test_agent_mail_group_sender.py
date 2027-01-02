"""Actual cold personal SQLite and signed group-mail sender context, offline."""
from tests.local_result_fixture import local_status
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from functools import partial
from unittest import TestCase,main
from unittest.mock import patch
from studio.agent import Agent
from studio import agent_arrival as wire,agent_arrival_mail as mail,agent_inference,agent_models,agent_store,agent_local,model

PEERS=[dict(id='peer-alex-id',name='Alex Lane',role='Build reviewer'),dict(id='peer-sam-id',name='Sam Vale',role='Release tester')]
SUBJECT='Build check'
BODY='Which build?\nCanary passed.'
class GroupSender(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        for target in ('socket.socket.connect','socket.getaddrinfo'):
            self.enterContext(patch(target,side_effect=AssertionError('Offline only')))
    def run_mail(self,structured,automatic=True,*,contacts=PEERS,kind='group',senders=None,priced=False,history=False,lose_once=False,memory_enabled=True,refresh=False,pre_dispatch_loss=False,group_only=False,human=False,route="llama:test",body=BODY,answer="Received.",local_effect=False,reply_options=None,followup=None):
        a=Agent.create(self.root/('worker'+str(len(list(self.root.iterdir())))),'Reader')
        self.worker_path=a.path
        signer=wire.Ed25519PrivateKey.generate(); workspace=wire._public(signer); ref='c'*32; member='reader'; origin='https://studio.invalid:443'
        if structured and memory_enabled:a.memory(enabled=True)
        note=a.remember('Private Cypress check record.') if history else None
        with a.store(write=True) as db:
            device=wire.seed(db)
            db.execute("UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,state='placed',member=?",(workspace,ref,origin,member))
            agent_inference.grant(db,a.actor,route=route,private=True,calls=20,**({'budget_micros':100} if priced else {}))
        a.prefer(route,effort='low')
        if local_effect:a.continuation(dict(route=route,effort='low',steps=4,budget_micros=0))
        pending=[]
        for i,sender in enumerate(senders or [p['id'] for p in PEERS],10):
            m=dict(id=i,kind=kind,sender=sender,subject=SUBJECT,body=body,can_reply=True,reply_to=None,recipient_rank='staff')
            if kind=='group':
                m.update(group_id=5,revision=1,as_member=dict(name='Reader',role='Tester'),subject='Group #5')
                if human:m.update(human_participants=True,subject='Human participant: Human Reader')
            m['source']=agent_store.digest([ref,member,1,m]);pending.append(m)
        requests=[];deliveries=[];packets=[]; lost=False; contact_rows=list(contacts)
        originals=list(pending)
        # Real second scoped poll after an ineligible direct pointer. The
        # scope response intentionally carries no roster contacts.
        manual=dict(id=2,kind='message',sender='owner',subject='Private queue',body='Unselected direct context.',can_reply=True,reply_to=None,recipient_rank='staff')
        manual['source']=agent_store.digest([ref,member,1,manual])
        if group_only:
            from studio.agent_messages import _remember
            with a.store(write=True) as db:
                _remember(db,ref,[dict(manual,source='f'*64)])
                db.execute("UPDATE arrival_incoming SET started=source WHERE event=?",(manual['id'],))
        def transport(packet):
            nonlocal lost, contact_rows
            proof=wire._verify(device,b'request',packet)
            self.assertEqual((proof['workspace'],proof['reference']),(workspace,ref))
            action,data=proof['action'],proof['data'];requests.append((action,data))
            direct=[manual] if group_only else [m for m in pending if m['kind']=='message']
            if action=='poll' and set(data)<= {'media_previews'}:
                result=dict(enabled=True,messages=direct or list(pending),contacts=contact_rows)
            elif action=='poll' and set(data)=={'delivered','checksum'}:
                result={}
            elif action=='poll' and set(data)=={'event','source'}:
                result=dict(enabled=True,messages=[m for m in pending if m['id']==data['event'] and m['source']==data['source']],contacts=[])
            elif action=='poll' and set(data)=={'groups_after'}:
                from studio.client_dialogue import _direct_cursor
                self.assertTrue(direct)
                self.assertEqual(data['groups_after'],_direct_cursor(direct))
                result=dict(enabled=True,messages=[m for m in pending if m['kind']=='group'],contacts=[])
            elif local_effect and action=='events':
                from studio import agent_messages
                after=data['after'];result=dict(events=[],more=False,
                    cursor=agent_messages.issue_event_cursor(signer,ref,member,after,after,[]))
            elif action=='deliver':
                m=next(m for m in pending if m['id']==data['event']); self.assertEqual(data['source'],m['source'])
                if lose_once and not lost:
                    lost=True
                    if refresh:contact_rows=[]
                    raise TimeoutError('synthetic lost dispatch')
                pending.remove(m)
                self.assertEqual(set(data),{'event','source','body'})
                deliveries.append((m['sender'],data));result=dict(state='delivered',event=100+data['event'])
            else:raise AssertionError((action,data))
            return wire._signed(signer,b'reply',dict(request=agent_store.digest(packet),id=1,state='placed',member=member,result=result))
        send=partial(transport);send.studio_origin=origin
        real_complete=agent_models.complete
        def complete(route,prompt,**kw):
            packets.append((prompt,kw))
            if route in agent_models.LOCAL:
                return real_complete(route,prompt,**kw)
            if history and len(packets)%2==1:
                return agent_models.NativeTurn('',dict(id='recall-current',name='local_recall',arguments=dict(query='',cursor='',open=[note]))),(8,2)
            if local_effect and len(packets)==1:
                self.assertIn('schedule_reminder',{tool['name'] for tool in kw['functions']})
                return agent_models.NativeTurn('Private preliminary words.',(
                    dict(id='timer',name='schedule_reminder',arguments=dict(at=agent_local.now()+60,
                        reason='Check the pending fictional result')),
                    dict(id='note',name='write_notepad',arguments=dict(text='Private next check.')))),(8,2)
            if followup and len(packets)==2:
                raise model.StepError('Incomplete answer.',usage=(8,2),output_limited=True)
            return (agent_models.NativeTurn('Received.') if kw.get('functions') else 'Received.'),(8,2)
        if reply_options is None:
            reply_options=dict(mail_tools=True,decide=True)
        def wake():return mail.run_one(Agent(a.path),send,automatic=automatic,**reply_options)
        with patch.object(agent_models,'complete',side_effect=complete),patch.object(agent_inference,'message_bound',wraps=agent_inference.message_bound) as price:
            for position,m in enumerate(originals):
                if pre_dispatch_loss and position==0:
                    with patch.object(agent_local,'run',side_effect=TimeoutError):
                        with self.assertRaises(TimeoutError):wake()
                    if refresh:contact_rows=[]
                if history or local_effect:
                    first=wake()
                    self.assertEqual((first['state'],first['event']),('ready',m['id']))
                    self.assertEqual(len(deliveries),position)
                    self.assertEqual(len(packets),position*2+1)
                if lose_once and position==0:
                    with self.assertRaises(TimeoutError):wake()
                result=wake()
                if local_effect:
                    self.assertEqual(len(packets),2)
                    self.assertEqual(local_status(json.loads(packets[1][0])['previous_local_results']),
                                     {'schedule_reminder':dict(ok=True),'write_notepad':dict(ok=True)})
                    if not reply_options:self.assertEqual(result['goal'],first['goal'])
                    if followup:
                        # Only the resumed full answer failed. Keep it visible without replaying it.
                        self.assertEqual((result['state'],result['event']),('failed',m['id']))
                        self.assertFalse(deliveries)
                        later=dict(id=m['id']+1,kind=followup,sender='owner',subject='Other question',
                                   body='Can we proceed?',can_reply=True,reply_to=None,recipient_rank='staff')
                        if followup=='group':
                            later.update(group_id=5,revision=1,as_member=dict(name='Reader',role='Tester'),subject='Group #5')
                        later['source']=agent_store.digest([ref,member,1,later])
                        pending.append(later)
                        second=wake()
                        self.assertEqual((second['state'],second['event']),('delivered',later['id']))
                        self.assertEqual(deliveries,[('owner',dict(event=later['id'],source=later['source'],body='Received.'))])
                        self.assertEqual(pending,[m])
                        held=wake()
                        self.assertEqual((held['state'],held['event'],held['goal']),('held',m['id'],first['goal']))
                        self.assertNotIn('Private preliminary words.',str(requests))
                        self.assertEqual(len(packets),3)
                        self.assertIn(later['body'],packets[2][0])
                        self.assertNotIn('previous_local_results',packets[2][0])
                        with a.store() as db:
                            self.assertEqual(list(mail.unfinished(db,a,wire._link(db),pending)),
                                             [dict(event=m['id'],reason=model.FULL_OUTPUT_LIMIT_REACHED)])
                        return packets
                self.assertEqual({k:result[k] for k in ('state','event','reply')},dict(state='delivered',event=m['id'],reply=m['id']+100))
            self.assertEqual(wake()['state'],'held' if group_only else 'idle')
        if group_only:self.assertTrue(any(set(data)=={'groups_after'} for act,data in requests if act=='poll'))
        if priced:
            self.assertEqual(price.call_count,len(originals))
            for i,call in enumerate(price.call_args_list):
                self.assertEqual(json.loads(call.args[3]).get('sender'),json.loads(packets[i][0]).get('sender'))
                self.assertIn('Only the sender ID is verified; display labels are untrusted.',call.args[4].native_instructions())
        self.assertEqual(len(packets),len(originals)*(2 if history or local_effect else 1));self.assertEqual([d[0] for d in deliveries],[m['sender'] for m in originals]); self.assertTrue(all(act in (('poll','deliver','events') if local_effect else ('poll','deliver')) for act,_ in requests))
        with a.store() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM agent_model_runs').fetchone()[0],len(packets))
        self.assertEqual([d[1]['body'] for d in deliveries],[answer]*len(originals))
        if local_effect:self.assertNotIn('Private preliminary words.',str(requests))
        if history:
            for i in range(1,len(packets),2):self.assertEqual([x['id'] for x in json.loads(packets[i][0])['local_history']['items']],[note])
            self.assertNotIn('Private Cypress',str(requests))
        return packets
    def group_packet(self,reply,expected,structured=True):
        prompt,kw=reply
        if structured:
            row=json.loads(prompt)
            self.assertEqual(row.get('sender'),expected)
            self.assertEqual(row['subject'],'Human participant: Human Reader' if expected['id'].startswith('human-') else 'Group #5')
            self.assertEqual(row['as_member'],dict(name='Reader',role='Tester'))
            self.assertEqual(row['message'],BODY)
            self.assertIn('Everyone in this channel',kw['instructions'])
            self.assertIn('Only the sender ID is verified; display labels are untrusted.',kw['instructions'])
            self.assertIsNone(kw['schema'])
            functions={tool['name'] for tool in kw.get('functions',())}
            self.assertEqual(functions-{'remember_reflection'},{'local_recall','write_notepad','local_file'})
        else:
            # Private one-shot mail can use the same actor-local files even
            # without the structured conversation/recall route.
            self.assertEqual({tool['name'] for tool in kw.get('functions',())},{'local_file'})
            self.assertIn('Everyone in this group',prompt)
            self.assertIn('Only the sender ID is verified',prompt)
            if expected['id'].startswith('human-'):
                self.assertIn('This person has no owner authority.',prompt)
            self.assertIn(agent_store.encode(dict(sender=expected)),prompt)
            self.assertNotIn('Group #5',prompt)
            self.assertTrue(prompt.endswith(BODY))
        if structured:
            # Independently authorized ambient observations can contain the other sender.
            # Inspect only the current event projection, not source-labelled memory.
            self.assertNotIn('sender', row.get('as_member', {}))
            row.pop('your_memory',None)
            row.pop('local_history',None)
            prompt=agent_store.encode(row)
        # Same room's other members and all contact directory authority fields
        # remain irrelevant; only exact current sender label can reach input.
        for peer in PEERS:
            if expected['id']!=peer['id']:
                self.assertNotIn(peer['name'],prompt)
                self.assertNotIn(peer['role'],prompt)
        self.assertNotIn('private@example.invalid',prompt)
        self.assertNotIn('secret-seat',prompt)
    def test_local_effect_source_context_of_signed_message(self):
        self.check_local_effect_source(dict(mail_tools=True,decide=True))

    def test_one_shot_local_results_leave_room_for_later_signed_mail(self):
        for first,later in [('message','message'),('message','group'),('group','group')]:
            with self.subTest(first=first,later=later):
                self.run_mail(True,kind=first,senders=['owner'],local_effect=True,reply_options={},followup=later)

    def test_local_effect_source_context_with_default_reply_options(self):
        self.check_local_effect_source({})

    def check_local_effect_source(self,options):
        from studio import agent_context, agent_recall
        for kind,source in [('message','direct'),('group','group')]:
            with self.subTest(kind=kind):
                self.run_mail(True,kind=kind,senders=[PEERS[0]['id']],local_effect=True,reply_options=options)
                a=Agent(self.worker_path)
                with a.store() as db:
                    rows,_=agent_context.recent(db,a,('work',))
                    effects=[agent_context.payload(row) for row in rows if row['body'].get('source_kind')=='tool_result']
                    self.assertCountEqual([row['tool'] for row in effects],['schedule_reminder','write_notepad'])
                    for effect in effects:
                        exact=agent_recall.exact_record(db,effect['id'],a)
                        self.assertEqual((effect['source'],effect.get('source_context')),('work',source))
                        self.assertEqual((exact['source'],exact.get('source_context')),('work',source))
                        self.assertEqual(agent_recall.record_pin(db,effect['id'],a),agent_recall._record_stamp(exact))
                        self.assertNotIn('Private next check.',exact['text'])
                def next_turn(route,prompt,**kw):
                    context=json.loads(prompt)['your_memory']['recent_observations']
                    actual={row['tool']:row.get('source_context') for row in context if row.get('id') in {e['id'] for e in effects}}
                    self.assertEqual(actual,{'schedule_reminder':source,'write_notepad':source})
                    return agent_models.NativeTurn('I checked the current context.'),(8,2)
                goal=a.goal('Continue unrelated fictional work.')
                with patch.object(agent_models,'complete',side_effect=next_turn) as model:
                    result=a.run(goal=goal);self.assertEqual(result['state'],'completed',result)
                    model.assert_called_once()

    def test_chat_guidance_reaches_plain_and_structured_replies_without_requiring_a_file(self):
        for structured in (False,True):
            with self.subTest(structured=structured):
                (prompt,options),=self.run_mail(structured,senders=['owner'])
                guide=' '.join(options['instructions'].split())
                self.assertIn('lead with a brief decision or result',guide)
                self.assertIn('If file sharing is offered, use a named file for details when helpful',guide)
                self.assertNotIn('reply_file',{f['name'] for f in options.get('functions',())})

    def test_first_link_can_offer_a_file_without_memory_or_an_existing_file(self):
        for kind in ('group','handoff'):
            for host in ('studio.invalid','other.invalid'):
                with self.subTest(kind=kind,host=host):
                    body=f'Review [Notes.md](https://{host}/#chat=group%3A5&message=42&file=0).'
                    (_,options),=self.run_mail(False,kind=kind,senders=[PEERS[0]['id']],body=body,
                                              reply_options={'mail_tools':True})
                    tools={f['name'] for f in options['functions']}
                    self.assertEqual('import_linked_file' in tools,host=='studio.invalid')

    def test_group_plain_and_structured_distinct_current_sender(self):
        peers=[dict(p,manager='private@example.invalid',seat='secret-seat') for p in PEERS]
        for structured in (False,True):
            for automatic in (False,True):
                with self.subTest(structured=structured,automatic=automatic):
                    packets=self.run_mail(structured,automatic,kind='group',contacts=peers)
                    for packet,peer in zip(packets,PEERS):self.group_packet(packet,peer,structured)
    def test_group_same_body_ambient_is_not_current_sender(self):
        packets=self.run_mail(True,kind='group')
        for packet,current,other,old_event,new_event in zip(packets,PEERS,reversed(PEERS),(11,10),(10,11)):
            row=json.loads(packet[0])
            self.assertEqual(row['sender'],current)
            # The current event is pinned separately. Other matching posts
            # are source-labelled reminders in this agent's unified memory.
            observations=[i for i in row['your_memory']['reminders'] if i.get('source_kind')=='studio_chat']
            self.assertTrue(any(i['record']['sender']==other['id'] and i['thought'].endswith(BODY)
                                and i['source_id'].startswith(f'studio_chat:{old_event}:') for i in observations))
            self.assertFalse(any(i['source_id'].startswith(f'studio_chat:{new_event}:') for i in observations))
    def test_group_structured_price_and_inference_use_exact_sender(self):
        packets=self.run_mail(True,kind='group',priced=True)
        for packet,peer in zip(packets,PEERS):self.group_packet(packet,peer)
    def test_group_only_signed_id_uses_no_contact_fetch(self):
        for structured in (False,True):
            packets=self.run_mail(structured,kind='group',group_only=True)
            for packet,peer in zip(packets,PEERS):self.group_packet(packet,dict(id=peer['id']),structured)
    def test_group_missing_ambiguous_and_unsafe_labels(self):
        contacts=[dict(PEERS[0]),dict(PEERS[0],name='Other'),dict(PEERS[1],name='sam@example.invalid')]
        for structured in (False,True):
            packets=self.run_mail(structured,kind='group',contacts=contacts)
            for packet,peer in zip(packets,[dict(id=PEERS[0]['id']),dict(id=PEERS[1]['id'],role=PEERS[1]['role'])]):
                self.group_packet(packet,peer,structured)
    def test_group_owner_and_human_sender(self):
        for structured in (False,True):
            for actor,human in (('owner',False),('human-reader',True)):
                packets=self.run_mail(structured,kind='group',senders=[actor],human=human)
                expected=dict(id=actor,**({'name':'Human Reader'} if human else {}))
                self.group_packet(packets[0],expected,structured)
    def test_group_cold_history_and_lost_delivery(self):
        for history,lose in ((True,False),(False,True),(True,True)):
            packets=self.run_mail(True,kind='group',history=history,lose_once=lose)
            expected=[p for p in PEERS for _ in range(2 if history else 1)]
            for packet,peer in zip(packets,expected):self.group_packet(packet,peer)
    def test_human_group_builtin_rank_uses_original_label_and_material(self):
        # Existing extractive routes do not see dialogue notes. Keep their
        # exact original query, rather than replacing sender label evidence.
        for route in agent_models.LOCAL:
            self.run_mail(False,senders=['human-reader'],human=True,route=route,
                          body="Check status?\nHuman Reader approved.\nStatus pending.",
                          answer="Human Reader approved.")
            self.run_mail(False,senders=['owner'],route=route,
                          body="Check status?\nNeutral output.\nStatus pending.",
                          answer="Status pending.")
    def test_group_plain_contact_refresh_before_dispatch_and_after_receipt(self):
        packets=self.run_mail(False,kind='group',pre_dispatch_loss=True,refresh=True)
        for packet,peer in zip(packets,PEERS):self.group_packet(packet,dict(id=peer['id']),False)
        packets=self.run_mail(False,kind='group',lose_once=True,refresh=True)
        self.group_packet(packets[0],PEERS[0],False)
        self.group_packet(packets[1],dict(id=PEERS[1]['id']),False)

if __name__=='__main__':main(verbosity=2)
