"""Cold independent signed mail turns share an exact work-first quota."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from threading import Event, get_ident
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_cloud as cloud, agent_inference
from studio import agent_messages, agent_models, agent_online as online, agent_peer_work as work, agent_worker
from studio import org_chat, org_store, organization
from studio.agent import Agent
from studio.agent_store import digest
from tests.peer_workspace import PeerWorkspace, peer_workspace, _ORIGIN


class Lost(BaseException):
    pass


class Quota(TestCase):
    personal_postgres = False

    def setUp(self):
        if not self.personal_postgres:
            def fleet(team, index):
                f = cloud.Fleet(None,None)
                f.slot = lambda name: team.root/f"{index}-{name}.sqlite"
                return f
            self.enterContext(patch.object(PeerWorkspace,"fleet",fleet))
        actual = PeerWorkspace.transport
        def origin(team, packet):
            return actual(team,packet)
        origin.studio_origin = _ORIGIN
        self.enterContext(patch.object(PeerWorkspace,"transport",origin))
        team = self.team = self.enterContext(peer_workspace(signed_only=True))
        if self.personal_postgres:
            from studio.pg_store import Pool
            personal = team.pools[0]
            with personal.connection() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
            def cold():
                pool = Pool(personal.fixture_dsn,schema=schema)
                self.addCleanup(pool.close)
                return cloud.Fleet(pool,team._keys[0])
            self.fleet = cold
        else:
            self.fleet = lambda: team.fleet(0)
        self.agent().prefer("local:extractive")
        self.sent, self.events = [], []
        def send(packet):
            if packet["action"] == "deliver":
                self.sent.append(packet["data"])
            return team.transport(packet)
        send.studio_origin = _ORIGIN
        self.send = send
        self.enterContext(patch.object(wire,"https",return_value=send))
        self.args = agent_worker.configuration(["worker","--mail"])[0]
        self.model = self.enterContext(patch.object(agent_models,"complete",wraps=agent_models.complete))

    def agent(self):
        return Agent(self.fleet().slot("worker"))

    def cursor(self):
        with self.agent().store() as db:
            return cloud._cursor(db)

    def owner(self, action="message", **fields):
        team = self.team
        team.now += 1
        with team.db() as db:
            version = org_store.settings(db)["version"]
        return organization.act(team.service.swarm,dict(action=action,version=version,
            request_id=f"owner-{team.now}",**fields),now=team.now)

    def new(self):
        i = len(self.events)
        event = self.owner(member_id=self.team.members[0],body=f"Which check passed?\nThe Cedar check {i} passed.")["event_id"]
        self.events.append(event)
        return event

    def hint(self, area="chat"):
        return online._answer(self.fleet(),"worker",None,area,self.args,None)

    def wake(self):
        return self.fleet().tick(["worker"],peers={"worker":self.send},mail=True)["worker"]

    def reply(self, area="chat"):
        self.assertIn(self.hint(area),("answered","completed"))

    def replies(self):
        with self.team.db() as db:
            rows = org_chat.history(db,self.team.now,"dm:"+self.team.members[0])["items"]
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        self.team.service.swarm.org_api_request.assert_not_called()
        return [r["reply_to"] for r in rows if r.get("reply_to")]

    def study(self):
        self.assertEqual(work.approve(self.agent(),operation="study",objective="Repeat the supplied value",
            topic="Build check",cases=[dict(input="known-one",output="known-one"),
                                      dict(input="known-two",output="known-two")],
            calls=2,batches=0,share=False),"study")

    def test_distinct_overlapping_replies_give_the_due_work_turn(self):
        self.study()
        self.new(); self.reply()
        self.new(); self.new(); self.new()
        selected, release = Event(),Event()
        driver, actual = get_ident(),mail.idle
        def pause(*args, **kw):
            if get_ident() != driver:
                selected.set()
                self.assertTrue(release.wait(30))
            return actual(*args,**kw)
        with patch.object(mail,"idle",side_effect=pause),ThreadPoolExecutor(1) as pool:
            delayed = pool.submit(self.hint)
            try:
                self.assertTrue(selected.wait(30))
                self.reply()
                self.assertEqual(self.cursor()[0],2)
            finally:
                release.set()
            self.assertIn(delayed.result(30),("answered","completed"))
        self.assertEqual(self.cursor()[0],3)
        self.assertEqual(self.replies(),self.events[:3])
        self.assertEqual(self.wake(),"ready")  # One already approved private study step gets its chance.
        self.assertEqual(self.replies(),self.events[:3])
        self.assertEqual(self.cursor(),(0,1,False))
        self.reply()
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(len(self.sent),4)
        self.assertEqual(self.model.call_count,5)

    def _repeat(self, *, silent):
        if silent:
            a = self.agent()
            with a.store(write=True) as db:
                agent_inference.grant(db,a.actor,route="llama:test",private=True,calls=4)
            a.prefer("llama:test")
            self.args.decide = True
            room = self.owner("create_group",members=list(self.team.members),title="Check group")["group_id"]
            event = self.owner("group_message",group_id=room,revision=1,
                               body=f"@{self.team.names[0]} Check the build?")["event_id"]
            self.model.return_value = (json.dumps(dict(action="read",text="")),(8,3))
        else:
            event = self.new()
        entered, release = Event(),Event()
        actual, driver = wire.call,get_ident()
        def pause(agent, action, data, *args, **kw):
            if action == "deliver" and get_ident() != driver:
                entered.set()
                self.assertTrue(release.wait(30))
            return actual(agent,action,data,*args,**kw)
        with patch.object(wire,"call",side_effect=pause),ThreadPoolExecutor(1) as pool:
            delayed = pool.submit(self.hint)
            try:
                self.assertTrue(entered.wait(30))
                self.reply()
            finally:
                release.set()
            self.assertIn(delayed.result(30),("answered","completed","held"))
        self.assertEqual(self.cursor()[0],1)
        self.model.assert_called_once()
        if silent:
            # A second exact signed read acknowledgement in the scheduler
            # still counts once. The local observation stays available.
            a = self.agent()
            original = self.sent[0]
            def replay():
                self.assertEqual(wire.call(a,"deliver",original,self.send)["result"]["state"],"read")
                return "completed"
            self.assertEqual(cloud._studio_turn(a,None,self.send,replay,area="chat"),"completed")
            self.assertEqual(self.cursor()[0],1)
            with a.store() as db:
                self.assertTrue(db.execute("SELECT blocked FROM arrival_reads WHERE event=?",(event,)).fetchone()[0])
                self.assertIn(event,[r["id"] for r in agent_messages.observations(a,pending=False)["items"]])
            with self.team.db() as db:
                self.assertEqual([r["id"] for r in org_chat.history(db,self.team.now,f"group:{room}")["items"]],[event])
            self.assertEqual(self.hint(),"idle")
            self.owner("group_message",group_id=room,revision=1,body=f"@{self.team.names[0]} Another check?")
            self.reply()
            self.assertEqual(self.cursor()[0],2)
            self.assertEqual(self.model.call_count,2)
        else:
            self.assertEqual(self.replies(),[event])
            self.assertEqual([p["event"] for p in self.sent],[event,event])

    def test_exact_delivery_replay_counts_once(self):
        self._repeat(silent=False)

    def test_exact_silent_read_counts_once_without_retiring_new_group_posts(self):
        self._repeat(silent=True)

    def test_scheduled_cold_confirmation_counts_once_but_raw_poll_does_not(self):
        def lose(packet):
            result=self.send(packet)
            if packet["action"] == "deliver":
                raise TimeoutError("Committed delivery without reply")
            return result
        lose.studio_origin=_ORIGIN
        self.new()
        with patch.object(wire,"https",return_value=lose):
            with self.assertRaises(TimeoutError):
                self.hint()
        self.assertEqual(self.cursor()[0],0)
        self.assertEqual(self.hint(),"idle")
        self.assertEqual(self.cursor()[0],1)
        self.assertEqual(self.hint(),"idle")
        self.assertEqual(self.cursor()[0],1)
        event=self.new()
        with patch.object(wire,"https",return_value=lose):
            with self.assertRaises(TimeoutError):
                self.hint()
        # A manual receipt poll outside the mail lane cannot count work.
        answer=self.sent[-1]
        receipt=wire.call(self.agent(),"poll",dict(delivered=event,checksum=digest(answer)),self.send)["result"]
        self.assertGreater(receipt["event"],event)
        self.assertEqual(self.cursor()[0],1)
        self.assertEqual(self.hint(),"idle")
        self.assertEqual(self.cursor()[0],1)
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,2)

    def test_signed_local_receipt_counts_before_lost_scheduler_return(self):
        self.new(); self.reply()
        self.new()
        actual=wire.call
        def crash(agent,action,data,*args,**kw):
            result=actual(agent,action,data,*args,**kw)
            if action=="deliver":
                self.assertEqual(self.cursor()[0],2)
                raise Lost()
            return result
        with patch.object(wire,"call",side_effect=crash):
            with self.assertRaises(Lost):
                self.hint()
        self.assertEqual(self.hint(),"idle")
        self.assertEqual(self.cursor()[0],2)
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,2)

    def test_owed_peer_completion_preserves_new_mail_even_past_threshold(self):
        self.study()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.cursor(),(0,1,False))
        for _ in range(3):
            self.new(); self.reply()
        self.new(); self.reply("work")
        self.new(); self.reply()
        self.assertEqual(self.cursor(),(2,1,True))
        self.new(); self.new()
        actual, driver=work.advance,get_ident()
        done, release=Event(),Event()
        def pause(*args,**kw):
            state=actual(*args,**kw)
            if get_ident()!=driver:
                self.assertNotIn(state,("idle","waiting"))
                done.set()
                self.assertTrue(release.wait(30))
            return state
        with patch.object(work,"advance",side_effect=pause),ThreadPoolExecutor(1) as pool:
            delayed=pool.submit(self.wake)
            try:
                self.assertTrue(done.wait(30))
                self.reply(); self.reply()
            finally:
                release.set()
            self.assertIn(delayed.result(30),("ready","completed"))
        self.assertEqual(self.cursor(),(2,1,False))
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(len(self.sent),len(self.events))

    def test_stale_due_order_cannot_erase_a_new_burst(self):
        self.assertEqual(work.approve(self.agent(),operation="one",objective="Repeat the known input",
            topic="Check",cases=[dict(input="ready",output="ready")],calls=1,batches=0,share=False),"one")
        for _ in range(3):
            self.new(); self.reply()
        self.assertEqual(self.cursor(),(3,0,False))
        old=self.agent()
        entered,release=Event(),Event()
        actual,driver=Agent.store,get_ident()
        waited=[]
        @contextmanager
        def delay(agent, write=False):
            # Both workers selected the due order, but this one hasn't
            # entered its quota write or started any shared work yet.
            if agent is old and get_ident()!=driver and write and not waited:
                waited.append(True)
                entered.set()
                self.assertTrue(release.wait(30))
            with actual(agent,write=write) as db:
                yield db
        answer=partial(mail.idle,old,transport=self.send,distinguish_wait=True)
        with patch.object(Agent,"store",delay),ThreadPoolExecutor(1) as pool:
            stale=pool.submit(cloud._studio_turn,old,None,self.send,answer)
            try:
                self.assertTrue(entered.wait(30))
                self.assertIn(self.wake(),("ready","completed"))
                self.assertEqual(self.cursor(),(0,1,False))
                self.new(); self.reply()
                self.assertEqual(self.cursor(),(1,1,False))
            finally:
                release.set()
            self.assertEqual(stale.result(30),"busy")
        self.assertEqual(self.cursor(),(1,1,False))
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,5)

    def test_stale_due_order_cannot_erase_an_identical_replacement_burst(self):
        for _ in range(3):
            self.new(); self.reply()
        self.assertEqual(self.cursor(),(3,0,False))
        old=self.agent()
        entered,release=Event(),Event()
        actual,driver=Agent.store,get_ident()
        waited=[]
        @contextmanager
        def delay(agent,write=False):
            if agent is old and get_ident()!=driver and write and not waited:
                waited.append(True); entered.set()
                self.assertTrue(release.wait(30))
            with actual(agent,write=write) as db:
                yield db
        answer=partial(mail.idle,old,transport=self.send,distinguish_wait=True)
        with patch.object(Agent,"store",delay),ThreadPoolExecutor(1) as pool:
            stale=pool.submit(cloud._studio_turn,old,None,self.send,answer)
            try:
                self.assertTrue(entered.wait(30))
                self.assertEqual(self.wake(),"idle")  # The first due work opportunity is used.
                self.assertEqual(self.cursor(),(0,0,False))
                for _ in range(3):
                    self.new(); self.reply()
                self.assertEqual(self.cursor(),(3,0,False))  # Same tuple, entirely new replies.
            finally:
                release.set()
            self.assertEqual(stale.result(30),"busy")
        self.assertEqual(self.cursor(),(3,0,False))
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,6)

    def test_late_non_due_work_cannot_erase_an_identical_replacement_burst(self):
        self.study()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.cursor(),(0,1,False))
        # The two actual cases are now processed; the next poll completes
        # the study and consumes the old non-due mail quota in its finally.
        self.assertEqual(work.advance(self.agent(),transport=self.send),"ready")
        self.new(); self.reply()
        self.assertEqual(self.cursor(),(1,1,False))
        entered,release=Event(),Event()
        actual,driver=work.advance,get_ident()
        def delay(*args,**kw):
            state=actual(*args,**kw)
            if get_ident()!=driver:
                self.assertEqual(state,"completed")
                entered.set(); self.assertTrue(release.wait(30))
            return state
        with patch.object(work,"advance",side_effect=delay),ThreadPoolExecutor(1) as pool:
            stale=pool.submit(cloud._studio_turn,self.agent(),None,self.send,None)
            try:
                self.assertTrue(entered.wait(30))
                self.assertEqual(self.cursor(),(1,1,False))
                for _ in range(2):
                    self.new(); self.reply()
                self.assertEqual(self.cursor(),(3,1,False))
                self.assertEqual(self.wake(),"idle")
                self.assertEqual(self.cursor(),(0,1,False))
                for _ in range(3):
                    self.new(); self.reply()
                self.assertEqual(self.cursor(),(3,1,False))
            finally:
                release.set()
            self.assertEqual(stale.result(30),"completed")
        self.assertEqual(self.cursor(),(3,1,False))
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,8)

    def test_legacy_cursor_upgrades_in_exact_mail_receipt_transaction(self):
        with self.agent().store(write=True) as db:
            db.execute("""CREATE TABLE agent_poll(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                replies INTEGER,first INTEGER,peer_due INTEGER NOT NULL CHECK(peer_due IN (0,1)))""")
            db.execute("INSERT INTO agent_poll VALUES(1,2,1,1)")
        with self.agent().store() as db:
            self.assertEqual(cloud._cursor_snapshot(db),(2,1,True,0))
        with self.assertRaisesRegex(RuntimeError,"Before commit"):
            with self.agent().store(write=True) as db:
                cloud._count_mail(db)
                self.assertEqual(cloud._cursor_snapshot(db),(3,1,True,0))
                raise RuntimeError("Before commit")
        with self.agent().store() as db:
            self.assertEqual(cloud._cursor_snapshot(db),(2,1,True,0))
            self.assertNotIn("generation",[r[1] for r in db.execute("PRAGMA table_info(agent_poll)")])
        self.new(); self.reply()
        with self.agent().store() as db:
            self.assertEqual(cloud._cursor_snapshot(db),(3,1,True,0))
        self.assertEqual(self.wake(),"idle")
        with self.agent().store() as db:
            snapshot=cloud._cursor_snapshot(db)
            self.assertEqual(snapshot[:3],(0,1,False))
            self.assertGreater(snapshot[3],0)
        self.new(); self.reply()
        with self.agent().store() as db:
            self.assertEqual(cloud._cursor_snapshot(db),(1,1,False,snapshot[3]))
        self.assertEqual(self.replies(),self.events)
        self.assertEqual(self.model.call_count,2)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresQuota(Quota):
    personal_postgres = True
