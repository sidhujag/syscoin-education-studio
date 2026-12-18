"""On-demand onboarding uses ordinary private turns and accepted placements."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock

from studio import cloud_tools, org_arrival_mail, org_arrivals, org_lineage, org_setup, org_store as store
from tests import test_cloud_infer as scripted, test_cloud_provider as http
from tests.test_org_access import search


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
        self.worker=scripted.PrivateInference()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()
        self.path=self.worker.path
        self.now=self.worker.f.now
        self.status={"calendar":"checked","meet":"connected","private":"hidden"}
        self.worker.swarm.org_setup_status=lambda db,now:self.status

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
        inputs.setup_status=self.worker.swarm.org_setup_status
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

    def test_existing_inbox_permission_works_without_owner_message(self):
        self.place()
        with store.database(self.path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail:rpc',1,1,0)")
            db.execute("UPDATE org_minds SET next_at=?,review_at=?",(self.now+3600,self.now+3600))
            db.execute("UPDATE org_minds SET next_at=? WHERE id='coordinator'",(self.now,))
        self.worker.replies=[search("@setup:rpc"),http.response(dict(scripted.END,inbox_for="rpc"))]
        self.worker.send(budget=6,urgent=False)
        choice=json.loads(self.worker.wire()[1]["input"][-1]["output"])["setup"]["members"][0]
        self.assertEqual(choice["inbox_for"],"rpc")
        with store.database(self.path) as db:
            self.assertEqual("agentmail:rpc",db.execute("SELECT plan FROM org_enrollment WHERE member_id='rpc'").fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_accounts").fetchone())

    def start(self,*,lookup=True,sponsor="rpc",attach=False):
        self.place(sponsor=sponsor)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=?",(self.now+3600,self.now+3600))
            db.execute("UPDATE org_minds SET next_at=? WHERE id='coordinator'",(self.now,))
        reply=dict(scripted.END,messages=[dict(to="rpc",subject="Design",body="Which draft do you prefer?")])
        if attach:
            reply["messages"][0]["attach_work"]=-1
            reply["deliverable"]=dict(scripted.END["deliverable"],kind="brief",title="Design",body="Private draft")
        self.worker.replies=([search("@setup:rpc")] if lookup else [])+[http.response(reply)]
        self.worker.send(budget=6,urgent=False)

    def deliveries(self):
        with store.database(self.path) as db:
            return [tuple(r) for r in db.execute("""SELECT member_id,peer_id,body FROM org_events
                       WHERE kind='handoff' ORDER BY id""")]

    def test_autonomous_reach_and_reply(self):
        self.start()
        self.assertEqual(self.deliveries(),[("coordinator","rpc","Which draft do you prefer?")])
        first,second=self.worker.wire()
        self.assertIn("You also manage onboarding.",first["input"][0]["content"][0]["text"])
        page=json.loads(second["input"][-1]["output"])["setup"]
        self.assertEqual(page["connections"]["meet"],"connected")
        self.assertEqual(page["members"][0]["message_to"],"rpc")
        reply=dict(scripted.END,messages=[dict(to="coordinator",subject="Design",body="The second one.")])
        del reply["team_lesson"],reply["management"]
        self.worker.replies.append(http.response(reply))
        self.worker.f.now+=6
        self.worker.send(budget=6,urgent=False)
        self.assertEqual(self.deliveries()[-1],("rpc","coordinator","The second one."))
        self.assertNotIn("You also manage onboarding.",self.worker.wire()[-1]["input"][0]["content"][0]["text"])

    def test_no_ambient_contact(self):
        self.start(lookup=False)
        self.assertFalse(self.deliveries())

    def test_external_poll_and_reply(self):
        self.start(sponsor="")
        self.assertTrue(self.lookup("@setup:rpc")["members"][0]["text_only"])
        with store.database(self.path,write=True) as db:
            seat=db.execute("SELECT * FROM org_arrivals WHERE member='rpc'").fetchone()
            inbox=org_arrival_mail.handle(db,self.now,seat,"poll",{})
            msg,=inbox["messages"]
            self.assertEqual(msg["body"],"Which draft do you prefer?")
            reply={"event":msg["id"],"source":msg["source"],"body":"The first one."}
            self.assertEqual(org_arrival_mail.handle(db,self.now,seat,"deliver",reply)["state"],"delivered")
            self.assertFalse(org_arrival_mail.handle(db,self.now,seat,"poll",{})["messages"])
        self.assertEqual(self.deliveries()[-1],("rpc","coordinator","The first one."))

    def test_external_attachment_stays_local(self):
        self.start(sponsor="",attach=True)
        self.assertFalse(self.deliveries())
        with store.database(self.path) as db:
            reason=db.execute("SELECT body FROM org_events WHERE kind='returned'").fetchone()[0]
            self.assertIn("text only",reason)

    def test_connection_change_during_reply(self):
        def change(step):
            if step==2:
                self.status["meet"]="stopped"
        self.worker.after=change
        self.start()
        self.assertFalse(self.deliveries())
        self.assertEqual(self.worker.rows()[-1]["status"],"interrupted")
