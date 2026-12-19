"""Signed placements and actual hosted decisions in one temporary Studio."""
from unittest import TestCase
from unittest.mock import Mock

from studio import agent_arrival, cloud_assembly, cloud_provider, cloud_tools, org_arrivals, org_formation, org_peers
from studio import org_brain, org_store as store
from studio.agent import Agent
from tests import test_org_runtime as fixture
from tests.test_org_formation import place
from tests.test_peer_turns import IDEA, NEED, NOTE


class FormedTurns(TestCase):
    def setUp(self):
        self.f=f=fixture.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def form(self):
        f=self.f
        self.clients={}
        batch="f"*32
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0")
            names={}
            for actor in ("coordinator","engineering","rpc","engineering-tools"):
                who=store.member(db,actor)
                names[actor]=who["name"]
                client=Agent.create(f.path.parent/actor,who["name"])
                self.clients[actor]=client
                invitation=org_arrivals.invite(db,f.now,batch=batch,sponsor=actor,
                    identity=client.identity,public_key=agent_arrival.public_key(client))
                profile=dict(name=client.name,role=who["role"],region="Global",
                             qualifications="Log analysis",introduction="I compare public logs.")
                joined=agent_arrival.join(client,invitation,profile,lambda req:org_arrivals.exchange(db,f.now,req))
                self.assertEqual(joined["state"],"submitted")
            ids={row["name"]:row["application"] for row in org_formation.packet(db,batch,f.now)["applications"]}
            manager=ids[names["engineering"]]
            plan=[place(manager,"founder","engineering","manager","Build lead")]
            plan.extend(place(ids[names[actor]],manager,"engineering",role="Build analyst")
                        for actor in ("rpc","engineering-tools"))
            self.assertEqual(org_formation.apply(db,batch,f.now,dict(placements=plan))["placed"],4)
            db.execute(cloud_assembly._TABLE)
            db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                          VALUES(?,'active',?,1,'fixture','offline','test-hosted',1,1)""",(batch,f.now))
            db.execute("UPDATE org_control SET enabled=1")

    def ordinary(self,actor,**answer):
        f=self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        f.update("UPDATE org_minds SET next_at=0 WHERE id=?",actor)
        self.assertTrue(f.tick(after=10,**answer))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)
        return f.sent[-1]

    def board(self):
        with store.database(self.f.path) as db:
            return org_peers.owner(db,self.f.now)["records"]

    def test_demo_has_no_implicit_offer(self):
        self.assertNotIn("peer_board",self.ordinary("rpc"))
        self.assertNotIn("peer",self.f.request.call_args.args[3]["properties"])

    def test_volunteer_and_improvement_without_coordinator_or_new_inference(self):
        self.form()
        self.assertEqual(self.ordinary("rpc",peer=NEED)["peer_board"]["recent"],[])
        need,=self.board()
        self.assertEqual((need["actor"],need["expected"]),("rpc",NEED["detail"]))
        self.f.restart()
        packet=self.ordinary("engineering-tools",peer=dict(NOTE,target=need["id"]))
        self.assertEqual(packet["peer_board"]["recent"][0]["title"],NEED["title"])
        recipe,_=self.board()
        self.assertEqual((recipe["target"],recipe["format"],recipe["checks"],recipe["uses"]),
                         (need["id"],"recipe",0,0))
        self.f.restart()
        packet=self.ordinary("engineering",peer=dict(IDEA,target=recipe["id"]))
        self.assertIn(NOTE["body"],str(packet["peer_board"]))
        idea,_,_=self.board()
        self.assertEqual((idea["kind"],idea["target"]),("record",recipe["id"]))
        self.assertEqual(self.f.usage()["calls"],3)
        self.assertEqual(self.f.request.call_count,3)
        self.assertFalse(self.f.tick(after=10))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE unread=1")[0],0)

    def test_an_unrelated_addition_does_not_displace_a_chosen_target(self):
        self.form()
        self.ordinary("rpc",peer=NEED)
        need,=self.board()
        def observe():
            with store.database(self.f.path,write=True) as db:
                grant=org_peers.summary(db,"engineering",self.f.now)["grant"]
                org_peers.publish(db,"engineering",self.f.now,grant,"churn",
                                  dict(kind="record",title="Trace formats",body="Check the next release too."))
        self.ordinary("engineering-tools",peer=dict(NOTE,target=need["id"]),during=observe)
        receipt,other,_=self.board()
        self.assertEqual((receipt["target"],other["title"]),(need["id"],"Trace formats"))
        self.assertEqual(self.f.usage()["calls"],2)

    def test_closed_opportunity_does_not_cancel_an_independent_handoff_or_retry(self):
        self.form()
        self.ordinary("rpc",peer=NEED)
        need,=self.board()
        def close():
            with store.database(self.f.path,write=True) as db:
                grant=org_peers.grant(db,"rpc",self.f.now)
                data=dict(action="close",grant=grant,target=need["id"],operation="close")
                def handler(db,now,row,action,data):
                    self.assertEqual(action,"board")
                    return org_peers.exchange(db,now,row,data,org_arrivals._state(db,row))
                def transport(req):
                    return org_arrivals.exchange(db,self.f.now,req,handler=handler)
                response=agent_arrival.call(self.clients["rpc"],"board",data,transport)
                self.assertEqual(response["result"]["state"],"closed")
        self.ordinary("engineering-tools",peer=dict(NOTE,target=need["id"]),during=close,
                      messages=[fixture.mail("engineering")])
        self.f.restart()
        self.assertEqual([row["state"] for row in self.board()],["closed"])
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"engineering")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE title='Peer post held'")[0],1)
        self.assertEqual([t[0] for t in self.f.rows("SELECT status FROM org_turns")],["completed"]*2)
        self.assertEqual(self.f.usage()["calls"],2)

    def read(self,actor,*,owner=False):
        self.form()
        f=self.f
        details="Check the labels. "*24+"Only the second log has a matching hash."
        with store.database(f.path,write=True) as db:
            grant=org_peers.grant(db,"rpc",f.now)
            for i in range(6):
                org_peers.publish(db,"rpc",f.now,grant,"record-"+str(i),
                                  dict(kind="record",title="Trace "+str(i),body=details if i==5 else "Compare."))
        f.restart()
        f.swarm.org_cloud_engineering=True
        if owner:
            f.ask(actor,"What was the first shared example?")
        def provider(*args,**options):
            self.assertIn("@peers",args[4])
            self.assertEqual("peer" in args[3]["properties"],not owner)
            if "continuation" not in options:
                if not owner:
                    self.assertEqual(len(args[2]["peer_board"]["recent"]),4)
                    self.assertNotIn("Check the labels.",str(args[2]["peer_board"]))
                options["before_send"]()
                return cloud_tools.Search("@peers","search_board",[]),fixture.USAGE
            board=options["continuation"][1]["peer_board"]
            self.assertEqual(len(board["recent"]),6)
            self.assertEqual(board["recent"][0]["body"],details)
            self.assertNotIn(grant,str(board))
            self.assertNotIn("now",board)
            f.now+=15
            return f.provider(*args,**options)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        f.swarm.org_api_request=request
        self.ordinary(actor,report="Trace 0 was the first example.",**({} if owner else dict(peer=NEED)))
        self.assertEqual(len(self.board()),6)
        self.assertEqual(request.call_count,2)
        self.assertEqual(f.one("SELECT count(*) FROM org_chat_answers")[0],int(owner))
        self.assertEqual([t[0] for t in f.rows("SELECT status FROM org_turns")],["completed"]*2)

    def test_staff_can_read_more_shared_work_without_publishing_the_lookup(self):
        self.read("engineering-tools")

    def test_owner_can_ask_aster_about_shared_work_across_clock_change(self):
        self.read("coordinator",owner=True)

    def test_first_quiet_staff_recall_follows_new_direction_without_copying_private_notes(self):
        self.form()
        f=self.f
        self.ordinary("engineering-tools",peer=NEED)
        private="Amethyst labels are for Helios trials."
        with store.database(f.path,write=True) as db:
            def remember(actor,text):
                return store.remember(db,f.now,"owner","personal",store.member(db,actor),
                                      "note","Marker",text,"Notebook")
            old=remember("rpc",private)
            remember("rpc","Leave room for captions.")
            remember("rpc","Check punctuation.")
            remember("engineering-tools","Amethyst labels for someone else.")
            db.execute("UPDATE org_minds SET focus='Check margins.'")
        f.owner_action("stop")
        f.owner_action("start",goal="Review amethyst.",budget=96,concurrency=1,_ceiling=1,_deployment="")
        f.restart()
        f.swarm.org_index=None
        self.ordinary("coordinator")
        packet=self.ordinary("rpc",peer=dict(NEED,body=private))
        self.assertEqual(packet["peer_board"]["recent"],[])
        self.assertEqual(packet["direction"],"Review amethyst.")
        self.assertIn(old,[r["id"] for r in packet["memory"]])
        self.assertNotIn("someone else",str(packet))
        self.assertFalse(self.board())
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE title='Peer post held'")[0],1)
        f.ask("rpc","Should I check the margins?")
        packet=self.ordinary("rpc")
        self.assertNotIn(old,[r["id"] for r in packet["memory"]])
        self.assertNotIn("peer_board",packet)

    def test_current_only_and_blind_reader_keep_normal_recall_limits(self):
        self.form()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_control SET goal='Review amethyst.'")
            who=store.member(db,"rpc")
            store.remember(db,self.f.now,"owner","personal",who,"note","Marker",
                           "Amethyst means draft.","Notebook")
            index=Mock()
            limited,_,_=org_brain.prepare(db,who,{},self.f.now,index=index,include_history=False,
                                          staff_direction=True)
            self.assertEqual(limited["direction"],"Review amethyst.")
            self.assertNotIn("means draft",str(limited))
            index.query.assert_not_called()
            db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
            index.query.return_value=None
            blind,_,_=org_brain.prepare(db,store.member(db,"rpc"),{},self.f.now,index=index,
                                        staff_direction=True)
            self.assertTrue(blind["simulation"])
            self.assertNotIn("amethyst",str(blind).lower())
            self.assertNotIn("amethyst",str(index.query.call_args_list).lower())
            self.assertIsNone(org_peers.grant(db,"rpc",self.f.now))
