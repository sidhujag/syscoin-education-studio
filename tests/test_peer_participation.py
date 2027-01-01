"""Optional task decisions on ordinary turns, using offline workers and real board receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_inference as ai, org_shared_work, org_store
from studio.agent_peers import Client
from tests import test_agent_initiative as personal, test_agent_supervision as supervisor
from tests import test_peer_records as records


def decision(step, body, member="", target=1):
    return dict(action=f"{step}_{target}",title=member,text=body)


class Personal(TestCase):
    setUp = personal.Initiative.setUp
    grant = personal.Initiative.grant
    approve = personal.Initiative.approve
    wake = personal.Initiative.wake
    answer = personal.Initiative.answer
    status = personal.Initiative.status
    wire = personal.Initiative.wire

    def note(self):
        self.b.publish(dict(kind="record",title="Other issue",body="An unrelated change."),
                       grant=self.b.sync()["grant"],operation="other")

    def need(self, *, private=False):
        item = records.need(audience="team" if private else "studio")
        if private:
            item.update(title="Ultraviolet launch",body="Monitor the indigo print run.")
        self.b.publish(item,grant=self.b.sync()["grant"],operation="problem")

    def invite(self, *, private=False):
        self.need(private=private)
        self.offer(1)

    def offer(self, target):
        with self.w.db() as db:
            parent = org_store.member(db,self.w.members[0])["parent_id"]
        leader = next(client.work for client in (self.w.founder,*self.w.leads.values())
                      if client.status()["member"]==parent)
        page = leader.sync()
        stamp = next(r for r in page["records"] if r["id"]==target)["task"]["stamp"]
        leader.task(target,"offer",grant=page["grant"],operation=f"ask-{target}",stamp=stamp,
                    body="Can you try an ochre example?",member=self.w.members[0])

    def history(self, target=1):
        return self.a.task_history(target,grant=self.a.sync()["grant"])

    def pair(self, calls=4):
        self.need()
        private = records.need(audience="team") | dict(title="Private label",body="Indigo experiment.")
        self.b.publish(private,grant=self.b.sync()["grant"],operation="private")
        self.grant()
        self.approve(calls=calls)

    def respond(self, target, **when):
        reply = (decision("decline","I am unavailable.",target=2) if target==2 else
                 decision("accept","Yes, I can read the log."))
        self.answer(reply,**when)

    def verify_pair(self, calls, *, public=True):
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.history(2)["task"]["commitments"][0]["state"],"declined")
        self.assertEqual(self.local.request.call_count,calls)
        limit = self.status()["limit"]
        if public:
            self.answer(personal.SKIP)
            calls += 1
            self.assertEqual(self.wake(),"completed" if calls==limit else "ready")
            self.assertIn("submit_1",self.wire()[1])
            self.assertNotIn("Indigo",str(self.wire()))
        self.assertEqual(self.wake(),"idle" if calls==limit else "waiting")
        self.assertEqual(self.local.request.call_count,calls)
        self.assertEqual(self.status()["calls"],calls)

    def cross_audience(self, order):
        self.pair()
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        for target in order:
            self.offer(target)
        self.respond(2)
        self.assertEqual(self.wake(),"ready")
        self.assertTrue(self.wire()[0]["team_only"])
        self.assertNotIn(records.need()["body"],str(self.wire()))
        self.assertEqual(set(self.wire()[1]),{"accept_2","decline_2"})
        self.assertEqual(self.history()["task"]["state"],"offered")
        self.respond(1)
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("team_only",self.wire()[0])
        self.assertNotIn("Indigo",str(self.wire()))
        self.verify_pair(3)

    def test_public_offer_before_private_is_still_pending_after_restart(self):
        self.cross_audience([1,2])

    def test_private_offer_before_public_is_considered_only_once(self):
        self.cross_audience([2,1])

    def manage(self, target, step, member=""):
        leader = self.w.founder.work
        page = leader.sync()
        stamp = next(r for r in page["records"] if r["id"]==target)["task"]["stamp"]
        leader.task(target,step,grant=page["grant"],operation=f"{step}-{target}",stamp=stamp,
                    body="Compare both build profiles.",member=member)

    def test_empty_board_and_blind_invite_keep_only_own_pinned_guidance(self):
        from tests.test_agent_personal_reflections import lesson, ANSWER
        self.grant()
        worker=self.w.reopen(0)
        worker.memory(enabled=True)
        for topic in ("Orchard","Harbour"):
            self.answer(dict(text=ANSWER,reflection=lesson(
                topic,"Run the experiment with a partner.",importance="high")))
            goal=worker.goal(topic,text="Inspect the logs.")
            self.assertEqual(worker.run(goal=goal,route=personal.LOCAL)["state"],"completed")
        identity="I enjoy independently comparing evidence before choosing."
        self.answer(dict(text=ANSWER,reflection=lesson("Style",identity,
            importance="high",)))
        goal=worker.goal("Orchard Harbour",text="Inspect the logs.")
        self.assertEqual(worker.run(goal=goal,route=personal.LOCAL)["state"],"completed")
        current,=[row for row in worker.reflections() if row["insight"]==identity]
        pinned="Check the organization's current priorities before volunteering."
        key=worker.remember(pinned)
        unrelated=worker.remember("Unselected lavender note.")
        worker.memory(core=[key])
        self.approve(calls=2)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        prompt,actions=self.wire()
        self.assertEqual(prompt["records"],[])
        self.assertEqual(set(actions),{"idea","new_need"})
        def own_memory(packet):
            cards=packet["your_memory"]["reminders"]
            self.assertEqual([card["source_id"] for card in cards],[key])
            self.assertIn(pinned,cards[0]["thought"])
            self.assertNotIn(unrelated,str(packet))
            self.assertNotIn("Unselected lavender note.",str(packet))
        own_memory(prompt)
        self.assertEqual(self.b.sync()["records"],[])
        # The next signed blind invitation still contains no task prose;
        # the agent's own deliberately pinned guidance is not task evidence.
        self.invite(private=True)
        self.answer(decision("decline","I cannot take this assignment now."))
        self.assertEqual(self.wake(),"completed")
        invite,actions=self.wire()
        self.assertTrue(invite["team_only"])
        self.assertEqual(set(invite["records"][0]),{"id","task"})
        self.assertEqual(set(actions),{"accept_1","decline_1"})
        self.assertNotIn("Ultraviolet launch",str(invite))
        own_memory(invite)
        self.assertEqual(self.history()["task"]["commitments"][0]["state"],"declined")
        self.assertNotIn(pinned,str(self.history()))
        self.assertNotIn(identity,str(self.history()))

    def test_older_team_invitation_comes_back_after_a_different_offer(self):
        self.invite(private=True)
        self.manage(1,"duplicate")
        self.b.publish(dict(records.need(audience="team"),title="Another version"),
                       grant=self.b.sync()["grant"],operation="second")
        self.offer(2)
        self.grant()
        self.approve(calls=4)
        self.respond(2)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.manage(1,"useful")
        self.respond(1)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(set(self.wire()[1]),{"accept_1","decline_1"})
        self.assertNotIn("indigo",str(self.wire()).lower())
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertIn("submit_1",self.wire()[1])
        self.verify_pair(3,public=False)

    def test_team_acceptance_and_revision_each_get_one_isolated_turn(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can check the print run."))
        def lost(packet):
            reply = self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("indigo",str(self.wire()))
        self.note()
        page = self.b.sync()
        team = next(r for r in page["records"] if r["id"]==1)
        for field in ("accepted_id","assignment_note","previous_submission"):
            self.assertNotIn(field,team["task"]["commitments"][0])
        self.b.task(1,"volunteer",operation="peer",grant=page["grant"],
                    stamp=team["task"]["stamp"],body="An unrelated commitment.")
        self.answer(decision("submit","Both sample profiles passed."))
        self.assertEqual(self.wake(),"ready")
        card, actions = self.wire()
        self.assertEqual(set(actions),{"submit_1","update_1","update_continue_1","decline_1"})
        self.assertTrue(card["team_only"])
        self.assertIn("indigo",str(card))
        self.assertEqual(card["records"][0]["task"]["assignment_note"],"Can you try an ochre example?")
        for text in ("unrelated",personal.FOCUS,"stamp","services","onboarding_context"):
            self.assertNotIn(text,str(card))
        self.manage(1,"changes",self.w.members[0])
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        revision, choices = self.wire()
        self.assertIn("Compare both build profiles.",str(revision))
        self.assertIn("submit_1",choices)
        self.assertEqual(revision["records"][0]["task"]["previous_submission"],
                         dict(body="Both sample profiles passed.",truncated=False))
        self.assertEqual(revision["records"][0]["task"]["assignment_note"],
                         "Can you try an ochre example?")
        self.assertEqual(self.wake(),"ready")
        self.assertIn("An unrelated change.",str(self.wire()[0]))
        self.assertNotIn("indigo",str(self.wire()))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self.local.request.call_count,4)

    def test_isolated_team_task_reuses_older_retained_and_pending_private_sources(self):
        from studio import agent_messages, agent_observation_turn as attention, organization
        self.invite(private=True)
        self.grant()
        agent=self.w.reopen(0)
        agent.memory(enabled=True)
        self.approve(calls=3)
        retained="Indigo print run calibration uses the first sample."
        pending="Indigo print run calibration needs a second sample."
        def message(body,index):
            self.w.now+=1
            with self.w.db() as db:
                version=org_store.settings(db)["version"]
            return organization.act(self.w.service.swarm,dict(action="message",version=version,
                request_id=f"task-memory-{index}",member_id=self.w.members[0],body=body),
                now=self.w.now)["event_id"]
        first,second=message(retained,0),message(pending,1)
        for i in range(22):
            message(f"Unrelated lavender ledger row {i}.",i+2)
        self.assertEqual(agent_messages.catch_up(agent,self.w.transport),"caught_up")
        with agent.store() as db:
            rows={item["source_id"]:item["id"] for item in attention.observations(
                db,agent,["studio_chat"],limit=128)}
        ids=[rows[first],rows[second]]
        agent.consume_observations(ids[:1],retain=True)
        selected=agent.open_observations(ids)["items"]
        self.assertEqual([item["pending"] for item in selected],[False,True])
        # Private invitations do not disclose the task title/body. Inheritance
        # must not invent a query or offer another action for that blind card.
        self.answer(decision("accept","I can check the print run."))
        self.assertEqual(self.wake(),"ready")
        invite,actions=self.wire()
        self.assertEqual(set(actions),{"accept_1","decline_1"})
        self.assertTrue(invite["team_only"])
        self.assertNotIn("Ultraviolet launch",str(invite))
        self.assertNotIn(retained,str(invite))
        self.assertNotIn(pending,str(invite))
        # Once the signed assignment supplies the actual brief, its ordinary
        # private decision gets the same old source-labelled knowledge as
        # other private reasoning, without consuming or sharing either source.
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        prompt,actions=self.wire()
        self.assertTrue(prompt["team_only"])
        self.assertEqual(set(actions),{"submit_1","update_1","update_continue_1","decline_1"})
        self.assertEqual(prompt["records"][0]["title"],"Ultraviolet launch")
        self.assertNotIn("onboarding_context",prompt)
        self.assertNotIn("services",prompt)
        cards={card.get("source_id"):card for card in prompt["your_memory"]["reminders"]}
        for ident,body,is_pending in zip(ids,[retained,pending],[False,True]):
            self.assertEqual((cards[ident]["source_kind"],cards[ident]["direction"],cards[ident]["pending"]),
                             ("studio_chat","incoming",is_pending))
            self.assertIn(body,cards[ident]["thought"])
        self.assertEqual([item["pending"] for item in agent.open_observations(ids)["items"]],[False,True])
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertNotIn(retained,str(self.history()))
        self.assertNotIn(pending,str(self.history()))

    def _revision_survives_progress(self, private):
        self.invite(private=private)
        worker=self.w.reopen(0)
        with worker.store(write=True) as db:
            ai.grant(db,worker.actor,route=personal.LOCAL,private=True,calls=8)
        worker.prefer(personal.LOCAL)
        self.approve(calls=8)
        manager=self.w.founder.work
        member=self.w.members[0]

        def choose(step,body):
            self.answer(decision(step,body))
            self.assertEqual(self.wake(),"ready")
            return self.wire()[0]

        def review(body,operation):
            page=manager.sync()
            card=next(r for r in page["records"] if r["id"]==1)
            manager.task(1,"changes",member=member,grant=page["grant"],operation=operation,
                         stamp=card["task"]["stamp"],body=body)

        def own(client):
            view=client.task_history(1,grant=client.sync()["grant"])
            return next(i for i in view["task"]["commitments"] if i["member"]==member)

        choose("accept","I can compare the build profiles.")
        choose("submit","Only the azure profile passed.")
        review("Compare both build profiles.","first-revision")
        choose("update_continue","First profile verified.")
        for report in ("Second profile inspected.","Comparing final evidence."):
            prompt=choose("update_continue",report)
            self.assertIn("Compare both build profiles.",str(prompt))
            if private:
                self.assertIn("Only the azure profile passed.",str(prompt))
            item=own(self.a)
            self.assertEqual(item["revision_note"],"Compare both build profiles.")
            self.assertEqual(item["previous_submission"],dict(body="Only the azure profile passed.",truncated=False))
            self.assertNotIn("revision_note",own(self.b))
            self.assertNotIn("previous_submission",own(self.b))
        prompt=choose("submit","Both profiles passed now.")
        self.assertIn("Compare both build profiles.",str(prompt))
        for field in ("revision_note","previous_submission"):
            self.assertNotIn(field,own(self.a))
        review("Include the cold build checksum.","second-revision")
        prompt=choose("update_continue","Collecting the checksum.")
        self.assertIn("Include the cold build checksum.",str(prompt))
        self.assertNotIn("Only the azure profile passed.",str(prompt))
        item=own(self.a)
        self.assertEqual(item["revision_note"],"Include the cold build checksum.")
        self.assertEqual(item["previous_submission"],dict(body="Both profiles passed now.",truncated=False))
        page=self.a.sync()
        card=next(r for r in page["records"] if r["id"]==1)
        self.a.task(1,"decline",grant=page["grant"],operation="withdraw-revision",
                    stamp=card["task"]["stamp"],body="I cannot finish the remaining review.")
        self.assertEqual(own(self.a)["state"],"declined")
        for field in ("revision_note","previous_submission"):
            self.assertNotIn(field,own(self.a))

    def test_private_revision_survives_repeated_progress(self):
        self._revision_survives_progress(True)

    def test_public_revision_survives_repeated_progress(self):
        self._revision_survives_progress(False)

    def test_concurrent_team_commitments_do_not_lose_assignment_or_revision(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")

        def peer(step, body):
            before = self.history()["task"]
            page = self.b.sync()
            team = next(r for r in page["records"] if r["id"]==1)
            self.b.task(1,step,operation="peer-"+step,grant=page["grant"],
                        stamp=team["task"]["stamp"],body=body)
            after = self.history()["task"]
            self.assertNotEqual(before["stamp"],after["stamp"])
            self.assertEqual(before["assignment_stamp"],after["assignment_stamp"])

        # A peer update during the model reply changes the normal board stamp.
        # Lose the submit acknowledgement after the server has committed it.
        self.answer(decision("submit","Both profiles passed."),
                    during=lambda:peer("volunteer","An unrelated commitment."))
        sends = []
        def lost_commit(packet):
            reply = self.w.transport(packet)
            if packet["data"]["action"]=="task":
                sends.append(packet["data"]["operation"])
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost_commit),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(len(sends),1)
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.local.request.call_count,2)
        self.assertEqual(self.history()["task"]["state"],"submitted")

        self.manage(1,"changes",self.w.members[0])
        self.answer(decision("submit","Confirmed both profiles after revision."))
        # Change another commitment even after the assignee's last read.
        # Lose the first revised write before it reaches the server.
        attempts = []
        def lost_write(packet):
            if packet["data"]["action"]=="task":
                attempts.append(packet["data"]["operation"])
                if len(attempts)==1:
                    peer("update","Still comparing the unrelated logs.")
                    raise TimeoutError
            return self.w.transport(packet)
        self.assertEqual(self.wake(transport=lost_write),"check slot")
        self.assertEqual(self.wake(transport=lost_write),"ready")
        self.assertEqual(len(attempts),2)
        self.assertEqual(attempts[0],attempts[1])
        self.assertEqual(self.status()["last"],"posted")
        own = next(c for c in self.history()["task"]["commitments"] if c["member"]==self.w.members[0])
        self.assertEqual(own["body"],"Confirmed both profiles after revision.")
        self.assertEqual([e["step"] for e in self.history()["events"]
                          if e["actor"]==self.w.members[0]].count("submit"),2)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)

    def test_team_assignment_stamp_does_not_authorize_transfer_or_stale_work(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")
        before = self.history()["task"]
        page = self.a.sync()
        with self.assertRaises(records.HTTPStatusError) as rejected:
            self.a.task(1,"transfer",member=self.w.members[1],operation="narrow-transfer",
                        grant=page["grant"],stamp=before["assignment_stamp"],body="Not a self action.")
        self.assertEqual(rejected.exception.response.status_code,409)
        def moved():
            for client,step,member in ((self.a,"transfer",self.w.members[1]),(self.b,"accept","")):
                current = client.sync()
                client.task(1,step,member=member,operation="during-"+step,grant=current["grant"],
                            stamp=current["records"][0]["task"]["stamp"],body="Change of plans.")
        self.answer(decision("submit","This old assignee cannot submit."),during=moved)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        self.assertNotIn("submit",self.history()["task"]["offers"])
        page = self.a.sync()
        with self.assertRaises(records.HTTPStatusError) as rejected:
            self.a.task(1,"submit",operation="retired-stamp",grant=page["grant"],
                        stamp=before["assignment_stamp"],body="Stale assignment.")
        self.assertEqual(rejected.exception.response.status_code,409)
        self.assertFalse(any(e["step"]=="submit" for e in self.history()["events"]))

    def test_declined_team_transfer_restores_the_unsettled_assignment(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")
        page = self.a.sync()
        self.a.task(1,"transfer",member=self.w.members[1],operation="transfer",
                    grant=page["grant"],stamp=page["records"][0]["task"]["stamp"],body="Can you take this?")
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()
        page = self.b.sync()
        self.b.task(1,"decline",operation="decline",grant=page["grant"],
                    stamp=page["records"][0]["task"]["stamp"],body="I am unavailable.")
        self.answer(decision("submit","Both profiles passed."))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)

    def stale_public_invitation(self, step, *, exclusive=False, calls=4):
        self.b.publish(records.need(exclusive=exclusive),grant=self.b.sync()["grant"],operation="problem")
        self.offer(1)
        self.grant()
        self.approve(calls=calls)

        def interest():
            # Changes the public task stamp without withdrawing the invitation.
            page = self.b.sync()
            self.b.task(1,"interest",grant=page["grant"],operation="interest",
                        stamp=page["records"][0]["task"]["stamp"],body="I can help with the log.")

        self.answer(decision(step,"My original response."),during=interest)
        self.assertEqual(self.wake(),"completed" if calls==1 else "ready")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual([e["step"] for e in self.history()["events"]],["interest","offer"])

    def test_stale_public_acceptance_allows_a_different_decision(self):
        self.stale_public_invitation("accept")
        self.answer(decision("decline","My plans changed."))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("accept_1",self.wire()[1])
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual([e["step"] for e in self.history()["events"]],["decline","interest","offer"])

    def test_stale_public_decline_allows_one_voluntary_skip(self):
        self.stale_public_invitation("decline")
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertIn("decline_1",self.wire()[1])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual([e["step"] for e in self.history()["events"]],["interest","offer"])

    def test_stale_decline_only_invitation_keeps_later_acceptance_available(self):
        self.stale_public_invitation("decline",exclusive=True)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("accept_1",self.wire()[1])
        self.assertIn("decline_1",self.wire()[1])
        self.assertEqual(self.wake(),"waiting")
        self.a.claim(1,grant=self.a.sync()["grant"],operation="reserve")
        self.assertEqual(self.wake(),"ready")
        self.assertIn("accept_1",self.wire()[1])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],3)

    def test_stale_public_invitation_does_not_extend_the_allowance(self):
        self.stale_public_invitation("accept",calls=1)
        self.assertEqual(self.wake(),"idle")
        self.local.request.assert_called_once()

    def stale_acceptance_between_reservations(self, audience):
        self.b.publish(records.need(audience=audience,exclusive=True),
                       grant=self.b.sync()["grant"],operation="problem")
        self.offer(1)
        self.grant()
        self.approve(calls=2)
        grant = self.a.sync()["grant"]
        self.a.claim(1,grant=grant,operation="first",seconds=1)

        def change_holder():
            self.w.now += 2
            self.b.claim(1,grant=self.b.sync()["grant"],operation="other",seconds=1)

        self.answer(decision("accept","I can try."),during=change_holder)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.answer(personal.SKIP)
        self.assertIn("decline",self.history()["task"]["offers"])
        self.assertNotIn("accept",self.history()["task"]["offers"])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],1)
        self.w.now += 2
        self.a.claim(1,grant=grant,operation="again")
        self.assertEqual(self.wake(),"completed")
        self.assertIn("accept_1",self.wire()[1])
        self.assertEqual(self.status()["calls"],2)
        self.assertEqual(self.wake(),"idle")
        self.assertEqual([e["step"] for e in self.history()["events"]],["offer"])

    def test_public_stale_acceptance_does_not_wake_just_to_decline(self):
        self.stale_acceptance_between_reservations("studio")

    def test_team_stale_acceptance_does_not_wake_just_to_decline(self):
        self.stale_acceptance_between_reservations("team")

    def test_stale_team_decision_can_resume_after_suspension_without_duplicate_post(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")
        self.answer(decision("submit","This reply became stale."),during=lambda:self.manage(1,"duplicate"))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        self.manage(1,"useful")
        self.answer(decision("submit","Both profiles passed on the reopened task."))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"posted")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)
        submitted = [e for e in self.history()["events"] if e["step"]=="submit"]
        self.assertEqual([e["body"] for e in submitted],["Both profiles passed on the reopened task."])

    def test_stale_unacknowledged_team_write_reconciles_before_reopening(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=5)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")
        self.answer(decision("submit","This unacknowledged reply became stale."))
        packets = []
        def lost(packet):
            if packet["data"]["action"]=="task":
                packets.append(packet)
                raise TimeoutError
            return self.w.transport(packet)
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.status()["receipt"],"completed")
        self.manage(1,"duplicate")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
        self.manage(1,"useful")
        # The signed no-commit receipt advanced the application's serial,
        # so even a delayed copy of the original write cannot now take effect.
        with self.assertRaises(records.HTTPStatusError):
            self.w.transport(packets[0])
        self.answer(decision("submit","New decision on the reopened task."))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)
        submitted = [e for e in self.history()["events"] if e["step"]=="submit"]
        self.assertEqual([e["body"] for e in submitted],["New decision on the reopened task."])

    def test_team_revision_after_replaced_contribution_keeps_the_latest_result(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=4)
        self.answer(decision("accept","I can read the logs."))
        self.assertEqual(self.wake(),"ready")
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        grant = self.a.sync()["grant"]
        first = self.a.publish(dict(records.recipe(1),body="Obsolete result."),
                               grant=grant,operation="first-result")["id"]
        latest = "New evidence: " + "corroborated detail. "*24
        self.a.publish(dict(records.recipe(1,replaces=first),body=latest),
                       grant=grant,operation="replacement-result")
        self.manage(1,"changes",self.w.members[0])
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        packet, choices = self.wire()
        self.assertTrue(packet["team_only"])
        self.assertIn("submit_1",choices)
        self.assertEqual(packet["records"][0]["task"]["previous_submission"],
                         dict(body=latest[:300],truncated=True))
        self.assertEqual(packet["records"][0]["task"]["assignment_note"],
                         "Can you try an ochre example?")
        self.assertNotIn("Obsolete result",str(packet))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,3)

    def test_team_transfer_cancels_the_original_followup(self):
        self.invite(private=True)
        self.grant()
        self.approve()
        self.answer(decision("accept","I can check it."))
        self.assertEqual(self.wake(),"ready")
        for client,step,member in ((self.a,"transfer",self.w.members[1]),(self.b,"accept","")):
            page = client.sync()
            client.task(1,step,member=member,operation=step,grant=page["grant"],
                        stamp=page["records"][0]["task"]["stamp"],body="Change of plans.")
            self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

    def test_automatic_team_work_requires_the_original_participation_approval(self):
        self.grant()
        with self.w.db(write=True) as db:
            org_shared_work.change(db,self.w.now,self.w.goal,True)
        self.invite(private=True)
        def wake(limit):
            return self.w.fleet(0).tick(["worker"],peers={"worker":self.w.transport},
                                       participate=limit)["worker"]
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(wake(2),"ready")
        self.assertNotIn("indigo",str(self.wire()))
        self.assertEqual(wake(0),"idle")
        self.assertEqual(wake(3),"held")
        self.local.request.assert_called_once()
        self.answer(decision("submit","Both profiles passed."))
        self.assertEqual(wake(2),"completed")
        self.assertIn("indigo",str(self.wire()))
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.manage(1,"changes",self.w.members[0])
        self.assertEqual(wake(2),"idle")
        self.assertEqual(self.local.request.call_count,2)

    def test_incomplete_current_approval_cannot_expand_its_team_scope(self):
        from studio import agent_initiative
        self.invite(private=True)
        self.grant()
        self.approve()
        with self.w.reopen(0).store(write=True) as db:
            db.execute("UPDATE peer_initiative SET approval=json_remove(approval,'$.team_tasks')")
            prior = db.execute("SELECT approval FROM peer_initiative").fetchone()[0]
            with self.assertRaises(ValueError):
                agent_initiative.renew(db,"volunteer","build",prior)
        with self.assertRaises(ValueError):
            self.approve(calls=None)
        self.assertEqual(self.wake(),"held")
        self.local.request.assert_not_called()
        self.assertEqual(self.status()["calls"],0)
        with self.w.reopen(0).store() as db:
            self.assertEqual(db.execute("SELECT approval FROM peer_initiative").fetchone()[0],prior)

    def test_current_pending_invitation_keeps_its_original_assignment_stamp(self):
        from studio.agent_store import digest
        self.invite(private=True)
        self.grant()
        self.approve()
        task = next(r["task"] for r in self.a.sync()["records"] if r["id"]==1)
        mine = next(r for r in task["commitments"] if r["member"]==self.w.members[0])
        original = task.get("assignment_stamp",task["stamp"])
        signal = digest(["invitation",mine["offer_id"]])
        with patch.object(ai,"infer",side_effect=OSError):
            self.assertEqual(self.wake(),"check slot")
        with self.w.reopen(0).store() as db:
            run = json.loads(db.execute("SELECT run FROM peer_initiative").fetchone()[0])
        self.assertEqual(run["stamps"]["1"],original)
        self.assertEqual(run["stamps"]["assignment"],signal)
        self.answer(decision("accept","I can compare the profiles."))
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("indigo",str(self.wire()))
        self.local.request.assert_called_once()
        self.answer(decision("submit","Both profiles passed."))
        self.assertEqual(self.wake(),"completed")
        self.assertIn("indigo",str(self.wire()[0]))
        self.assertIn("submit_1",self.wire()[1])
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.local.request.call_count,2)

    def test_suspended_revision_is_offered_once_when_actionable(self):
        self.need()
        self.grant()
        self.approve(calls=4)
        self.answer(decision("contribute","Missing the platform headers.","Failed build"))
        self.assertEqual(self.wake(),"ready")
        self.manage(1,"changes",self.w.members[0])
        self.manage(1,"duplicate")
        self.assertEqual(self.wake(),"waiting")
        self.manage(1,"useful")
        self.answer(decision("submit","Only the minimal profile failed."))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("submit_1",self.wire()[1])
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)

    def test_only_invitations_in_the_decision_count_as_seen(self):
        for key in range(1,13):
            self.b.publish(dict(records.need(),title=f"Build for platform {key}"),
                           grant=self.b.sync()["grant"],operation=f"build-{key}")
            self.offer(key)
        self.grant()
        self.approve(calls=4)
        self.answer(personal.SKIP)
        shown = set()
        for _ in range(2):
            self.assertEqual(self.wake(),"ready")
            offered = {name for name in self.wire()[1] if name.startswith("accept_")}
            self.assertTrue(offered - shown)
            shown.update(offered)
        self.assertEqual(shown,{f"accept_{i}" for i in range(1,13)})
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)

    def during_decision(self, first, second):
        self.pair()
        self.offer(first)
        self.respond(first,during=lambda:self.offer(second))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"posted")
        self.respond(second)
        self.assertEqual(self.wake(),"ready")
        self.verify_pair(2)

    def test_private_arrival_during_public_decision(self):
        self.during_decision(1,2)

    def test_public_arrival_during_private_decision(self):
        self.during_decision(2,1)

    def test_reconcile_private_receipt_before_acting_on_public_offer(self):
        self.pair()
        self.offer(1)
        self.offer(2)
        self.respond(2)
        def lost(packet):
            reply = self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["calls"],1)
        self.respond(1)
        self.assertEqual(self.wake(),"ready")
        self.verify_pair(2)

    def test_isolated_turn_does_not_consume_a_public_note_or_repeat_a_skip(self):
        self.invite(private=True)
        self.note()
        self.grant()
        self.approve(calls=3)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("An unrelated change.",str(self.wire()))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("An unrelated change.",str(self.wire()))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)

    def test_two_audiences_cannot_exceed_one_call_approval(self):
        self.pair(calls=1)
        self.offer(1)
        self.offer(2)
        self.respond(2)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.history()["task"]["state"],"offered")
        self.local.request.assert_called_once()
        self.approve(operation="next",calls=1)
        self.respond(1)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.history()["task"]["state"],"working")
        self.assertEqual(self.local.request.call_count,2)

    def test_offer_across_pages_voluntary_acceptance_and_progress(self):
        self.invite()
        leader = self.w.founder.work
        grant = leader.sync()["grant"]
        for i in range(18):
            leader.publish(dict(kind="record",title=f"Note {i}",body="Other updates."),
                           grant=grant,operation=f"noise-{i}")
        self.grant()
        self.assertEqual(self.wake(),"idle")
        self.approve()
        self.answer(decision("accept","I can check it before lunch."))
        self.assertEqual(self.wake(),"ready")
        packet, choices = self.wire()
        self.assertEqual(packet["records"][0]["id"],1)
        self.assertIn("ochre example",str(packet))
        self.assertIn("decline_1",choices)
        self.assertIn("accept_1",choices)
        self.assertNotIn("stamp",str(packet))
        self.assertEqual(self.history()["task"]["state"],"working")
        self.answer(decision("update","So far both readers agree."))
        self.assertEqual(self.wake(),"completed")
        self.assertIn("I can check it before lunch.",str(self.wire()[0]))
        self.assertEqual([r["step"] for r in self.history()["events"]],["update","accept","offer"])
        self.assertEqual(self.local.request.call_count,2)

    def test_team_invitation_without_private_content_or_public_post_option(self):
        self.invite(private=True)
        self.grant()
        self.approve()
        self.answer(decision("decline","I cannot cover that today."))
        self.assertEqual(self.wake(),"ready")
        packet, choices = self.wire()
        self.assertEqual(set(choices),{"accept_1","decline_1"})
        for word in ("indigo","Ultraviolet","ochre",personal.FOCUS):
            self.assertNotIn(word,str(packet))
        self.assertEqual(self.history()["events"][0]["step"],"decline")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(self.b.sync()["records"]),1)
        self.local.request.assert_called_once()

    def test_large_cards_yield_to_a_direct_invitation_without_cutting_text(self):
        self.invite()
        for n in range(8):
            item = dict(kind="opportunity",title="測試"+"📋"*98,body="🔎"*800,expected="📁"*300)
            key = self.b.publish(item,grant=self.b.sync()["grant"],operation=f"new-{n}")["id"]
            for client in (self.b,self.w.founder.work):
                page = client.sync()
                stamp = next(row for row in page["records"] if row["id"]==key)["task"]["stamp"]
                client.task(key,"volunteer",grant=page["grant"],operation=f"help-{n}",
                            stamp=stamp,body="📂"*300)
        self.grant()
        self.approve(calls=1)
        self.answer(decision("accept","I will take this on."))
        self.assertEqual(self.wake(),"completed")
        packet, choices = self.wire()
        self.assertLess(len(packet["records"]),9)
        self.assertIn("accept_1",choices)
        self.assertEqual(packet["records"][1]["body"],item["body"])
        self.assertNotIn("reply_2",choices)
        self.assertEqual(self.history()["task"]["state"],"working")

    def test_private_invitation_skipped_once_then_normal_public_choices(self):
        self.invite(private=True)
        self.grant()
        self.approve()
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"offered")
        self.assertEqual(self.wake(),"waiting")
        self.note()
        self.assertEqual(self.wake(),"completed")
        self.assertIn("idea",self.wire()[1])
        self.assertNotIn("indigo",str(self.wire()))
        self.assertEqual(len(self.history()["events"]),1)

    def test_other_volunteers_do_not_consume_my_remaining_call(self):
        self.need()
        self.grant()
        self.approve()
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(),"ready")
        for step in ("volunteer","update","submit"):
            page = self.b.sync()
            self.b.task(1,step,grant=page["grant"],operation=step,
                        stamp=page["records"][0]["task"]["stamp"],body="Comparing formats.")
            self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],1)
        self.local.request.assert_called_once()
        self.note()
        self.assertEqual(self.wake(),"completed")

    def test_reply_to_review_is_a_fresh_choice_even_with_no_new_posts(self):
        self.need()
        self.grant(1)
        self.approve(1)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(1),"ready")
        leader = self.w.founder.work
        page = leader.sync()
        leader.task(1,"question",grant=page["grant"],operation="ask",
                    stamp=page["records"][0]["task"]["stamp"],body="What version failed first?")
        self.answer(decision("answer","The first failure appeared in version four."))
        self.assertEqual(self.wake(1),"completed")
        self.assertIn("What version failed first?",str(self.wire()[0]))
        self.assertEqual(self.history()["events"][0]["step"],"answer")

    def test_transfer_request_requires_acceptance_without_changing_home_role(self):
        self.need()
        first, second = self.w.members
        def roles():
            with self.w.db() as db:
                return [tuple(db.execute("SELECT role,parent_id FROM org_members WHERE id=%s",(member,)).fetchone())
                        for member in self.w.members]
        before = roles()
        for n in (0,1):
            self.grant(n)
            self.approve(n)
        self.answer(decision("volunteer","I can check the samples."))
        self.assertEqual(self.wake(),"ready")
        self.answer(decision("transfer","Could you cover the second check?",second))
        self.assertEqual(self.wake(),"completed")
        self.assertIn(second,self.wire()[0]["people"])
        def states():
            return {c["member"]:c["state"] for c in self.history()["task"]["commitments"]}
        self.assertEqual(states(),{first:"working",second:"offered"})
        self.answer(decision("accept","I have time to do it."))
        self.assertEqual(self.wake(1),"ready")
        self.assertEqual(states(),{first:"transferred",second:"working"})
        self.assertEqual(roles(),before)
        self.answer(personal.SKIP)
        self.assertEqual(self.wake(1),"completed")
        self.assertIn("submit_1",self.wire()[1])
        self.assertEqual(self.wake(1),"idle")

    def lost_task(self, *, commit, regrant=False):
        self.need()
        self.grant()
        self.approve(calls=1)
        self.answer(decision("interest","I would like to try the release team for a week."))
        sends = []
        def transport(packet):
            if packet["data"]["action"]=="task":
                sends.append(packet["data"]["operation"])
                if len(sends)==1:
                    if commit:
                        self.w.transport(packet)
                    raise TimeoutError
            return self.w.transport(packet)
        self.assertEqual(self.wake(transport=transport),"check slot")
        self.assertEqual(self.status()["receipt"],"completed")
        if regrant:
            self.grant()
        self.assertEqual(self.wake(transport=transport),"completed")
        accepted = commit or not regrant
        self.assertEqual(self.status()["last"],"posted" if accepted else "stale")
        self.assertEqual(len(self.history()["events"]),int(accepted))
        self.assertEqual(sends,[sends[0]]*(1 if commit or regrant else 2))
        self.local.request.assert_called_once()

    def test_lost_before_remote_commit(self):
        self.lost_task(commit=False)

    def test_known_commit_after_grant_changes_is_only_reconciled(self):
        self.lost_task(commit=True,regrant=True)

    def test_new_grant_cannot_publish_an_old_unsent_choice(self):
        self.lost_task(commit=False,regrant=True)

    def test_current_offer_is_required_after_inference(self):
        self.need()
        self.grant()
        self.approve(calls=1)
        def changed():
            page = self.b.sync()
            self.b.task(1,"volunteer",grant=page["grant"],operation="together",
                        stamp=page["records"][0]["task"]["stamp"],body="I can look at it.")
        self.answer(decision("volunteer","I can read the logs."),during=changed)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual([e["actor"] for e in self.history()["events"]],[self.w.members[1]])
        self.local.request.assert_called_once()

    def test_new_grant_retires_an_unspent_offer_before_a_fresh_decision(self):
        self.grant()
        self.approve(calls=1)
        with patch.object(ai,"infer",side_effect=OSError):
            self.assertEqual(self.wake(),"check slot")
        self.grant()
        self.answer(personal.IDEA)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual((self.status()["calls"],self.status()["pending"]),(0,""))
        self.local.request.assert_not_called()
        self.assertEqual(self.wake(),"completed")
        self.local.request.assert_called_once()

    def test_overlap_at_reservation_and_retirement(self):
        # The second worker retires an unspent offer. A delayed predecessor
        # must not dispatch after its run was cleared, even at the same spent count.
        self.grant()
        self.approve(calls=1)
        self.answer(personal.IDEA)
        infer = ai.infer
        def changed(*args,**kw):
            self.note()
            self.assertEqual(self.wake(),"ready")
            return infer(*args,**kw)
        with patch.object(ai,"infer",side_effect=changed):
            self.assertEqual(self.wake(),"held")
        self.assertEqual(self.status()["calls"],0)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"idle")
        self.assertIn("An unrelated change.",str(self.wire()[0]))
        self.local.request.assert_called_once()
        self.assertEqual(len(self.a.sync()["records"]),2)

    def test_reservation_wins_while_second_worker_reads_updated_board(self):
        self.grant()
        self.approve(calls=1)
        offered, reserve, dispatched, finish = (Event() for _ in range(4))
        infer = ai.infer
        def delayed(*args,**kwargs):
            offered.set()
            self.assertTrue(reserve.wait(10))
            return infer(*args,**kwargs)
        def model():
            dispatched.set()
            self.assertTrue(finish.wait(10))
        def transport(packet):
            response = self.w.transport(packet)
            if packet["data"]["action"]=="sync":
                reserve.set()
                self.assertTrue(dispatched.wait(10))
            return response
        self.answer(personal.IDEA,during=model)
        with patch.object(ai,"infer",side_effect=delayed), ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.wake)
            try:
                self.assertTrue(offered.wait(10))
                self.note()
                self.assertEqual(self.wake(transport=transport),"unknown")
                self.assertEqual(self.status()["calls"],1)
            finally:
                reserve.set()
                finish.set()
            self.assertEqual(first.result(10),"completed")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(self.wake(),"idle")
        self.local.request.assert_called_once()
        self.assertEqual(len(self.a.sync()["records"]),1)


class Supervised(TestCase):
    """An independently hosted coordinator reviews one team at a time."""
    setUp = supervisor.Supervision.setUp
    send = supervisor.Supervision.send
    search = supervisor.Supervision.search
    query = supervisor.Supervision.query
    approve = supervisor.Supervision.approve
    wake = supervisor.Supervision.wake
    status = supervisor.Supervision.status

    def branch(self):
        from tests.independent_fixtures import place
        self.p.submit("Mika")
        def appoint(packet):
            ids = {r["name"]:r["application"] for r in packet["applications"]}
            return dict(placements=[place(ids["Mika"],sector="engineering",rank="manager",role="Lead"),
                                    place(ids["Tala"],ids["Mika"],"engineering",role="QA")])
        self.p.call(self.p.decision("leaders",appoint))
        self.staff = Client(self.peer,self.send)
        self.lead = Client(self.p.agent,self.send)
        self.grant = self.staff.sync()["grant"]

    def private_need(self):
        self.staff.publish(records.need(audience="team") | {"body":"Check the teal pilot case."},
                           grant=self.grant,operation="pilot")

    def test_no_private_review_without_authorization(self):
        self.branch()
        self.private_need()
        self.approve(oversee=False,calls=2)
        self.assertEqual(self.wake(personal.SKIP),"ready")
        self.assertNotIn("teal",str(self.model.call_args))
        self.assertEqual(self.wake(),"waiting")
        self.model.assert_called_once()

    def test_private_review_cannot_acknowledge_a_public_opening(self):
        self.branch()
        self.staff.publish(records.need(),grant=self.grant,operation="public")
        self.private_need()
        self.approve(calls=3)
        self.assertEqual(self.wake(personal.SKIP),"ready")
        self.assertIn("teal",self.model.call_args.args[1])
        self.assertNotIn("missing package",self.model.call_args.args[1])
        self.assertEqual(self.wake(personal.SKIP),"ready")
        self.assertIn("missing package",self.model.call_args.args[1])
        self.assertNotIn("teal",self.model.call_args.args[1])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)

    def test_private_task_author_can_choose_answer_without_supervisory_approval(self):
        from studio import agent_initiative as initiative
        from studio.agent import Agent

        self.branch()
        self.private_need()
        self.staff.publish(records.need() | {"title":"Unrelated public activity"},
                           grant=self.grant,operation="public")
        with self.peer.store(write=True) as db:
            ai.grant(db,self.peer.actor,route="llama:test",private=True)
        self.peer.prefer("llama:test")
        self.approve(self.peer,oversee=False,calls=4)
        self.approve(calls=2)

        def author(answer=personal.SKIP, transport=None):
            self.model.side_effect=lambda *args,**kw:(json.dumps(answer),(24,11))
            return initiative.idle(Agent(self.peer.path),transport or self.send)

        self.assertEqual(author(),"ready")
        self.assertEqual(author(),"waiting")
        self.assertEqual(self.wake(decision("question","Which private pilot case did you check?")),"ready")
        before=self.staff.sync()
        task=next(r["task"] for r in before["records"] if r["id"]==1)
        self.assertIn("answer",task["offers"])
        self.assertEqual(author(),"ready")  # The author may defer explicitly.
        prompt=json.loads(self.model.call_args.args[1])
        self.assertTrue(prompt["team_only"])
        self.assertEqual([r["id"] for r in prompt["records"]],[1])
        self.assertIn("Which private pilot case",str(prompt))
        self.assertNotIn("Unrelated public activity",str(prompt))
        choices=actual_functions(self.model.call_args.kwargs)["board_action"]["properties"]["choice"]["enum"]
        self.assertEqual(set(choices),{"answer_1"})
        count=self.model.call_count
        self.assertEqual(author(),"waiting")
        self.assertEqual(self.model.call_count,count)

        page=self.lead.sync()
        manager_task=next(r["task"] for r in page["records"] if r["id"]==1)
        self.assertNotIn("answer",manager_task["offers"])
        with self.assertRaises(ValueError):
            self.lead.task(1,"answer",grant=page["grant"],operation="not-author",
                           stamp=manager_task["stamp"],body="Not the author's answer.")
        self.lead.task(1,"revise",grant=page["grant"],operation="revise",
                       stamp=manager_task["stamp"],body="Please clarify the pilot version.")
        with self.assertRaises(ValueError):
            self.staff.task(1,"answer",grant=before["grant"],operation="old-question",
                            stamp=task["stamp"],body="The old question is no longer current.")

        sent=[]
        def lost(packet):
            reply=self.send(packet)
            if packet["data"]["action"]=="task":
                sent.append(packet["data"])
                raise TimeoutError
            return reply
        with self.assertRaises(TimeoutError):
            author(decision("answer","Version six covers the teal pilot."),lost)
        count=self.model.call_count
        self.assertEqual(author(),"ready")
        self.assertEqual(author(),"waiting")
        self.assertEqual(self.model.call_count,count)
        history=self.staff.task_history(1,grant=self.staff.sync()["grant"])
        self.assertEqual([e["body"] for e in history["events"] if e["step"]=="answer"],
                         ["Version six covers the teal pilot."])
        self.assertEqual(len(sent),1)
        self.assertEqual(set(sent[0]),{"action","target","step","grant","operation","stamp","body","member","operator"})
        self.assertEqual(sent[0]["target"],1)

    def test_aster_private_question_and_public_curation_with_resource_review_first(self):
        self.branch()
        self.private_need()
        self.search()
        self.approve(calls=4)
        self.assertEqual(self.wake(),"ready")
        self.assertIn("shared_uses",self.model.call_args.args[1])
        self.assertNotIn("teal",self.model.call_args.args[1])
        self.assertEqual(self.wake(decision("question","Is this a repeat or a new version?")),"ready")
        self.assertIn("teal",self.model.call_args.args[1])
        actions = actual_functions(self.model.call_args.kwargs)["board_action"]["properties"]["choice"]["enum"]
        self.assertIn("question_1",actions)
        self.assertFalse(set(actions)&{"new_need","idea","contribute_1","reply_1","volunteer_1"})
        task = self.staff.sync()["records"][0]["task"]
        self.assertEqual(task["state"],"question")
        self.assertIn("answer",task["offers"])
        self.assertEqual(self.wake(),"waiting")
        self.staff.publish(records.need(),grant=self.grant,operation="public")
        self.assertEqual(self.wake(decision("duplicate","Already covered in the release checklist.",target=2)),"ready")
        self.assertNotIn("teal",self.model.call_args.args[1])
        self.assertEqual(self.lead.sync()["records"][0]["task"]["state"],"duplicate")
        self.search("Check a second reference.")
        self.assertEqual(self.wake(),"completed")
        self.assertIn("shared_uses",self.model.call_args.args[1])
        self.assertEqual(self.status()["calls"],4)
        self.assertEqual(self.model.call_count,4)


def step(kind, body, member="", target=1):
    return dict(kind=kind,target=target,title="",body=body,detail=member)
