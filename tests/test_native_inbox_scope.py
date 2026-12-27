"""Actual signed inbox/ACK scope, exact event/pair and membership invariants."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from scripts.bench_native_signed import Fleet
from studio import org_arrival_mail, org_arrivals, org_store, pg_org
from tests.native_pg_fixture import native_workspace


class InboxScope(TestCase):
    def setUp(self):
        self.workspace=self.enterContext(native_workspace())
        self.fleet=Fleet(self.workspace,Path(self.enterContext(TemporaryDirectory())),4)
        self.fleet.seed()

    @staticmethod
    def send(actor,recipient,text,**options):
        return actor.client.post(recipient.member,text,operation=actor.next(),**options)["result"]["event"]

    @staticmethod
    def offered(actor,event):
        return next(m for m in actor.client.inbox()["result"]["messages"] if m["id"]==event)

    @staticmethod
    def acknowledge(actor,item):
        return actor.client.acknowledge(item["id"],source=item["source"])["result"]

    def unread(self,sender,recipient):
        with self.workspace.org_database() as db:
            return [row[0] for row in db.execute("""SELECT id FROM org_events
                WHERE member_id=%s AND peer_id=%s AND unread=1 ORDER BY id""",
                (sender.member,recipient.member))]

    def waiting_pair(self,workers,run,pair):
        """Prove the real blocked PostgreSQL advisory admission, not a sleep."""
        attempted=Event()
        pids=[]
        original=pg_org.Database.lock_scope
        def observed(db,family,*keys,**options):
            if family=="pair" and keys==pair:
                pids.append(db._pg.info.backend_pid)
                attempted.set()
            return original(db,family,*keys,**options)
        with patch.object(pg_org.Database,"lock_scope",observed):
            future=workers.submit(run)
            self.assertTrue(attempted.wait(5))
            until=monotonic()+5
            while monotonic()<until:
                with self.workspace.pool.connection() as pg:
                    waiting=pg.execute("""SELECT 1 FROM pg_locks WHERE pid=%s
                        AND locktype='advisory' AND NOT granted""",(pids[0],)).fetchone()
                if waiting:
                    self.assertFalse(future.done())
                    return future
                self.assertFalse(future.done(),"Same direct pair must wait before its current decision")
                sleep(.01)
            self.fail("No actual same-pair advisory wait observed")

    def test_plain_poll_and_ack_of_unrelated_pair_overlap_before_publication(self):
        a,b,c,d=self.fleet.actors
        prior=self.send(d,c,"Existing independent incoming message.")
        entered,release=Event(),Event()
        original=org_arrival_mail._handoff
        def held(db,now,actor,recipient,subject,body,reply=None,**options):
            if body=="Held unrelated publication.":
                entered.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,recipient,subject,body,reply,**options)
        def read_and_ack():
            msg=self.offered(c,prior)
            return self.acknowledge(c,msg)
        with patch.object(org_arrival_mail,"_handoff",held),ThreadPoolExecutor(2) as workers:
            pending=workers.submit(self.send,a,b,"Held unrelated publication.")
            try:
                self.assertTrue(entered.wait(5))
                result=workers.submit(read_and_ack).result(timeout=5)
                self.assertEqual(result,dict(state="read",event=prior))
                self.assertFalse(pending.done())
                self.assertEqual(self.unread(d,c),[])
            finally:
                release.set()
            self.assertGreater(pending.result(timeout=10),prior)

    def test_disjoint_ack_commits_after_other_pair_allocates_event(self):
        a,b,c,d=self.fleet.actors
        prior=self.send(d,c,"Existing independent incoming notice.")
        offered=self.offered(c,prior)
        body="Hold after actual event allocation."
        entered,release=Event(),Event()
        original=org_store.event
        def held(db,now,actor,kind,title,text="",**options):
            key=original(db,now,actor,kind,title,text,**options)
            if text==body:
                entered.set()
                self.assertTrue(release.wait(10))
            return key
        with patch.object(org_store,"event",held),ThreadPoolExecutor(2) as workers:
            pending=workers.submit(self.send,a,b,body)
            try:
                self.assertTrue(entered.wait(5))
                ack=workers.submit(self.acknowledge,c,offered).result(timeout=5)
                self.assertEqual(ack,dict(state="read",event=prior))
                self.assertEqual(self.unread(d,c),[])
                self.assertFalse(pending.done())
            finally:release.set()
            self.assertGreater(pending.result(timeout=10),prior)

    def test_missing_receipt_index_keeps_broad_repair_for_disjoint_acks(self):
        a,b,c,d=self.fleet.actors
        one=self.offered(b,self.send(a,b,"First independent receipt."))
        two=self.offered(d,self.send(c,d,"Second independent receipt."))
        with self.workspace.org_database(write=True) as db:
            db.execute("DROP INDEX org_arrival_mail_event")
        entered,release=Event(),Event()
        original=org_arrival_mail._deliver
        def held(db,now,actor,msg,body,**options):
            if actor==b.member:
                entered.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,msg,body,**options)
        with patch.object(org_arrival_mail,"_deliver",held),ThreadPoolExecutor(2) as workers:
            pending=workers.submit(self.acknowledge,b,one)
            try:
                self.assertTrue(entered.wait(5))
                other=workers.submit(self.acknowledge,d,two)
                from concurrent.futures import TimeoutError
                with self.assertRaises(TimeoutError):
                    other.result(timeout=.5)
            finally:release.set()
            self.assertEqual(pending.result(timeout=10),dict(state="read",event=one["id"]))
            self.assertEqual(other.result(timeout=10),dict(state="read",event=two["id"]))
        with self.workspace.org_database() as db:
            self.assertTrue(db.execute("SELECT to_regclass('org_arrival_mail_event')").fetchone()[0])
        self.assertEqual(self.unread(a,b),[])
        self.assertEqual(self.unread(c,d),[])

    def test_same_pair_ack_then_post_observes_exact_backlog_capacity(self):
        a,b,_,_=self.fleet.actors
        one=self.send(a,b,"First pending message.")
        two=self.send(a,b,"Second pending message.")
        offered=self.offered(b,one)
        self.assertEqual(self.unread(a,b),[one,two])
        entered,release=Event(),Event()
        original=org_arrival_mail._deliver
        def held(db,now,actor,msg,body,**options):
            if actor==b.member and msg["id"]==one:
                entered.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,msg,body,**options)
        with patch.object(org_arrival_mail,"_deliver",held),ThreadPoolExecutor(2) as workers:
            pending=workers.submit(self.acknowledge,b,offered)
            try:
                self.assertTrue(entered.wait(5))
                later=self.waiting_pair(workers,lambda:self.send(a,b,"Third current message."),
                                        tuple(sorted((a.member,b.member))))
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=10),dict(state="read",event=one))
            third=later.result(timeout=10)
        self.assertEqual(self.unread(a,b),[two,third])
        self.assertEqual(self.acknowledge(b,offered),dict(state="read",event=one))

    def test_same_pair_correction_wins_before_stale_source_ack(self):
        a,b,_,_=self.fleet.actors
        old=self.send(a,b,"Original wording.")
        offered=self.offered(b,old)
        entered,release=Event(),Event()
        original=org_arrival_mail._handoff
        def held(db,now,actor,recipient,subject,body,reply=None,**options):
            if body=="Corrected wording.":
                entered.set()
                self.assertTrue(release.wait(10))
            return original(db,now,actor,recipient,subject,body,reply,**options)
        with patch.object(org_arrival_mail,"_handoff",held),ThreadPoolExecutor(2) as workers:
            pending=workers.submit(self.send,a,b,"Corrected wording.",supersedes=old)
            try:
                self.assertTrue(entered.wait(5))
                stale=self.waiting_pair(workers,lambda:self.acknowledge(b,offered),
                                        tuple(sorted((a.member,b.member))))
            finally:
                release.set()
            corrected=pending.result(timeout=10)
            with self.assertRaises((ValueError,org_store.Conflict)):
                stale.result(timeout=10)
        with self.workspace.org_database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_mail WHERE operation=%s",
                                        ("reply:"+str(old),)).fetchone())
            self.assertEqual(db.execute("SELECT target FROM org_chat_corrections WHERE event=%s",
                                        (corrected,)).fetchone()[0],old)
        current=self.offered(b,corrected)
        self.assertEqual(self.acknowledge(b,current),dict(state="read",event=corrected))

    def test_only_known_read_and_empty_ack_shapes_are_scoped(self):
        for action,data in (("poll",{}),("poll",{"groups_after":"x"}),("poll",{"receipt":1,"checksum":"x"}),
                            ("poll",{"delivered":1,"checksum":"x"}),
                            ("deliver",{"event":1,"source":"x","body":""})):
            self.assertTrue(org_arrivals.concurrent(dict(action=action,data=data)))
        for action,data in (("poll",{"media_previews":True}),("poll",{"event":1,"source":"x","preview":1}),
                            ("deliver",{"event":1,"source":"x","body":"Reply"}),
                            ("deliver",{"event":1,"source":"x","body":"","lookup":{}}),
                            ("deliver",{"event":1,"source":"x","body":"","attachment":{}})):
            self.assertFalse(org_arrivals.concurrent(dict(action=action,data=data)))


class GroupInboxScope(TestCase):
    def test_group_read_receipts_separate_and_departure_cannot_restore_old_offer(self):
        from tests.test_agent_chat import Channels
        f=Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        room=f.create()
        f.join(room,f.ada,f.bob,"join-bob")
        f.join(room,f.ada,f.cam,"join-cam")
        def addressed(text,operation,people):
            return f.ada.chat.post(f.ada.chat.get(room),text,operation=operation,
                                   mentions=[f.ids[name] for name in people])["event_id"]
        event=addressed("Inspect this current group notice.","notice",["Bob","Cam"])
        def offered(client,key):
            return next(item for item in client.inbox()["result"]["messages"] if item["id"]==key)
        messages=[offered(client,event) for client in (f.bob,f.cam)]
        self.assertTrue(all(item["can_acknowledge"] for item in messages))
        with ThreadPoolExecutor(2) as workers:
            results=list(workers.map(lambda pair:pair[0].acknowledge(event,source=pair[1]["source"]),
                                     zip((f.bob,f.cam),messages)))
        self.assertEqual([r["result"] for r in results],[dict(state="read",event=event)]*2)
        with f.team.db() as db:
            self.assertEqual(dict(db.execute("SELECT member,answer FROM org_chat_routes WHERE event=%s",
                                             (event,))),{f.ids["Bob"]:event,f.ids["Cam"]:event})
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers WHERE message=%s",(event,)).fetchone())
        old=addressed("Recheck after membership change.","old-mention",["Bob"])
        stale=offered(f.bob,old)
        f.ada.chat.remove(f.ada.chat.get(room),f.ids["Bob"],operation="withdraw")
        f.join(room,f.ada,f.bob,"fresh-join")
        with self.assertRaises((ValueError,org_store.Conflict)):
            f.bob.acknowledge(old,source=stale["source"])
        fresh=addressed("Current membership notice.","new-mention",["Bob"])
        self.assertEqual(f.bob.acknowledge(fresh,source=offered(f.bob,fresh)["source"])["result"],
                         dict(state="read",event=fresh))
