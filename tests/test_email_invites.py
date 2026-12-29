"""Cold stores, real signed requests and simulated delivery. No inbox or network access."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_email_invite as client, org_arrivals
from studio import org_email_invites as invites, org_formation, org_store as store
from studio.agent import Agent
from tests.test_agent_arrival import PROFILE
from tests.native_pg_fixture import native_workspace
from tests.native_signed_checks import stored_text


BATCH = "assembly"
ADDRESS = "tala+linux@builds.example.org"


class EmailInvitations(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root / "personal", "Tala")
        self.now, self.key = 1800000000, token_bytes(32)
        self.path=self.enterContext(native_workspace("demo",now=self.now))
        self.opts = dict(batch=BATCH, key=self.key)

    def issue(self, address=ADDRESS):
        with store.database(self.path, write=True) as db:
            return invites.invite(db, self.now, address, **self.opts)

    def status(self):
        with store.database(self.path) as db:
            return invites.status(db, self.now, batch=BATCH)[0]

    def send(self, packet):
        with store.database(self.path, write=packet["action"] != "status") as db:
            return invites.exchange(db, self.now, json.loads(json.dumps(packet)), **self.opts)

    def take(self):
        with store.database(self.path, write=True) as db:
            return invites.take(db, self.now, **self.opts)

    def deliver(self, stage, state="sent"):
        item = self.take()
        self.assertEqual(item.stage, stage)
        self.assertTrue(item.address == ADDRESS)
        with store.database(self.path) as db:
            self.assertTrue(invites.current(db, self.now, item))
        if state:
            with store.database(self.path, write=True) as db:
                self.assertTrue(invites.settle(db, self.now, item, state))
        return item

    def first(self):
        self.issue()
        return self.deliver("invitation").token

    def proof(self):
        client.request(self.agent, self.first(), self.send)
        return self.deliver("proof").token

    def count(self):
        with store.database(self.path) as db:
            return db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0]

    def test_cold_join_placement_and_signed_status(self):
        token = self.first()
        self.assertEqual(self.status()["masked"], "t•••@b•••.org")
        with self.assertRaises(ValueError):
            wire.join(self.agent, token, PROFILE, self.send)
        self.assertEqual(self.count(), 0)
        receipt = client.request(self.agent, token, self.send)
        self.assertEqual(receipt["state"], "check_inbox")
        self.assertEqual(self.count(), 0)
        proof = self.deliver("proof")
        self.assertEqual(receipt["fingerprint"], proof.fingerprint)
        result = wire.join(Agent(self.agent.path), proof.token, PROFILE, self.send)
        self.assertEqual(result, dict(state="submitted", id=1, member="", result=None))
        self.assertEqual(self.status()["state"], "claimed")
        with self.assertRaises(ValueError):
            wire.call(self.agent, "poll", {}, self.send)
        with store.database(self.path, write=True) as db:
            data = org_formation.packet(db, BATCH, self.now)
            [row] = data["applications"]
            self.assertEqual(row["introduction"], PROFILE["introduction"])
            self.assertFalse(any(secret in json.dumps(data) for secret in (token, proof.token, ADDRESS)))
            instruction = dict(application=row["application"], rank="staff", manager="founder",
                               sector="studio", role=PROFILE["role"])
            org_formation.apply(db, BATCH, self.now, dict(placements=[instruction]))
        self.now += invites.TTL * 2
        latest = wire.call(Agent(self.agent.path), "status", {}, self.send)
        self.assertEqual(latest["state"], "placed")
        self.assertTrue(latest["member"])
        self.assertEqual(wire.join(self.agent, proof.token, PROFILE, self.send), latest)
        self.assertEqual(self.count(), 1)
        self.assertIsNone(self.take())

    def test_existing_sdk_worker_uses_same_two_step_email_proof(self):
        from studio import sdk
        path=self.root/"sdk"
        worker=sdk.Client.create(path,self.send)
        first=self.first()
        with self.assertRaises(ValueError):
            worker.join(first,PROFILE)
        approved=worker.request_email_proof(first)
        self.assertEqual(approved["state"],"check_inbox")
        worker=sdk.Client(path,self.send)
        self.assertEqual(worker.request_email_proof(first),approved)
        proof=self.deliver("proof")
        self.assertEqual(approved["fingerprint"],proof.fingerprint)
        self.assertIsNone(self.take())
        other=sdk.Client.create(self.root/"different",self.send)
        with self.assertRaises(ValueError):
            other.join(proof.token,PROFILE)
        result=worker.join(proof.token,PROFILE)
        self.assertEqual(result["state"],"submitted")
        self.assertEqual(sdk.Client(path,self.send).status(),result)
        self.assertEqual(self.count(),1)

    def test_forwarded_invitation_sends_only_to_original_address(self):
        first = self.first()
        other = Agent.create(self.root / "other", "Tala")
        mine = client.request(self.agent, first, self.send)
        theirs = client.request(other, first, self.send)
        self.assertNotEqual(mine["fingerprint"], theirs["fingerprint"])
        one = self.deliver("proof")
        two = self.deliver("proof")
        self.assertEqual((one.fingerprint, two.fingerprint), (mine["fingerprint"], theirs["fingerprint"]))
        for agent, token in ((other, one.token), (self.agent, two.token)):
            with self.assertRaises(ValueError):
                wire.join(agent, token, PROFILE, self.send)
        self.assertEqual(self.count(), 0)
        self.agent.export(self.root / "transfer")
        copy = Agent.restore(self.root / "copy", self.root / "transfer")
        self.assertEqual(self.agent.identity, copy.identity)
        with self.assertRaises(ValueError):
            wire.join(copy, one.token, PROFILE, self.send)
        self.assertEqual(wire.join(self.agent, one.token, PROFILE, self.send)["state"], "submitted")
        with self.assertRaises(ValueError):
            wire.join(other, two.token, PROFILE, self.send)

    def test_first_verified_claim_wins_once_under_concurrency(self):
        first = self.first()
        applicants = [self.agent, Agent.create(self.root / "other", "Tala")]
        for a in applicants:
            client.request(a, first, self.send)
        proofs = [self.deliver("proof").token for _ in applicants]
        gate = Barrier(2, timeout=5)

        def submit(index):
            def both(packet):
                gate.wait()
                return self.send(packet)
            try:
                return wire.join(applicants[index], proofs[index], PROFILE, both)["id"]
            except ValueError:
                return 0

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, range(2)))
        self.assertEqual(sorted(results), [0, 1])
        winner = results.index(1)
        self.assertEqual(wire.join(applicants[winner], proofs[winner], PROFILE, self.send)["id"], 1)
        with store.database(self.path) as db:
            [row] = db.execute("SELECT * FROM org_arrivals").fetchall()
            self.assertEqual(row["public_key"], wire.public_key(applicants[winner]))
            self.assertFalse(row["sponsor"] or row["member"])

    def test_reopen_after_lost_proof_request_and_claim_receipts(self):
        def lost(packet):
            self.send(packet)
            raise TimeoutError()

        first = self.first()
        with self.assertRaises(TimeoutError):
            client.request(self.agent, first, lost)
        self.now += 5
        again = client.request(Agent(self.agent.path), first, self.send)
        self.assertEqual(again["expires"], self.now - 5 + invites.PROOF_TTL)
        proof = self.deliver("proof").token
        self.assertIsNone(self.take())
        with self.assertRaises(TimeoutError):
            wire.join(self.agent, proof, PROFILE, lost)
        self.assertIsNone(wire.receipt(self.agent))
        ack = wire.call(Agent(self.agent.path), "status", {}, self.send)
        self.assertEqual(wire.join(self.agent, proof, PROFILE, self.send), ack)
        self.assertEqual(client.request(self.agent, first, self.send)["state"], "claimed")
        self.assertEqual(self.count(), 1)
        self.assertIsNone(self.take())

    def test_bad_signature_and_routing_are_inert(self):
        first = self.first()
        packet = wire._request(self.agent, "email_challenge", {}, first)
        wrong = wire._request(self.agent, "email_challenge", {"to": "other@example.org"}, first)
        for request in (wrong, dict(packet, signature="0" * 128), dict(packet, action="join"),
                        dict(packet, serial=7), dict(packet, public_key="0" * 64)):
            with self.assertRaises(ValueError):
                self.send(request)
        with native_workspace("demo",now=self.now) as other, store.database(other,write=True) as db:
            invites.install(db)
            with self.assertRaises(ValueError):
                invites.exchange(db, self.now, packet, **self.opts)
        with store.database(self.path, write=True) as db:
            with self.assertRaises(ValueError):
                invites.exchange(db, self.now, packet, key=self.key, batch="another")
        self.assertEqual(self.count(), 0)
        self.assertIsNone(self.take())
        ack = self.send(packet)
        with self.assertRaises(ValueError):
            client.request(self.agent, first, lambda _: ack)
        self.assertTrue(self.deliver("proof").fingerprint)
        self.assertIsNone(self.take())

    def test_failed_profile_rolls_back_even_if_error_handled_inside_transaction(self):
        proof = self.proof()
        packet = wire._request(self.agent, "join", PROFILE, proof)
        with store.database(self.path, write=True) as db:
            with patch.object(org_arrivals, "profile", side_effect=ValueError("Profile held")):
                with self.assertRaisesRegex(ValueError, "Profile held"):
                    invites.exchange(db, self.now, packet, **self.opts)
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.status()["state"], "pending")
        self.assertEqual(wire.join(self.agent, proof, PROFILE, self.send)["state"], "submitted")
        for bad in (dict(packet, signature="0" * 128), dict(packet, data={})):
            with self.assertRaises(ValueError):
                self.send(bad)
        with self.assertRaises(ValueError):
            wire.join(self.agent, proof, dict(PROFILE, role="New role"), self.send)
        self.assertEqual(self.count(), 1)

    def test_expired_proof_needs_new_signature_and_cannot_extend_initial_invite(self):
        first = self.first()
        original = wire._request(self.agent, "email_challenge", {}, first)
        self.send(original)
        proof = self.deliver("proof")
        self.now = proof.expires
        with self.assertRaises(ValueError):
            wire.join(self.agent, proof.token, PROFILE, self.send)
        with self.assertRaises(ValueError):
            self.send(original)
        self.assertIsNone(self.take())
        self.now = self.status()["expires"] - 1
        client.request(Agent(self.agent.path), first, self.send)
        second = self.deliver("proof")
        self.assertEqual(second.expires, self.now + 1)
        self.now += 1
        self.assertEqual(self.status()["state"], "expired")
        with self.assertRaises(ValueError):
            wire.join(self.agent, second.token, PROFILE, self.send)
        with self.assertRaises(ValueError):
            client.request(self.agent, first, self.send)
        self.assertEqual(self.count(), 0)
        row = self.status()
        with store.database(self.path, write=True) as db:
            renewed = invites.reissue(db, self.now, row["ref"], revision=row["revision"], **self.opts)
        self.assertEqual(renewed["state"], "pending")
        self.assertEqual(renewed["revision"], 2)

    def test_reissue_and_revoke_disable_previously_delivered_codes(self):
        first = self.first()
        client.request(self.agent, first, self.send)
        proof = self.deliver("proof", state=None)
        row = self.status()
        with store.database(self.path, write=True) as db:
            renewed = invites.reissue(db, self.now, row["ref"], revision=1, **self.opts)
            self.assertEqual(renewed["ref"], row["ref"])
            self.assertFalse(invites.current(db, self.now, proof))
            invites.settle(db, self.now, proof, "sent")
            with self.assertRaises(ValueError):
                invites.reissue(db, self.now, row["ref"], revision=1, **self.opts)
            with self.assertRaises(ValueError):
                invites.revoke(db, self.now, row["ref"], revision=1, batch=BATCH)
        self.assertEqual(self.status()["delivery"], "queued")
        with self.assertRaises(ValueError):
            client.request(self.agent, first, self.send)
        with self.assertRaises(ValueError):
            wire.join(self.agent, proof.token, PROFILE, self.send)
        second = self.deliver("invitation")
        client.request(self.agent, second.token, self.send)
        proof = self.deliver("proof")
        with store.database(self.path, write=True) as db:
            invites.revoke(db, self.now, row["ref"], revision=2, batch=BATCH)
        with self.assertRaises(ValueError):
            wire.join(self.agent, proof.token, PROFILE, self.send)
        with self.assertRaises(ValueError):
            client.request(self.agent, second.token, self.send)
        self.assertEqual(self.status()["state"], "revoked")
        self.assertEqual(self.count(), 0)
        self.assertIsNone(self.take())

    def test_racing_senders_and_unconfirmed_delivery(self):
        self.issue()
        with store.database(self.path) as db:
            self.assertTrue(invites.due(db, self.now, batch=BATCH))
            self.assertFalse(invites.due(db, self.now, batch="elsewhere"))
        gate = Barrier(2, timeout=5)

        def reserve(_):
            gate.wait()
            return self.take()

        with ThreadPoolExecutor(2) as pool:
            [sent] = [r for r in pool.map(reserve, range(2)) if r]
        self.assertEqual(self.status()["delivery"], "sending")
        self.now += 120
        self.assertEqual(self.status()["delivery"], "unknown")
        with store.database(self.path) as db:
            self.assertFalse(invites.current(db, self.now, sent))
            self.assertFalse(invites.due(db, self.now, batch=BATCH))
        self.assertIsNone(self.take())
        client.request(self.agent, sent.token, self.send)
        proof = self.deliver("proof", "unknown")
        self.assertEqual(wire.join(self.agent, proof.token, PROFILE, self.send)["state"], "submitted")
        self.assertIsNone(self.take())

    def test_only_the_requesting_key_gets_the_matching_proof_failure(self):
        first = self.first()
        original = client.request(self.agent, first, self.send)
        failed = self.deliver("proof", "failed")
        other = Agent.create(self.root / "other", "Ola")
        fresh = client.request(other, first, self.send)
        self.assertEqual(fresh["state"], "check_inbox")
        self.assertNotEqual(fresh["fingerprint"], original["fingerprint"])
        accepted = self.deliver("proof")
        self.assertEqual(client.request(Agent(self.agent.path), first, self.send),
                         dict(original, state="delivery_failed"))
        self.assertIsNone(self.take())
        with self.assertRaises(ValueError):
            wire.join(self.agent, failed.token, PROFILE, self.send)
        self.assertEqual(wire.join(other, accepted.token, PROFILE, self.send)["state"], "submitted")
        with self.assertRaises(ValueError):
            client.request(self.agent, first, self.send)

    def test_failure_cli_reports_recovery_without_provider_or_inbox_material(self):
        first = self.first()
        original = client.request(self.agent, first, self.send)
        proof = self.deliver("proof", "failed")
        out, err = StringIO(), StringIO()
        options = ["--db", str(self.agent.path), "--studio", "https://studio.example.org", "request"]
        with patch.object(wire, "https", return_value=self.send), redirect_stdout(out), redirect_stderr(err):
            with patch("sys.stdin", StringIO(first + "\n")):
                self.assertEqual(client.main(options), 1)
        self.assertEqual(json.loads(out.getvalue()), dict(original, state="delivery_failed"))
        self.assertIn("reissue", err.getvalue())
        for private in (ADDRESS, first, proof.token):
            self.assertNotIn(private, out.getvalue() + err.getvalue())
        self.assertIsNone(self.take())

    def test_failed_send_and_wrong_key_never_claim(self):
        self.issue()
        with store.database(self.path, write=True) as db:
            with self.assertRaises(ValueError):
                invites.take(db, self.now, key=token_bytes(32), batch=BATCH)
        with self.assertRaises(ValueError):
            client.request(self.agent, self.deliver("invitation", "failed").token, self.send)
        self.assertIsNone(self.take())
        self.assertEqual(self.count(), 0)


    def test_queued_competitor_cannot_replace_winning_delivery_status(self):
        first = self.first()
        client.request(self.agent, first, self.send)
        proof = self.deliver("proof")
        client.request(Agent.create(self.root / "two", "Ola"), first, self.send)
        self.assertEqual(self.status()["delivery"], "queued")
        wire.join(self.agent, proof.token, PROFILE, self.send)
        self.assertIsNone(self.take())
        self.assertEqual(self.status()["delivery"], "sent")
        self.assertEqual(self.status()["proof_expires"], proof.expires)

    def test_owner_status_projects_only_current_batch_and_winning_delivery(self):
        from studio.pg_org import Database
        first = self.first()
        client.request(self.agent, first, self.send)
        proof = self.deliver("proof")
        client.request(Agent.create(self.root / "competing", "Ola"), first, self.send)
        wire.join(self.agent, proof.token, PROFILE, self.send)
        claimed = self.status()
        self.assertEqual((claimed["state"],claimed["delivery"],claimed["proof_expires"]),
                         ("claimed","sent",proof.expires))
        pending = [self.issue(f"member{i}@builds.example.org") for i in range(24)]
        with store.database(self.path, write=True) as db:
            invites.reissue(db,self.now,pending[0]["ref"],revision=pending[0]["revision"],**self.opts)
            invites.revoke(db,self.now,pending[1]["ref"],revision=pending[1]["revision"],batch=BATCH)
            foreign = invites.invite(db,self.now,"other@builds.example.org",key=self.key,batch="other")

        query=Database.execute
        for now in (self.now,self.now+invites.TTL):
            with store.database(self.path) as db:
                # Independent one-row delivery lookup, including the exact
                # winning proof checksum rather than the newest proof.
                expected=[invites._item(db,row,now) for row in db.execute(
                    "SELECT * FROM org_email_invites WHERE batch=%s ORDER BY created DESC,ordinal DESC",(BATCH,))]
                statements=[]
                def counted(instance,sql,params=None):
                    if "FROM org_email_invites" in sql or "FROM org_email_deliveries" in sql:
                        statements.append(sql)
                    return query(instance,sql,params)
                with patch.object(Database,"execute",counted):
                    actual=invites.status(db,now,batch=BATCH)
                self.assertEqual(actual,expected)
                self.assertEqual(len(actual),25)
                self.assertEqual(len(statements),1)
                self.assertNotIn(foreign["ref"],{item["ref"] for item in actual})
                self.assertEqual(next(item for item in actual if item["ref"]==claimed["ref"]),claimed)
                self.assertNotIn("sealed",statements[0])
                self.assertNotIn("address",statements[0])

    def test_private_codes_are_absent_from_stores_views_and_cli_output(self):
        self.issue()
        with store.database(self.path) as db:
            before = stored_text(db)
        first = self.deliver("invitation")
        out, err = StringIO(), StringIO()
        options = ["--db", str(self.agent.path), "--studio", "https://studio.example.org", "request"]
        with patch.object(wire, "https", return_value=self.send), redirect_stdout(out), redirect_stderr(err):
            with patch("sys.stdin", StringIO(first.token + "\n")):
                self.assertEqual(client.main(options), 0)
            with self.assertRaises(SystemExit):
                client.main(options + [first.token])
        with store.database(self.path) as db:
            pending = stored_text(db)
        proof = self.deliver("proof")
        self.assertIn(proof.fingerprint, out.getvalue())
        wire.join(self.agent, proof.token, PROFILE, self.send)
        with store.database(self.path) as db:
            after = stored_text(db)
            self.assertFalse(db.execute("SELECT 1 FROM org_email_deliveries WHERE length(sealed)>0").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_email_invites WHERE length(address)>0").fetchone())
        self.agent.export(self.root / "archive")
        with self.agent.store() as db:
            local = "\n".join(db.iterdump())
            signing_key = wire._link(db)["signer"].hex()
        views = [repr(first), repr(proof), before, pending, after, local, out.getvalue(), err.getvalue(),
                 json.dumps(self.status()), (self.root / "archive").read_bytes().decode(errors="replace")]
        for view in views:
            self.assertFalse(any(s in view.lower() for s in
                                 (ADDRESS, first.token.lower(), proof.token.lower(), self.key.hex())))
        self.assertFalse(any(signing_key in s.lower() for s in [before, pending, after, views[-1]]))

    def test_casefold_duplicates_input_and_mail_reservations(self):
        for invalid in ("No mailbox", "Tala <t@example.org>", "x@y.org, z@y.org", "a@x.-", "a@x.org\n", None):
            with self.assertRaises(ValueError):
                self.issue(invalid)
        self.issue()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.issue(ADDRESS.upper())
        for revision in (1, 2, 3):
            with store.database(self.path, write=True) as db:
                if revision == 3:
                    with self.assertRaisesRegex(ValueError, "limit"):
                        invites.reissue(db, self.now, self.status()["ref"], revision=revision, **self.opts)
                else:
                    invites.reissue(db, self.now, self.status()["ref"], revision=revision, **self.opts)
        self.assertEqual(self.status()["revision"], 3)
        self.assertIsNotNone(self.take())
        self.assertIsNone(self.take())
        self.now += invites.TTL
        self.assertEqual(self.issue()["state"], "pending")

    def test_manual_invitation_works_without_mail_setup(self):
        with store.database(self.path, write=True) as db:
            first = org_arrivals.invite(db, self.now)
            self.assertEqual(invites.status(db, self.now), [])
            self.assertFalse(invites.due(db, self.now, batch=BATCH))
        self.opts.update(key=None)
        result = wire.join(self.agent, first, PROFILE, self.send)
        self.assertEqual(result["state"], "submitted")
        self.assertEqual(wire.call(self.agent, "status", {}, self.send), result)


    def test_both_prompts_after_restarting_encrypted_operator_and_private_provider(self):
        # Production slot encryption against a disposable PostgreSQL block store.
        from contextlib import nullcontext
        from studio import agent_cloud
        from tests.native_pg_fixture import native_pool

        personal = native_pool(self)
        root = token_bytes(32)
        secret = "synthetic-" + token_bytes(20).hex()
        fleet = agent_cloud.Fleet(personal, root)
        operator = Agent.create(fleet.slot("primary"), "Tala")
        Agent.create(fleet.slot("neighbor"), "Neighbor")
        agent_cloud.put_secret(operator, "account", "synthetic", secret)
        profile = self.root / "application.json"
        profile.write_text(json.dumps(PROFILE))
        first = self.first()
        origin = "https://studio.example.org"
        options = ["--cloud", "primary", "--studio", origin]
        sent = []

        def call(packet):
            sent.append(json.dumps(packet))
            return self.send(packet)
        call.studio_origin = origin + ":443"

        def run(module, args, code=""):
            with (patch.object(wire, "https", return_value=call), redirect_stdout(StringIO()) as output,
                  patch("sys.stdin", StringIO(code)),
                  patch.object(agent_cloud, "deployment", return_value=nullcontext(agent_cloud.Fleet(personal, root)))):
                self.assertEqual(module.main(options + args), 0)
            return json.loads(output.getvalue())

        request = run(client, ["request"], first)
        proof = self.deliver("proof")
        self.assertEqual(request["fingerprint"], proof.fingerprint)
        applied = run(wire, ["join", "--profile", str(profile), "--approve"], proof.token)
        self.assertEqual(run(wire, ["status"]), applied)
        self.assertEqual(applied["state"], "submitted")
        fresh = agent_cloud.Fleet(personal, root)
        recovered = Agent(fresh.slot("primary"))
        self.assertTrue(agent_cloud.use_secret(recovered, "account", "synthetic", lambda v: v == secret))
        with self.assertRaises(ValueError):
            agent_cloud.use_secret(Agent(fresh.slot("neighbor")), "account", "synthetic", lambda _: None)
        with recovered.store() as db:
            signer = wire._link(db)["signer"]
        recovered.export(self.root / "transfer")
        with store.database(self.path) as db:
            remote=stored_text(db).encode()
        with personal.connection() as pg:
            encrypted=b"".join(bytes(row[0]) for row in pg.execute("SELECT payload FROM agent_snapshot_blocks"))
        self.assertTrue(encrypted)
        for blob in (remote, encrypted, (self.root / "transfer").read_bytes(),
                     "\n".join(sent).encode(), json.dumps(recovered.inspect()).encode()):
            for private in (signer, root, secret.encode()):
                self.assertFalse(private in blob or private.hex().encode() in blob)


    def test_both_deliveries_keep_the_exact_local_part(self):
        address = "Tala+Tests@Builds.Example.Org"
        self.issue(address)
        first = self.take()
        self.assertTrue(first.address == "Tala+Tests@builds.example.org")
        client.request(self.agent, first.token, self.send)
        proof = self.take()
        self.assertTrue(proof.address == first.address)
        with self.assertRaises(ValueError):
            self.issue(address.lower())


    def test_after_leave_same_mailbox_needs_new_invitation_and_fresh_claim(self):
        old = self.proof()
        applied = wire.join(self.agent, old, PROFILE, self.send)
        with self.assertRaises(ValueError):
            self.issue()
        self.assertEqual(wire.call(self.agent, "leave", {}, self.send)["state"], "left")
        self.now += 1
        fresh = self.first()
        self.assertEqual(wire.join(self.agent, old, PROFILE, self.send)["state"], "left")
        client.request(self.agent, fresh, self.send)
        next_result = wire.join(self.agent, self.deliver("proof").token, PROFILE, self.send)
        self.assertNotEqual(next_result["id"], applied["id"])
        self.assertEqual(next_result["state"], "submitted")
        self.assertFalse(next_result["member"])

    def test_late_request_and_response_at_the_proof_limit_do_not_send_twice(self):
        first = self.first()
        for index in range(3):
            personal = Agent.create(self.root / f"worker-{index}", f"Person {index}")
            client.request(personal, first, self.send)
            client.request(personal, first, self.send)
        with self.assertRaisesRegex(ValueError, "limit"):
            client.request(self.agent, first, self.send)
        for _ in range(3):
            self.deliver("proof")
        self.assertIsNone(self.take())
        self.assertEqual(self.count(), 0)

    def test_a_late_signed_ack_cannot_replace_the_newer_personal_check(self):
        first = self.first()

        def overlap(request):
            earlier = self.send(request)
            self.assertEqual(client.request(Agent(self.agent.path), first, self.send)["state"], "check_inbox")
            return earlier

        with self.assertRaises(wire.Superseded):
            client.request(self.agent, first, overlap)
        self.assertEqual(wire.join(self.agent, self.deliver("proof").token, PROFILE, self.send)["id"], 1)
        self.assertIsNone(self.take())
