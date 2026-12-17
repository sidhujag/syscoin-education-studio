"""Hosted scheduler with real Swarm, SQLite and a strictly offline provider."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import model as contract, organization, org_growth, org_capacity, org_improve
from studio import org_runtime as runtime, org_store as store
from studio.model import StepError
from tests.hosted_fixture import hosted

NOW = 1_800_000_000
MODEL = "hosted-test-model"


class HostedRuntime(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api"}, clear=True))
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen",
                       "studio.org_builder.process", "studio.org_lab.run"):
            guard = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(guard.assert_not_called)
        self.path = Path(self.enterContext(TemporaryDirectory())) / "studio.sqlite"
        self.now = NOW
        self.sent = []
        self.before = self.during = None
        self.restart()

    def restart(self):
        self.swarm = hosted(self.path, Path(__file__).resolve().parents[1] / "sources")
        self.swarm.org_api_request = self.respond
        self.swarm.org_api_model = MODEL
        store.init(self.path, self.now)

    def row(self, sql):
        with store.database(self.path) as db:
            row, = db.execute(sql)
            return tuple(row)

    def act(self, action, **extra):
        version, = self.row("SELECT version FROM org_control")
        serial, = self.row("SELECT count(*) FROM org_receipts")
        return organization.act(self.swarm, dict(action=action, version=version,
                                request_id=f"action-{serial}", **extra), now=self.now)

    def tick(self, seconds=0):
        self.now += seconds
        return runtime.process_one(self.swarm, clock=lambda: self.now)

    def authorized(self):
        with store.database(self.path) as db:
            return runtime.api_authorized(db, self.swarm)

    def respond(self, name, model, context, schema, instructions, *, before_send, effort, **kwargs):
        self.assertEqual((name, model), ("organization_turn", self.swarm.org_api_model))
        self.assertIn(effort, ("low", "medium", "high", "xhigh"))
        self.assertNotIn("improve_studio", schema["properties"])
        self.assertFalse({"voice_access", "voice_signals", "studio_improvement"} & context.keys())
        kinds = schema["properties"]["deliverable"]["properties"]["kind"]["enum"]
        self.assertFalse({"program", "chart"}.intersection(kinds))
        if self.before:
            self.before()
        before_send()
        self.sent.append((context, effort))
        if self.during:
            self.during()
        result = dict(title="Checked a diagram", report="Review the second example.",
                      signal="progress", focus="Compare the examples.", outlook="", memory="",
                      revisit_minutes=120, messages=[], read="", reference="",
                      deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0),
                      project=dict(action="", id=0, title="", body="", status="", lead_id=""))
        if "management" in schema["properties"]:
            result.update(team_lesson="", management=dict(action="", member_id="", rank="",
                          role="", region="", reason=""))
        if context["you"]["id"] == "coordinator":
            result["messages"] = [dict(to="engineering", subject="Diagram", body="Check both scales.")]
        self.assertTrue(contract._matches(result, schema))
        return result, (23, 11)

    def test_last_call_yields_to_same_member_dm_before_authorization(self):
        self.act("start",budget=1)
        self.before=lambda:self.act("message",member_id="coordinator",body="Review both scales.")
        self.assertTrue(self.tick())
        self.assertEqual(len(self.sent),0)
        self.assertEqual(self.row("SELECT status,charged,sent_at FROM org_turns"),("interrupted",0,None))
        self.assertEqual(self.row("SELECT count(*) FROM org_pending_sends"),(0,))
        self.restart()
        self.before=None
        self.assertTrue(self.tick())
        self.assertIn("Review both scales.",[m["body"] for m in self.sent[0][0]["messages"]])
        self.assertFalse(self.tick(5))
        self.assertEqual(self.row("SELECT sum(charged) FROM org_turns"),(1,))

    def test_last_call_yields_to_other_members_private_voice_work(self):
        from studio import cloud_voice, org_spoken
        def request():
            with store.database(self.path,write=True) as db:
                org_spoken.install(db)
                db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment)
                    VALUES('fixture','marketing','Studio call','marketing',?,?,'live',1,'')""",(self.now,self.now+60))
                call=db.execute("SELECT * FROM org_calls").fetchone()
                cloud_voice._remember(db,call,store.member(db,"marketing"),self.now,
                                      "check","Check the layout.","neutral",work=True)
        self.act("start",budget=2)
        self.assertTrue(self.tick())
        self.before=request
        self.assertTrue(self.tick(5))
        self.assertEqual(len(self.sent),1)
        self.before=None
        self.assertTrue(self.tick())
        packet=self.sent[-1][0]
        self.assertEqual(packet["you"]["id"],"marketing")
        self.assertEqual(packet["voice_request"]["request"],"Check the layout.")
        self.assertIsNotNone(self.row("SELECT seen_turn FROM org_voice_tools")[0])
        self.assertEqual(self.row("SELECT sum(charged) FROM org_turns"),(2,))

    def test_last_call_ignores_ineligible_private_message(self):
        def unavailable():
            self.act("message",member_id="marketing",body="Check the layout.")
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_minds SET next_at=? WHERE id='marketing'",(self.now+300,))
        self.act("start",budget=1)
        self.before=unavailable
        self.assertTrue(self.tick())
        self.assertEqual(self.sent[0][0]["you"]["id"],"coordinator")
        self.assertEqual(self.row("SELECT unread FROM org_events WHERE kind='message'"),(1,))

    def test_last_call_never_replaces_an_authorized_send(self):
        self.act("start",budget=1)
        self.during=lambda:self.act("message",member_id="marketing",body="Check the layout.")
        self.assertTrue(self.tick())
        self.restart()
        self.assertFalse(self.tick(5))
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.row("SELECT count(*),sum(charged) FROM org_turns"),(1,1))
        self.assertEqual(self.row("SELECT unread FROM org_events WHERE kind='message'"),(1,))

    def test_bounded_start_and_durable_handoff_with_actual_model_and_effort(self):
        self.act("configure", budget=5)
        for value in (None, True, 1.0, -1, 0, 10001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.act("start", budget=value)
        with self.assertRaises(ValueError):
            self.act("start")
        self.assertFalse(self.authorized())
        self.act("start", budget=10000)
        self.assertTrue(self.tick())
        context, effort = self.sent[0]
        self.assertEqual(context["you"]["id"], "coordinator")
        self.restart()
        self.assertTrue(self.authorized())
        with store.database(self.path) as db:
            self.assertEqual((self.swarm.model_provider,runtime.api_model(self.swarm)),("api",MODEL))
            used=runtime.allowance(db,self.now)
            self.assertEqual((used["calls"], used["input_tokens"], used["output_tokens"]), (1, 23, 11))
            history=org_growth.history(db,store.member(db,"coordinator"),model=MODEL)
        turn, = history["turns"]
        self.assertEqual((history["model"], turn["model"], turn["status"], turn["effort"]),
                         (MODEL, MODEL, "completed", effort))
        self.assertTrue(self.tick(5))
        second = self.sent[1][0]
        self.assertEqual(second["you"]["id"], "engineering")
        self.assertIn("Check both scales.", [m["body"] for m in second["messages"]])

    def test_api_setting_alone_and_enabled_codex_database_cannot_authorize_hosted_calls(self):
        for model, request in ((MODEL, None), ("", self.respond), ("bad/model", self.respond)):
            self.swarm.org_api_model, self.swarm.org_api_request = model, request
            self.assertIsNone(runtime.api_model(self.swarm))
            with self.assertRaisesRegex(store.Conflict, "hosted provider"):
                self.act("start", budget=5)
        self.swarm.model_provider = "codex"
        with self.assertRaises(store.Conflict):
            self.act("start",budget=5)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=5")
        self.restart()
        self.assertFalse(self.authorized())
        self.assertFalse(self.tick())
        self.assertFalse(self.sent)

    def test_wrong_model_epoch_budget_or_provider_blocks_resume_without_fallback(self):
        start = dict(action="start", request_id="approved", version=1, budget=2)
        receipt = organization.act(self.swarm, start, now=self.now)
        self.swarm.org_api_model = "another-model"
        self.assertEqual(organization.act(self.swarm, start, now=self.now), receipt)
        self.assertFalse(self.authorized())
        self.assertFalse(self.tick())
        self.swarm.model_provider = "codex"
        self.assertFalse(self.tick())
        self.restart()
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET budget=0")
        self.assertFalse(self.tick())
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_control SET budget=2, epoch=epoch+1")
        self.assertFalse(self.tick())
        self.assertFalse(self.sent)
        self.act("stop")
        self.swarm.org_api_model = "another-model"
        self.act("start", budget=2)
        self.assertTrue(self.tick())
        self.assertEqual(self.row("SELECT model FROM org_turns"), ("another-model",))

    def test_preflight_rechecks_pin_and_stop(self):
        self.act("start", budget=2)
        for change in (lambda: setattr(self.swarm, "org_api_model", "replacement"),
                       lambda: self.act("stop")):
            self.restart()
            self.before = change
            self.assertTrue(self.tick(5))
            self.assertEqual(self.row("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1"),
                             ("interrupted", 0))
        self.assertFalse(self.sent)
        self.assertFalse(self.authorized())

    def test_stop_in_flight_retains_usage_and_start_cannot_reset_rolling_limit(self):
        self.act("start", budget=1)
        self.during = lambda: self.act("stop")
        self.assertTrue(self.tick())
        self.assertEqual(self.row("SELECT status,charged,input_tokens,output_tokens FROM org_turns"),
                         ("interrupted", 1, 23, 11))
        self.assertEqual(self.row("SELECT count(*) FROM org_events WHERE peer_id='engineering'"), (0,))
        self.restart()
        self.during = None
        self.act("start", budget=1)
        self.assertFalse(self.tick(86399))
        self.assertTrue(self.tick(1))
        self.assertEqual(len(self.sent), 2)

    def test_unspent_refusals_back_off_through_restart_then_reset_at_success(self):
        def busy():
            raise StepError("local detail", wait=10, unspent=True)
        self.act("start", budget=5)
        self.before = busy
        self.assertTrue(self.tick())
        self.assertFalse(self.tick(9))
        self.restart()
        self.assertTrue(self.tick(1))
        self.assertFalse(self.tick(19))
        self.assertEqual(self.row("SELECT sum(charged),count(*) FROM org_turns"), (0, 2))
        self.before = None
        self.assertTrue(self.tick(1))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.row("SELECT failures, issue FROM org_control"), (0, ""))

    def test_preparing_dm_holds_last_call_until_send_or_refusal(self):
        self.swarm.org_parallelism = 3
        self.act("message", member_id="coordinator", body="Which scale did you check?")
        self.act("start", budget=1)
        for refuse in (True, False):
            entered, release = Event(), Event()

            def pause_first():
                if not entered.is_set():
                    entered.set()
                    self.assertTrue(release.wait(5))
                    if refuse:
                        raise StepError("busy", unspent=True, wait=10)

            self.before = pause_first
            with ThreadPoolExecutor(max_workers=3) as pool:
                first = pool.submit(self.tick)
                try:
                    self.assertTrue(entered.wait(5))
                    others = [pool.submit(self.tick) for _ in range(2)]
                    self.assertEqual([f.result(timeout=3) for f in others], [False, False])
                    self.assertEqual(self.row("SELECT sum(charged) FROM org_turns"), (0,))
                finally:
                    release.set()
                self.assertTrue(first.result(timeout=3))
            self.now += 10
        self.assertFalse(self.tick())
        (packet, _), = self.sent
        self.assertEqual(packet["you"]["id"], "coordinator")
        self.assertIn("Which scale did you check?", [m["body"] for m in packet["messages"]])
        self.assertEqual(self.row("SELECT sum(charged),count(*) FROM org_turns"), (1, 2))

    def test_unspent_holds_expire_and_allow_parallel_work_up_to_the_limit(self):
        self.swarm.org_parallelism = 3
        self.act("start", budget=2)
        with store.database(self.path, write=True) as db:
            ctl = store.settings(db)
            runtime._reserve(db, ctl, "protocol", NOW-runtime.LEASE, slot=org_capacity.SLOTS[0], model=MODEL)
            runtime._reserve(db, ctl, "marketing", NOW, slot=org_capacity.SLOTS[1], model=MODEL)
        self.assertTrue(self.tick())
        self.assertEqual(self.row("SELECT status FROM org_turns WHERE member_id='protocol'"), ("expired",))
        self.assertFalse(self.tick(5))
        self.assertTrue(self.tick(runtime.LEASE))
        self.assertEqual(self.row("SELECT sum(charged),count(*) FROM org_turns"), (2, 4))

    def test_final_gate_rechecks_paid_usage(self):
        self.act("start", budget=1)

        def last_charge():
            with store.database(self.path, write=True) as db:
                db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                           charged,sent_at,finished_at) VALUES('engineering',1,?,?,?,'completed',1,?,?)""",
                           (NOW, NOW+100, MODEL, NOW, NOW))
        self.before = last_charge
        self.assertTrue(self.tick())
        self.assertFalse(self.sent)
        self.assertEqual(self.row("SELECT status,charged FROM org_turns WHERE member_id='coordinator'"),
                         ("interrupted", 0))

    def test_local_improvement_permission_neither_offered_nor_consumed(self):
        self.act("start", budget=10)
        with store.database(self.path, write=True) as db:
            db.execute("""INSERT INTO org_repositories(name,path,identity,base,target,can_submit,registration,runner)
                       VALUES(?, 'offline','fixture', ?, 'main', 0, 'approvalA','')""",
                       (org_improve.REPO, "a"*40))
            org_improve.configure(db, store.settings(db), dict(enabled=True, continuous=True,
                                  registration="approvalA", base="a"*40, approved=True, revision=0), NOW)
            for at in (NOW-5, NOW-3):
                db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,
                           charged,sent_at,finished_at) VALUES('engineering',1,?,?,?,'failed',1,?,?)""",
                           (at, at+100, MODEL, at, at))
            self.assertTrue(org_improve.due(db, NOW))
        with patch.object(org_improve, "apply", side_effect=AssertionError("Unexpected assignment")):
            self.assertTrue(self.tick())
        self.assertEqual(self.row("SELECT reconsider FROM org_improve_grant"), (1,))
        self.assertEqual(self.row("SELECT count(*) FROM org_coding"), (0,))
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?, review_at=0", (NOW+3600,))
        self.assertFalse(self.tick(5))

    def test_safe_diagnostics_unknown_usage_and_three_charged_failures_stop(self):
        def failure():
            if len(self.sent) == 1:
                raise StepError("customer model input")
            raise StepError("Hosted API reported a service error.", usage=(11, 2))
        self.act("start", budget=7)
        self.during = failure
        self.assertTrue(self.tick())
        notice, = self.row("SELECT issue FROM org_control")
        self.assertNotIn("customer model input", notice)
        self.assertIn("Token usage was not reported", notice)
        self.assertTrue(self.tick(60))
        self.assertTrue(self.tick(60))
        self.assertFalse(self.authorized())
        self.assertFalse(self.tick(1000))
        self.assertEqual(self.row("SELECT sum(charged),sum(input_tokens),sum(output_tokens) FROM org_turns"),
                         (3, 22, 4))
        self.assertEqual(self.row("SELECT count(*) FROM org_counted_failures"), (3,))
        self.assertEqual(self.row("SELECT result FROM org_turns ORDER BY id DESC LIMIT 1"),
                         ("Hosted API reported a service error.",))

    def test_no_desktop_surface_or_inherited_charges(self):
        self.act("start",budget=10)
        for action in ("ask","voice_invite","open_huddle","code_issue","retry_pr","improve_studio"):
            with self.subTest(action=action), self.assertRaises((ValueError,store.Conflict)):
                self.act(action)
        with store.database(self.path) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"org_coding","org_cases","org_briefs_workflow","org_members"} <= tables)
            self.assertFalse({"org_questions","org_huddles","runs"} & tables)
            self.assertEqual(db.execute("SELECT count(*) FROM org_coding").fetchone()[0],0)
        self.assertTrue(self.tick())
        self.assertEqual(len(self.sent),1)
