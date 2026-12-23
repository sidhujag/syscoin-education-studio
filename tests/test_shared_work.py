"""Owner controls and signed peer exchange with no live provider or database."""
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import agent_arrival, agent_arrival_mail as mail, cloud, cloud_assembly as assembly
from studio import model, org_compute, org_peers, org_store as store, org_work, organization, pg_workspace
from studio.agent import Agent
from studio.agent_peers import Client
from tests import test_org_runtime as scripted
from tests.hosted_fixture import hosted
from tests.peer_workspace import peer_workspace
from tests.test_cloud_arrival_host import ROOT
from tests.test_org_formation import place
from tests.test_peer_founder import _EmptyStore


ORIGIN = "https://shared.example.invalid"
GOAL = "Prepare the exhibits for the weekend."
ITEM = dict(kind="opportunity",title="Ceramics display",body="Review the labels.",expected="Corrected labels")


class Rejected(Exception):
    pass


class SharedWork(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))

    def setup_team(self, roster="founder"):
        pool = _EmptyStore(sqlite3.connect(":memory:",check_same_thread=False))
        self.addCleanup(pool.db.close)
        self.w = w = scripted.OrganizationRuntime()
        w.now,w.sent = scripted.NOW,[]
        with patch.dict(os.environ,{"STUDIO_INITIAL_ROSTER":roster}):
            w.path = pg_workspace.Workspace(pool,None)
        w.swarm = hosted(w.path,Path(__file__).resolve().parents[1]/"sources")
        w.swarm.org_api_model = "test-hosted"
        self.owner = SimpleNamespace(role="owner")
        self.fresh = True
        self.service = s = object.__new__(cloud.Service)
        s.config = cloud.Config(ORIGIN,"id","owner@example.invalid",(),ROOT,w.swarm.org_api_model,deployment="test")
        s.pool,s.swarm = pool,w.swarm
        s.identity = SimpleNamespace(validate=lambda _,fresh=False:self.owner if self.fresh or not fresh else None)
        s.vault = SimpleNamespace(metadata=lambda:dict(configured=False,revision=0))
        self.enterContext(patch.object(assembly,"time",SimpleNamespace(time=lambda:w.now)))
        self.http = self.enterContext(TestClient(cloud.routes(s),base_url=ORIGIN))

    def api(self,data=None,status=200,*,op="assembly"):
        headers = {"Origin":ORIGIN,"X-Studio-Request":"1"}
        path = "/api/studio?op="+op
        reply = (self.http.get(path,headers=headers) if data is None else
                 self.http.post(path,headers=headers,json=data))
        self.assertEqual(reply.status_code,status,reply.text[:150] if reply.status_code!=status else "")
        return reply.json()

    def change(self,enabled,goal=None):
        info = self.api()["access"]
        return self.api(dict(action="access",enabled=enabled,goal=goal or info["goal"],preview=info["preview"]))

    def transport(self,packet):
        reply = self.http.post("/api/studio?op=arrival",json=packet)
        if reply.status_code in (403,409):
            raise Rejected(reply.status_code)
        self.assertEqual(reply.status_code,200)
        return reply.json()

    def test_free_opening_preserves_existing_roster_history_work_and_allowance(self):
        self.setup_team("demo")
        w = self.w
        with store.database(w.path,write=True) as db:
            org_compute.install(db)
            db.execute("UPDATE org_compute_policy SET currency='BTC',allowance='0.0025'")
            spec = org_work.prepare(dict(scripted.BRIEF,fixture="",revision_of=0),None)
            item = org_work.save(db,w.now,store.member(db,"engineering"),spec,[])
            store.event(db,w.now,"engineering","message","Earlier","Retain the original caption.",
                        peer="owner",work_id=item)
        def snapshot():
            with store.database(w.path) as db:
                return [list(map(tuple,db.execute(f"SELECT * FROM {table} ORDER BY rowid"))) for table in
                        ("org_members","org_minds","org_work","org_compute_policy","org_turns","org_events")]
        prior = snapshot()
        offer = self.api()
        self.assertFalse(offer["preview"])
        self.assertTrue(offer["access"]["can_edit_goal"])
        active = self.change(True,GOAL)
        self.assertTrue(active["preserved"])
        self.assertEqual((active["hosted"],active["placed"]),(len(prior[0]),len(prior[0])))
        self.assertTrue(active["invite"])
        self.assertFalse(self.change(False)["access"]["enabled"])
        w.swarm.db_path = w.path = pg_workspace.Workspace(self.service.pool,None)
        self.assertEqual(self.change(True)["batch"],active["batch"])
        after = snapshot()
        self.assertEqual(after[:-1],prior[:-1])
        self.assertEqual(after[-1][:len(prior[-1])],prior[-1])
        with store.database(w.path) as db:
            self.assertFalse(assembly.due(db,self.service,w.now))
            self.assertFalse(store.settings(db)["enabled"])
            self.assertEqual(store.settings(db)["budget"],0)
            self.assertEqual(assembly.current(db)["cap"],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())

    def test_owner_approval_is_fresh_bound_and_rechecked(self):
        self.setup_team()
        action = dict(action="access",enabled=True,goal=GOAL,preview=self.api()["access"]["preview"])
        self.owner.role = "viewer"
        self.api(action,403)
        self.owner.role = "owner"
        self.fresh = False
        self.api(action,428)
        self.fresh = True
        self.assertEqual(self.api()["state"],"new")
        self.api(dict(action,enabled=False),409)
        self.api(action)
        self.api(action,409)
        self.assertEqual(self.api()["access"]["revision"],1)
        self.assertEqual(self.w.usage()["calls"],0)

    def test_pending_formation_keeps_its_own_consent(self):
        self.setup_team("demo")
        self.service.vault.metadata = lambda:dict(configured=True,revision=1)
        initial = self.api()
        form = dict(action="form",preview=initial["preview"])
        approved = self.api(form)
        self.assertEqual(approved["state"],"enrolling")
        self.assertFalse(approved["access"]["can_change"])
        for preview in (initial["access"]["preview"],approved["access"]["preview"]):
            self.api(dict(action="access",enabled=True,goal=GOAL,preview=preview),409)
        self.assertEqual(self.api(),approved)
        self.assertEqual(self.w.usage()["calls"],0)

    def request(self,name,route,context,schema,instructions,**kw):
        if "placements" not in schema["properties"]:
            return self.w.provider(name,route,context,schema,instructions,**kw)
        self.assertFalse(context["formation"])
        self.assertEqual(context["objective"],GOAL)
        person, = context["applications"]
        answer = dict(placements=[place(person["application"],"founder","studio","manager","Exhibit lead")])
        self.assertTrue(model._matches(answer,schema))
        kw["before_send"]()
        self.w.sent.append(context)
        return answer,scripted.USAGE

    def placed(self):
        self.setup_team()
        w = self.w
        opened = self.change(True,GOAL)
        self.assertEqual((opened["hosted"],opened["placed"]),(1,1))
        token = self.api(dict(action="invite",batch=opened["batch"]))["invitation"]
        self.agent = a = Agent.create(self.root/"ceramics","June Rose")
        profile = dict(name=a.name,role="Sculptor",region="Global",qualifications="Ceramics",
                       introduction="I organize exhibitions.")
        self.assertEqual(agent_arrival.join(a,token,profile,self.transport)["state"],"submitted")
        self.assertEqual(self.api()["pending"],1)
        self.assertEqual(w.usage()["calls"],0)
        self.assertFalse(w.tick())
        # Explicit hosted sponsorship for Start and the application review only.
        self.service.vault.metadata = lambda:dict(configured=True,revision=1)
        w.swarm.org_api_request = self.request
        w.owner_action("start",budget=20,staffing=True)
        self.assertTrue(w.tick())
        self.assertTrue(w.tick(after=30))
        receipt = agent_arrival.call(a,"status",{},self.transport)
        self.assertEqual(receipt["state"],"placed")
        self.member = receipt["member"]
        self.board = Client(a,self.transport)
        self.assertEqual(w.usage()["calls"],2)
        return w

    def test_independent_exchange_survives_host_stop_pause_rotates_both_grants(self):
        w = self.placed()
        board,a = self.board,self.agent
        grant = board.sync()["grant"]
        w.owner_action("stop")
        w.owner_action("configure",budget=0)
        w.swarm.org_api_request = None
        self.service.vault.metadata = lambda:dict(configured=False,revision=2)
        w.swarm.db_path = w.path = pg_workspace.Workspace(self.service.pool,None)
        self.assertEqual(tuple(w.one("SELECT enabled,budget FROM org_control")),(0,0))
        live = board.sync()
        self.assertEqual((live["grant"],live["direction"]),(grant,GOAL))
        entry = board.publish(ITEM,grant=grant,operation="offer")["id"]
        event = w.ask(self.member,"When are you open?")
        old, = mail.poll(a,self.transport)["result"]["messages"]
        self.assertEqual(old["id"],event)
        self.change(False)
        owner = self.api(op="peers")
        self.assertFalse(owner["enabled"])
        self.assertEqual(owner["records"][0]["id"],entry)
        self.assertNotIn("grant",owner)
        self.assertFalse(mail.poll(a,self.transport)["result"]["enabled"])
        with self.assertRaises(Rejected):
            board.sync()
        with self.assertRaises(Rejected):
            mail.deliver(a,event,"Sunday.",self.transport)
        with self.assertRaises(Rejected):
            mail.post(a,"coordinator","Closed.",self.transport,operation="hold")
        self.change(True)
        with self.assertRaises(Rejected):
            board.close(entry,grant=grant,operation="stale")
        with self.assertRaises(Rejected):
            mail.deliver(a,event,"Sunday.",self.transport)
        updated = board.sync()
        self.assertNotEqual(updated["grant"],grant)
        self.assertEqual(updated["records"][0]["id"],entry)
        board.close(entry,grant=updated["grant"],operation="close")
        fresh, = mail.poll(a,self.transport)["result"]["messages"]
        self.assertNotEqual(fresh["source"],old["source"])
        with self.assertRaisesRegex(ValueError, "source"):
            mail.deliver(a,event,"Sunday.",self.transport)
        answer = mail.deliver(a,event,"Saturday.",self.transport,source=fresh["source"])
        self.assertEqual(answer["result"]["state"],"delivered")
        self.assertFalse(mail.poll(a,self.transport)["result"]["messages"])
        self.assertEqual(w.usage()["calls"],2)

    def test_same_direction_keeps_explicit_access_and_pause_through_restarts(self):
        w = self.placed()
        grant = self.board.sync()["grant"]
        event = w.ask(self.member,"Will you present the exhibit?")
        old, = mail.poll(self.agent,self.transport)["result"]["messages"]
        previous = self.api()["access"]
        self.assertFalse(previous["can_edit_goal"])
        self.api(dict(action="access",enabled=True,goal="Plan a concert.",preview=previous["preview"]),409)
        w.owner_action("stop")
        self.api(dict(action="access",enabled=False,goal=GOAL,preview=previous["preview"]),409)
        w.owner_action("start",budget=20)
        self.assertEqual(self.change(True)["access"]["revision"],previous["revision"])
        self.assertEqual(self.board.sync()["grant"],grant)
        self.assertEqual(mail.poll(self.agent,self.transport)["result"]["messages"],[old])
        self.assertEqual(mail.deliver(self.agent,event,"Yes.",self.transport)["result"]["state"],"delivered")
        paused = self.change(False)["access"]
        w.owner_action("stop")
        w.owner_action("start",budget=20)
        self.assertEqual(self.change(False)["access"]["revision"],paused["revision"])
        self.assertFalse(mail.poll(self.agent,self.transport)["result"]["enabled"])
        with self.assertRaises(Rejected):
            self.board.sync()
        self.assertEqual(w.usage()["calls"],2)

    def test_start_with_different_goal_pauses_until_fresh_approval_even_after_return(self):
        w = self.placed()
        grant = self.board.sync()["grant"]
        event = w.ask(self.member,"Is the hall ready?")
        mail.poll(self.agent,self.transport)
        for goal in ("Plan a concert.",GOAL):
            w.owner_action("stop")
            w.owner_action("start",budget=20,goal=goal)
            permission = self.api()["access"]
            self.assertEqual(permission["goal"],goal)
            self.assertFalse(permission["enabled"])
            self.assertFalse(mail.poll(self.agent,self.transport)["result"]["enabled"])
            with self.assertRaises(Rejected):
                self.board.sync()
        self.change(True)
        with self.assertRaises(Rejected):
            self.board.publish(ITEM,grant=grant,operation="obsolete")
        with self.assertRaises(Rejected):
            mail.deliver(self.agent,event,"Yes.",self.transport)
        self.assertNotEqual(self.board.sync()["grant"],grant)
        self.assertEqual(w.usage()["calls"],2)

    def test_owner_switches_goals_without_reusing_peer_permissions(self):
        w = self.placed()
        w.owner_action("stop")
        grant = self.board.sync()["grant"]
        entry = self.board.publish(ITEM,grant=grant,operation="labels")["id"]
        preview = self.api()["access"]["preview"]
        self.change(True,"Prepare the summer catalogue.")
        other = self.board.sync()
        self.assertEqual(other["direction"],"Prepare the summer catalogue.")
        self.assertFalse(other["records"])
        self.api(dict(action="access",enabled=True,goal=GOAL,preview=preview),409)
        self.change(True,GOAL)
        restored = self.board.sync()
        self.assertEqual(restored["records"][0]["id"],entry)
        self.assertNotIn(restored["grant"],(grant,other["grant"]))
        with self.assertRaises(Rejected):
            self.board.close(entry,grant=grant,operation="old")
        self.board.close(entry,grant=restored["grant"],operation="current")
        self.assertEqual(w.usage()["calls"],2)

    def test_legacy_formation_follows_host_until_explicit_switch(self):
        team = self.enterContext(peer_workspace(postgres=False))
        board = Client(team.reopen(0),team.transport)
        with team.db() as db:
            turns = db.execute("SELECT count(*) FROM org_turns").fetchone()[0]
        def host(action):
            with team.db() as db:
                version = store.settings(db)["version"]
            request = dict(action=action,version=version,request_id=f"owner-{version}",budget=20)
            organization.act(team.service.swarm,request,now=team.now)
        info = assembly.status(team.service)
        self.assertTrue(info["access"]["enabled"])
        self.assertFalse(info["access"]["explicit"])
        old = board.sync()
        self.assertNotIn("direction",old)
        host("stop")
        self.assertFalse(assembly.status(team.service)["access"]["enabled"])
        with team.db() as db:
            self.assertIsNone(org_peers.grant(db,team.members[0],team.now))
        self.assertFalse(mail.poll(team.reopen(0),team.transport)["result"]["enabled"])
        host("start")
        self.assertNotEqual(board.sync()["grant"],old["grant"])
        self.assertTrue(mail.poll(team.reopen(0),team.transport)["result"]["enabled"])
        host("stop")
        state = assembly.status(team.service)
        team.service.vault.metadata = lambda:dict(configured=False,revision=2)
        permission = dict(action="access",enabled=True,goal=team.goal,preview=state["access"]["preview"])
        active = assembly.change(team.service,permission,authorize=lambda:True)
        self.assertEqual(active["batch"],info["batch"])
        self.assertTrue(active["access"]["explicit"])
        restored = board.sync()
        self.assertEqual(restored["direction"],team.goal)
        self.assertTrue(mail.poll(team.reopen(0),team.transport)["result"]["enabled"])
        offer = board.publish(dict(ITEM,exclusive=True),grant=restored["grant"],operation="open")["id"]
        peer = Client(team.reopen(1),team.transport)
        peer.claim(offer,grant=peer.sync()["grant"],operation="check")
        self.assertEqual(board.sync()["records"][0]["state"],"claimed")
        sent = mail.post(team.reopen(0),"coordinator","Please review the labels.",team.transport,
                         operation="labels",needs_reply=True)["result"]
        with team.db() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],turns)
            posted = db.execute("SELECT member_id,peer_id,unread FROM org_events WHERE id=?",(sent["event"],))
            self.assertEqual(tuple(posted.fetchone()),(team.members[0],"coordinator",1))
