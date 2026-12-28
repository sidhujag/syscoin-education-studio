"""Offline encoders and a disposable PostgreSQL database. No hosted model calls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from struct import pack
from threading import Event, Thread
from time import monotonic, sleep
from unittest import TestCase, skipUnless

from studio import app_semantics, org_semantic, pg_encoder as transport
from studio.org_multilingual import MODEL


def answer(text):
    x = sum(text.encode()) % 384
    return MODEL, bytes(x*4) + pack("<f", 1) + bytes((383-x)*4)


class Fake:
    tag = MODEL

    def __init__(self):
        self.calls = []
        self.started, self.resume = Event(), Event()
        self.resume.set()

    def encode(self, texts, *, query=False):
        self.calls.append((texts, query))
        self.started.set()
        self.resume.wait(3)
        return [answer(t) for t in texts]


class Limits(TestCase):
    def test_missing_deployment_and_untrusted_type(self):
        with self.assertRaises(ValueError):
            transport.Client(None, "one", "")
        class Proxy(transport.Client):
            pass
        self.assertFalse(app_semantics._local(org_semantic.Index(Proxy(None, "one", "build"))))
        self.assertFalse(app_semantics._local(org_semantic.Index(Fake())))

    def test_blocked_setup_and_close(self):
        pending, resume = Event(), Event()
        class Pool:
            @contextmanager
            def listener(self):
                pending.set()
                resume.wait(2)
                raise ConnectionError()
                yield
        client = transport.Client(Pool(), "one", "build")
        self.addCleanup(resume.set)
        with self.assertRaises(ValueError):
            client.encode(["two", "queries"], query=True)
        with self.assertRaises(ValueError):
            client.encode(["語"*2000])
        with self.assertRaises(ValueError):
            client.encode(["many"]*65)
        start = monotonic()
        with self.assertRaises(RuntimeError):
            client.encode(["test"], query=True)
        self.assertTrue(pending.is_set())
        self.assertLess(monotonic()-start, 1)
        with ThreadPoolExecutor(max_workers=10) as group:
            jobs = [group.submit(client.encode, ["second"]) for _ in range(10)]
            sleep(.04)
            self.assertLessEqual(len(client._queue), 4)
            client.close()
            self.assertTrue(all(isinstance(j.exception(.2), RuntimeError) for j in jobs))
        with self.assertRaises(RuntimeError):
            client.encode(["after close"])


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Use the local PostgreSQL test fixture.")
class Transport(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool(shared=True))
        self.client = self.make()

    def make(self, space="one", deployment="build", *, pool=None):
        client = transport.Client(pool or self.pool, space, deployment)
        self.addCleanup(client.close)
        return client

    def current(self, client=None):
        with self.pool.connection() as pg:
            if pg.execute("SELECT to_regclass('studio_encoder')").fetchone()[0]:
                return pg.execute("SELECT channel, pid FROM studio_encoder WHERE scope=%s",
                                  ((client or self.client).scope,)).fetchone()

    def wait(self, old, client=None):
        until = monotonic() + 4
        while monotonic() < until:
            if (now := self.current(client)) and now != old:
                return now
            sleep(.02)
        self.fail("Worker did not register the scoped listener.")

    def start(self, model=None, space="one", deployment="build", *, client=None, pool=None):
        model = model or Fake()
        stop = Event()
        thread = Thread(target=transport.serve, args=(pool or self.pool, space, deployment, model, stop), daemon=True)
        old = self.current(client)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(stop.set)
        self.addCleanup(model.resume.set)
        self.wait(old, client)
        return model, stop, thread

    def test_batch_order_and_nested_transaction(self):
        model, _, _ = self.start()
        self.assertTrue(self.client.remote)
        index = org_semantic.Index(self.client, public=True)
        self.assertTrue(app_semantics._local(index))
        with self.pool.connection() as pg:
            pid = pg.info.backend_pid
            pg.execute("CREATE TEMP TABLE private_work (n int)")
            pg.execute("INSERT INTO private_work VALUES (1)")
            self.assertEqual(index.query("¿Prêt?"), answer("¿Prêt?"))
            self.assertEqual(pg.info.backend_pid, pid)
            self.assertEqual(pg.execute("SELECT n FROM private_work").fetchone(), (1,))
        self.assertEqual(self.client.encode([]), [])
        for n in (1, 8, 16, 64):
            texts = ["語"*1365] + ["Equipment "+str(i//2) for i in range(n-1)]
            self.assertEqual(self.client.encode(texts), [answer(t) for t in texts])
            self.assertEqual(model.calls[-1], (texts, False))
        self.assertEqual(model.calls[0], (["¿Prêt?"], True))
        self.assertEqual(len(model.calls), 5)

    def test_no_worker_and_scope(self):
        from tests.pg_fixture import pg_pool
        with self.assertRaises(RuntimeError):
            self.client.encode(["missing"], query=True)
        first, _, _ = self.start()
        new = self.make(deployment="v2")
        second, _, _ = self.start(deployment="v2", client=new)
        other = self.enterContext(pg_pool(shared=True))
        for client in (self.make("two"), self.make(pool=other), self.make(deployment="v3")):
            with self.assertRaises(RuntimeError):
                client.encode(["unavailable"], query=True)
        for client, text in ((self.client, "right"), (new, "new")):
            self.assertEqual(client.encode([text]), [answer(text)])
        self.assertEqual((first.calls,second.calls), ([(["right"],False)],[(["new"],False)]))

    def test_replacement_during_encoding(self):
        old, _, _ = self.start()
        old.resume.clear()
        with ThreadPoolExecutor(max_workers=1) as group:
            pending = group.submit(self.client.encode, ["stale"])
            self.assertTrue(old.started.wait(1))
            new, _, _ = self.start()
            old.resume.set()
            self.assertIsInstance(pending.exception(2), RuntimeError)
        self.assertEqual(self.client.encode(["current"]), [answer("current")])
        self.assertEqual(new.calls, [(["current"], False)])

    def test_transient_and_unreadable_notifications(self):
        model, stop, thread = self.start()
        channel, _ = self.current()
        with self.pool.listener() as pg:
            pg.execute("LISTEN " + channel)
            pg.execute("SELECT pg_notify(%s,'invalid')", (channel,))
            text = "needle-Lime-product"
            self.assertEqual(self.client.encode([text]), [answer(text)])
            packets = list(pg.notifies(timeout=.3, stop_after=2))
            self.assertEqual(len(packets), 2)
            self.assertNotIn(text, packets[1].payload)
            pg.execute("SELECT pg_notify(%s, %s)", (channel, packets[1].payload))
            self.assertEqual(self.client.encode(["next"]), [answer("next")])
            self.assertEqual(model.calls, [([text], False), (["next"], False)])
            self.assertEqual(pg.execute("SELECT relpersistence FROM pg_class WHERE oid='studio_encoder'::regclass").fetchone(), ("u",))
            self.assertEqual([d.name for d in pg.execute("SELECT * FROM studio_encoder LIMIT 0").description],
                             ["scope", "channel", "pid", "secret"])
        stop.set()
        thread.join(1)
        self.assertIsNone(self.current())
        with self.assertRaises(RuntimeError):
            self.client.encode(["stopped"])

    def test_late_or_malformed_results(self):
        model, _, _ = self.start()
        original = model.encode
        for bad in (None, [], [("wrong",answer("x")[1])], [(MODEL,b"")], [(MODEL,bytes(1536))],
                    [(MODEL,pack("<f", float("nan"))+bytes(1532))]):
            model.encode = lambda texts, query=False: bad
            with self.assertRaises(RuntimeError):
                self.client.encode(["bad"], query=True)
        model.encode = original
        model.resume.clear()
        with self.assertRaises(RuntimeError):
            self.client.encode(["late"], query=True)
        model.resume.set()
        self.assertEqual(self.client.encode(["correct"], query=True), [answer("correct")])

    def test_client_and_worker_reconnect(self):
        # Drop each dedicated session inside its own thread without touching
        # the pool or interrupting any other process.
        real = self.pool
        class Interrupt:
            def __init__(self):
                self.drop = Event()
                self.sessions = 0
            @contextmanager
            def listener(self):
                with real.listener() as pg:
                    self.sessions += 1
                    execute, notifications = pg.execute, pg.notifies
                    def interrupt(fn):
                        def attempt(*args, **kwargs):
                            if self.drop.is_set():
                                self.drop.clear()
                                pg.close()
                                raise ConnectionError()
                            return fn(*args, **kwargs)
                        return attempt
                    pg.execute, pg.notifies = interrupt(execute), interrupt(notifications)
                    yield pg
        front, server = Interrupt(), Interrupt()
        self.start(pool=server)
        old = self.current()
        client = self.make(pool=front)
        self.assertEqual(client.encode(["one"]), [answer("one")])
        front.drop.set()
        with self.assertRaises(RuntimeError):
            client.encode(["interrupted"])
        self.assertEqual(client.encode(["two"]), [answer("two")])
        self.assertEqual(front.sessions, 2)
        server.drop.set()
        self.wait(old)
        self.assertEqual(client.encode(["three"]), [answer("three")])
        self.assertEqual(server.sessions, 2)
        self.assertEqual(front.sessions, 2)

    def test_parallel_clients_keep_batches_separate(self):
        self.start()
        clients = [self.make() for _ in range(4)]
        batches = [[str(i)+"-"+str(j) for j in range(16)] for i in range(8)]
        with ThreadPoolExecutor(max_workers=8) as group:
            work = [group.submit(clients[i%4].encode, batch) for i,batch in enumerate(batches)]
            for batch, job in zip(batches, work):
                self.assertEqual(job.result(2), [answer(t) for t in batch])
