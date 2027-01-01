"""A new decision after a refused write must still have a current request."""
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_initiative as initiative


class BoardNotices(TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE person(epoch INTEGER, paused INTEGER, identity TEXT);
            INSERT INTO person VALUES (1,0,'fixture');
            CREATE TABLE agent_model_grants(actor TEXT,route TEXT,generation INTEGER);
            INSERT INTO agent_model_grants VALUES ('me','llama:offline',1);
        """)
        self.agent = SimpleNamespace(actor="me", identity="fixture", path=":memory:", store=lambda **_: db)
        link = ["workspace", "slot"]
        initiative._save(db, "test", dict(member="me", grant="board", goal="build", objective="Review the build",
            focus="Read the log", oversee=True, calls=6, allow_paid=False, link=link))
        self.rows, self.writes = [], []
        route = dict(available=True, structured=True, route="llama:offline", effort="")
        for module, name, value in (
            (initiative.work, "_link", link), (initiative.work, "_worker", self),
            (initiative.supervision, "snapshot", None), (initiative.attention, "plan", None),
            (initiative.ai, "choose", route), (initiative.ai, "receipt", None),
            (initiative.agent_store, "database", db),
        ):
            self.enterContext(patch.object(module, name, return_value=value))

    def add(self, *, team=False, author="peer", **task):
        key = len(self.rows) + 1
        row = dict(id=key, actor=author, name=author, kind="opportunity", title="Build", body="Check the log",
            target=0, state="open", exclusive=False, expected="Log", source="", format="", result="",
            checks=0, uses=0, reason="", audience="team" if team else "studio",
            task=dict(dict(state="open", stamp="first", commitments=[], offers={}), **task))
        self.rows.append(row)
        return row["task"]

    def pages(self, *, grant):
        yield dict(actor="me", goal="build", records=self.rows[::-1])

    def publish(self, item, **kw):
        self.writes.append((item["target"], item["title"]))
        return dict(id=20)

    def task(self, *, target, stamp, step, **kw):
        task = self.rows[target-1]["task"]
        self.assertEqual(stamp, task["stamp"])
        self.assertIn(step, task["offers"])
        self.writes.append((target, step))
        task.update(offers={}, curation=None, commitments=[])
        return dict(id=21)

    def wake(self, action="skip", title="", during=None):
        def choose(*args, personal, **kw):
            if action != "skip":
                self.assertIn(action, personal.methods)
            if during:
                during()
            return dict(state="completed", proposal=dict(action=action, title=title, text="Checked."))
        with patch.object(initiative.ai, "infer", side_effect=choose):
            return initiative.idle(self.agent)

    def test_cancelled_transfer_restores_public_interest(self):
        self._cancelled_transfer(False)

    def test_cancelled_transfer_restores_team_interest(self):
        self._cancelled_transfer(True)

    def _cancelled_transfer(self,team):
        worker=dict(member="ben",state="working",at=2,output=0)
        interest=dict(member="dan",state="interested",at=3,interest=3,output=0)
        task=self.add(team=team,commitments=[
            dict(member="ann",state="working",at=1,help_id=1,output=0),worker,
            dict(interest,state="offered",offer_id=4,from_member="ben",at=4),
            dict(member="cal",state="submitted",at=6,submission=6,output=0)],
            offers=dict(offer=["eli"],changes=["cal"],approve=["cal"]))
        self.assertEqual(self.wake("reply_1","Help for Ann"),"ready")
        self.assertEqual(self.wake(),"ready")  # skip the outstanding review
        self.assertEqual(self.wake(),"waiting")
        # The sender withdrew. Only now can the manager invite Dan.
        worker.update(state="declined",at=7)
        task["commitments"][2]=interest
        task["offers"]["offer"].append("dan")
        task.update(stamp="new")
        self.assertEqual(self.wake("offer_1","dan"),"ready")
        self.assertEqual(self.writes,[(1,"Help for Ann"),(1,"offer")])
        self.assertEqual(self.wake(),"waiting")

    def test_stale_team_answer_rechecks_the_current_question(self):
        task = self.add(team=True, author="me", offers={"answer":[""]},
            curation=dict(id=7, step="question", actor="manager"))
        self.assertEqual(self.wake("answer_1", during=lambda: task.update(stamp="changed")), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake("answer_1"), "ready")
        self.assertEqual(self.writes, [(1, "answer")])
        self.assertEqual(self.wake(), "waiting")

    def test_stale_reply_and_independent_invitation(self):
        task = self.add(offers={"useful":[""]},
            commitments=[dict(member="worker", state="working", at=1, help_id=5, output=0)])
        self.add(offers={"accept":[""], "decline":[""]},
            commitments=[dict(member="me", state="offered", at=2, offer_id=6, output=0)])
        self.assertEqual(self.wake("reply_1", "Old", during=lambda: task.update(stamp="changed")), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake("decline_2"), "ready")
        self.assertEqual(self.wake("reply_1", "Fresh"), "ready")
        self.assertEqual(self.writes, [(2, "decline"), (1, "Fresh")])
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.db.execute("SELECT spent FROM peer_initiative").fetchone()[0], 3)

    def test_same_task_help_reply_leaves_the_authors_answer_for_review(self):
        self.add(offers={"question":[""], "useful":[""]},
            curation=dict(id=3, step="answer", actor="peer"),
            commitments=[dict(member="worker", state="working", at=1, help_id=5, output=0)])
        self.assertEqual(self.wake("reply_1", "Help"), "ready")
        self.assertEqual(self.wake("question_1"), "ready")
        self.assertEqual(self.writes, [(1, "Help"), (1, "question")])
        self.assertEqual(self.wake(), "waiting")

    def test_same_task_help_does_not_consume_own_promised_work(self):
        self.add(offers={"submit":[""], "decline":[""]}, commitments=[
            dict(member="worker", state="working", at=1, help_id=5, output=0),
            dict(member="me", state="working", at=2, start_id=8, output=0)])
        self.db.execute("INSERT INTO peer_supervision VALUES('test',?)", (initiative.digest(["undertook", 1, 8]),))
        self.assertEqual(self.wake("reply_1", "Help"), "ready")
        self.assertEqual(self.wake("decline_1"), "ready")
        self.assertEqual(self.wake(), "waiting")

    def test_same_task_requests_stay_independent_after_interruption(self):
        task = self.add(team=True, offers={"useful":[""]}, commitments=[
            dict(member=name, state="working", at=i, help_id=i, output=0)
            for i,name in [(7,"Bo"), (9,"Kai")]])
        self.assertEqual(self.wake("reply_1_help_9", "Old", during=lambda: task.update(stamp="new")), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake("reply_1", "General discussion"), "ready")
        self.assertEqual(self.wake("reply_1_help_9", "Kai"), "ready")
        self.assertEqual(self.wake("reply_1_help_7", "Bo"), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(1,"General discussion"), (1,"Kai"), (1,"Bo")])

    def test_fifth_public_request_moves_into_view_and_remaining_choices_are_optional(self):
        self.add(offers={"useful":[""]}, commitments=[
            dict(member=f"worker-{i}", state="working", at=i, help_id=i, output=0) for i in range(1,6)])
        self.assertEqual(self.wake("reply_1_help_3", "Third"), "ready")
        self.assertEqual(self.wake("reply_1_help_5", "Fifth"), "ready")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(1,"Third"), (1,"Fifth")])

    def test_invalid_decline_leaves_invitation_and_help_on_one_task(self):
        self.add(offers={"accept":[""], "decline":[""]}, commitments=[
            dict(member="me", state="offered", at=1, offer_id=5, output=0),
            dict(member="worker", state="working", at=2, help_id=6, output=0)])
        self.assertEqual(self.wake("decline_1", "Unlisted"), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake("reply_1", "Assistance"), "ready")
        self.assertEqual(self.wake("decline_1"), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(1, "Assistance"), (1, "decline")])

    def test_invalid_team_accept_leaves_decision_until_explicit_skip(self):
        self.add(team=True, offers={"accept":[""], "decline":[""]},
            commitments=[dict(member="me", state="offered", at=1, offer_id=5, output=0)])
        self.assertEqual(self.wake("accept_1", "Unlisted"), "ready")
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertFalse(self.writes)
        self.assertEqual(self.db.execute("SELECT spent FROM peer_initiative").fetchone()[0], 2)

    def test_suppressed_reply_is_not_an_explicit_skip_on_fresh_help(self):
        task = self.add(offers={"useful":[""]},
            commitments=[dict(member="worker", state="working", at=1, help_id=5, output=0)])
        self.assertEqual(self.wake("reply_1", "Quota"), "ready")
        prior = dict(self.rows[0], actor="me", kind="record", id=2, target=1, title="Quota",
                     body="Checked.", state="active")
        del prior["task"]
        self.rows.append(prior)
        task["commitments"].append(dict(member="other", state="working", at=2, help_id=6, output=0))
        self.assertEqual(self.wake("reply_1", "Quota"), "ready")
        self.assertEqual(self.writes, [(1, "Quota")])
        self.assertEqual(self.wake("reply_1_help_6", "More"), "ready")
        self.assertEqual(self.writes, [(1, "Quota"), (1, "More")])
        self.assertEqual(self.wake(), "waiting")

    def test_failed_decision_leaves_both_requests_without_replaying_a_write(self):
        for name in ("Bo", "Kai"):
            self.add(offers={"useful":[""]}, commitments=[
                dict(member=name, state="working", at=1, help_id=len(self.rows)+1, output=0)])
        with patch.object(initiative.ai, "infer", return_value=dict(state="failed", proposal=None)):
            self.assertEqual(initiative.idle(self.agent), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake("reply_2", "Second"), "ready")
        self.assertEqual(self.wake("reply_1", "First"), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(2, "Second"), (1, "First")])

    def test_suppressed_targeted_reply_leaves_exact_help_open(self):
        task = self.add(offers={"useful":[""]},
            commitments=[dict(member="worker", state="working", at=1, help_id=5, output=0)])
        self.assertEqual(self.wake("reply_1", "Quota"), "ready")
        prior = dict(self.rows[0], actor="me", kind="record", id=2, target=1, title="Quota",
                     body="Checked.", state="active", reply_to_help=5)
        del prior["task"]
        self.rows.append(prior)
        task["commitments"].append(dict(member="other", state="working", at=2, help_id=6, output=0))
        # A separately published current exact answer is visible before our
        # local notice is considered. Same words for request 5 are not that answer.
        self.rows.append(dict(prior,id=3,reply_to_help=6))
        self.assertEqual(self.wake("reply_1_help_6", "Quota"), "ready")
        self.assertEqual(self.writes, [(1,"Quota")])
        self.assertEqual(self.wake("reply_1_help_6", "More"), "ready")
        self.assertEqual(self.writes, [(1,"Quota"),(1,"More")])
        self.assertEqual(self.wake(), "waiting")

    def test_privacy_suppression_leaves_invitation_until_deliberate_skip(self):
        self.add(offers={"accept":[""], "decline":[""]},
            commitments=[dict(member="me", state="offered", at=1, offer_id=5, output=0)])
        pages=self.pages
        self.pages=lambda **kwargs:(dict(page,role_brief="Checked.") for page in pages(**kwargs))
        self.assertEqual(self.wake("decline_1"), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")


class NativeBoardNotices(TestCase):
    """Run native tool settlement and cold worker polls against an in-memory board."""
    add = BoardNotices.add
    pages = BoardNotices.pages
    publish = BoardNotices.publish
    task = BoardNotices.task

    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_local, agent_models
        from studio.agent import Agent

        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.object(agent_local, "now", return_value=1800000000))
        self.model = self.enterContext(patch.object(agent_models, "complete"))
        self.rows, self.writes = [], []
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.agent = Agent.create(self.path, "Worker")
        route, link = "llama:offline", ["workspace", "slot"]
        with self.agent.store(write=True) as db:
            initiative.ai.grant(db, self.agent.actor, route=route, payer="own", calls=12, private=True)
            initiative._save(db, "test", dict(member="me", grant="board", goal="build",
                objective="Check the build", focus="Read the log", oversee=True, calls=6, allow_paid=False, link=link))
        self.agent.continuation(dict(route=route, effort="low", steps=4, budget_micros=0))
        self.agent.prefer(route)
        self.enterContext(patch.object(initiative.work, "_link", return_value=link))
        self.enterContext(patch.object(initiative.work, "_worker", return_value=self))
        self.notice = self.enterContext(patch.object(initiative.supervision, "notice", return_value=dict(offered={})))

    def wake(self, *calls, preamble=""):
        from studio import agent_models
        from studio.agent import Agent

        self.agent = Agent(self.path)
        tools = tuple(dict(id=f"call-{i}", name=name, arguments=args) for i,(name,args) in enumerate(calls))
        self.model.return_value = (agent_models.NativeTurn(preamble if tools else "No reply needed.", tools or None), (30,8))
        return initiative.idle(self.agent)

    def pair(self, team):
        self.add(team=team, offers={"useful":[""]}, commitments=[
            dict(member=name, state="working", at=i, help_id=i, output=0) for i,name in [(5,"Bo"), (6,"Kai")]])

    def timer(self):
        return "schedule_reminder", dict(at=1800000060, reason="Check the log later")

    def board(self, action, title=""):
        return "board_action", dict(choice=action, title=title, text="Checked.")

    def check_local_only(self, team, valid):
        from studio import agent_reminders

        self.pair(team)
        self.assertEqual(self.wake(self.timer() if valid else ("schedule_reminder", {})), "ready")
        self.assertFalse(self.writes)
        with self.agent.store() as db:
            self.assertEqual(len(agent_reminders.pending(db)), int(valid))
            self.assertEqual(db.execute("SELECT spent FROM peer_initiative").fetchone()[0], 1)
        self.assertEqual(self.wake(self.board("reply_1_help_6", "Kai")), "ready")
        self.assertEqual(self.wake(self.board("reply_1_help_5", "Bo")), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(self.writes, [(1,"Kai"), (1,"Bo")])

    def test_public_requests_survive_rejected_timer(self):
        self.check_local_only(team=False, valid=False)

    def test_team_requests_survive_successful_timer(self):
        self.check_local_only(team=True, valid=True)

    def test_private_note_does_not_settle_isolated_invitation(self):
        from studio import agent_notepad

        self.agent.memory(enabled=True)
        self.add(team=True, offers={"accept":[""], "decline":[""]},
            commitments=[dict(member="me", state="offered", at=1, offer_id=5, output=0)])
        self.assertEqual(self.wake(("write_notepad", dict(text="Read my notes later."))), "ready")
        with self.agent.store() as db:
            note = db.execute("SELECT text FROM memories WHERE id=?", (agent_notepad.ID,)).fetchone()
            self.assertEqual(note[0], "Read my notes later.")
        self.assertEqual(self.wake(self.board("decline_1")), "ready")
        self.assertEqual(self.writes, [(1,"decline")])
        self.assertEqual(self.wake(), "waiting")

    def test_local_timer_does_not_settle_resource_review(self):
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.notice.return_value = dict(offered={"event:7":"stamp"}, page=dict(events=[dict(id=7)]))
        self.assertEqual(self.wake(self.timer()), "ready")
        self.assertEqual(self.wake(), "ready")
        self.assertIn("restrict_resource", [f["name"] for f in self.model.call_args.kwargs["functions"]])
        self.assertEqual(self.wake(), "waiting")

    def test_reply_with_timer_then_deliberate_skip_is_quiet(self):
        self.pair(False)
        self.assertEqual(self.wake(self.timer(), self.board("reply_1_help_6", "Kai")), "ready")
        self.assertEqual(self.writes, [(1,"Kai")])
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 2)

    def test_team_skip_settles_the_displayed_page(self):
        self.pair(True)
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertFalse(self.writes)
        self.assertEqual(self.model.call_count, 1)

    def test_timer_on_an_empty_board_does_not_start_a_poll_loop(self):
        self.assertEqual(self.wake(self.timer()), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 1)

    def test_timer_does_not_rearm_an_ordinary_public_listing(self):
        self.add(offers={"useful":[""]})
        self.assertEqual(self.wake(self.timer()), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 1)

    def test_reflection_is_private_and_leaves_both_questions_open(self):
        self.agent.memory(enabled=True)
        self.pair(False)
        note = dict(topic="Build log", insight="Check the last build before advising.",
                    summary="Compare the last build.", feeling="", performance=None, importance="normal")
        self.assertEqual(self.wake(("remember_reflection", note)), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.wake(self.board("reply_1_help_5", "Bo")), "ready")
        self.assertEqual(self.wake(self.board("reply_1_help_6", "Kai")), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(1,"Bo"), (1,"Kai")])
        self.assertEqual(self.agent.reflections("Build log")[0]["insight"], note["insight"])

    def check_rejected_reflection(self, team):
        self.agent.memory(enabled=True)
        self.pair(team)
        rejected = ("remember_reflection", dict(topic="Incomplete"))
        self.assertEqual(self.wake(rejected, preamble="I will check my notes first."), "ready")
        self.assertFalse(self.writes)
        self.assertEqual(self.agent.reflections(), [])
        # A real board choice in the same turn still settles only that request.
        self.assertEqual(self.wake(rejected, self.board("reply_1_help_6", "Kai"), preamble="Checking."), "ready")
        self.assertEqual(self.wake(self.board("reply_1_help_5", "Bo")), "ready")
        self.assertEqual(self.writes, [(1,"Kai"), (1,"Bo")])
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertEqual(initiative.status(self.agent, "test")["calls"], 3)
        self.assertEqual(self.agent.reflections(), [])

    def test_rejected_reflection_does_not_skip_public_requests(self):
        self.check_rejected_reflection(False)

    def test_rejected_reflection_does_not_skip_team_requests(self):
        self.check_rejected_reflection(True)

    def test_team_opening_still_offers_its_review_after_a_timer(self):
        self.add(team=True, offers={"useful":[""]})
        self.assertEqual(self.wake(self.timer()), "ready")
        self.assertEqual(self.wake(self.board("useful_1")), "ready")
        self.assertEqual(self.writes, [(1,"useful")])
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 2)

    def start_check(self, calls=4):
        initiative.status(self.agent, "test", stop=True)
        with self.agent.store(write=True) as db:
            initiative._save(db, "check", dict(member="me", grant="board", goal="build",
                objective="Check the build", focus="Read the log", oversee=True, calls=calls,
                allow_paid=False, link=["workspace","slot"], revisit=True))
        check = ("schedule_revisit", dict(minutes=30, purpose="Check the log again"))
        self.assertEqual(self.wake(check), "ready")
        due = initiative.status(self.agent, "check")["revisit_at"]
        self.assertEqual(due, 1800001800)
        return self.add(offers={"useful":[""]}), due

    def check_due_once(self, due):
        from studio import agent_local

        self.assertEqual(initiative.status(self.agent, "check")["revisit_at"], due)
        self.assertEqual(self.wake(), "waiting")
        with patch.object(agent_local, "now", return_value=due):
            self.assertEqual(self.wake(), "ready")
            self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertFalse(self.writes)

    def test_private_attempt_leaves_a_future_public_check_due_once(self):
        _,due = self.start_check()
        self.assertEqual(self.wake(("schedule_reminder", {})), "ready")
        self.check_due_once(due)

    def test_valid_private_timer_leaves_a_future_public_check_due_once(self):
        _,due = self.start_check()
        self.assertEqual(self.wake(self.timer()), "ready")
        self.assertEqual(initiative.status(self.agent, "check")["last"], "local")
        self.check_due_once(due)

    def test_invalid_recipient_preserves_future_public_check(self):
        _,due = self.start_check()
        action = dict(choice="useful_1", title="Unlisted", text="Checked.", revisit=None)
        self.assertEqual(self.wake(("board_action", action)), "ready")
        self.assertEqual(initiative.status(self.agent, "check")["last"], "invalid")
        self.check_due_once(due)

    def test_stale_action_preserves_future_public_check(self):
        task,due = self.start_check()
        def changed(*args, **kwargs):
            task["stamp"] = "changed during decision"
            return self.model.return_value
        self.model.side_effect = changed
        action = dict(choice="useful_1", title="", text="Checked.", revisit=None)
        self.assertEqual(self.wake(("board_action", action)), "ready")
        self.model.side_effect = None
        self.assertEqual(initiative.status(self.agent, "check")["last"], "stale")
        self.check_due_once(due)

    def test_suppressed_action_is_not_a_deliberate_pass(self):
        _,due = self.start_check()
        self.enterContext(patch.object(initiative.agent_memory, "advice", return_value="Private guidance"))
        action = dict(choice="reply_1", title="From notes", text="Private guidance", revisit=None)
        self.assertEqual(self.wake(("board_action", action)), "ready")
        self.assertEqual(initiative.status(self.agent, "check")["last"], "skip")
        self.check_due_once(due)

    def test_invalid_last_action_cannot_extend_the_allowance(self):
        self.start_check(calls=2)
        action = dict(choice="useful_1", title="Unlisted", text="Checked.", revisit=None)
        self.assertEqual(self.wake(("board_action", action)), "completed")
        self.assertEqual(initiative.status(self.agent, "check")["revisit_at"], 0)
        self.assertEqual(self.wake(), "idle")
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.writes)

    def test_private_turns_cannot_extend_the_board_limit(self):
        self.pair(True)
        self.assertEqual([self.wake(self.timer()) for _ in range(6)], ["ready"] * 5 + ["completed"])
        self.assertEqual(self.wake(self.board("reply_1_help_6", "Kai")), "idle")
        self.assertEqual(self.model.call_count, 6)
        self.assertEqual(initiative.status(self.agent, "test")["calls"], 6)
        self.assertFalse(self.writes)

    def test_failed_resource_review_leaves_review_and_both_questions_open(self):
        from studio import agent_models
        from studio.agent import Agent

        self.pair(True)
        self.notice.return_value = dict(offered={"event:7":"stamp"}, page=dict(events=[dict(id=7)]))
        self.model.return_value = agent_models.NativeTurn(""), (30,8)
        self.assertEqual(initiative.idle(Agent(self.path)), "ready")
        self.assertEqual(initiative.status(self.agent, "test")["last"], "failed")
        self.assertEqual(self.wake(), "ready")
        self.assertIn("restrict_resource", [f["name"] for f in self.model.call_args.kwargs["functions"]])
        self.assertEqual(self.wake(self.board("reply_1_help_5", "Bo")), "ready")
        self.assertEqual(self.wake(self.board("reply_1_help_6", "Kai")), "ready")
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.writes, [(1,"Bo"), (1,"Kai")])
        self.assertEqual(self.model.call_count, 4)

    def test_failed_public_response_cannot_replace_an_existing_check(self):
        from studio import agent_models
        from studio.agent import Agent

        _,due = self.start_check()
        self.model.return_value = agent_models.NativeTurn(""), (30,8)
        self.assertEqual(initiative.idle(Agent(self.path)), "ready")
        self.assertEqual(initiative.status(self.agent, "check")["last"], "failed")
        self.check_due_once(due)

    def resource_pair(self):
        self.notice.return_value = dict(offered={"event:3":"use","grant:5":"cpu"},
            page=dict(events=[dict(id=3)], grants=[dict(id=5)]))
        return ("restrict_resource", dict(target="event:3", reason="Excessive use"))

    def test_recovered_restriction_leaves_unrelated_grant_available_once(self):
        event = self.resource_pair()
        grant = ("restrict_resource", dict(target="grant:5", reason="Capacity pressure"))
        with patch.object(self, "_send", create=True, side_effect=[
                TimeoutError, dict(committed=True, result=dict(state="restricted")), dict(state="revoked")]) as send:
            with self.assertRaises(TimeoutError):
                self.wake(event)
            self.assertEqual(self.wake(), "ready")
            self.assertEqual(self.model.call_count, 1)
            self.assertEqual(self.wake(grant), "ready")
        requests = [call.args[0] for call in send.call_args_list]
        self.assertEqual([r["action"] for r in requests], ["supervise","receipt","supervise"])
        self.assertEqual(requests[0]["operation"],requests[1]["operation"])
        self.assertEqual([requests[0]["stamp"],requests[2]["stamp"]], ["use","cpu"])
        self.assertEqual(self.wake(), "ready")  # First board view.
        self.assertEqual(self.wake(), "waiting")

    def test_stale_restriction_preserves_both_targets_until_deliberate_skip(self):
        event = self.resource_pair()
        with patch.object(self, "_send", create=True, return_value=dict(state="stale")):
            self.assertEqual(self.wake(event), "ready")
        self.assertEqual(self.wake(), "ready")
        tools = {f["name"]:f["parameters"]["properties"] for f in self.model.call_args.kwargs["functions"]}
        self.assertIn("restrict_resource", tools)
        self.assertEqual(set(tools["restrict_resource"]["target"]["enum"]), {"event:3","grant:5"})
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(), "waiting")

    def test_older_eligible_interests_reach_both_review_pages(self):
        import json
        names = [f"worker-{i}" for i in range(6)]
        for team, start in ((True,10),(False,20)):
            items = [dict(member=name,state="interested",at=i+1,interest=start+i,output=0)
                     for i,name in enumerate(names)]
            # An old expression of interest can outlive eligibility for an offer.
            items.append(dict(member="former",state="declined",at=0,interest=start+6,output=0))
            items.append(dict(member="author",state="submitted",at=9,submission=start+7,output=0))
            self.add(team=team,commitments=items,
                     offers=dict(offer=names,changes=["author"],approve=["author"]))
        shown = {1:set(),2:set()}
        for _ in range(4):
            self.assertEqual(self.wake(), "ready")
            card, = json.loads(self.model.call_args.args[1])["records"]
            self.assertEqual(card["task"]["offers"]["approve"], ["author"])
            shown[card["id"]].update(item["member"] for item in card["task"]["commitments"])
        self.assertEqual(shown, {key:set(names)|{"author"} for key in shown})
        self.assertEqual(self.wake(), "waiting")
        self.assertFalse(self.writes)

    def test_unavailable_interest_off_card_cannot_hide_older_public_request(self):
        self.add(offers={"offer":["early"]}, commitments=[
            dict(member="early",state="interested",at=1,interest=1,output=0)])
        for i in range(9):
            # Four current recipients fill the card. A fifth worker already volunteered.
            items = [dict(member=f"worker-{j}",state="interested",at=j,interest=10*i+10+j,output=0)
                     for j in range(5)]
            items[0]["state"] = "working"
            task = self.add(offers={"offer":[item["member"] for item in items[1:]]}, commitments=items)
        self.assertEqual(self.wake(), "ready")
        self.assertEqual(self.wake(self.board("offer_1","early")), "ready")
        self.assertEqual(self.wake(), "waiting")
        task["offers"]["offer"].append("worker-0")
        task["commitments"][0]["state"] = "interested"
        self.assertEqual(self.wake(self.board("offer_10","worker-0")), "ready")
        self.assertEqual(self.writes, [(1,"offer"), (10,"offer")])
        self.assertEqual(self.wake(), "waiting")

    def test_team_acceptance_does_not_repeat_manager_review(self):
        task = self.add(team=True,offers={"decline":[""],"useful":[""]}, commitments=[
            dict(member="me",state="offered",at=1,offer_id=17,output=0)])
        self.rows[0].update(exclusive=True,state="claimed")
        self.assertEqual(self.wake(), "ready")  # Decline only.
        self.assertEqual(self.wake(), "ready")  # Review the opening.
        self.assertEqual(self.wake(), "waiting")
        task["offers"]["accept"] = [""]
        task["stamp"] = "mine"
        self.assertEqual(self.wake(), "ready")
        self.assertIn("accept_1", initiative._actions(self.model.call_args.args[1]))
        self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertFalse(self.writes)

    def test_visible_limited_interest_consumes_the_displayed_reminder_once(self):
        import json
        from studio import agent_local

        task,due = self.start_check(calls=6)
        self.assertEqual(self.wake(self.timer()), "ready")  # Already saw this public card.
        task["commitments"].append(dict(member="Bo", state="working", at=2, interest=7, output=0))
        action = dict(choice="useful_1", title="Unlisted", text="Checked.", revisit=None)
        with patch.object(agent_local, "now", return_value=due):
            self.assertEqual(self.wake(("board_action", action)), "ready")
            page = json.loads(self.model.call_args.args[1])
            self.assertEqual(page["personal_reminder"], "Check the log again")
            status = initiative.status(self.agent, "check")
            self.assertEqual((status["last"], status["revisit_at"]), ("invalid", 0))
            self.assertEqual(self.wake(), "waiting")
            task["offers"]["offer"] = ["Bo"]
            task["commitments"][0]["state"] = "interested"
            self.assertEqual(self.wake(), "ready")
            self.assertNotIn("personal_reminder", json.loads(self.model.call_args.args[1]))
            self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 4)
        self.assertFalse(self.writes)

    def test_undispatched_check_survives_a_changed_card(self):
        import json
        from studio import agent_local

        task,due = self.start_check(calls=6)
        self.assertEqual(self.wake(self.timer()), "ready")
        with patch.object(agent_local, "now", return_value=due):
            with patch.object(initiative.ai, "infer", side_effect=OSError), self.assertRaises(OSError):
                self.wake()
        task.update(stamp="changed", commitments=[
            dict(member="Bo",state="working",at=3,output=0)])
        with patch.object(agent_local, "now", return_value=due+60):
            self.assertEqual(self.wake(), "ready")
            status = initiative.status(self.agent, "check")
            self.assertEqual((status["last"],status["calls"],status["revisit_at"]), ("stale",2,due))
            self.assertEqual(self.wake(), "ready")
            page = json.loads(self.model.call_args.args[1])
            self.assertEqual(page["personal_reminder"], "Check the log again")
            self.assertEqual(page["records"][0]["task"]["commitments"][0]["member"], "Bo")
            self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertFalse(self.writes)

    def test_dispatched_check_does_not_reopen_after_a_stale_receipt(self):
        from studio import agent_local

        task,due = self.start_check(calls=6)
        self.assertEqual(self.wake(self.timer()), "ready")
        infer = initiative.ai.infer
        def interrupted(*args, **kwargs):
            self.assertEqual(infer(*args, **kwargs)["state"], "completed")
            raise OSError
        with patch.object(agent_local, "now", return_value=due):
            choice = dict(choice="useful_1", title="", text="Checked.", revisit=None)
            with patch.object(initiative.ai, "infer", side_effect=interrupted), self.assertRaises(OSError):
                self.wake(("board_action", choice))
            status = initiative.status(self.agent, "check")
            self.assertEqual((status["receipt"],status["revisit_at"]), ("completed",0))
            task.update(stamp="changed", commitments=[
                dict(member="Bo",state="working",at=3,output=0)])
            self.assertEqual(self.wake(), "ready")
            status = initiative.status(self.agent, "check")
            self.assertEqual((status["last"],status["calls"],status["revisit_at"]), ("stale",3,0))
            self.assertEqual(self.wake(), "waiting")
        self.assertEqual(self.model.call_count, 3)
        self.assertFalse(self.writes)
