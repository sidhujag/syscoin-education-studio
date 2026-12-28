"""Actual shared PostgreSQL coordination races across distinct signed actors."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, org_arrivals, org_peer_compute as cpu, org_store as store
from studio.agent_peers import Client
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_compute as compute, test_peer_tasks as tasks


class CurrentRaces(TestCase):
    def test_distinct_authors_same_task_stamp_has_one_exact_winner(self):
        t=setup_fixture(self,tasks.Tasks())
        agents=(t.dan,t.cam)
        requests=[t.request(agent,"volunteer",body=f"Independent commitment {i}.")
                  for i,agent in enumerate(agents)]
        people=[agent.sync()["actor"] for agent in agents]
        self.assertNotEqual(*people)
        self.assertNotEqual(requests[0]["grant"],requests[1]["grant"])
        barrier=Barrier(2,timeout=10)
        def submit(i):
            def together(packet):
                barrier.wait()
                return t.p.exchange(packet)
            try:
                return Client(agents[i].agent,together).task(**requests[i])
            except (ValueError,store.Conflict):
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts=list(pool.map(submit,(0,1)))
        winner,=[i for i,r in enumerate(receipts) if r]
        loser=1-winner
        for i,agent in enumerate(agents):
            self.assertEqual(agent.reconcile(requests[i]["operation"]),receipts[i])
        with t.p.db() as db:
            values=list(db.execute("SELECT actor,step FROM org_peer_task_events WHERE target=%s AND step='volunteer'",(t.key,)))
            self.assertEqual([tuple(r) for r in values],[(people[winner],"volunteer")])
        # A fresh deliberate commitment for the other eligible actor remains
        # possible after reviewing the changed public task; no silent loss.
        resumed=t.act(agents[loser],"volunteer",body="Reviewed updated task.")
        self.assertEqual(resumed["state"],"working")
        self.assertEqual({row["member"] for row in t.view(t.bob)["commitments"]},set(people))

    def test_distinct_manager_revocation_and_requester_admission_same_cpu_grant(self):
        q=compute.Queue()
        self.addCleanup(q.doCleanups)
        q.setUp()
        now=compute.NOW+1
        with q.write() as db:
            manager=compute.Applicant(db,compute.NOW,"protocol")
        q.grant(limit=1)
        with q.write() as db:
            self.assertEqual(cpu.owner(db,now,deployment="fixture")["grants"][0]["state"],"active")
        submission=q.member.sign(action="submit",grant=q.token,operation="race-submit",
                                 purpose=compute.PURPOSE,program=compute.PROGRAM)
        revocation=manager.sign(action="revoke",id=1,operation="race-revoke",reason="Review this grant.")
        self.assertNotEqual(submission["reference"],revocation["reference"])
        barrier=Barrier(2,timeout=10)
        def send(packet):
            barrier.wait()
            try:
                with q.write() as db:
                    reply=org_arrivals.exchange(db,now,packet,handler=True,deployment="fixture")
                    return wire._verify(manager.workspace,b"reply",reply)["result"]
            except (ValueError,store.Conflict):
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            admitted,withdrawn=pool.map(send,(submission,revocation))
        self.assertIsNotNone(withdrawn)
        self.assertEqual(withdrawn["state"],"revoked")
        self.assertEqual(wire._verify(manager.workspace,b"compute-revoke",withdrawn["proof"])["revoker"],"protocol")
        with q.write() as db:
            # If the requester won the lock first, the one accepted job is
            # cancelled by the same grant revocation. Otherwise no job exists.
            self.assertEqual(db.execute("SELECT used FROM org_peer_cpu_grants WHERE id=1").fetchone()[0],int(admitted is not None))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_cpu_jobs").fetchone()[0],int(admitted is not None))
            self.assertFalse(q.claim(db,now))
            if admitted:
                held=cpu.inspect(db,now,admitted["id"],deployment="fixture")
                self.assertEqual(held["state"],"cancelled")
                self.assertEqual(held["request"],submission)
            self.assertEqual(manager.call(db,now+1,**revocation["data"]),withdrawn)
            with self.assertRaises(store.Conflict):
                q.submit(db,key="fresh-after-revoke",now=now+1)

    def test_private_callback_and_plain_post_share_one_replay_order(self):
        from studio import org_coord_events
        from tests import test_agent_chat as channels
        f=channels.Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        room=f.create()
        f.join(room,f.ada,f.bob,"callback-member")
        f.join(room,f.ada,f.cam,"other-sender")
        posted=f.ada.chat.interactive(f.ada.chat.get(room),f.attachment(),operation="race-card")
        card=f.bob.chat.card(posted["event_id"])
        self.assertTrue(card["can_respond"])
        floor=0
        for previous in f.ada.event_pages():
            if previous["events"]:
                floor=f.ada.acknowledge_events(previous["cursor"])
        self.assertGreaterEqual(floor,posted["event_id"])
        private=dict(note="Exact private callback, never a room message.",count=0)
        body="Independent direct message to the same recipient."
        entered,release,other_started=Event(),Event(),Event()
        ids=[]
        emit=org_coord_events.emit
        def held(db,now,actor,kind,*args,**kw):
            result=emit(db,now,actor,kind,*args,**kw)
            if kind=="card.response":
                ids.append(result)
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("Callback publication barrier timed out")
            return result
        pending_read=None
        first_page=None
        with patch.object(org_coord_events,"emit",side_effect=held), ThreadPoolExecutor(3) as work:
            low=work.submit(f.bob.chat.respond,card,"choose",private,operation="callback-race")
            self.assertTrue(entered.wait(5))
            def direct():
                other_started.set()
                return f.cam.post(f.ids["Ada"],body,operation="direct-race")
            high=work.submit(direct)
            self.assertTrue(other_started.wait(5))
            try:
                # If independent publication can commit here, the ordinary
                # recipient must still not ACK beyond the hidden callback ID.
                try:
                    high.result(timeout=1)
                except TimeoutError:
                    pass
                else:
                    pending_read=work.submit(f.ada.events,after=floor)
                    try:
                        first_page=pending_read.result(timeout=1)
                    except TimeoutError:
                        pass
            finally:
                release.set()
            callback=low.result(timeout=10)
            direct_receipt=high.result(timeout=10)
            if pending_read is not None and first_page is None:
                first_page=pending_read.result(timeout=10)
        self.assertEqual(callback,f.bob.chat.receipt("callback-race"))
        low_id,=ids
        high_id=direct_receipt["result"]["event"]
        self.assertLess(low_id,high_id)
        if first_page is None:
            first_page=f.ada.events(after=floor)
        pages=[first_page]
        cursor=first_page["cursor"]
        f.ada.acknowledge_events(cursor)
        for _ in range(8):
            page=f.ada.events(cursor=cursor)
            pages.append(page)
            if not page["events"]:
                break
            cursor=page["cursor"]
            f.ada.acknowledge_events(cursor)
        seen=[event for page in pages for event in page["events"] if event["id"] in (low_id,high_id)]
        self.assertEqual([event["id"] for event in seen],[low_id,high_id])
        self.assertEqual(seen[0]["coordination"]["facts"],dict(button="choose",values=private))
        self.assertEqual(seen[1]["text"],body)
        for other in (f.bob,f.cam,f.lead):
            self.assertNotIn(low_id,[event["id"] for event in other.events(after=floor)["events"]])
        with f.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_log WHERE event_id=%s",(low_id,)).fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_coord_audience WHERE event=%s",(low_id,)).fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
