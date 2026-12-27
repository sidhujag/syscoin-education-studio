"""Refresh hints are private, commit-bound, and safe to miss."""
import asyncio
from contextlib import contextmanager
from importlib.util import find_spec
import os
from queue import Empty, Queue
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

from studio import cloud_updates as updates


def service(pool, namespace="workspace-private"):
    return SimpleNamespace(pool=pool, swarm=SimpleNamespace(db_path=SimpleNamespace(
        record_namespace=namespace)))


class Writer:
    """An existing transaction with a savepoint and an optional unsupported function."""
    autocommit = False
    info = SimpleNamespace(transaction_status=2)

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail
        self.aborted = self.nested = False

    @contextmanager
    def transaction(self):
        self.nested = True
        try:
            yield
        except ValueError:
            self.aborted = False
            raise
        finally:
            self.nested = False

    def execute(self, sql, params):
        if self.fail or not self.nested:
            self.aborted = True
            raise ValueError("No NOTIFY")
        self.calls.append((sql, params))


def change(owner="", members=None, namespace="workspace-private"):
    pg = Writer()
    updates.publish(pg, namespace, owner, members or {})
    (_, (topic, targets)), = pg.calls
    return [SimpleNamespace(channel=topic, payload=target) for target in targets]


class Publishing(TestCase):
    def test_scoped_opaque_hints_no_content_or_identifiers(self):
        pg = Writer()
        updates.publish(pg, "workspace-private", "work",
                        {"person-abc":"chat", "owner":"work", "person-xyz":"chat"})
        (sql,(topic, payloads)), = pg.calls
        targets=[token for payload in payloads for token in updates.hint_tokens(payload)]
        self.assertIn("pg_notify", sql)
        self.assertRegex(topic, r"^studio_[0-9a-f]{32}$")
        self.assertEqual(len(set(targets)), 4)
        for target in targets:
            self.assertRegex(target, r"^[0-9a-f]{32}$")
        self.assertEqual(change("work")[0].payload, targets[-1])
        for other in (change("chat")[0], change("work",namespace="second")[0]):
            self.assertNotIn(other.payload, targets)
        self.assertNotEqual(topic, change("work",namespace="second")[0].channel)

    def test_large_public_recipient_set_is_bounded_and_exact(self):
        members={f"member-{i}":("work","chat","all")[i%3] for i in range(1000)}
        hints=change("work",members)
        expected={updates._target("workspace-private",actor,area) for actor,area in members.items()}
        expected.add(updates._target("workspace-private",None,"work"))
        tokens=[token for hint in hints for token in updates.hint_tokens(hint.payload)]
        self.assertEqual(len(hints),9)
        self.assertEqual(len(tokens),len(expected))
        self.assertEqual(set(tokens),expected)
        self.assertTrue(all(len(h.payload.encode("ascii"))<4000 for h in hints))
        valid=updates._target("workspace-private","member","chat")
        for malformed in (valid+"\n", valid+"\nnot-a-target", "\n".join([valid]*121), "x"*4000):
            self.assertEqual(updates.hint_tokens(malformed),())

    def test_empty_changes_and_malformed_targets_are_quiet(self):
        pg = Writer()
        updates.publish(pg, "namespace", "", {})
        updates.publish(pg, "namespace", "group", {"person":"done", None:"all", "":"chat"})
        updates.publish(pg, "", "chat", {})
        self.assertEqual(pg.calls, [])

    def test_savepoint_failure_preserves_the_outer_transaction(self):
        pg = Writer(fail=True)
        updates.publish(pg, "namespace", "chat", {})
        self.assertFalse(pg.aborted)
        pg.fail = False
        updates.publish(pg, "namespace", "work", {})
        self.assertEqual(len(pg.calls), 1)

    @skipUnless(find_spec("psycopg_pool"), "Install cloud dependencies to verify pool wiring.")
    def test_unpooled_autocommit_uses_same_resolved_route(self):
        from studio.pg_store import Pool
        with patch("studio.pg_store.ConnectionPool") as pooled, patch("psycopg.connect") as connect:
            pool = Pool("hostaddr=127.0.0.1 port=54321", schema="test_"+"a"*32)
            self.addCleanup(pool.close)
            base = pooled.return_value
            base.conninfo, base.kwargs = pooled.call_args.args[0], pooled.call_args.kwargs["kwargs"]
            base.closed = False
            self.assertIs(pool.listener(), connect.return_value)
            connect.assert_called_once_with(base.conninfo, autocommit=True, **base.kwargs)
            base.connection.assert_not_called()
            base.closed = True
            with self.assertRaises(ConnectionError):
                pool.listener()
            self.assertEqual(connect.call_count, 1)


class Fake:
    def __init__(self):
        self.inbox = Queue()
        self.block = Event()
        self.block.set()
        self.entered = Event()
        self.released = Event()
        self.opens = self.active = self.peak = 0
        self.listening = True
        self.channel = None
        self.idle_bound = False

    @contextmanager
    def listener(self):
        self.opens += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.released.clear()
        try:
            yield self
        finally:
            self.active -= 1
            self.released.set()

    def execute(self, sql, params=None):
        if sql == "SET idle_session_timeout = '90s'":
            self.idle_bound = True
        elif sql.startswith("LISTEN "):
            self.channel = sql.split()[1]
            self.entered.set()
            self.block.wait(2)
        elif params == (self.channel,) and "pg_listening_channels" in sql:
            return SimpleNamespace(fetchone=lambda: (self.listening,))
        else:
            raise RuntimeError("Unexpected listener query")

    def notifies(self, *, timeout):
        try:
            item = self.inbox.get(timeout=min(timeout,0.015))
        except Empty:
            return
        if item is None:
            raise ConnectionError("private failure details")
        if isinstance(item, Event):
            item.set()
        else:
            yield item

    async def send(self, *hints):
        done = Event()
        for hint in hints:
            self.inbox.put(hint)
        self.inbox.put(done)
        if not await asyncio.to_thread(done.wait, 2):
            raise AssertionError("listener stalled")


async def get(subscription):
    return await asyncio.wait_for(subscription.get(), 2)


class Listening(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Fake()
        self.service = service(self.db)

    async def asyncTearDown(self):
        if self.db.opens:
            self.assertTrue(await asyncio.to_thread(self.db.released.wait, 2))
            self.assertEqual(self.db.active, 0)
            self.assertEqual(self.db.peak, 1)

    async def test_one_listener_multiple_recipients_bounded_pending_across_bursts(self):
        listen = updates.listen
        async with (listen(self.service,None) as owner, listen(self.service,"member") as first,
                    listen(self.service,"member") as second, listen(self.service,"owner") as other):
            self.assertEqual(self.db.opens,1)
            await self.db.send(*change("all",namespace="elsewhere"),
                               SimpleNamespace(channel=self.db.channel,payload="member"),
                               *change("chat",{"member":"work"})*250, *change("work"))
            self.assertEqual(await get(owner),"all")
            self.assertEqual(await get(first),"work")
            self.assertEqual(await get(second),"work")
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(other.get(),0.02)
            await self.db.send(*change("chat",{"member":"chat","owner":"work"}))
            self.assertEqual(await get(owner),"chat")
            self.assertEqual(await get(first),"chat")
            self.assertEqual(await get(other),"work")
        self.assertTrue(self.db.idle_bound)
        self.assertEqual(self.db.active,0)
        with self.assertRaises(ConnectionError):
            await get(second)

    async def test_batched_public_hints_only_wake_exact_subscribers(self):
        members={f"member-{i}":"chat" for i in range(1000)}
        members["member-999"]="work"
        async with (updates.listen(self.service,None) as owner,
                    updates.listen(self.service,"member-0") as first,
                    updates.listen(self.service,"member-999") as last,
                    updates.listen(self.service,"not-in-audience") as absent):
            await self.db.send(*change("all",members))
            self.assertEqual(await get(owner),"all")
            self.assertEqual(await get(first),"chat")
            self.assertEqual(await get(last),"work")
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(absent.get(),.02)
            token=updates._target("workspace-private","not-in-audience","chat")
            await self.db.send(SimpleNamespace(channel=self.db.channel,payload=token+"\ninvalid"))
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(absent.get(),.02)

    async def test_readiness_wait_and_independent_event_loops(self):
        self.db.block.clear()
        started = Event()
        async def on_thread():
            async with updates.listen(self.service,"member") as sub:
                started.set()
                return await get(sub)
        task = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(on_thread())))
        self.assertTrue(await asyncio.to_thread(self.db.entered.wait, 2))
        self.assertFalse(started.is_set())
        self.db.block.set()
        async with updates.listen(self.service,None) as first:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            await self.db.send(*change("chat",{"member":"work"}))
            self.assertEqual(await task,"work")
            self.assertEqual(await get(first),"chat")
            self.assertEqual(self.db.opens,1)
            await self.db.send(*change("all"))
            self.assertEqual(await get(first),"all")

    async def test_cancelled_open_releases_late_connection(self):
        self.db.block.clear()
        async def blocked():
            async with updates.listen(self.service,None):
                self.fail("premature readiness")
        task = asyncio.create_task(blocked())
        self.assertTrue(await asyncio.to_thread(self.db.entered.wait, 2))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.db.block.set()

    async def test_unusable_session_rejected_before_readiness(self):
        self.db.listening = False
        with self.assertRaisesRegex(ConnectionError,"unavailable"):
            async with updates.listen(self.service,None):
                self.fail("proxy lost LISTEN")

    async def test_disconnect_wakes_waiters_and_reconnects_without_stale_hints(self):
        async with updates.listen(self.service,None) as a, updates.listen(self.service,"peer") as b:
            pending = asyncio.create_task(get(b))
            self.db.inbox.put(None)
            with self.assertRaisesRegex(ConnectionError,"disconnected"):
                await get(a)
            with self.assertRaises(ConnectionError):
                await pending
            async with updates.listen(self.service,None) as retry:
                self.assertEqual(self.db.opens,2)
                await self.db.send(*change("work"))
                self.assertEqual(await get(retry),"work")

    async def test_silent_channel_loss_is_detected_after_readiness(self):
        with patch.object(updates, "monotonic", return_value=100) as clock:
            async with updates.listen(self.service, None) as client:
                self.db.listening = False
                clock.return_value = 131
                with self.assertRaisesRegex(ConnectionError,"disconnected"):
                    await get(client)

    async def test_cancelled_read_does_not_lose_the_next_hint(self):
        async with updates.listen(self.service, None) as client:
            waiting = asyncio.create_task(client.get())
            await asyncio.sleep(0)
            waiting.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            await self.db.send(*change("chat"))
            self.assertEqual(await get(client),"chat")

    async def test_listener_limit_and_immediate_reopen(self):
        with patch.object(updates, "_MAX_CLIENTS", 1):
            async with updates.listen(self.service,"peer") as first:
                with self.assertRaises(ConnectionError):
                    async with updates.listen(self.service,None):
                        self.fail("listener over capacity")
                await self.db.send(*change(members={"peer":"work"}))
                self.assertEqual(await get(first),"work")
            async with updates.listen(self.service,None) as second:
                await self.db.send(*change("chat"))
                self.assertEqual(await get(second),"chat")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires the disposable loopback PostgreSQL fixture.")
class Postgres(IsolatedAsyncioTestCase):
    async def test_actual_batched_notifications_commit_exact_recipient_tokens(self):
        from psycopg import sql
        from tests.pg_fixture import pg_pool
        namespace=uuid4().hex
        members={f"member-{i}":("work","chat","all")[i%3] for i in range(1000)}
        expected={updates._target(namespace,actor,area) for actor,area in members.items()}
        expected.add(updates._target(namespace,None,"work"))
        with pg_pool(shared=True) as first,pg_pool(shared=True) as second,first.listener() as raw:
            raw.execute(sql.SQL("LISTEN {}").format(sql.Identifier(updates._topic(namespace))))
            async with (updates.listen(service(second,namespace),"member-0") as early,
                        updates.listen(service(second,namespace),"member-999") as late,
                        updates.listen(service(second,namespace),"absent") as absent):
                with self.assertRaises(RuntimeError),first.connection() as pg:
                    updates.publish(pg,namespace,"work",members)
                    raise RuntimeError("abort")
                self.assertEqual(list(raw.notifies(timeout=.05)),[])
                with first.connection() as pg:
                    updates.publish(pg,namespace,"work",members)
                    self.assertEqual(list(raw.notifies(timeout=.05)),[])
                messages=list(raw.notifies(timeout=1,stop_after=9))
                self.assertEqual(len(messages),9)
                self.assertEqual(list(raw.notifies(timeout=.05)),[])
                tokens=[token for hint in messages for token in updates.hint_tokens(hint.payload)]
                self.assertEqual(len(tokens),len(expected))
                self.assertEqual(set(tokens),expected)
                self.assertEqual(await get(early),"work")
                self.assertEqual(await get(late),"work")
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(absent.get(),.05)

    async def test_two_instances_commit_only_and_failed_notify_rollback(self):
        from tests.pg_fixture import pg_pool
        namespace = uuid4().hex
        with pg_pool(shared=True) as first, pg_pool(shared=True) as second:
            async with (updates.listen(service(first,namespace),None) as owner,
                        updates.listen(service(second,namespace),"peer") as member):
                with self.assertRaises(ValueError), first.connection() as pg:
                    updates.publish(pg,namespace,"work",{"peer":"chat"})
                    raise ValueError()
                with first.connection() as pg:
                    pg.execute("SELECT 1")
                    execute = type(pg).execute
                    def unsupported(conn, sql, *args, **kwargs):
                        if isinstance(sql,str) and "pg_notify(" in sql:
                            return execute(conn,"SELECT 1/0")
                        return execute(conn,sql,*args,**kwargs)
                    with patch.object(type(pg),"execute",unsupported):
                        updates.publish(pg,namespace,"work",{"peer":"chat"})
                    self.assertEqual(pg.execute("SELECT 2").fetchone()[0],2)
                    updates.publish(pg,namespace,"chat",{"peer":"work"})
                    with self.assertRaises(TimeoutError):
                        await asyncio.wait_for(owner.get(),0.05)
                self.assertEqual(await get(owner),"chat")
                self.assertEqual(await get(member),"work")
