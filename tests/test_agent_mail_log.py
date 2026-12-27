"""Personal storage after real signed mail, with a simulated inference provider."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival_mail as mail, agent_cloud, agent_inference, agent_mail_log
from studio import agent_messages, agent_models, agent_store, cloud_usage, org_chat
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_worker_mail


QUESTION = "Which Amethyst build passed?\nInspect the Hyacinth log."
ANSWER = "The Violet build passed."


class PlainMail(TestCase):
    def setUp(self):
        t = self.t = setup_fixture(self,test_agent_worker_mail.IndependentMail())
        t.place()
        self.p, self.a = t.p, t.a
        self.model = self.enterContext(patch.object(agent_models, "complete",
                                                    return_value=(ANSWER, (19, 8))))

    def delivered(self, thread=None, *, lose_receipt=False):
        if lose_receipt:
            def lose(request):
                reply = self.p.exchange(request)
                if request["action"] == "deliver":
                    raise TimeoutError
                return reply
            self.assertEqual(self.t.wake(send=lose), "check slot")
            self.assertEqual(self.a.inspect()["goals"][0]["result"], ANSWER)
        else:
            self.assertEqual(self.t.wake(), "completed")
        self.a = Agent(self.a.path)
        self.assertEqual(self.t.wake(), "idle")
        if lose_receipt:
            data, = (r["data"] for r in self.p.sent if r["action"] == "deliver")
            checks = [r["data"] for r in self.p.sent if r["action"] == "poll" and "delivered" in r["data"]]
            self.assertEqual(checks,[dict(delivered=data["event"],checksum=agent_store.digest(data))])
            self.assertEqual(self.t.wake(), "idle")
        self.model.assert_called_once()
        question, answer = self.t.history(thread)
        self.assertEqual((answer["reply_to"], answer["body"]), (question["id"], ANSWER))
        state = self.a.inspect()
        goal, = state["goals"]
        checkpoint, = state["checkpoints"]
        run, = self.t.runs()
        self.assertEqual((goal["state"],goal["result"],checkpoint["value"],run["text"]),
                         ("completed","","",""))
        self.assertEqual(checkpoint["receipt"]["mail"],
                         dict(event=question["id"], reply=answer["id"], objective=run["objective"]))
        self.assertEqual(checkpoint["receipt"]["usage_ref"], run["usage_ref"])
        self.assertEqual(state["costs"][goal["objective"]]["charges"], 1)
        self.assertEqual(state["costs"][goal["objective"]]["inputs"], 19)
        self.assertEqual(state["costs"][goal["objective"]]["outputs"], 8)
        # Explicit replay stays terminal. Neither a second inference nor sending
        # the new message label as if it were an answer is acceptable.
        self.assertEqual(self.a.run(goal=goal["id"])["text"], "")
        self.assertEqual(sum(r["action"] == "deliver" for r in self.p.sent), 1)
        self.model.assert_called_once()
        archive = self.p.root/"archive"
        self.a.export(archive)
        clone = Agent.restore(self.p.root/"restored", archive)
        for actor in (self.a, clone):
            with actor.store() as db:
                proof, = agent_inference.deliveries(db, actor.actor, goal["id"])
                self.assertTrue(proof["delivered"])
                self.assertFalse(proof["checked"])
                self.assertEqual(proof["usage_refs"], [run["usage_ref"]])
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
                self.assertTrue(db.execute("SELECT 1 FROM reserved_goals WHERE goal=?", (goal["id"],)).fetchone())
                for kind in ("result", "publication"):
                    with self.assertRaises(ValueError):
                        actor._selected(db, kind, goal["id"], 0)
                markers = ("Amethyst", "Hyacinth", "Violet", "Hibiscus")
                if actor is self.a:
                    # The signed incoming and outgoing messages have exact local
                    # observation copies in this encrypted actor's current seat.
                    scope=agent_messages._scope(db)
                    self.assertEqual(scope[2], self.t.member)
                    rows=list(db.execute("SELECT * FROM arrival_observations ORDER BY event"))
                    self.assertEqual([(r["event"],r["pending"]) for r in rows],
                                     [(question["id"],0),(answer["id"],0)])
                    self.assertTrue(all(tuple(r[k] for k in ("workspace","reference","member"))==scope for r in rows))
                    self.assertEqual([json.loads(r["payload"])["text"] for r in rows],
                                     [question["body"],answer["body"]])
                    # No additional private copy in completed goal/model/recall
                    # records. Only the scoped observation rows hold these texts.
                    for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name!='arrival_observations'"):
                        for row in db.execute('SELECT * FROM "'+table.replace('"','""')+'"'):
                            self.assertFalse(any(marker in str(tuple(row)) for marker in markers),table)
                else:
                    self.assertFalse(agent_messages.observations(actor, pending=False)["items"])
                    for marker in markers:
                        self.assertNotIn(marker.encode(), db.serialize())
                for marker in markers:
                    self.assertNotIn(marker.encode(), archive.read_bytes())
            self.assertEqual(actor.inspect()["costs"], state["costs"])
            self.assertEqual(actor.inspect()["checkpoints"], [checkpoint])
        # The storage adapter persists only encrypted blocks. The Studio's
        # authorized shared thread is the canonical message record, not an
        # actor-private observation/history database or hosted model turn.
        with self.a.path._pool.connection() as pg:
            encrypted=b"".join(bytes(r[0]) for r in pg.execute("SELECT payload FROM agent_snapshot_blocks"))
        self.assertTrue(encrypted)
        for marker in ("Amethyst", "Hyacinth", "Violet", "Hibiscus"):
            self.assertNotIn(marker.encode(), encrypted)
        with self.p.db() as db:
            self.assertFalse(db.table_exists("arrival_observations"))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        return state["costs"][goal["objective"]]

    def test_owner_keeps_paid_usage_after_restore(self):
        route = "openai:test-chat"
        agent_cloud.grant_model(self.a, "fixture", route, value="synthetic-demo-only", private=True,
                                calls=1, input_rate=10, output_rate=5, budget_micros=50000)
        self.a.prefer(route)
        self.model.return_value = ANSWER, cloud_usage.Usage((19, 8), {}, cost_micros=2)
        self.t.owner(body=QUESTION)
        self.assertEqual(self.delivered()["reported_micros"], 2)

    def group(self):
        self.t.private_model()
        group = self.t.owner("create_group", title="Build audit", members=["coordinator", self.t.member])
        room = group["group_id"]
        self.t.owner("group_message", group_id=room, revision=1, body="@Leo Grey "+QUESTION)
        return f"group:{room}"

    def peer(self):
        self.t.private_model()
        mail.post(self.p.agent, self.t.member, QUESTION, self.p.exchange, operation="question",
                  subject="Hibiscus", needs_reply=True)
        return org_chat.pair("coordinator",self.t.member)

    def test_group_post_and_answer_live_in_the_studio_room(self):
        self.delivered(self.group())

    def test_peer_subject_and_answer_live_in_the_studio_pair(self):
        self.delivered(self.peer())

    def test_lost_owner_ack_uses_receipt_only(self):
        self.t.private_model()
        self.t.owner(body=QUESTION)
        self.delivered(lose_receipt=True)

    def test_lost_group_ack_uses_receipt_only(self):
        self.delivered(self.group(), lose_receipt=True)

    def test_lost_peer_ack_uses_receipt_only(self):
        self.delivered(self.peer(), lose_receipt=True)

    def test_loss_before_send_keeps_draft_until_signed_recovery(self):
        self.t.private_model()
        self.t.owner(body=QUESTION)
        def drop(request):
            if request["action"] == "deliver":
                raise TimeoutError
            return self.p.exchange(request)
        self.assertEqual(self.t.wake(send=drop), "check slot")
        self.assertEqual(self.a.inspect()["goals"][0]["result"], ANSWER)
        self.delivered()

    def test_lost_ack_during_paused_work_reconciles_exact_receipt(self):
        self.t.private_model()
        self.t.owner(body=QUESTION)
        def lose(request):
            reply = self.p.exchange(request)
            if request["action"] == "deliver":
                raise TimeoutError
            return reply
        self.assertEqual(self.t.wake(send=lose), "check slot")
        self.p.share(False)
        self.assertEqual(self.t.wake(), "idle")
        state=Agent(self.a.path).inspect()
        self.assertEqual(state["goals"][0]["result"], "")
        self.assertEqual(self.t.history()[-1]["body"], ANSWER)
        self.assertEqual(state["checkpoints"][0]["receipt"]["mail"]["reply"],self.t.history()[-1]["id"])
        self.assertEqual(sum(r["action"]=="deliver" for r in self.p.sent),1)
        self.model.assert_called_once()

    def test_two_receipts_with_one_objective_keep_one_aggregate(self):
        self.t.private_model()
        for _ in range(2):
            self.t.owner(body=QUESTION)
            self.assertEqual(self.t.wake(), "completed")
        state = self.a.inspect()
        first, second = (r["receipt"]["mail"] for r in state["checkpoints"])
        self.assertNotEqual(first["reply"], second["reply"])
        self.assertEqual(first["objective"], second["objective"])
        cost, = state["costs"].values()
        self.assertEqual(cost["charges"], 2)
        self.assertEqual(self.model.call_count, 2)

    def test_ordinary_goal_still_has_its_original_label_and_result(self):
        self.t.private_model()
        title = "Personal release review"
        goal = self.a.goal(title, text="Test a preview.")
        self.assertEqual(self.a.run(goal=goal)["text"], ANSWER)
        prior = self.a.inspect()
        self.t.owner(body=QUESTION)
        self.assertEqual(self.t.wake(), "completed")
        state = self.a.inspect()
        self.assertEqual(prior["costs"][title], state["costs"][title])
        self.assertEqual(prior["goals"][0], state["goals"][0])
        self.assertEqual(prior["checkpoints"][0], state["checkpoints"][0])
        with self.a.store() as db:
            self.assertEqual(self.a._selected(db,"result",goal,0)["text"], ANSWER)

    def test_only_the_exact_confirmed_operation_can_retire_a_reply(self):
        self.t.private_model()
        self.t.owner(body=QUESTION)
        with patch.object(agent_mail_log, "compact") as defer:
            self.assertEqual(self.t.wake(), "completed")
        request, = (r for r in self.p.sent if r["action"] == "deliver")
        reference, data = request["reference"], request["data"]
        event, reply = [m["id"] for m in self.t.history()]
        args = [reference,event,reply,data["source"],agent_store.digest(data)]
        with self.a.store(write=True) as db:
            for i, value in enumerate(("wrong",event+1,reply+1,"other","0"*64)):
                other = list(args)
                other[i] = value
                self.assertFalse(agent_mail_log.compact(db,*other))
            self.assertEqual(db.execute("SELECT result FROM goals").fetchone()[0],ANSWER)
            self.assertTrue(agent_mail_log.compact(db,*args))
            self.assertFalse(agent_mail_log.compact(db,*args))
        defer.assert_called_once()

    def test_held_and_manually_resolved_goal_keeps_its_evidence(self):
        self.t.owner(body="Which build?")
        self.assertEqual(self.t.wake(), "help")
        goal, = self.a.inspect()["goals"]
        self.a.provide(goal["id"], ANSWER)
        self.assertEqual(self.t.wake(), "held")
        self.assertEqual(mail.run_one(self.a,self.p.exchange)["state"], "delivered")
        self.assertEqual(self.a.inspect()["goals"][0]["result"], ANSWER)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT brief FROM goals").fetchone()[0], ANSWER)
