"""Local project history, assignment boundaries and succession in a temporary Studio."""
from tests import historical_delivery_fixture as historical_delivery

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_work_receipts
from studio import org_delivery, org_projects as projects, org_readers, org_store as store, org_work
from tests import seeded_roster


class OrganizationProjects(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(target,side_effect=AssertionError("Project changes stay local.")))
        self.now=1_800_000_000
        self.path=seeded_roster.init(self,self.now)
        self._writer=None
        self.begin()

    def begin(self):
        assert self._writer is None
        self._writer=store.database(self.path,write=True)
        self.db=self._writer.__enter__()
        # A cold replacement registers its pool cleanup first; finish the
        # writer before any such pool is closed, including repeated checkpoints.
        self.addCleanup(self.finish)

    def finish(self, error=None):
        writer,self._writer=self._writer,None
        if writer is not None:
            writer.__exit__(type(error) if error is not None else None,error,
                            error.__traceback__ if error is not None else None)

    def checkpoint(self, *, cold=False, write=True):
        self.finish()
        if cold:
            from tests.native_pg_fixture import reopen_workspace
            original=self.path
            self.path=reopen_workspace(self,original)
            original.pool.close()
        if write:
            self.begin()

    def rollback(self):
        self.finish(RuntimeError("Rollback the original fixture transaction."))
        self.begin()

    def person(self, key):
        return store.member(self.db,key)

    def decide(self, actor, key=0, *, title="", body="Measure the two examples.", lead="", status="", work=None):
        self.now += 1
        proposal = dict(action="update" if key else "create",id=key,title=title,body=body,status=status,lead_id=lead)
        return historical_work_receipts.seed_project_update(self.db,self.person(actor),self.now,proposal,work)

    def board(self, key="protocol"):
        return projects.board(self.db,key)["items"]

    def context(self, key):
        return projects.context(self.db,self.person(key))

    def work(self, author, *, previous=0, ok=None):
        self.now += 1
        spec = dict(kind="design",title="Validation example",
                    body="Private implementation detail.",source_code="Private source text.",
                    ok=ok,revision_of=previous)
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
        key = self.decide("engineering",title="Compatibility")
        self.assertFalse(self.db.execute("SELECT id FROM org_events WHERE kind='project'").fetchall())
        self.decide("engineering",key,lead="protocol")
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT peer_id,unread FROM org_events WHERE kind='project'")],[("protocol",1)])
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
        messages, work, cards = historical_delivery.packet(self.db,"auxpow")
        self.assertEqual((messages[0]["work_id"],work["inspect"]["id"],cards[0]["work_id"]),(second,)*3)
        self.assertEqual(work["inspect"]["current_for"],[key])
        self.assertFalse(work.get("also_attached"))
        historical_delivery.acknowledge(self.db,"auxpow",{"messages":messages},"Received.")
        third = self.work("protocol",previous=second)
        self.decide("protocol",key,work=third)
        self.decide("protocol",key,lead="protocol-research")
        receipts = self.db.execute("SELECT work_id,unread FROM org_events WHERE kind='project' ORDER BY id")
        self.assertEqual([tuple(row) for row in receipts],[(second,0),(third,1)])
        self.assertEqual(historical_delivery.packet(self.db,"protocol-research")[1]["inspect"]["id"],third)
        store.event(self.db,self.now,"owner","message","Compare",f"Compare Work #{first} with the correction.",
                    peer="protocol-research",notify=True)
        versions = historical_delivery.packet(self.db,"protocol-research")[1]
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
        self.checkpoint(cold=True)
        done, = self.board()
        self.assertEqual((done["status"],done["work_id"]),("done",third))
        reviews = [(u["reviewed_work_id"],u["reviewed_work_version"],u["work_id"])
                   for u in done["updates"] if u["reviewed_work_id"]]
        self.assertEqual(reviews,[(third,3,None),(first,1,None)])
        self.decide("auxpow",key,body="The corrected sheet needs one more check.")
        self.assertEqual(self.context("protocol")[0]["status"],"active")
        self.assertTrue(self.board()[0]["updates"][0]["reopened"])

    def test_project_board_checks_exact_attachment_pins_in_existing_reads(self):
        from tests.native_pg_metrics import trace_statements
        keys, versions = [], []
        for index in range(projects.BOARD_LIMIT):
            key = self.decide("protocol", title=f"Project {index}", lead="auxpow", status="active")
            keys.append(key)
            previous, works = 0, []
            for step in range(3):
                previous = self.work("auxpow", previous=previous, ok=True)
                works.append(previous)
                self.decide("auxpow", key, work=previous, body=f"Measured {index}-{step}")
                self.decide("protocol", key, status="done", body=f"Approved {index}-{step}")
            versions.append(works)
        self.decide("marketing", title="Outside branch", lead="design", status="active")
        private = self.work("auxpow", previous=versions[3][-1], ok=True)
        def submission(key, work):
            return self.db.execute("SELECT id FROM org_project_updates WHERE project_id=%s AND work_id=%s", (key,work)).fetchone()[0]
        self.db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=%s",
                        (submission(keys[0],versions[0][0]),))
        self.db.execute("UPDATE org_attachment_pins SET version=version+1 WHERE kind='update' AND ref=%s",
                        (submission(keys[1],versions[1][-1]),))
        self.db.execute("UPDATE org_attachment_pins SET work_id=%s WHERE kind='update' AND ref=%s",
                        (versions[2][1],submission(keys[2],versions[2][0])))
        self.checkpoint(write=False)
        with store.database(self.path) as db:
            before = self.path.revision()
            with trace_statements() as statements:
                page = projects.board(db,"protocol")
            self.assertEqual(page["total"],projects.BOARD_LIMIT)
            self.assertEqual(page["counts"]["done"],projects.BOARD_LIMIT)
            cards = {item["id"]:item for item in page["items"]}
            self.assertEqual(set(cards),set(keys))
            self.assertTrue(cards[keys[1]]["unconfirmed_work"])
            self.assertEqual(cards[keys[3]]["work_id"],versions[3][-1])
            for project in keys[:3]:
                unconfirmed = [u for u in cards[project]["updates"] if u.get("unconfirmed_work")]
                self.assertEqual(len(unconfirmed),1)
                self.assertIsNone(unconfirmed[0]["reviewed_work_id"])
                self.assertIsNone(unconfirmed[0]["reviewed_work_version"])
            self.assertFalse(any(u.get("unconfirmed_work") for u in cards[keys[3]]["updates"]))
            self.assertTrue(projects.confirmed(db,keys[0],versions[0][-1]))
            self.assertFalse(projects.confirmed(db,keys[1],versions[1][-1]))
            self.assertFalse(projects.confirmed(db,keys[3],private))
            self.assertEqual(projects.board(db,"marketing",project_id=keys[0])["items"],[])
            context = projects.context(db,store.member(db,"protocol"),keys[1])[0]
            self.assertEqual(context["id"],keys[1])
            self.assertIsNone(context["work_id"])
            self.assertTrue(context["unconfirmed_work"])
            self.assertEqual(self.path.revision(),before)
            # One latest pin check and one history read per card; no second
            # statement for each of the three distinct manager approvals.
            self.assertLessEqual(len(statements),2*projects.BOARD_LIMIT+3)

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
        self.checkpoint(write=False)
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
        self.begin()
        self.decide("protocol",ids[-1],body="Another checkpoint.")
        self.checkpoint(write=False)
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
        # Native FK enforcement must reject a non-existent current lead
        # without damaging the successfully reassigned project or history.
        from psycopg import IntegrityError
        with self.assertRaises(IntegrityError),self.db.transaction():
            self.db.execute("UPDATE org_projects SET lead_id=%s WHERE id=%s",("missing-fixture-member",owned))
        self.assertEqual(next(p for p in self.board(successor) if p["id"]==owned)["lead_id"],successor)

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
        unread = self.db.execute("SELECT peer_id FROM org_events WHERE kind='project' AND unread=1").fetchall()
        self.assertEqual([r[0] for r in unread],[replacement])
        work = self.work(replacement)
        self.decide(replacement,key,work=work)
        self.decide("engineering",key,status="done",body="Reviewed the guide.")
        self.checkpoint(cold=True,write=False)
        with store.database(self.path) as db:
            card, = projects.board(db,"engineering")["items"]
            self.assertEqual((card["status"],card["work_id"],card["work_ok"]), ("done",work,None))
            self.assertFalse(db.execute("SELECT * FROM org_events WHERE kind='project' AND unread=1").fetchall())

    def test_malformed_decisions_and_rollback_leave_no_project_or_message(self):
        who = self.person("protocol")
        blank = dict(action="",id=0,title="",body="",status="",lead_id="")
        self.assertIsNone(historical_work_receipts.seed_project_update(self.db,who,self.now,blank))
        decision = {**blank,"action":"create","title":"Check proof","body":"Explain the result.","lead_id":"auxpow"}
        for bad in (dict(title=""), dict(id=True), dict(lead_id=3), dict(action="delete"), dict(status="sent"),
                    dict(body="x"*1201), dict(title="x"*126), dict(unexpected=True)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                historical_work_receipts.seed_project_update(self.db,who,self.now,{**decision,**bad})
        self.assertEqual(self.board(),[])
        historical_work_receipts.seed_project_update(self.db,who,self.now,decision)
        self.rollback()
        self.assertEqual(self.board(),[])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_events").fetchall())
