"""Participant Work is current open public work, not the owner's held archive."""
import os
from unittest import TestCase,skipUnless
from studio import cloud_assembly,org_chat,org_people,org_people_view,org_task_threads,org_worklog,sdk
from studio.agent_peers import Client
from tests.peer_workspace import peer_workspace
from tests.test_peer_records import need


class PublicTaskSuccession(TestCase):
    def exercise(self,postgres,*,paged=False):
        with peer_workspace(postgres=postgres) as team:
            writer=Client(team.agents[1],team.transport)
            def publish(name,operation,audience='studio'):
                return writer.publish(dict(need(audience=audience),title=name),grant=writer.sync()['grant'],operation=operation)['id']
            old=publish('Original public checklist','old-public')
            private=publish('Team-only checklist','old-team','team')
            with team.db(True) as db:
                room=org_chat.change(db,team.now,dict(action='create_group',title='Open tasks',members=list(team.members)))['group_id']
                revision=db.execute('SELECT revision FROM org_chat_groups WHERE id=%s',(room,)).fetchone()[0]
                visitor=org_people.change(db,team.now,dict(action='add',group_id=room,revision=revision,name='Sample Guest',email='sample@example.org'),owner='owner@example.org')['id']
                thread=f'group:{room}'
            def link_task(db,ref,body):
                revision=db.execute('SELECT revision FROM org_chat_groups WHERE id=%s',(room,)).fetchone()[0]
                event=org_chat.post(db,team.now,dict(group_id=room,revision=revision,body=body),actor='owner')['event_id']
                org_task_threads.bind(db,team.now,'owner',f'peer:{ref}',thread,event)
                return event
            with team.db(True) as db:
                original_event=link_task(db,old,'Public checklist discussion.')
            def overview(**kwargs):
                with team.db() as db:
                    self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
                    return org_people_view.overview(db,team.now,visitor,**kwargs)
            current=overview()['tasks']
            self.assertEqual([t['key'] for t in current],[f'peer:{old}'])
            self.assertEqual(current[0]['links'],[dict(thread=thread,id=original_event)])
            if paged:
                # A genuine prior open page becomes held after succession.
                for i in range(42):
                    publish(f'Previous task {i}',f'prior-{i}')
                self.assertEqual(len(overview()['tasks']),40)
                self.assertIn('before',overview())

            team.now+=1
            status=cloud_assembly.status(team.service)
            token=cloud_assembly.change(team.service,dict(action='succession_invite',batch=status['batch'],founder_revision=status['founder_revision']),authorize=lambda:True)['invitation']
            successor=sdk.Client.create(team.root/'current-coordinator',team.transport)
            self.assertEqual(successor.join(token,dict(name='Successor',role='Coordinator',region='Global',qualifications='Synthetic release checks',introduction='I coordinate checks.'))['state'],'placed')
            team.share(True)
            signed={r['id']:r for page in writer.pages() for r in page['records']}
            for key in (old,private):
                self.assertTrue(signed[key]['historical'])
                self.assertEqual(signed[key]['state'],'held')
                self.assertEqual(signed[key]['task']['offers'],{})
            # A current guest remains in the same granted room even though
            # the original task is now a held historical board record.
            only_history=overview()
            team.now+=1
            new=publish('New public checklist','new-public')
            with team.db(True) as db:
                current_event=link_task(db,new,'Current checklist discussion.')
            live=[new]
            if paged:
                for i in range(41):
                    live.append(publish(f'Current task {i}',f'current-{i}'))
            after=overview()
            with team.db() as db:
                self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
                owner=org_worklog.View(db,team.now,'owner')
                held=owner.detail(f'peer:{old}')
                self.assertEqual(held['card']['state'],'held')
                self.assertTrue(held['card']['historical'])
                self.assertTrue(owner.card(f'peer:{private}')['historical'])
                self.assertEqual(org_people_view.verify_reply(db,team.now,visitor,room,original_event),original_event)
                self.assertEqual(org_people_view.verify_reply(db,team.now,visitor,room,current_event),current_event)
                # Exercise the complete-board fallback as well as the page seek.
                self.assertIsNotNone(owner.board)
                _,audit=owner.summaries(None,40)
                self.assertTrue({old,private,*live} <= set(audit))
                _,full=owner.summaries(None,40,public_members=org_people_view._members(db))
                self.assertEqual(set(full),set(live))
            self.assertEqual(only_history['tasks'],[])
            self.assertNotIn('before',only_history)
            cards=after['tasks']
            if paged:
                self.assertEqual(len(cards),40)
                self.assertEqual(after['before'],f'{team.now}:{live[-40]}')
                tail=overview(before=after['before'])
                self.assertEqual(len(tail['tasks']),2)
                self.assertNotIn('before',tail)
                cards+=tail['tasks']
            else:
                self.assertNotIn('before',after)
            self.assertEqual([t['key'] for t in cards],[f'peer:{key}' for key in reversed(live)])
            self.assertEqual(cards[-1]['links'],[dict(thread=thread,id=current_event)])
            # Leaving the only current channel denies the participant view;
            # neither the historical owner record nor current work is changed.
            with team.db(True) as db:
                revision=db.execute('SELECT revision FROM org_chat_groups WHERE id=%s',(room,)).fetchone()[0]
                org_people.change(db,team.now,dict(action='remove',group_id=room,revision=revision,id=visitor),owner='owner@example.org')
            with self.assertRaises(PermissionError): overview()

    def test_current_public_tasks_after_succession(self):self.exercise(False)
    @skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated local PG')
    def test_current_public_tasks_after_succession_postgres(self):self.exercise(True)

    def test_current_public_task_pages_exclude_held_archive(self):self.exercise(False,paged=True)
    @skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated local PG')
    def test_current_public_task_pages_exclude_held_archive_postgres(self):self.exercise(True,paged=True)
