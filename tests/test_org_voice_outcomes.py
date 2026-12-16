"""Synthetic aggregate voice signals and the normal owner-scoped Studio workflow."""
from contextlib import closing
import json
import os
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import codex_runner, org_ci, org_coding, org_engineering, org_improve as improve
from studio import org_runtime, org_store as store, organization
from tests import test_org_improve as fixtures


NOW = fixtures.NOW
HOUR = 3600
DAY = store.DAY


class VoiceSignals(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_REVISION": ""}))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.executescript(improve.voice.SCHEMA)

    def record(self, outcome, seconds=None, *, feedback="", at=NOW):
        improve.voice_outcome(self.db, at, outcome, seconds, feedback=feedback)

    def test_terminal_counts_have_no_free_text_or_user_information(self):
        with patch.dict(os.environ, {"STUDIO_REVISION":"untrusted-build-name"}):
            for key in improve.VOICE_OUTCOMES:
                self.record(key, 12.345, feedback="misunderstanding")
            for invalid in ["thinking", "pause", "private example", None, {}, 15]:
                self.record(invalid, 12)
                self.record("listening", None, feedback=invalid)
        summary = improve.voice_signals(self.db, NOW)
        recent = summary["recent"]
        self.assertEqual((recent["total"], sum(recent["counts"].values())), (20, 20))
        self.assertEqual(recent["feedback"]["misunderstanding"], 14)
        self.assertEqual(sum(recent["feedback"].values()), 14)
        self.assertEqual(recent["handoff"]["under_15s"], 2)
        self.assertEqual(sum(recent["handoff"].values()), 2)
        self.assertEqual(summary["builds"]["current"]["revision"], "")
        self.assertEqual([row[1] for row in self.db.execute("PRAGMA table_info(org_voice_outcomes)")],
                         ["hour", "revision", "outcome", "elapsed", "feedback", "samples", "pending"])
        raw = repr(self.db.execute("SELECT * FROM org_voice_outcomes").fetchall()) + json.dumps(summary)
        for private in ("untrusted-build-name", "private example", "12.345", "thinking", "pause"):
            self.assertNotIn(private, raw)

    def test_bucket_boundaries_and_counts_are_not_duplicates(self):
        for seconds in (0, 4.99, 5, 14.99, 15, 29, 30, 59, None, -2, "10", False, float("nan")):
            self.record("queued", seconds)
        signal = improve.voice_signals(self.db, NOW)["week"]
        self.assertEqual(signal["handoff"], dict(under_5s=2, under_15s=2, under_30s=2, over_30s=2, unknown=5))
        self.assertEqual(signal["total"], 13)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_voice_outcomes").fetchone()[0], 5)

    def test_expiry_read_filter_and_write_pruning(self):
        for offset in [167, 48, 47, 24, 23, 1, 0]:
            self.record("queued", at=NOW-offset*HOUR)
        windows = improve.voice_signals(self.db, NOW)
        self.assertEqual([windows[key]["total"] for key in ("recent", "previous", "week")], [3, 2, 7])
        self.assertEqual(improve.voice_signals(self.db, NOW-HOUR)["week"]["total"], 6)
        self.assertEqual(improve.voice_signals(self.db, NOW+7*DAY)["week"]["total"], 0)
        self.record("queued", at=NOW+7*DAY)
        self.assertEqual(self.db.execute("SELECT sum(samples) FROM org_voice_outcomes").fetchone()[0], 1)

    def test_missing_schema_and_rollbacks(self):
        self.record("queued")
        self.db.rollback()
        self.assertEqual(improve.voice_signals(self.db, NOW)["week"]["total"], 0)
        self.db.execute("DROP TABLE org_voice_outcomes")
        self.record("unavailable", feedback="lost_context")
        self.assertIsNone(improve.voice_signals(self.db, NOW))

    def test_no_inference_from_normal_listening_or_changed_topic(self):
        for key in ("listening", "superseded", "expired", "interrupted", "allowance",
                    "guest_unavailable", "unsuitable", "repeat"):
            for _ in range(10):
                self.record(key, 50, feedback="recovered")
        self.assertFalse(improve.voice.summarize(self.db, NOW, since=0)[1])
        self.assertEqual(improve.voice_signals(self.db, NOW)["recent"]["feedback"]["recovered"], 80)

    def test_sustained_direct_silence_and_slow_handoffs(self):
        for _ in range(3):
            self.record("direct_listen", at=NOW-HOUR)
            self.record("queued", 16)
        for _ in range(4):
            self.record("queued", 2)
        self.assertFalse(improve.voice.summarize(self.db, NOW, since=0)[1])
        self.record("direct_listen")
        self.record("clarified", 32)
        issues = improve.voice.summarize(self.db, NOW, since=0)[1]
        self.assertEqual({item["id"]:item["count"] for item in issues},
                         {"voice-slow-0":4, "voice-direct_listen-0":4})

    def test_running_revision_not_checkout_or_previous_build_drives_recurrence(self):
        for build, total in [("a"*40, 4), ("b"*40, 2)]:
            with patch.dict(os.environ, {"STUDIO_REVISION":build}):
                for _ in range(total):
                    self.record("delivery_failed", feedback="missed_reply")
        with patch.dict(os.environ, {"STUDIO_REVISION":"b"*40}):
            signals, issues = improve.voice.summarize(self.db, NOW, since=0)
            self.assertFalse(issues)
            for part, build, expected in [("current", "b"*40, 2), ("previous", "a"*40, 4)]:
                segment = signals["builds"][part]
                self.assertEqual(segment["revision"], build)
                self.assertEqual(segment["total"], expected)
                self.assertEqual(segment["feedback"]["missed_reply"], expected)
            self.record("delivery_failed", feedback="missed_reply")
            issues = improve.voice.summarize(self.db, NOW, since=0)[1]
            self.assertEqual([(i["id"], i["count"]) for i in issues], [("voice-delivery_failed-0", 3)])
        self.assertFalse(improve.voice.summarize(self.db, NOW, since=0)[1])


class VoiceFixes(TestCase):
    def setUp(self):
        self.f = fixtures.StudioImprovements()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def record(self, db, count, *, at=NOW, signal="lost_context"):
        for _ in range(count):
            improve.voice_outcome(db, at, "queued", 2, feedback=signal)

    def test_assigning_one_signal_preserves_other_same_hour_observations(self):
        with store.database(self.f.path, write=True) as db:
            self.f.grant(db,continuous=True)
            db.execute("UPDATE org_control SET enabled=1")
            self.record(db,3)
            self.record(db,3,signal="delay")
            ctx,_ = self.f.prompt(db)
            options = ctx["studio_improvement"]["opportunities"]
            first,second = options
            self.assertTrue(self.f.decide(db,ctx))
            state = improve.snapshot(db,NOW)
            self.assertEqual([o["signal"] for o in state["opportunities"]],[second["signal"]])
            self.assertEqual(state["voice"]["week"]["total"],6)

    def test_integrated_upgrade_and_legacy_noop(self):
        with store.database(self.f.path, write=True) as db:
            db.execute("DROP TABLE org_voice_outcomes")
            self.record(db, 3)
            self.assertIsNone(improve.snapshot(db, NOW)["voice"])
        self.f.restart()
        with store.database(self.f.path, write=True) as db:
            self.record(db, 3)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(improve.snapshot(db, NOW)["voice"]["recent"]["total"], 3)

    def test_signals_never_widen_permissions_and_ordinary_listen_does_not_veto(self):
        with store.database(self.f.path, write=True) as db:
            self.record(db, 3)
            ctx, spec = self.f.prompt(db)
            self.assertIn("voice_signals", ctx)
            self.assertNotIn("studio_improvement", ctx)
            self.assertNotIn("improve_studio", spec["properties"])
            self.assertNotIn("voice_signals", self.f.prompt(db, actor="marketing")[0])
            self.f.grant(db)
            self.assertNotIn("improve_studio", self.f.prompt(db)[1]["properties"])
            db.execute("UPDATE org_control SET enabled=1")
            ctx, _ = self.f.prompt(db)
            self.record(db, 1)
            self.assertIsNone(self.f.decide(db, ctx))
            ctx, _ = self.f.prompt(db)
            improve.voice_outcome(db, NOW, "listening")
            self.assertTrue(self.f.decide(db, ctx))
            self.assertFalse(improve.snapshot(db, NOW)["opportunities"])
            self.assertEqual(db.execute("SELECT submit_pr FROM org_coding").fetchone()[0], 0)
            self.record(db, 3, at=NOW+1)
            ctx, spec = self.f.prompt(db, NOW+DAY)
            self.assertEqual(ctx["voice_signals"]["week"]["feedback"]["lost_context"], 7)
            self.assertEqual(ctx["studio_improvement"]["opportunities"][0]["count"], 3)
            self.assertNotIn("improve_studio", spec["properties"])
            db.execute("UPDATE org_coding SET status='failed'")
            improve.close(db, NOW+2, dict(approved=True, case_id=1, job_id=1, revision=1, request_id="close"))
            self.assertNotIn("improve_studio", self.f.prompt(db, NOW+DAY-1)[1]["properties"])
            fresh, _ = self.f.prompt(db, NOW+DAY)
            self.assertTrue(self.f.decide(db, fresh, NOW+DAY))

    def test_inferred_feedback_to_synthetic_tested_pr_awaiting_owner(self):
        from studio import org_meet as meet, org_meet_console as console, org_meet_memory
        from tests.test_org_meet_playback import fragment
        org_coding.register(self.f.path, self.f.source, improve.REPO, allow_pr=True)
        with store.database(self.f.path, write=True) as db:
            self.f.grant(db, submit_pr=True)
            db.execute("UPDATE org_control SET enabled=1,epoch=1")
        # Go through caption handling, the coordinator's actual response schema,
        # terminal handoff and coordinator context. No manufactured incident rows.
        now = NOW-12
        clock = lambda: now
        ctl = console.Controller(self.f.swarm,clock=clock)
        grant = console.Permission(1,True,NOW+60,"abc-defg-hij",False,org_meet_memory.Snapshot(()),
                                   follow_discussion=True)
        session = ctl.active = console.Session(ctl,grant)
        session.progress("joined")
        call = meet.Conversation(self.f.path,1,grant.until,"",approved=session,clock=clock,follow_discussion=True)
        frames, sent = [], []

        def respond(name, model, context, schema, instructions, **options):
            self.assertEqual(name, "standup_conversation")
            self.assertIn("feedback", schema["required"])
            if sent:
                self.assertEqual(context["last_delivery"]["outcome"],"queued")
            options["before_send"]()
            return dict(action="answer",line=f"I'll check the correction on step {len(sent)+1}.",
                        feedback="lost_context"), (8,5)

        with patch.object(codex_runner, "request", side_effect=respond) as worker:
            for i in range(3):
                now += 4
                frames.append(fragment(f"Aster, I already corrected step {i+1} on SampleOrchid.", (now-2)*1000))
                for _ in range(2):
                    call.consider(lambda:frames, lambda _:b"synthetic", sent.append, finalized=True)
                with store.database(self.f.path) as db:
                    state = improve.snapshot(db,now)
                    self.assertEqual(state["voice"]["recent"]["total"],i+1)
                    self.assertNotIn("SampleOrchid",json.dumps(state))
                    self.assertEqual(bool(state["opportunities"]),i==2)
            self.assertEqual((worker.call_count,len(sent)),(3,3))
        with store.database(self.f.path, write=True) as db:
            store.event(db, NOW, "owner", "message", "Example", "NOT-FOR-SHARING", peer="coordinator", notify=True)

        def coordinator(name, model, context, schema, instructions, **options):
            self.assertEqual(name, "organization_turn")
            self.assertEqual(context["voice_signals"]["recent"]["feedback"]["lost_context"], 3)
            issue, = context["studio_improvement"]["opportunities"]
            self.assertIn("Possible", issue["title"])
            options["before_send"]()
            result = dict(title="Investigate a possible context gap", report="Proposed a synthetic test.",
                signal="progress", focus="Check the result.", outlook="", memory="", revisit_minutes=60,
                messages=[], read="", reference="", project=dict(action="", id=0,title="",body="",status="",lead_id=""),
                deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0), team_lesson="",
                management=dict(action="",member_id="",rank="",role="",region="",reason=""),
                improve_studio=dict(issue=issue["id"], design="Show a hint when context is absent.",
                                    criteria="An empty context must show a single hint."))
            self.assertTrue(codex_runner._matches(result, schema))
            return result, (9, 7)

        with patch.object(codex_runner, "request", side_effect=coordinator) as model:
            self.assertTrue(org_runtime.process_one(self.f.swarm, clock=lambda: NOW+1))
            model.assert_called_once()
        self.f.restart()
        with store.database(self.f.path) as db:
            job = db.execute("SELECT * FROM org_coding").fetchone()
            self.assertEqual((job["status"], job["submit_pr"]), ("queued", 1))
            self.assertIn("Inferred feedback only", job["description"])
            self.assertNotIn("SampleOrchid", job["description"])
            self.assertIn("must fail on the base", job["description"])
            self.assertNotIn("NOT-FOR-SHARING", job["description"])
        name = "tests/test_context.py"
        check = """import unittest
from editor import hint

class Context(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(hint(""), "check context")
"""
        def engineer(kind, model, context, schema, instructions, **options):
            self.assertEqual(kind, "engineering_issue")
            self.assertNotIn("NOT-FOR-SHARING", json.dumps(context))
            options["before_send"]()
            return dict(changes=[dict(path="editor.py",before="return ''",
                                       content="return 'check context' if not body else ''"),
                                 dict(path=name, before="", content=check)], tests=[name],
                        title="Show a missing context hint", summary="Add a regression for absent context.",
                        drafts=[],read=[],search=[]), (14, 9)

        steps = []
        def isolated(folder, job, tests, extra, guard):
            guard()
            self.assertEqual(tests, [name])
            self.assertEqual((folder/"src"/name).read_text(), check)
            self.assertEqual("check context" in (folder/"src/editor.py").read_text(), job != "reproduction")
            steps.append(job)
            return int(job == "reproduction"), b"synthetic", b"identity"

        def submit(work, **kw):
            kw["guard"]()
            self.assertEqual(steps, list(org_engineering._LOCAL))
            self.assertEqual(org_engineering._head(work), kw["head"])
            self.assertEqual(kw["repo"], improve.REPO)
            return dict(number=7,url="https://github.com/"+improve.REPO+"/pull/7",head=kw["head"])

        # Exercise the shared verifier with our synthetic launcher. The real
        # desktop launcher requires macOS and is unavailable in hosted CI.
        def verify(*args):
            return org_ci._run(*args, launch=isolated)

        with patch.object(codex_runner, "request", side_effect=engineer), \
                patch.object(org_ci, "run", side_effect=verify), \
                patch("studio.org_pull.submit", side_effect=submit) as post:
            self.assertTrue(org_runtime.process_one(self.f.swarm, clock=lambda: NOW+10))
            post.assert_called_once()
        self.f.restart()
        state = organization.read(self.f.swarm, "studio", now=NOW+20)["cases"]["improvement"]
        self.assertEqual(state["last_job"]["status"], "opened")
        self.assertEqual(state["last_job"]["owner_review"], "pending")
        self.assertEqual(state["voice"]["week"]["feedback"]["lost_context"], 3)
        with store.database(self.f.path) as db:
            ctx, spec = self.f.prompt(db, NOW+20)
            self.assertIn("voice_signals", ctx)
            self.assertNotIn("improve_studio", spec["properties"])
        self.assertEqual((self.f.source/"editor.py").read_text(), "def hint(body): return ''\n")
