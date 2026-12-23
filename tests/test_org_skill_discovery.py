"""Ordinary hosted turns with a scripted Responses transport and local skill registry."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import org_projects, org_skills as skills, org_store as store
from tests import test_cloud_context as hosted, test_org_skills as examples


TOPIC = "Compare source word counts"


class Discovery(TestCase):
    def setUp(self):
        self.p = hosted.Packet()
        self.addCleanup(self.p.doCleanups)
        self.p.setUp()
        self.f = self.p.f
        with store.database(self.f.path,write=True) as db:
            examples.approved(db)

    def run_skill(self, *, ident=1):
        original = hosted.wire.response
        action = examples.action(action="run",id=ident,revision=1,refs=examples.PUBLIC)
        def respond(result=None, **kwargs):
            if result is None:
                return original(**kwargs)
            return original(dict(result,skill=action),**kwargs)
        self.enterContext(patch.object(hosted.wire,"response",respond))

    def runs(self):
        return self.f.one("SELECT count(*) FROM org_skill_trials WHERE phase='run' AND ok=1")[0]

    def offered(self):
        self.run_skill()
        first = self.p.turn(question=None)
        packet = hosted.content(first)
        self.assertFalse(packet["messages"])
        self.assertEqual([s["name"] for s in packet["skills"]],["source_gap"])
        self.assertIn("studio_skills",[tool.get("name") for tool in first["tools"]])
        self.assertEqual(self.runs(),1)
        self.assertEqual(len(self.p.packets),1)
        return packet

    def test_quiet_focus(self):
        self.f.update("UPDATE org_minds SET focus=? WHERE id='coordinator'",TOPIC)
        self.offered()

    def test_due_agenda(self):
        self.f.update("INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes) VALUES('coordinator',?,?,0)",
                      TOPIC,self.f.now)
        self.offered()

    def test_active_project(self):
        with store.database(self.f.path,write=True) as db:
            org_projects.apply(db,store.member(db,"coordinator"),self.f.now,
                   dict(action="create",id=0,title="Analysis",body=TOPIC,status="active",lead_id="coordinator"))
        self.offered()

    def test_current_task_title_after_recall(self):
        from studio import org_capacity
        self.p.managed(preferences=False)
        self.f.now += 10
        self.p.packets.clear()
        self.f.swarm.org_parallelism = 2
        with store.database(self.f.path,write=True) as db:
            org_capacity.start(db,2,self.f.now,deployment="",ceiling=2)
            db.execute("UPDATE org_sessions SET title=?",(TOPIC,))
        self.assertEqual(self.offered()["my_tasks"][0]["title"],TOPIC)

    def test_scheduled_study_after_assignment(self):
        from studio import org_experiments
        from tests.test_org_experiments import DESIGN, packet
        with store.database(self.f.path,write=True) as db:
            org_experiments.install(db)
            ctx,_,_ = packet(db,self.f.now,"coordinator")
            receipt = org_experiments.apply(db,store.member(db,"coordinator"),self.f.now,ctx,
                                        {"study":dict(DESIGN,method=TOPIC)})
            self.assertIn("recorded",receipt)
        self.assertEqual(self.offered()["experiments"]["task"]["method"],TOPIC)

    def test_explicit_question_excludes_unrelated_background_work(self):
        self.f.update("UPDATE org_minds SET focus=? WHERE id='coordinator'",TOPIC)
        first = self.p.turn(question="Is the painting dry?")
        self.assertNotIn("skills",hosted.content(first))
        self.assertNotIn("studio_skills",[t.get("name") for t in first["tools"]])

    def test_withdrawn_focus_and_reminder_never_trigger_an_offer(self):
        from studio import org_coordination
        with store.database(self.f.path,write=True) as db:
            project = org_coordination.create(db,self.f.now,dict(
                track="engineering",title="Release",body="Check."))["project_id"]
            org_coordination.owner_review(db,self.f.now,dict(project_id=project,decision="archive",
                                    revision=org_coordination.brief(db,project)["revision"]))
            db.execute("UPDATE org_minds SET focus=? WHERE id='coordinator'",(TOPIC,))
            key = db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                                VALUES('coordinator',?,?,0)""",(TOPIC,self.f.now)).lastrowid
            db.executemany("INSERT INTO org_brief_links VALUES(?,?,?)",
                           [("focus:coordinator",1,project),("agenda",key,project)])
        first = self.p.turn(question=None)
        packet = hosted.content(first)
        self.assertNotIn(TOPIC,str(packet))
        self.assertNotIn("skills",packet)
        self.assertNotIn("studio_skills",[t.get("name") for t in first["tools"]])

    def test_group_native_function_returns_value_before_final_reply(self):
        from tests import test_cloud_skill_tools as wire
        def send(*args,**kwargs):
            self.p.send(*args,**kwargs)
            if len(self.p.packets)==1:
                response = hosted.wire.response(output=[*wire.loaded(),wire.function(nested=False)])
                self.p.http.getresponse.return_value = hosted.wire.reply(response)
        self.p.http.request.side_effect = send
        self.p.turn(question=TOPIC,group=True)
        self.assertEqual(len(self.p.packets),2)
        measurement = json.loads(self.p.packets[-1]["input"][-1]["output"])
        self.assertTrue(measurement["ok"])
        self.assertEqual(measurement["refs"],examples.PUBLIC)
        self.assertEqual(measurement["unit"],"words")
        self.assertGreater(measurement["value"],0)
        self.assertEqual(self.runs(),1)

    def test_group_only(self):
        self.run_skill()
        first = self.p.turn(question=TOPIC,group=True)
        packet = hosted.content(first)
        self.assertFalse(packet["messages"])
        self.assertTrue(packet["group_request"])
        self.assertEqual([s["name"] for s in packet["skills"]],["source_gap"])
        self.assertEqual(self.runs(),1)
        body = self.f.one("SELECT body FROM org_events WHERE kind='group' AND member_id='coordinator'")[0]
        self.assertIn("calculation ran",body)
        self.assertNotIn(examples.PUBLIC[0],body)
        self.assertNotIn("artifact_sha256",body)

    def test_lookup_runs_on_final_reply_without_replaying_request_or_enabling_tools(self):
        self.p.lookup = "@guides:word counts"
        self.run_skill()
        first = self.p.turn(question="Any areas to explore?")
        self.assertNotIn("skills",hosted.content(first))
        self.assertEqual(len(self.p.packets),2)
        follow = self.p.packets[-1]
        self.assertEqual(hosted.content(follow),hosted.content(first))
        self.assertEqual(follow["tool_choice"],"none")
        output = json.loads(follow["input"][-1]["output"])
        self.assertEqual(output["approved_skills"][0]["steps"],examples.PROPOSE["steps"])
        self.assertIn("skill.action",output["use_skill"])
        self.assertEqual(self.runs(),1)
        self.assertEqual(self.f.one("SELECT sum(charged) FROM org_turns")[0],2)

    def test_lookup_shows_only_redacted_authorized_cross_team_operation(self):
        from tests.test_org_shared_skills import SHARE, CHECK, APPROVE, release
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",examples.apply(db,"operations",**SHARE))
            self.assertIn("passed",examples.apply(db,"engineering-team",**dict(CHECK,id=2)))
            self.assertIn("approved",release(db,**dict(APPROVE,id=2)))
        self.p.lookup = "@guides:word counts"
        self.run_skill(ident=2)
        self.p.turn("marketing",question="Any areas to explore?")
        output = self.p.packets[-1]["input"][-1]["output"]
        card, = json.loads(output)["approved_skills"]
        self.assertEqual(card["id"],2)
        self.assertNotIn(SHARE["name"],output)
        self.assertNotIn(SHARE["intent"],output)
        self.assertEqual(self.runs(),1)

    def test_wrong_topic_cannot_run_unoffered_skill(self):
        self.p.lookup = "@guides:painting"
        self.run_skill()
        self.p.turn(question="Any areas to explore?")
        self.assertEqual(len(self.p.packets),2)
        self.assertEqual(self.runs(),0)

    def test_rollback_during_lookup_reply_interrupts_answer(self):
        self.p.lookup = "@guides:word counts"
        self.run_skill()
        def withdraw():
            if len(self.p.packets)==2:
                with store.database(self.f.path,write=True) as db:
                    skills.adopt(db,"protocol",self.f.now,1,1,"rollback","Check changed.")
        self.p.during = withdraw
        self.f.ask("coordinator","Any areas to explore?")
        self.assertTrue(self.f.tick())
        self.assertEqual(len(self.p.packets),2)
        self.assertEqual(self.runs(),0)
        self.assertEqual(self.f.one("SELECT sum(charged) FROM org_turns")[0],2)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")

    def test_other_rooms_hidden_posts_and_idle_history_dont_influence_routing(self):
        packet = dict(group_request=dict(group_id=3,posts=[1]),group_chats=[
            dict(id=3,posts=[dict(id=1),dict(id=2,body=TOPIC)]),
            dict(id=4,posts=[dict(id=1,body=TOPIC)])],
            messages=[dict(body=TOPIC,held_event=True)],agenda=[dict(title=TOPIC,due=False)],
            projects=[dict(title=TOPIC,status="done")],my_tasks=[dict(result=TOPIC)])
        self.assertNotIn(TOPIC,skills._intent(packet))
        self.assertIn(TOPIC,skills._intent(dict(experiments=dict(task=dict(method=TOPIC)))))
        self.assertIn(TOPIC,skills._intent(dict(my_tasks=[dict(title=TOPIC)])))
        self.assertIn(TOPIC,skills._intent(dict(owner_followups=[dict(body=TOPIC)])))
        self.assertIn(TOPIC,skills._intent(dict(messages=[dict(body="Resume task #3")],
                                                my_tasks=[dict(id=3,title=TOPIC)])))
