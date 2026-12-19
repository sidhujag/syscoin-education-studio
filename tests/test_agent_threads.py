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
