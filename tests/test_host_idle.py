"""Idle observations never deliver work. Use real signed operator slots."""
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_online, agent_resources
from studio import agent_worker, org_arrivals, org_peer_hosts, org_shared_work
from tests import test_agent_host, test_agent_stream


class Idle(TestCase):
    def setUp(self):
        self.h = h = test_agent_host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.second_host()
        self.addCleanup(h.f.request.assert_not_called)
        self.clock = test_agent_host.fixture
        self.start = self.clock.NOW
        self.enterContext(patch.object(self.clock, "NOW", self.start))
        self.enterContext(patch.dict(os.environ, AGENT_POLL_SECONDS="60"))
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(h.fleet)))
        self.argv = [h.cfg.parent, "--serve-resources", str(h.f.root / "team.json")]

    def frames(self):
        frames = [m for m in self.h.f.sent if m["identity"] == self.h.provider.identity]
        self.h.f.sent.clear()
        return frames

    def actions(self):
        return [m["data"].get("action", m["action"]) for m in self.frames() if m["action"]!="presence"]

    def transport(self, send):
        # Synthetic wrappers preserve the ordinary fixture transport identity.
        send.studio_origin = self.h.send.studio_origin
        return send

    def warm(self):
        self.frames()
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_offer", "host_pull"])

    def snapshot(self):
        h = self.h
        with h.f.db() as db:
            state = tuple(db.execute("""SELECT a.serial,h.expires,h.host FROM org_arrivals a
                JOIN org_peer_hosts h ON h.provider=a.id""").fetchone())
        with h.provider.store() as db:
            serial = wire._link(db)["serial"]
        return state, serial, h.provider.path.file.read_bytes()

    def test_worker_unchanged_until_early_renewal(self):
        def tick():
            out = StringIO()
            with patch.object(wire, "https", return_value=self.h.send), redirect_stdout(out):
                self.assertEqual(agent_worker.main(self.argv), 0)
            self.assertEqual(json.loads(out.getvalue())["host"], "idle")

        self.warm()
        before = self.snapshot()
        for second in [*range(1, 11), 60, 89]:
            self.clock.NOW = self.start + second
            tick()
        observed = self.frames()
        # Best-effort signed owner-only presence is not work or a serial
        # renewal. Keep the host idle probe assertions exact.
        presence=[p for p in observed if p["action"]=="presence"]
        self.assertTrue(all(p["serial"]==before[1] and p["data"]["state"] in ("idle","waiting","unknown") for p in presence))
        packets=[p for p in observed if p["action"]!="presence"]
        self.assertEqual(len({p["nonce"] for p in packets}), 12)
        self.assertTrue(all(org_arrivals.read_only(p) and p["serial"] == before[1] for p in packets))
        self.assertEqual(self.snapshot(), before)
        self.clock.NOW += 1
        tick()
        self.assertEqual(self.actions(), ["host_idle", "host_offer", "host_pull"])
        (serial, expires, host), local, _ = self.snapshot()
        self.assertEqual((serial, expires, host, local), (before[1]+2, self.clock.NOW+180, before[0][2], serial))
        with patch.dict(os.environ, AGENT_POLL_SECONDS="120"):
            self.warm()

    def test_idle_replay_cannot_pull_and_a_late_reply_cannot_hide_work(self):
        self.warm()
        self.assertEqual(self.h.sweep(), "idle")
        probe, = self.frames()
        answer = self.h.send(probe)
        self.assertEqual(answer["result"], {"idle": True})
        ref = self.h.request(method="capacity", args={})
        self.assertEqual(self.h.send(probe)["result"], {"idle": False})
        replayed = []
        def replay(packet):
            replayed.append(packet["data"]["action"])
            return answer
        self.assertEqual(self.h.sweep(send=self.transport(replay)), "check host")
        self.assertEqual(replayed, ["host_idle"])
        self.assertEqual(self.h.result(ref)["state"], "queued")
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.h.result(ref)["response"]["remaining"], 2)
        pull, = [m for m in self.frames() if m["data"].get("action") == "host_pull"]
        for packet in (probe, pull):
            with self.assertRaises(ValueError):
                self.h.send(packet)

    def test_skipped_serial_fences_lost_offer_before_reusing_the_old_terms(self):
        self.warm()
        missing = []
        def drop(packet):
            missing.append(packet)
            raise TimeoutError
        self.assertEqual(self.h.sweep(cfg=replace(self.h.cfg, label="New audience"), send=self.transport(drop)), "check host")
        self.assertEqual(missing[0]["data"]["action"], "host_offer")
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_idle", "host_offer", "host_pull"])
        with self.assertRaises(ValueError):
            self.h.send(missing[0])

    def test_work_arriving_after_idle_read_survives_a_missed_hint_and_four_job_limit(self):
        self.warm()
        requests = []
        def enqueue(packet):
            answer = self.h.send(packet)
            self.assertEqual(answer["result"], {"idle": True})
            for i in range(5):
                requests.append(self.h.request(op=f"build-{i}", method="capacity", args={}))
            return answer
        self.assertEqual(self.h.sweep(send=self.transport(enqueue)), "idle")
        self.clock.NOW += 60
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual([self.h.result(ref)["state"] for ref in requests], ["succeeded"]*4 + ["queued"])
        self.clock.NOW += 60
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.h.result(requests[-1])["state"], "succeeded")
        self.assertEqual(self.actions().count("host_finish"), 5)
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_idle"])

    def test_newer_local_action_supersedes_the_observation(self):
        self.warm()
        def overlap(packet):
            answer = self.h.send(packet)
            self.h.hosts(agent_resources.Client(self.h.provider, self.h.send))
            return answer
        self.assertEqual(self.h.sweep(send=self.transport(overlap)), "check host")
        self.assertEqual(self.actions(), ["host_idle", "hosts"])
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_idle"])

    def test_access_change_and_renewal_cannot_revive_the_original_job(self):
        self.warm()
        ref = self.h.request(method="capacity", args={})
        with self.h.f.db() as db:
            org_shared_work.change(db, self.clock.NOW, "Verify the build", False)
        self.assertEqual(self.h.sweep(), "check host")
        self.assertEqual(self.actions(), ["host_idle"])
        with self.h.f.db() as db:
            org_shared_work.change(db, self.clock.NOW, "Verify the build", True)
        self.warm()
        self.assertNotEqual(self.h.hosts()[0]["host"], ref["host"])
        with self.assertRaises(ValueError):
            self.h.result(ref)

    def test_malformed_signed_offer_never_pulls_and_next_valid_offer_recovers(self):
        offer = org_peer_hosts._offer

        def malformed(*args):
            result = offer(*args)
            self.assertEqual(set(result), {"host", "expires", "probe"})
            self.assertIs(result["probe"], True)
            change(result)
            return result

        corrupt = {
            "missing probe": lambda r: r.pop("probe"),
            "false probe": lambda r: r.update(probe=False),
            "numeric probe": lambda r: r.update(probe=1),
            "extra field": lambda r: r.update(extra=True),
            "invalid host": lambda r: r.update(host=""),
            "invalid expiry": lambda r: r.update(expires=True),
        }
        # Even the first offer cannot pull until its signed receipt is exact.
        change = corrupt["missing probe"]
        self.frames()
        with patch.object(org_peer_hosts, "_offer", malformed):
            self.assertEqual(self.h.sweep(), "check host")
        self.assertEqual(self.actions(), ["host_offer"])
        self.warm()
        for mode, change in corrupt.items():
            with self.subTest(mode=mode):
                ref = self.h.request(op=mode.replace(" ", "-"), method="capacity", args={})
                self.frames()
                with patch.object(org_peer_hosts, "_offer", malformed):
                    self.assertEqual(self.h.sweep(), "check host")
                self.assertEqual(self.actions(), ["host_idle", "host_offer"])
                self.assertEqual(self.h.result(ref)["state"], "queued")
                with self.h.provider.store() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM operator_host").fetchone())
                self.assertEqual(self.h.sweep(), "completed")
                self.assertEqual(self.actions(), ["host_offer", "host_pull", "host_check", "host_finish"])
                self.assertEqual(self.h.result(ref)["state"], "succeeded")

    def test_idle_read_failure_renews_on_next_sweep(self):
        self.warm()
        attempted = []
        def unavailable(packet):
            self.assertEqual(packet["data"]["action"], "host_idle")
            attempted.append(packet["data"]["action"])
            raise OSError
        self.assertEqual(self.h.sweep(send=self.transport(unavailable)), "check host")
        self.assertEqual(attempted, ["host_idle"])
        self.warm()

    def test_incomplete_renewal_forgets_only_the_unconfirmed_offer(self):
        self.warm()
        offer = org_peer_hosts._offer
        for mode, result in (("list", []), ("null", None), ("lost", None)):
            with self.subTest(mode=mode):
                before, _, _ = self.snapshot()
                self.clock.NOW += 90

                def malformed(*args):
                    offer(*args)  # The server commits the real renewal before signing the result.
                    return result

                def lost(packet):
                    reply = self.h.send(packet)
                    if packet["data"]["action"] == "host_offer":
                        raise TimeoutError
                    return reply

                with patch.object(org_peer_hosts, "_offer", offer if mode=="lost" else malformed):
                    self.assertEqual(self.h.sweep(send=self.transport(lost) if mode=="lost" else None), "check host")
                self.assertEqual(self.actions(), ["host_idle", "host_offer"])
                after, local, _ = self.snapshot()
                self.assertEqual(after, (before[0]+1, self.clock.NOW+180, before[2]))
                self.assertEqual(local, after[0])
                with self.h.provider.store() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM operator_host").fetchone())
                self.warm()  # A fresh signed offer is required even though the server is idle.

    def test_superseded_renewal_does_not_forget_the_current_offer(self):
        self.warm()
        self.clock.NOW += 90
        with self.h.provider.store() as db:
            before = tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone())

        def overlap(packet):
            reply = self.h.send(packet)
            if packet["data"]["action"] == "host_offer":
                self.h.hosts(agent_resources.Client(self.h.provider, self.h.send))
            return reply

        self.assertEqual(self.h.sweep(send=self.transport(overlap)), "check host")
        self.assertEqual(self.actions(), ["host_idle", "host_offer", "hosts"])
        with self.h.provider.store() as db:
            self.assertEqual(tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone()), before)
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_idle"])

    def test_failed_renewal_does_not_forget_new_terms(self):
        self.warm()
        self.clock.NOW += 90
        cfg = replace(self.h.cfg, label="New host terms")
        with self.h.provider.store() as db:
            before = tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone())

        def overlap(packet):
            reply = self.h.send(packet)
            if packet["data"]["action"] == "host_offer":
                self.assertEqual(self.h.sweep(cfg=cfg), "idle")
                raise TimeoutError
            return reply

        self.assertEqual(self.h.sweep(send=self.transport(overlap)), "check host")
        self.assertEqual(self.actions(), ["host_idle", "host_offer", "host_offer", "host_pull"])
        with self.h.provider.store() as db:
            after = tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone())
        self.assertNotEqual(after, before)
        self.assertEqual(self.h.sweep(cfg=cfg), "idle")
        self.assertEqual(self.actions(), ["host_idle"])

    def test_late_failure_of_same_offer_requires_renewal_without_repeating_work(self):
        self.warm()
        for action in ("host_idle", "host_offer"):
            with self.subTest(action=action):
                self.clock.NOW += 91
                with self.h.provider.store() as db:
                    prior = tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone())
                receipts = []

                def overlap(packet):
                    reply = self.h.send(packet)
                    if packet["data"]["action"] == action:
                        ref = self.h.request(op="same-"+action, method="capacity", args={})
                        with patch.dict(os.environ, AGENT_POLL_SECONDS="120"):
                            self.assertEqual(self.h.sweep(), "completed")
                        with self.h.provider.store() as db:
                            self.assertEqual(tuple(db.execute("SELECT stamp,host FROM operator_host").fetchone()), prior)
                        state, serial, _ = self.snapshot()
                        self.assertGreater(serial, packet["serial"])
                        self.assertEqual(state, (serial, self.clock.NOW+180, prior[1]))
                        receipts.append((ref, self.h.result(ref)))
                        raise TimeoutError
                    return reply

                self.assertEqual(self.h.sweep(send=self.transport(overlap)), "check host")
                expected = ["host_idle"] + (["host_offer"] if action=="host_offer" else [])
                self.assertEqual(self.actions(), expected+["host_offer", "host_pull", "host_check", "host_finish"])
                (ref, receipt), = receipts
                self.assertEqual(receipt["state"], "succeeded")
                with self.h.provider.store() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM operator_host").fetchone())
                    self.assertIsNone(db.execute("SELECT 1 FROM operator_jobs").fetchone())
                with self.h.f.db() as db:
                    accepted = tuple(db.execute("SELECT * FROM org_peer_host_jobs WHERE operation=%s", (ref["operation"],)).fetchone())
                self.warm()  # Only a new offer and pull, never another check or finish.
                self.assertEqual(self.h.result(ref), receipt)
                with self.h.f.db() as db:
                    self.assertEqual(tuple(db.execute("SELECT * FROM org_peer_host_jobs WHERE operation=%s", (ref["operation"],)).fetchone()), accepted)

    def test_lost_finish_receipt_precedes_idle_even_with_an_empty_remote_queue(self):
        self.warm()
        ref = self.h.request(method="capacity", args={})
        def lost(packet):
            answer = self.h.send(packet)
            if packet["data"]["action"] == "host_finish":
                raise TimeoutError
            return answer
        self.assertEqual(self.h.sweep(send=self.transport(lost)), "held")
        self.assertEqual(self.h.result(ref)["state"], "succeeded")
        self.frames()
        self.assertEqual(self.h.sweep(), "completed")
        confirm = self.frames()
        self.assertEqual([p["data"]["action"] for p in confirm], ["host_offer", "host_pull", "host_finish"])
        self.assertIn("outcome", confirm[-1]["data"])
        self.assertNotIn("response", confirm[-1]["data"])
        self.assertEqual(self.h.sweep(), "idle")
        self.assertEqual(self.actions(), ["host_idle"])


class Reconnect(TestCase):
    def test_live_work_hint_then_reconnect_catches_up_without_http(self):
        c = test_agent_stream.Connections()
        self.addCleanup(c.doCleanups)
        c.setUp()
        cfg = c.f.load()
        self.enterContext(patch.dict(os.environ, AGENT_POLL_SECONDS="60"))
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(c.f.fleet)))
        argv = [cfg.parent, "--serve-resources", str(c.f.root / "team.json")]
        inbox = agent_online.Inbox()
        client = agent_resources.Client(c.agent, c.send)
        peer = c.start()
        def receive(area):
            inbox.respond(argv, {cfg.parent: area})
            frames = []
            while not peer.requests.empty():
                frames.append(peer.requests.get_nowait()["message"]["data"]["action"])
            return frames
        self.assertEqual(receive("all"), ["host_offer", "host_pull"])
        self.assertEqual(receive("all"), ["host_idle"])
        for operation in ("wake", "reconnect"):
            offer, = client.resource(dict(action="hosts"))["hosts"]
            ref = dict(host=offer["host"], grant=offer["grant"], operation=operation)
            client.resource(dict(action="host_request", method="capacity", arguments={},
                                 purpose="Check availability.", **ref))
            expected = ["host_offer", "host_pull", "host_check", "host_finish"]
            if operation == "wake":
                peer.push(dict(type="changed", area="work"))
                self.assertEqual(c.events.get(timeout=3), (cfg.parent, "work"))
                self.assertEqual(receive("work"), ["hosts", "host_request", *expected])
            else:
                peer.push(None)
                peer = c.ready()
                self.assertEqual(receive("all"), ["host_idle", *expected])
            self.assertEqual(client.resource(dict(action="host_result", **ref))["state"], "succeeded")
        # Signed activity is deliberately a separate bounded HTTPS lane;
        # no normal host/work request may fall back from the socket.
        for call in c.http.call_args_list:
            self.assertEqual(call.kwargs, {"timeout":2})
