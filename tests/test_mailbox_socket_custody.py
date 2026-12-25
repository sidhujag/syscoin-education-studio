"""Reconnect only from a fresh actor-local mailbox grant, not a cached bearer."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from threading import Event, Thread
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_mailbox, agent_stream
from tests import test_agent_mailbox as fixtures
from tests.test_agent_hiring import PARENT


class SocketCustody(TestCase):
    def exercise(self, change, postgres=False):
        f = fixtures.PostgresSent() if postgres else fixtures.Mailbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.configure()
        original = agent_mailbox.socket_settings(f.agent)
        opened, next_open, cut, first_closed = Event(), Event(), Event(), Event()
        attempts, wakes = [], []

        class Socket:
            def __init__(self, n):
                self.n, self.received = n, 0

            async def send(self, packet):
                self_packet = json.loads(packet)
                self_test.assertEqual(self_packet, dict(type="subscribe", inbox_ids=[fixtures.INBOX],
                                                        event_types=["message.received"]))

            async def recv(self):
                self.received += 1
                if self.received == 1:
                    return json.dumps(dict(type="subscribed", inbox_ids=[fixtures.INBOX],
                                           event_types=["message.received"]))
                if self.n == 1:
                    while not cut.is_set():
                        await asyncio.sleep(.01)
                    raise OSError("Synthetic disconnect.")
                await asyncio.Future()

        self_test = self

        @asynccontextmanager
        async def connect(key):
            attempts.append(key == original.key)
            n = len(attempts)
            try:
                yield Socket(n)
            finally:
                if n == 1:
                    first_closed.set()

        def wake(slot, area):
            wakes.append((slot, area))
            if len(wakes) == 1:
                opened.set()
            else:
                next_open.set()

        with (patch.object(agent_stream, "_connect_mailbox", side_effect=connect),
              patch.object(agent_stream.random, "uniform", return_value=.01),
              agent_stream.Connections(wake) as conn):
            conn.mailboxes(f.f.f.fleet, [PARENT])
            self.assertTrue(opened.wait(3))
            if change in ("stop", "reissue", "active_reissue"):
                f.agent.mailbox.stop()
                with self.assertRaises(ValueError):
                    agent_mailbox.socket_settings(f.agent)
            if change in ("reissue", "active_reissue"):
                f.configure()
                replacement = agent_mailbox.socket_settings(f.agent)
                self.assertEqual(replacement.key, original.key)
                self.assertNotEqual(replacement.permission, original.permission)
            if change == "active_reissue":
                # Replacing an active listener must not let its eventual
                # cancelled cleanup delete the newly approved listener.
                conn.mailboxes(f.f.f.fleet, [PARENT])
                self.assertTrue(first_closed.wait(3))
            else:
                cut.set()
                self.assertTrue(first_closed.wait(3))
                self.assertFalse(next_open.wait(.3), "A fresh provider handshake needs a fresh local grant.")
                self.assertEqual(attempts, [True])
                conn.mailboxes(f.f.f.fleet, [PARENT])
            if change == "stop":
                self.assertFalse(next_open.wait(.3))
                self.assertEqual(attempts, [True])
            else:
                self.assertTrue(next_open.wait(3))
                self.assertEqual(attempts, [True,True])
                # The second credential came from the new validated sweep,
                # and can provide ordinary hint-only wake acceleration.
                self.assertEqual(wakes, [(PARENT,"personal-mail"),(PARENT,"personal-mail")])
                self.assertEqual(conn._mailboxes[PARENT][0], agent_mailbox.socket_settings(f.agent))
        self.assertTrue(all(area=="personal-mail" for _,area in wakes))
        self.assertFalse(f.sent)

    def test_stopped_mailbox_does_not_reconnect(self): self.exercise("stop")
    def test_reissued_same_key_requires_new_snapshot(self): self.exercise("reissue")
    def test_current_mailbox_reconnects_on_fresh_sync(self): self.exercise(None)
    def test_old_active_socket_cannot_retire_replacement(self): self.exercise("active_reissue")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_stopped_mailbox_does_not_reconnect_postgres(self): self.exercise("stop",True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_reissued_same_key_requires_new_snapshot_postgres(self): self.exercise("reissue",True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_current_mailbox_reconnects_on_fresh_sync_postgres(self): self.exercise(None,True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_old_active_socket_cannot_retire_replacement_postgres(self): self.exercise("active_reissue",True)

    def queued(self, change, postgres=False):
        f = fixtures.PostgresSent() if postgres else fixtures.Mailbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.configure()
        original = agent_mailbox.socket_settings(f.agent)
        started, release, done, connected, finished = (Event() for _ in range(5))
        attempts = []
        listen = agent_stream.Connections._listen_mailbox

        async def delayed(conn, slot, settings, *args):
            try:
                started.set()
                while not release.is_set():
                    await asyncio.sleep(.01)
                await listen(conn,slot,settings,*args)
            finally:
                finished.set()

        @asynccontextmanager
        async def connect(key):
            attempts.append(key == original.key)
            connected.set()
            raise OSError("Synthetic provider.")
            yield

        with (patch.object(agent_stream.Connections,"_listen_mailbox",delayed),
              patch.object(agent_stream,"_connect_mailbox",side_effect=connect),
              patch.object(agent_stream,"_MAIL_ADMISSION_TIMEOUT",.2 if change=="timeout" else 10,create=True),
              agent_stream.Connections(lambda *_:None) as conn):
            def sync():
                try:
                    conn.mailboxes(f.f.f.fleet,[PARENT])
                finally:
                    done.set()
            worker=Thread(target=sync)
            worker.start()
            try:
                self.assertTrue(started.wait(3))
                if change in ("stop","reissue"):
                    f.agent.mailbox.stop()
                    with self.assertRaises(ValueError):
                        agent_mailbox.socket_settings(f.agent)
                if change=="reissue":
                    f.configure()
                    fresh=agent_mailbox.socket_settings(f.agent)
                    self.assertEqual(fresh.key,original.key)
                    self.assertNotEqual(fresh.permission,original.permission)
                if change=="cancel":
                    conn.mailboxes(f.f.f.fleet,[])
                if change=="timeout":
                    self.assertTrue(done.wait(3))
                    self.assertTrue(finished.wait(3))
                release.set()
                self.assertTrue(done.wait(5))
                self.assertTrue(finished.wait(5))
                if change is None:
                    self.assertTrue(connected.is_set())
                    self.assertEqual(attempts,[True])
                else:
                    self.assertFalse(connected.is_set())
                    self.assertEqual(attempts,[])
                if change in ("reissue","timeout"):
                    conn.mailboxes(f.f.f.fleet,[PARENT])
                    self.assertTrue(connected.wait(3))
                    self.assertEqual(attempts,[True])
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertFalse(f.sent)

    def test_first_queued_stop(self): self.queued("stop")
    def test_first_queued_same_key_reissue(self): self.queued("reissue")
    def test_first_queued_cancel(self): self.queued("cancel")
    def test_first_queued_current(self): self.queued(None)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_first_queued_stop_postgres(self): self.queued("stop",True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_first_queued_same_key_reissue_postgres(self): self.queued("reissue",True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_first_queued_cancel_postgres(self): self.queued("cancel",True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_first_queued_current_postgres(self): self.queued(None,True)

    def test_first_queued_timeout(self): self.queued("timeout")

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_first_queued_timeout_postgres(self): self.queued("timeout",True)

    def no_async_gap(self,postgres=False,reissue=False):
        f = fixtures.PostgresSent() if postgres else fixtures.Mailbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.configure()
        connected=Event()
        initial=agent_mailbox.socket_settings(f.agent)
        original=asyncio.to_thread
        delayed=[]

        async def after_read(fn,*args,**kwargs):
            value=await original(fn,*args,**kwargs)
            delayed.append(True)
            # The authority read finished but its coroutine has not resumed.
            f.agent.mailbox.stop()
            with self.assertRaises(ValueError):
                agent_mailbox.socket_settings(f.agent)
            if reissue:
                f.configure()
                current=agent_mailbox.socket_settings(f.agent)
                self.assertEqual(current.key,initial.key)
                self.assertNotEqual(current.permission,initial.permission)
            return value

        @asynccontextmanager
        async def connect(key):
            connected.set()
            raise OSError("Synthetic provider.")
            yield

        with (patch.object(asyncio,"to_thread",after_read),
              patch.object(agent_stream,"_connect_mailbox",side_effect=connect),
              agent_stream.Connections(lambda *_:None) as conn):
            conn.mailboxes(f.f.f.fleet,[PARENT])
            self.assertTrue(connected.wait(3))
            self.assertEqual(delayed,[],"No awaited result between read and admission.")
            f.agent.mailbox.stop()  # The prior transport was already admitted.
            with self.assertRaises(ValueError):
                agent_mailbox.socket_settings(f.agent)
            conn.mailboxes(f.f.f.fleet,[])

    def test_no_async_result_delivery_gap(self): self.no_async_gap()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_no_async_result_delivery_gap_postgres(self): self.no_async_gap(True)

    def test_no_async_result_delivery_gap_reissue(self): self.no_async_gap(reissue=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_no_async_result_delivery_gap_reissue_postgres(self): self.no_async_gap(True,True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
    def test_locked_slot_rejects_admission_without_blocking_signed_io_or_shutdown(self):
        f=fixtures.PostgresSent()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.configure()
        started,release,done,finished,peer= (Event() for _ in range(5))
        listen=agent_stream.Connections._listen_mailbox

        async def delayed(conn,slot,settings,*args):
            try:
                started.set()
                while not release.is_set():
                    await asyncio.sleep(.01)
                await listen(conn,slot,settings,*args)
            finally:
                finished.set()

        with (patch.object(agent_stream.Connections,"_listen_mailbox",delayed),
              patch.object(agent_stream,"_connect_mailbox") as connect,
              patch.object(agent_stream,"_MAIL_ADMISSION_TIMEOUT",.5)):
            conn=agent_stream.Connections(lambda *_:None)
            conn.__enter__()
            closing=None
            closed=Event()

            def close():
                try:
                    conn.__exit__(None,None,None)
                finally:
                    closed.set()

            def sync():
                try:
                    conn.mailboxes(f.f.f.fleet,[PARENT])
                finally:
                    done.set()
            worker=Thread(target=sync)
            worker.start()
            try:
                self.assertTrue(started.wait(3))
                # Keep the genuine sealed slot writer lock alive while
                # admission and independent signed I/O must finish.
                with f.agent.store(write=True):
                    release.set()
                    conn._loop.call_soon_threadsafe(peer.set)
                    self.assertTrue(peer.wait(.5))
                    self.assertTrue(done.wait(2))
                    self.assertTrue(finished.wait(2))
                    connect.assert_not_called()
                    closing=Thread(target=close)
                    closing.start()
                    self.assertTrue(closed.wait(2),"Shutdown must not wait for the slot writer.")
                    self.assertFalse(conn._thread.is_alive())
                    self.assertFalse(conn._mail_thread.is_alive())
            finally:
                release.set()
                worker.join(3)
                if closing is None:
                    close()
                else:
                    closing.join(5)
        self.assertFalse(worker.is_alive())

    def test_mailbox_local_read_cannot_delay_signed_loop(self):
        f=fixtures.Mailbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.configure()
        entered,release,peer,done= (Event() for _ in range(4))
        read=agent_mailbox.socket_snapshot
        calls=[]

        def slow(handle):
            calls.append(True)
            if len(calls)==2:
                entered.set()
                release.wait(3)
            return read(handle)

        with (patch.object(agent_mailbox,"socket_snapshot",slow),
              patch.object(agent_stream,"_MAIL_ADMISSION_TIMEOUT",.2),
              patch.object(agent_stream,"_connect_mailbox") as connect,
              agent_stream.Connections(lambda *_:None) as conn):
            def sync():
                try:
                    conn.mailboxes(f.f.f.fleet,[PARENT])
                finally:
                    done.set()
            worker=Thread(target=sync)
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                conn._loop.call_soon_threadsafe(peer.set)
                self.assertTrue(peer.wait(.1))
                self.assertTrue(done.wait(2))
                connect.assert_not_called()
            finally:
                release.set()
                worker.join(3)
        connect.assert_not_called()
        self.assertFalse(conn._mail_thread.is_alive())
