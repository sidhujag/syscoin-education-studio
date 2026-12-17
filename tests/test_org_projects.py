"""Local project history, assignment boundaries and succession in a temporary Studio."""

from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_delivery, org_projects as projects, org_readers, org_store as store, org_work
from studio.org_store import connect
from tests import test_org_runtime


class OrganizationProjects(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Project changes stay local.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "organization.db"
        self.now = 1_800_000_000
        store.init(self.path,self.now)
        self.db = self.enterContext(closing(connect(self.path)))
        self.db.execute("PRAGMA foreign_keys=ON")

    def person(self, key):
        return store.member(self.db,key)

    def decide(self, actor, key=0, *, title="", body="Measure the two examples.", lead="", status="", work=None):
        self.now += 1
        proposal = dict(action="update" if key else "create",id=key,title=title,body=body,status=status,lead_id=lead)
        return projects.apply(self.db,self.person(actor),self.now,proposal,work)

    def board(self, key="protocol"):
        return projects.board(self.db,key)["items"]

    def context(self, key):
        return projects.context(self.db,self.person(key))

    def work(self, author, *, previous=0, ok=None):
        self.now += 1
        spec = dict(kind="design" if ok is None else "program",title="Validation example",
                    body="Private implementation detail.",source_code="Private source text.",
                    input_data="{}",output="Recorded output",ok=ok,chart=None,revision_of=previous)
        return org_work.save(self.db,self.now,self.person(author),spec,[])

    def test_subtree_board_assignments_and_context_are_scoped(self):
        root = self.decide("coordinator",title="Shared priorities",lead="engineering")
        outside = self.decide("community",title="Audience review")
        local = self.decide("engineering",title="Client compatibility")
        project = self.decide("protocol",title="Finality",lead="auxpow")
        self.assertEqual([p["id"] for p in self.board("coordinator")], [project,local,outside,root])
        self.assertEqual([p["id"] for p in self.board("engineering")], [project,local,root])
        self.assertEqual([p["id"] for p in self.board("protocol")], [project])
        self.assertEqual([p["id"] for p in self.board("auxpow")], [project])
        self.assertEqual(self.board("engineering-team"), [])
        self.assertEqual(self.context("zk-research"), [])
        self.assertEqual(self.context("auxpow")[0]["id"], project)
        self.assertFalse(self.context("auxpow")[0]["can_manage"])
        self.assertTrue(self.context("protocol")[0]["can_manage"])
        manager = self.context("engineering")
        self.assertEqual({p["id"] for p in manager if p["can_manage"]}, {local})
        self.assertEqual(self.context("community")[0]["id"], outside)

    def test_only_manager_can_direct_a_project_and_only_the_lead_can_contribute(self):
        for actor, lead in (("auxpow",""), ("protocol","marketing"), ("engineering","auxpow")):
            with self.subTest(actor=actor,lead=lead), self.assertRaises(ValueError):
                self.decide(actor,title="Blocked assignment",lead=lead)
        key = self.decide("protocol",title="Scope",status="active",lead="auxpow")
        self.decide("auxpow",key,title="Scope",status="active",lead="auxpow",body="Checked the first example.")
        before = self.board()
        for actor, fields in (("engineering",{}),("zk-research",{}),("community",{}),
                              ("auxpow",{"lead":"zk-research"}),("auxpow",{"title":"Changed"}),
                              ("auxpow",{"status":"paused"})):
            with self.subTest(actor=actor, fields=fields), self.assertRaises(ValueError):
                self.decide(actor,key,**fields)
        self.assertEqual(self.board(), before)
        self.assertEqual(self.decide("protocol",key,status="paused"), key)
        self.assertEqual(self.board()[0]["status"], "paused")

    def test_new_assignment_wakes_only_the_new_lead_and_retries_dont_duplicate_it(self):
        self.db.execute("UPDATE org_minds SET next_at=?", (self.now+7200,))
        key = self.decide("engineering",title="Compatibility")
        self.assertFalse(self.db.execute("SELECT id FROM org_events WHERE kind='project'").fetchall())
        self.decide("engineering",key,lead="protocol")
        self.assertEqual(self.person("protocol")["next_at"],self.now)
        self.decide("protocol",key,body="One fixture pending.")
        self.decide("engineering",key,lead="protocol",status="active")
        self.decide("engineering",key,lead="engineering-team")
        rows = self.db.execute("SELECT peer_id,unread FROM org_events WHERE kind='project' ORDER BY id")
        self.assertEqual([tuple(row) for row in rows], [("protocol",0),("engineering-team",1)])
        self.assertEqual(self.context("protocol"), [])
        with self.assertRaises(ValueError):
            self.decide("protocol",key,body="Obsolete lead.")
        own = self.decide("marketing",title="Story",lead="design")
        self.assertEqual(self.decide("marketing",title="Story",lead="design"), own)
        self.assertEqual(self.board("marketing")[0]["update_count"],1)

    def test_unread_invitation_follows_the_latest_submission_but_read_receipts_are_historical(self):
        first = self.work("protocol")
        key = self.decide("protocol",title="Compare counts",lead="auxpow",work=first)
        second = self.work("protocol",previous=first)
        self.decide("protocol",key,work=second,body="Corrected the count.")
        messages, work, cards = org_delivery.packet(self.db,"auxpow")
        self.assertEqual((messages[0]["work_id"],work["inspect"]["id"],cards[0]["work_id"]),(second,)*3)
        self.assertEqual(work["inspect"]["current_for"],[key])
        self.assertFalse(work.get("also_attached"))
        org_delivery.acknowledge(self.db,"auxpow",{"messages":messages},"Received.")
        third = self.work("protocol",previous=second)
        self.decide("protocol",key,work=third)
        self.decide("protocol",key,lead="protocol-research")
        receipts = self.db.execute("SELECT work_id,unread FROM org_events WHERE kind='project' ORDER BY id")
        self.assertEqual([tuple(row) for row in receipts],[(second,0),(third,1)])
        self.assertEqual(org_delivery.packet(self.db,"protocol-research")[1]["inspect"]["id"],third)
        store.event(self.db,self.now,"owner","message","Compare",f"Compare Work #{first} with the correction.",
                    peer="protocol-research",notify=True)
        versions = org_delivery.packet(self.db,"protocol-research")[1]
        by_id = {w["id"]:w for w in [versions["inspect"],*versions["also_attached"]]}
        self.assertEqual(set(by_id),{first,third})
        self.assertEqual(by_id[first]["historical_for"],[key])
        self.assertEqual(by_id[third]["current_for"],[key])

    def test_work_versions_preserve_failures_and_completion_requires_evidence(self):
        key = self.decide("protocol", title="Check an example", lead="auxpow")
        with self.assertRaises(ValueError):
            self.decide("protocol",key,status="done")
        failure = self.work("auxpow",ok=False)
        with self.assertRaises(ValueError):
            self.decide("protocol",key,work=failure)
        self.decide("auxpow",key,body="Input is missing.",work=failure)
        self.decide("protocol",key,status="blocked",body="Need a missing test fixture.")
        with self.assertRaises(ValueError):
            self.decide("protocol",key,status="done")
        result = self.work("auxpow",previous=failure,ok=True)
        self.decide("auxpow",key,body="Fixture verified.",work=result)
        blocked, = self.board()
        self.assertEqual(blocked["blocker"], "Need a missing test fixture.")
        self.decide("protocol",key,status="done",body="Reviewed both versions.")
        done, = self.board()
        self.assertEqual((done["status"],done["blocker"],done["work_id"]), ("done","",result))
        history = [u for u in done["updates"] if u["work_id"]]
        self.assertEqual([(u["work_version"],u["work_ok"]) for u in history], [(2,True),(1,False)])
        self.assertEqual(done["body"],"Measure the two examples.")
        self.assertEqual(done["updates"][0]["body"],"Reviewed both versions.")
        self.assertNotIn("Private",json.dumps(done))
        self.assertNotIn("Private",json.dumps(self.context("protocol")))

    def test_review_pins_the_exact_submission_and_new_progress_reopens_the_project(self):
        key = self.decide("protocol",title="Count examples",lead="auxpow")
        first = self.work("auxpow",ok=True)
        self.decide("auxpow",key,work=first,body="Counted 90.")
        self.decide("protocol",key,status="done",body="Reviewed 90.")
        second = self.work("auxpow",previous=first,ok=False)
        # A private edit does not replace the version submitted for review.
        closed, = self.board()
        self.assertEqual((closed["status"],closed["work_id"]),("done",first))
        self.decide("auxpow",key,work=second,status="done",body="Recheck needed.")
        reopened, = self.board()
        self.assertEqual((reopened["status"],reopened["work_id"]),("active",second))
        self.assertTrue(reopened["updates"][0]["reopened"])
        self.assertIsNone(reopened["updates"][0]["reviewed_work_id"])
        with self.assertRaises(ValueError):
            self.decide("protocol",key,status="done")
        third = self.work("auxpow",previous=second,ok=True)
        self.decide("auxpow",key,work=third,body="Correct count is 100.")
        self.decide("protocol",key,status="done",body="Reviewed 100.")
        self.db.commit()
        store.init(self.path,self.now)
        done, = self.board()
        self.assertEqual((done["status"],done["work_id"]),("done",third))
        reviews = [(u["reviewed_work_id"],u["reviewed_work_version"],u["work_id"])
                   for u in done["updates"] if u["reviewed_work_id"]]
        self.assertEqual(reviews,[(third,3,None),(first,1,None)])
        self.decide("auxpow",key,body="The corrected sheet needs one more check.")
        self.assertEqual(self.context("protocol")[0]["status"],"active")
        self.assertTrue(self.board()[0]["updates"][0]["reopened"])

    def test_explicit_reader_pass_returns_only_unfinished_invitations_to_the_manager(self):
        from tests.test_org_readers import start_panel
        start_panel(self.db)
        actor, manager = "spanish-glossary", "community-spanish"
        key = self.decide(manager,title="A term",lead=actor,status="blocked",body="Which word is unclear?")
        self.decide(manager,title="A finished example",lead=actor,status="done",work=self.work(manager))
        self.db.execute("UPDATE org_minds SET next_at=?", (self.now+7200,))
        with self.assertRaises(ValueError):
            projects.decline(self.db,self.person(manager),self.now)
        org_readers.record(self.db,self.person(actor),self.now,dict(simulation=True,you={"id":actor},messages=[]),
                           dict(title="Personal reaction",reaction=dict(outcome="passed",why="Private reason.",
                                                                       question="",changed="")))
        self.assertEqual(projects.decline(self.db,self.person(actor),self.now),1)
        self.assertEqual(projects.decline(self.db,self.person(actor),self.now),0)
        self.assertEqual(self.person(manager)["next_at"],self.now)
        returned, done = self.board(manager)
        for project, changes in ((key,dict(lead=actor)),(done["id"],dict(status="active")),
                                 (0,dict(title="Another term",lead=actor))):
            with self.subTest(project=project), self.assertRaisesRegex(ValueError,"passed"):
                self.decide(manager,project,**changes)
        self.assertNotIn("Private reason",json.dumps(self.board(manager)))
        self.assertEqual((returned["id"],returned["lead_id"],returned["status"]),(key,manager,"blocked"))
        self.assertEqual(returned["blocker"],"Which word is unclear?")
        self.assertEqual(returned["updates"][0]["kind"],"reassign")
        self.assertEqual(done["lead_id"],actor)
        notices = self.db.execute("""SELECT e.member_id,e.peer_id,p.id FROM org_events e
            LEFT JOIN org_projects p ON p.assignment_id=e.id WHERE e.kind='project' AND e.unread""")
        self.assertEqual([tuple(row) for row in notices],[("studio",manager,key)])

    def test_recent_limits_preserve_counts_and_work_and_keep_direct_context_useful(self):
        assigned = self.decide("engineering",title="Priority",lead="protocol")
        for index in range(projects.BOARD_LIMIT+1):
            self.decide("protocol",title=f"Task {index}",body="x"*1200)
        result = projects.board(self.db,"protocol")
        self.assertEqual(result["total"],projects.BOARD_LIMIT+2)
        self.assertEqual(len(result["items"]),projects.BOARD_LIMIT)
        self.assertEqual(len(self.context("protocol")),4)
        self.assertEqual(self.context("protocol")[0]["id"],assigned)
        proof = self.work("protocol")
        self.decide("protocol",assigned,work=proof)
        for index in range(projects.UPDATE_LIMIT):
            self.decide("protocol",assigned,body=f"Step {index}")
        card = self.board()[0]
        self.assertEqual(card["id"],assigned)
        self.assertEqual(card["update_count"],projects.UPDATE_LIMIT+2)
        self.assertEqual(len(card["updates"]),projects.UPDATE_LIMIT)
        self.assertEqual(card["work_id"],proof)
        self.assertFalse(any(u["work_id"] for u in card["updates"]))
        self.assertEqual(json.loads(json.dumps(card)),card)

    def test_board_and_update_cursors_reach_early_blockers_without_crossing_branches(self):
        ids = [self.decide("protocol",title=f"Example {i}",status="blocked" if i<3 else "active")
               for i in range(projects.BOARD_LIMIT+6)]
        for step in range(projects.UPDATE_LIMIT+3):
            self.decide("protocol",ids[-1],body=f"Measure {step}.")
        self.db.commit()
        swarm = SimpleNamespace(db_path=self.path)

        def page(actor="engineering", **query):
            with store.database(swarm.db_path) as db:
                return projects.board(db,actor,**query)

        first = page()
        self.assertEqual((first["total"],len(first["items"])),(len(ids),projects.BOARD_LIMIT))
        self.assertEqual(first["counts"],dict(blocked=3,active=len(ids)-3,done=0,paused=0,proposed=0))
        card = first["items"][0]
        self.assertEqual(card["id"],ids[-1])
        self.assertEqual(card["next_update_before"],card["updates"][-1]["id"])
        # A newer edit on the first page cannot shift either older boundary.
        self.decide("protocol",ids[-1],body="Another checkpoint.")
        self.db.commit()
        more = page(before=first["next_before"])
        self.assertEqual(more["total"],len(ids))
        self.assertEqual([p["id"] for p in first["items"]+more["items"]],ids[::-1])
        self.assertIsNone(more["next_before"])
        blocked = page(status="blocked")
        self.assertEqual((blocked["total"],blocked["counts"]),(3,first["counts"]))
        self.assertEqual([p["id"] for p in blocked["items"]],ids[2::-1])
        target = card["id"]
        earlier = page(project_id=target,before=card["next_update_before"])
        self.assertEqual(earlier["total"],1)
        old, = earlier["items"]
        self.assertIsNone(old["next_update_before"])
        combined = card["updates"] + old["updates"]
        self.assertEqual(len({u["id"] for u in combined}),card["update_count"])
        self.assertEqual(combined[-1]["kind"],"create")
        self.assertEqual(page(project_id=target)["items"][0]["updates"][0]["body"],"Another checkpoint.")
        self.assertEqual(page("marketing",project_id=target,before=1000)["items"],[])
        for fields in (dict(before="-1"),dict(project_id="0"),dict(status="finished")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                page(**fields)

    def test_a_reference_prioritizes_a_visible_project_without_granting_access(self):
        target = self.decide("protocol",title="Earlier work",status="paused",lead="auxpow")
        outside = self.decide("community",title="Outside this branch")
        for i in range(7):
            self.decide("protocol",title=f"Recent task {i}",lead="auxpow")
        for actor in ("engineering","protocol","auxpow"):
            who = self.person(actor)
            default = projects.context(self.db,who)
            self.assertNotIn(target,{p["id"] for p in default})
            requested = projects.context(self.db,who,requested_id=target)
            self.assertEqual(len(requested),4)
            self.assertEqual(requested[0]["id"],target)
            for invalid in (outside,True,str(target),-1,2**70):
                self.assertEqual(projects.context(self.db,who,invalid),default)
        self.assertEqual(projects.context(self.db,self.person("zk-research"),target),[])

    def test_multiple_references_prioritize_up_to_six_visible_projects_and_preserve_goals(self):
        goal = "Check the examples. "*50 + "Use the revised scale."
        ids = [self.decide("protocol",title=f"Task {n}",body=goal,lead="auxpow") for n in range(8)]
        other = self.decide("community",title="Outside")
        who = self.person("engineering")
        context = projects.context(self.db,who,[ids[1],other,ids[1],ids[0]])
        self.assertEqual(len(context),4)
        self.assertEqual([p["id"] for p in context[:2]],[ids[1],ids[0]])
        self.assertEqual(context[0]["body"],goal)
        self.assertNotIn(other,[p["id"] for p in context])
        self.assertEqual([p["id"] for p in projects.context(self.db,who,ids)],ids[:6])
        self.assertEqual(self.context("auxpow")[0]["body"],goal)

    def depart(self, key, *, replace):
        self.now += 1
        person = self.person(key)
        new = store.retire(self.db,self.now,person,"Responsibilities changed.",replace,owner=True)
        return new or person["parent_id"]

    def test_succession_preserves_proposer_history_and_direct_report_authority(self):
        originals = self.person("protocol")
        self.decide("engineering",title="Assist with release",lead="protocol")
        owned = self.decide("protocol",title="Write a guide",lead="auxpow")
        self.decide("protocol",title="Self-directed")
        successor = self.depart("protocol",replace=True)
        self.assertEqual(len(self.board(successor)),3)
        card = next(p for p in self.board(successor) if p["id"]==owned)
        self.assertEqual((card["manager_id"],card["lead_id"]), (successor,"auxpow"))
        self.assertEqual((card["proposer_id"],card["proposer_name"]), ("protocol",originals["name"]))
        self.assertEqual(card["updates"][0]["kind"],"reassign")
        self.assertEqual(card["updates"][0]["name"],"Studio")
        self.assertEqual(card["updates"][-1]["member_id"],"protocol")
        with self.assertRaises(ValueError):
            projects.context(self.db,originals)
        self.assertEqual(self.depart("auxpow",replace=False),successor)
        inherited = next(p for p in self.board(successor) if p["id"]==owned)
        self.assertEqual(inherited["lead_id"],successor)
        self.assertEqual(projects.reassign(self.db,"auxpow",successor,self.now),0)
        self.assertFalse(self.db.execute("PRAGMA foreign_key_check").fetchall())

    def test_lead_replaced_then_manager_retired_does_not_strand_work(self):
        key = self.decide("protocol",title="Testnet guide",lead="auxpow")
        correction = "Use the corrected figure."
        self.decide("protocol",key,body=correction)
        replacement = self.depart("auxpow",replace=True)
        self.assertEqual(self.depart("protocol",replace=False),"engineering")
        for actor in (replacement,"engineering"):
            context, = self.context(actor)
            self.assertEqual((context["last_update"],context["updated_by"]),(correction,"protocol"))
        current, = self.board("engineering")
        self.assertEqual((current["manager_id"],current["lead_id"]),("engineering",replacement))
        unread = self.db.execute("SELECT peer_id FROM org_events WHERE kind='project' AND unread").fetchall()
        self.assertEqual([r[0] for r in unread],[replacement])
        work = self.work(replacement)
        self.decide(replacement,key,work=work)
        self.decide("engineering",key,status="done",body="Reviewed the guide.")
        self.db.commit()
        with closing(connect(self.path)) as db:
            card, = projects.board(db,"engineering")["items"]
            self.assertEqual((card["status"],card["work_id"],card["work_ok"]), ("done",work,None))
            self.assertFalse(db.execute("SELECT * FROM org_events WHERE kind='project' AND unread").fetchall())

    def test_malformed_decisions_and_rollback_leave_no_project_or_message(self):
        who = self.person("protocol")
        blank = dict(action="",id=0,title="",body="",status="",lead_id="")
        self.assertIsNone(projects.apply(self.db,who,self.now,blank))
        decision = {**blank,"action":"create","title":"Check proof","body":"Explain the result.","lead_id":"auxpow"}
        for bad in (dict(title=""), dict(id=True), dict(lead_id=3), dict(action="delete"), dict(status="sent"),
                    dict(body="x"*1201), dict(title="x"*126), dict(unexpected=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                projects.apply(self.db,who,self.now,{**decision,**bad})
        self.assertEqual(self.board(),[])
        projects.apply(self.db,who,self.now,decision)
        self.db.rollback()
        self.assertEqual(self.board(),[])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_events").fetchall())

    def test_runtime_hands_project_to_lead_and_attaches_their_work_for_review(self):
        runtime = test_org_runtime.OrganizationRuntime()
        self.addCleanup(runtime.doCleanups)
        runtime.setUp()
        runtime.ask("protocol")
        goal = dict(action="create",id=0,title="Finality guide",body="Make a diagram.",status="active",lead_id="auxpow")
        self.assertTrue(runtime.tick(project=goal))
        with store.database(runtime.path) as db:
            card, = projects.board(db,"engineering")["items"]
        progress = dict(action="update",id=card["id"],title="",body="Diagram ready.",status="",lead_id="")
        self.assertTrue(runtime.tick(after=5,project=dict(progress,attach_work=-1),deliverable=test_org_runtime.BRIEF))
        lead = runtime.sent[-1]
        self.assertEqual(lead["you"]["id"], "auxpow")
        self.assertEqual(lead["messages"][0]["kind"], "project")
        self.assertEqual(lead["projects"][0]["id"], card["id"])
        runtime.ask("protocol")
        self.assertTrue(runtime.tick(after=5,project={**progress,"status":"done","body":"Diagram reviewed."}))
        with store.database(runtime.path) as db:
            done, = projects.board(db,"protocol")["items"]
        self.assertEqual(done["status"],"done")
        self.assertEqual(done["work_title"],test_org_runtime.BRIEF["title"])
        self.assertEqual(done["updates"][1]["member_id"],"auxpow")
        self.assertEqual(done["updates"][1]["work_id"],done["work_id"])


class ExplicitAttachments(TestCase):
    """Run real turns, including independent handoffs, across cold worker restarts."""

    actor = "community-spanish"
    peer = "spanish-examples"
    other = "spanish-glossary"
    update = dict(action="update", id=1, title="", body="Continue the review.", status="", lead_id="")

    def setUp(self):
        self.f = f = test_org_runtime.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.update("UPDATE org_minds SET next_at=?,review_at=0", f.now + store.DAY)

    def save(self, db, title="Spanish onboarding", previous=0, actor=None):
        f = self.f
        draft = dict(kind="brief", title=title, body=title+" text", revision_of=previous,
                     fixture="", code="Author-only notes")
        return org_work.save(db, f.now, store.member(db,actor or self.actor), org_work.prepare(draft,{}), [])

    def start(self, db, work=None, lead=""):
        decision = dict(action="create", id=0, title="Spanish onboarding",
                        body="Prepare a Spanish setup guide.", status="active", lead_id=lead)
        return projects.apply(db, store.member(db,self.actor), self.f.now, decision, work)

    def details(self):
        from studio import cloud_briefing
        f = self.f
        return cloud_briefing.details(f.swarm, "project:1", f.now)

    def turn(self, **kwargs):
        f = self.f
        f.ask(self.actor, "Update Project #1. Keep the other discussion separate.")
        self.assertTrue(f.tick(after=5, **kwargs))
        self.assertEqual(f.sent[-1]["you"]["id"], self.actor)

    def test_same_turn_other_work_does_not_replace_a_submission_or_reach_the_reviewer(self):
        f = self.f
        with store.database(f.path, write=True) as db:
            for i in range(96):
                self.save(db, f"Earlier draft {i}")
            first = self.save(db)
            other = self.save(db, "V6 data availability")
            self.start(db, first)
        self.turn(project=dict(self.update, body="Review Work #97."),
                  deliverable=dict(kind="brief",title="V6 data availability",body="V6 draft",revision_of=other),
                  messages=[test_org_runtime.mail(self.peer,"Check the onboarding translations.")])
        f.restart()
        item = self.details()
        self.assertEqual(item["work"]["id"],97)
        self.assertEqual(item["work"]["version"],1)
        self.assertNotIn("unconfirmed_work", item)
        self.assertNotIn("Author-only", json.dumps(item))
        self.assertEqual(f.one("SELECT max(id) FROM org_work")[0],99)
        self.assertIsNone(f.one("SELECT work_id FROM org_project_updates WHERE id=?",item["revision"])[0])
        self.assertEqual(tuple(f.one("SELECT body,work_id FROM org_events WHERE kind='handoff'")),
                         ("Check the onboarding translations.",None))
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["you"]["id"],self.peer)
        self.assertNotIn("inspect", f.sent[-1]["my_work"])
        self.assertNotIn("V6 draft", json.dumps(f.sent[-1]))

    def test_explicit_selections_are_independent_and_exact_even_after_private_edit(self):
        f = self.f
        with store.database(f.path, write=True) as db:
            first = self.save(db)
            self.start(db)
        self.turn(project=dict(self.update,attach_work=first), deliverable=test_org_runtime.BRIEF,
                  messages=[dict(test_org_runtime.mail(self.peer),attach_work=-1),
                            dict(test_org_runtime.mail(self.other),attach_work=first),
                            dict(test_org_runtime.mail("community"),attach_work=0)])
        self.assertEqual(dict(f.rows("SELECT peer_id,work_id FROM org_events WHERE kind='handoff'")),
                         {self.peer:2,self.other:first,"community":None})
        with store.database(f.path, write=True) as db:
            self.save(db,"Private correction",previous=first)
        f.restart()
        self.assertEqual(self.details()["work"]["id"],first)
        for _ in range(3):
            self.assertTrue(f.tick(after=5))
        packets = {p["you"]["id"]:p["my_work"] for p in f.sent[1:]}
        self.assertEqual(packets[self.peer]["inspect"]["id"],2)
        self.assertEqual(packets[self.other]["inspect"]["id"],first)
        self.assertNotIn("inspect",packets["community"])
        self.assertNotIn("Private correction",json.dumps(packets))
        self.assertNotIn("Author-only",json.dumps(packets))

    def test_prose_cannot_attach_work_or_complete_a_project(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            self.save(db)
            self.start(db)
        self.turn(project=dict(self.update,body="Reviewed Work #1.",status="done",attach_work=0),
                  deliverable=test_org_runtime.BRIEF)
        detail = self.details()
        self.assertNotIn("work",detail)
        self.assertEqual(detail["status"],"active")
        self.assertIn("Review the current",f.one("SELECT body FROM org_events WHERE kind='returned' AND title='Project change held'")[0])
        self.assertFalse(f.rows("SELECT 1 FROM org_milestones WHERE kind IN ('accepted','review')"))

    def test_missing_or_superseded_attachment_is_held_instead_of_substituted(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            work = self.save(db)
            self.start(db)
        self.turn(messages=[dict(test_org_runtime.mail(self.peer),attach_work=-1)])
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertIn("Save a deliverable",f.one("SELECT body FROM org_events WHERE title='Message held'")[0])
        def revise():
            with store.database(f.path,write=True) as db:
                self.save(db,"New private version",previous=work)
        self.turn(during=revise,project=dict(self.update,attach_work=work))
        self.assertNotIn("work",self.details())
        self.assertIn("current, available",f.one("SELECT body FROM org_events WHERE kind='returned' AND title='Project change held'")[0])

    def test_changed_project_while_the_author_is_working_drops_the_old_action(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            self.start(db)
        def edit():
            with store.database(f.path,write=True) as db:
                projects.apply(db,store.member(db,self.actor),f.now,dict(self.update,body="New scope"))
        self.turn(during=edit,project=dict(self.update,attach_work=-1),deliverable=test_org_runtime.BRIEF,
                  messages=[dict(test_org_runtime.mail(self.peer),attach_work=-1)])
        self.assertEqual(self.details()["latest"], "New scope")
        self.assertNotIn("work",self.details())
        self.assertFalse(f.rows("SELECT 1 FROM org_work"))
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='handoff'"))
        self.assertEqual(tuple(f.one("SELECT status,charged FROM org_turns")),("interrupted",1))

    def test_old_links_remain_visible_without_becoming_a_delivery_or_approval(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            work = self.save(db, "Unrelated V6 debate")
            project = self.start(db,work,lead=self.peer)
            msg = store.event(db,f.now,self.actor,"handoff","Translate","Work #1\nReview the translation.",
                              peer=self.other,notify=True,work_id=work)
            db.execute("DROP TABLE org_attachment_pins")  # Earlier workspace with unproven co-occurrence.
        f.restart()
        detail = self.details()
        self.assertTrue(detail["unconfirmed_work"])
        self.assertEqual(detail["work"]["id"],work)
        with store.database(f.path,write=True) as db:
            for actor in (self.peer,self.other):
                mail, packet, _ = org_delivery.packet(db,actor,now=f.now)
                self.assertIsNone(mail[0]["work_id"])
                self.assertTrue(mail[0]["unconfirmed_work"])
                self.assertNotIn("inspect",packet)
            self.assertEqual(mail[0]["body"],"Review the translation.")
            self.assertEqual(tuple(db.execute("SELECT body,work_id FROM org_events WHERE id=?",(msg,)).fetchone()),
                             ("Work #1\nReview the translation.",work))
            author = store.member(db,self.actor)
            with self.assertRaisesRegex(ValueError,"Attach completed work"):
                projects.apply(db,author,f.now,dict(self.update,status="done"))
            projects.apply(db,author,f.now,dict(self.update,lead_id=self.other))
            self.assertIsNone(db.execute("""SELECT e.work_id FROM org_projects p JOIN org_events e
                                       ON e.id=p.assignment_id WHERE p.id=?""",(project,)).fetchone()[0])
        self.turn(project=dict(self.update,attach_work=-1),deliverable=test_org_runtime.BRIEF)
        self.assertNotIn("unconfirmed_work",self.details())
        self.assertEqual(self.details()["work"]["id"],2)
        with store.database(f.path) as db:
            self.assertEqual(org_delivery.packet(db,self.other)[1]["inspect"]["id"],2)
