"""Exact signed worker tool control; browser can only report call presence."""
import json
from unittest import TestCase
from studio import agent_arrival, cloud_voice, org_store
from tests.borrowed_fixture import setup_fixture
from tests import test_actor_local_voice as fixtures


class WorkerControl(TestCase):
    def setUp(self):
        self.fixture=fixtures.ActorLocalCalls()
        setup_fixture(self,self.fixture)
        self.service=self.fixture.service
        self.team=self.fixture.team
        self.actor=self.fixture.members[0]
        self.ticket='worker_voice_control_ticket'
        cloud_voice.reserve(self.service,self.actor,self.ticket)
        cloud_voice.mark_live(self.service,self.ticket,'actor-owned-provider-session')

    def tool(self, name, args, *, i=0, call_id='actor-tool-1'):
        return agent_arrival.call(self.fixture.agents[i], 'voice',
            {'ticket':self.ticket,'tool':{'name':name,'arguments':json.dumps(args),'call_id':call_id}}, self.team.exchange)['result']

    def browser(self, **data):
        return cloud_voice.route(self.service,dict(action='update',ticket=self.ticket,payload=json.dumps(data)))

    def test_signed_actor_only_and_exact_replay(self):
        args={'body':'One deliberate owner message.'}
        result=self.tool('send_studio_message',args)
        self.assertTrue(result['result']['sent'])
        self.assertEqual(self.tool('send_studio_message',args),result)
        self.assertFalse(self.tool('send_studio_message',{'body':'different'})['result']['sent'])
        with self.assertRaises(ValueError):
            self.tool('send_studio_message',args,i=1)
        for payload in ({'tools':[{'name':'send_studio_message','arguments':json.dumps(args),'call_id':'browser-1'}]},
                        {'seconds':9},{'through':1},{'lines':[]},{'responses':[{'id':'forged'}]}):
            with self.assertRaises(ValueError):
                self.browser(**payload)
        self.assertEqual(self.browser(tools=[],responses=[],speaking=True)['events'],[])
        with org_store.database(self.team.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(args['body'],)).fetchone()[0],1)
            self.assertEqual(db.execute('SELECT live_seconds FROM org_calls WHERE ticket=%s',(self.ticket,)).fetchone()[0],None)

    def test_deliberate_display_is_transient_and_no_browser_memory(self):
        deck={'title':'Chosen output','steps':[{'title':'Check','text':'One deliberately shared step.'}]}
        result=self.tool('present_steps',{'deck':json.dumps(deck)},call_id='display-1')
        self.assertEqual(result['presentation'],deck)
        self.assertEqual(result['presentation_id'],'display-1')
        self.assertEqual(self.browser(tools=[],responses=[])['events'],[])
        with org_store.database(self.team.path) as db:
            row=db.execute("SELECT result FROM org_voice_tools WHERE request='display-1'").fetchone()[0]
            self.assertNotIn(deck['steps'][0]['text'],row)

    def test_retired_actor_cannot_dispatch_after_revocation(self):
        agent_arrival.voice(self.fixture.agents[0],self.team.exchange,enabled=False)
        with self.assertRaises(ValueError):
            self.tool('send_studio_message',{'body':'Should not go out.'})
