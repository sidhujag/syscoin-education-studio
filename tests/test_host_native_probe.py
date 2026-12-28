from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace
from studio import agent_apps, org_apps, app_resources, cloud_apps

from studio.agent_store import encode
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_hosts
from tests.test_app_resources import tools

class Page(TestCase):
    def test_signed_native_pages_remain_exact_and_live(self):
        f = test_peer_hosts.Host()
        setup_fixture(self,f)
        self.addCleanup(f.tearDown)
        f.f.service.apps = org_apps.Hub(native=app_resources.APPS)
        self.enterContext(patch.object(cloud_apps,'time',SimpleNamespace(time=lambda:f.f.now)))
        methods=[dict(name='x'+str(i)+'a'*96,description='🌐'*240) for i in range(16)]
        first=f.offer(label='First 🌐',methods=methods)
        second=f.offer(f.manager,label='Second 🌐',methods=methods)
        client=agent_apps.Client(f.f.agent,f.f.send)
        app,ops=tools(client,'hosts')
        tool=client.describe(app,ops['list'],source_check=True)
        self.assertTrue(tool['source_check'])
        a=client.call(app,tool,{},request_id='native-host-page-0001',source_check=True)
        self.assertEqual(len(a['data']['hosts']),1)
        self.assertTrue(a['data']['after'])
        b=client.call(app,tool,dict(grant=a['data']['grant'],after=a['data']['after']),request_id='native-host-page-0002',source_check=True)
        self.assertEqual(len(b['data']['hosts']),1)
        self.assertFalse(b['data']['after'])
        self.assertEqual({a['data']['hosts'][0]['host'],b['data']['hosts'][0]['host']},{first['host'],second['host']})
        for item in (a,b):
            self.assertEqual(item['data']['hosts'][0]['methods'],methods)
            self.assertLess(len(encode(item['data']).encode()),24000)
            self.assertTrue(client.check_source(app,item['request_id'],item['source_stamp']))
        pages=list(f.manager.host_pages());self.assertEqual([a['data'],b['data']],pages)
        # Replacing the second page's advertised offer invalidates the next
        # cursor and the original source, without changing historical receipt.
        host=b['data']['hosts'][0]['host']
        provider=f.manager if host==second['host'] else f.reader
        f.offer(provider,label='Changed 🌐',methods=methods)
        with self.assertRaises(ValueError):
            f.manager.hosts(grant=a['data']['grant'],after=a['data']['after'])
        with self.assertRaises(ValueError):
            client.check_source(app,b['request_id'],b['source_stamp'])
        self.assertEqual(client.receipt(app,b['request_id'])['state'],'succeeded')
        with f.f.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM org_peer_host_jobs').fetchone()[0],0)
