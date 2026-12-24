"""Historical setup projection and placement-scoped contacts, no model turns."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock

from studio import cloud_tools, org_arrival_mail, org_arrivals, org_lineage, org_setup, org_store as store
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
        self.status={"calendar":"checked","meet":"connected","private":"hidden"}
        self.history.swarm.org_setup_status=lambda db,now:self.status

    def place(self,key="rpc",*,sponsor="rpc"):
        with store.database(self.path,write=True) as db:
            org_arrivals.install(db)
            db.execute("""INSERT INTO org_arrivals(reference,invite_hash,expires,state,member,placed,
                       submitted,identity,qualifications,introduction,sponsor)
                       VALUES(?,'invite',?,'placed',?,?,?,?,'private qualifications','private introduction',?)""",
                       ("ref-"+key,self.now+60,key,self.now,self.now,"identity-"+key,sponsor))

    def lookup(self,query="@setup",actor="coordinator",*,context=None,inputs=None,**kwargs):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            data=cloud_tools.search(db,store.member(db,actor),query,None,
                                    inputs or org_lineage.Inputs(),[],self.now,
                                    context={} if context is None else context,**kwargs)
            return data.get("setup",{}) if data else {}

    def test_page_and_dynamic_hire(self):
        with store.database(self.path,write=True) as db:
            manager=store.member(db,"rpc")["parent_id"]
            key=store.hire(db,self.now,store.member(db,manager),"staff","New Member","Editor")
        self.assertNotIn("message_to",self.lookup("@setup:"+key)["members"][0])
        self.place(key)
        page=self.lookup()
        self.assertEqual(page["members"][0]["message_to"],key)
        self.assertEqual(page["members"][0]["manager"],manager)
        self.assertNotIn("private",json.dumps(page["members"]))
        seen=set()
        while True:
            self.assertLessEqual(len(page["members"]),8)
            for person in page["members"]:
                self.assertNotIn(person["id"],seen)
                seen.add(person["id"])
            if "next" not in page:
                break
            page=self.lookup(page["next"])
        with store.database(self.path) as db:
            self.assertEqual(seen,{r[0] for r in db.execute("SELECT id FROM org_members WHERE active")})

    def test_scope(self):
        self.place()
        with store.database(self.path) as db:
            manager=store.member(db,"rpc")["parent_id"]
            raw=cloud_tools.search(db,store.member(db,"coordinator"),"@setup",None,org_lineage.Inputs(),[],self.now)
            self.assertEqual(raw,{"matches":[]})
        self.assertNotIn("message_to",self.lookup("@setup:rpc",manager)["members"][0])
        self.assertEqual([p["id"] for p in self.lookup(actor="rpc")["members"]],["rpc"])
        self.assertIn("error",self.lookup("@setup:coordinator",manager))
        self.assertIn("error",self.lookup("@setup:coordinator","rpc"))
        self.assertIn("error",self.lookup("@setup:after:unknown"))
        self.assertIn("error",self.lookup("@setup:%"))
        self.assertFalse(self.lookup(notes_only=True))
        for ctx in ({"group_request":{}},{"team_result":{}},{"decision_request":{}},{"simulation":True},
                    {"huddle":[]},{"voice_request":{"source":"Meet"}}):
            self.assertFalse(self.lookup(context=ctx),ctx)

    def test_redacted_and_current(self):
        self.place()
        inputs=org_lineage.Inputs()
        inputs.setup_status=self.history.swarm.org_setup_status
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('botsinbox',1,1,0)")
        row=self.lookup("@setup:rpc",inputs=inputs)
        self.assertEqual(row["members"][0]["inbox_for"],"rpc")
        self.assertEqual(row["connections"],{"calendar":"checked","meet":"connected"})
        with store.database(self.path,write=True) as db:
            self.assertTrue(inputs.current(db,self.now))
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                       VALUES('rpc','email','agentmail','account-ref','handle@example.invalid','secret-ref',?)""",
                       (self.now,))
            self.assertFalse(inputs.current(db,self.now))
        self.status["calendar"]="hidden.host.invalid"
        row=self.lookup("@setup:rpc",inputs=inputs)
        self.assertEqual(row["connections"]["calendar"],"unavailable")
        self.assertEqual(row["members"][0]["inbox"],"verified")
        self.assertNotIn("inbox_for",row["members"][0])
        for text in ("example.invalid","account-ref","secret-ref","qualifications","introduction",
                     "hidden","identity-rpc","ref-rpc"):
            self.assertNotIn(text,json.dumps(row))

    def test_revoke_and_new_placement(self):
        self.place()
        inputs=org_lineage.Inputs()
        self.lookup("@setup:rpc",inputs=inputs)
        with store.database(self.path,write=True) as db:
            head=store.member(db,"coordinator")
            self.assertEqual(org_setup.recipients(db,head,{},inputs,self.now),{"rpc"})
            self.assertFalse(org_setup.recipients(db,head,{"group_request":{}},inputs,self.now))
            self.assertFalse(org_setup.recipients(db,head,{},org_lineage.Inputs(),self.now))
            db.execute("UPDATE org_arrivals SET state='withdrawn',reference='old'")
            self.assertFalse(org_setup.recipients(db,head,{},inputs,self.now))
        self.place()
        with store.database(self.path) as db:
            self.assertFalse(inputs.current(db,self.now))
            self.assertFalse(org_setup.recipients(db,store.member(db,"coordinator"),{},inputs,self.now))

    def test_recent_placements_and_current_scope(self):
        self.place("rpc")
        self.place("auxpow")
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_arrivals SET placed=? WHERE member='auxpow'",(self.now-30,))
        self.assertEqual(self.lookup()["members"][0]["id"],"rpc")
        prior=org_lineage.Inputs()
        self.lookup("@setup:rpc",inputs=prior)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_members SET role='Writer' WHERE id='auxpow'")
            self.assertTrue(prior.current(db,self.now))
            store.retire(db,self.now,store.member(db,"rpc"),"Left Studio",False)
            self.assertFalse(prior.current(db,self.now))
        self.assertIn("error",self.lookup("@setup:rpc"))

    def test_no_unavailable_inbox_offer(self):
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('botsinbox',1,2,0)")
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail:auxpow',1,1,0)")
        self.assertNotIn("inbox_for",self.lookup("@setup:rpc")["members"][0])
        self.assertEqual("auxpow",self.lookup("@setup:auxpow")["members"][0]["inbox_for"])
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_mail_requests VALUES('auxpow','botsinbox','old','a','pending',?)",(self.now,))
        self.assertNotIn("inbox_for",self.lookup("@setup:auxpow")["members"][0])

    def test_independently_signed_placement_is_visible_only_to_its_reporting_scope(self):
        from tests.peer_workspace import peer_workspace
        w=self.enterContext(peer_workspace(postgres=False))
        actor,other=w.members
        with w.db() as db:
            inputs=org_lineage.Inputs()
            founder=store.member(db,"coordinator")
            page=org_setup.lookup(db,founder,"@setup:"+actor,w.now,{},inputs)
            person,=page["members"]
            self.assertTrue(person["text_only"])
            self.assertEqual(person["message_to"],actor)
            self.assertEqual(org_setup.recipients(db,founder,{},inputs,w.now),{actor})
            self.assertNotIn("qualifications",str(page))
            self.assertNotIn("public_key",str(page))
            scoped=org_setup.lookup(db,store.member(db,other),"@setup:"+actor,w.now,{},org_lineage.Inputs())
            self.assertIn("error",scoped)
            self.assertEqual(org_setup.lookup(db,founder,"@setup:"+actor,w.now,
                             {"group_request":{}},org_lineage.Inputs()),{})
            self.assertFalse(org_setup.recipients(db,founder,{"group_request":{}},inputs,w.now))
        w.service.swarm.org_api_request.assert_not_called()
