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
                     body="Checked.", state="active")
        del prior["task"]
        self.rows.append(prior)
        task["commitments"].append(dict(member="other", state="working", at=2, help_id=6, output=0))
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
