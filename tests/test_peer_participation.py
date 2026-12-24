"""Optional task decisions on ordinary turns, using offline workers and real board receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, org_peers, org_shared_work, org_store
from studio.agent_peers import Client
from tests import test_agent_initiative as personal, test_agent_supervision as supervisor
from tests import test_peer_records as records, test_peer_turns_formed as hosted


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
        with self.w.db(write=True) as db:
            lead = org_store.member(db,self.w.members[0])["parent_id"]
            page = org_peers.summary(db,lead,self.w.now)
            stamp = next(r for r in page["records"] if r["id"]==target)["task"]["stamp"]
            org_peers.task(db,lead,self.w.now,page["grant"],f"ask-{target}",target,"offer",stamp,
                           "Can you try an ochre example?",self.w.members[0])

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
        self.assertEqual(set(self.wire()[1]),{"accept_2","decline_2","skip"})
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
        with self.w.db(write=True) as db:
            page = org_peers.summary(db,"coordinator",self.w.now)
            stamp = next(r for r in page["records"] if r["id"]==target)["task"]["stamp"]
            org_peers.task(db,"coordinator",self.w.now,page["grant"],f"{step}-{target}",
                           target,step,stamp,"Compare both build profiles.",member)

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
        self.assertEqual(set(self.wire()[1]),{"accept_1","decline_1","skip"})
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
        self.assertEqual(set(actions),{"submit_1","update_1","decline_1","skip"})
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

    def test_renewing_an_older_approval_keeps_team_text_out(self):
        self.invite(private=True)
        self.grant()
        self.approve()
        with self.w.reopen(0).store(write=True) as db:
            db.execute("UPDATE peer_initiative SET approval=json_remove(approval,'$.team_tasks')")
        self.approve(calls=None)
        self.answer(decision("accept","I can check this."))
        self.assertEqual(self.wake(),"ready")
        self.assertNotIn("indigo",str(self.wire()))
        self.assertEqual(self.wake(),"waiting")
        self.local.request.assert_called_once()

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
        with self.w.db(write=True) as db:
            for i in range(18):
                org_peers.publish(db,"coordinator",self.w.now,org_peers.grant(db,"coordinator",self.w.now),
                                  f"noise-{i}",dict(kind="record",title=f"Note {i}",body="Other updates."))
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
        self.assertEqual(set(choices),{"accept_1","decline_1","skip"})
        for word in ("indigo","Ultraviolet","ochre",personal.FOCUS):
            self.assertNotIn(word,str(packet))
        self.assertEqual(self.history()["events"][0]["step"],"decline")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(self.b.sync()["records"]),1)
        self.local.request.assert_called_once()

    def test_large_cards_yield_to_a_direct_invitation_without_cutting_text(self):
        self.invite()
        with self.w.db(write=True) as db:
            for n in range(8):
                now, author = self.w.now,self.w.members[1]
                item = dict(kind="opportunity",title="測試"+"📋"*98,body="🔎"*800,expected="📁"*300)
                key = org_peers.publish(db,author,now,org_peers.grant(db,author,now),f"new-{n}",item)["id"]
                for actor in (author,"coordinator"):
                    page = org_peers.summary(db,actor,now)
                    org_peers.task(db,actor,now,page["grant"],f"help-{n}",key,"volunteer",
                                   page["records"][0]["task"]["stamp"],"📂"*300)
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
        with self.w.db(write=True) as db:
            page = org_peers.summary(db,"coordinator",self.w.now)
            org_peers.task(db,"coordinator",self.w.now,page["grant"],"ask",1,"question",
                           page["records"][0]["task"]["stamp"],"What version failed first?")
        self.answer(decision("answer","The first failure appeared in version four."))
        self.assertEqual(self.wake(1),"completed")
        self.assertIn("What version failed first?",str(self.wire()[0]))
        self.assertEqual(self.history()["events"][0]["step"],"answer")

    def test_transfer_request_requires_acceptance_without_changing_home_role(self):
        self.need()
        first, second = self.w.members
        def roles():
            with self.w.db() as db:
                return [tuple(db.execute("SELECT role,parent_id FROM org_members WHERE id=?",(member,)).fetchone())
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
        from tests.test_org_formation import place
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
        actions = self.model.call_args.kwargs["schema"]["properties"]["action"]["enum"]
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


class Hosted(TestCase):
    ordinary = hosted.FormedTurns.ordinary
    board = hosted.FormedTurns.board

    def setUp(self):
        hosted.FormedTurns.setUp(self)
        hosted.FormedTurns.form(self)

    def task(self, target=1):
        with org_store.database(self.f.path) as db:
            row = org_peers.owner(db,self.f.now,before=target+1,limit=1)["records"][0]
            self.assertEqual(row["id"],target)
            return row["task"]

    def post(self, actor, item):
        with org_store.database(self.f.path,write=True) as db:
            return org_peers.publish(db,actor,self.f.now,org_peers.grant(db,actor,self.f.now),
                                     "extra-"+str(item["title"]).replace(" ","-"),item)

    def test_manager_question_author_reply_then_duplicate_or_reopen(self):
        self.ordinary("rpc",peer=hosted.NEED)
        packet = self.ordinary("coordinator",peer=step("question","Does this differ from the last case?"))
        self.assertNotIn("stamp",str(packet["peer_board"]))
        self.assertEqual(self.task()["state"],"question")
        self.f.restart()
        packet = self.ordinary("rpc",peer=step("answer","It repeats the earlier example."))
        self.assertIn("Does this differ",str(packet["peer_board"]))
        self.ordinary("coordinator",peer=step("duplicate","We already covered this in the first check."))
        self.assertEqual(self.task()["state"],"duplicate")
        self.ordinary("coordinator",peer=step("useful","A new client version makes this worth checking."))
        self.assertEqual(self.task()["state"],"open")
        self.assertEqual(self.f.usage()["calls"],5)
        self.assertFalse(self.f.tick(after=10))

    def test_manager_invites_worker_without_changing_role_or_forcing_acceptance(self):
        self.ordinary("rpc",peer=hosted.NEED)
        role = self.f.one("SELECT role FROM org_members WHERE id='engineering-tools'")[0]
        packet = self.ordinary("engineering",peer=step("offer","Would you test a parser too?","engineering-tools"))
        self.assertIn("engineering-tools",packet["peer_board"]["people"])
        self.assertEqual(self.task()["state"],"offered")
        for n in range(17):
            self.post("rpc",dict(kind="record",title=f"Churn {n}",body="Different subject."))
        packet = self.ordinary("engineering-tools")
        self.assertIn("Would you test",str(packet["peer_board"]["recent"][0]))
        self.assertEqual(self.task()["state"],"offered")
        self.ordinary("engineering-tools",peer=step("decline","My earlier test is still running."))
        self.assertEqual(self.task()["commitments"][0]["state"],"declined")
        self.assertEqual(role,self.f.one("SELECT role FROM org_members WHERE id='engineering-tools'")[0])
        self.assertEqual(self.f.usage()["calls"],4)

    def test_interest_is_not_an_appointment_and_review_is_never_automatic(self):
        self.ordinary("rpc",peer=hosted.NEED)
        self.ordinary("engineering-tools",peer=step("interest","I can also try release communications."))
        self.assertEqual(self.task()["commitments"][0]["state"],"interested")
        self.ordinary("engineering-tools",peer=step("volunteer","I have time to compare these."))
        self.ordinary("engineering-tools",peer=step("submit","Both receipts use event 512."))
        packet = self.ordinary("coordinator")
        self.assertIn("release communications",str(packet["peer_board"]))
        self.assertEqual(self.task()["state"],"submitted")
        self.ordinary("engineering",peer=step("changes","Record the second client's version.","engineering-tools"))
        packet = self.ordinary("engineering-tools",peer=step("submit","Both agree on v3 with event 512."))
        self.assertIn("second client's version",str(packet["peer_board"]))
        self.ordinary("coordinator",peer=step("approve","Both receipts and versions now match.","engineering-tools"))
        self.assertEqual(self.task()["state"],"approved")
        self.assertEqual(self.f.usage()["calls"],8)

    def test_superseded_task_choice_cannot_cancel_an_unrelated_handoff(self):
        self.ordinary("rpc",peer=hosted.NEED)
        def supersede():
            with org_store.database(self.f.path,write=True) as db:
                page = org_peers.summary(db,"engineering",self.f.now)
                org_peers.task(db,"engineering",self.f.now,page["grant"],"pause",1,"revise",
                               page["records"][0]["task"]["stamp"],"Clarify the version first.")
        self.ordinary("engineering-tools",peer=step("volunteer","I have spare time this week."),
                      during=supersede,messages=[hosted.fixture.mail("engineering")])
        self.assertEqual(self.task()["state"],"revise")
        self.assertEqual(self.task()["commitments"],[])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE title='Peer post held'")[0],1)
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='handoff'")[0],"engineering")
        self.assertEqual(self.f.usage()["calls"],2)

    def test_team_task_text_cannot_be_shared_studio_wide(self):
        self.post("rpc",records.need(audience="team"))
        secret = "Violet labels require a delayed release."
        self.ordinary("engineering-tools",peer=step("volunteer",secret))
        self.assertEqual(self.task()["state"],"working")
        packet = self.ordinary("coordinator",peer=dict(hosted.NEED,body=secret))
        self.assertIn(secret,str(packet["peer_board"]))
        self.assertEqual(len(self.board()),1)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE title='Peer post held'")[0],1)

    def test_oversight_can_ask_the_author_but_cannot_contribute_or_relay(self):
        self.post("rpc",records.need(audience="team"))
        packet = self.ordinary("coordinator",peer=dict(hosted.NOTE,target=1))
        row = packet["peer_board"]["recent"][0]
        self.assertTrue(row["oversight"])
        self.assertNotIn("volunteer",row["task"]["offers"])
        self.assertEqual(len(self.board()),1)
        self.ordinary("coordinator",peer=step("question","Do you have a second trace?"))
        self.assertEqual(self.task()["state"],"question")
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE title='Peer post held'")[0],1)

    def test_only_explicitly_shared_direction_may_be_title(self):
        goal = "Check public release notes"
        self.f.update("UPDATE org_control SET goal=?",goal)
        self.ordinary("rpc",peer=dict(hosted.NEED,title=goal))
        self.assertEqual(self.board(),[])
        with org_store.database(self.f.path,write=True) as db:
            org_shared_work.change(db,self.f.now,goal,True)
        self.ordinary("rpc",peer=dict(hosted.NEED,title=goal))
        self.assertEqual(self.board()[0]["title"],goal)
