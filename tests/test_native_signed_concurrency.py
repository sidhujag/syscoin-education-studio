"""Actual native shared commit/receipt order; no model or external provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, org_store as store
from tests import test_agent_chat as chat_fixture


class ConcurrentSigned(TestCase):
    def setUp(self):
        f=self.f=chat_fixture.Channels()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.p=f.team

    def test_shared_grant_is_current_after_admission_wait_with_rr_default(self):
        from copy import copy
        from time import monotonic, sleep
        from psycopg.conninfo import make_conninfo
        from psycopg.errors import SerializationFailure
        from studio import cloud_assembly, org_arrivals, org_peers, org_shared_work, pg_workspace
        from studio.pg_store import Pool
        from tests.native_pg_fixture import SOURCES
        from tests.test_peer_placement import GOAL
        from tests.test_peer_records import need
        f,p=self.f,self.p
        with p.path.pool.connection() as pg:
            schema,=pg.execute('SELECT current_schema()').fetchone()
        dsn=make_conninfo(p.path.pool.fixture_dsn, application_name='fixture-rr-authority',
                         options=f'-csearch_path={schema} -cdefault_transaction_isolation=repeatable\\ read')
        pool=Pool(dsn,shared=True)
        self.addCleanup(pool.close)
        reader=pg_workspace.Workspace(pool,SOURCES)
        with pool.connection() as pg:
            self.assertEqual(pg.execute('SHOW default_transaction_isolation').fetchone()[0],'repeatable read')
            effective=pg.execute('SHOW transaction_isolation').fetchone()[0]
        with reader.org_database() as db:
            self.assertEqual(db.execute('SHOW transaction_isolation').fetchone()[0],'repeatable read')
            self.assertEqual(db.execute('SHOW transaction_read_only').fetchone()[0],'on')
        service=copy(p.service);service.swarm=copy(p.service.swarm);service.swarm.db_path=reader
        old=f.ada.work.sync()['grant']
        data=dict(action='publish',grant=old,operation='rr-authority',item=need(),operator=f.ada.work._tag)
        request=wire._request(f.ada,'board',data,'')
        self.assertTrue(org_arrivals.concurrent(request))
        with p.db() as db:
            serial=db.execute('SELECT serial FROM org_arrivals WHERE reference=%s',(request['reference'],)).fetchone()[0]
            entries=db.execute('SELECT count(*) FROM org_peer_entries').fetchone()[0]
        revision=p.path.revision()
        paused,release=Event(),Event()
        def pause():
            with p.db() as db:
                org_shared_work.change(db,p.now,GOAL,False)
                paused.set();self.assertTrue(release.wait(10))
        def dispatch():
            return wire._exchange(request,lambda packet:cloud_assembly.exchange(service,packet))
        with patch.object(org_peers,'_write',wraps=org_peers._write) as accepted, ThreadPoolExecutor(2) as workers:
            owner=workers.submit(pause)
            try:
                self.assertTrue(paused.wait(5))
                later=workers.submit(dispatch)
                until=monotonic()+5
                while monotonic()<until:
                    with p.path.pool.connection() as pg:
                        waiting=pg.execute("SELECT 1 FROM pg_stat_activity WHERE application_name='fixture-rr-authority' AND wait_event_type='Lock' AND wait_event='advisory'").fetchone()
                    if waiting:
                        break
                    self.assertFalse(later.done());sleep(.01)
                else:
                    self.fail('No actual native authority lock wait')
                self.assertFalse(later.done())
            finally:
                release.set()
            owner.result(timeout=10)
            denial=None
            try: later.result(timeout=10)
            except (store.Conflict,SerializationFailure) as exc: denial=exc
            accepted.assert_not_called()
        self.assertIsInstance(denial,store.Conflict)
        self.assertEqual(effective,'read committed')
        self.assertEqual(p.path.revision(),revision+1)
        with p.db() as db:
            self.assertFalse(org_shared_work.access(db)['enabled'])
            self.assertEqual(db.execute('SELECT serial FROM org_arrivals WHERE reference=%s',(request['reference'],)).fetchone()[0],serial)
            self.assertEqual(db.execute('SELECT count(*) FROM org_peer_entries').fetchone()[0],entries)
            self.assertFalse(db.execute("SELECT 1 FROM org_peer_writes WHERE operation='rr-authority'").fetchone())
        p.share(True)
        fresh=f.ada.work.sync()['grant'];self.assertNotEqual(fresh,old)
        retry=wire._request(f.ada,'board',dict(data,grant=fresh,operation='rr-authority-current'),'')
        result=wire._exchange(retry,lambda packet:cloud_assembly.exchange(service,packet))['result']
        self.assertGreater(result['id'],0)
        with p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_writes WHERE operation='rr-authority-current'").fetchone()[0],1)

    def test_shared_pool_modes_preserve_portal_and_personal_boundaries(self):
        from psycopg.conninfo import make_conninfo
        from studio import pg_workspace
        from studio.pg_store import Pool
        from tests.native_pg_fixture import SOURCES
        with self.p.path.pool.connection() as pg:
            schema,=pg.execute("SELECT current_schema()").fetchone()
        dsn=make_conninfo(self.p.path.pool.fixture_dsn,
                         options=f"-csearch_path={schema} -cdefault_transaction_isolation=repeatable\\ read")
        shared=Pool(dsn,shared=True)
        personal=Pool(dsn)
        self.addCleanup(shared.close)
        self.addCleanup(personal.close)
        self.assertTrue(shared.shared_coordination)
        self.assertFalse(personal.shared_coordination)
        with self.assertRaises(ValueError):
            pg_workspace.Workspace(personal,SOURCES)
        with personal.connection() as pg:
            self.assertEqual(pg.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
        workspace=pg_workspace.Workspace(shared,SOURCES)
        with shared.portal_read(), shared.connection() as pg:
            self.assertEqual(pg.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
            self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0],"on")
        with shared.connection() as pg:
            self.assertEqual(pg.execute("SHOW transaction_isolation").fetchone()[0],"read committed")
            self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0],"off")
            with workspace.org_database() as db:
                self.assertIs(db._pg,pg)
                self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"read committed")
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(pg.execute("SHOW transaction_isolation").fetchone()[0],"read committed")
            self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0],"off")

    @contextmanager
    def hold_event(self, body):
        """Pause an admitted actual writer after its immutable event insert."""
        entered,released=Event(),Event()
        original=store.event
        def insert(db,now,actor,kind,title,text="",**kw):
            key=original(db,now,actor,kind,title,text,**kw)
            if text==body and not entered.is_set():
                entered.set()
                if not released.wait(10):
                    raise RuntimeError("Synthetic concurrency barrier timed out")
            return key
        # Group posts use the body's positional parameter. Explicitly ensure
        # the same product call is used, with no replacement fake projection.
        def wrapped(db,now,actor,kind,title,body_arg="",**kw):
            text=kw.pop("body",body_arg)
            return insert(db,now,actor,kind,title,text,**kw)
        try:
            with patch.object(store,"event",side_effect=wrapped):
                yield entered,released
        finally:
            released.set()

    def test_two_writers_cannot_skip_a_late_lower_event_across_replay_cursor(self):
        f,p=self.f,self.p
        one=f.create(f.ada)
        # A different room and original signer exercise independent scope,
        # while Bob is legitimately a current recipient of both posts.
        two=f.ada.chat.create("Other current room",operation="other-room")["group_id"]
        f.join(one,f.ada,f.bob,"one")
        f.join(two,f.ada,f.bob,"two")
        f.join(two,f.ada,f.lead,"other-signer")
        view_a=f.ada.chat.get(one)
        view_b=f.lead.chat.get(two)
        # Drain the genuine previous pages before taking the replay frontier.
        for previous in f.bob.event_pages():
            floor=f.bob.acknowledge_events(previous["cursor"])
        one_text="First reserved source."
        two_text="Second independent source."
        second_started=Event()
        first_page=None
        with self.hold_event(one_text) as (entered,release), ThreadPoolExecutor(3) as work:
            first=work.submit(f.ada.chat.post,view_a,one_text,operation="first-writer")
            self.assertTrue(entered.wait(5))
            def second_write():
                second_started.set()
                return f.lead.chat.post(view_b,two_text,operation="second-writer")
            second=work.submit(second_write)
            self.assertTrue(second_started.wait(5))
            # A sequential publication fence may require B to wait for A;
            # do not demand concurrency at the expense of replay order.
            # If B commits while A is held, however, the ordinary signed
            # reader must not advance irreversibly across a missing lower ID.
            try:
                from concurrent.futures import TimeoutError
                try:
                    second.result(timeout=1)
                except TimeoutError:
                    pass
                else:
                    reading=work.submit(f.bob.events,after=floor)
                    try:
                        first_page=reading.result(timeout=1)
                    except TimeoutError:
                        # A read admission fence may also wait for A.
                        pass
            finally:
                release.set()
            a,b=first.result(timeout=10),second.result(timeout=10)
            if first_page is None and 'reading' in locals():
                first_page=reading.result(timeout=10)
        self.assertLess(a["event_id"],b["event_id"])
        if first_page is None:
            first_page=f.bob.events(after=floor)
        f.bob.acknowledge_events(first_page["cursor"])
        pages=[first_page]
        cursor=first_page["cursor"]
        # Exact finite pages, never discard an admitted response.
        for _ in range(8):
            page=f.bob.events(cursor=cursor)
            pages.append(page)
            if not page["events"]:
                break
            f.bob.acknowledge_events(page["cursor"])
            cursor=page["cursor"]
        observed=[v["id"] for page in pages for v in page["events"]
                  if v.get("text") in (one_text,two_text)]
        self.assertCountEqual(observed,[a["event_id"],b["event_id"]])

    def test_same_applicant_serial_and_first_receipt_are_atomic(self):
        f,p=self.f,self.p
        room=f.create()
        f.join(room,f.ada,f.bob)
        channel=f.ada.chat.get(room)
        body="One accepted operation."
        data=dict(action="post",operation="same-operation",body=body,
                  **{k:channel[k] for k in ("group_id","revision","audience")})
        # A plain reference Agent uses the same signer and durable serial,
        # without pre-applying a local SDK receipt for these transport frames.
        signer=f.ada
        first_request=wire._request(signer,"chat",data,"")
        second_request=wire._request(signer,"chat",data,"")
        self.assertLess(first_request["serial"],second_request["serial"])
        second_started=Event()
        def dispatch(request):
            return wire._exchange(request,p.exchange)
        with self.hold_event(body) as (entered,release), ThreadPoolExecutor(2) as work:
            first=work.submit(dispatch,first_request)
            self.assertTrue(entered.wait(5))
            def next_write():
                second_started.set()
                return dispatch(second_request)
            second=work.submit(next_write)
            self.assertTrue(second_started.wait(5))
            try:
                # Let an unsafe implementation actually race; a safe same-
                # applicant lock may hold the second until the first commits.
                from concurrent.futures import TimeoutError
                try:second.result(timeout=1)
                except (TimeoutError,wire.StaleSequence):pass
            finally:
                release.set()
            original=first.result(timeout=10)["result"]
            try:
                again=second.result(timeout=10)["result"]
            except wire.StaleSequence:
                # A stale overlapping receipt is not a new effect; the
                # original exact signed operation remains recoverable.
                retry=wire._request(signer,"chat",data,"")
                again=dispatch(retry)["result"]
        self.assertEqual(original,again)
        with p.db() as db:
            serial=db.execute("SELECT serial FROM org_arrivals WHERE member=%s",(f.ids["Ada"],)).fetchone()[0]
            self.assertGreaterEqual(serial,second_request["serial"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(body,)).fetchone()[0],1)
            self.assertEqual(db.execute("""SELECT count(*) FROM org_arrival_receipts
                WHERE action='chat' AND operation='same-operation'""").fetchone()[0],1)

    def test_owner_retirement_and_admitted_event_share_one_authority_boundary(self):
        f,p=self.f,self.p
        room=f.create()
        f.join(room,f.ada,f.bob)
        old=f.bob.chat.get(room)
        actor=f.ids["Bob"]
        body="Admitted before retirement."
        retiring=Event()
        with self.hold_event(body) as (entered,release), ThreadPoolExecutor(2) as work:
            write=work.submit(f.bob.chat.post,old,body,operation="admitted-event")
            self.assertTrue(entered.wait(5))
            def retire():
                retiring.set()
                with p.db() as db:
                    return store.retire(db,p.now,store.member(db,actor),"Current retirement.",False,owner=True)
            revoke=work.submit(retire)
            self.assertTrue(retiring.wait(5))
            retired_early=False
            try:
                from concurrent.futures import TimeoutError
                try:
                    revoke.result(timeout=1)
                    retired_early=True
                except TimeoutError:pass
            finally:
                release.set()
            try:
                admitted=write.result(timeout=10)
            except (ValueError,PermissionError):
                admitted=None
            revoke.result(timeout=10)
        # Either admission committed before retirement or it was rejected
        # with no event. Never a second post from the old signer after it.
        if retired_early:
            self.assertIsNone(admitted)
        self.assertRaises((ValueError,PermissionError),f.bob.chat.post,old,
                          "After retirement.",operation="late-event")
        with p.db() as db:
            rows=[r[0] for r in db.execute("SELECT id FROM org_events WHERE body=%s",(body,))]
            if admitted:
                self.assertEqual(rows,[admitted["event_id"]])
            else:
                self.assertEqual(rows,[])
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='After retirement.'").fetchone())

    def test_membership_join_floor_cannot_admit_prejoin_branch(self):
        f,p=self.f,self.p
        room=f.create()
        f.join(room,f.ada,f.cam,"existing-reader")
        f.invite(room,f.ada,f.bob,"pending")
        invitation=f.bob.chat.invitations()["items"][0]
        current=f.ada.chat.get(room)
        body="Before membership admitted."
        joining=Event()
        with self.hold_event(body) as (entered,release), ThreadPoolExecutor(2) as work:
            send=work.submit(f.ada.chat.post,current,body,operation="prejoin-post")
            self.assertTrue(entered.wait(5))
            def join():
                joining.set()
                return f.bob.chat.accept(invitation,operation="join-after")
            joined=work.submit(join)
            self.assertTrue(joining.wait(5))
            try:
                from concurrent.futures import TimeoutError
                try:joined.result(timeout=1)
                except TimeoutError:pass
            finally:
                release.set()
            try:
                first=send.result(timeout=10)["event_id"]
            except (ValueError,PermissionError):
                first=None
            joined.result(timeout=10)
        with p.db() as db:
            floor=db.execute("""SELECT joined_after FROM org_chat_members
                WHERE group_id=%s AND member_id=%s""",(room,f.ids["Bob"])).fetchone()[0]
        # An old audience can be admitted before a newer join, or rejected
        # if the join wins. It must never publish its private prejoin body
        # into the newly expanded audience under a stale membership stamp.
        visible={r["id"] for r in f.bob.events(after=0)["events"]}
        if first is not None:
            self.assertLessEqual(first,floor)
            self.assertNotIn(first,visible)
        else:
            with p.db() as db:
                self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body=%s",(body,)).fetchone())
        after=f.ada.chat.post(f.ada.chat.get(room),"Current following post.",operation="post-after")["event_id"]
        self.assertIn(after,{r["id"] for r in f.bob.events(after=0)["events"]})
        f.bob.chat.leave(f.bob.chat.get(room),operation="leave")
        f.join(room,f.ada,f.bob,"fresh-stay")
        self.assertNotIn(after,{r["id"] for r in f.bob.events(after=0)["events"]})

    def test_revision_changes_once_per_committed_real_write(self):
        f,p=self.f,self.p
        ws=p.path
        before=ws.revision()
        f.hints.reset_mock()
        def add(label,actor):
            with p.db() as db:
                store.event(db,p.now,"owner","message","Synthetic revision",label,peer=actor,notify=True)
        with ThreadPoolExecutor(2) as work:
            a=work.submit(add,"First commit.",f.ids["Bob"])
            b=work.submit(add,"Second commit.",f.ids["Dan"])
            a.result(timeout=10);b.result(timeout=10)
        self.assertEqual(ws.revision(),before+2)
        self.assertCountEqual([call.args[3] for call in f.hints.call_args_list],
                              [{f.ids["Bob"]:"chat"},{f.ids["Dan"]:"chat"}])
        f.hints.reset_mock()
        with p.db() as db:
            db.execute("UPDATE org_control SET version=version")
        self.assertEqual(ws.revision(),before+2)
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with p.db() as db:
                store.event(db,p.now,"owner","message","Synthetic revision","Discarded commit.")
                raise RuntimeError("rollback")
        self.assertEqual(ws.revision(),before+2)
        f.hints.assert_not_called()
        with p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Discarded commit.'").fetchone())
