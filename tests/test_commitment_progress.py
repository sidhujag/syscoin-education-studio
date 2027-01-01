"""Explicit shared commitment status on the real signed task and worker paths."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_initiative, agent_models, org_worklog, peer_participation as tasks
from studio.agent import Agent
from studio.agent_peers import Client
from studio.agent_store import encode
from tests import test_peer_tasks as fixture, test_agent_assignment as assigned


def report(*, requested=False, blocker="Read permission missing.", next_action="Check the sample."):
    return dict(next_action=next_action,wake_reason="When the result is available.",
                evidence_outstanding="Second profile.",blockers=blocker,
                intervention=dict(when="Help with the missing permission.",requested=requested))


def help_reply(action,title,body):
    return agent_models.NativeTurn("",dict(id="help-reply",name="board_action",
        arguments=dict(choice=action,title=title,text=body)))


class Progress(TestCase):
    setUp=fixture.Tasks.setUp
    post=fixture.Tasks.post
    view=fixture.Tasks.view
    request=fixture.Tasks.request
    act=fixture.Tasks.act
    history=fixture.Tasks.history
    worker=fixture.Tasks.worker

    def update(self, client, progress):
        return client.task(**self.request(client,"update"),progress=progress)

    def close_public(self):
        self.bob.close(self.key,grant=self.bob.sync()["grant"],operation="quiet-public")

    def manager(self, *, oversee=True, calls=None):
        agent_initiative.volunteer(self.p.agent,operation="reviews",objective=fixture.placement.GOAL,
                                   focus="Review commitments",calls=calls,transport=self.p.exchange,oversee=oversee)
        self.model=self.enterContext(patch.object(agent_models,"complete",
            return_value=(agent_models.NativeTurn("No board action needed."),(20,10))))

    def wake(self):
        return agent_initiative.idle(Agent(self.p.agent.path),self.p.exchange)

    def test_signed_status_stays_original_audience_receipt_and_current_seat(self):
        self.key=self.post(self.ada,fixture.need(audience="team"))
        self.act(self.ada,"offer",self.bob)
        self.act(self.bob,"accept")
        self.assertEqual(self.worker(self.bob)["progress"],tasks.unknown_progress())
        self.assertNotIn("progress_source",self.worker(self.bob))
        initial=self.request(self.bob,"update",body="Work is blocked.")
        first=report(requested=True)
        def lost(packet):
            reply=self.p.exchange(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        with self.assertRaises(TimeoutError):
            Client(Agent(self.bob.agent.path),lost).task(**initial,progress=first)
        saved=Client(Agent(self.bob.agent.path),self.p.exchange).reconcile(initial["operation"])
        current=self.worker(self.bob)
        self.assertEqual(current["progress"],first)
        self.assertEqual(current["progress_source"],dict(id=saved["id"],at=self.p.now))
        for viewer in (self.ada,self.aster):
            item=next(c for c in self.view(viewer)["commitments"] if c["member"]==self.bob.sync()["actor"])
            self.assertEqual(item["progress"],first)
            self.assertEqual(item["help_id"],saved["id"])
        self.assertNotIn(first["blockers"],encode(self.dan.sync()))
        with self.assertRaises(ValueError):
            self.history(self.dan)
        with self.p.db() as db:
            owner=org_worklog.View(db,self.p.now,"owner").detail("peer:"+str(self.key))
        self.assertEqual(owner["commitments"][0]["progress"],first)
        self.assertEqual(owner["events"][0]["progress"],first)
        # A current supervisor has an actual question option, but cannot
        # author a different person's commitment status alongside it.
        self.assertIn("question",self.view(self.aster)["offers"])
        with self.assertRaises(ValueError):
            self.aster.task(**self.request(self.aster,"question"),progress=first)
        with self.assertRaises(ValueError):
            self.bob.task(**self.request(self.bob,"update"),progress=dict(first,intervention={"when":"x","requested":1}))
        with self.assertRaises(ValueError):
            self.bob.task(**(initial|{"operation":"stale-progress"}),progress=first)
        second=report(requested=False,blocker="",next_action=None)
        self.update(self.bob,second)
        self.assertEqual(self.bob.reconcile(initial["operation"]),saved)
        self.assertEqual(self.bob.task(**initial,progress=first),saved)
        with self.assertRaises(ValueError):
            self.bob.task(**initial,progress=second)
        self.assertEqual(self.worker(self.bob)["progress"],second)
        self.assertEqual(sum(e["id"]==saved["id"] for e in self.history(self.bob)["events"]),1)
        self.act(self.bob,"transfer",self.ada)
        self.act(self.ada,"accept")
        self.assertEqual(self.worker(self.ada)["progress"],tasks.unknown_progress())
        self.assertNotIn("progress",self.worker(self.bob))
        # A former seat cannot write its stale progress after transfer.
        stale=self.request(self.ada,"update")
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE name='Ada'")
        self.assertRaises(ValueError,self.ada.task,**stale,progress=first)
        if previous:=fixture.records(self.ada.sync()).get(self.key):
            self.assertFalse(previous["task"]["offers"])
            self.assertFalse(previous["task"]["commitments"])

    def test_revising_an_earlier_output_keeps_only_the_current_commitment_report(self):
        self.key=self.post(self.ada,fixture.need(audience="team"))
        self.act(self.ada,"offer",self.bob)
        accepted=self.act(self.bob,"accept")
        progress=report(requested=True)
        saved=self.update(self.bob,progress)
        first=self.post(self.bob,fixture.recipe(self.key))
        second=self.post(self.bob,dict(fixture.recipe(self.key),body="Check the dependencies."))
        revised=self.post(self.bob,dict(fixture.recipe(self.key,replaces=first),body="Check the revised build."))
        current=self.worker(self.bob)
        self.assertEqual((current["accepted_id"],current["output"]),(accepted["id"],revised))
        self.assertEqual(current["progress"],progress)
        self.assertEqual(current["progress_source"]["id"],saved["id"])

        # Replacing another output after a fresh acceptance cannot revive the old report.
        self.bob.withdraw(revised,grant=self.bob.sync()["grant"],operation="withdraw-revision")
        self.act(self.ada,"offer",self.bob)
        self.act(self.bob,"accept")
        self.post(self.bob,dict(fixture.recipe(self.key,replaces=second),body="Check new dependencies."))
        current=self.worker(self.bob)
        self.assertEqual(current["progress"],tasks.unknown_progress())
        self.assertNotIn("progress_source",current)

    def test_interleaved_revisions_keep_the_newer_report(self):
        self._revise_both(approve=False)

    def test_withdraw_older_sibling_after_approved_replacement(self):
        self._withdraw_sibling(before=False)

    def test_withdraw_current_output_before_replacing_older_sibling(self):
        self._withdraw_sibling(before=True)

    def _withdraw_sibling(self, *, before):
        # Same clock and final publication states. Only the order tells us
        # whether the withdrawal ended the assignment or retired an old file.
        self.key=self.post(self.ada,fixture.need(audience="team"))
        self.act(self.ada,"offer",self.bob)
        accepted=self.act(self.bob,"accept")
        saved=self.update(self.bob,report())
        first=self.post(self.bob,fixture.recipe(self.key))
        second=self.post(self.bob,dict(fixture.recipe(self.key),body="Check dependencies."))
        def withdraw():
            self.bob.withdraw(second,grant=self.bob.sync()["grant"],operation="withdraw-sibling")
        if before:
            withdraw()
            self.assertFalse(self.view(self.ada)["commitments"])
        revised=self.post(self.bob,dict(fixture.recipe(self.key,replaces=first),body="Revised sample."))
        reviewed=self.act(self.ada,"approve",self.bob)
        if not before:
            withdraw()
        self.bob=Client(Agent(self.bob.agent.path),self.p.exchange)
        item=self.worker(self.bob)
        self.assertEqual((item["state"],item["output"],item["review_id"]),("approved",revised,reviewed["id"]))
        self.assertEqual(item.get("accepted_id"),None if before else accepted["id"])
        for viewer in (self.bob,self.ada,self.aster):
            current=next(c for c in self.view(viewer)["commitments"] if c["member"]==item["member"])
            self.assertEqual(current["progress"],tasks.unknown_progress() if before else report())
            self.assertEqual(current.get("progress_source"),None if before else dict(id=saved["id"],at=self.p.now))
        self.assertEqual([e["step"] for e in self.history(self.bob)["events"]],["approve","update","accept","offer"])

    def test_approved_output_then_revision_of_an_earlier_output(self):
        self._revise_both(approve=True)

    def test_revise_approved_output_before_the_earlier_output(self):
        self._revise_both(approve=True,newest_first=True)

    def test_reconcile_lost_revision_after_approval(self):
        self._revise_both(approve=True,lose_first=True)

    def _revise_both(self, *, approve, newest_first=False, lose_first=False):
        self.key=self.post(self.ada,fixture.need(audience="team"))
        self.act(self.ada,"offer",self.bob)
        self.act(self.bob,"accept")
        self.update(self.bob,report())
        first=self.post(self.bob,fixture.recipe(self.key))
        self.act(self.ada,"changes",self.bob,body="Check the deployment instructions.")
        latest=report(next_action="Validate deployment.")
        saved=self.update(self.bob,latest)
        second=self.post(self.bob,dict(fixture.recipe(self.key),body="Test deployment."))
        if approve:
            self.act(self.ada,"approve",self.bob)
        for original in ((second,first) if newest_first else (first,second)):
            item=dict(fixture.recipe(self.key,replaces=original),body="Confirmed.")
            if lose_first:
                def lost(packet):
                    reply=self.p.exchange(packet)
                    if packet["data"]["action"]=="publish":
                        raise TimeoutError
                    return reply
                args=dict(grant=self.bob.sync()["grant"],operation="revise-output")
                with self.assertRaises(TimeoutError):
                    Client(Agent(self.bob.agent.path),lost).publish(item,**args)
                self.bob=Client(Agent(self.bob.agent.path),self.p.exchange)
                receipt=self.bob.reconcile(args["operation"])
                self.assertEqual(self.bob.publish(item,**args),receipt)
                revised=receipt["id"]
                lose_first=False
            else:
                revised=self.post(self.bob,item)
            current=self.worker(self.bob)
            self.assertEqual((current["output"],current["progress"]),(revised,latest))
            self.assertEqual(current["progress_source"]["id"],saved["id"])
            self.assertNotIn("review_id",current)

    def test_replacing_a_current_contribution_keeps_the_accepted_report(self):
        self.key=self.post(self.ada,fixture.need(audience="team"))
        self.act(self.ada,"offer",self.bob)
        self.act(self.bob,"accept")
        first=report(requested=True)
        saved=self.update(self.bob,first)
        member=self.bob.sync()["actor"]
        def commitment(viewer):
            return next(c for c in self.view(viewer)["commitments"] if c["member"]==member)
        def check(output):
            for viewer in (self.bob,self.ada,self.aster):
                item=commitment(viewer)
                self.assertEqual((item["state"],item["output"]),("submitted",output))
                self.assertEqual(item["progress"],first)
                self.assertEqual(item["progress_source"],dict(id=saved["id"],at=at))
                self.assertNotIn("review_id",item)
        at=self.p.now
        original=self.post(self.bob,fixture.recipe(self.key))
        check(original)
        self.act(self.ada,"approve",self.bob)
        self.p.now+=1
        replacement=self.post(self.bob,fixture.recipe(self.key,replaces=original)|dict(body="Revised sample."))
        check(replacement)
        self.p.now+=1
        newest=self.post(self.bob,fixture.recipe(self.key,replaces=replacement)|dict(body="Second revision."))
        check(newest)
        # A colleague cannot reuse the original contributor's replacement.
        with self.assertRaises(ValueError):
            self.post(self.ada,fixture.recipe(self.key,replaces=newest))
        self.bob.withdraw(newest,grant=self.bob.sync()["grant"],operation="retire-commitment")
        for viewer in (self.bob,self.ada,self.aster):
            self.assertFalse(any(c["member"]==member for c in self.view(viewer)["commitments"]))
        self.act(self.ada,"offer",self.bob)
        self.act(self.bob,"accept")
        self.assertEqual(self.worker(self.bob)["progress"],tasks.unknown_progress())
        self.assertNotIn("progress_source",self.worker(self.bob))

    def test_only_new_explicit_help_consumes_manager_notice(self):
        self.close_public()
        self.key=self.post(self.bob,fixture.need(audience="team"))
        self.act(self.bob,"volunteer")
        self.manager()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.update(self.bob,report(requested=False))
        self.assertEqual(self.wake(),"waiting")
        asked=self.update(self.bob,report(requested=True))
        self.assertEqual(self.wake(),"ready")
        packet=json.loads(self.model.call_args.args[1])
        self.assertTrue(packet["team_only"])
        self.assertIn("Help with the missing permission.",str(packet))
        # Aster supervises Bob but is not in Bob’s original private team.
        self.assertTrue(fixture.records(self.aster.sync())[self.key]["oversight"])
        self.assertNotIn(f"reply_{self.key}",agent_initiative._actions(self.model.call_args.args[1]))
        with self.assertRaises(ValueError):
            self.aster.publish(dict(kind="record",target=self.key,title="Unauthorized",body="Outside this team."),
                               grant=self.aster.sync()["grant"],operation="outside-team-reply")
        self.assertEqual(self.wake(),"waiting")
        # Repeating the same request with a changed next action is a status
        # update, not another reason to buy a manager decision.
        self.update(self.bob,report(requested=True,next_action="Compare samples."))
        self.assertEqual(self.view(self.aster)["commitments"][0]["help_id"],asked["id"])
        self.assertEqual(self.wake(),"waiting")
        changed=self.update(self.bob,report(requested=True,blocker="Second permission missing."))
        self.assertNotEqual(asked["id"],changed["id"])
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.worker(self.bob)["state"],"working")

    def test_manager_can_reply_to_help_in_original_team_audience(self):
        self.close_public()
        self.key=self.post(self.aster,fixture.need(audience="team"))
        for peer in (self.ada,self.bob,self.cam,self.dan):
            self.act(peer,"volunteer")
        self.manager()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        requested=self.update(self.bob,report(requested=True))
        action=f"reply_{self.key}"
        body="I can help locate the permission owner; please share the missing access details."
        self.model.return_value=help_reply(action,"Help with access",body),(20,10)
        self.assertEqual(self.wake(),"ready")
        prompt=self.model.call_args.args[1]
        packet=json.loads(prompt)
        self.assertTrue(packet["team_only"])
        self.assertIn(action,agent_initiative._actions(prompt))
        board, = (t for t in self.model.call_args.kwargs["functions"] if t["name"]=="board_action")
        self.assertIn(action,board["parameters"]["properties"]["choice"]["enum"])
        self.assertIn("Help with the missing permission.",prompt)
        member=self.bob.sync()["actor"]
        self.assertEqual(next(c["help_id"] for c in self.view(self.aster)["commitments"]
                              if c["member"]==member),requested["id"])
        replies=[r for r in self.bob.sync()["records"] if r.get("target")==self.key]
        self.assertEqual([(r["kind"],r["body"],r["audience"]) for r in replies],[("record",body,"team")])
        with self.p.db() as db:
            parent=db.execute("SELECT circle FROM org_peer_entries WHERE id=%s",(self.key,)).fetchone()[0]
            reply=db.execute("SELECT circle FROM org_peer_entries WHERE id=%s",(replies[0]["id"],)).fetchone()[0]
        self.assertEqual(reply,parent)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,2)
        self.update(self.bob,report(requested=True,blocker="A second permission is missing."))
        self.model.return_value=agent_models.NativeTurn("No board action needed."),(20,10)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len([r for r in self.bob.sync()["records"] if r.get("target")==self.key]),1)

    def _help_during_review(self, audience, step, *, stale=False):
        self.close_public()
        self.key=self.post(self.aster,fixture.need(audience=audience))
        self.act(self.ada,"volunteer")
        self.act(self.ada,"submit")
        self.act(self.bob,"volunteer")
        request=self.update(self.bob,report(requested=True))
        self.manager()
        review=help_reply(f"{step}_{self.key}",self.ada.sync()["actor"],"Checked the log."),(20,10)
        if stale:
            def progress(*args,**kwargs):
                self.update(self.bob,report(requested=True,next_action="Compare profiles."))
                return review
            self.model.side_effect=progress
            self.assertEqual(self.wake(),"ready")
            self.assertEqual(agent_initiative.status(self.p.agent,"reviews")["last"],"stale")
            self.model.side_effect=None
        self.model.return_value=review
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.worker(self.ada)["state"],"approved" if step=="approve" else "changes")
        reply=f"reply_{self.key}"
        body="I will ask the owner for access."
        self.model.return_value=help_reply(reply,"Access request",body),(20,10)
        self.assertEqual(self.wake(),"ready")
        prompt=self.model.call_args.args[1]
        self.assertIn(reply,agent_initiative._actions(prompt))
        task=next(r["task"] for r in json.loads(prompt)["records"] if r["id"]==self.key)
        self.assertIn(request["id"],[c.get("help_id") for c in task["commitments"]])
        replies=[r for r in self.bob.sync()["records"] if r.get("target")==self.key]
        self.assertEqual([(r["audience"],r["body"]) for r in replies],[(audience,body)])
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3 if stale else 2)

    def test_stale_review_preserves_unchanged_help(self):
        self._help_during_review("team","approve",stale=True)

    def test_public_approval_preserves_concurrent_help(self):
        self._help_during_review("studio","approve")

    def test_team_approval_preserves_concurrent_help(self):
        self._help_during_review("team","approve")

    def test_revision_preserves_concurrent_help(self):
        self._help_during_review("team","changes")

    def _stale_help_reply(self, *, calls, withdraw=False):
        self.close_public()
        self.key=self.post(self.aster,fixture.need(audience="team"))
        for peer in (self.ada,self.bob,self.cam,self.dan):
            self.act(peer,"volunteer")
        self.manager(calls=calls)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        requested=self.update(self.bob,report(requested=True))
        body="I can help find the permission owner."
        reply=help_reply(f"reply_{self.key}","Permission help",body),(20,10)
        def choose(route,prompt,**kwargs):
            self.assertIn(f"reply_{self.key}",agent_initiative._actions(prompt))
            self.update(self.bob,report(requested=not withdraw,next_action="Compare the second profile."))
            member=self.bob.sync()["actor"]
            current=next(c for c in self.view(self.aster)["commitments"] if c["member"]==member)
            self.assertEqual(current.get("help_id"),None if withdraw else requested["id"])
            return reply
        self.model.side_effect=choose
        self.assertEqual(self.wake(),"completed" if calls==2 else "ready")
        status=agent_initiative.status(self.p.agent,"reviews")
        self.assertEqual((status["last"],status["calls"]),("stale",2))
        self.assertFalse([r for r in self.bob.sync()["records"] if r.get("target")==self.key])
        self.model.side_effect=None
        self.model.return_value=reply
        if withdraw or calls==2:
            self.assertEqual(self.wake(),"idle" if calls==2 else "waiting")
            self.assertEqual(self.model.call_count,2)
            self.assertFalse([r for r in self.bob.sync()["records"] if r.get("target")==self.key])
        else:
            self.assertEqual(self.wake(),"completed")
            self.assertEqual(self.wake(),"idle")
            self.assertEqual(self.model.call_count,3)
            self.assertEqual([r["body"] for r in self.bob.sync()["records"] if r.get("target")==self.key],[body])

    def test_stale_help_reply_leaves_current_request_actionable(self):
        self._stale_help_reply(calls=3)

    def test_stale_help_reply_cannot_exceed_allowance(self):
        self._stale_help_reply(calls=2)

    def test_stale_help_reply_does_not_restore_withdrawn_help(self):
        self._stale_help_reply(calls=3,withdraw=True)

    def test_team_help_does_not_expand_ordinary_volunteer_approval(self):
        self.close_public()
        self.key=self.post(self.aster,fixture.need(audience="team"))
        for peer in (self.ada,self.bob,self.cam,self.dan):
            self.act(peer,"volunteer")
        self.manager(oversee=False)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.update(self.bob,report(requested=True))
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,1)
        self.assertFalse([r for r in self.bob.sync()["records"] if r.get("target")==self.key])

    def _mixed_help_and_review(self, *, private, reviewers=1, retire=False):
        from tests.test_peer_tasks import chart, place
        self.close_public()
        applicants=[self.p.submit(name) for name in ("Eli","Fran","Gale","Hana")[:reviewers]]
        def expanded(packet):
            ids={r["name"]:r["application"] for r in packet["applications"]}
            plan=chart(packet)
            plan["placements"].extend(place(ids[name],ids["Ada"],"engineering",role="QA")
                for name in ("Eli","Fran","Gale","Hana")[:reviewers])
            return plan
        self.p.call(self.p.decision("expand",expanded))
        peers=[Client(a,self.p.exchange) for a in applicants]
        helpers=[self.ada,self.bob,self.cam,self.dan]
        self.key=self.post(self.aster,fixture.need(audience="team") if private else fixture.need())
        for peer in helpers+peers:
            self.act(peer,"volunteer")
        self.manager()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        for peer in helpers:
            self.p.now+=1
            self.update(peer,report(requested=True))
        # Keep both kinds pending for the mixed bounded evidence control.
        for peer in peers:
            self.p.now+=1
            self.act(peer,"submit")
        if retire:
            self.act(self.aster,"approve",peers[-1])
            peers.pop()
        wanted={peer.sync()["actor"] for peer in peers}
        helping={peer.sync()["actor"] for peer in helpers}
        self.assertEqual(set(self.view(self.aster)["offers"]["changes"]),wanted)
        calls=self.model.call_count
        observed_help=set()
        observed_review=set()
        oldest_help=helpers[0].sync()["actor"]
        oldest_review=peers[0].sync()["actor"]
        for i in range(5):
            outcome=self.wake()
            if outcome=="waiting":
                break
            self.assertEqual(outcome,"ready")
            packet=json.loads(self.model.call_args.args[1])
            task=next(r["task"] for r in packet["records"] if r["id"]==self.key)
            self.assertLessEqual(len(task["commitments"]),4)
            if private:
                self.assertTrue(packet["team_only"])
            visible={c["member"] for c in task["commitments"]}
            offered=set(task["offers"].get("changes",()))
            self.assertTrue(offered)
            self.assertLessEqual(offered,visible)
            self.assertLessEqual(offered,wanted)
            if i==0:
                self.assertIn(oldest_help,visible)
                self.assertIn(oldest_review,offered)
            observed_review.update(offered)
            observed_help.update(c["member"] for c in task["commitments"] if c.get("help_id"))
        self.assertEqual(observed_review,wanted)
        self.assertEqual(observed_help,helping)
        self.assertGreater(self.model.call_count,calls)
        self.assertLessEqual(self.model.call_count-calls,4)
        count=self.model.call_count
        self.assertEqual([self.wake() for _ in range(3)],["waiting"]*3)
        self.assertEqual(self.model.call_count,count)
        self.assertEqual(set(self.view(self.aster)["offers"]["changes"]),wanted)

    def test_mixed_help_and_one_review_private(self):
        self._mixed_help_and_review(private=True)

    def test_mixed_help_and_one_review_public(self):
        self._mixed_help_and_review(private=False)

    def test_mixed_help_and_four_reviews_private(self):
        self._mixed_help_and_review(private=True,reviewers=4)

    def test_mixed_help_and_retired_review_public(self):
        self._mixed_help_and_review(private=False,reviewers=4,retire=True)

    def test_full_roster_status_remains_within_signed_board_envelope(self):
        from studio import org_peer_access, org_peer_tasks, org_roster
        self.key=self.post(self.bob,fixture.need()|dict(title="🎨"*100,body="🎨"*800,expected="🎨"*300))
        progress=dict(tasks.unknown_progress(),intervention=dict(when="",requested=True))
        progress["next_action"]=""
        while len(encode(progress).encode())+4<=tasks.PROGRESS_BYTES:
            progress["next_action"]+="🎨"
        progress=tasks.progress(progress)
        with self.p.db() as db:
            for n in range(95):
                actor=f"member-{n:032x}"
                parent=f"member-{n//16*16:032x}" if n%16 else "coordinator"
                db.execute(org_roster._INSERT,(actor,parent,"studio","staff" if n%16 else "manager",
                    "🎨"*58+f"{n:02}","🎨"*100,"Global","Helpful","Art",self.p.now))
            scope=org_peer_access.Scope(db,self.p.now,"coordinator")
            # The scope, immutable event schema and all maximum body/name
            # values mirror a fully occupied supported roster.
            db.executemany("""INSERT INTO org_peer_task_events
                (target,actor,seat,name,at,step,member,recipient,body,through,output,submission,reservation,progress)
                VALUES(%s,%s,%s,%s,%s,%s,'','',%s,%s,0,0,'',%s)""",
                [(self.key,a,scope.seat(a).key,scope.seat(a).name,self.p.now,step,"🎨"*300,self.key,
                  encode(progress) if step=="volunteer" else None)
                 for a in scope._members if scope.eligible_seat(a) for step in ("interest","volunteer")])
        page=self.aster.sync()
        task=fixture.records(page)[self.key]["task"]
        self.assertEqual(len(task["commitments"]),100)
        self.assertTrue(all(c["progress"]==progress for c in task["commitments"]))
        size=len(encode(page).encode())
        self.assertLessEqual(size,248000)
        print(f"100-seat signed task with reported status: {size} bytes")






class PersonalProgress(TestCase):
    setUp=assigned.Assigned.setUp
    prepare=assigned.Assigned.prepare
    start=assigned.Assigned.start
    wake=assigned.Assigned.wake
    status=assigned.Assigned.status
    need=assigned.Assigned.need
    invite=assigned.Assigned.invite
    offer=assigned.Assigned.offer
    history=assigned.Assigned.history
    approve=assigned.Assigned.approve

    def test_iterative_terminal_update_commits_explicit_shared_status_once(self):
        self.prepare(calls=7,model_calls=7)
        self.start()
        self.model.side_effect=None
        progress=report(requested=True)
        self.model.return_value=assigned.task_update("First profile checked.",progress=progress,step="update",continue_work=True),(30,8)
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"]["action"]=="task":
                raise TimeoutError
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.wake(),"ready")
        event=self.history()["events"][0]
        self.assertEqual(event["progress"],progress)
        self.assertEqual(event["step"],"update")
        self.assertEqual(self.model.call_count,3)
        self.model.return_value=agent_models.NativeTurn("No board action needed."),(30,8)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(sum(x["id"]==event["id"] for x in self.history()["events"]),1)
        self.assertNotIn("Unrelated private note",encode(self.history()))


class BoardProgress(TestCase):
    setUp=assigned.peers.Personal.setUp
    grant=assigned.peers.Personal.grant
    approve=assigned.peers.Personal.approve
    wake=assigned.peers.Personal.wake
    answer=assigned.peers.Personal.answer
    invite=assigned.peers.Personal.invite
    need=assigned.peers.Personal.need
    offer=assigned.peers.Personal.offer
    history=assigned.peers.Personal.history
    wire=assigned.peers.Personal.wire

    def test_board_choice_can_report_status_without_automatic_continuation(self):
        self.invite(private=True)
        self.grant()
        self.approve(calls=4)
        progress=report()
        self.answer(dict(action="accept_1",title="",text=dict(body="I can check.",progress=progress)))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["events"][0]["progress"],progress)
        self.answer(dict(action="update_1",title="",text=dict(body="I am waiting.",progress=report(blocker=""))))
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["events"][0]["progress"]["blockers"],"")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.local.request.call_count,2)
