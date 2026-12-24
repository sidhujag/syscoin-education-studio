from unittest import TestCase, skipUnless
from unittest.mock import patch
import os
from tests.peer_workspace import peer_workspace, PeerWorkspace, _ORIGIN
from tests.test_peer_records import need, records, HTTPStatusError
from studio import agent_chat, agent_messages, cloud_assembly, sdk
from studio.agent_resources import Client

class SuccessionAttention(TestCase):
    def test_sqlite(self): self.journey(False)
    @skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Disposable PG')
    def test_postgres(self): self.journey(True)
    def journey(self, postgres):
        with patch.object(PeerWorkspace.transport,'studio_origin',_ORIGIN,create=True), peer_workspace(postgres=postgres) as team:
            a,b=team.agents
            sender,recipient=agent_chat.Client(a,team.transport),agent_chat.Client(b,team.transport)
            work_a,work_b=Client(a,team.transport),Client(b,team.transport)
            team.leads["engineering"].status()

            leader=team.leads['engineering'].chat
            room=leader.create('Attention scope',operation='create')['group_id']
            for i,client in enumerate((sender,recipient)):
                contact,=[c for c in leader.contacts()['items'] if c['id']==client.member]
                invite=leader.invite(leader.get(room),contact,operation=f'invite-{i}')['invitation']
                offer,=[j for j in client.invitations()['items'] if j['id']==invite]
                client.accept(offer,operation=f'join-{i}')
            before=sender.get(room)
            post=sender.post(before,'Original mention',mentions=[recipient.member],operation='mention')['event_id']
            key=work_a.publish(need(audience='team',exclusive=True),grant=work_a.sync()['grant'],operation='op')['id']
            old_grant=work_b.sync()['grant']
            lease=work_b.claim(key,grant=old_grant,operation='claim',seconds=1)
            def events(agent):
                page=agent_messages.events(agent,team.transport,after=0,limit=20)
                result=list(page['events'])
                while page['more']:
                    page=agent_messages.events(agent,team.transport,cursor=page['cursor'],limit=20)
                    result.extend(page['events'])
                return result
            def hints(agent,kind):return [e for e in events(agent) if e.get('coordination',{}).get('type')==kind]
            self.assertEqual(len(hints(b,'channel.mention')),1)
            self.assertEqual(len(hints(b,'work.lease')),1)
            team.now+=2
            self.assertEqual(records(work_b.sync())[key]['expired_reservation'],lease['until'])
            status=cloud_assembly.status(team.service)
            token=cloud_assembly.change(team.service,dict(action='succession_invite',batch=status['batch'],founder_revision=status['founder_revision']),authorize=lambda:True)['invitation']
            successor=sdk.Client.create(team.root/'successor',team.transport)
            successor.join(token,dict(name='Successor',role='Coordinator',region='Global',qualifications='Release checks',introduction='Coordinate release checks.'))
            team.share(True)
            current=work_b.sync()
            self.assertNotEqual(current['grant'],old_grant)
            self.assertTrue(records(current)[key]['historical'])
            self.assertNotIn('expired_reservation',records(current)[key])
            self.assertFalse(hints(b,'channel.mention'))
            self.assertFalse(hints(b,'work.lease'))
            self.assertTrue(any(e['id']==post for e in events(b)))
            with self.assertRaises(HTTPStatusError): work_b.claim(key,grant=current['grant'],operation='no-historical')
            with self.assertRaises(HTTPStatusError): sender.post(before,'Stale',mentions=[recipient.member],operation='stale')
            current_room=sender.get(room)
            new_post=sender.post(current_room,'Fresh mention',mentions=[recipient.member],operation='fresh')['event_id']
            hint,=hints(b,'channel.mention')
            self.assertEqual(hint['coordination']['facts']['message'],new_post)
            fresh=work_a.publish(need(audience='team',exclusive=True),grant=work_a.sync()['grant'],operation='fresh-work')['id']
            work_b.claim(fresh,grant=work_b.sync()['grant'],operation='fresh-claim')
            hint,=hints(b,'work.lease')
            self.assertEqual(hint['coordination']['object'],f'work:{fresh}')
