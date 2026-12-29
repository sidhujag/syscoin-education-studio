"""Current onboarding health and placement-bound private reply contact."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock

from studio import org_roster, org_setup, org_store as store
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

    def test_placed_colleague_can_reply_to_current_coordinator_only(self):
        def permits(body="Welcome.",kind="handoff",held=False,sender=None):
            with store.database(self.path) as db:
                who=store.member(db,"rpc")
                head=org_roster.coordinator(db)
                incoming=[dict(sender=head if sender is None else sender,kind=kind,
                               body=body,held_event=held)]
                return org_setup.reply_contact(db,who,incoming)

        self.assertFalse(permits())
        self.place()
        self.assertTrue(permits())
        for change in (dict(body=""),dict(kind="message"),dict(held=True),dict(sender="auxpow")):
            with self.subTest(change=change):
                self.assertFalse(permits(**change))
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_arrivals SET state='withdrawn' WHERE member='rpc'")
        self.assertFalse(permits())
