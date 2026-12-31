"""An ordinary independent coordinator invites independent workers. No live delivery."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival as wire, agent_email_invite as proof
from studio import cloud_email_invites as smtp, org_arrivals, org_email_invites as email, org_formation
from studio.agent import Agent
from tests import test_peer_placement as teams
from tests.native_pg_metrics import measure_reads,index_exists
from tests.native_signed_checks import stored_text
from tests.test_agent_arrival import PROFILE
from tests.test_cloud_email_invites import ADDRESS, ENV


NOTE = "Évaluer le guide de démarrage. 欢迎加入。"
KEY = bytes(32)
_PG_URL = os.getenv("STUDIO_TEST_PG_URL")


class Recruitment(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, dict(ENV,STUDIO_TEST_PG_URL=_PG_URL), clear=True))
        self.enterContext(patch.object(smtp.smtplib, "SMTP_SSL", side_effect=AssertionError("Offline only")))
        self.t = t = teams.Placement()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.service.config.encryption = "A"*43
        self.agent = Agent.create(t.root/"independent", PROFILE["name"])
        self.grant = t.preview()["grant"]
        self.options = dict(action="options", grant=self.grant)
        self.private = dict(action="private", operation="worker-onboard", grant=self.grant,
                            identity=self.agent.identity, public_key=wire.public_key(self.agent))
        self.mail = dict(action="email", operation="inbox-onboard", grant=self.grant, email=ADDRESS, note=NOTE)

    def recruit(self, data, *, actor=None, transport=None):
        founder = actor or Agent(self.t.agent.path)
        return wire.call(founder, "recruit", data, transport or self.t.exchange)["result"]

    def lose(self, packet):
        self.t.exchange(packet)
        raise TimeoutError

    def take(self, settle=True):
        with self.t.db() as db:
            item = email.take(db, self.t.now, batch=self.t.batch, key=KEY)
            self.assertIsNotNone(item)
            self.assertTrue(email.current(db, self.t.now, item))
            if settle:
                self.assertTrue(email.settle(db, self.t.now, item, "sent"))
            return item

    def join(self, token, agent=None):
        return wire.join(agent or Agent(self.agent.path), token, PROFILE, self.t.exchange)

    def test_private_lost_ack_rotates_only_same_bound_generation_until_join_then_reports_progress(self):
        self.assertRaises(TimeoutError, self.recruit, self.private, transport=self.lose)
        first = self.recruit(self.private)["invitation"]
        self.t.now += 5
        fresh = self.recruit(self.private)["invitation"]
        self.assertNotEqual(first, fresh)
        self.assertEqual(wire._destination(first), wire._destination(fresh))
        self.assertRaises(ValueError, self.join, first)
        sibling = Agent.create(self.t.root/"other", "Other")
        self.assertRaises(ValueError, self.join, fresh, sibling)
        self.assertRaises(TimeoutError, wire.join, self.agent, fresh, PROFILE, self.lose)
        self.assertEqual(self.recruit(self.private), {"state":"submitted"})
        self.assertEqual(self.join(fresh)["state"], "submitted")
        self.t.call(self.t.decision())
        self.assertEqual(self.recruit(self.private), {"state":"placed"})
        self.assertEqual(wire.call(self.agent, "leave", {}, self.t.exchange)["state"], "left")
        self.assertEqual(self.recruit(self.private), {"state":"left"})
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0], 2)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_receipts WHERE action='recruit'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            retained=stored_text(db)
            for value in (first, fresh, self.private["operation"]):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)

    def test_issuer_signature_and_exact_fields_before_disclosure_or_writes(self):
        actor = self.t.submit("Independent Peer")
        self.assertRaises(ValueError, self.recruit, self.options, actor=actor)
        self.t.call(self.t.decision())
        for payload in (self.private, self.options, self.mail):
            self.assertRaises(ValueError, self.recruit, payload, actor=actor)
        request = wire._request(self.t.agent, "recruit", self.private, "")
        request["data"]["identity"] = actor.identity
        self.assertRaises(ValueError, self.t.exchange, request)
        for fields in (dict(identity="", public_key=""), dict(public_key=""), dict(identity="missing"),
                       dict(sponsor="manager"), dict(operation=""), dict(grant="old")):
            self.assertRaises(ValueError, self.recruit, dict(self.private, **fields))
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0], 2)
            db.execute("UPDATE org_control SET staffing=0")
        self.assertRaises(ValueError, self.recruit, self.options)
        self.assertRaises(ValueError, self.recruit, self.private)
        self.assertRaises(ValueError, self.recruit, self.mail)

    def test_operation_is_bound_to_one_payload_and_child(self):
        result = self.recruit(self.private)
        for request in (dict(self.private, identity="a"*32), dict(self.private, public_key="a"*64),
                        dict(self.private, operation="separate"), dict(self.mail, operation=self.private["operation"])):
            self.assertRaises(ValueError, self.recruit, request)
        self.assertEqual(self.join(result["invitation"])["state"], "submitted")

    def test_recruitment_issuer_checks_only_the_current_lineage(self):
        self._bounded_issuer()


    def _bounded_issuer(self):
        from studio import org_peer_access, org_recruitment, org_store
        t=self.t
        token=self.recruit(self.private)["invitation"]
        reference=wire._destination(token)[1]
        expected=wire.welcome(self.agent,token,t.exchange)
        self.assertEqual(expected["state"],"invited")
        before=self.recruit(self.options)

        def measure():
            with org_store.database(t.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                row=db.execute("SELECT * FROM org_arrivals WHERE member='coordinator'").fetchone()
                broad=org_peer_access.Scope(db,t.now,row["member"])
                with measure_reads() as work:
                    self.assertEqual(org_recruitment._authority(db,t.now,row,self.grant),len(broad._members))
                    self.assertTrue(org_recruitment.current(db,t.now,reference))
                self.assertEqual(broad.grant,self.grant)
                return work.blocks
        baseline=measure()
        n=12000
        with t.db() as db:
            db.executemany("""INSERT INTO org_members(id,parent_id,sector,rank,name,role,region,
                    personality,interests,active,created_at,retired_at)
                VALUES(%s,'coordinator','studio','staff',%s,'Former role','Global','','',0,1,2)""",
                ((f"archive-{i}",f"Former member {i}") for i in range(n)))
            db.executemany("""INSERT INTO org_arrivals(batch,state,member,reference,invite_hash,expires)
                VALUES(%s,'left',%s,%s,%s,1)""",((t.batch,f"archive-{i}",f"prior-{i}","old") for i in range(n)))
            db.executemany("INSERT INTO org_peer_positions VALUES(%s,1)",((f"archive-{i}",) for i in range(n)))
            db.executemany("INSERT INTO org_reading(member_id) VALUES(%s)",((f"archive-{i}",) for i in range(n)))
        self.assertLessEqual(measure(),baseline+20)
        self.assertEqual(wire.welcome(self.agent,token,t.exchange),expected)
        self.assertEqual(self.recruit(self.options),before)
        with t.db() as db:
            db.execute("DROP INDEX org_active_role")
        self.assertEqual(wire.welcome(self.agent,token,t.exchange),expected)
        self.assertEqual(self.recruit(self.options),before)
        with org_store.database(t.path) as db:
            self.assertFalse(index_exists(db,"org_active_role"))
        t.share(False)
        self.assertEqual(wire.welcome(self.agent,token,t.exchange)["state"],"expired")
        self.assertRaises(ValueError,self.join,token)
        t.share(True)
        self.assertRaises(ValueError,self.recruit,self.private)
        with t.db() as db:
            db.execute("CREATE INDEX IF NOT EXISTS org_active_role ON org_members(sector,rank) WHERE active=1")
        fresh=dict(self.private,grant=t.preview()["grant"],operation="fresh-worker")
        token=self.recruit(fresh)["invitation"]
        self.assertEqual(self.join(token)["state"],"submitted")
        self.assertEqual(t.call(t.decision())["placed"],1)
        self.assertEqual(self.recruit(fresh),{"state":"placed"})
        self.assertEqual(wire.call(self.agent,"leave",{},t.exchange)["state"],"left")
        self.assertEqual(self.recruit(fresh),{"state":"left"})

    def test_private_expiry_is_not_renewed_on_retry(self):
        self.recruit(self.private)
        self.t.now += org_arrivals.TTL - 1
        token = self.recruit(self.private)["invitation"]
        self.t.now += 1
        self.assertRaises(ValueError, self.recruit, self.private)
        self.assertRaises(ValueError, self.join, token)
        new = self.recruit(dict(self.private, operation="renew"))["invitation"]
        self.assertNotEqual(wire._destination(token), wire._destination(new))
        self.assertRaises(ValueError, self.recruit, self.private)
        self.assertEqual(self.join(new)["state"], "submitted")

    def test_shared_work_restart_invalidates_old_private_and_its_receipt(self):
        old = self.recruit(self.private)["invitation"]
        self.t.share(False)
        self.assertRaises(ValueError, self.join, old)
        self.t.share(True)
        self.assertRaises(ValueError, self.join, old)
        self.assertRaises(ValueError, self.recruit, self.private)
        payload = dict(self.private, grant=self.t.preview()["grant"])
        self.assertRaises(ValueError, self.recruit, payload)
        fresh = self.recruit(dict(payload, operation="renew"))["invitation"]
        self.assertRaises(ValueError, self.join, old)
        self.assertEqual(self.join(fresh)["state"], "submitted")

    def test_staffing_revocation_holds_pending_claim_but_does_not_retract_submitted_application(self):
        token = self.recruit(self.private)["invitation"]
        peer = self.t.submit("Another")
        with self.t.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
            db.execute("UPDATE org_control SET staffing=1")
        self.assertRaises(ValueError, self.join, token)
        self.assertRaises(ValueError, self.recruit, self.private)
        self.assertEqual(wire.call(peer, "status", {}, self.t.exchange)["state"], "submitted")

    def test_lapsed_delegation_does_not_block_explicit_owner_invitation(self):
        old = self.recruit(self.private)["invitation"]
        with self.t.db() as db:
            token = org_arrivals.invite(db, self.t.now, batch=self.t.batch)
        self.assertRaises(ValueError, self.join, token)
        self.t.share(False)
        self.assertEqual(self.join(token)["state"], "submitted")
        self.assertRaises(ValueError, self.join, old)

    def test_private_retry_cannot_take_over_an_owner_reservation(self):
        with self.t.db() as db:
            token = org_arrivals.invite(db, self.t.now, batch=self.t.batch,
                                        identity=self.agent.identity, public_key=wire.public_key(self.agent))
        self.assertRaises(ValueError, self.recruit, self.private)
        self.t.share(False)
        self.assertEqual(self.join(token)["state"], "submitted")

    def test_options_count_owner_and_delegated_pending_then_each_application_or_seat_once(self):
        def capacity():
            options = self.recruit(self.options)
            self.assertRegex(options.pop("plan"), r"^[0-9a-f]{64}$")
            self.assertEqual(options.pop("departments"), [])
            return options
        self.assertEqual(capacity(), dict(private=True, email=True, active=1, pending=0))
        with self.t.db() as db:
            org_arrivals.invite(db, self.t.now, batch=self.t.batch)
        self.recruit(self.private)
        self.recruit(self.mail)
        self.assertEqual(self.recruit(self.options)["pending"], 3)
        self.recruit(dict(self.mail, email="more@example.invalid", operation="another"))
        self.assertEqual(self.recruit(self.options)["pending"], 4)
        self.join(self.recruit(self.private)["invitation"])
        self.assertEqual(self.recruit(self.options)["pending"], 4)
        self.t.call(self.t.decision())
        self.assertEqual(capacity(), dict(private=True, email=True, active=2, pending=3))
        self.t.now += org_arrivals.TTL
        self.assertEqual(self.recruit(self.options)["pending"], 0)

    def test_signed_plan_replay_and_conflict_do_not_overwrite_a_newer_department(self):
        old = self.recruit(self.options)
        rows = [dict(name="Fact checking", purpose="Check public statements against source data.")]
        request = dict(action="plan", grant=self.grant, operation="plan-1", plan=old["plan"], departments=rows)
        self.assertRaises(TimeoutError, self.recruit, request, transport=self.lose)
        current = self.recruit(self.options)
        self.assertNotEqual(old["plan"], current["plan"])
        self.assertEqual(current["departments"], rows)
        self.assertEqual(current["active"], 1)
        self.assertEqual(self.t.preview()["packet"]["rules"]["planned_departments"], rows)
        self.assertRaises(ValueError, self.recruit, dict(request, departments=[]))
        clear = dict(request, operation="plan-2", departments=[])
        self.assertRaises(ValueError, self.recruit, clear)
        self.assertEqual(self.recruit(dict(clear, plan=current["plan"])), {"state":"planned"})
        self.assertEqual(self.recruit(request), {"state":"planned"})
        self.assertEqual(self.recruit(self.options)["departments"], [])
        self.assertRaises(ValueError, self.recruit, dict(request, operation="plan-3"))
        with self.t.db() as db:
            receipts = str(list(map(tuple, db.execute("SELECT * FROM org_recruitment"))))
            self.assertNotIn(rows[0]["name"], receipts)
            self.assertNotIn(rows[0]["purpose"], receipts)

    def test_signed_plan_cannot_delegate_permissions_or_accept_invalid_departments(self):
        peer = self.t.submit("Another")
        self.t.call(self.t.decision())
        current = self.recruit(self.options)
        row = dict(name="Build tools", purpose="Maintain reproducible builds.")
        request = dict(action="plan", grant=self.grant, operation="test", plan=current["plan"], departments=[row])
        self.assertRaises(ValueError, self.recruit, request, actor=peer)
        for rows in ([row, row], [dict(row, name="Studio")], [dict(row, grant="funding")], "invalid"):
            self.assertRaises(ValueError, self.recruit, dict(request, departments=rows))
        self.assertEqual(self.recruit(self.options), current)
        self.t.share(False)
        self.assertRaises(ValueError, self.recruit, request)

    def test_email_retry_is_one_sealed_request_then_existing_inbox_proof_pins_agent(self):
        self.assertRaises(TimeoutError, self.recruit, self.mail, transport=self.lose)
        result = self.recruit(self.mail)
        self.assertEqual(set(result), {"state", "ref"})
        self.assertEqual(result["state"], "queued")
        for fields in (dict(note="Different"), dict(email="other@example.invalid")):
            self.assertRaises(ValueError, self.recruit, dict(self.mail, **fields))
        first = self.take()
        self.assertEqual((first.ref, first.note, first.address), (result["ref"], NOTE, ADDRESS))
        self.assertRaises(ValueError, self.join, first.token)
        self.assertEqual(proof.request(self.agent, first.token, self.t.exchange)["state"], "check_inbox")
        second = self.take()
        sibling = Agent.create(self.t.root/"other", "Other")
        self.assertRaises(ValueError, self.join, second.token, sibling)
        self.assertEqual(self.join(second.token)["state"], "submitted")
        self.assertEqual(self.recruit(self.mail), result)
        self.assertEqual(self.recruit(self.options)["pending"], 1)
        signed = wire.call(self.agent, "status", {}, self.t.exchange)
        self.assertEqual(signed["result"]["orientation"]["note"], NOTE)
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_email_deliveries").fetchone()[0], 2)
            self.assertFalse(db.execute("SELECT 1 FROM org_arrival_receipts").fetchone())
            retained=stored_text(db)
            for value in (NOTE, ADDRESS, first.token, second.token, self.mail["operation"]):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)

    def test_email_uses_existing_validation_and_sender_requirement(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(self.recruit(self.options)["email"])
            self.assertRaises(ValueError, self.recruit, self.mail)
            self.assertEqual(self.recruit(self.private)["state"], "invited")
        with patch.object(self.t.service.config, "encryption", ""):
            self.assertFalse(self.recruit(self.options)["email"])
            self.assertRaises(ValueError, self.recruit, self.mail)
            self.assertEqual(self.recruit(self.private)["state"], "invited")
        for fields in (dict(note="n"*241), dict(note="See https://example.invalid"), dict(note="two\nlines"),
                       dict(email="missing"), dict(to=ADDRESS)):
            self.assertRaises(ValueError, self.recruit, dict(self.mail, **fields))
        self.recruit(dict(self.mail, note="é"*240))
        self.assertEqual(self.take().note, "é"*240)

    def test_revoked_queued_email_does_not_starve_owner_delivery_or_revive_on_reopen(self):
        from studio import org_recruitment, org_store
        from tests.native_pg_metrics import trace_statements
        t = self.t
        refs = [self.recruit(self.mail)["ref"]]
        # These are actual signed delegated enrollments with fictional
        # destinations, below the existing daily invitation limit.
        for i in range(59):
            refs.append(self.recruit(dict(self.mail, operation=f"queued-{i}",
                email=f"queued-{i}@example.invalid"))["ref"])
        self.assertEqual(len(set(refs)),60)
        with t.db() as db:
            owner=email.invite(db,t.now,"owner@example.invalid",batch=t.batch,key=KEY)["ref"]
            references=dict(db.execute("SELECT ref,reference FROM org_email_invites"))
            self.assertEqual(email._next(db,t.now,t.batch)["ref"],refs[0])
        t.share(False)

        def due(expected):
            with org_store.database(t.path) as db:
                self.assertTrue(db.repeatable_snapshot)
                with measure_reads() as work:
                    self.assertEqual(email.due(db,t.now,batch=t.batch),expected)
                self.assertEqual(sum(q.startswith("SELECT * FROM org_arrivals WHERE id=")
                                     for q in work.statements),1)
                self.assertLessEqual(len(work.statements),90)
        due(True)
        with org_store.database(t.path,write=True,scoped=True) as db:
            # Nonexclusive writers retain the original per-candidate check.
            self.assertTrue(db.scoped)
            with trace_statements() as queries:
                self.assertTrue(email.due(db,t.now,batch=t.batch))
            self.assertEqual(sum(q.startswith("SELECT * FROM org_arrivals WHERE id=")
                                 for q in queries),len(refs))
        self.assertEqual(self.take().address,"owner@example.invalid")
        t.share(True)
        due(False)

        renewed=self.recruit(dict(self.mail,operation="renew",grant=t.preview()["grant"]))["ref"]
        with org_store.database(t.path) as db:
            reference=db.execute("SELECT reference FROM org_email_invites WHERE ref=%s",(renewed,)).fetchone()[0]
            # The same issuer's revoked and fresh grant must never share a
            # verdict; owner invitations have no delegated binding at all.
            for order in ((references[refs[0]],reference,references[owner]),
                          (reference,references[refs[0]],references[owner])):
                read=org_recruitment.queue_reader(db,t.now)
                expected=[r!=references[refs[0]] for r in order]
                self.assertEqual([org_recruitment.current(db,t.now,r) for r in order],expected)
                for _ in range(2):
                    self.assertEqual([read(r) for r in order],expected)
        self.assertEqual(self.take().address,ADDRESS)

    def test_revocation_after_reservation_stops_send_and_challenge(self):
        self.recruit(self.mail)
        item = self.take(settle=False)
        self.t.share(False)
        with self.t.db() as db:
            self.assertFalse(email.current(db, self.t.now, item))
        self.assertRaises(ValueError, proof.request, self.agent, item.token, self.t.exchange)

    def test_revocation_after_proof_stops_claim(self):
        self.recruit(self.mail)
        proof.request(self.agent, self.take().token, self.t.exchange)
        token = self.take().token
        self.t.share(False)
        self.t.share(True)
        self.assertRaises(ValueError, self.join, token)
        with self.t.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0], 1)


class RemoteHiring(TestCase):
    """A separate signed host is authorized only for individual queued operations."""
    def setUp(self):
        from tests import test_peer_hosts
        self.t = t = test_peer_hosts.Host()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.addCleanup(t.tearDown)
        self.methods = [dict(name="launch_workers", description="Set up requested profiles."),
                        dict(name="review", description="Review a summary.")]
        t.offer(methods=self.methods)
        self.child = Agent.create(t.f.root/"new", "Mika")
        self.person = dict(PROFILE, name="Mika", role="Documentation")
        self.child_key = dict(identity=self.child.identity, public_key=wire.public_key(self.child))

    def job(self, operation="launch", *, person=None, requester=None, method="launch_workers", args=None):
        requester = requester or self.t.manager
        server, = self.t.listed(requester)
        if args is None:
            args = dict(people=[person or self.person])
        receipt = self.t.request(requester, server, operation, method=method, arguments=args)
        return dict(host=server["host"], id=receipt["id"])

    def send(self, packet):
        from tests.test_cloud_email_invites import AGENT
        result = self.t.f.agent_http.post(AGENT, json=packet)
        self.assertNotIn(ADDRESS, result.text)
        if result.status_code in (403, 409):
            self.assertNotIn("join1_", result.text)
            raise ValueError("Not accepted")
        self.assertEqual(result.status_code, 200)
        if "join1_" in result.text:
            self.assertEqual(packet["data"]["action"], "fulfill")
            self.assertEqual(packet["identity"], self.t.agent.identity)
        return result.json()

    def ask(self, action, binding, *, actor=None, **fields):
        agent = actor or Agent(self.t.agent.path)
        return wire.call(agent, "recruit", dict(binding, action=action, **fields), self.send)["result"]

    def fulfill(self, binding, **fields):
        return self.ask("fulfill", binding, **dict(dict(self.child_key, index=0), **fields))

    def test_bound_private_profile_cold_retry_then_finish_before_join(self):
        job = self.job()
        self.assertEqual(self.ask("eligible", job), {"current": True})
        with self.t.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_recruitment").fetchone()[0],0)
        with self.assertRaises(ValueError):
            self.ask("eligible", job, actor=self.t.f.agent)
        first = self.fulfill(job)["invitation"]
        self.assertEqual(self.ask("eligible", job, mode="private", index=0), {"current": True})
        self.assertEqual(self.ask("eligible", job, mode="email", index=0), {"current": False})
        for fields in (dict(identity="0"*32), dict(public_key="1"*64), dict(email=ADDRESS)):
            self.assertRaises(ValueError, self.fulfill, job, **fields)
        self.assertRaises(ValueError, self.ask, "fulfill", job, index=0, email=ADDRESS)
        fresh = self.fulfill(job)["invitation"]
        self.assertEqual(wire._destination(first), wire._destination(fresh))
        self.t.call(self.t.reader, "host_finish", **job, state="succeeded", response={"started":1})
        self.assertRaises(ValueError, self.fulfill, job)
        self.assertRaises(ValueError, wire.join, self.child, first, self.person, self.t.f.send)
        different = dict(self.person, role="Change every role")
        self.assertRaises(ValueError, wire.join, self.child, fresh, different, self.t.f.send)
        joined = wire.join(self.child, fresh, self.person, self.t.f.send)
        self.assertEqual(joined["state"], "submitted")
        with self.t.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0], 3)
            retained=stored_text(db)
            self.assertNotIn(fresh,retained)
            self.assertNotIn(fresh.encode().hex(),retained)

    def test_email_fulfillment_uses_only_approved_profile_and_existing_inbox_proof(self):
        job = self.job()
        self.assertEqual(self.ask("eligible", job, mode="email"), {"current": True})
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(self.ask("eligible", job, mode="email"), {"current": False})
            self.assertEqual(self.ask("eligible", job, mode="private"), {"current": True})
        issued = self.ask("fulfill", job, index=0, email=ADDRESS)
        self.assertEqual(self.ask("fulfill", job, index=0, email=ADDRESS), issued)
        self.assertRaises(ValueError, self.ask, "fulfill", job, index=0, email="different@example.invalid")
        self.assertRaises(ValueError, self.ask, "fulfill", job, index=0, email=ADDRESS, note="Override")
        f = self.t.f
        first = f.code()
        challenge = proof.request(self.child, first, f.send)
        token = f.code(challenge["fingerprint"])
        self.assertRaises(ValueError, wire.join, self.child, token, PROFILE, f.send)
        self.assertEqual(wire.join(self.child, token, self.person, f.send)["state"], "submitted")
        orientation = wire.call(self.child, "status", {}, f.send)["result"]["orientation"]
        self.assertIn(self.person["role"], orientation["note"])
        self.assertIn(self.person["introduction"], orientation["note"])
        self.assertEqual(f.relay.data.call_count, 2)
        with f.db() as db:
            retained=stored_text(db)
            for value in (ADDRESS, first, token):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)

    def test_host_has_no_independent_staffing_power_and_cannot_substitute_job(self):
        guest = self.job(requester=self.t.reader)
        wrong = self.job("review-only", method="review")
        empty = self.job("empty", args=dict(people=[]))
        extra = self.job("override", args=dict(people=[self.person], role="extra"))
        broken = self.job("missing-fields", args=dict(people=[self.person, {"name":"Missing"}]))
        too_many = self.job("too-many", args=dict(people=[dict.fromkeys(PROFILE, "x")]*100))
        for job in (guest, wrong, empty, extra, broken, too_many):
            self.assertEqual(self.ask("eligible", job), {"current":False})
            self.assertRaises(ValueError, self.fulfill, job)
        job = self.job()
        for index in (0.0, True, -1, 1, None):
            self.assertEqual(self.ask("eligible", job, index=index), {"current":False})
            self.assertRaises(ValueError, self.ask, "fulfill", job, index=index, **self.child_key)
        self.assertRaises(ValueError, self.fulfill, dict(job, id=True))
        self.assertRaises(ValueError, self.fulfill, dict(job, host="a"*64))
        self.assertRaises(ValueError, self.fulfill, job, actor=self.t.f.agent)
        self.t.offer(methods=self.methods, version="b"*64)
        self.assertRaises(ValueError, self.fulfill, job)
        with self.t.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0], 2)

    def test_sibling_profiles_bind_separately_and_expired_job_cannot_mint_replacement(self):
        second = dict(self.person, name="Kai")
        job = self.job(args=dict(people=[self.person, second]))
        first = self.fulfill(job)["invitation"]
        self.assertRaises(ValueError, self.fulfill, job, index=1)
        child = Agent.create(self.t.f.root/"another", "Kai")
        payload = dict(index=1, identity=child.identity, public_key=wire.public_key(child))
        other = self.fulfill(job, **payload)["invitation"]
        self.assertRaises(ValueError, wire.join, child, other, self.person, self.t.f.send)
        self.assertEqual(wire.join(child, other, second, self.t.f.send)["state"], "submitted")
        self.t.f.now += org_arrivals.TTL
        self.t.offer(methods=self.methods)
        self.assertEqual(self.ask("eligible", job, index=0), {"current": False})
        self.assertEqual(self.ask("eligible", job, index=1), {"current": True})
        self.assertRaises(ValueError, self.fulfill, job)
        self.assertRaises(ValueError, wire.join, self.child, first, self.person, self.t.f.send)
        self.assertEqual(self.fulfill(job, **payload), {"state":"submitted"})

    def test_generated_inbox_advice_keeps_a_safe_intro_when_title_fails_email_checks(self):
        person = dict(PROFILE, name="Mika")
        job = self.job(person=person)
        self.ask("fulfill", job, index=0, email=ADDRESS)
        f = self.t.f
        challenge = proof.request(self.child, f.code(), f.send)
        wire.join(self.child, f.code(challenge["fingerprint"]), person, f.send)
        orientation = wire.call(self.child, "status", {}, f.send)["result"]["orientation"]
        self.assertEqual(orientation["note"], person["introduction"])

    def test_two_indices_retry_against_current_grant_without_roster_ceiling(self):
        job = self.job(args=dict(people=[self.person, dict(self.person, name="Kai")]))
        self.assertEqual(self.ask("eligible", job), {"current":True})
        self.assertEqual(self.ask("eligible", job, index=0), {"current":True})
        self.fulfill(job)
        self.assertEqual(self.ask("eligible", job, index=0), {"current":True})
        token = self.fulfill(job)["invitation"]
        self.assertEqual(self.ask("eligible", job, index=1), {"current":True})
        f = self.t.f
        current = f.api()["access"]
        f.api(dict(action="access", enabled=False, goal=current["goal"], preview=current["preview"]))
        self.assertRaises(ValueError, self.fulfill, job)
        self.assertRaises(ValueError, wire.join, self.child, token, self.person, f.send)
