"""Private assignment history from ordinary Studio writes, without an external worker."""
import json
import os
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from tests import historical_work_receipts
from studio import org_activity as activity, org_cases, org_chat
from studio import org_knowledge, org_projects, org_store as store
from tests import test_org_cases as cases
from tests import test_org_projects as projects


class Activity(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.p = self.fixture(projects.OrganizationProjects)
        self.db = self.p.db

    def fixture(self, cls):
        fixture = cls()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        return fixture

    def keys(self, actor="", **kwargs):
        return [c["key"] for c in activity.cards(self.db, self.p.now, actor, **kwargs)]

    def detail(self, key, before=0):
        return activity.detail(self.db, self.p.now, key, before)

    def hidden(self, key):
        self.assertIsNone(activity.card(self.db, self.p.now, key))
        self.assertNotIn(key, self.keys())
        with self.assertRaises(store.Conflict):
            self.detail(key)

    def test_unrelated_chat_and_private_drafts_do_not_infer_an_assignment(self):
        store.event(self.db, self.p.now, "owner", "message", "Work", "Finish project #2.", peer="auxpow")
        self.p.work("auxpow")
        self.assertFalse(self.keys())
        self.hidden("work:1")
        self.assertEqual(activity.member(self.db, "auxpow"),
                         dict(id="auxpow", name="Bina Voss", role="Protocol engineer", active=True))
        for actor in ("unknown", "owner", None):
            with self.assertRaises(store.Conflict):
                self.keys(actor)

    def test_confirmed_submission_manager_outcome_and_reopening(self):
        self.p.decide("protocol", title="Compare clients", lead="auxpow", status="active")
        work = self.p.work("auxpow")
        self.p.decide("auxpow", 1, body="Compared two clients.", work=work)
        self.p.decide("protocol", 1, body="Checked both responses.", status="done")
        self.assertEqual(self.keys("protocol"), ["project:1"])
        self.assertEqual(self.keys("auxpow"), ["project:1", "work:1"])
        self.assertFalse(self.keys("engineering"))
        item = self.detail("project:1")
        self.assertEqual(item["card"], dict(key="project:1", title="Compare clients", state="done",
                         closed=True, updated=self.p.now, creator="protocol", supervisor="protocol",
                         assignees=["auxpow"]))
        self.assertEqual([e["actor"] for e in item["events"]], ["protocol", "auxpow", "protocol"])
        self.assertEqual(item["events"][0]["body"], "Checked both responses.")
        submitted = self.detail("work:1")
        self.assertNotIn("Private source text.", str(submitted))
        self.assertNotIn("Recorded output", str(submitted))
        self.p.work("auxpow", previous=work)
        self.hidden("work:1")
        self.hidden("work:2")
        self.p.decide("auxpow", 1, body="Review the updated example.")
        self.assertFalse(self.detail("project:1")["card"]["closed"])

    def test_project_submission_is_not_ordinary_owner_chat(self):
        key = self.p.work("engineering")
        store.event(self.db, self.p.now, "engineering", "owner", "Results", "Private update text.", work_id=key)
        self.hidden(f"work:{key}")
        project = self.p.decide("engineering", title="Results", work=key)
        self.assertEqual(self.keys(), [f"project:{project}", f"work:{key}"])
        result = self.detail(f"work:{key}")
        self.assertIn("Private implementation detail.", result["summary"])
        self.assertNotIn("Private update text.", str(result))
        self.p.work("engineering", previous=key)
        self.assertEqual(self.keys(), [f"project:{project}"])

    def test_pages_skip_superseded_submitted_revisions(self):
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only

        def submit(author, previous=0):
            key = self.p.work(author, previous=previous)
            # Keep a real pin for every submitted revision, including retired ones.
            self.p.decide(author, title=f"Submitted draft {key}", work=key)
            return key

        retired = 0
        for _ in range(12):
            retired = submit("engineering", retired)
        private = self.p.work("engineering", previous=retired)
        current = 0
        for _ in range(12):
            current = submit("engineering", current)
        other = submit("protocol")

        def read(expected, actor="", **filters):
            with trace_statements() as statements:
                result = activity.cards(self.db, self.p.now, actor, **filters)
            assert_read_only(statements)
            result = [card for card in result if card["key"].startswith("work:")]
            self.assertEqual([card["key"] for card in result], expected)
            lookups = [q for q in statements if
                       "SELECT id,title,member_id,kind,created_at,body,ok FROM org_work w" in q]
            self.assertEqual(len(lookups), len(expected),
                             "Do not open cards for retired attached work")
            return result

        keys = [f"work:{other}", f"work:{current}"]
        items = read(keys)
        read(keys, search="validation example")
        read(keys[1:], "engineering")
        read(keys[1:], "engineering", search="validation example")
        read(keys[:1], limit=1, search="validation example")
        read(keys[1:], before=(items[0]["updated"], items[0]["key"]), limit=1, search="validation example")
        cursor = (items[-1]["updated"], items[-1]["key"])
        read([], before=cursor)
        read([], "engineering", before=cursor, search="validation example")
        self.assertIsNone(activity.card(self.db, self.p.now, f"work:{retired}"))
        self.assertIsNone(activity.card(self.db, self.p.now, f"work:{private}"))

    def test_manager_change_preserves_the_actual_proposer_and_current_supervisor(self):
        self.p.decide("protocol", title="Keep receipt", lead="auxpow")
        successor = self.p.depart("protocol", replace=True)
        self.assertFalse(activity.member(self.db, "protocol")["active"])
        self.assertEqual(self.keys("protocol"), self.keys(successor))
        detail = self.detail("project:1")
        self.assertEqual(detail["card"]["creator"], "protocol")
        self.assertEqual(detail["card"]["supervisor"], successor)
        self.assertEqual([e["actor"] for e in detail["events"]], ["studio", "protocol"])

    def test_tied_pages_and_current_lead_after_handoff(self):
        for i in range(14):
            historical_work_receipts.seed_project_update(self.db, self.p.person("protocol"), self.p.now,
                dict(action="create", id=0, title=f"Scope {i}", body="Read both.", status="active", lead_id="auxpow"))
        complete = self.keys()
        self.assertEqual(complete, sorted(complete, reverse=True))
        items, cursor = [], None
        while page := activity.cards(self.db, self.p.now, "auxpow", before=cursor, limit=3):
            items.extend(row["key"] for row in page)
            cursor = (page[-1]["updated"], page[-1]["key"])
        self.assertEqual(items, complete)
        self.p.decide("protocol", 1, lead="zk-research")
        self.assertEqual(self.keys("zk-research"), ["project:1"])
        self.assertNotIn("project:1", self.keys("auxpow"))
        self.assertEqual(self.keys()[0], "project:1")

    def test_read_snapshot_batches_selected_owner_project_and_case_cards(self):
        from studio import org_worklog
        from studio.org_agent_library import title_key
        from tests.native_pg_metrics import trace_statements
        from tests.native_signed_checks import assert_read_only

        p=self.p
        projects=[]
        for i in range(24):
            p.now+=1
            projects.append(historical_work_receipts.seed_project_update(self.db,p.person("protocol"),p.now,
                dict(action="create",id=0,title=f"Scope project {i} – café",body="Read both.",
                     status="active",lead_id="auxpow" if i%2 else "zk-research")))
            if i%2==0:
                org_cases.act(self.db,p.now,dict(cases.BRIEF,action="case_create",
                    url=f"https://github.com/syscoin/syscoin/issues/{1000+i}",
                    title=f"Scope case {i} – café",due_at=p.now+3600))
        retired=p.work("engineering")
        p.decide("engineering",title="Earlier submission",work=retired)
        current=p.work("engineering",previous=retired)
        p.decide("engineering",title="Current submission",work=current)
        hidden=historical_work_receipts.seed_project_update(self.db,p.person("community"),p.now,
            dict(action="create",id=0,title="Private exercise café",body="Private.",
                 status="active",lead_id="community"))
        self.db.execute("INSERT INTO org_reading VALUES(%s,%s)",("community",hidden))
        # A private support row without a current public source thread must
        # still be excluded by the same point-card rule.
        private_case=self.db.execute("SELECT max(id) FROM org_cases").fetchone()[0]
        self.db.execute("DELETE FROM org_case_sources WHERE thread IN (SELECT thread FROM org_case_threads WHERE case_id=%s)",(private_case,))
        self.db.execute("DELETE FROM org_case_threads WHERE case_id=%s",(private_case,))

        def read(db, **filters):
            with trace_statements() as statements:
                items=activity.cards(db,p.now,**filters)
            assert_read_only(statements)
            lookups=sum("FROM org_projects p WHERE" in q or
                        ("FROM org_cases" in q and "criteria,next_action,status" in q) for q in statements)
            if db.repeatable_snapshot:
                # The Work card independently rechecks its exact project. Count
                # that check separately from the batched project and case pages.
                direct=sum("FROM org_projects p WHERE p.id=%s" in q for q in statements)
                self.assertEqual(direct,sum(item["key"].startswith("work:") for item in items))
                lookups-=direct
            return items,lookups

        self.assertFalse(self.db.repeatable_snapshot)
        expected,writer=read(self.db,limit=200)
        self.assertGreater(writer,30)
        keys={card["key"] for card in expected}
        self.assertIn(f"work:{current}",keys)
        self.assertFalse(keys & {f"work:{retired}",f"project:{hidden}",f"case:{private_case}"})
        member,_=read(self.db,member="auxpow",limit=200)
        search=title_key("cafe\u0301")
        matches,_=read(self.db,search=search,limit=200)
        self.assertGreater(len(matches),30)
        desk=org_worklog.View(self.db,p.now,"owner").read({})
        retained={key:activity.detail(self.db,p.now,key) for key in (f"project:{projects[0]}","case:1",f"work:{current}")}
        p.checkpoint(write=False)
        with store.database(p.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            items,queries=read(db,limit=200)
            self.assertEqual(items,expected)
            self.assertLessEqual(queries,4)  # Two types, at most two selected batches.
            first,queries=read(db,limit=17)
            self.assertEqual(first,expected[:17])
            self.assertLessEqual(queries,4)
            next_page,_=read(db,limit=17,before=(first[-1]["updated"],first[-1]["key"]))
            self.assertEqual(next_page,expected[17:34])
            self.assertEqual(read(db,member="auxpow",limit=200)[0],member)
            self.assertEqual(read(db,search=search,limit=200)[0],matches)
            self.assertEqual(org_worklog.View(db,p.now,"owner").read({}),desk)
            for key,detail in retained.items():
                self.assertEqual(activity.detail(db,p.now,key),detail)
        p.begin()
        p.decide("protocol",projects[-1],lead="auxpow")
        p.checkpoint(write=False)
        with store.database(p.path) as db:
            items,_=read(db,member="auxpow",limit=17)
            self.assertIn(f"project:{projects[-1]}",[card["key"] for card in items])

    def test_history_cursor_and_read_only_snapshot(self):
        self.p.decide("protocol", title="Rollout", lead="auxpow")
        for i in range(28):
            self.p.decide("auxpow", 1, body=f"Milestone {i}")
        self.p.checkpoint(write=False)
        revision=self.p.path.revision()
        with store.database(self.p.path) as db:
            self.db=db
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(self.keys(), ["project:1"])
            entries, cursor = [], 0
            while True:
                detail = self.detail("project:1", cursor)
                entries.extend(detail["events"])
                cursor = detail["before"]
                if not cursor:
                    break
                self.assertEqual(cursor, entries[-1]["id"])
            self.assertEqual([e["id"] for e in entries], list(range(29, 0, -1)))
        self.assertEqual(self.p.path.revision(),revision)

    def test_malformed_and_unknown_keys_do_not_fall_back_to_latest(self):
        self.p.decide("protocol", title="Local only")
        for key in ("project:0", "project:01", "project:2", "job:1", "work:-1",
                    "turn:1", "project:9223372036854775808", "project:1\n", None):
            self.hidden(key)
        for cursor in (-1, True, "1", 2**63):
            with self.assertRaises(store.Conflict):
                self.detail("project:1", cursor)
        for kwargs in (dict(limit=0), dict(limit=True), dict(before=(0,)), dict(before=(-1, "project:1"))):
            with self.assertRaises(store.Conflict):
                self.keys(**kwargs)

    def test_private_simulation_stays_out(self):
        key=historical_work_receipts.seed_project_update(self.db,self.p.person("protocol"),self.p.now,
            dict(action="create",id=0,title="Reading",body="What caught your attention?",
                 status="active",lead_id="auxpow"))
        self.db.execute("INSERT INTO org_reading VALUES(%s,%s)",("auxpow",key))
        with self.assertRaises(store.Conflict):
            activity.member(self.db, "auxpow")
        self.p.work("auxpow")
        self.hidden("project:1")
        # Explicit historical completion receipt, preserving the source mark.
        row=self.db.execute("SELECT * FROM org_projects WHERE id=%s",(key,)).fetchone()
        org_projects._record(self.db,dict(row,lead_id=row["manager_id"],status="paused"),
                             self.p.now+1,None,"reassign","Simulated reading · unsure · Private exercise.",
                             assigned=True,notify_manager=True)
        self.hidden("project:1")
        self.hidden("work:1")




    def test_support_case_shows_only_recorded_outcomes(self):
        org_cases.act(self.db, self.p.now, dict(cases.BRIEF, action="case_create", url=cases.ISSUE))
        org_cases.act(self.db, self.p.now + 1, dict(action="case_update", case_id=1, revision=1,
                                                  operation="wait", note="Waiting for release."))
        self.assertEqual(self.keys("developers"), ["case:1"])
        case = self.detail("case:1")
        self.assertEqual(case["card"]["state"], "waiting_release")
        self.assertFalse(case["card"]["closed"])
        self.assertEqual([e["kind"] for e in case["events"]], ["wait", "create"])
        self.assertEqual([e["actor"] for e in case["events"]], ["owner", "owner"])
        self.assertNotIn("call_budget", str(case))
