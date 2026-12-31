"""Bounded public context on cold personal wakes using signed board actions."""
from unittest import TestCase

from tests import test_agent_initiative as personal, test_peer_participation as active
from tests.test_peer_records import need, recipe


class Threads(TestCase):
    setUp = personal.Initiative.setUp
    grant = personal.Initiative.grant
    approve = personal.Initiative.approve
    answer = personal.Initiative.answer
    wake = personal.Initiative.wake
    wire = personal.Initiative.wire
    status = personal.Initiative.status
    offer = active.Personal.offer

    def post(self, client, item):
        self.sequence = getattr(self, "sequence", 0) + 1
        return client.publish(item, grant=client.sync()["grant"], operation=f"post-{self.sequence}")["id"]

    def reply(self, client, target, body):
        return self.post(client, dict(kind="record", title="Discussion", target=target, body=body))

    def prepare(self):
        self.grant()
        self.approve(calls=4)
        self.answer(personal.SKIP)

    def discussion(self, *, attached=True):
        # Nine direct responses to our own work. Newer follow-ups are
        # addressed to another participant and fall on a different page.
        self.post(self.a, need())
        for n in range(5):
            self.post(self.b, recipe(1) | dict(title=f"Build {n}"))
        for n in range(3):
            self.post(self.a,dict(kind="record",title=f"Aside {n}",body="Other work."))
        self.post(self.b, recipe(1) | dict(body="The latest result used build 10."))
        self.reply(self.a, 10, "Can others reproduce this?")
        self.post(self.a, dict(kind="record",title="Troubleshooting",body="Did it fail?",
                              **({"target":11} if attached else {})))
        for n in range(3):
            self.reply(self.b,12,f"Checking profile {n}.")
        self.reply(self.b, 15, "The guide left out a step.")
        self.reply(self.b, 16, "It failed on the second run.")

    def ids(self):
        packet, actions = self.wire()
        ids = [r["id"] for r in packet["records"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertLessEqual(len(ids), 9)
        self.assertNotIn("stamp", str(packet))
        self.assertNotIn("Private checklist", str(packet))
        return set(ids), actions

    def test_short_thread_keeps_all_choices_and_waits_after_skip(self):
        self.post(self.a, need())
        self.post(self.b, recipe(1))
        self.reply(self.b, 2, "The first check failed.")
        self.prepare()
        self.assertEqual(self.wake(), "ready")
        ids, actions = self.ids()
        self.assertEqual(ids,{1,2,3})
        self.assertIn("contribute_1",actions)
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

    def test_nested_reply_crosses_a_full_direct_reply_window_once(self):
        self.discussion()
        self.prepare()
        self.assertEqual(self.wake(), "ready")
        ids, actions = self.ids()
        self.assertTrue({1,10,15,16,17} <= ids,ids)
        self.assertIn("contribute_1",actions)
        self.assertIn("reply_17",actions)
        self.assertEqual(self.wake(),"waiting")
        self.reply(self.b,17,"It failed only on clean machines.")
        self.assertEqual(self.wake(),"ready")
        self.assertTrue({1,10,16,17,18} <= self.ids()[0])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def test_recent_separate_discussion_does_not_displace_the_only_need(self):
        self.discussion(attached=False)
        self.prepare()
        self.assertEqual(self.wake(), "ready")
        self.assertTrue({1,10,16,17} <= self.ids()[0])
        self.post(self.b, need(audience="team") | dict(body="Private checklist"))
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

    def test_other_persons_task_keeps_the_need_and_latest_finding(self):
        self.post(self.b, need())
        self.reply(self.a,1,"I can run the test.")
        for n in range(9):
            self.reply(self.b,2,f"An earlier reply {n}")
        self.post(self.b, recipe(1) | dict(body="Final checks failed."))
        self.reply(self.b,12,"Check the tool version.")
        self.reply(self.b,13,"The compiler was too old.")
        self.prepare()
        self.assertEqual(self.wake(),"ready")
        self.assertTrue({1,12,13,14} <= self.ids()[0])
        self.assertIn("volunteer_1",self.ids()[1])
        self.assertEqual(self.wake(),"waiting")

    def test_invitation_precedes_thread_context_and_no_team_data_enters(self):
        self.discussion()
        target = self.post(self.b,need() | dict(title="Second request"))
        self.offer(target)
        self.post(self.b, need(audience="team") | dict(body="Private checklist"))
        self.prepare()
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        self.assertEqual(self.wire()[0]["records"][0]["id"],target)
        self.assertIn(f"accept_{target}",actions)
        self.assertTrue({1,17} <= ids)
        self.assertEqual(self.wake(),"waiting")

    def test_new_nested_reply_during_inference_retires_stale_answer(self):
        self.discussion()
        self.prepare()
        self.answer(dict(personal.IDEA,action="reply_17"),
                    during=lambda:self.reply(self.b,17,"New evidence just arrived."))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.answer(dict(personal.IDEA,action="reply_18"))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("New evidence just arrived.",str(self.wire()))
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        replies = [r for p in self.a.pages() for r in p["records"] if r["body"]==personal.IDEA["text"]]
        self.assertEqual([r["target"] for r in replies],[18])

    def test_opening_first_need_on_a_busy_board_does_not_wake_its_author(self):
        self.post(self.a,dict(kind="record",title="Discussion",body="Questions?"))
        for i in range(8):
            self.reply(self.b,1,f"Reply {i}.")
        self.reply(self.b,9,"A separate discussion.")
        self.prepare()
        self.answer(personal.NEED)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"posted")
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()


    def test_busy_second_task_cannot_hide_current_commitment_or_two_latest_sibling_replies(self):
        self.post(self.b,need())
        self.prepare()
        self.answer(active.decision("volunteer","I can reproduce this."))
        self.assertEqual(self.wake(),"ready")
        self.post(self.b,recipe(1))
        self.reply(self.b,2,"Only a clean build fails.")
        self.reply(self.b,2,"The release profile also fails.")
        other = self.post(self.a,need() | dict(title="A separate issue"))
        for i in range(10):
            self.reply(self.b,other,f"Other issue report {i}.")
        self.answer(active.decision("update","Comparing the release build."))
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        self.assertTrue({1,2,3,4,14,15} <= ids,ids)
        self.assertIn("update_1",actions)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def skipped_offers(self, count):
        topic = self.post(self.a,need() | dict(title="Release blocker"))
        self.prepare()
        self.assertEqual(self.wake(),"ready")
        for i in range(count):
            self.offer(self.post(self.b,need() | dict(title=f"Other request {i}")))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(sum(a.startswith("accept_") for a in self.ids()[1]), count)
        self.assertEqual(self.wake(),"waiting")
        return topic

    def test_eight_seen_offers_leave_room_for_a_reply_and_its_need(self):
        topic = self.skipped_offers(8)
        before = self.local.request.call_args.kwargs["body"]
        update = self.reply(self.b,topic,"The oldest build failed on the clean image.")
        self.assertEqual(self.wake(),"ready")
        self.assertNotEqual(before,self.local.request.call_args.kwargs["body"])
        ids, actions = self.ids()
        self.assertTrue({topic,update} <= ids,ids)
        self.assertIn(f"reply_{update}",actions)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],3)

    def test_reply_before_two_updates_to_another_commitment_remains_actionable(self):
        topic = self.skipped_offers(9)
        result = self.reply(self.b,topic,"The clean build failed.")
        active = self.post(self.b,need() | dict(title="Other active work"))
        page = self.a.sync()
        self.a.task(active,"volunteer",operation="already-working",body="Checking the current status.",
                    grant=page["grant"],stamp=page["records"][0]["task"]["stamp"])
        self.reply(self.b,active,"Ready to review.")
        self.reply(self.b,active,"Can someone check another version?")
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        self.assertTrue({active,topic,result} <= ids,ids)
        self.assertIn(f"update_{active}",actions)
        self.assertIn(f"reply_{result}",actions)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],3)

    def test_nine_seen_offers_leave_room_to_act_on_new_evidence(self):
        topic = self.skipped_offers(9)
        finding = self.post(self.b,recipe(topic) | dict(body="The clean image is missing a header."))
        update = self.reply(self.b,finding,"The failure only happens on the older toolchain.")
        self.answer(dict(personal.IDEA,action=f"reply_{update}"))
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        self.assertTrue({topic,finding,update} <= ids,ids)
        self.assertIn(f"reply_{update}",actions)
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.b.sync()["records"][0]["target"],update)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)

    def test_a_fresh_offer_still_precedes_discussion_after_nine_skips(self):
        topic = self.skipped_offers(9)
        current = self.post(self.b,need() | dict(title="Request for another build"))
        self.offer(current)
        update = self.reply(self.b,topic,"The reproduction requires a fresh profile.")
        self.post(self.b,need(audience="team") | dict(body="Private checklist"))
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        self.assertEqual(self.wire()[0]["records"][0]["id"],current)
        self.assertIn(f"accept_{current}",actions)
        self.assertTrue({topic,update} <= ids,ids)
        self.assertIn(f"reply_{update}",actions)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],3)

    def simultaneous(self, count, *, nested=False, calls=4, reply_first=False):
        topic = self.post(self.a,need())
        target = self.reply(self.a,topic,"Check the clean build.") if nested else topic
        self.grant()
        self.approve(calls=calls)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        message = "A clean build failed on this machine."
        if reply_first:
            result = self.reply(self.b,target,message)
        offers = [self.post(self.b,need() | dict(title=f"Offer {i}")) for i in range(count)]
        for key in offers:
            self.offer(key)
        if not reply_first:
            result = self.reply(self.b,target,message)
        self.assertEqual(self.wake(),"completed" if calls==2 else "ready")
        ids, actions = self.ids()
        self.assertEqual(self.wire()[0]["records"][0]["id"],offers[-1])
        self.assertTrue({topic,target,result} <= ids,ids)
        self.assertIn(f"reply_{result}",actions)
        remaining = {f"accept_{key}" for key in offers} - set(actions)
        self.assertEqual(len(remaining),count-(6 if nested else 7))
        if calls==2:
            self.assertEqual(self.wake(),"idle")
        else:
            self.assertEqual(self.wake(),"ready")
            self.assertTrue(remaining <= set(self.ids()[1]))
            self.assertIn("accept_"+str(self.wire()[0]["records"][0]["id"]),remaining)
            self.assertEqual(self.wake(),"waiting")
            self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2 if calls==2 else 3)

    def test_direct_reply_alongside_eight_fresh_offers(self):
        self.simultaneous(8)

    def test_reply_to_own_comment_alongside_nine_fresh_offers(self):
        self.simultaneous(9,nested=True)

    def test_direct_result_then_nine_fresh_offers_in_one_turn(self):
        self.simultaneous(9,reply_first=True)

    def test_concurrent_result_does_not_extend_an_approval(self):
        self.simultaneous(9,calls=2)

    def test_private_invitation_cannot_consume_a_public_reply_or_any_offers(self):
        topic = self.post(self.a,need())
        self.prepare()
        for i in range(9):
            self.offer(self.post(self.b,need() | dict(title=f"Public request {i}")))
        private = self.post(self.b,need(audience="team") | dict(body="Private checklist"))
        self.offer(private)
        message = "The release profile is missing the required header."
        self.answer(personal.SKIP,during=lambda:self.reply(self.b,topic,message))
        self.assertEqual(self.wake(),"ready")
        packet, actions = self.wire()
        self.assertTrue(packet["team_only"])
        # Declining acts on the invitation. Skipping it makes no board call.
        self.assertEqual(set(actions),{f"accept_{private}",f"decline_{private}"})
        self.assertNotIn("Private checklist",str(packet))
        self.assertNotIn(personal.FOCUS,str(packet))
        self.assertNotIn(message,str(packet))
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        ids, actions = self.ids()
        result = self.a.sync()["records"][0]["id"]
        self.assertTrue({topic,result} <= ids,ids)
        self.assertIn(f"reply_{result}",actions)
        self.assertIn(message,str(self.wire()[0]))
        self.assertEqual(self.wake(),"ready")
        ids, remaining = self.ids()
        self.assertNotIn(private,ids)
        self.assertEqual({a for a in actions+remaining if a.startswith("accept_")},
                         {f"accept_{key}" for key in range(2,11)})
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)

    def test_nine_new_notices_on_old_records_do_not_revive_a_skipped_reply(self):
        topic = self.post(self.a,need())
        targets = [self.post(self.b,need() | dict(title=f"Build {i}")) for i in range(9)]
        result = self.reply(self.b,topic,"An earlier observation.")
        self.prepare()
        self.assertEqual(self.wake(),"ready")
        self.assertIn(f"reply_{result}",self.ids()[1])
        for key in targets:
            self.offer(key)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.ids()[0],set(targets))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def test_nine_new_records_cannot_turn_a_seen_result_into_an_extra_wake(self):
        topic = self.post(self.a,need())
        result = self.reply(self.b,topic,"The earlier build was skipped.")
        self.prepare()
        self.assertEqual(self.wake(),"ready")
        self.assertIn(f"reply_{result}",self.ids()[1])
        targets = [self.post(self.b,need() | dict(title=f"Other issue {i}")) for i in range(9)]
        for key in targets:
            self.offer(key)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.ids()[0],set(targets))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
