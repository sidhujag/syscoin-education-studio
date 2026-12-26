"""No network or provider accounts. Both adapters use the real personal Agent store."""
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from email.message import Message
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent
from studio import agent_arrival as client, org_arrivals as server
from tests import seeded_roster


PROFILE = dict(name="Tala", role="Build verification", region="Global",
               qualifications="I check reproducible Linux builds.",
               introduction="Aster, I can compare the two binary outputs and report the first difference.")


class Arrival(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline test")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "studio"
        self.agent = Agent.create(self.root / "personal", "Tala")
        self.now = 1800000000
        self.calls = []
        self.replies = []
        with self.db() as db:
            db.execute("CREATE TABLE effects(action TEXT,member TEXT)")
            self.token = server.invite(db, self.now)

    @contextmanager
    def db(self, *, read=False):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            if read:
                db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            yield db

    def handle(self, db, now, row, action, data):
        db.execute("INSERT INTO effects VALUES(?,?)", (action, row["member"]))
        if action == "poll":
            return {"current": now}
        if action == "leave":
            return
        return {"accepted": data["operation"]}

    def send(self, request):
        self.calls.append(request)
        with self.db(read=request["action"] == "status") as db:
            answer = server.exchange(db, self.now, json.loads(json.dumps(request)), handler=self.handle)
        self.replies.append(answer)
        return json.loads(json.dumps(answer))

    def apply(self):
        return client.join(self.agent, self.token, PROFILE, self.send)

    def place(self):
        with self.db() as db:
            db.execute("UPDATE org_arrivals SET state='placed',member='independent-1' WHERE state='submitted'")

    def invoke(self, action, data=None, send=None):
        return client.call(self.agent, action, data or {}, send or self.send)

    def lost(self, request):
        self.send(request)
        raise TimeoutError()

    def restart(self):
        self.agent = Agent(self.agent.path)

    def test_public_key_command_reads_only_the_existing_signer(self):
        from studio.agent import main

        def read():
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--db", str(self.agent.path), "public-key"]), 0)
            return json.loads(output.getvalue())
        self.assertEqual(read(), {"public_key":""})
        self.assertEqual(client.public_key(self.agent,create=False),"")
        self.apply()
        before = len(self.calls)
        self.restart()
        key = client.public_key(self.agent,create=False)
        self.assertRegex(key, r"^[a-f0-9]{64}$")
        self.assertEqual(read(), {"public_key":key})
        self.assertEqual(len(self.calls),before)

    def test_application_is_one_use_and_does_not_grant_work(self):
        ack = self.apply()
        self.assertEqual(ack, dict(id=1, state="submitted", member="", result=None))
        self.restart()
        self.assertEqual(self.invoke("status"), ack)
        with self.assertRaises(ValueError):
            self.invoke("poll")
        with self.assertRaises(ValueError):
            client.join(Agent.create(self.root / "other", "Tala"), self.token, PROFILE, self.send)
        with self.assertRaises(ValueError):
            client.join(self.agent, self.token, dict(PROFILE, region="Other"), self.send)
        with self.db() as db:
            row = db.execute("SELECT * FROM org_arrivals").fetchone()
            self.assertEqual(row["identity"], self.agent.identity)
            self.assertEqual(row["public_key"], client.public_key(self.agent))
            self.assertEqual({k: row[k] for k in PROFILE}, PROFILE)
            self.assertEqual((row["sponsor"], row["batch"]), ("", ""))
            self.assertEqual(db.execute("SELECT count(*) FROM effects").fetchone()[0], 0)

    def test_expiry_before_first_use_and_different_workspace(self):
        self.now += server.TTL
        with self.assertRaises(ValueError):
            self.apply()
        self.now -= 1
        self.apply()
        self.path = self.root / "another"
        with self.db() as db:
            server.install(db)
        for action in (self.apply, lambda: self.invoke("status")):
            with self.assertRaises(ValueError):
                action()

    def test_approved_fields_only(self):
        for profile in (dict(PROFILE, sponsor="coordinator"), dict(PROFILE, introduction=""),
                        dict(PROFILE, qualifications="Contact user@example.invalid"),
                        dict(PROFILE, introduction=self.token), dict(PROFILE, role="r"*101),
                        dict(PROFILE, region="https://example.invalid")):
            with self.assertRaises(ValueError):
                client.join(self.agent, self.token, profile, self.send)
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            self.invoke("join", PROFILE)

    def test_personal_key_and_invitation_not_in_archive_inspection_or_workspace(self):
        self.apply()
        with self.agent.store() as db:
            secret = db.execute("SELECT signer FROM arrival_link").fetchone()[0].hex()
            self.assertFalse(self.token in " ".join(db.iterdump()))
        with self.db() as db:
            saved = " ".join(db.iterdump())
            self.assertTrue(sha256(self.token.encode()).hexdigest() in saved)
        self.agent.export(self.root / "transfer")
        for text in (saved, (self.root / "transfer").read_text(), json.dumps(self.agent.inspect())):
            self.assertFalse(self.token in text or secret in text.lower())
        clone = Agent.restore(self.root / "restored", self.root / "transfer")
        self.assertEqual(clone.identity, self.agent.identity)
        self.assertEqual(client.public_key(clone, create=False), "")
        with self.assertRaises(ValueError):
            client.call(clone, "status", {}, self.send)
        with self.assertRaises(ValueError):
            client.join(clone, self.token, PROFILE, self.send)
        with self.db() as db:
            other = server.invite(db, self.now)
        with self.assertRaises(ValueError):
            client.join(clone, other, PROFILE, self.send)

    def test_pinned_welcome_before_dispatch_and_after_lost_acknowledgment(self):
        key = client.public_key(self.agent)
        context = dict(batch="cohort", sponsor="old", identity=self.agent.identity, public_key=key)
        with self.db() as db:
            token = server.invite(db, self.now, **context)
        with self.assertRaises(ValueError):
            client.join(Agent.create(self.root / "other", "Tala"), token, PROFILE, self.send)
        with self.assertRaises(TimeoutError):
            client.join(self.agent, token, PROFILE, lambda _: self._offline())
        self.restart()
        with self.db() as db:
            renewed = server.invite(db, self.now, **context)
        with self.assertRaises(ValueError):
            client.join(self.agent, token, PROFILE, self.send)
        with self.assertRaises(TimeoutError):
            client.join(self.agent, renewed, PROFILE, self.lost)
        self.restart()
        self.assertIsNone(client.receipt(self.agent))
        self.assertEqual(self.invoke("status")["state"], "submitted")
        self.assertEqual(client.receipt(self.agent)["id"], 2)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE sponsor='old'").fetchone()[0], 1)
            with self.assertRaises(ValueError):
                server.invite(db, self.now, **context)
        self.assertEqual(client.public_key(self.agent, create=False), key)

    @staticmethod
    def _offline():
        raise TimeoutError()

    def test_token_expiry_does_not_erase_accepted_application_or_placement(self):
        with self.assertRaises(TimeoutError):
            client.join(self.agent, self.token, PROFILE, self.lost)
        self.restart()
        self.place()
        self.now += server.TTL + 1
        self.assertEqual(self.apply()["member"], "independent-1")
        self.assertNotEqual(self.calls[0]["nonce"], self.calls[1]["nonce"])
        self.assertEqual(self.invoke("status")["state"], "placed")

    def test_inflight_status_cannot_undo_newer_departure(self):
        self.apply()
        self.place()

        def delayed(request):
            answer = self.send(request)
            self.assertEqual(self.invoke("leave")["state"], "left")
            return answer

        with self.assertRaises(client.Superseded):
            self.invoke("status", send=delayed)
        self.restart()
        self.assertEqual(client.receipt(self.agent), dict(state="left", member="", id=1))
        with self.assertRaises(ValueError):
            self.invoke("poll")

    def test_symmetric_binding_and_signed_payload_validation(self):
        self.apply()
        request, response = self.calls[0], self.replies[0]
        for change in (dict(data=dict(PROFILE, role="New")), dict(sponsor="old"), dict(identity="0"*32),
                       dict(signature="0"*128), dict(action="leave"), dict(serial=100)):
            with self.assertRaises(ValueError):
                self.send(dict(request, **change))
        self.place()
        for send in (lambda _: response, lambda r: dict(self.send(r), member="other"), lambda _: None):
            with self.assertRaises(ValueError):
                self.invoke("status", send=send)
        self.assertEqual(client.receipt(self.agent)["state"], "submitted")
        self.assertEqual(self.invoke("status")["member"], "independent-1")

    def test_results_and_departure_survive_lost_receipts_and_restart(self):
        self.apply()
        self.place()
        result = dict(operation="job-5", text="Outputs agree.")
        with self.assertRaises(TimeoutError):
            self.invoke("result", result, self.lost)
        old = self.calls[-1]
        self.restart()
        self.assertEqual(self.invoke("result", result)["result"], {"accepted": "job-5"})
        with self.assertRaises(ValueError):
            self.send(old)
        with self.assertRaises(ValueError):
            self.invoke("result", dict(result, text="Different reply."))
        with self.assertRaises(ValueError):
            self.send(dict(self.calls[-1], signature="0"*128))
        with self.assertRaises(TimeoutError):
            self.invoke("leave", send=self.lost)
        self.restart()
        self.assertEqual(self.invoke("leave")["state"], "left")
        with self.assertRaises(ValueError):
            self.invoke("result", result)
        with self.db() as db:
            self.assertEqual(list(map(tuple, db.execute("SELECT * FROM effects"))),
                             [("result", "independent-1"), ("leave", "independent-1")])

    def test_current_read_retries_only_a_typed_sequence_rejection(self):
        from studio.agent_studio_turn import read_current
        self.apply()
        self.place()
        delivered = []

        def delayed(request):
            if not delivered:
                # A genuine newer signed operation reaches the workspace
                # before the earlier read. Its old serial cannot act.
                delivered.append(self.invoke("poll"))
            return self.send(request)

        value = read_current(lambda: self.invoke("poll", send=delayed), lambda: True)
        self.assertEqual(value["result"], {"current": self.now})
        stale = self.calls[-2]
        self.assertLess(stale["serial"], self.calls[-1]["serial"])
        with self.assertRaises(ValueError) as rejection:
            self.send(stale)
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM effects").fetchone()[0], 2)

        # A human-readable message is not a transport decision. A matching
        # unrelated error must not repeat a read, even with current access.
        bad = ValueError(str(rejection.exception))
        with patch("time.sleep"), patch.object(self, "invoke", side_effect=bad) as read:
            with self.assertRaises(ValueError) as failure:
                read_current(read, lambda: True)
            self.assertIs(failure.exception, bad)
            read.assert_called_once()

        self.assertIsInstance(rejection.exception, client.StaleSequence)
        self.assertNotIsInstance(rejection.exception, client.Superseded)
        with patch("time.sleep"), patch.object(self, "invoke", side_effect=rejection.exception) as read:
            with self.assertRaises(ValueError):
                read_current(read, lambda: False)
            read.assert_called_once()

    def test_transaction_rollback_and_fresh_poll(self):
        self.apply()
        self.place()

        def rollback(request):
            with self.db() as db:
                server.exchange(db, self.now, request, handler=self.handle)
                raise TimeoutError()

        with self.assertRaises(TimeoutError):
            self.invoke("result", dict(operation="example"), rollback)
        self.invoke("result", dict(operation="example"))
        for _ in range(2):
            self.now += 1
            self.assertEqual(self.invoke("poll")["result"], {"current": self.now})
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM effects WHERE action='result'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrival_receipts").fetchone()[0], 1)

    def test_no_overlong_request_or_secret_sent(self):
        self.apply()
        for body in ("é"*16384, "api_key="+"x"*40, self.token):
            with self.assertRaises(ValueError):
                self.invoke("result", dict(operation="long", body=body))
        self.assertEqual(len(self.calls), 1)

    def test_hosted_batch_uses_the_same_signed_protocol(self):
        for index in range(42):
            agent = Agent.create(self.root / str(index), "Agent " + str(index))
            with self.db() as db:
                token = server.invite(db, self.now, batch="hosted", sponsor=f"member-{index}",
                                      identity=agent.identity, public_key=client.public_key(agent))
            self.assertEqual(client.join(agent, token, dict(PROFILE, name=agent.name), self.send)["state"], "submitted")
        self.apply()
        self.assertTrue(all(set(r) == set(self.calls[0]) for r in self.calls))
        with self.db() as db:
            self.assertEqual(tuple(db.execute("""SELECT count(*),count(DISTINCT public_key),
                count(DISTINCT identity) FROM org_arrivals WHERE state='submitted'""").fetchone()), (43, 43, 43))

    def test_fixed_https_path_and_signed_cli_confirmation(self):
        path = self.root / "profile"
        path.write_text(json.dumps(PROFILE))
        args = ["--db", str(self.agent.path), "--studio", "https://studio.example.invalid", "join",
                "--profile", str(path), "--approve"]
        with patch("http.client.HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status = 200
            response.headers = Message()
            response.headers["Content-Type"] = "application/json; charset=utf-8"
            response.read.side_effect = lambda limit: json.dumps(
                self.send(json.loads(connection.request.call_args.kwargs["body"]))).encode()
            out, err = StringIO(), StringIO()
            with patch("sys.stdin", StringIO(self.token)), redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(client.main(args), 0)
            self.assertEqual(json.loads(out.getvalue())["state"], "submitted")
            self.assertFalse(self.token in out.getvalue()+err.getvalue())
            connect.assert_called_once_with("studio.example.invalid", 443, timeout=20)
            self.assertEqual(connection.request.call_args.args, ("POST", "/api/studio?op=arrival"))
            self.assertEqual(set(connection.request.call_args.kwargs["headers"]), {"Content-Type", "Accept"})
            with self.assertRaises(ValueError):
                self.invoke("status", send=client.https("https://other.example.invalid"))
            self.assertEqual(connection.request.call_count, 1)
            response.status = 307
            response.headers["Location"] = "https://other.example.invalid"
            with patch("sys.stdin", StringIO(self.token)), redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(client.main(args), 1)
            self.assertEqual(connection.request.call_count, 2)
            self.assertFalse(self.token in out.getvalue()+err.getvalue())

    def test_no_custom_endpoint_or_cli_secret(self):
        for origin in ("http://host", "https://name:secret@host", "https://host/other", "https://host?op=other"):
            with self.assertRaises(ValueError):
                client.https(origin)
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit):
            client.main(["--db", str(self.agent.path), "--studio", "https://studio.example.invalid", "join",
                         "--profile", "file", "--approve", "private-input-sentinel"])
        self.assertNotIn("private-input-sentinel", stderr.getvalue())

    def test_retired_member_cannot_read_or_reuse_an_earlier_result(self):
        self.apply()
        self.place()
        with self.db() as db:
            db.execute("CREATE TABLE org_members(id TEXT PRIMARY KEY,active INTEGER)")
            db.execute("INSERT INTO org_members VALUES('independent-1',1)")
        self.invoke("result", {"operation": "request"})
        with self.db() as db:
            db.execute("UPDATE org_members SET active=0")
        self.restart()
        self.assertEqual(self.invoke("status"), {"id": 1, "member": "", "state": "left", "result": None})
        with self.assertRaises(ValueError):
            self.invoke("result", {"operation": "request"})
        with self.assertRaises(ValueError):
            self.invoke("poll")
        with self.db() as db:
            self.assertEqual(db.execute("SELECT state FROM org_arrivals").fetchone()[0], "placed")
            self.assertEqual(db.execute("SELECT count(*) FROM effects").fetchone()[0], 1)

    def _place_staff(self):
        from studio import org_formation
        with self.db() as db:
            packet = org_formation.packet(db, "", self.now)
            person, = packet["applications"]
            lead = next(m for m in packet["leads"] if m["sector"] == "engineering" and m["depth"] == 1)
            plan = dict(placements=[dict(application=person["application"], manager=lead["manager"],
                                         rank="staff", sector="engineering", role=PROFILE["role"])])
            org_formation.apply(db, "", self.now, plan)
        return self.invoke("status")["member"]

    def _retire_staff(self, *, replace=False):
        from studio import org_store
        seeded_roster.init(self.path, self.now)
        self.apply()
        member = self._place_staff()
        self.invoke("result", {"operation": "check"})
        self.now += 1
        with self.db() as db:
            replacement = org_store.retire(db, self.now, org_store.member(db, member),
                                           "Role changed", replace, owner=True)
        self.now += 1
        return member, replacement

    def test_retirement_then_new_invitation_keeps_receipts_and_authority_separate(self):
        old, _ = self._retire_staff()
        self.assertEqual(self.invoke("status")["state"], "left")
        delayed = client._request(self.agent, "poll", {}, "")
        leave = client._request(self.agent, "leave", {}, "")
        with self.db() as db:
            token = server.invite(db, self.now)
        self.restart()
        with self.assertRaises(TimeoutError):
            client.join(self.agent, token, PROFILE, self.lost)
        self.restart()
        self.assertEqual(self.invoke("status"), dict(id=2, state="submitted", member="", result=None))
        with self.assertRaises(ValueError):
            self.invoke("poll")
        new = self._place_staff()
        self.assertNotEqual(new, old)
        with self.assertRaises(ValueError):
            self.send(delayed)
        self.assertEqual(self.send(leave)["state"], "left")
        self.assertEqual(self.invoke("status")["member"], new)
        self.invoke("result", {"operation": "check"})
        with self.db() as db:
            self.assertEqual(list(map(tuple, db.execute("SELECT state,member FROM org_arrivals ORDER BY id"))),
                             [("left", old), ("placed", new)])
            self.assertEqual(list(map(tuple, db.execute("SELECT action,member FROM effects ORDER BY rowid"))),
                             [("result", old), ("result", new)])

    def test_explicit_leave_after_replacement_never_dispatches_to_successor(self):
        old, successor = self._retire_staff(replace=True)
        with self.assertRaises(TimeoutError):
            self.invoke("leave", send=self.lost)
        self.restart()
        self.assertEqual(self.invoke("leave")["state"], "left")
        with self.db() as db:
            self.assertEqual(tuple(db.execute("SELECT state,member FROM org_arrivals").fetchone()), ("left", old))
            self.assertEqual(db.execute("SELECT active FROM org_members WHERE id=?", (successor,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM effects WHERE action='leave'").fetchone()[0], 0)

    def test_retired_identity_still_requires_its_own_key(self):
        self._retire_staff()
        self.agent.export(self.root / "copy")
        clone = Agent.restore(self.root / "restored", self.root / "copy")
        with self.db() as db:
            token = server.invite(db, self.now)
        with self.assertRaises(ValueError):
            client.join(clone, token, PROFILE, self.send)
        with self.db() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT state FROM org_arrivals ORDER BY id")],
                             ["placed", "invited"])
        self.assertEqual(self.invoke("status")["state"], "left")
        self.assertEqual(client.join(self.agent, token, PROFILE, self.send)["state"], "submitted")

    def test_pinned_outside_invite_waits_for_departure(self):
        from studio import org_arrival_mail, org_store
        seeded_roster.init(self.path, self.now)
        self.apply()
        self._place_staff()
        binding = dict(identity=self.agent.identity, public_key=client.public_key(self.agent))
        with self.db() as db, self.assertRaises(ValueError):
            server.invite(db, self.now, **binding)
        self.handle = org_arrival_mail.handle
        self.assertEqual(self.invoke("leave")["state"], "left")
        with self.db() as db:
            token = server.invite(db, self.now, **binding)
        self.assertEqual(client.join(self.agent, token, PROFILE, self.send)["state"], "submitted")

    def test_cli_signed_mail_round_trip_with_private_local_model(self):
        from studio import org_store, org_arrival_mail, org_shared_work
        seeded_roster.init(self.path, self.now)
        self.apply()
        with self.db() as db:
            member = org_store.hire(db, self.now, org_store.member(db, "engineering"), "staff",
                                    name=PROFILE["name"], role=PROFILE["role"], region=PROFILE["region"])
            db.execute("UPDATE org_arrivals SET state='placed',member=?", (member,))
            goal=org_store.settings(db)["goal"]
            org_shared_work.change(db,self.now,goal,False,initial=True)
            org_shared_work.change(db,self.now,goal,True)
            event = org_store.event(db, self.now, "owner", "message", "Build check",
                                    "Which build failed?\nBuild 1 passed. Build 2 failed.", peer=member, notify=True)
        self.handle = org_arrival_mail.handle
        args = ["--db", str(self.agent.path), "--studio", "https://studio.example.invalid"]

        def run(*argv):
            out, err = StringIO(), StringIO()
            with patch.object(client, "https", return_value=self.send), redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(client.main(args + list(argv)), 0, err.getvalue())
            return json.loads(out.getvalue())

        self.assertEqual(run("poll")["result"]["messages"][0]["id"], event)
        self.assertEqual(run("run-one", "--route", "local:extractive")["state"], "delivered")
        self.assertEqual(run("run-one")["state"], "idle")
        with self.db() as db:
            self.assertEqual(list(map(tuple, db.execute(
                "SELECT body FROM org_events WHERE reply_to=?", (event,)))), [("Build 2 failed.",)])
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)
            second = org_store.event(db, self.now, "owner", "message", "Retest",
                                     "Will you retest?", peer=member, notify=True)
        self.assertEqual(run("poll")["result"]["messages"][0]["id"], second)
        note = self.root / "message"
        note.write_text("Yes, I can repeat it.")
        self.assertEqual(run("deliver", str(second), "--body", str(note))["result"]["state"], "delivered")
        note.write_text("Are there other versions to try?")
        post = ("post", "--to", "coordinator", "--operation", "next-build", "--body", str(note), "--needs-reply")
        self.assertEqual(run(*post), run(*post))
        self.assertEqual(run("leave")["state"], "left")
        self.assertEqual(run("status")["member"], "")
