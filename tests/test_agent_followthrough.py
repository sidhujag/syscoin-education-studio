"""One opportunity to act on your own fresh commitment, within the same approval."""
from unittest import TestCase

from studio import agent_inference
from tests import test_agent_initiative as base
from tests import test_peer_participation as peers


class FollowThrough(TestCase):
    setUp = peers.Personal.setUp
    grant = peers.Personal.grant
    approve = peers.Personal.approve
    status = peers.Personal.status
    wake = peers.Personal.wake
    answer = peers.Personal.answer
    history = peers.Personal.history
    wire = peers.Personal.wire
    need = peers.Personal.need
    offer = peers.Personal.offer
    manage = peers.Personal.manage

    def start(self, step="volunteer", calls=4, *, private=False):
        self.need(private=private)
        if step=="accept":
            self.offer(1)
        self.grant()
        self.approve(calls=calls)
        self.answer(peers.decision(step,"I'll check the compiler options."))
        self.assertEqual(self.wake(),"ready" if calls>1 else "completed")

    def act(self, step, *, client=None, member=""):
        client = client or self.a
        page = client.sync()
        client.task(1,step,operation="manual-"+step,body="Another step.",
                    member=member,stamp=page["records"][0]["task"]["stamp"],grant=page["grant"])

    def quiet(self, calls):
        for _ in range(2):
            self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],calls)
        self.assertEqual(self.local.request.call_count,calls)

    def test_submit_after_other_volunteer_without_any_new_post(self):
        self.start()
        self.act("volunteer",client=self.b)
        self.answer(peers.decision("submit","On build 17 only the debug profile failed."))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("submit_1",self.wire()[1])
        self.assertEqual(self.history()["events"][0]["step"],"submit")
        self.quiet(2)

    def test_accepted_offer_survives_another_volunteers_update(self):
        self.start("accept")
        self.act("volunteer",client=self.b)
        self.act("update",client=self.b)
        self.answer(peers.decision("update","Waiting for the build log."))
        self.assertEqual(self.wake(),"ready")
        self.assertIn("update_1",self.wire()[1])
        self.assertEqual(self.history()["events"][0]["step"],"update")
        self.quiet(2)

    def test_explicit_progress_continuation_recovers_once_and_finishes(self):
        self.start("accept", calls=4)
        self.answer(peers.decision("update_continue","First profile verified."))
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        events=self.history()["events"]
        self.assertEqual(events[0]["step"],"update")
        self.assertEqual(len([r for r in events if r["step"]=="update"]),1)
        self.act("volunteer",client=self.b)
        self.act("update",client=self.b)
        self.answer(peers.decision("submit","Both profiles verified."))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["events"][0]["step"],"submit")
        self.quiet(3)

    def test_explicit_continuation_can_skip_or_be_replaced(self):
        self.start(calls=5)
        self.answer(peers.decision("update_continue","First profile verified."))
        self.assertEqual(self.wake(),"ready")
        self.answer(base.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.quiet(3)
        # The same consumed event cannot wake once more through a newly
        # approved isolated continuation rather than the public board.
        self.w.reopen(0).continuation(dict(route=base.LOCAL,effort="low",steps=2,budget_micros=0))
        self.quiet(3)
        # A different worker's manual update is not an authorization to rearm.
        self.act("update")
        self.quiet(3)

    def test_manual_replacement_before_progress_wake_retires_original_event(self):
        self.start(calls=5)
        self.answer(peers.decision("update_continue","First profile verified."))
        self.assertEqual(self.wake(),"ready")
        original,=self.history()["task"]["commitments"]
        self.act("update")
        newer,=self.history()["task"]["commitments"]
        self.assertNotEqual(newer["progress_id"],original["progress_id"])
        self.quiet(2)

    def test_continuation_does_not_extend_call_allowance(self):
        self.start(calls=2)
        self.answer(peers.decision("update_continue","First profile verified."))
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.local.request.call_count,2)

    def test_skip_consumes_only_one_followup_even_with_paid_authority(self):
        self.need()
        self.grant(paid=True)
        self.approve(calls=4,allow_paid=True)
        for choice in (peers.decision("volunteer","I can help."),base.SKIP):
            self.remote.getresponse.side_effect = lambda choice=choice: base.http.reply(
                base.openai_reply(self.remote, choice))
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["events"][0]["step"],"volunteer")
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.remote.request.call_count,2)
        self.local.request.assert_not_called()

    def test_no_new_approval_for_manual_or_preexisting_commitment(self):
        self.need()
        self.grant()
        self.approve(calls=4)
        self.answer(base.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.act("volunteer")
        self.quiet(1)

    def test_update_from_another_worker_already_advanced_the_commitment(self):
        self.start()
        mine, = self.history()["task"]["commitments"]
        self.assertEqual(mine["start_id"],mine["volunteer_id"])
        theirs, = self.b.sync()["records"][0]["task"]["commitments"]
        self.assertNotIn("start_id",theirs)
        self.act("update")
        updated, = self.history()["task"]["commitments"]
        self.assertNotIn("start_id",updated)
        self.assertEqual(updated["volunteer_id"],mine["volunteer_id"])
        self.quiet(1)

    def test_submission_from_another_worker_already_finished_the_commitment(self):
        self.start("accept")
        self.act("submit")
        self.quiet(1)

    def test_dropped_commitment_does_not_wake(self):
        self.start()
        self.act("decline")
        self.quiet(1)

    def test_sending_a_handoff_consumes_the_followup(self):
        self.start()
        self.act("transfer",member=self.w.members[1])
        self.quiet(1)
        self.act("accept",client=self.b)
        self.quiet(1)

    def _handoff_refusal(self, *, private, accept=False, consumed=False, calls=4, revoke=False, progress=False):
        self.start("accept" if private else "volunteer",calls=calls,private=private)
        if progress:
            self.answer(peers.decision("update_continue","First profile checked."))
            self.assertEqual(self.wake(),"ready")
        initial=next(c for c in self.history()["task"]["commitments"] if c["member"]==self.w.members[0])
        if consumed:
            self.answer(base.SKIP)
            self.assertEqual(self.wake(),"ready")
        used=1+int(progress)+int(consumed)
        self.act("transfer",member=self.w.members[1])
        if calls==used:
            self.assertEqual(self.wake(),"idle")
        else:
            self.quiet(used)
        self.act("accept" if accept else "decline",client=self.b)
        mine=next(c for c in self.history()["task"]["commitments"] if c["member"]==self.w.members[0])
        if accept:
            self.assertEqual(mine["state"],"transferred")
            self.assertNotIn("start_id",mine)
            self.quiet(used)
        else:
            self.assertEqual(mine["state"],"working")
            marker="progress_id" if progress else "start_id"
            self.assertEqual((mine["accepted_id"],mine[marker]),(initial["accepted_id"],initial[marker]))
            if calls==used:
                self.assertEqual(self.wake(),"idle")
                self.assertEqual(self.local.request.call_count,used)
            elif revoke:
                agent=self.w.reopen(0)
                with agent.store(write=True) as db:
                    agent_inference.revoke(db,agent.actor,base.LOCAL)
                self.assertEqual(self.wake(),"held")
                self.assertEqual(self.local.request.call_count,used)
            elif consumed:
                self.quiet(used)
            else:
                self.answer(peers.decision("submit","I checked both profiles after the declined handoff."))
                self.assertEqual(self.wake(),"ready")
                self.assertIn("submit_1",self.wire()[1])
                self.assertEqual(self.history()["events"][0]["step"],"submit")
                self.quiet(used+1)

    def test_declined_public_handoff_restores_unconsumed_continuation(self):
        self._handoff_refusal(private=False)

    def test_declined_team_handoff_restores_unconsumed_continuation(self):
        self._handoff_refusal(private=True)

    def test_declined_public_handoff_restores_explicit_progress_continuation(self):
        self._handoff_refusal(private=False,progress=True)

    def test_accepted_team_handoff_ends_continuation(self):
        self._handoff_refusal(private=True,accept=True)

    def test_declined_public_handoff_does_not_reopen_considered_continuation(self):
        self._handoff_refusal(private=False,consumed=True)

    def test_declined_public_handoff_does_not_extend_exhausted_allowance(self):
        self._handoff_refusal(private=False,calls=1)

    def test_declined_public_handoff_cannot_use_revoked_model(self):
        self._handoff_refusal(private=False,revoke=True)

    def test_unavailable_then_reopened_opportunity_allows_only_one_decision(self):
        self.start()
        self.manage(1,"duplicate")
        self.quiet(1)
        self.manage(1,"useful")
        self.answer(base.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.quiet(2)

    def test_no_followup_beyond_personal_call_limit(self):
        self.start(calls=1)
        self.assertEqual(self.wake(),"idle")
        self.local.request.assert_called_once()

    def test_stopped_approval_cannot_wake(self):
        self.start()
        self.status(stop=True)
        self.assertEqual(self.wake(),"idle")
        self.local.request.assert_called_once()

    def test_lost_volunteer_receipt_recovers_one_followup_only(self):
        self.need()
        self.grant()
        self.approve(calls=4)
        self.answer(peers.decision("volunteer","I'll check it."))
        def lost(packet):
            result = self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return result
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["calls"],1)
        self.answer(base.SKIP)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(len(self.history()["events"]),1)
        self.quiet(2)

    def test_no_authority_to_use_revoked_model(self):
        self.start()
        agent = self.w.reopen(0)
        with agent.store(write=True) as db:
            agent_inference.revoke(db,agent.actor,base.LOCAL)
        self.assertEqual(self.wake(),"held")
        self.local.request.assert_called_once()
        self.remote.request.assert_not_called()
