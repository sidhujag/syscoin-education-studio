"""Verified inbox persistence is tied to its signed response transaction."""
from contextlib import ExitStack, contextmanager
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_memory, agent_messages, cloud_assembly, org_store, organization, sdk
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
            first, second = (PeerWorkspace(stack) for _ in range(2))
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
            team = PeerWorkspace(stack)
            client = sdk.Client.create(team.root/"founder",team.transport)
            old = client.join(invite(team),PROFILE)
            event = dm(team,old["member"],PRIVATE)
            inbox = client.inbox()
            self.assertEqual(inbox["result"]["messages"][0]["id"],event)
            with client.store() as db:
                self.assertTrue(db.execute("SELECT 1 FROM arrival_incoming WHERE event=?",(event,)).fetchone())
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observations'").fetchone())

    def test_inflight_inbox_after_departure_keeps_verified_left_status(self):
        with peer_workspace() as team:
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
        with peer_workspace() as team:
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

    def test_current_inbox_schema_needs_no_migration_reads_on_warm_or_fresh_capture(self):
        with peer_workspace() as team:
            agent = team.agents[0]
            event = dm(team, team.members[0], "Current signed question")

            def capture(agent, *, select=True):
                queries = []
                original = agent.store

                @contextmanager
                def traced(*args, **kwargs):
                    with original(*args, **kwargs) as db:
                        db.set_trace_callback(queries.append)
                        try:
                            yield db
                        finally:
                            db.set_trace_callback(None)

                with patch.object(agent, "store", traced):
                    inbox = agent_messages.poll(agent, team.transport, observe=True)["result"]
                    message = inbox["messages"][0]
                    self.assertEqual(message["id"], event)
                    with agent.store(write=True) as db:
                        reference = db.execute("SELECT reference FROM arrival_link").fetchone()[0]
                        if select:
                            chosen, *_ = agent_arrival_mail._next(db, reference, inbox["messages"],
                                False, {"state": "idle"}, None)
                            self.assertEqual(chosen, message)
                        row = db.execute("SELECT source,started,revised,reply_style FROM arrival_incoming WHERE event=?",
                                         (event,)).fetchone()
                        self.assertEqual(row["reply_style"], agent_memory.room_stamp(db, message))
                self.assertEqual([sql for sql in queries if "PRAGMA table_info(arrival_incoming)" in sql
                                  or "ALTER TABLE arrival_incoming" in sql], [])
                return message, tuple(row)

            old, first = capture(agent)
            self.assertEqual(first[:3], (old["source"], old["source"], 0))
            agent = Agent(agent.path)
            self.assertEqual(capture(agent), (old, first))
            team.share(False)
            new, revised = capture(Agent(agent.path), select=False)
            self.assertNotEqual(new["source"], old["source"])
            self.assertEqual(revised[:3], (new["source"], old["source"], 1))
            with self.assertRaises(ValueError):
                agent_messages.deliver(agent, event, "Unreviewed", team.transport)
            with self.assertRaises(ValueError):
                agent_messages.deliver(agent, event, "Stale", team.transport, source=old["source"])
            receipt = agent_messages.deliver(agent, event, "Reviewed", team.transport, source=new["source"])
            self.assertEqual(receipt["result"]["state"], "delivered")
            self.assertEqual(agent_messages.deliver(agent, event, "Reviewed", team.transport,
                source=new["source"])["result"], receipt["result"])

    def test_mentioned_post_retains_author_on_ack_and_receipt_before_catch_up(self):
        from studio import agent_chat
        with peer_workspace() as team:
            sender,target=team.agents
            member=team.members[1]
            chat=agent_chat.Client(sender,team.transport)
            peer=agent_chat.Client(target,team.transport)
            room=chat.create("Workshop",operation="create")["group_id"]
            contact=next(r for r in chat.contacts()["items"] if r["id"]==member)
            chat.invite(chat.get(room),contact,operation="invite")
            peer.accept(peer.invitations()["items"][0],operation="join")
            first=chat.post(chat.get(room),"First draft.",operation="draft",mentions=[member])
            copies=agent_messages.observations(Agent(sender.path),pending=False)
            self.assertEqual([r["id"] for r in copies["items"]],[first["event_id"]])

            def lost(packet):
                team.transport(packet)
                raise TimeoutError("Lost post receipt")

            with self.assertRaises(TimeoutError):
                agent_chat.Client(sender,lost).post(chat.get(room),"Revised draft.",operation="revision",mentions=[member])
            cold=Agent(sender.path)
            recovered=agent_chat.Client(cold,team.transport)
            second=recovered.receipt("revision")
            self.assertEqual(recovered.receipt("draft"),first)
            self.assertEqual(recovered.receipt("revision"),second)
            for result in (first,second):
                self.assertEqual(set(result),{"event_id","responders"})
            copies=agent_messages.observations(cold,pending=False)
            self.assertEqual(copies["acknowledged"],0)
            self.assertEqual([(r["id"],r["text"],r["pending"]) for r in copies["items"]],
                [(first["event_id"],"First draft.",False),(second["event_id"],"Revised draft.",False)])
            with cold.store() as db:
                rows=db.execute("""SELECT event,operation FROM arrival_observation_receipts
                    WHERE workspace=? AND reference=? AND member=?""",agent_messages._scope(db))
                self.assertEqual(dict(rows),{first["event_id"]:"draft",second["event_id"]:"revision"})

    def test_typed_channel_notification_audience_is_not_the_room_post(self):
        from studio import agent_chat, agent_observation_turn as attention, agent_recall
        with peer_workspace() as team:
            sender,target=team.agents
            member=team.members[1]
            chat=agent_chat.Client(sender,team.transport)
            peer=agent_chat.Client(target,team.transport)
            room=chat.create("Synthetic room",operation="create")["group_id"]

            def events(agent):
                return agent_messages.events(agent,team.transport,after=0)["events"]

            def invite(actor,operation):
                contact=next(r for r in chat.contacts()["items"] if r["id"]==actor)
                return chat.invite(chat.get(room),contact,operation=operation)["invitation"]

            def accept(client,key,operation):
                client.accept(next(r for r in client.invitations()["items"] if r["id"]==key),operation=operation)

            def capture(agent):
                self.assertEqual(agent_messages.catch_up(agent,team.transport),"caught_up")

            def verify(agent,key,audience):
                agent=Agent(agent.path)
                with agent.store() as db:
                    row,=[i for i in attention.iter_observations(db,agent,["studio_chat"],retained=None)
                          if i["source_id"]==key]
                    self.assertEqual(row["body"]["audience"],audience)
                    record=agent_recall.exact_record(db,row["id"],agent)
                    self.assertEqual(record["audience"],audience)
                    self.assertEqual(attention.open_observation(db,agent,attention.pin_item(row))["body"],row["body"])
                    selector=dict(query="",cursor="",open=[row["id"]])
                    page,pin=agent_recall.capture_page(db,agent,selector)
                    self.assertEqual(agent_recall.restore_page(db,agent,selector,pin),page)
                    raw=json.loads(attention._row(db,agent,row)["payload"])
                    self.assertEqual(row["id"],attention.qualify(row["source"],key,row["scope"],raw))
                    stamp=agent_messages.event_body_stamp(row["scope"],raw)
                self.assertEqual(agent_messages.event_stamps(agent,team.transport,[key]),{key:stamp})

            invitation=invite(member,"invite-first")
            self.assertIn(invitation,{r["id"] for r in events(target)})
            self.assertNotIn(invitation,{r["id"] for r in events(sender)})
            self.assertNotIn(invitation,{r["id"] for r in team.founder.events(after=0)["events"]})
            capture(target)
            verify(target,invitation,"direct")

            peer.decline(invitation,operation="decline")
            terminal=next(r["id"] for r in events(target)
                          if r.get("coordination",{}).get("type")=="channel.invitation_state")
            self.assertIn(terminal,{r["id"] for r in events(sender)})
            self.assertNotIn(terminal,{r["id"] for r in team.founder.events(after=0)["events"]})
            for agent in (sender,target):
                capture(agent)
                verify(agent,terminal,"direct")

            accept(peer,invite(member,"invite-again"),"join-target")
            founder=team.founder.status()["member"]
            accept(team.founder.chat,invite(founder,"invite-control"),"join-control")
            post=chat.post(chat.get(room),"Visible synthetic group report.",operation="mention",mentions=[member])
            observed=events(target)
            mention=next(r["id"] for r in observed if r.get("coordination",{}).get("type")=="channel.mention")
            membership=next(r["id"] for r in observed if r.get("coordination",{}).get("type")=="channel.membership")
            other={r["id"] for r in team.founder.events(after=0)["events"]}
            self.assertIn(post["event_id"],{r["id"] for r in observed})
            self.assertIn(post["event_id"],other)
            self.assertNotIn(mention,other)
            self.assertNotIn(mention,{r["id"] for r in events(sender)})
            capture(target)
            verify(target,mention,"targeted")
            verify(target,post["event_id"],"group")
            verify(target,membership,"group")

    def test_older_inbox_return_cannot_overwrite_newer_exact_source(self):
        with peer_workspace() as team:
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
    pass
