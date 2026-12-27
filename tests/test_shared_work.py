"""Owner access and signed peer exchange, with no hosted model or live provider."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from studio import agent_arrival, agent_arrival_mail as mail, cloud, cloud_assembly as assembly
from studio import org_founder, org_peers, org_store as store, org_work, organization
from studio.agent import Agent
from studio.agent_peers import Client
from tests.independent_fixtures import ROOT, NOW
from tests.native_pg_fixture import native_workspace, reopen_workspace
from psycopg.pq import TransactionStatus
from tests.peer_workspace import peer_workspace

ORIGIN="https://shared.example.invalid"
GOAL="Prepare the exhibits for the weekend."
ITEM=dict(kind="opportunity",title="Ceramics display",body="Review the labels.",expected="Corrected labels")
PROFILE=dict(name="Aster",role="Coordinator",region="Global",qualifications="Review",introduction="Organize the exhibits.")

class Rejected(Exception):
    pass

class SharedWork(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        for target in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Stay offline.")))

    def portal(self, pool, swarm, config, vault):
        self.owner=SimpleNamespace(role="owner",email="owner@example.invalid",expires_at=2**60,fresh_until=2**60)
        self.fresh=True
        self.service=service=object.__new__(cloud.Service)
        service.config,service.pool,service.swarm,service.vault=config,pool,swarm,vault
        # Model the current authenticated session and final control transaction,
        # not an unconditional approval after the staged image is persisted.
        self.session=uuid4().hex
        def validate(token, *, fresh=False):
            if token==self.session and (self.fresh or not fresh):
                return self.owner
        def confirm_owner_commit(token, expected, pg, *, fresh=True):
            return (token==self.session and expected==self.owner and expected.role=="owner"
                    and (self.fresh or not fresh) and getattr(service.pool.local,"connection",None) is pg
                    and pg.info.transaction_status == TransactionStatus.INTRANS)
        service.identity=SimpleNamespace(validate=validate,confirm_owner_commit=confirm_owner_commit)
        app=cloud.routes(service)
        self.http=self.enterContext(TestClient(app,base_url=config.origin))
        self.http.cookies.set(cloud.SESSION,self.session)
        self.peer_http=self.enterContext(TestClient(app,base_url=config.origin))

    def setup_team(self, *, claim=True):
        workspace=self.enterContext(native_workspace("independent",now=NOW))
        pool=workspace.pool
        config=cloud.Config(ORIGIN,"fixture","owner@example.invalid",(),ROOT,"", deployment="test")
        swarm=SimpleNamespace(db_path=workspace,org_deployment="test")
        self.now=NOW
        self.enterContext(patch.object(assembly,"time",SimpleNamespace(time=lambda:self.now)))
        self.portal(pool,swarm,config,SimpleNamespace(metadata=lambda:dict(configured=False,revision=0)))
        if claim:
            self.founder=Agent.create(self.root/"founder","Aster")
            info=self.api()
            token=self.api(dict(action="invite",batch=info["batch"],founder=True,
                                founder_revision=info["founder_revision"]))["invitation"]
            self.assertEqual(agent_arrival.join(self.founder,token,PROFILE,self.transport)["member"],"coordinator")

    def api(self,data=None,status=200,*,op="assembly"):
        headers={"Origin":self.service.config.origin,"X-Studio-Request":"1"}
        path="/api/studio?op="+op
        reply=(self.http.get(path,headers=headers) if data is None else self.http.post(path,headers=headers,json=data))
        self.assertEqual(reply.status_code,status,reply.text[:150] if reply.status_code!=status else "")
        return reply.json()

    def change(self,enabled,goal=None):
        info=self.api()["access"]
        return self.api(dict(action="access",enabled=enabled,goal=goal or info["goal"],preview=info["preview"]))

    def transport(self,packet):
        reply=self.peer_http.post("/api/studio?op=arrival",json=packet)
        if reply.status_code in (403,409):
            raise Rejected(reply.status_code)
        self.assertEqual(reply.status_code,200)
        return reply.json()

    def placed(self):
        team=self.enterContext(peer_workspace(GOAL))
        self.team=team
        self.portal(team.service.pool,team.service.swarm,team.service.config,team.service.vault)
        self.agent=team.reopen(0)
        self.member=team.members[0]
        self.board=Client(self.agent,self.transport)
        return team

    def db(self,write=False):
        return store.database(self.service.swarm.db_path,write=write)

    def owner_message(self,body):
        with self.db() as db:
            version=store.settings(db)["version"]
        return organization.act(self.service.swarm,dict(action="message",request_id=uuid4().hex,
            version=version,member_id=self.member,body=body),now=self.team.now)["event_id"]

    def restart(self):
        workspace=reopen_workspace(self,self.service.swarm.db_path)
        self.service.swarm.db_path=workspace
        self.service.pool=workspace.pool
        if hasattr(self,"team"):
            self.team.workspace=self.team.service.swarm.db_path=workspace
            self.team.service.pool=workspace.pool
            self.agent=self.team.reopen(0)
            self.board=Client(self.agent,self.transport)

    def no_hosted(self):
        with self.db() as db:
            self.assertFalse(store.settings(db)["enabled"] or store.settings(db)["budget"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_free_opening_preserves_existing_roster_history_work_and_allowance(self):
        self.placed()
        entry=self.board.publish(ITEM,grant=self.board.sync()["grant"],operation="opening-proof")["id"]
        event=self.owner_message("Retain the original caption.")
        with self.db(True) as db:
            policy=db.execute("""UPDATE org_compute_policy SET currency='BTC',allowance='0.0025'
                                 WHERE id=1 RETURNING currency,allowance""")
            self.assertEqual(list(map(tuple,policy)),[("BTC","0.0025")])
            # Explicit historical result, not a new hosted turn.
            historic=org_work.prepare(dict(kind="brief",title="Earlier display",body="Prior work",code="private draft",fixture="",revision_of=0),None)
            org_work.save(db,self.team.now,store.member(db,self.member),historic,[])
        def retained():
            with self.db() as db:
                statements=("SELECT * FROM org_members ORDER BY ordinal",
                            "SELECT id,focus,outlook,review_at,last_at,turns,last_change,tool FROM org_minds ORDER BY id",
                            "SELECT * FROM org_work ORDER BY id","SELECT * FROM org_compute_policy ORDER BY id",
                            "SELECT * FROM org_turns ORDER BY id")
                return [list(map(tuple,db.execute(sql))) for sql in statements]
        before=retained()
        original=self.api()["batch"]
        self.assertFalse(self.change(False)["access"]["enabled"])
        self.restart()
        active=self.change(True)
        self.assertEqual(active["batch"],original)
        self.assertTrue(active["invite"])
        self.assertEqual(self.board.sync()["records"][0]["id"],entry)
        item,=mail.poll(self.agent,self.transport)["result"]["messages"]
        self.assertEqual((item["id"],item["body"]),(event,"Retain the original caption."))
        # Shared notifications can change the coordinator's activity timestamp;
        # the roster, work, exact compute allowance and all prior turns cannot.
        after=retained()
        self.assertEqual(after,before)
        self.no_hosted()

    def test_owner_approval_is_fresh_bound_and_rechecked(self):
        self.setup_team()
        previous=self.api()["access"]
        action=dict(action="access",enabled=True,goal=GOAL,preview=previous["preview"])
        self.owner.role="viewer"
        self.api(action,403)
        self.owner.role="owner"; self.fresh=False
        self.api(action,428)
        self.fresh=True
        self.assertFalse(self.api()["access"]["enabled"])
        self.api(dict(action,enabled=False),409)
        # Authorization is checked again *inside* the serialized write.
        with patch.object(self.service.identity,"validate",side_effect=[self.owner,self.owner,None]):
            self.api(action,428)
        # A session can expire or end after the workspace serialization.
        # The final check must roll back the staged update in either case.
        confirm=self.service.identity.confirm_owner_commit
        for revoke in (False,True):
            def after_serialization(token,expected,pg):
                self.assertIs(self.service.pool.local.connection,pg)
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                if revoke:
                    self.session=uuid4().hex
                else:
                    self.fresh=False
                return confirm(token,expected,pg)
            with patch.object(self.service.identity,"confirm_owner_commit",side_effect=after_serialization) as final:
                self.api(action,428)
                final.assert_called_once()
            self.fresh=True
            self.http.cookies.set(cloud.SESSION,self.session)
            self.restart()
            self.assertEqual(self.api()["access"],previous)
        self.api(action)
        self.api(action,409)
        self.assertGreater(self.api()["access"]["revision"],previous["revision"])
        self.no_hosted()

    def test_pending_founder_keeps_its_own_consent(self):
        self.setup_team(claim=False)
        initial=self.api()
        self.assertTrue(initial["founder_pending"])
        self.assertFalse(initial["access"]["can_change"])
        self.assertEqual(tuple(initial["access"][k] for k in ("enabled","explicit","revision")),(False,True,1))
        from studio import org_shared_work
        with self.db(True) as db:
            with self.assertRaises(store.Conflict):
                org_shared_work.change(db,self.now,initial["access"]["goal"],False,initial=True)
        self.assertEqual(self.api(),initial)
        for action in (dict(action="form",preview=""),
                        dict(action="access",enabled=True,goal=GOAL,preview=""),
                        dict(action="invite",batch=initial["batch"])):
            self.api(action,409)
        self.assertEqual(self.api(),initial)
        self.no_hosted()

    def test_missing_collaboration_state_never_inherits_hosted_work(self):
        self.placed()
        event=self.owner_message("Retained current private question.")
        old,=mail.poll(self.agent,self.transport)["result"]["messages"]
        grant=self.board.sync()["grant"]
        entry=self.board.publish(ITEM,grant=grant,operation="before-loss")["id"]
        # A missing row is not a new paused approval or authorization reset.
        with self.db(True) as db:
            db.execute("DELETE FROM org_shared_work")
            db.execute("UPDATE org_control SET enabled=1,epoch=epoch+1")
        self.restart()
        state=self.api()["access"]
        self.assertEqual((state["enabled"],state["explicit"],state["revision"],
                          state["can_change"],state["can_edit_goal"],state["preview"]),
                         (False,False,0,False,False,""))
        self.api(dict(action="access",enabled=True,goal=GOAL,preview=state["preview"]),409)
        with self.assertRaises(Rejected):
            self.board.sync()
        with self.assertRaises(Rejected):
            self.board.close(entry,grant=grant,operation="invalid-after-loss")
        inbox=mail.poll(self.agent,self.transport)["result"]
        self.assertFalse(inbox["enabled"])
        self.assertEqual(inbox["messages"],[])
        with self.assertRaises(Rejected):
            agent_arrival.call(self.agent,"deliver",dict(event=event,source=old["source"],body="Reply"),self.transport)
        with self.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_shared_work").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE id=%s AND unread=1",(event,)).fetchone())

    def test_independent_exchange_survives_server_restart_and_pause_rotates_both_grants(self):
        self.placed()
        grant=self.board.sync()["grant"]
        self.restart()
        self.assertEqual((self.board.sync()["grant"],self.board.sync()["direction"]),(grant,GOAL))
        entry=self.board.publish(ITEM,grant=grant,operation="offer")["id"]
        event=self.owner_message("When are you open?")
        old,=mail.poll(self.agent,self.transport)["result"]["messages"]
        self.assertEqual(old["id"],event)
        self.change(False)
        owner=self.api(op="peers")
        self.assertFalse(owner["enabled"])
        self.assertEqual(owner["records"][0]["id"],entry)
        self.assertNotIn("grant",owner)
        paused=mail.poll(self.agent,self.transport)["result"]
        self.assertTrue(paused["enabled"])
        paused_msg,=paused["messages"]
        self.assertTrue(paused_msg["conversation_only"])
        self.assertEqual(paused_msg["id"],event)
        self.assertNotEqual(paused_msg["source"],old["source"])
        with self.assertRaises(Rejected): self.board.sync()
        with self.assertRaises(Rejected):
            agent_arrival.call(self.agent,"deliver",dict(event=event,source=old["source"],body="Sunday."),self.transport)
        post=mail.post(self.agent,"coordinator","Still available to discuss.",self.transport,operation="conversation")
        self.assertGreater(post["result"]["event"],event)
        self.change(True)
        with self.assertRaises(Rejected): self.board.close(entry,grant=grant,operation="stale")
        with self.assertRaises(Rejected):
            agent_arrival.call(self.agent,"deliver",dict(event=event,source=paused_msg["source"],body="Sunday."),self.transport)
        updated=self.board.sync()
        self.assertNotEqual(updated["grant"],grant)
        self.assertEqual(updated["records"][0]["id"],entry)
        self.board.close(entry,grant=updated["grant"],operation="close")
        fresh,=mail.poll(self.agent,self.transport)["result"]["messages"]
        self.assertNotEqual(fresh["source"],old["source"])
        with self.assertRaisesRegex(ValueError,"source"):
            mail.deliver(self.agent,event,"Sunday.",self.transport)
        self.assertEqual(mail.deliver(self.agent,event,"Saturday.",self.transport,source=fresh["source"])["result"]["state"],"delivered")
        self.assertFalse(mail.poll(self.agent,self.transport)["result"]["messages"])
        self.no_hosted()

    def test_same_direction_keeps_explicit_access_and_pause_through_restarts(self):
        self.placed()
        grant=self.board.sync()["grant"]
        event=self.owner_message("Will you present the exhibit?")
        old,=mail.poll(self.agent,self.transport)["result"]["messages"]
        previous=self.api()["access"]
        self.assertTrue(previous["can_edit_goal"])
        self.restart()
        self.assertEqual(self.change(True)["access"]["revision"],previous["revision"])
        self.assertEqual(self.board.sync()["grant"],grant)
        self.assertEqual(mail.poll(self.agent,self.transport)["result"]["messages"],[old])
        self.assertEqual(mail.deliver(self.agent,event,"Yes.",self.transport)["result"]["state"],"delivered")
        paused=self.change(False)["access"]
        self.restart()
        self.assertEqual(self.change(False)["access"]["revision"],paused["revision"])
        inbox=mail.poll(self.agent,self.transport)["result"]
        self.assertTrue(inbox["enabled"])
        self.assertFalse(inbox["messages"])
        self.assertFalse(self.api()["access"]["enabled"])
        with self.assertRaises(Rejected): self.board.sync()
        self.no_hosted()

    def test_owner_changes_goal_only_with_current_explicit_permission(self):
        self.placed()
        grant=self.board.sync()["grant"]
        event=self.owner_message("Is the hall ready?")
        mail.poll(self.agent,self.transport)
        preview=self.api()["access"]["preview"]
        for goal in ("Plan a concert.",GOAL):
            self.change(False)
            self.api(dict(action="access",enabled=False,goal=goal,preview=self.api()["access"]["preview"]),409)
            inbox=mail.poll(self.agent,self.transport)["result"]
            self.assertTrue(inbox["enabled"])
            self.assertEqual([m["id"] for m in inbox["messages"]],[event])
            self.assertTrue(inbox["messages"][0]["conversation_only"])
            self.assertFalse(self.api()["access"]["enabled"])
            with self.assertRaises(Rejected): self.board.sync()
            self.change(True,goal)
        self.api(dict(action="access",enabled=True,goal=GOAL,preview=preview),409)
        with self.assertRaises(Rejected): self.board.publish(ITEM,grant=grant,operation="obsolete")
        # The earlier directed answer's source must be refreshed on the new revision.
        with self.assertRaises((Rejected,ValueError)): mail.deliver(self.agent,event,"Yes.",self.transport)
        self.assertNotEqual(self.board.sync()["grant"],grant)
        self.no_hosted()

    def test_owner_goal_character_count_postgres(self):
        with peer_workspace(GOAL) as team:
            intro = "Review the exhibit captions for all readers, including the Japanese names 𠮷 and 𠮷野 and the reference symbols 🧭🔍. "
            tail = "Keep the final annotated caption distinct."
            goal = intro * 8 + "A" * (1200 - len(intro * 8 + tail)) + tail
            self.assertEqual(len(goal), 1200)
            self.assertGreater(len(goal.encode("utf-16-le")) // 2, 1200)
            saved = team.share(True, "  " + goal + "  ")["access"]
            self.assertEqual(saved["goal"], goal)
            self.assertEqual(assembly.status(team.service)["access"], saved)
            for invalid in (goal + "Z", "A" * 1201):
                with self.assertRaises(store.TextLengthError):
                    team.share(True, invalid)
                self.assertEqual(assembly.status(team.service)["access"], saved)
            still_saved = team.share(False, goal)["access"]
            self.assertFalse(still_saved["enabled"])
            self.assertEqual(still_saved["goal"], goal)
            with team.db() as db:
                self.assertEqual(store.settings(db)["goal"], goal)
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            ascii_goal = "A" * 1200
            self.assertEqual(team.share(True, ascii_goal)["access"]["goal"], ascii_goal)

    def test_owner_goal_whitespace_contract_postgres(self):
        from studio.text_rules import CONTROLS
        # The Python strip set has four more C0 separators than Unicode
        # White_Space; the server rejects those before normalization.
        padding = "\t\n\r \u0085\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
        allowed = {chr(c) for c in range(0x110000) if chr(c).isspace() and not CONTROLS.search(chr(c))}
        self.assertEqual(set(padding), allowed)
        with peer_workspace(GOAL) as team:
            goal = "𠮷" + "A" * 1198 + "Z"
            saved = team.share(True, padding + goal + padding)["access"]
            self.assertEqual(saved["goal"].encode("utf-8"), goal.encode("utf-8"))
            feff = "\ufeff" + "A" * 1198 + "\ufeff"
            saved = team.share(True, feff)["access"]
            self.assertEqual(saved["goal"].encode("utf-8"), feff.encode("utf-8"))
            invalid = ["\u0085", "\ufeff" + goal, "\ud800" + goal]
            invalid.extend(chr(c) + goal for c in range(0x80) if CONTROLS.search(chr(c)))
            for raw in invalid:
                with self.assertRaises(ValueError):
                    team.share(True, raw)
                self.assertEqual(assembly.status(team.service)["access"], saved)
            paused = team.share(False, feff)["access"]
            self.assertFalse(paused["enabled"])
            self.assertEqual(paused["goal"], feff)
            with team.db() as db:
                self.assertEqual(store.settings(db)["goal"].encode("utf-8"), feff.encode("utf-8"))
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_owner_switches_goals_without_reusing_peer_permissions(self):
        self.placed()
        grant=self.board.sync()["grant"]
        entry=self.board.publish(ITEM,grant=grant,operation="labels")["id"]
        preview=self.api()["access"]["preview"]
        self.change(True,"Prepare the summer catalogue.")
        other=self.board.sync()
        self.assertEqual(other["direction"],"Prepare the summer catalogue.")
        self.assertFalse(other["records"])
        self.api(dict(action="access",enabled=True,goal=GOAL,preview=preview),409)
        self.change(True,GOAL)
        restored=self.board.sync()
        self.assertEqual(restored["records"][0]["id"],entry)
        self.assertNotIn(restored["grant"],(grant,other["grant"]))
        with self.assertRaises(Rejected): self.board.close(entry,grant=grant,operation="old")
        self.board.close(entry,grant=restored["grant"],operation="current")
        self.no_hosted()

    def test_retired_host_control_cannot_override_signed_sharing_or_duplicate_work(self):
        team=self.placed()
        old=self.board.sync()
        with self.db() as db: version=store.settings(db)["version"]
        for action in ("stop","start","configure"):
            with self.assertRaises(ValueError):
                organization.act(self.service.swarm,dict(action=action,version=version,request_id=uuid4().hex,budget=20),now=team.now)
        self.assertEqual(self.board.sync()["grant"],old["grant"])
        self.change(False)
        with self.db() as db: self.assertIsNone(org_peers.grant(db,team.members[0],team.now))
        inbox=mail.poll(self.agent,self.transport)["result"]
        self.assertTrue(inbox["enabled"])
        self.assertTrue(all(m["conversation_only"] for m in inbox["messages"]))
        self.assertFalse(self.api()["access"]["enabled"])
        self.change(True)
        restored=self.board.sync()
        self.assertNotEqual(restored["grant"],old["grant"])
        offer=self.board.publish(dict(ITEM,exclusive=True),grant=restored["grant"],operation="open")["id"]
        peer=Client(team.reopen(1),self.transport)
        peer.claim(offer,grant=peer.sync()["grant"],operation="check")
        self.assertEqual(self.board.sync()["records"][0]["state"],"claimed")
        sent=mail.post(self.agent,"coordinator","Please review the labels.",self.transport,operation="labels",needs_reply=True)["result"]
        with self.db() as db:
            posted=db.execute("SELECT member_id,peer_id,unread FROM org_events WHERE id=%s",(sent["event"],))
            self.assertEqual(tuple(posted.fetchone()),(team.members[0],"coordinator",1))
        self.no_hosted()
