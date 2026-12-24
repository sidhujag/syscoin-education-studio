"""Current read-only projection of historical public sample receipts."""
from unittest import TestCase
from studio import org_public, org_store as store
from tests import historical_workspace_fixture as fixture


class HistoricalMeasurements(TestCase):
    def setUp(self):
        self.f=fixture.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        now=self.f.now
        with store.database(self.f.path,write=True) as db:
            for sql in org_public.SCHEMA: db.execute(sql)
            # Known earlier post and intended follow-up; current Studio cannot
            # create a provider request, even if old next_at remains in storage.
            db.execute("""INSERT INTO org_public_posts(provider,account_id,revision,author,reviewer,
             stage,source,title,text,copy,digest,state,created,reviewed,grant_id,grant_revision,remote,url,sent,next_at)
             VALUES('x','42',1,'marketing','coordinator','guide','https://syscoin.org/learn',
             'Prior post','Public copy','Public copy','historical','sent',?,?,21,1,'123',
             'https://x.com/test/status/123',?,?)""",(now-60,now-60,now-60,now+60))

    def view(self):
        with store.database(self.f.path) as db:
            before=db.total_changes
            p,=org_public.view(db,self.f.now)["posts"]
            self.assertEqual(before,db.total_changes)
            return p

    def test_earlier_next_at_is_not_an_active_schedule(self):
        p=self.view()
        m=p["measurement"]
        self.assertEqual((m["state"],m["recorded"],m["missing"],m["next_at"]),("missing",0,2,None))
        self.assertIn("No central retry",m["note"])
        self.assertEqual(self.f.one("SELECT next_at FROM org_public_posts")[0],self.f.now+60)
        self.f.request.assert_not_called()

    def test_empty_observation_is_not_a_zero_measurement(self):
        self.f.update("INSERT INTO org_public_samples VALUES(?,?,?)",1,self.f.now,"{}")
        p=self.view()
        self.assertEqual(p["samples"][0]["counters"],{})
        self.assertIn("no counters",p["measurement"]["note"])
        self.f.update("INSERT INTO org_public_samples VALUES(?,?,?)",1,self.f.now+60,'{"like_count":0}')
        self.f.restart()
        item=self.view()
        self.assertEqual(item["samples"][0]["counters"],{"like_count":0})
        self.assertEqual((item["measurement"]["state"],item["measurement"]["recorded"],item["measurement"]["missing"]),
                         ("missing",1,1))

    def test_exact_two_verified_samples_and_zero_counter(self):
        self.f.update("INSERT INTO org_public_samples VALUES(?,?,?)",1,self.f.now,'{"like_count":1}')
        self.f.update("INSERT INTO org_public_samples VALUES(?,?,?)",1,self.f.now+60,'{"like_count":0}')
        item=self.view()
        self.assertEqual(item["measurement"]["state"],"complete")
        self.assertEqual(item["measurement"]["recorded"],2)
        self.assertEqual(item["measurement"]["missing"],0)
        self.assertIsNone(item["measurement"]["next_at"])
        self.assertEqual(item["samples"][0]["counters"],{"like_count":0})
