"""Current onboarding health and reporting relationships."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock

from studio import org_directory, org_roster, org_setup, org_store as store
from tests.historical_workspace_fixture import History


class Health(TestCase):
    def test_no_invitation_needed(self):
        from studio.cloud_invitation_reader import MEET_STATE_SQL
        service=SimpleNamespace(config=SimpleNamespace(deployment="build"),pool=MagicMock())
        pg=service.pool.connection.return_value.__enter__.return_value
        for receipt,calendar,meet in [
            ((None,None,"checked"),"waiting","checked"),
            ((911,"checked","stale"),"checked","stale"),
            ((910,"checked","different build"),"stale","different build"),
            ((1001,"checked","failed"),"stale","failed"),
            ((1000,"limited",None),"limited","unknown"),
            ((1000,"unrecognized","unrecognized"),"unavailable","unavailable"),
            ((None,None,"stopped"),"unavailable","stopped"),
        ]:
            with self.subTest(receipt=receipt):
                service.calendar_reader=None if calendar=="unavailable" and not receipt[0] else SimpleNamespace(binding="reader")
                pg.reset_mock()
                pg.execute.return_value.fetchone.return_value=receipt
                result=org_setup.service_status(service,None,1000)
                self.assertEqual(result,{"calendar":calendar,"meet":meet})
                pg.execute.assert_called_once()
                sql,values=pg.execute.call_args.args
                self.assertEqual(values,("build","reader" if service.calendar_reader else None))
                self.assertIn(MEET_STATE_SQL,sql)
                self.assertIn("LEFT JOIN studio_invitation_check",sql)
                self.assertNotIn("matches",sql)


class Onboarding(TestCase):
    def setUp(self):
        self.history=History()
        self.addCleanup(self.history.doCleanups)
        self.history.setUp()
        self.path=self.history.path
        self.now=self.history.now

    def place(self,key="rpc",*,sponsor="rpc"):
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_arrivals(reference,invite_hash,expires,state,member,placed,
                       submitted,identity,qualifications,introduction,sponsor)
                       VALUES(%s,'invite',%s,'placed',%s,%s,%s,%s,'private qualifications','private introduction',%s)""",
                       ("ref-"+key,self.now+60,key,self.now,self.now,"identity-"+key,sponsor))

    def test_placement_and_coordinator_handoff_do_not_change_reporting_relationships(self):
        def orientation():
            with store.database(self.path) as db:
                person={}
                org_directory.orient(db,store.member(db,"rpc"),person,private=False)
                return person

        before=orientation()
        with store.database(self.path) as db:
            manager=store.member(db,"engineering-team")
            head=org_roster.coordinator(db)
        self.assertEqual(before["contacts"],[manager["name"]])
        self.place()
        with store.database(self.path,write=True) as db:
            store.event(db,self.now,head,"handoff","Welcome","Welcome.",peer="rpc",notify=True)
        self.assertEqual(orientation(),before)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_arrivals SET state='withdrawn' WHERE member='rpc'")
        self.assertEqual(orientation(),before)
