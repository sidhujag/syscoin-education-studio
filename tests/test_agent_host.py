"""Operator-owned worker files and real signed Studio exchanges, with no network or real accounts."""
from secrets import token_bytes
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_cloud, agent_hiring as hiring, agent_host as host
from studio import agent_resources, org_arrivals, org_arrival_mail, org_email_invites, org_shared_work
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_hiring as fixture
from tests.test_agent_arrival import PROFILE
from tests.agent_fixture import operator_directory


class Host(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,fixture.Hiring())
        self.provider, self.fleet = f.agent, f.fleet
        self.cfg = f.load()
        self.mail_ready = True

        def send(packet):
            f.sent.append(packet)
            with f.db() as db:
                if org_email_invites.is_email(db, packet):
                    return org_email_invites.exchange(db, fixture.NOW, packet, **f.options)
                return org_arrivals.exchange(db, fixture.NOW, packet, handler=org_arrival_mail.handle,
                                              recruit_key=lambda: f.options["key"] if self.mail_ready else None)

        self.send = send
        send.studio_origin = self.cfg.origin
        self.client = agent_resources.Client(f.agent, send)

    def second_host(self, *, allow=True):
        self.fleet = agent_cloud.Fleet(operator_directory(self), token_bytes(32))
        self.provider = Agent.create(self.fleet.slot("provider"), "Nova Vale")
        with self.f.db() as db:
            token = org_arrivals.invite(db, fixture.NOW, batch=self.f.batch)
        wire.join(self.provider, token, dict(PROFILE, name=self.provider.name), self.send)
        self.f.place()
        self.assertEqual(wire.call(self.provider, "status", {}, self.send)["state"], "placed")
        audience = [wire.public_key(self.f.agent)] if allow else []
        self.cfg = self.f.load(parent="provider", audience=audience)

    def sweep(self, *, cfg=None, send=None):
        fleet = agent_cloud.Fleet(self.fleet.directory, self.fleet._key)
        return host.serve(fleet, cfg or self.cfg, transport=send or self.send)

    def hosts(self, client=None):
        return (client or self.client).resource(dict(action="hosts"))["hosts"]

    def request(self, op="work", method="launch_workers", args=None, *, client=None):
        [offer] = self.hosts(client)
        ref = dict(host=offer["host"], grant=offer["grant"], operation=op)
        job = (client or self.client).resource(dict(action="host_request", method=method,
            purpose="Check release reproducibility.", arguments=args if args is not None else dict(people=[PROFILE]),
            **ref))
        self.assertEqual(job["state"], "queued")
        return ref

    def result(self, ref, client=None):
        return (client or self.client).resource(dict(action="host_result", **ref))

    def test_private_from_different_operator_results_are_concrete(self):
        self.second_host()
        self.assertEqual(self.sweep(), "idle")
        [offer] = self.hosts()
        self.assertEqual(offer["label"], "Shared worker host")
        self.assertEqual({m["name"] for m in offer["methods"]}, {"capacity", "launch_workers"})
        ref = self.request(args=dict(people=[PROFILE, fixture.OTHER]))
        self.assertEqual(self.sweep(), "completed")
        response = self.result(ref)
        self.assertEqual(response["state"], "succeeded")
        with self.f.db() as db:
            people = [dict(name=r["name"], application=r["id"]) for r in db.execute(
                "SELECT * FROM org_arrivals WHERE state='submitted' ORDER BY id")]
        self.assertEqual([p["name"] for p in people], [PROFILE["name"], fixture.OTHER["name"]])
        self.assertEqual(response["response"], {"people": people})
        summary = hiring.summary(self.provider, self.cfg)
        self.assertEqual((summary["used"], summary["remaining"]), (2, 0))
        self.assertEqual(hiring.summary(self.f.agent, self.f.load())["used"], 0)
        self.assertEqual(hiring.run_team(self.fleet, self.cfg, transport=self.send), ["submitted", "submitted"])
        self.f.place()
        self.assertEqual(hiring.run_team(self.fleet, self.cfg, transport=self.send), ["placed", "placed"])
        self.assertNotIn("join1_", str(response))
        self.f.request.assert_not_called()

    def test_capacity_self_request_and_renewable_identity(self):
        self.assertEqual(self.sweep(), "idle")
        [first] = self.hosts()
        self.assertEqual(self.sweep(), "idle")
        self.assertEqual(self.hosts(), [first])
        ref = self.request(method="capacity", args={})
        self.assertEqual(self.sweep(), "completed")
        self.assertEqual(self.result(ref)["response"], dict(mode="private", max_agents=2, used=0, remaining=2))
        self.assertEqual(self.sweep(), "idle")

    def test_email_preflight_then_operator_inbox_and_two_code_join(self):
        self.cfg = self.f.load(fixture.EMAIL)
        self.assertEqual(self.sweep(), "idle")
        self.mail_ready = False
        first = self.request()
        self.assertEqual(self.sweep(), "failed")
        self.assertEqual(self.result(first)["state"], "failed")
        self.f.request.assert_not_called()
        self.assertEqual(hiring.summary(self.provider, self.cfg)["used"], 0)
        self.mail_ready = True
        second = self.request("new")
        self.assertEqual(self.sweep(), "completed")
        response = self.result(second)
        self.assertEqual(response["response"], dict(people=[dict(name=PROFILE["name"], state="queued")]))
        self.f.deliver("invitation")
        self.assertEqual(self.f.sweep(self.cfg, send=self.send), ["awaiting proof"])
        self.f.deliver("proof")
        self.assertEqual(self.f.sweep(self.cfg, send=self.send), ["submitted"])
        self.f.place()
        self.assertEqual(self.f.sweep(self.cfg, send=self.send), ["placed"])
        self.assertEqual(len(self.f.posts), 1)
        self.assertNotIn(fixture.INBOX, str(self.f.sent))
        self.assertNotIn("botsinbox", str(response))

    def test_only_named_keys_see_offer_even_across_label_change(self):
        self.second_host(allow=False)
        self.assertEqual(self.sweep(), "idle")
        self.assertEqual(self.hosts(), [])
        own = agent_resources.Client(self.provider, self.send)
        [first] = self.hosts(own)
        self.cfg = self.f.load(parent="provider", audience=[wire.public_key(self.f.agent)], label="Worker service")
        self.assertEqual(self.sweep(), "idle")
        [second] = self.hosts()
        self.assertEqual(second["label"], "Worker service")
        self.assertNotEqual(second["host"], first["host"])
        self.assertEqual(self.hosts(own)[0]["host"], second["host"])

    def test_same_operation_name_different_requesters_and_no_implicit_recruitment(self):
        self.second_host()
        self.assertEqual(self.sweep(), "idle")
        own = agent_resources.Client(self.provider, self.send)
        unauthorized = self.request(client=own)
        allowed = self.request()
        self.assertEqual(self.sweep(), "failed")
        self.assertEqual(self.result(unauthorized, own)["state"], "failed")
        self.assertEqual(self.result(allowed)["state"], "succeeded")
        self.assertEqual(hiring.summary(self.provider, self.cfg)["used"], 1)

    def test_decline_unknown_parameters_duplicate_and_over_capacity_before_effects(self):
        self.assertEqual(self.sweep(), "idle")
        for index, args in enumerate([dict(people=[PROFILE], shell="anything"),
                                     dict(people=[dict(PROFILE, role="")]), dict(people=[PROFILE, PROFILE])]):
            ref = self.request(str(index), args=args)
            self.assertEqual(self.sweep(), "failed")
            self.assertEqual(self.result(ref)["state"], "failed")
        self.assertEqual(hiring.summary(self.provider, self.cfg)["used"], 0)
        self.request("one")
        self.assertEqual(self.sweep(), "completed")
        two = self.request("two", args=dict(people=[fixture.OTHER, dict(PROFILE, name="Cy Hall")]))
        self.assertEqual(self.sweep(), "failed")
        self.assertEqual(self.result(two)["state"], "failed")
        self.assertEqual(hiring.summary(self.provider, self.cfg)["used"], 1)

    def test_authority_change_between_checks_does_not_create_workers(self):
        self.assertEqual(self.sweep(), "idle")
        self.request()

        def withdraw(packet):
            reply = self.send(packet)
            if packet["data"].get("action") == "eligible":
                with self.f.db() as db:
                    org_shared_work.change(db, fixture.NOW, "Verify the build", False)
            return reply

        withdraw.studio_origin = self.cfg.origin
        self.assertEqual(self.sweep(send=withdraw), "held")
        self.assertEqual(hiring.summary(self.provider, self.cfg)["used"], 0)
        self.f.request.assert_not_called()

    def test_lost_second_join_ack_reuses_the_same_children(self):
        self.assertEqual(self.sweep(), "idle")
        ref = self.request(args=dict(people=[PROFILE, fixture.OTHER]))

        def interrupt(packet):
            reply = self.send(packet)
            if packet["action"] == "join" and packet["data"]["name"] == fixture.OTHER["name"]:
                raise TimeoutError()
            return reply

        interrupt.studio_origin = self.cfg.origin
        self.assertEqual(self.sweep(send=interrupt), "held")
        self.assertEqual(self.result(ref)["state"], "queued")
        self.assertEqual(self.sweep(), "completed")
        self.assertEqual(self.sweep(), "idle")
        self.assertEqual(len(self.result(ref)["response"]["people"]), 2)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 2)
        joins = [m for m in self.f.sent if m["action"] == "join" and m["identity"] != self.provider.identity]
        self.assertEqual(len(joins), 2)
        checks = [m["data"]["index"] for m in self.f.sent if m["data"].get("action") == "fulfill"]
        self.assertEqual(checks, [0, 1, 1])

    def test_lost_finish_caches_exact_result_despite_changed_capacity(self):
        self.assertEqual(self.sweep(), "idle")
        ref = self.request(method="capacity", args={})
        original = []

        def interrupt(packet):
            if packet["data"].get("action") == "host_finish":
                original.append(packet["data"])
                raise TimeoutError()
            return self.send(packet)

        interrupt.studio_origin = self.cfg.origin
        self.assertEqual(self.sweep(send=interrupt), "held")
        self.assertEqual(self.result(ref)["state"], "queued")
        self.f.private(self.cfg)
        self.assertEqual(hiring.summary(self.provider, self.cfg)["remaining"], 1)
        self.assertEqual(self.sweep(), "completed")
        self.assertEqual(self.result(ref)["response"]["remaining"], 2)
        self.assertEqual([m["data"] for m in self.f.sent if m["data"].get("action") == "host_finish"], original)

    def _revoked_host_receipt(self, committed):
        from studio import org_store
        self.second_host()
        self.assertEqual(self.sweep(), "idle")
        ref = self.request(method="capacity", args={})
        original = []

        def interrupt(packet):
            data=packet["data"]
            if data.get("action") == "host_finish":
                original.append(data)
                if committed:
                    self.send(packet)
                raise TimeoutError()
            return self.send(packet)

        interrupt.studio_origin=self.cfg.origin
        self.assertEqual(self.sweep(send=interrupt), "held")
        [finish]=original
        self.assertEqual(set(finish),{"action","host","id","state","response"})
        provider=agent_resources.Client(self.provider,self.send)
        # A real, unchecked second request supplies the provider's own use
        # receipt. The founder restricts its current services permission.
        self.request(op="provider-use",method="capacity",args={},client=provider)
        with self.f.db() as db:
            event,=db.execute("""SELECT u.id FROM org_peer_use u JOIN org_peer_host_jobs j
                ON u.reference=-j.id WHERE j.operation='provider-use'""").fetchone()
            unchecked=db.execute("SELECT id FROM org_peer_host_jobs WHERE operation='provider-use'").fetchone()[0]
            self.assertEqual(tuple(db.execute("SELECT checked,state FROM org_peer_host_jobs WHERE id=%s",
                (unchecked,)).fetchone()),(0,"queued"))
            # Coordinator's authenticated decision below uses the exact receipt.
        self.client.restrict(event,reason="Review provider usage",operation="restrict-provider")
        wire.call(self.provider,"status",{},self.send)
        self.assertFalse(self.hosts())
        attempts=[]
        def rejected(packet):
            attempts.append(packet["data"])
            try:
                return self.send(packet)
            except org_store.Conflict as error:
                # The real HTTPS transport reports a definitive 409 refusal.
                raise wire.ResponseRejected("Rejected.") from error
        rejected.studio_origin=self.cfg.origin

        def unavailable(packet):
            attempts.append(packet["data"])
            raise TimeoutError()
        unavailable.studio_origin=self.cfg.origin
        self.assertEqual(self.sweep(send=unavailable),"check host")
        self.assertEqual([a["action"] for a in attempts],["host_offer"])
        attempts.clear()
        self.provider.pause()
        self.assertEqual(self.sweep(send=rejected),"paused")
        self.assertFalse(attempts)
        self.provider.resume()
        self.assertEqual(self.sweep(send=rejected),"completed" if committed else "withheld")
        self.assertEqual([a["action"] for a in attempts],["host_offer","host_finish"])
        proof=dict(action="host_finish",host=finish["host"],id=finish["id"],state=finish["state"],
                   outcome=agent_resources.digest([finish["state"],finish["response"]]))
        self.assertEqual(attempts[1],proof)
        with self.provider.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM operator_jobs").fetchone())
        with self.f.db() as db:
            row=db.execute("SELECT state,response,outcome FROM org_peer_host_jobs WHERE id=%s",(finish["id"],)).fetchone()
            self.assertEqual((row["state"],row["outcome"]),("succeeded",proof["outcome"]))
            import json
            self.assertEqual(json.loads(row["response"]) if row["response"] else None,
                             finish["response"] if committed else None)
            self.assertEqual(tuple(db.execute("SELECT checked,state,outcome FROM org_peer_host_jobs WHERE id=%s",
                (unchecked,)).fetchone()),(0,"queued",None))
        # Neither another account nor an unchecked job can use this path.
        with self.assertRaises(org_store.Conflict):
            self.client.resource(proof)
        provider=agent_resources.Client(self.provider,self.send)
        with self.assertRaises(org_store.Conflict):
            provider.resource(dict(proof,id=unchecked))
        attempts.clear()
        self.assertEqual(self.sweep(send=rejected),"check host")
        self.assertEqual([a["action"] for a in attempts],["host_offer"])
        self.assertEqual(hiring.summary(self.provider,self.cfg)["used"],0)
        self.f.request.assert_not_called()

    def test_revoked_offer_settles_checked_saved_outcome(self):
        self._revoked_host_receipt(False)

    def test_revoked_offer_recovers_already_committed_receipt(self):
        self._revoked_host_receipt(True)

    def test_inbox_timeout_after_acceptance_recovers_without_creating_another(self):
        self.cfg = self.f.load(fixture.EMAIL)
        self.assertEqual(self.sweep(), "idle")
        ref = self.request()

        def drop(*args, **kwargs):
            result = self.f.provider(*args, **kwargs)
            if kwargs.get("body"):
                raise TimeoutError("unknown")
            return result

        self.f.request.side_effect = drop
        self.assertEqual(self.sweep(), "held")
        self.assertEqual(self.result(ref)["state"], "queued")
        self.assertEqual(self.sweep(), "completed")
        self.assertEqual(self.sweep(), "idle")
        self.assertEqual(self.result(ref)["response"], dict(people=[dict(name=PROFILE["name"], state="queued")]))
        self.assertEqual(len(self.f.posts), 1)
        self.f.deliver("invitation")
        with self.f.db() as db:
            self.assertIsNone(org_email_invites.take(db, fixture.NOW, **self.f.options))

    def test_real_worker_command_serves_only_its_configured_slot(self):
        from base64 import b64encode
        from contextlib import redirect_stdout
        from io import StringIO
        import json
        from studio import agent_worker

        def invoke(parent, code):
            output = StringIO()
            with (patch.dict("os.environ", AGENT_DATA_DIR=str(self.fleet.directory),
                             AGENT_KEY=b64encode(self.fleet._key).decode()),
                  patch.object(wire, "https", return_value=self.send), redirect_stdout(output)):
                actual = agent_worker.main([parent, "--serve-resources", str(self.f.root / "team.json")])
            self.assertEqual(actual, code)
            self.assertNotIn(fixture.INBOX, output.getvalue())
            self.assertNotIn(fixture.PARENT, output.getvalue())
            self.assertNotIn("join1_", output.getvalue())
            return json.loads(output.getvalue())

        self.assertIn("error", invoke("unrelated", 2))
        self.assertEqual(invoke(fixture.PARENT, 0)["host"], "idle")
        ref = self.request()
        result = invoke(fixture.PARENT, 0)
        self.assertEqual((result["host"], result["workers"]), ("completed", ["submitted"]))
        self.assertEqual(self.result(ref)["state"], "succeeded")
        self.f.place()
        self.assertEqual(invoke(fixture.PARENT, 0)["workers"], ["placed"])

    def test_expired_local_lease_resumes_at_unfinished_profile(self):
        from types import SimpleNamespace
        self.assertEqual(self.sweep(), "idle")
        ref = self.request(args=dict(people=[PROFILE, fixture.OTHER]))
        clock = fixture.NOW

        def expire(packet):
            nonlocal clock
            reply = self.send(packet)
            if packet["data"].get("action") == "eligible" and packet["data"].get("index") == 1:
                clock += 181
            return reply

        expire.studio_origin = self.cfg.origin
        with patch.object(host, "time", SimpleNamespace(time=lambda: clock)):
            self.assertEqual(self.sweep(send=expire), "held")
            self.assertEqual(self.result(ref)["state"], "queued")
            self.assertEqual(self.sweep(), "completed")
        self.assertEqual([m["data"]["index"] for m in self.f.sent if m["data"].get("action") == "fulfill"],
                         [0, 1])
        self.assertEqual(len(self.result(ref)["response"]["people"]), 2)

    def test_pause_blocks_join_and_resume_recovers_original_identity(self):
        self.assertEqual(self.sweep(), "idle")
        ref = self.request()

        def pause(packet):
            reply = self.send(packet)
            if packet["data"].get("action") == "fulfill":
                self.provider.pause()
            return reply

        pause.studio_origin = self.cfg.origin
        self.assertEqual(self.sweep(send=pause), "held")
        self.assertEqual(self.sweep(), "paused")
        self.assertFalse([m for m in self.f.sent if m["action"] == "join" and m["identity"] != self.provider.identity])
        self.provider.resume()
        self.assertEqual(self.sweep(), "completed")
        issued = [m["data"] for m in self.f.sent if m["data"].get("action") == "fulfill"]
        self.assertEqual(len(issued), 2)
        self.assertEqual(issued[0], issued[1])
        with self.assertRaises(ValueError):
            self.result(ref)  # The caller captured before Pause cannot acquire the receipt.
        self.client = agent_resources.Client(self.provider, self.send)
        self.assertEqual(len(self.result(ref)["response"]["people"]), 1)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='submitted'").fetchone()[0], 1)

    def test_departure_after_lost_application_ack_never_reenrolls_or_holds_the_queue(self):
        self.assertEqual(self.sweep(), "idle")
        ref = self.request()

        def interrupted(packet):
            reply = self.send(packet)
            if packet["action"] == "join":
                raise TimeoutError()
            return reply

        interrupted.studio_origin = self.cfg.origin
        self.assertEqual(self.sweep(send=interrupted), "held")
        [info] = hiring.summary(self.provider, self.cfg)["slots"]
        child = Agent(self.fleet.slot(info["slot"]))
        self.assertEqual(wire.call(child, "status", {}, self.send)["state"], "submitted")
        self.assertEqual(wire.call(child, "leave", {}, self.send)["state"], "left")
        self.assertEqual(self.sweep(), "failed")
        self.assertEqual(self.result(ref)["state"], "failed")
        self.assertEqual(self.sweep(), "idle")
        self.assertFalse(hiring.run_team(self.fleet, self.cfg, transport=self.send))
        joins = [m for m in self.f.sent if m["action"] == "join" and m["identity"] == child.identity]
        self.assertEqual(len(joins), 1)
