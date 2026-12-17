"""Ordinary project visibility across worker restarts and owner briefing pages."""
import json
from unittest import TestCase

from studio import cloud_briefing, org_coordination, org_delivery, org_projects, org_store, org_work
from tests import test_org_runtime as scripted


class ProjectVisibility(TestCase):
    manager, lead = "engineering-team", "rpc"

    def setUp(self):
        self.f = f = scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0", f.now+2*org_store.DAY)

    def assign(self, db, i, work=None):
        turn = dict(action="create", id=0, title=f"Course {i}", body=f"Check release {i}.",
                    lead_id=self.lead, status="active")
        return org_projects.apply(db, org_store.member(db,self.manager), self.f.now, turn, work)

    def test_six_unread_assignments_each_get_a_turn_without_more_invites(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            for i in range(1,7):
                self.assign(db,i)
        turns = []
        reviewed = []

        def answer(name, model, context, schema, *args, **kwargs):
            if context["you"]["id"]==self.lead:
                cards = context["projects"]
                pending = [p["id"] for p in cards if p["updated_by"]==self.manager]
                turns.append((len(context["messages"]),len(cards)))
                if pending:
                    reviewed.append(pending[0])
                    f.answer["project"] = dict(action="update", id=pending[0], title="",
                        body="I reviewed the exercise.", status="", lead_id="")
                f.answer["revisit_minutes"] = 10
            else:
                f.answer["revisit_minutes"] = 480
            return f.provider(name,model,context,schema,*args,**kwargs)

        f.request.side_effect = answer
        for step in range(15):
            f.restart()
            f.tick(after=605 if step else 5)
            if len(reviewed)==6:
                break
        self.assertCountEqual(reviewed,range(1,7))
        self.assertEqual(turns,[(6,6)]+[(0,4)]*5)
        self.assertEqual(f.one("SELECT count(*) FROM org_projects WHERE update_count=2")[0],6)
        self.assertEqual(tuple(f.one("""SELECT count(*),sum(unread) FROM org_events
                            WHERE kind='project' AND peer_id=?""",self.lead)),(6,0))

    def test_routine_turns_cycle_without_notices_and_keep_pinned_evidence(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            manager = org_store.member(db,self.manager)
            spec = dict(kind="brief",title="Guide",body="Shared release notes.",revision_of=0,
                        fixture="",code="Private implementation.")
            first = org_work.save(db,f.now,manager,org_work.prepare(spec,{}),[])
            for i in range(1,8):
                self.assign(db,i,first if i==1 else None)
            org_work.save(db,f.now,manager,org_work.prepare(dict(spec,revision_of=first,
                          body="A later private draft."),{}),[])
            db.execute("UPDATE org_events SET unread=0")
            who = org_store.member(db,self.lead)
            self.assertFalse(org_projects.context(db,org_store.member(db,"marketing"),[7]))
            for i in range(7,0,-1):
                # Previews, explicit requests and another member have independent priorities.
                self.assertEqual(org_projects.context(db,who)[0]["id"],i)
                explicit = org_projects.context(db,who,[2,4,6])
                self.assertEqual([p["id"] for p in explicit[:3]],[2,4,6])
                self.assertEqual(org_projects.context(db,manager)[0]["id"],7+(7-i))
                messages,work,cards = org_delivery.packet(db,self.lead,now=f.now)
                self.assertEqual((messages,len(cards),cards[0]["id"]),([],4,i))
                self.assertNotIn("private",json.dumps(work).lower())
                if i==1:
                    self.assertEqual(work["inspect"]["id"],first)
                    self.assertEqual(work["inspect"]["current_for"],[1])
                    self.assertEqual(work["inspect"]["body"],spec["body"])
                org_projects.presented(db,self.lead,org_projects.offered(db,self.lead,cards))
                # New arrivals don't indefinitely postpone the older assignments.
                self.assign(db,15-i)
                db.execute("UPDATE org_events SET unread=0")
            self.assertEqual(org_projects.context(db,who)[0]["id"],14)

    def test_manager_sees_own_assignment_while_team_rotates(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            manager = org_store.member(db,self.manager)
            own = org_projects.apply(db,org_store.member(db,manager["parent_id"]),f.now,
                dict(action="create",id=0,title="Supervise",body="Review all exercises.",
                     lead_id=self.manager,status="active"))
            keys = [self.assign(db,i) for i in range(7)]
            for key in reversed(keys):
                cards = org_projects.context(db,manager)
                self.assertEqual([c["id"] for c in cards[:2]],[own,key])
                org_projects.presented(db,self.manager,org_projects.offered(db,self.manager,cards))
            self.assertEqual(org_projects.context(db,manager)[0]["id"],own)

    def test_recurring_request_leaves_room_for_the_other_assignments(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            keys = [self.assign(db,i) for i in range(7)]
            db.execute("UPDATE org_events SET unread=0")
            for key in reversed(keys):
                _,_,cards = org_delivery.packet(db,self.lead,now=f.now,priorities=[keys[-1]])
                self.assertEqual((len(cards),cards[0]["id"]),(4,keys[-1]))
                self.assertIn(key,[p["id"] for p in cards])
                org_projects.presented(db,self.lead,org_projects.offered(db,self.lead,cards))

    def test_held_turn_does_not_move_the_cursor(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            for i in range(1,7):
                self.assign(db,i)
            db.execute("UPDATE org_events SET unread=0")
        f.ask(self.lead)
        self.assertTrue(f.tick(after=5,project=dict(action="update",id=999,title="",
                         body="Unavailable.",status="",lead_id="")))
        self.assertEqual(f.sent[-1]["projects"][0]["id"],6)
        self.assertEqual(f.one("""SELECT count(*) FROM org_events
                                  WHERE kind='returned' AND title='Project change held'""")[0],1)
        f.restart()
        f.ask(self.lead)
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["projects"][0]["id"],6)
        f.restart()
        f.ask(self.lead)
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["projects"][0]["id"],5)

    def test_new_project_created_in_the_turn_cannot_reset_the_rotation(self):
        f = self.f
        def personal(n):
            return dict(action="create",id=0,title=f"Module {n}",body="Write a lesson.",
                        lead_id=self.manager,status="active")
        with org_store.database(f.path,write=True) as db:
            for i in range(1,7):
                org_projects.apply(db,org_store.member(db,self.manager),f.now,personal(i))
        seen = []
        for i in range(7,13):
            f.restart()
            f.ask(self.manager,f"Prepare another training module, number {i}.")
            self.assertTrue(f.tick(after=5,project=personal(i)))
            seen.append(f.sent[-1]["projects"][0]["id"])
        self.assertEqual(f.one("SELECT count(*) FROM org_projects")[0],12)
        self.assertEqual(seen,[6,5,4,3,2,1])

    def test_work_pages_do_not_count_withdrawn_projects_or_expose_private_inputs(self):
        f = self.f
        with org_store.database(f.path,write=True) as db:
            for i in range(1,123):
                self.assign(db,i)
            private = org_coordination.create(db,f.now,dict(track="engineering",
                title="Unpublished instructions",body="Private text."))["project_id"]
            db.execute("INSERT INTO org_brief_links(family,ref,project_id) VALUES('update',122,?)",(private,))
            org_coordination.owner_review(db,f.now+1,dict(project_id=private,
                revision=org_coordination.brief(db,private)["revision"],decision="archive"))
        f.restart()
        def page(**args):
            info = cloud_briefing.read(f.swarm,f.now+5,**args)
            items = [p for p in info["items"] if p["category"]=="Project"]
            self.assertFalse(any("body" in p or "work" in p for p in items))
            return [p["id"] for p in items],info["more_projects"]
        first, second, third = page(),page(page=2),page(page=3)
        self.assertEqual([first[1],second[1],third[1]],[True,True,False])
        self.assertEqual([len(first[0]),len(second[0]),third[0]],[60,60,[1]])
        self.assertEqual(first[0]+second[0]+third[0],list(range(121,0,-1)))
        self.assertEqual(page(page=2,project_page=1),first)
        self.assertEqual(page(page=1,project_page=3),third)
        self.assertEqual(page(project_page=4),([],False))
        self.assertEqual(cloud_briefing.details(f.swarm,"project:1",f.now+5)["body"],"Check release 1.")
        with self.assertRaises(ValueError):
            cloud_briefing.details(f.swarm,"project:122",f.now+5)
