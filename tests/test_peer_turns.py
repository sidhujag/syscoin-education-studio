"""Existing hosted schedule, owner DMs and scoped posts using an isolated board adapter."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_provider, cloud_tools, org_lineage, org_peers, org_peer_turns, org_store as store
from tests import test_org_runtime as fixture
from tests.test_cloud_provider import reply, response


NEED = dict(kind="opportunity",target=0,title="Build log comparison",
            body="Are the two rollup clients emitting the same event?",
            detail="One matching trace from each client.")
NOTE = dict(kind="recipe",target=5,title="Compare event IDs",detail="Local public examples",
            body="Sort by event ID, then check transaction hashes.")
IDEA = dict(kind="record",target=6,title="Check both releases",body="Try a second version pair.",detail="")


def card(key,kind,**changes):
    return dict(dict(id=key,kind=kind,state="active",actor="flint",audience="studio",
                     title="Public check",body="Compare events on two nodes.",created=fixture.NOW-70,
                     target=0,source="Example",checks=2,uses=1,recommended=True,reason="Reused",
                     independent=True,artifact="Never send artifacts.",receipt="No raw receipts."),**changes)


class PeerTurns(TestCase):
    def setUp(self):
        f = self.f = fixture.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.wake("rpc")
        self.records = [card(7,"evidence",target=6,result="rejected"),
                        card(6,"contribution",target=5,format="recipe"),
                        card(5,"opportunity",state="open",expected="Two traces")]
        self.grant = "hidden-operator-grant"
        self.enterContext(patch.object(org_peers,"grant",side_effect=lambda *args:self.grant))
        self.read = self.enterContext(patch.object(org_peers,"summary",side_effect=self.summary))
        self.send = self.enterContext(patch.object(org_peers,"publish",return_value=dict(id=8,state="active")))

    def wake(self,actor):
        self.f.update("UPDATE org_minds SET next_at=?,review_at=0",self.f.now+86400)
        self.f.update("UPDATE org_minds SET next_at=0 WHERE id=?",actor)

    def summary(self,db,actor,now,*,limit=12):
        if self.grant:
            return dict(actor=actor,goal="goal:abc",grant=self.grant,now=now,
                        counts=dict(open=1,checked=2,uses=1,attention=1,active=1),
                        records=deepcopy(self.records[:limit]))

    def test_opportunity_on_one_regular_staff_turn_no_additional_wake(self):
        self.assertTrue(self.f.tick(peer=NEED))
        self.assertEqual(self.f.usage()["calls"],1)
        self.assertFalse(self.f.tick(after=10))
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1:],("rpc",self.f.now-10,self.grant,"turn-1",
             dict(kind="opportunity",title=NEED["title"],body=NEED["body"],expected=NEED["detail"])))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE unread=1")[0],0)

    def test_schema_and_bounded_view_in_real_provider_adapter(self):
        self.records[:0] = [card(8,"contribution",state="held",body="No longer available.")]
        self.f.swarm.org_api_request = cloud_provider.Provider(lambda:"offline-fixture")
        result=dict(title="Offer",report="I compared two exported logs.",focus="Check a third log.",
                    outlook="",memory="",signal="progress",revisit_minutes=60,messages=[],read="",
                    reference="",project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),peer=NOTE)
        with patch.object(cloud_provider,"HTTPSConnection") as connection:
            http=connection.return_value
            http.getresponse.return_value=reply(response(result))
            self.assertTrue(self.f.tick())
            http.request.assert_called_once()
            wire=json.loads(http.request.call_args.kwargs["body"])
        self.assertIn("peer",wire["text"]["format"]["schema"]["required"])
        self.assertIn("ignore",wire["instructions"])
        board=json.loads(wire["input"])["peer_board"]
        self.assertEqual({r["id"] for r in board["recent"]},{5,6,7})
        for secret in (self.grant,"No longer available.","No raw receipts.","Never send artifacts."):
            self.assertNotIn(secret,str(wire))
        self.assertEqual(self.send.call_args.args[-1],dict(kind="contribution",format="recipe",
            title=NOTE["title"],body=NOTE["body"],source=NOTE["detail"],target=5))

    def test_manager_suggests_and_sends_ordinary_support_without_assigning(self):
        self.wake("engineering-team")
        self.assertTrue(self.f.tick(peer=IDEA,messages=[fixture.mail("rpc")]))
        _,_,ctx,_,prompt=self.f.request.call_args.args
        self.assertIn("drift",prompt)
        self.assertEqual(ctx["peer_board"]["recent"][0]["result"],"rejected")
        self.assertEqual(ctx["peer_board"]["counts"]["uses"],1)
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"rpc")
        self.assertEqual(self.send.call_args.args[-1],
                         {k:v for k,v in IDEA.items() if k!="detail"})
        self.assertFalse(self.f.rows("SELECT * FROM org_projects"))

    def test_unformed_and_direct_owner_replies_unchanged(self):
        self.grant=None
        self.f.tick()
        _,_,packet,schema,prompt=self.f.request.call_args.args
        self.assertNotIn("peer_board",packet)
        self.assertNotIn("peer",schema["properties"])
        self.assertNotIn("@peers",prompt)
        self.grant="eligible"
        self.f.ask("rpc","Where is the public example?")
        self.f.tick(after=10,report="It is in the guide.")
        self.assertNotIn("peer_board",self.f.sent[-1])
        self.assertNotIn("peer",self.f.request.call_args.args[3]["properties"])
        self.assertEqual(self.f.one("SELECT body FROM org_events JOIN org_chat_answers ON id=report")[0],
                         "It is in the guide.")
        self.send.assert_not_called()

    def test_idle_board_churn_does_not_cancel_progress(self):
        self.assertTrue(self.f.tick(peer=None,during=lambda:self.records.insert(0,card(9,"record"))))
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns")),("completed",1))
        self.send.assert_not_called()

    def test_lost_scope_and_owner_stop_before_commit(self):
        self.f.tick(peer=NEED,during=lambda:setattr(self,"grant","another-role"))
        self.assertEqual(self.f.one("SELECT status FROM org_turns")[0],"interrupted")
        self.wake("rpc")
        self.f.tick(after=10,peer=NEED,during=self.f.stop)
        self.assertEqual([r[0] for r in self.f.rows("SELECT status FROM org_turns")],["interrupted"]*2)
        self.send.assert_not_called()

    def test_stale_publication_cannot_steal_a_message_or_leak_its_error(self):
        def stale(db,*args):
            store.event(db,self.f.now,"rpc","peer","Partial write")
            raise store.Conflict("sensitive data")
        self.send.side_effect=stale
        self.f.tick(peer=NOTE,report="A separate result.",messages=[fixture.mail("engineering-team")],
                    during=lambda:self.f.ask("rpc","How far did you get?"))
        self.assertEqual(self.f.one("SELECT status FROM org_turns")[0],"completed")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE title='Partial write' OR body LIKE '%sensitive%'"))
        self.assertEqual(self.f.one("SELECT body FROM org_events WHERE kind='progress'")[0],"A separate result.")
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"engineering-team")
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE member_id='owner'")[0],1)

    def test_private_memory_and_previous_dm_cannot_be_republished(self):
        sentence="Orchid plans require the eastern staging backup."
        with store.database(self.f.path,write=True) as db:
            store.remember(db,self.f.now,"owner","personal",store.member(db,"rpc"),"note",
                           "Planning",sentence,"My notebook")
        self.f.tick(peer=dict(NEED,detail="Check this first. "+sentence))
        self.assertIn(sentence,str(self.f.sent[-1]["memory"]))
        dm="The second replica belongs to the private study."
        self.f.ask("rpc",dm)
        self.f.tick(after=10)
        self.wake("rpc")
        self.f.tick(after=10,peer=dict(NOTE,body=dm))
        self.assertIn(dm,str(self.f.sent[-1]))
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE title='Peer post held'")),2)
        self.send.assert_not_called()

    def test_short_private_label_and_team_only_text_stay_private(self):
        with store.database(self.f.path,write=True) as db:
            store.remember(db,self.f.now,"owner","personal",store.member(db,"rpc"),"note",
                           "Test labels","Marigold7","My notebook")
        self.f.tick(peer=dict(NEED,title="Please check MARIGOLD7"))
        self.assertIn("Marigold7",str(self.f.sent[-1]["memory"]))
        self.records[0].update(audience="team",body="Mainsail accepted the smaller fixture.")
        self.wake("rpc")
        self.f.tick(after=10,peer=dict(NEED,body=self.records[0]["body"]))
        self.send.assert_not_called()

    def test_no_copy_of_reviewed_evidence_outside_its_withdrawal_path(self):
        from tests import test_org_review_memory as review
        t=review.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        job,source=t.result()
        t.turn(t.boss,quality=review.q.vote(job),memory=review.NOTE)
        packet=t.turn(t.boss,peer=dict(NOTE,detail=review.FACT))
        self.assertIn(review.FACT,str(packet["memory"]))
        self.assertIn("peer_board",packet)
        self.assertTrue(t.f.rows("SELECT 1 FROM org_events WHERE title='Peer post held'"))
        t.withdraw(source)
        self.send.assert_not_called()

    def test_lookup_never_enables_forwarding_the_returned_material(self):
        f=self.f
        f.swarm.org_cloud_engineering=True
        with store.database(f.path,write=True) as db:
            store.remember(db,f.now,"owner","personal",store.member(db,"rpc"),"note",
                           "Field test","Marigold7","My notebook")
        def provider(*args,**kwargs):
            if "continuation" not in kwargs:
                kwargs["before_send"]()
                return cloud_tools.Search("@personal","search_1",[]),fixture.USAGE
            self.assertIn("Marigold7",str(kwargs["continuation"][1]["matches"]))
            return f.provider(*args,**kwargs)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        f.swarm.org_api_request=request
        f.tick(peer=dict(IDEA,body="Inspect Marigold7."))
        self.assertEqual(request.call_count,2)
        self.assertEqual([r[0] for r in f.rows("SELECT status FROM org_turns")],["completed"]*2)
        self.send.assert_not_called()

    def test_unlisted_and_exclusive_target_held(self):
        self.records[2]["exclusive"]=True
        for action in (NOTE,dict(IDEA,target=33),dict(NEED,target=5)):
            self.wake("rpc")
            self.f.tick(after=10,peer=action)
        self.send.assert_not_called()
        self.assertEqual(len(self.f.rows("SELECT id FROM org_events WHERE title='Peer post held'")),3)

    def test_no_offer_in_protected_contexts(self):
        with store.database(self.f.path) as db:
            who=store.member(db,"rpc")
            for key in ("reading_project","simulation","voice_request","group_request","decision_request",
                        "team_check","owner_followups","quality_inbox","huddle","coaching_request"):
                ctx={"you":{"id":"rpc"},key:{"body":"Protected"}}
                with self.subTest(context=key):
                    self.assertEqual(org_peer_turns.offer(db,who,ctx,{},org_lineage.Inputs(),
                                                         self.f.now,1,browse=True),"")
                    self.assertEqual(cloud_tools.search(db,who,"@peers",None,org_lineage.Inputs(),[],
                                                         self.f.now,context=ctx),{"matches":[]})
        self.read.assert_not_called()

    def test_manager_read_requires_the_current_private_owner_thread(self):
        key=self.f.ask("engineering")
        with store.database(self.f.path) as db:
            who=store.member(db,"engineering")
            request=dict(id=key,body="Question",sender="owner",kind="message")
            for messages,extra in (([dict(request,id=key+1)],{}),([request],{"group_request":{}}),
                                   ([request],{"voice_request":{"source":"Studio call"}})):
                ctx=dict(you={"id":"engineering"},messages=messages,**extra)
                self.assertEqual(cloud_tools.search(db,who,"@peers",None,org_lineage.Inputs(),[],
                                                     self.f.now,context=ctx),{"matches":[]})
        self.read.assert_not_called()

    def ask_board(self,actor,*,during=None):
        f=self.f
        self.wake(actor)
        f.swarm.org_cloud_engineering=True
        f.ask(actor,"Which shared method needs another check?")
        def provider(*args,**options):
            self.assertNotIn("peer",args[3]["properties"])
            self.assertNotIn("peer_board",args[2])
            if "continuation" not in options:
                self.assertIn("@peers",args[4])
                self.assertTrue(options["lookup"])
                options["before_send"]()
                return cloud_tools.Search("@peers","search_board",[]),fixture.USAGE
            board=options["continuation"][1]["peer_board"]
            self.assertIn("rejected",str(board))
            self.assertNotIn(self.grant,str(board))
            f.now+=10
            return f.provider(*args,**options)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        f.swarm.org_api_request=request
        f.tick(report="The event comparison needs another check.",during=during)
        self.assertEqual(request.call_count,2)
        self.send.assert_not_called()

    def test_manager_owner_lookup_stays_read_only_across_clock_change(self):
        self.ask_board("engineering")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_chat_answers")[0],1)

    def test_changed_owner_lookup_interrupts_stale_reply(self):
        self.ask_board("coordinator",during=lambda:self.records.pop(0))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_chat_answers")[0],0)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
