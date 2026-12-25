"""Verified inbox persistence is tied to its signed response transaction."""
from contextlib import ExitStack
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_messages, cloud_assembly, org_store, organization, sdk
from studio.agent import Agent
from tests.peer_workspace import PeerWorkspace, peer_workspace

PROFILE = dict(name="Sample", role="Coordinator", region="Global",
               qualifications="Synthetic checks", introduction="I compare reports.")
PRIVATE = "Original external workspace private note."

def invite(team):
    stats = cloud_assembly.status(team.service)
    return cloud_assembly.change(team.service,dict(action="invite",batch=stats["batch"],founder=True,
        founder_revision=stats["founder_revision"]),authorize=lambda:True)["invitation"]


def dm(team, member, text):
    with team.db() as db:
        version = org_store.settings(db)["version"]
    return organization.act(team.service.swarm,dict(action="message",version=version,request_id="test-source",
        member_id=member,body=text),now=team.now)["event_id"]


class InboxAtomic:
    def test_same_numeric_member_in_another_workspace_never_relabels_private_input(self):
        with ExitStack() as stack:
            first, second = (PeerWorkspace(stack,self.postgres) for _ in range(2))
            agent = Agent.create(first._slot(0),"Sample")
            old = agent_arrival.join(agent,invite(first),PROFILE,first.transport)
            self.assertEqual(old["member"],"coordinator")
            with agent.store() as db:
                original_scope = agent_messages._scope(db)
            event = dm(first,old["member"],PRIVATE)
            original = agent_arrival.call

            def late(*args,**kw):
                reply = original(*args,**kw)
                self.assertEqual(reply["result"]["messages"][0]["id"],event)
                stats = cloud_assembly.status(first.service)
                token = cloud_assembly.change(first.service,dict(action="succession_invite",batch=stats["batch"],
                    founder_revision=stats["founder_revision"]),authorize=lambda:True)["invitation"]
                successor = sdk.Client.create(first.root/"successor",first.transport)
                self.assertEqual(successor.join(token,dict(PROFILE,name="Successor"))["state"],"placed")
                self.assertEqual(original(agent,"status",{},first.transport)["state"],"left")
                new = agent_arrival.join(agent,invite(second),PROFILE,second.transport)
                self.assertEqual((new["member"],new["id"]),(old["member"],old["id"]))
                return reply

            with patch.object(agent_arrival,"call",side_effect=late):
                result = agent_messages.poll(agent,first.transport,observe=True)
            self.assertEqual(result["result"]["messages"][0]["id"],event)
            with agent.store() as db:
                current = agent_messages._scope(db)
                self.assertNotEqual(current,original_scope)
                rows = db.execute("""SELECT workspace,reference,member FROM arrival_observations
                    WHERE payload LIKE ?""",("%"+PRIVATE+"%",)).fetchall()
                self.assertEqual([tuple(r) for r in rows],[original_scope])
                self.assertEqual([tuple(r) for r in db.execute(
                    "SELECT reference,event FROM arrival_incoming WHERE event=?",(event,))],
                    [(original_scope[1],event)])
            self.assertFalse(agent_messages.observations(agent,pending=False)["items"])
            self.assertRaises(ValueError,agent_messages.deliver,agent,event,"Wrong placement",second.transport)

    def test_authorized_sdk_inbox_is_pointer_only(self):
        with ExitStack() as stack:
            team = PeerWorkspace(stack,self.postgres)
            client = sdk.Client.create(team.root/"founder",team.transport)
            old = client.join(invite(team),PROFILE)
            event = dm(team,old["member"],PRIVATE)
            inbox = client.inbox()
            self.assertEqual(inbox["result"]["messages"][0]["id"],event)
            with client.store() as db:
                self.assertTrue(db.execute("SELECT 1 FROM arrival_incoming WHERE event=?",(event,)).fetchone())
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observations'").fetchone())

    def test_inflight_inbox_after_departure_keeps_verified_left_status(self):
        with peer_workspace(postgres=self.postgres) as team:
            agent = team.agents[0]
            event = dm(team,team.members[0],PRIVATE)

            def delayed(packet):
                reply = team.transport(packet)
                # The original poll was authorized on the server, but its
                # response has not yet entered the verified personal writer.
                with team.db(write=True) as db:
                    org_store.retire(db,team.now,org_store.member(db,team.members[0]),"Departed",False)
                self.assertEqual(agent_arrival.call(agent,"status",{},team.transport)["state"],"left")
                return reply

            with self.assertRaises(ValueError):
                agent_messages.poll(agent,delayed,observe=True)
            self.assertEqual(agent_arrival.receipt(agent)["state"],"left")
            with agent.store() as db:
                self.assertIsNone(agent_messages._scope(db))
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_incoming'").fetchone())

    def test_storage_failure_rolls_back_pointer_and_retry_is_one_observation(self):
        with peer_workspace(postgres=self.postgres) as team:
            agent = team.agents[0]
            event = dm(team,team.members[0],PRIVATE)
            with patch.object(agent_messages,"_store_observations",side_effect=RuntimeError("Local write failed")):
                with self.assertRaisesRegex(RuntimeError,"Local write failed"):
                    agent_messages.poll(agent,team.transport,observe=True)
            with agent.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name IN ('arrival_incoming','arrival_observations')").fetchone())
            first = agent_messages.poll(agent,team.transport,observe=True)
            second = agent_messages.poll(agent,team.transport,observe=True)
            self.assertEqual(first["result"]["messages"],second["result"]["messages"])
            self.assertEqual(first["result"]["messages"][0]["id"],event)
            with agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM arrival_incoming").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations WHERE pending=1").fetchone()[0],1)

    def test_older_inbox_return_cannot_overwrite_newer_exact_source(self):
        with peer_workspace(postgres=self.postgres) as team:
            agent = team.agents[0]
            event = dm(team,team.members[0],"Current signed question")
            original = agent_arrival.call
            later = []

            def late(*args,**kw):
                reply = original(*args,**kw)
                if not later:
                    later.append(reply["result"]["messages"][0])
                    team.share(False)
                    fresh = agent_messages.poll(agent,team.transport,observe=True)
                    later.append(fresh["result"]["messages"][0])
                return reply

            with patch.object(agent_arrival,"call",side_effect=late):
                first = agent_messages.poll(agent,team.transport,observe=True)
            old,new = later
            self.assertEqual(first["result"]["messages"][0],old)
            self.assertEqual((old["id"],new["id"]),(event,event))
            self.assertNotEqual(old["source"],new["source"])
            with agent.store() as db:
                scope = agent_messages._scope(db)
                self.assertEqual(db.execute("SELECT source FROM arrival_incoming WHERE reference=? AND event=?",
                    (scope[1],event)).fetchone()[0],new["source"])
                item = db.execute("""SELECT payload FROM arrival_observations WHERE workspace=? AND reference=?
                    AND member=? AND event=?""",(*scope,event)).fetchone()[0]
                self.assertEqual(json.loads(item)["source"],new["source"])
            self.assertRaises(ValueError,agent_messages.deliver,agent,event,"Stale",team.transport,source=old["source"])
            delivered = agent_messages.deliver(agent,event,"Reviewed",team.transport,source=new["source"])
            self.assertEqual(delivered["result"]["state"],"delivered")
            self.assertEqual(agent_messages.deliver(agent,event,"Reviewed",team.transport,source=new["source"])["result"],
                             delivered["result"])


class SealedInboxAtomic(InboxAtomic,TestCase):
    postgres = False

@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable loopback PostgreSQL.")
class PostgresInboxAtomic(InboxAtomic,TestCase):
    postgres = True
