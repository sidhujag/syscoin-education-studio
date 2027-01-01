"""Actual signed assignment and self-scheduled local reminder can author private tools."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_models, agent_local
from studio.agent import Agent
from tests import test_agent_assignment as assignment_fixture, test_agent_reminders as reminder_fixture
from tests.test_agent_assignment import native_actions, work_tool, task_update
from tests.test_agent_iterative import A, tool_options
from tests.test_agent_tools import module

PROGRAM = dict(name="source_prefix", purpose="Check whether the actual local source starts with an opening brace.",
    source=module("(i32.store8 (i32.const 32768) (i32.add (i32.const 48) (i32.add (i32.eq (i32.load8_u (i32.const 0)) (i32.const 123)) (i32.mul (i32.const 2) (i32.eq (i32.load8_u (i32.const 0)) (i32.const 73)))))) (i32.const 1)"),
    output_type="integer", tests=[dict(input="{x}",output=1),dict(input="other",output=0),dict(input="Inspect it",output=2)])

def assert_private_receipts(test, agent):
    with agent.store() as db:
        rows=list(db.execute("SELECT phase FROM agent_tool_runs ORDER BY rowid"))
        test.assertEqual([r[0] for r in rows],["author","run"])
    cards=agent.inspect()["tools"]
    test.assertEqual(len(cards),1)
    test.assertEqual(cards[0]["name"],PROGRAM["name"])
    test.assertFalse(cards[0]["shared"])

class _AssignmentFixture:
    setUp=assignment_fixture.Assigned.setUp
    grant=assignment_fixture.Assigned.grant
    approve=assignment_fixture.Assigned.approve
    wake=assignment_fixture.Assigned.wake
    status=assignment_fixture.Assigned.status
    need=assignment_fixture.Assigned.need
    offer=assignment_fixture.Assigned.offer
    invite=assignment_fixture.Assigned.invite
    history=assignment_fixture.Assigned.history
    manage=assignment_fixture.Assigned.manage
    prepare=assignment_fixture.Assigned.prepare
    start=assignment_fixture.Assigned.start


class _ReminderFixture:
    setUp=reminder_fixture.Reminders.setUp
    grant=reminder_fixture.Reminders.grant
    response=reminder_fixture.Reminders.response
    pending=reminder_fixture.Reminders.pending
    call=staticmethod(reminder_fixture.Reminders.call)


class AssignmentAuthor(_AssignmentFixture,TestCase):
    def test_source_bound_authoring_in_actual_accepted_team_assignment(self):
        self.prepare()
        goal=self.start()
        self.assertEqual(self.w.reopen(0).run()["state"],"idle")
        seen=[]
        menus=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=native_actions(kw)
            seen.append(packet)
            menus.append(actions)
            if len(seen)==1:
                if "author" not in actions:
                    return agent_models.NativeTurn("No local authoring option."),(93,17)
                self.assertFalse(packet["methods"])
                self.assertFalse(packet["input_supplied_locally"])
                self.assertTrue(packet["brief"].startswith("{"))
                return work_tool("author",PROGRAM),(93,17)
            if len(seen)==2:
                result,=packet["observations"]
                self.assertTrue(result["authored"] and result["ok"])
                self.assertEqual((result["passed"],result["total"]),(3,3))
                use,=[k for k,v in packet["methods"].items() if v["name"]==PROGRAM["name"]]
                return work_tool(use),(93,17)
            self.assertEqual(packet["observations"][-1]["value"],1)
            return task_update("Verified the local source prefix."),(93,17)
        self.model.side_effect=choose
        self.assertEqual(self.wake(),"ready")
        self.assertIn("author",menus[0],"OWNED_ITERATIVE_AUTHOR_MISSING")
        for _ in range(4):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(seen),3)
        self.assertEqual((self.model.call_count,self.status()["calls"]),(5,5))
        self.assertEqual([e["step"] for e in self.history()["events"]].count("submit"),1)
        self.assertIn("Verified the local source prefix.",str(self.history()))
        self.assertNotIn(PROGRAM["source"],str(self.history()))
        assert_private_receipts(self,self.agent)

class ReminderAuthor(_ReminderFixture,TestCase):
    def test_source_bound_authoring_in_actual_self_scheduled_reminder(self):
        self.a.continuation(dict(route=A,effort="low",steps=5,budget_micros=0))
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            self.a.goal("Plan later work")
            self.provider.return_value=agent_models.NativeTurn("Scheduled.",self.call(now+60,"Inspect the pending local source.")),(30,8)
            self.assertEqual(self.a.run()["state"],"completed")
            reminder,=self.pending()
            self.assertEqual(Agent(self.path).run()["state"],"idle")
            seen=[]
            menus=[]
            def choose(route,prompt,**kw):
                packet=json.loads(prompt)
                seen.append(packet)
                menus.append(tool_options(kw,"choice"))
                if len(seen)==1:
                    if "author" not in menus[0]:
                        return self.response("answer","No local authoring option.")
                    self.assertFalse(packet["methods"])
                    self.assertTrue(packet["input_supplied_locally"])
                    self.assertIn("Your local reminder scheduled",packet["brief"])
                    self.assertIn("Inspect the pending local source.",prompt)
                    return self.response("author",PROGRAM)
                if len(seen)==2:
                    result,=packet["observations"]
                    self.assertTrue(result["authored"] and result["ok"])
                    self.assertEqual((result["passed"],result["total"]),(3,3))
                    use,=[k for k,v in packet["methods"].items() if v["name"]==PROGRAM["name"]]
                    return self.response(use)
                self.assertEqual(packet["observations"][-1]["value"],2)
                return self.response("answer","Revisited the local source.")
            self.provider.side_effect=choose
            clock.return_value=now+60
            result=Agent(self.path).run()
            self.assertIn("author",menus[0],"OWNED_ITERATIVE_AUTHOR_MISSING")
            self.assertEqual((result["goal"],result["state"],result["text"]),(reminder["id"],"completed","Revisited the local source."))
            self.assertEqual(len(seen),3)
            self.assertEqual(self.provider.call_count,4)
            self.assertFalse(self.pending())
            self.assertEqual(Agent(self.path).run()["state"],"idle")
        assert_private_receipts(self,self.a)

PREVIOUS = dict(name=PROGRAM["name"],purpose=PROGRAM["purpose"],
    source=module("(i32.store8 (i32.const 32768) (i32.add (i32.const 48) (i32.eq (i32.load8_u (i32.const 0)) (i32.const 123)))) (i32.const 1)"),
    contract=dict(input="string",output="integer"),
    tests=[dict(input="{x}",output=1),dict(input="other",output=0)])

def seed(test,agent):
    card=agent.author(PREVIOUS,objective="Inspect local source")
    test.assertTrue(card["ok"])
    return card["id"]

def revise_choice(test,packet,actions):
    method,=[k for k,v in packet["methods"].items() if v["name"]==PROGRAM["name"] and v["source"]=="input"]
    revision=method.replace("use:","revise:")
    return revision if revision in actions else None

def assert_revision(test,agent,ident):
    cards=agent.inspect()["tools"]
    test.assertEqual([(c["id"],c["version"],c["shared"]) for c in cards],[(ident,2,False),(ident,1,False)])
    test.assertEqual(cards[0]["state"],"private")
    test.assertTrue(cards[0]["personal"])
    test.assertEqual(cards[0]["parent"],1)

class AssignmentRevision(_AssignmentFixture,TestCase):
    def test_actual_accepted_assignment_can_revise_own_exact_private_tool(self):
        self.prepare()
        ident=seed(self,self.agent)
        self.start()
        seen=[]
        revisions=[]
        def choose(route,prompt,**kw):
            packet=json.loads(prompt)
            seen.append(packet)
            if len(seen)==1:
                revision=revise_choice(self,packet,native_actions(kw))
                revisions.append(revision)
                if revision is None:
                    return agent_models.NativeTurn("No private revision option."),(93,17)
                return work_tool(revision,PROGRAM),(93,17)
            if len(seen)==2:
                result,=packet["observations"]
                self.assertTrue(result["authored"] and result["ok"])
                self.assertEqual(result["version"],2)
                use,=[k for k,v in packet["methods"].items() if v["name"]==PROGRAM["name"]]
                return work_tool(use),(93,17)
            self.assertEqual(packet["observations"][-1]["value"],1)
            return task_update("Verified the revised private method."),(93,17)
        self.model.side_effect=choose
        self.assertEqual(self.wake(),"ready")
        self.assertIsNotNone(revisions[0],"OWNED_ITERATIVE_REVISION_MISSING")
        for _ in range(4):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(len(seen),3)
        self.assertEqual([e["step"] for e in self.history()["events"]].count("submit"),1)
        assert_revision(self,self.agent,ident)

class ReminderRevision(_ReminderFixture,TestCase):
    def test_actual_reminder_can_revise_own_exact_private_tool(self):
        self.a.continuation(dict(route=A,effort="low",steps=5,budget_micros=0))
        ident=seed(self,self.a)
        now=1800000000
        with patch.object(agent_local,"now",return_value=now) as clock:
            self.a.goal("Plan later work")
            self.provider.return_value=agent_models.NativeTurn("Scheduled.",self.call(now+60,"Inspect the pending local source.")),(30,8)
            self.assertEqual(self.a.run()["state"],"completed")
            reminder,=self.pending()
            seen=[]
            revisions=[]
            def choose(route,prompt,**kw):
                packet=json.loads(prompt)
                seen.append(packet)
                if len(seen)==1:
                    revision=revise_choice(self,packet,tool_options(kw,"choice"))
                    revisions.append(revision)
                    if revision is None:
                        return self.response("answer","No private revision option.")
                    return self.response(revision,PROGRAM)
                if len(seen)==2:
                    result,=packet["observations"]
                    self.assertTrue(result["authored"] and result["ok"])
                    self.assertEqual(result["version"],2)
                    use,=[k for k,v in packet["methods"].items() if v["name"]==PROGRAM["name"]]
                    return self.response(use)
                self.assertEqual(packet["observations"][-1]["value"],2)
                return self.response("answer","Revisited with the revised method.")
            self.provider.side_effect=choose
            clock.return_value=now+60
            result=Agent(self.path).run()
            self.assertIsNotNone(revisions[0],"OWNED_ITERATIVE_REVISION_MISSING")
            self.assertEqual((result["goal"],result["state"],result["text"]),(reminder["id"],"completed","Revisited with the revised method."))
            self.assertEqual(len(seen),3)
            self.assertEqual(self.provider.call_count,4)
            self.assertFalse(self.pending())
        assert_revision(self,self.a,ident)
