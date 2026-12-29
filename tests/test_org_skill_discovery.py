"""Historical skill offer selection and audience filters, no hosted dispatch."""
from tests import numeric_history as history
from tests import historical_hosted_receipts as archived
from unittest import TestCase

from tests import historical_brain_fixture as org_brain
from studio import org_coordination, org_lineage, org_skills as skills, org_store as store
from studio import org_guides
from tests import historical_workspace_fixture as historical, test_org_skills as examples, test_org_shared_skills as shared


TOPIC="Compare lookup speedups"


class Discovery(TestCase):
    def setUp(self):
        self.f=f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            examples.approved(db)

    def offered(self,context,actor="coordinator",expected=True):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,actor)
            skills.select(db,who,context,self.f.now)
            if expected:
                self.assertEqual([s["name"] for s in context["skills"]],["speed_gap"])
            else:
                self.assertNotIn("skills",context)
            self.assertFalse(db.execute("SELECT 1 FROM org_skill_trials WHERE phase='run'").fetchone())

    def test_quiet_focus_due_agenda_active_project_task_and_study(self):
        for context in (dict(you=dict(focus=TOPIC)),dict(agenda=[dict(title=TOPIC,due=True)]),
                        dict(projects=[dict(title="Analysis",body=TOPIC,status="active")]),
                        dict(my_tasks=[dict(title=TOPIC)]),
                        dict(experiments=dict(task=dict(method=TOPIC)))):
            with self.subTest(context=context):
                self.offered(context)

    def test_explicit_question_excludes_unrelated_background_work(self):
        self.offered(dict(you=dict(focus=TOPIC),messages=[dict(body="Is the painting dry?")]),expected=False)

    def test_withdrawn_focus_and_reminder_never_trigger_an_offer(self):
        with store.database(self.f.path,write=True) as db:
            project=archived.brief(db,self.f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            org_coordination.owner_review(db,self.f.now,dict(project_id=project,decision="archive",
                                        revision=org_coordination.brief(db,project)["revision"]))
            db.execute("UPDATE org_minds SET focus=%s WHERE id='coordinator'",(TOPIC,))
            key=db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                              VALUES('coordinator',%s,%s,0) RETURNING id""",(TOPIC,self.f.now)).fetchone()[0]
            db.executemany("INSERT INTO org_brief_links VALUES(%s,%s,%s)",[("focus:coordinator",1,project),("agenda",key,project)])
            who=store.member(db,"coordinator")
            ctx=org_brain.prepare(db,who,{},self.f.now)[0]
            org_lineage.Inputs().prepare(db,self.f.now,ctx,[])
            self.assertNotIn(TOPIC,str(ctx))
            skills.select(db,who,ctx,self.f.now)
            self.assertNotIn("skills",ctx)

    def test_group_only_and_wrong_topic_cannot_run_an_unoffered_tool(self):
        context=dict(group_request=dict(group_id=3,posts=[1]),
                     group_chats=[dict(id=3,posts=[dict(id=1,body=TOPIC)])])
        self.offered(context)
        with store.database(self.f.path,write=True) as db:
            refs=examples.lookup_refs(db,"coordinator")
            action=examples.action(action="run",id=1,revision=1,refs=refs)
            who=store.member(db,"coordinator")
            result=history.apply(db,who,context,action,self.f.now)
            self.assertIn("calculation ran",result)
            self.assertNotIn('"'+refs[0]+'"',result)
            self.assertNotIn("artifact_sha256",result)
            other=dict(messages=[dict(body="Is the painting dry?")])
            skills.select(db,who,other,self.f.now)
            self.assertIn("held",history.apply(db,who,other,action,self.f.now))
            self.assertEqual(db.execute("SELECT count(*) FROM org_skill_trials WHERE phase='run'").fetchone()[0],1)

    def test_lookup_shows_only_redacted_authorized_cross_team_operation(self):
        with store.database(self.f.path,write=True) as db:
            self.assertIn("awaits",examples.apply(db,"operations",**shared.SHARE))
            self.assertIn("passed",examples.apply(db,"engineering-team",**dict(shared.CHECK,id=2)))
            self.assertIn("approved",shared.release(db,**dict(shared.APPROVE,id=2)))
            inputs=org_lineage.Inputs()
            output=org_guides.discover(db,store.member(db,"marketing"),"@guides:lookup speedup",inputs,self.f.now)
            card,=output["approved_skills"]
            self.assertEqual(card["id"],2)
            self.assertNotIn(shared.SHARE["name"],str(output))
            self.assertNotIn(shared.SHARE["intent"],str(output))
            self.assertTrue(inputs.current(db,self.f.now))
            history.adopt(db,"operations",self.f.now,2,1,"withdraw_studio","Scope changed.")
            # Redacted cross-team labels are not source pins; the actual
            # typed operation must recheck current permission instead.
            self.assertFalse(org_guides.discover(db,store.member(db,"marketing"),"@guides:lookup speedup",
                                                org_lineage.Inputs(),self.f.now).get("approved_skills"))
            with self.assertRaises(ValueError):
                history.call(db,"marketing",self.f.now,2,1,examples.lookup_refs(db,"marketing"))

    def test_other_rooms_hidden_posts_and_idle_history_dont_influence_routing(self):
        packet=dict(group_request=dict(group_id=3,posts=[1]),group_chats=[
            dict(id=3,posts=[dict(id=1),dict(id=2,body=TOPIC)]),
            dict(id=4,posts=[dict(id=1,body=TOPIC)])],
            messages=[dict(body=TOPIC,held_event=True)],agenda=[dict(title=TOPIC,due=False)],
            projects=[dict(title=TOPIC,status="done")],my_tasks=[dict(result=TOPIC)])
        self.assertNotIn(TOPIC,skills._intent(packet))
        self.offered(packet,expected=False)
        self.assertIn(TOPIC,skills._intent(dict(experiments=dict(task=dict(method=TOPIC)))))
        self.assertIn(TOPIC,skills._intent(dict(my_tasks=[dict(title=TOPIC)])))
        self.assertIn(TOPIC,skills._intent(dict(owner_followups=[dict(body=TOPIC)])))
        self.assertIn(TOPIC,skills._intent(dict(messages=[dict(body="Resume task #3")],
                                               my_tasks=[dict(id=3,title=TOPIC)])))
