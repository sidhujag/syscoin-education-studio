"""One listener, precisely addressed subscriptions, including disappearing loops."""
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import cloud_updates as updates
from tests.test_cloud_updates import Fake, change, get, service


class Fanout(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Fake()
        self.service = service(self.db)
        self.namespace = self.service.swarm.db_path.record_namespace
        self.key = id(self.db),updates._topic(self.namespace)

    async def asyncTearDown(self):
        self.assertTrue(await asyncio.to_thread(self.db.released.wait,2))
        self.assertEqual((self.db.active,self.db.peak),(0,1))
        with updates._lock:
            self.assertNotIn(self.key,updates._hubs)

    def check_routes(self, *clients):
        with updates._lock:
            hub = updates._hubs[self.key]
            self.assertEqual(hub.clients,set(clients))
            expected = {}
            for client in clients:
                for token in client.areas:
                    expected.setdefault(token,set()).add(client)
            self.assertEqual(hub.targets,expected)
            return hub

    async def test_thousand_recipients_do_not_scan_each_other_for_each_hint(self):
        delivered = Counter()
        original = updates._Updates.offer
        def offer(client, payload):
            delivered[client] += 1
            original(client,payload)

        async with AsyncExitStack() as stack:
            owner = await stack.enter_async_context(updates.listen(self.service,None))
            slots = {f"worker-{i}":"chat" if i%2 else "work" for i in range(1000)}
            clients = [await stack.enter_async_context(updates.listen(self.service,who)) for who in slots]
            self.assertEqual(self.db.opens,1)
            # Freeze periodic maintenance to distinguish the sparse dispatch
            # from scanning unrelated clients' event loops on every batch.
            with (patch.object(updates._Updates,"offer",offer),
                  patch.object(updates,"monotonic",lambda:0),
                  patch.object(owner,"loop",wraps=owner.loop) as idle):
                await self.db.send(*change(members=slots))
                idle.is_closed.assert_not_called()
            self.assertEqual(delivered,Counter(clients))
            self.assertIsNone(owner.pending)
            self.assertEqual([c.pending for c in clients],list(slots.values()))
            self.assertEqual(await get(clients[401]),"chat")
            self.assertEqual(await get(clients[800]),"work")
            self.check_routes(owner,*clients)

    async def test_owner_participant_worker_and_ring_are_isolated_without_aliases(self):
        listen = updates.listen
        person = "human-" + "2"*32
        ring = "ring:" + "3"*32
        async with (listen(self.service,None) as owner, listen(self.service,"owner") as alias,
                    listen(self.service,"coordinator") as worker, listen(self.service,person) as human,
                    listen(self.service,ring) as call):
            hub = self.check_routes(owner,alias,worker,human,call)
            target = change(members={person:"chat"})[0]
            await self.db.send(SimpleNamespace(channel=target.channel,payload=person),
                               SimpleNamespace(channel="wrong",payload=target.payload),
                               *change(members={person:"chat"},namespace="other-workspace"))
            self.assertTrue(all(c.pending is None for c in (owner,alias,worker,human,call)))
            await self.db.send(target,*change("work",{"coordinator":"chat"}))
            self.assertEqual([await get(s) for s in (owner,human,worker)],["work","chat","chat"])
            self.assertIsNone(alias.pending)
            self.assertIsNone(call.pending)
            await self.db.send(*change(members={ring:"all","owner":"work"}))
            self.assertEqual((await get(call),await get(alias)),("all","work"))
            self.assertTrue(all(c.pending is None for c in (owner,human,worker)))
            for token in hub.targets:
                self.assertRegex(token,r"^[0-9a-f]{32}$")

    async def test_same_recipient_across_loops_closing_one_keeps_other_tabs(self):
        ready = Event()
        async def other():
            async with updates.listen(self.service,"peer") as sub:
                ready.set()
                return await get(sub)
        async with updates.listen(self.service,"peer") as first:
            task = asyncio.create_task(asyncio.to_thread(lambda:asyncio.run(other())))
            self.assertTrue(await asyncio.to_thread(ready.wait,2))
            await self.db.send(*change(members={"peer":"chat"}))
            self.assertEqual(await task,"chat")
            self.check_routes(first)
            await self.db.send(*change(members={"peer":"work"})*15)
            self.assertEqual(await get(first),"all")
            async with updates.listen(self.service,"peer") as fresh:
                self.assertIsNone(fresh.pending)
                self.check_routes(first,fresh)
                await self.db.send(*change(members={"peer":"work"}))
                self.assertEqual([await get(c) for c in (first,fresh)],["work","work"])
            self.check_routes(first)
            self.assertEqual(self.db.opens,1)

    async def test_cancelled_during_readiness_does_not_unsubscribe_a_waiting_peer(self):
        self.db.block.clear()
        queued = asyncio.Event()
        async def join():
            queued.set()
            async with updates.listen(self.service,"peer") as sub:
                return await get(sub)
        first = asyncio.create_task(join())
        self.assertTrue(await asyncio.to_thread(self.db.entered.wait,2))
        queued.clear()
        second = asyncio.create_task(join())
        await queued.wait()
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        with updates._lock:
            hub = updates._hubs[self.key]
            survivor, = hub.clients
            self.assertFalse(hub.ready)
        self.check_routes(survivor)
        self.db.block.set()
        await self.db.send(*change(members={"peer":"chat"}))
        self.assertEqual(await second,"chat")
        self.assertEqual(self.db.opens,1)

    async def test_repeated_connection_churn_leaves_no_empty_or_unknown_targets(self):
        async with updates.listen(self.service,None) as keeper:
            for i in range(24):
                who = f"member-{i}"
                async with updates.listen(self.service,who) as peer:
                    self.assertIsNone(peer.pending)
                    await self.db.send(*change(members={who:"work",f"absent-{i}":"chat"}),
                                       *change(members={who:"chat"}))
                    self.assertEqual(await get(peer),"all")
                self.check_routes(keeper)
                self.assertTrue(peer.lost)
            self.assertIsNone(keeper.pending)
            self.assertEqual(self.db.opens,1)

    def abandoned(self):
        """A host tears down an event loop without closing a browser context."""
        async def open_socket():
            sub = updates._Updates(self.namespace,"absent")
            hub = await updates._subscribe(self.db,self.key[1],sub)
            await asyncio.wait_for(sub.started.wait(),2)
            return hub,sub
        return asyncio.run(open_socket())

    async def test_last_abandoned_loop_is_pruned_even_without_traffic(self):
        hub,sub = await asyncio.to_thread(self.abandoned)
        self.assertTrue(sub.loop.is_closed())
        await asyncio.wait_for(asyncio.wrap_future(hub.closed),2)
        self.assertTrue(sub.lost)
        self.assertFalse(hub.clients)
        self.assertFalse(hub.targets)

    async def test_capacity_recovers_before_periodic_cleanup_and_old_tokens_disappear(self):
        with patch.object(updates,"monotonic",return_value=100), patch.object(updates,"_MAX_CLIENTS",2):
            async with updates.listen(self.service,None) as owner:
                hub,old = await asyncio.to_thread(self.abandoned)
                self.check_routes(owner,old)
                async with updates.listen(self.service,"new") as fresh:
                    self.check_routes(owner,fresh)
                    self.assertTrue(old.lost)
                    await self.db.send(*change(members={"absent":"work"}))
                    self.assertFalse(set(old.areas).intersection(hub.targets))
                    self.assertIsNone(fresh.pending)
                    await self.db.send(*change(members={"new":"chat"}))
                    self.assertEqual(await get(fresh),"chat")
                self.check_routes(owner)

    async def test_addressed_abandoned_loop_does_not_erase_same_target_live_socket(self):
        with patch.object(updates,"monotonic",return_value=100):
            async with updates.listen(self.service,"absent") as live:
                _,old = await asyncio.to_thread(self.abandoned)
                self.check_routes(live,old)
                await self.db.send(*change(members={"absent":"chat"}))
                self.check_routes(live)
                self.assertTrue(old.lost)
                self.assertEqual(await get(live),"chat")

    async def test_disconnect_clears_routes_before_clients_exit_and_reconnect_is_clean(self):
        async with (updates.listen(self.service,None) as owner,
                    updates.listen(self.service,"member") as member):
            hub = self.check_routes(owner,member)
            await self.db.send(*change("chat",{"member":"work"}))
            self.db.inbox.put(None)
            await asyncio.wait_for(asyncio.wrap_future(hub.closed),2)
            self.assertFalse(hub.clients)
            self.assertFalse(hub.targets)
            for client in (owner,member):
                with self.assertRaises(ConnectionError):
                    await get(client)
            async with updates.listen(self.service,None) as fresh:
                self.assertIsNot(self.check_routes(fresh),hub)
                self.assertIsNone(fresh.pending)
                await self.db.send(*change("all"))
                self.assertEqual(await get(fresh),"all")
