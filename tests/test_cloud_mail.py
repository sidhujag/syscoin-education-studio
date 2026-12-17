"""Real hosted state, synthetic mail and no external traffic."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests import test_pg_dispatch as dispatch
from studio import cloud_calendar, cloud_mail, org_botsinbox, org_mail, org_store as store


class Mail(TestCase):
    def setUp(self):
        self.f=dispatch.SharedDispatch()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.now=self.f.now
        self.path=self.f.owner.swarm.db_path
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No network")))
        self.key="example_key_for_mail_tests"
        self.created=[]
        self.enterContext(patch.object(org_mail,"_request",side_effect=self.request))
        self.enterContext(patch.object(org_mail,"read",return_value=dict(
            account_id="one",handle="name@example.invalid",items=[])))

    def request(self,host,key,path,*,params=None,body=None):
        self.assertEqual(key,self.key)
        self.assertEqual(host,org_mail.HOST)
        if body:
            self.assertEqual(path,"/v0/inboxes")
            self.created.append(dict(body))
        return dict(inbox_id="one",email="name@example.invalid",client_id=self.created[-1]["client_id"])

    def setup_mail(self,provider="agentmail",actor="protocol"):
        self.f.action("resource",action="save",slot=provider,revision=0,value=self.key)
        with store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_enrollment").fetchone()[0],42)
            self.assertNotIn(self.key,str(db.serialize()))
            db.execute("UPDATE org_enrollment SET plan=?,decided_at=? WHERE member_id=?",(provider,self.now,actor))

    def contacts(self):
        with store.database(self.f.cold().swarm.db_path) as db:
            return cloud_calendar.contacts(db)

    def recovery(self):
        with store.database(self.path) as db:
            rows=[dict(member_id=m,name=store.member(db,m)["name"],account_id="inbox-"+m,
                       address=m+"@botsinbox.com")
                  for m in ("coordinator","engineering","marketing","developers","community")]
        tenant={row["account_id"]:row["address"] for row in rows}
        listing=self.enterContext(patch.object(org_botsinbox,"_inboxes",return_value=(tenant,set())))
        def connect(selected=rows,rev=0):
            return self.f.action("resource",action="save",slot="botsinbox",revision=rev,
                                 value=self.key,reconnect=json.dumps(selected))
        return rows,tenant,listing,connect

    def test_calendar_status_requires_a_recent_check_on_this_deployment(self):
        service=self.f.owner
        self.assertEqual(service.settings()["calendar"],dict(seen=None,state="unknown"))
        service.calendar_checked(False)
        self.assertEqual(self.f.cold().settings()["calendar"]["state"],"failed")
        service.calendar_checked(True)
        self.assertEqual(service.settings()["calendar"]["state"],"checked")
        with service.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET deployment='older'")
        self.assertEqual(service.settings()["calendar"]["state"],"different build")
        with service.pool.connection() as pg:
            pg.execute("UPDATE studio_calendar_check SET seen=seen-interval '65 seconds'")
        self.assertEqual(service.settings()["calendar"]["state"],"stale")

    def test_restore_five_verified_inboxes_without_provisioning_or_importing_mail(self):
        rows,_,listing,connect=self.recovery()
        result=connect()
        listing.assert_called_once_with(self.key)
        self.assertEqual(result["reconnected"],5)
        self.assertTrue(result["providers"]["botsinbox"]["existing_only"])
        self.assertEqual(self.f.owner.settings()["mail"],dict(linked=5,attention=0,recent=0))
        self.assertNotIn(self.key,str(result))
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})
        with store.database(self.path,write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_enrollment").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_notifications").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_accounts WHERE cursor=checked_at+1 AND cursor>0").fetchone()[0],5)
            db.execute("UPDATE org_accounts SET cursor=1234 WHERE member_id='coordinator'")
            db.execute("INSERT INTO org_enrollment VALUES('protocol',?,'botsinbox',?)",(self.now,self.now))
        self.f.start(12)
        connect(rev=1)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT cursor FROM org_accounts WHERE member_id='coordinator'").fetchone()[0],1234)
        self.assertIsNone(cloud_mail._reserve(self.f.worker.swarm,self.now+1000))
        self.assertFalse(self.created)
        # Only a normal owner save with no reconnect file enables new requests.
        self.f.action("resource",action="save",slot="botsinbox",revision=2,value=self.key)
        self.assertEqual(cloud_mail._reserve(self.f.worker.swarm,self.now+1000)[0],"protocol")

    def test_subset_reconnect_does_not_refresh_omitted_inboxes(self):
        rows,_,_,connect=self.recovery()
        connect()
        connect(selected=rows[:1],rev=1)
        with store.database(self.path) as db:
            self.assertEqual([r[0] for r in db.execute(
                "SELECT member_id FROM org_accounts WHERE key_ref!=''")],["coordinator"])
        self.assertEqual(self.contacts(),{"coordinator":rows[0]["address"]})
        connect(rev=2)
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})

    def test_reconnect_rejects_incomplete_or_conflicting_links_atomically(self):
        rows,tenant,listing,connect=self.recovery()
        for bad in ([],[*rows,rows[0]],[dict(rows[0],credential="no")]):
            with self.assertRaises(ValueError):
                connect(bad)
        listing.assert_not_called()
        for wrong in (None,"different@botsinbox.com"):
            tenant[rows[-1]["account_id"]]=wrong
            with self.assertRaises(ValueError):
                connect()
        tenant[rows[-1]["account_id"]]=rows[-1]["address"]
        with self.assertRaises(store.Conflict):
            connect([*rows[:-1],dict(rows[-1],name="Earlier member")])
        self.assertEqual(self.contacts(),{})
        self.assertFalse(self.f.action("resources")["providers"]["botsinbox"]["configured"])
        connect()
        with self.assertRaises(store.Conflict):
            connect([dict(rows[1],account_id=rows[0]["account_id"],address=rows[0]["address"])],1)
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})
        self.assertEqual(self.f.action("resources")["providers"]["botsinbox"]["revision"],1)

    def tick(self,seconds=0):
        self.now+=seconds
        cloud_mail.tick(self.f.cold(),lambda:self.now)

    def test_sixth_member_can_use_a_separate_connection_on_the_same_worker(self):
        from studio import org_directory,org_inboxes,org_mailbox
        rows,tenant,_,connect=self.recovery()
        connect()
        slot="botsinbox:auxpow"
        other="example_secondary_connection"
        access=self.f.action("resource",action="save",slot=slot,value=other,revision=0)
        self.assertTrue(access["providers"][slot]["configured"])
        self.assertTrue(access["providers"]["botsinbox"]["existing_only"])
        self.assertNotIn(other,str(access))
        with store.database(self.path,write=True) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT member_id FROM org_enrollment")],["auxpow"])
            self.assertEqual(org_inboxes.options(db,"protocol"),{})
            self.assertEqual(org_inboxes.options(db,"auxpow"),{"botsinbox":slot})
            self.assertEqual(org_directory.email(db,"protocol")["connected_providers"],[])
            self.assertNotIn(other,str(db.serialize()))
            self.assertIn("queued",org_mailbox.request(db,"engineering",self.now,{},{"inbox_for":"Bina Voss"}))
        self.f.start(12)
        touched=[]
        def read(key,ident,**kw):
            touched.append((key,ident))
            return dict(account_id=ident,handle=kw["expected"],items=[])
        answer=dict(account_id="extra",handle="extra@botsinbox.com")
        with patch.object(org_botsinbox,"provision",return_value=answer) as create,patch.object(org_botsinbox,"read",side_effect=read):
            self.tick(5)
            self.tick(5)
        create.assert_called_once()
        self.assertEqual(create.call_args.args[:2],(other,"auxpow"))
        self.assertCountEqual(touched,[(self.key,ident) for ident in tenant]+[(other,"extra")])
        self.assertEqual(len(self.contacts()),6)
        self.assertEqual(self.f.owner.settings()["mail"]["recent"],6)
        self.f.action("resource",action="remove",slot=slot,revision=1)
        self.assertEqual(self.contacts(),{r["member_id"]:r["address"] for r in rows})

    def test_dedicated_reconnect_does_not_change_a_shared_grant_or_another_member(self):
        rows,_,_,connect=self.recovery()
        connect(rows[:1])
        def save(slot,row):
            return self.f.action("resource",action="save",slot=slot,revision=0,value=self.key,
                                 reconnect=json.dumps([row]))
        with self.assertRaises(ValueError):
            save("botsinbox:unknown",rows[1])
        with self.assertRaises(ValueError):
            save("botsinbox:engineering",rows[0])
        inventory=save("botsinbox:engineering",rows[1])
        self.assertTrue(inventory["providers"]["botsinbox:engineering"]["existing_only"])
        self.assertEqual(len(self.contacts()),2)
        self.assertNotIn("botsinbox:unknown",inventory["providers"])
        self.f.action("resource",action="remove",slot="botsinbox",revision=1)
        self.assertEqual(self.contacts(),{"engineering":rows[1]["address"]})

    def test_manager_request_returns_only_after_verification_in_the_original_dm(self):
        from studio import cloud_provider,org_chat
        from tests.test_cloud_provider import reply
        self.f.action("resource",action="save",slot="agentmail:auxpow",revision=0,value=self.key)
        self.f.start(12)
        message=self.f.action("message",version=self.f.owner.settings()["version"],request_id="inbox",
                      member_id="coordinator",body="Please make Bina Voss an inbox and tell me the address.")
        def transport(*args,**kw):
            conn=self.f.transport(*args,**kw)
            original=conn.request.side_effect
            def send(method,path,*,body,headers):
                original(method,path,body=body,headers=headers)
                spec=json.loads(body)["text"]["format"]["schema"]
                self.assertIn("inbox_for",spec["required"])
                doc=json.loads(conn.getresponse.return_value.getvalue())
                part=doc["output"][-1]["content"][0]
                part["text"]=json.dumps(dict(json.loads(part["text"]),inbox_for="Bina Voss",report="Ready already!"))
                conn.getresponse.return_value=reply(doc)
            conn.request.side_effect=send
            return conn
        with patch.object(cloud_provider,"HTTPSConnection",side_effect=transport):
            self.assertTrue(self.f.tick(self.f.worker))
        with store.database(self.path) as db:
            first=org_chat.history(db,self.now,"dm:coordinator")["items"][-1]
            self.assertIn("queued",first["body"])
            self.assertNotIn("Ready already",first["body"])
        self.assertFalse(self.contacts())
        self.tick(5)
        self.tick(5)
        with store.database(self.f.cold().swarm.db_path) as db:
            history=org_chat.history(db,self.now,"dm:coordinator")["items"]
            self.assertEqual(len(history),3)
            self.assertEqual(history[-1]["reply_to"],message["event_id"])
            self.assertIn("name@example.invalid",history[-1]["body"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],1)
        self.assertEqual(len(self.created),1)

    def test_account_cap_pauses_only_that_connection_and_keeps_verified_mail_active(self):
        self.setup_mail("botsinbox")
        self.f.action("resource",action="save",slot="agentmail:auxpow",revision=0,value=self.key)
        self.f.start(12)
        with patch.object(org_botsinbox,"provision",side_effect=org_mail.MailCapacity()) as full:
            self.tick(1)
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_enrollment SET plan='agentmail:auxpow',decided_at=? WHERE member_id='auxpow'",(self.now,))
            self.tick(3601)
            full.assert_called_once()
        self.assertIn("auxpow",self.contacts())
        self.assertTrue(self.f.action("resources")["providers"]["botsinbox"]["existing_only"])

    def test_agent_chooses_on_normal_turn_and_unrelated_signup_keeps_owner_reply(self):
        from studio import cloud_provider
        from tests.test_cloud_provider import reply
        self.setup_mail(actor="auxpow")
        self.f.start(12)
        self.f.action("message",version=self.f.owner.settings()["version"],request_id="diagram",
                      member_id="coordinator",body="Who should review the diagram?")
        observed=[]
        def transport(*args,**kw):
            conn=self.f.transport(*args,**kw)
            original=conn.request.side_effect
            def send(method,path,*,body,headers):
                original(method,path,body=body,headers=headers)
                observed.append(json.loads(json.loads(body)["input"]))
                doc=json.loads(conn.getresponse.return_value.getvalue())
                part=doc["output"][-1]["content"][0]
                part["text"]=json.dumps(dict(json.loads(part["text"]),email_plan="agentmail"))
                self.tick(1)
                conn.getresponse.return_value=reply(doc)
            conn.request.side_effect=send
            return conn
        with patch.object(cloud_provider,"HTTPSConnection",side_effect=transport):
            self.assertTrue(self.f.tick(self.f.worker))
        self.assertEqual(observed[0]["you"]["id"],"coordinator")
        self.assertIn("agentmail",observed[0]["email_setup"])
        self.assertNotIn("botsinbox",observed[0]["email_setup"])
        self.assertEqual(self.contacts(),{"auxpow":"name@example.invalid"})
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT status,charged FROM org_turns"),[("completed",1)])
        self.assertEqual(self.f.rows(self.f.cold(),"SELECT plan FROM org_enrollment WHERE member_id='coordinator'"),
                         [("agentmail",)])

    def test_an_unresolved_choice_reopens_when_new_options_arrive(self):
        from studio import org_inboxes
        self.f.action("resource",action="save",slot="agentmail",revision=0,value=self.key)
        def choices(actor,delay=0,plan=None):
            schema={"properties":{},"required":[]}
            context={}
            with store.database(self.path,write=True) as db:
                org_inboxes.prepare(db,actor,context,schema,self.now+delay)
                if plan:
                    org_inboxes.acknowledge(db,actor,self.now+delay,context,dict(email_plan=plan))
            return schema["properties"].get("email_plan",{}).get("enum",[])
        for actor,plan in (("protocol","manager"),("spanish-glossary","defer"),("engineering","unknown")):
            self.assertEqual(choices(actor,plan=plan),["agentmail","manager","defer"])
            self.assertFalse(choices(actor,10))
            self.assertIn("agentmail",choices(actor,86401))
        self.f.action("resource",action="remove",slot="agentmail",revision=1)
        self.assertFalse(choices("auxpow"))
        self.f.action("resource",action="save",slot="botsinbox",revision=0,value=self.key)
        for actor in ("protocol","spanish-glossary","engineering"):
            self.assertEqual(choices(actor,60),["botsinbox","manager","defer"])

    def test_opt_in_then_one_verified_inbox_survives_restart(self):
        self.setup_mail()
        self.tick()
        self.assertEqual(self.created,[])
        self.f.start(12)
        self.tick()
        self.tick(20)
        self.assertEqual(len(self.created),1)
        self.assertEqual(self.contacts(),{"protocol":"name@example.invalid"})
        for member in ("protocol","coordinator"):
            response=self.f.cold().owner_action("messages",{},member)
            self.assertEqual(response.status_code,200)
            self.assertNotIn(self.key,response.body.decode())
            self.assertEqual(json.loads(response.body).get("email"),self.contacts().get(member))
        self.f.action("resource",action="remove",slot="agentmail",revision=1)
        self.assertFalse(self.contacts())

    def test_ambiguous_create_reuses_id_without_repeating_a_member_turn(self):
        self.setup_mail()
        self.f.start(12)
        send=self.request
        def lost(*a,**kw):
            send(*a,**kw)
            raise OSError("lost after creation")
        with patch.object(org_mail,"_request",side_effect=lost):
            self.tick()
        self.assertFalse(self.contacts())
        self.tick(600)
        self.assertEqual(len(self.created),1)
        self.tick(3001)
        self.assertEqual(len(self.created),2)
        self.assertEqual(self.created[0],self.created[1])
        self.assertIn("protocol",self.contacts())
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_list_does_not_authorize_creation_after_stop(self):
        self.setup_mail("botsinbox")
        self.f.start(12)
        def pause(*args):
            self.f.stop()
            return {},set()
        with patch.object(org_botsinbox,"_inboxes",side_effect=pause) as listing,patch.object(org_mail,"_request") as send:
            self.tick()
            listing.assert_called_once()
            send.assert_not_called()
        self.assertEqual(self.contacts(),{})

    def test_removing_a_provider_during_confirmation_discards_the_result(self):
        self.setup_mail()
        self.f.start(12)
        def remove(*a,**kw):
            self.f.action("resource",action="remove",slot="agentmail",revision=1)
            return dict(handle="new@example.invalid",account_id="new")
        with patch.object(org_mail,"provision",side_effect=remove):
            self.tick()
            self.tick(200)
        self.assertEqual(self.contacts(),{})

    def test_retiring_an_applicant_during_creation_never_enrolls_the_successor(self):
        self.setup_mail("botsinbox","auxpow")
        self.f.start(12)
        def leave(*a,**kw):
            with store.database(self.path,write=True) as db:
                self.new=store.retire(db,self.now,store.member(db,"auxpow"),"Change role",True,owner=True)
            return dict(handle="previous@example.invalid",account_id="previous")
        with patch.object(org_botsinbox,"provision",side_effect=leave) as provision:
            self.tick()
            self.tick(300)
            self.assertEqual(provision.call_count,1)
        self.assertFalse(self.contacts())
        with store.database(self.path) as db:
            self.assertIsNone(db.execute("SELECT decided_at FROM org_enrollment WHERE member_id=?",(self.new,)).fetchone()[0])

    def test_stop_during_setup_never_records_an_unconfirmed_inbox(self):
        self.setup_mail()
        self.f.start(12)
        def stop(*a,**kw):
            self.f.action("control",action="stop",version=self.f.owner.settings()["version"],request_id="stop-inbox")
            return dict(handle="stale@example.invalid",account_id="stale")
        with patch.object(org_mail,"provision",side_effect=stop) as provision:
            self.tick()
            self.tick(300)
            self.assertEqual(provision.call_count,1)
        self.assertFalse(self.contacts())
