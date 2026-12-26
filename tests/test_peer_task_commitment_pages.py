"""A single large current task crosses signed pages, not the response envelope."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, org_peer_access, org_peer_tasks, org_peers, org_role_briefs, org_roster
from studio import org_shared_work
from studio.agent import Agent
from studio.agent_peers import Client
from studio.agent_store import encode
from studio.peer_participation import progress, unknown_progress, PROGRESS_BYTES
from tests import test_peer_tasks as fixture


class CommitmentPages(TestCase):
    setUp=fixture.Tasks.setUp
    post=fixture.Tasks.post
    request=fixture.Tasks.request
    act=fixture.Tasks.act
    view=fixture.Tasks.view

    def populate(self):
        # Same supported 100-seat projection as the original capacity test,
        # with all submissions, long Unicode and maximum current role guidance.
        def long(n):
            return ("🎨🧪𐐀🧭"*n)[:n]
        goal=long(1200)
        with self.p.db() as db:
            org_shared_work.change(db,self.p.now,goal,True)
            org_role_briefs.save(db,org_role_briefs.profile(db,"coordinator")|dict(text="ش"+long(799)))
        self.key=self.post(self.bob,fixture.need()|dict(title=long(100),body=long(800),expected=long(300)))
        report=dict(unknown_progress(),intervention=dict(when="",requested=True))
        report["next_action"]=""
        while len(encode(report).encode())+4<=PROGRESS_BYTES:
            report["next_action"]+="🧪"
        report=progress(report)
        with self.p.db() as db:
            for n in range(95):
                actor=f"member-{n:032x}"
                parent=f"member-{n//16*16:032x}" if n%16 else "coordinator"
                db.execute(org_roster._INSERT,(actor,parent,"studio","staff" if n%16 else "manager",
                    "ش"+long(57)+f"{n:02}",long(100),"Global","Helpful","Art",self.p.now))
            scope=org_peer_access.Scope(db,self.p.now,"coordinator")
            org_peer_tasks._install(db)
            db.executemany("""INSERT INTO org_peer_task_events
                (target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation,progress)
                VALUES(?,?,?,?,?,?,'','',?,?,0,0,'',?)""",
                [(self.key,a,scope.seat(a).key,scope.seat(a).name,self.p.now,step,long(300),self.key,
                  encode(report) if step=="volunteer" else None)
                 for a in scope._members if scope.eligible_seat(a) for step in ("interest","volunteer","submit")])

    def exact(self):
        with self.p.db() as db:
            scope=org_peer_access.Scope(db,self.p.now,"coordinator")
            page=org_peers.Board(scope,defer_tasks=True).page()
            history=org_peer_tasks.history(org_peers.Board(scope,opportunities=[self.key]),self.key)
            return page,history

    def test_large_task_and_history_reconstruct_every_signed_commitment(self):
        self.populate()
        expected,history=self.exact()
        self.assertGreater(len(encode(expected).encode()),agent_arrival._RESPONSE)
        self.assertGreater(len(encode(history).encode()),agent_arrival._RESPONSE)
        observed=[]
        def consume(packet):
            reply=self.p.exchange(packet)
            if packet["action"]=="board":
                observed.append((packet["data"],reply["result"],len(encode(reply).encode())))
            return reply
        cold=Client(Agent(self.aster.agent.path),consume)
        page=cold.sync()
        self.assertEqual(page,expected)
        self.assertEqual(len(page["records"][0]["task"]["commitments"]),100)
        first=observed[0][1]["records"][0]["task"]
        self.assertIn("commitments_more",first)
        self.assertLess(len(first["commitments"]),100)
        self.assertEqual(first["commitments_more"]["count"],100)
        # The next request is a bounded control read of the existing history.
        self.assertIn("commitments",observed[1][0])
        self.assertEqual(observed[1][0]["commitments"]["start"],len(first["commitments"]))
        self.assertTrue(all(size<=agent_arrival._RESPONSE for _,_,size in observed))
        observed.clear()
        self.assertEqual(cold.task_history(self.key,grant=page["grant"]),history)
        self.assertIn("commitments_more",observed[0][1]["task"])
        self.assertEqual(len(history["events"]),16)
        self.assertTrue(history["before"])
        self.assertTrue(all(size<=agent_arrival._RESPONSE for _,_,size in observed))
        print("Paged signed 100-seat history bytes",max(size for _,_,size in observed))
        # The event cursor remains independent of the detail continuation.
        with self.p.db() as db:
            scope=org_peer_access.Scope(db,self.p.now,"coordinator")
            older=org_peer_tasks.history(org_peers.Board(scope,opportunities=[self.key]),self.key,history["before"])
        self.assertEqual(cold.task_history(self.key,grant=page["grant"],before=history["before"]),older)
        # Root paging never skips the large task behind a newer small entry.
        newest=self.post(self.bob,fixture.need()|dict(title="Another task"))
        pages=list(cold.pages(grant=page["grant"]))
        rows=[r for p in pages for r in p["records"]]
        self.assertEqual([r["id"] for r in rows],[newest,self.key])
        self.assertEqual(rows[1]["task"],expected["records"][0]["task"])

    def test_partial_task_cannot_cross_authority_or_survive_changed_snapshot(self):
        self.populate()
        raw=self.aster._send(dict(action="sync",before=0))
        partial=raw["records"][0]["task"]
        part=dict(version=partial["commitments_more"]["version"],start=len(partial["commitments"]))
        request=dict(action="task_history",target=self.key,grant=raw["grant"],commitments=part)
        self.assertRaises(ValueError,self.dan._send,request)
        # Combining unrelated event and commitment cursors is never accepted.
        self.assertRaises(ValueError,self.aster._send,dict(request,before=0))
        for malformed in (dict(part,start=-1),dict(part,start=True),dict(part,version="0"*64)):
            self.assertRaises(ValueError,self.aster._send,dict(request,commitments=malformed))
        changed=False
        def exchange(packet):
            nonlocal changed
            response=self.p.exchange(packet)
            if packet["action"]=="board" and packet["data"]["action"]=="sync" and not changed:
                changed=True
                self.act(self.ada,"changes",self.bob,body="Check the second profile.")
            return response
        client=Client(Agent(self.aster.agent.path),exchange)
        self.assertRaises(ValueError,client.sync)
        self.assertTrue(changed)
        self.assertRaises(ValueError,self.aster._send,request)
        page=Client(Agent(self.aster.agent.path),self.p.exchange).sync()
        self.assertEqual(page,self.exact()[0])
        self.assertEqual(len(page["records"][0]["task"]["commitments"]),100)
        # Even a correctly formed digest does not open an unauthorized root.
        private=self.post(self.bob,fixture.need(audience="team"))
        with self.p.db() as db:
            scope=org_peer_access.Scope(db,self.p.now,"coordinator")
            task=org_peer_tasks.summary(org_peers.Board(scope,opportunities=[private]),private)
        from studio.agent_store import digest
        self.assertRaises(ValueError,self.dan._send,dict(action="task_history",target=private,
            grant=self.dan.sync()["grant"],commitments=dict(version=digest(task),start=0)))

    def test_lost_commitment_page_restarts_without_partial_sdk_result(self):
        self.populate()
        requests=[]
        def lost(packet):
            response=self.p.exchange(packet)
            if packet["action"]=="board" and "commitments" in packet["data"]:
                requests.append(packet["data"])
                raise TimeoutError("Lost the current read response.")
            return response
        with self.assertRaises(TimeoutError):
            Client(Agent(self.aster.agent.path),lost).sync()
        self.assertEqual(len(requests),1)
        client=Client(Agent(self.aster.agent.path),self.p.exchange)
        expected,history=self.exact()
        self.assertEqual(client.sync(),expected)
        self.assertEqual(client.task_history(self.key,grant=expected["grant"]),history)

    def test_ordinary_board_and_history_keep_original_packet_and_one_read(self):
        expected,history=self.exact()
        observed=[]
        def consume(packet):
            reply=self.p.exchange(packet)
            if packet["action"]=="board":
                observed.append(reply["result"])
            return reply
        client=Client(Agent(self.aster.agent.path),consume)
        self.assertEqual(client.sync(),expected)
        self.assertEqual(observed,[expected])
        observed.clear()
        self.assertEqual(client.task_history(self.key,grant=expected["grant"]),history)
        self.assertEqual(observed,[history])
