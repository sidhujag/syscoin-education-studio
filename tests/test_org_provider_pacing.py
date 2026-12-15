"""Owner messages can pass hourly pacing once a real provider hold ends."""

from unittest import TestCase

from studio import org_runtime as runtime, org_store as store
from studio.swarm import StepError
from tests import test_org_runtime as scripted


class ProviderPacing(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def hourly_with_owner_message(self):
        f = self.f
        f.update("UPDATE org_control SET budget=48")
        for _ in range(5):
            self.assertTrue(f.tick(after=6))
        f.owner_action("message", member_id="engineering", body="Check this example.")

        def interrupted():
            raise StepError("Synthetic interruption.", wait=60, usage=scripted.USAGE)

        # The sixth call starts the hourly hold. The original owner message
        # remains unread while the member waits 15 minutes before retrying.
        self.assertTrue(f.tick(after=6, during=interrupted))
        self.assertEqual(f.sent[-1]["you"]["id"], "engineering")
        self.assertFalse(f.tick(after=60))
        ctl = f.one("SELECT issue,next_at FROM org_control")
        self.assertEqual(ctl["issue"], runtime._HOURLY)
        self.assertGreater(ctl["next_at"], f.now + 900)
        self.assertEqual(f.usage()["calls"], 6)

    def test_busy_priority_turn_waits_seconds_instead_of_inheriting_hourly_pacing(self):
        self.hourly_with_owner_message()
        f = self.f

        def busy():
            raise StepError("A Codex task is in progress.", wait=8, retryable=True, unspent=True)

        self.assertTrue(f.tick(after=840, before=busy))
        self.assertEqual((len(f.sent), f.usage()["calls"]), (6, 6))
        self.assertEqual(f.one("SELECT failures FROM org_control")[0], 1)
        f.restart()
        self.assertFalse(f.tick(after=7))
        self.assertTrue(f.tick(after=3))
        self.assertEqual(f.sent[-1]["you"]["id"], "engineering")
        self.assertEqual((len(f.sent), f.usage()["calls"]), (7, 7))
        self.assertFalse(f.tick(after=5))  # Ordinary work is still paced.

    def test_charged_priority_failure_preserves_its_own_hold_for_other_owner_mail(self):
        self.hourly_with_owner_message()
        f = self.f

        def failed_after_send():
            raise StepError("Synthetic failure after submission.", wait=60)

        self.assertTrue(f.tick(after=840, during=failed_after_send))
        self.assertEqual(f.sent[-1]["you"]["id"], "engineering")
        self.assertEqual((f.usage()["calls"], f.usage()["awaiting"]), (7, 1))
        self.assertEqual(f.one("SELECT failures FROM org_control")[0], 2)
        f.owner_action("message", member_id="protocol", body="Which date is correct?")
        f.restart()
        self.assertFalse(f.tick(after=59))
        self.assertTrue(f.tick(after=1))
        self.assertEqual(f.sent[-1]["you"]["id"], "protocol")
        self.assertEqual((len(f.sent), f.usage()["calls"], f.usage()["awaiting"]), (8, 8, 1))
        self.assertFalse(f.tick(after=5))

    def test_receipt_with_usage_cannot_refund_a_submitted_call(self):
        f = self.f
        with store.database(f.path, write=True) as db:
            key, _, _ = runtime._reserve(db, store.settings(db), "coordinator", f.now)
        runtime._sending(f.path, key, f.now)
        with store.database(f.path, write=True) as db:
            runtime._receipt(db, key, f.now, scripted.USAGE, "failed", unspent=True)
            runtime._receipt(db, key, f.now, None, "completed", unspent=True)
        f.restart()
        row = f.one("SELECT status,charged,input_tokens,output_tokens FROM org_turns")
        self.assertEqual(tuple(row), ("failed", 1, *scripted.USAGE))
        used = f.usage()
        self.assertEqual((used["calls"], used["awaiting"], used["input_tokens"], used["output_tokens"]),
                         (1, 0, *scripted.USAGE))

    def test_repeated_preflight_failure_adapts_across_restart_then_resets(self):
        f = self.f

        def unavailable():
            raise StepError("Busy", unspent=True, retryable=True, wait=8)

        for expected in (10, 20, 40, 80, 160, 300, 300):
            self.assertTrue(f.tick(before=unavailable))
            self.assertEqual(tuple(f.one("SELECT next_at,failures,enabled FROM org_control")),
                             (f.now + expected, 0, 1))
            f.restart()
            self.assertFalse(f.tick(after=expected-1))
            f.now += 1
        self.assertEqual(f.usage()["calls"], 0)
        self.assertTrue(f.tick())
        self.assertEqual(f.usage()["calls"], 1)
        self.assertTrue(f.tick(after=5, before=unavailable))
        self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+10)

    def test_adaptive_wait_never_shortens_a_real_limit_and_resets_on_new_start(self):
        f = self.f

        def limited():
            raise StepError("Busy", unspent=True, wait=700)

        for _ in range(2):
            self.assertTrue(f.tick(before=limited))
            self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+700)
            f.now += 700
        f.owner_action("stop")
        f.owner_action("start")
        self.assertTrue(f.tick(before=self.busy))
        self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+10)

    @staticmethod
    def busy():
        raise StepError("Busy", unspent=True, wait=8)

    def test_disconnect_never_resends_or_teaches_an_unrelated_writing_lesson(self):
        f = self.f
        f.update("UPDATE org_control SET budget=1")
        f.ask("engineering")

        def failed():
            raise StepError("Codex lost the connection before the reply finished.", retryable=True)

        self.assertTrue(f.tick(during=failed))
        f.restart()
        self.assertFalse(f.tick(after=3600))
        self.assertEqual((f.request.call_count, len(f.sent), f.usage()["awaiting"]), (1, 1, 1))
        row = f.one("SELECT id,result,charged FROM org_turns")
        self.assertIn("lost the connection", row["result"])
        self.assertIn("Token usage was not reported", row["result"])
        self.assertEqual(row["charged"], 1)
        with store.database(f.path) as db:
            self.assertEqual(runtime._repair_hint(db, "engineering", row["id"]+1), "")

    def test_usage_beats_conflicting_refund_flag_in_status_too(self):
        f = self.f

        def failed():
            raise StepError("private", unspent=True, usage=scripted.USAGE)

        self.assertTrue(f.tick(during=failed))
        row = f.one("SELECT failures,issue FROM org_control")
        self.assertEqual((f.usage()["calls"], row["failures"]), (1, 1))
        self.assertNotEqual(row["issue"], runtime._PROVIDER_WAIT)
        self.assertNotIn("private", row["issue"])

    def test_explicitly_local_zero_cost_response_releases_only_its_own_slot(self):
        f = self.f
        for local in (True, False):
            with store.database(f.path, write=True) as db:
                key, _, _ = runtime._reserve(db, store.settings(db), "coordinator", f.now)
            runtime._sending(f.path, key, f.now)
            with store.database(f.path, write=True) as db:
                runtime._receipt(db, key, f.now, (0, 0), "completed", "Standup reply", unspent=local)
        self.assertEqual([r[0] for r in f.rows("SELECT charged FROM org_turns ORDER BY id")], [0, 1])
        self.assertEqual(f.usage()["calls"], 1)

    def test_prolonged_contention_stays_capped_until_an_idle_gap(self):
        f = self.f
        for expected in (10, 20, 40, 80, 160) + (300,)*12:
            self.assertTrue(f.tick(before=self.busy))
            self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+expected)
            f.now += expected+1
        f.restart()
        self.assertTrue(f.tick(after=901, before=self.busy))
        self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+10)
        self.assertEqual(f.usage()["calls"], 0)

    def test_concurrent_refusals_in_reverse_reservation_order(self):
        f = self.f
        f.swarm.org_parallelism = 3
        with store.database(f.path, write=True) as db:
            ids = [runtime._claim(db, f.swarm.models, f.now, swarm=f.swarm)[0] for _ in range(3)]
        for key, delay in zip(reversed(ids), (10,20,40)):
            runtime._fail(f.path, key, f.now, runtime._PROVIDER_WAIT, wait=8, unspent=True)
            self.assertEqual(f.one("SELECT next_at FROM org_control")[0], f.now+delay)
        self.assertEqual(f.usage()["calls"], 0)


class QuestionReceipts(TestCase):
    def setUp(self):
        from tests import test_org_room
        self.t = test_org_room.StandupTests()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()

    def test_ambiguous_answer_has_a_warning_and_an_idempotent_receipt(self):
        t = self.t
        ident = t.ask(request_id="same-request")
        version = t.version()

        def disconnect():
            raise StepError("Codex lost the connection before the reply finished.")

        self.assertTrue(t.f.tick(during=disconnect))
        t.f.restart()
        row, = t.room()["items"]
        self.assertEqual((row["request_id"], row["status"]), ("same-request", "cancelled"))
        self.assertIn("lost the connection", row["issue"])
        self.assertIn("Token usage was not reported", row["issue"])
        self.assertIn("new call", row["issue"])
        self.assertEqual(t.ask(request_id="same-request", version=version), ident)
        self.assertFalse(t.f.tick(after=3600))
        self.assertEqual((t.f.request.call_count, t.f.usage()["awaiting"]), (1, 1))

    def test_preflight_and_receipted_failures_have_distinct_safe_labels(self):
        t = self.t
        for unspent, expected in ((True, "No model call"), (False, "reported usage")):
            def fail():
                raise StepError("Private provider detail", unspent=unspent,
                                usage=None if unspent else scripted.USAGE)
            t.ask()
            self.assertTrue(t.f.tick(**{"before" if unspent else "during":fail}))
            issue = t.room()["items"][0]["issue"]
            self.assertIn(expected, issue)
            self.assertNotIn("Private provider detail", issue)
        self.assertEqual((t.f.usage()["calls"], t.f.usage()["awaiting"]), (1, 0))

    def test_late_error_preserves_owner_cancellation(self):
        t = self.t
        ident = t.ask()

        def cancel():
            t.act("cancel_ask", item_id=ident)
            raise StepError("Codex lost the connection before the reply finished.")

        self.assertTrue(t.f.tick(during=cancel))
        self.assertEqual(t.room()["items"][0]["issue"], "Reply cancelled.")
        self.assertEqual(t.f.usage()["awaiting"], 1)
