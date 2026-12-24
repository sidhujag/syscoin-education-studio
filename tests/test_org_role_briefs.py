"""The owner can guide one appointment without changing private memory or granting work."""
import json
from unittest import TestCase

from studio import agent_arrival_mail, cloud_memory, cloud_voice, org_direction, org_pods
from studio import org_role_briefs as briefs, org_store as store
from tests import test_agent_initiative as workers, test_agent_mail_context as conversation
from tests import historical_workspace_fixture as hosted


GUIDANCE = "Notice who is waiting. Find a small, reversible way to help. Stay quiet when nothing needs attention."


def assign(db, who, body=GUIDANCE):
    return briefs.save(db, dict(briefs.profile(db, who), text=body))


class Assignments(TestCase):
    def setUp(self):
        self.team = hosted.History()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()

    def test_habit_follows_the_member_but_private_context_stays_out_of_meet(self):
        from studio import client_dialogue, org_personality
        habit="Check who is waiting before proposing a handoff."
        thought="I should ask privately about the Rowan decision."
        incident="A discussion about the cobalt rehearsal."
        with store.database(self.team.path, write=True) as db:
            actor="rpc"
            assign(db,actor)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,?,'completed')""",(actor,self.team.now,self.team.now+30,"test")).lastrowid
            view=org_personality.apply(db,store.member(db,actor),turn,self.team.now,
                dict(action="add",kind="habit",id=0,perspective=thought,text=habit,why=incident))
            self.assertEqual(view,thought)
            db.execute("UPDATE org_minds SET outlook=? WHERE id=?",(view,actor))
            db.execute("UPDATE org_members SET name='Brook' WHERE id=?",(actor,))
        self.team.restart()
        with store.database(self.team.path) as db:
            for shared in (True,False):
                for name in (actor,"auxpow"):
                    who=store.member(db,name)
                    historical=cloud_memory.identity(db,who,self.team.now+60,private=not shared,meeting=shared)
                    self.assertEqual(habit in str(historical),name==actor)
                    self.assertEqual(thought in str(historical),name==actor and not shared)
                    self.assertNotIn(incident,str(historical))
                    profile=cloud_voice.setup(db,who,self.team.now+60,"offline",shared=shared)
                    text=profile["instructions"]
                    self.assertIn(client_dialogue.JUDGMENT,text)
                    self.assertNotIn(habit,text)
                    self.assertEqual(GUIDANCE in text, name==actor)
                    self.assertNotIn(thought,str(profile))
                    self.assertNotIn(incident,str(profile))
        self.assertEqual(self.team.usage()["calls"],0)

    def test_one_current_recipient_in_text_and_calls_after_restart(self):
        with store.database(self.team.path, write=True) as db:
            actor = "rpc"
            before = org_pods.preferences(db, actor)
            original = store.member(db, actor)
            self.assertEqual(briefs.profile(db, actor)["revision"], 0)
            self.assertFalse(briefs.current(db, actor))
            saved = assign(db, actor)
            self.assertEqual(saved, assign(db, actor))
            db.execute("UPDATE org_members SET name='Finley' WHERE id=?", (actor,))
        self.team.restart()
        with store.database(self.team.path, write=True) as db:
            who = store.member(db, actor)
            self.assertEqual(who["name"], "Finley")
            for key in ("interests", "personality", "focus", "outlook"):
                self.assertEqual(who[key], original[key])
            self.assertEqual(org_pods.preferences(db, actor), before)
            self.assertEqual(briefs.profile(db, actor), saved)
            self.assertEqual(cloud_memory.identity(db, who, self.team.now, private=True)["role_brief"], GUIDANCE)
            for shared in (False, True):
                for person in (who, store.member(db, "auxpow")):
                    packet = cloud_voice.setup(db, person, self.team.now, "offline", shared=shared)
                    self.assertEqual(GUIDANCE in str(packet), person["id"] == actor)
            ctx = dict(you=dict(id=actor))
            org_direction.attach(db, who, ctx)
            self.assertTrue(org_direction.current(db, ctx))
            self.assertEqual(ctx["role_brief"], GUIDANCE)
            self.assertEqual(assign(db, actor, "")["revision"], 2)
            self.assertFalse(org_direction.current(db, ctx))
            self.assertNotIn("role_brief", cloud_memory.identity(db, who, self.team.now, private=True))
            with self.assertRaises(store.Conflict):
                briefs.save(db, saved)
        self.assertEqual(self.team.usage()["calls"], 0)

    def test_new_role_then_return_and_replacement_do_not_inherit_instructions(self):
        with store.database(self.team.path, write=True) as db:
            actor = "rpc"
            who = store.member(db, actor)
            saved = assign(db, actor)
            for role in ("Coordination", who["role"]):
                db.execute("UPDATE org_members SET role=? WHERE id=?", (role, actor))
                self.assertEqual(briefs.current(db, actor), "")
                self.assertEqual(briefs.profile(db, actor)["text"], "")
                with self.assertRaises(store.Conflict):
                    briefs.save(db, dict(saved, text="Stale briefing"))
            assign(db, actor)
            successor = store.retire(db, self.team.now, store.member(db, actor), "Move", True)
            self.assertFalse(briefs.current(db, actor))
            self.assertIsNone(briefs.profile(db, actor))
            self.assertFalse(briefs.current(db, successor))
            self.assertEqual(briefs.profile(db, successor)["text"], "")

    def test_manager_change_clears_subordinate_context_without_changing_the_shared_goal(self):
        with store.database(self.team.path, write=True) as db:
            goal = store.settings(db)["goal"]
            actor = "rpc"
            manager = store.member(db, actor)["parent_id"]
            saved = assign(db, actor)
            assign(db, manager, "Check dates before scheduling.")
            self.assertEqual(briefs.current(db, actor), GUIDANCE)
            db.execute("UPDATE org_members SET role='New duty' WHERE id=?", (manager,))
            self.assertFalse(briefs.current(db, actor))
            self.assertFalse(briefs.current(db, manager))
            self.assertEqual(store.settings(db)["goal"], goal)
            with self.assertRaises(store.Conflict):
                briefs.save(db, saved)

    def test_invalid_edits_do_not_create_any_appointment_or_grant(self):
        with store.database(self.team.path, write=True) as db:
            profile = briefs.profile(db, "coordinator")
            for extra in (dict(text=33), dict(text="x"*801), dict(text="a\x00b"), dict(revision=False),
                          dict(member="absent"), dict(assignment="other"), dict(allow_paid=True)):
                with self.subTest(keys=list(extra)), self.assertRaises(ValueError):
                    briefs.save(db, profile | extra)
            self.assertEqual(briefs.profile(db, "coordinator"), profile)
            self.assertFalse(db.execute("SELECT name FROM sqlite_master WHERE name='org_role_briefs'").fetchone())


class Independent(TestCase):
    def mail(self):
        case = conversation.Context()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_passage_reader_receives_only_quotable_evidence(self):
        complete = conversation.agent_models.complete
        c = self.mail()
        c.model.side_effect = complete
        with c.p.db() as db:
            assign(db, c.f.member)
        for i, route in enumerate(conversation.agent_models.LOCAL):
            with self.subTest(route=route):
                c.actor.prefer(route)
                evidence = f"Release {72 + i} passed."
                c.f.owner(body="Which release passed?\n" + evidence)
                self.assertEqual(c.wake(cold=True, tools=False), "completed")
                self.assertEqual(c.model.call_args.args[0], route)
                self.assertEqual(c.requests("deliver")[-1]["body"], evidence)
                self.assertNotIn(GUIDANCE, c.model.call_args.args[1])
                self.assertEqual(c.wake(cold=True, tools=False), "idle")

    def test_plain_generative_reply_uses_guidance_without_saving_it_as_evidence(self):
        c = self.mail()
        with c.p.db() as db:
            assign(db, c.f.member)
        c.f.owner(body="Which release passed?\nRelease 72 passed.")
        def answer(*args, **kwargs):
            # The worker clears its working copy as soon as delivery settles.
            with c.actor.store() as db:
                rows = [r[0] for r in db.execute(
                    "SELECT brief FROM goals WHERE objective LIKE '%Which release passed?%'")]
                self.assertEqual(rows, ["Release 72 passed."])
            return "Release 72 passed.", (60, 5)
        c.model.side_effect = answer
        self.assertEqual(c.wake(cold=True, tools=False), "completed")
        self.assertIn(GUIDANCE, c.model.call_args.args[1])
        self.assertNotIn(GUIDANCE, str(c.requests("deliver")))
        self.assertEqual(c.wake(cold=True, tools=False), "idle")
        self.assertEqual(c.model.call_count, 1)

    def test_new_owner_question_only_and_no_idle_inference(self):
        c = self.mail()
        with c.p.db() as db:
            assign(db, c.f.member)
        self.assertEqual(c.wake(cold=True), "idle")
        c.model.assert_not_called()
        c.f.owner(body="Is anyone blocked?")
        c.model.return_value = conversation.decision("answer", "No current blocker.")
        self.assertEqual(c.wake(cold=True), "completed")
        prompt = json.loads(c.model.call_args.args[1])
        self.assertEqual(prompt["role_brief"], GUIDANCE)
        self.assertEqual(prompt["message"], "Is anyone blocked?")
        self.assertNotIn(GUIDANCE, str(c.requests("deliver")))
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(c.model.call_count, 1)

    def test_an_old_owner_reply_is_no_longer_current_after_a_change(self):
        c = self.mail()
        with c.p.db() as db:
            assign(db, c.f.member)
        c.f.owner(body="Which task?")
        old, = agent_arrival_mail.poll(c.actor, c.p.exchange)["result"]["messages"]
        with c.p.db() as db:
            assign(db, c.f.member, "")
        new, = agent_arrival_mail.poll(c.actor, c.p.exchange)["result"]["messages"]
        self.assertEqual(old["id"], new["id"])
        self.assertNotEqual(old["source"], new["source"])
        self.assertNotIn("role_brief", new)
        c.model.assert_not_called()

    def test_guidance_stays_out_of_group_and_peer_replies(self):
        c = self.mail()
        with c.p.db() as db:
            assign(db, c.f.member)
        c.f.group_question()
        peer = c.p.agent
        agent_arrival_mail.post(peer, c.f.member, "Shall I check the timing?", c.p.exchange,
                                operation="check-timing", needs_reply=True)
        rows = agent_arrival_mail.poll(c.actor, c.p.exchange)["result"]["messages"]
        self.assertTrue(rows)
        self.assertNotIn(GUIDANCE, json.dumps(rows))
        self.assertTrue(all("role_brief" not in item for item in rows))
        c.f.owner(body="What about the timing?")
        rows = agent_arrival_mail.poll(c.actor, c.p.exchange)["result"]["messages"]
        self.assertTrue(any(item.get("role_brief") == GUIDANCE for item in rows))
        for item in rows:
            self.assertEqual("role_brief" in item, item["kind"] == "message" and item["sender"] == "owner")
        c.model.assert_not_called()

    def test_edit_before_delivery_does_not_publish_the_old_reply(self):
        c = self.mail()
        with c.p.db() as db:
            assign(db, c.f.member)
        c.f.owner(body="Which item should we focus on?")
        def edit(*args, **kwargs):
            with c.p.db() as db:
                assign(db, c.f.member, "Focus on unanswered questions.")
            return conversation.decision("answer", "Go through the old checklist.")
        c.model.side_effect = edit
        c.wake()
        self.assertEqual(c.model.call_count, 1)
        self.assertEqual(len(c.f.history()), 1)
        self.assertNotIn("old checklist", str(c.f.history()))

    def test_changed_guidance_does_not_publish_a_pending_contribution(self):
        c = workers.Initiative()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.grant()
        c.approve(calls=1)
        with c.w.db(write=True) as db:
            assign(db, c.w.members[0])
        def change_while_deciding():
            with c.w.db(write=True) as db:
                assign(db, c.w.members[0], "Check the existing work first.")
        c.answer(workers.IDEA, during=change_while_deciding)
        self.assertEqual(c.wake(), "completed")
        self.assertEqual(c.status()["last"], "stale")
        c.wake()
        self.assertEqual(c.local.request.call_count, 1)
        self.assertEqual(c.b.sync()["records"], [])

    def test_existing_volunteer_approval_keeps_its_limits_and_no_new_notice(self):
        c = workers.Initiative()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.grant()
        with c.w.db(write=True) as db:
            assign(db, c.w.members[0])
        self.assertEqual(c.wake(), "idle")
        c.local.request.assert_not_called()
        self.assertEqual(c.a.sync()["role_brief"], GUIDANCE)
        self.assertNotIn("role_brief", c.b.sync())
        c.approve()
        c.answer(workers.SKIP)
        self.assertEqual(c.wake(), "ready")
        prompt, _ = c.wire()
        self.assertEqual(prompt["role_brief"], GUIDANCE)
        self.assertEqual(prompt["objective"], c.w.goal)
        self.assertEqual(prompt["your_evidence"], workers.FOCUS)
        count = c.local.request.call_count
        with c.w.db(write=True) as db:
            assign(db, c.w.members[0], "Check the meeting agenda.")
        c.wake()
        self.assertEqual(c.local.request.call_count, count)
