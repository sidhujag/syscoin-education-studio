"""Native transactional raw App stream heads, never a visibility decision."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic,sleep
from unittest import TestCase

from studio import org_app_chat as cards, org_app_heads as heads, org_store
from tests.native_pg_fixture import native_workspace,reopen_workspace
from tests.native_signed_checks import measured,assert_read_only


class NativeHeads(TestCase):
    def setUp(self):
        self.w=self.enterContext(native_workspace("founder",now=100))
        self.thread="group:1"
        with self.w.org_database(write=True) as db:
            self.thread="group:"+str(db.execute("""INSERT INTO org_chat_groups(title,creator,created_at)
                VALUES('Heads','owner',100) RETURNING id""").fetchone()[0])
            self.other="group:"+str(db.execute("""INSERT INTO org_chat_groups(title,creator,created_at)
                VALUES('Other heads','owner',100) RETURNING id""").fetchone()[0])

    def event(self,db,thread=None,body=None):
        event=org_store.event(db,100,"owner","group","Heads",body or cards._FORM_BODY)
        db.execute("INSERT INTO org_chat_log VALUES(%s,%s,0)",(event,thread or self.thread))
        return event

    def card(self,db,event,seq=0,*,thread=None,mode="form",app="reference",revision="revision",actor="owner",
             source="fixture-source",checksum="fixture-checksum"):
        db.execute("""INSERT INTO org_app_cards(event,actor,thread,root,parent,app,revision,source,checksum,mode,updated,seq)
            VALUES(%s,%s,%s,0,NULL,%s,%s,%s,%s,%s,100,%s)""",
            (event,actor,thread or self.thread,app,revision,source,checksum,mode,seq))
        return event

    def projection(self,db):
        return {tuple(row[:5]):tuple(row[5:]) for row in db.execute("""SELECT app,revision,thread,actor,mode,
            event_head,seq,seq_event FROM studio_app_card_heads WHERE NOT is_range AND range_id=0""")}

    def exact_ranges(self,db):
        expected={}
        for event,app,revision,thread,actor,source,checksum in db.execute(
                "SELECT event,app,revision,thread,actor,source,checksum FROM org_app_cards WHERE mode='form'"):
            key=(app,revision,thread,actor,source,checksum)
            expected[key]=max(event,expected.get(key,0))
        actual={}
        for row in db.execute("""SELECT h.app,h.revision,h.thread,h.actor,c.source,h.checksum,
                h.event_head,h.range_id,h.seq,h.seq_event FROM studio_app_card_heads h
                LEFT JOIN org_app_cards c ON c.event=h.event_head AND c.app=h.app AND c.revision=h.revision
                  AND c.thread=h.thread AND c.actor=h.actor AND c.mode=h.mode AND c.checksum=h.checksum
                WHERE h.is_range"""):
            key=tuple(row[:6])
            self.assertNotIn(key,actual)
            self.assertGreater(row[7],0)
            self.assertEqual(tuple(row[8:]),(0,0))
            actual[key]=(row[6],row[7])
        self.assertEqual({key:value[0] for key,value in actual.items()},expected)
        return actual

    def exact_projection(self,db):
        expected={}
        for event,app,revision,thread,actor,mode,seq in db.execute(
                "SELECT event,app,revision,thread,actor,mode,seq FROM org_app_cards"):
            key=(app,"" if mode=="interactive" else revision,thread,actor,mode)
            top=expected.get(key,(event,seq,event))
            expected[key]=(max(top[0],event),*max(top[1:],(seq,event)))
        actual=self.projection(db)
        self.assertEqual(actual,expected)
        self.exact_ranges(db)
        return actual

    def test_exact_heads_follow_raw_bulk_key_moves_decreases_cascade_and_rollback(self):
        with self.w.org_database(write=True) as db:
            first=self.card(db,self.event(db),8)
            second=self.card(db,self.event(db),9)
            interactive=[self.card(db,self.event(db,body=cards._INTERACTIVE_BODY),app="",revision="source-"+str(i),
                                    mode="interactive") for i in range(2)]
            third=self.card(db,self.event(db,self.other),thread=self.other,seq=17)
            original=self.exact_projection(db)
            main=("reference","revision",self.thread,"owner","form")
            self.assertEqual(original[main],(second,9,second))
            self.assertEqual(original[("","",self.thread,"owner","interactive")],
                             (interactive[1],0,interactive[1]))

            # Both structural directions can change in a native statement.
            db.execute("UPDATE org_app_cards SET seq=2 WHERE event=%s",(second,))
            self.assertEqual(self.exact_projection(db)[main],(second,8,first))
            db.execute("UPDATE org_app_cards SET app='second-app',revision='second-revision' WHERE event=%s",(second,))
            self.assertEqual(self.exact_projection(db)[main],(first,8,first))
            db.execute("UPDATE org_app_cards SET app='reference',revision='revision',seq=11 WHERE event=%s",(second,))
            self.assertEqual(self.exact_projection(db)[main],(second,11,second))
            unchanged=self.exact_projection(db)
            db.execute("UPDATE org_app_cards SET source='different',checksum='changed' WHERE event=%s",(second,))
            self.assertEqual(self.exact_projection(db),unchanged)

            with db.transaction(force_rollback=True):
                db.execute("DELETE FROM org_app_cards WHERE event=%s",(second,))
                self.assertEqual(self.exact_projection(db)[main],(first,8,first))
                db.execute("UPDATE org_app_cards SET seq=0 WHERE event = ANY(%s::bigint[])",(interactive+[third],))
                self.exact_projection(db)
            self.assertEqual(self.exact_projection(db),unchanged)
            # Actual event FK cascade, after removing its separate restrictive
            # chat-log link. Other historical raw records remain intact.
            db.execute("DELETE FROM org_chat_log WHERE event_id=%s",(second,))
            db.execute("DELETE FROM org_events WHERE id=%s",(second,))
            self.assertEqual(self.exact_projection(db)[main],(first,8,first))
            db.execute("DELETE FROM org_app_cards WHERE event = ANY(%s::bigint[])",([first,*interactive],))
            final=self.exact_projection(db)
            self.assertNotIn(main,final)
            self.assertNotIn(("","",self.thread,"owner","interactive"),final)
            self.assertEqual(final[("reference","revision",self.other,"owner","form")],(third,17,third))
        with self.w.org_database() as db:
            self.assertEqual(self.exact_projection(db),final)

    def test_same_checksum_full_source_cross_swap_and_moved_original_seed(self):
        with self.w.org_database(write=True) as db:
            a1=self.card(db,self.event(db),1,source="source A")
            a2=self.card(db,self.event(db),2,source="source A")
            b1=self.card(db,self.event(db),3,source="source B")
            b2=self.card(db,self.event(db),4,source="source B")
            key=("reference","revision",self.thread,"owner")
            a,b=key+("source A","fixture-checksum"),key+("source B","fixture-checksum")
            old=self.exact_ranges(db)
            self.assertEqual((old[a][0],old[b][0]),(a2,b2))
            self.assertNotEqual(old[a][1],old[b][1])
            # Both old representatives swap exact raw source in a single
            # statement, with identical checksums. Capture OLD IDs before
            # either repair can select the other group's moved representative.
            db.execute("""UPDATE org_app_cards SET source=CASE WHEN event=%s THEN 'source B' ELSE 'source A' END
                WHERE event = ANY(%s::bigint[])""",(a2,[a2,b2]))
            swapped=self.exact_ranges(db)
            self.assertEqual(swapped[a],(b2,old[a][1]))
            self.assertEqual(swapped[b],(b1,old[b][1]))
            # Moving the first event must not reuse A's internal range key
            # while the old same-checksum source range remains alive.
            db.execute("UPDATE org_app_cards SET source='source C' WHERE event=%s",(a1,))
            moved=self.exact_ranges(db)
            c=key+("source C","fixture-checksum")
            self.assertEqual(moved[a],swapped[a])
            self.assertEqual(moved[c][0],a1)
            self.assertNotIn(moved[c][1],(old[a][1],old[b][1]))
            # Same raw source can occur under another grant checksum.
            db.execute("UPDATE org_app_cards SET source='source C',checksum='new-grant' WHERE event=%s",(b1,))
            granted=self.exact_ranges(db)
            new_c=key+("source C","new-grant")
            self.assertEqual(granted[b][0],a2)
            self.assertEqual(granted[new_c][0],b1)
            self.assertNotEqual(granted[c][1],granted[new_c][1])
            # Sequence-only edits do not change source range identity/head.
            db.execute("UPDATE org_app_cards SET seq=seq+20 WHERE event = ANY(%s::bigint[])",([a1,a2,b1,b2],))
            self.assertEqual(self.exact_ranges(db),granted)
            with db.transaction(force_rollback=True):
                db.execute("UPDATE org_app_cards SET source='rollback' WHERE event=%s",(b1,))
                self.exact_ranges(db)
            self.assertEqual(self.exact_ranges(db),granted)
            db.execute("DELETE FROM org_chat_log WHERE event_id=%s",(a1,))
            db.execute("DELETE FROM org_events WHERE id=%s",(a1,))
            self.assertNotIn(c,self.exact_ranges(db))
            self.exact_projection(db)

    def test_raw_latest_invalid_source_older_exact_order_and_deliberate_rebuild(self):
        revisions=org_store.compact({"reference":"revision","empty":"other"})
        with self.w.org_database(write=True) as db:
            old=self.card(db,self.event(db),5)
            invalid=[self.card(db,self.event(db,body="Edited source"),i+10) for i in range(4)]
            visible=self.card(db,self.event(db,self.other),thread=self.other,seq=6)
            self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions)],[visible,old])
            self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions,self.thread)],[old])
            # The sequence head can be a vote on a pre-stay event while a
            # newer event has a lower sequence. The raw event head bounds
            # eligibility; the ordered sequence head alone cannot.
            newest=self.card(db,self.event(db),seq=4)
            db.execute("UPDATE org_app_cards SET seq=50 WHERE event=%s",(old,))
            self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions,self.thread,old)],[newest])
            self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions)],[old,visible,newest])
            raw=self.exact_projection(db)
            ranges={k:v[0] for k,v in self.exact_ranges(db).items()}
            self.assertEqual(raw[("reference","revision",self.thread,"owner","form")],(newest,50,old))
        before=self.w.revision()
        # Deliberate derived-index absence uses the same authoritative read,
        # never DDL on the read; explicit installer can rebuild current data.
        with self.w.org_database(write=True) as db:
            db.execute("DROP TABLE studio_app_card_heads")
        with self.w.org_database() as db:
            sql=[]
            with measured(db,sql=sql):
                self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions)],[old,visible,newest])
            assert_read_only(sql)
            self.assertFalse(heads.installed(db))
        with self.w.org_database(write=True) as db:
            heads.install(db)
            self.assertEqual(self.exact_projection(db),raw)
            self.assertEqual({k:v[0] for k,v in self.exact_ranges(db).items()},ranges)
            heads.install(db,rebuild=True)
            self.assertEqual(self.exact_projection(db),raw)
            self.assertEqual({k:v[0] for k,v in self.exact_ranges(db).items()},ranges)
            self.assertEqual([r["event"] for r in cards._stamp_rows(db,revisions)],[old,visible,newest])
        self.assertEqual(self.w.revision(),before)

    def test_whole_projection_repair_requires_exclusive_writer(self):
        with self.w.org_database(write=True) as db:
            self.card(db,self.event(db),1)
            self.card(db,self.event(db,self.other),thread=self.other,seq=2)
            expected=self.exact_projection(db)
        before=self.w.revision()
        with self.w.org_database(write=True,scoped=True) as db:
            with self.assertRaisesRegex(RuntimeError,"exclusive shared writer"):
                heads.install(db,rebuild=True)
            self.assertEqual(self.exact_projection(db),expected)
        with self.w.org_database() as db:
            with self.assertRaisesRegex(RuntimeError,"exclusive shared writer"):
                heads.install(db,rebuild=True)
            self.assertEqual(self.exact_projection(db),expected)
        self.assertEqual(self.w.revision(),before)

    def test_concurrent_same_checksum_source_move_and_insert_in_both_commit_orders(self):
        with self.w.org_database(write=True) as db:
            a1=self.card(db,self.event(db),source="source A")
            a2=self.card(db,self.event(db),source="source A")
            b1=self.card(db,self.event(db),source="source B")
            new_a1,new_a2=self.event(db),self.event(db)
            original=self.exact_ranges(db)
        sibling=reopen_workspace(self,self.w)
        observer=reopen_workspace(self,self.w)
        key=("reference","revision",self.thread,"owner")
        a,b=key+("source A","fixture-checksum"),key+("source B","fixture-checksum")
        def race(first,second):
            held,release,attempting=Event(),Event(),Event()
            pids={}
            def hold():
                with self.w.org_database(write=True,scoped=True) as db:
                    pids["holder"]=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                    first(db)
                    held.set()
                    self.assertTrue(release.wait(10))
            def wait():
                self.assertTrue(held.wait(10))
                with sibling.org_database(write=True,scoped=True) as db:
                    pids["waiter"]=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                    attempting.set()
                    second(db)
            with ThreadPoolExecutor(2) as executor:
                holder=executor.submit(hold)
                waiter=executor.submit(wait)
                try:
                    self.assertTrue(attempting.wait(10))
                    deadline=monotonic()+5
                    with observer.pool.connection() as pg:
                        while pids["holder"] not in pg.execute("SELECT pg_blocking_pids(%s)",
                                                              (pids["waiter"],)).fetchone()[0]:
                            self.assertLess(monotonic(),deadline)
                            sleep(.01)
                finally:
                    release.set()
                holder.result(timeout=10)
                waiter.result(timeout=10)
        def move(event):
            return lambda db:db.execute("UPDATE org_app_cards SET source='source B' WHERE event=%s",(event,))
        race(move(a2),lambda db:self.card(db,new_a1,source="source A"))
        with self.w.org_database() as db:
            first=self.exact_ranges(db)
            self.assertEqual(first[a],(new_a1,original[a][1]))
            self.assertEqual(first[b],(max(a2,b1),original[b][1]))
        race(lambda db:self.card(db,new_a2,source="source A"),move(a1))
        with self.w.org_database() as db:
            final=self.exact_ranges(db)
            self.assertEqual(final[a],(new_a2,original[a][1]))
            self.assertEqual(final[b],first[b])
            self.exact_projection(db)

    def test_same_key_repair_and_insert_keep_winner_without_blocking_other_key(self):
        with self.w.org_database(write=True) as db:
            older=self.card(db,self.event(db),1)
            latest=self.card(db,self.event(db),2)
            new=self.event(db)
            unrelated=self.event(db,self.other)
        sibling=reopen_workspace(self,self.w)
        independent=reopen_workspace(self,self.w)
        held,release,attempting,done=Event(),Event(),Event(),Event()
        pids={}
        def remove():
            with self.w.org_database(write=True,scoped=True) as db:
                pids["holder"]=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                db.execute("DELETE FROM org_app_cards WHERE event=%s",(latest,))
                self.assertEqual(self.exact_projection(db)[("reference","revision",self.thread,"owner","form")],
                                 (older,1,older))
                held.set()
                self.assertTrue(release.wait(10))
        def insert():
            self.assertTrue(held.wait(10))
            with sibling.org_database(write=True,scoped=True) as db:
                pids["waiter"]=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                attempting.set()
                self.card(db,new,3)
                done.set()
        def another():
            self.assertTrue(held.wait(10))
            with independent.org_database(write=True,scoped=True) as db:
                self.card(db,unrelated,7,thread=self.other)
        with ThreadPoolExecutor(3) as executor:
            holder=executor.submit(remove)
            waiter=executor.submit(insert)
            separate=executor.submit(another)
            try:
                self.assertTrue(attempting.wait(10))
                separate.result(timeout=10)
                # Observe the actual same-key row lock, not a timing guess.
                deadline=monotonic()+5
                with independent.pool.connection() as pg:
                    while pids["holder"] not in pg.execute("SELECT pg_blocking_pids(%s)",
                                                          (pids["waiter"],)).fetchone()[0]:
                        self.assertLess(monotonic(),deadline)
                        sleep(.01)
                self.assertFalse(done.is_set())
            finally:
                release.set()
            holder.result(timeout=10)
            waiter.result(timeout=10)
        with self.w.org_database() as db:
            final=self.exact_projection(db)
            self.assertEqual(final[("reference","revision",self.thread,"owner","form")],(new,3,new))
            self.assertEqual(final[("reference","revision",self.other,"owner","form")],(unrelated,7,unrelated))
