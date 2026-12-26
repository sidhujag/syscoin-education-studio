"""Owner Work projection on the native, isolated PostgreSQL test workspace."""

from unittest import TestCase
from unittest.mock import patch

from studio import org_activity, org_cases, org_coordination, org_decisions, org_knowledge
from studio import org_peer_tasks, org_projects, org_store as store, org_team_board, org_worklog
from studio.peer_participation import unknown_progress
from tests import historical_hosted_receipts as archive, test_org_cases as cases
from tests import test_org_projects as projects, test_peer_tasks as tasks
from tests.native_pg_metrics import trace_statements
from tests.test_peer_records import need, recipe


def board(db, now, start=None, **options):
    start = now // store.DAY * store.DAY if start is None else start
    return org_team_board.read(db, now, day_start=start, day_end=start + store.DAY, **options)


def lane(result, name):
    return next(row for row in result["lanes"] if row["id"] == name)


def cards(result):
    return {item["key"]: item for row in result["lanes"] for item in row["items"]}


class PeerBoard(TestCase):
    def setUp(self):
        self.t = t = tasks.Tasks()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.p = t.p
        self.dan, self.bob = t.dan.sync()["actor"], t.bob.sync()["actor"]

    def read(self, **options):
        with store.database(self.p.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            return board(db, self.p.now, **options)

    def one(self, name, state):
        result = self.read()
        self.assertEqual(sum(row["count"] for row in result["lanes"]), 1)
        item, = lane(result, name)["items"]
        self.assertEqual((item["key"], item["state"]), (f"peer:{self.t.key}", state))
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            card = owner.read(dict(item=item["key"]))["card"]
            if item["closed"]:
                self.assertNotIn("work_state", card)
                self.assertNotIn("work_assignees", card)
            else:
                self.assertEqual(card["work_state"], state)
                self.assertEqual(card.get("work_assignees", card["assignees"]), item["assignees"])
        return item

    def test_acceptance_and_joint_progress_are_distinct_and_not_decisions(self):
        t = self.t
        self.assertEqual(self.one("ready", "open")["assignees"], [])
        t.act(t.ada, "offer", t.dan, "Please check both samples.")
        self.assertEqual(self.one("ready", "offered")["assignees"], [])
        t.act(t.dan, "accept")
        item = self.one("ready", "accepted")
        self.assertEqual(item["assignees"], [self.dan])
        self.assertEqual(item["commitments"][0]["progress"], unknown_progress())
        with store.database(self.p.path) as db:
            self.assertEqual(org_worklog.View(db, self.p.now, "owner").card(item["key"])["state"], "working")
        # Updates in the same second as acceptance must be recognized.
        t.act(t.dan, "update", body="Checked one sample.")
        self.assertEqual(self.one("working", "working")["update"], "Checked one sample.")
        report = dict(unknown_progress(), blockers="Missing sample", next_action="Recheck both.",
                      intervention=dict(requested=True, when="Before review."))
        t.dan.task(**t.request(t.dan, "update", body="Waiting for a second sample."), progress=report)
        t.act(t.bob, "volunteer")
        self.p.now += 1
        t.act(t.bob, "update", body="Other component ready.")
        item = self.one("attention", "blocked")
        self.assertCountEqual(item["assignees"], [self.dan, self.bob])
        self.assertEqual((item["blocker"], item["next_action"]), ("Missing sample", "Recheck both."))
        self.assertEqual((item["reporter"], item["reported_at"], item["updated"]),
                         (self.dan, self.p.now - 1, self.p.now))
        by_member = {c["member"]: c for c in item["commitments"]}
        self.assertEqual(by_member[self.dan]["progress"], report)
        self.assertEqual(by_member[self.bob]["body"], "Other component ready.")
        self.assertEqual(self.read()["decisions"]["count"], 0)
        # A plain update preserves the last explicit report. An explicit
        # clearance is different from a field whose value is unknown.
        t.act(t.dan, "update")
        self.one("attention", "blocked")
        t.dan.task(**t.request(t.dan, "update"), progress=dict(report, blockers=""))
        self.assertEqual(self.one("attention", "help_requested")["blocker"], "")
        t.dan.task(**t.request(t.dan, "update"), progress=dict(unknown_progress(), blockers=""))
        self.one("working", "working")
        # Two updates may share a timestamp. The actual receipt order
        # determines whose report is current, regardless of ID ordering.
        people = {self.dan: t.dan, self.bob: t.bob}
        for member in sorted(people):
            t.act(people[member], "update", body="Latest from " + member)
        latest = self.one("working", "working")
        self.assertEqual((latest["reporter"], latest["update"]), (max(people), "Latest from " + max(people)))
        self.p.share(False)
        self.one("attention", "paused")
        self.p.share(True)
        self.one("working", "working")

    def test_current_owner_work_state_tracks_the_board_without_changing_receipts(self):
        from studio.agent_store import digest

        t = self.t
        key = f"peer:{t.key}"

        def check(state):
            with store.database(self.p.path) as db:
                owner = org_worklog.View(db, self.p.now, "owner")
                detail = owner.read(dict(item=key))
                card = detail["card"]
                self.assertEqual(card["work_state"], state)
                self.assertEqual(card["state"], "working")
                self.assertEqual(cards(board(db, self.p.now))[key]["state"], state)
                for filters in ({}, dict(member=self.dan), dict(search="Failed"), dict(search=key)):
                    self.assertEqual(owner.read(filters)["items"], [card])
                # Reconstruct the original link revision from the canonical
                # card and receipt, independent of any UI-only fields.
                raw = {k: v for k, v in card.items() if k not in ("stamp", "work_state")}
                latest = detail["events"][0]["id"]
                self.assertEqual(card["stamp"], digest(["owner", raw, [latest, []]]))
                if state == "paused":
                    with self.assertRaises(store.Conflict):
                        org_worklog.View(db, self.p.now, self.dan)
                else:
                    participant = org_worklog.View(db, self.p.now, self.dan)
                    signed = participant.read(dict(item=key))["card"]
                    self.assertNotIn("work_state", signed)
                    self.assertNotIn("work_assignees", signed)
                    self.assertNotIn("work_state", participant.page()["items"][0])
                return detail

        t.act(t.dan, "volunteer")
        check("accepted")
        report = dict(unknown_progress(), blockers="Waiting for a sample.")
        receipt = t.dan.task(**t.request(t.dan, "update"), progress=report)
        blocked = check("blocked")
        self.assertEqual(blocked["commitments"][0]["progress_source"]["id"], receipt["id"])
        self.p.share(False)
        self.assertEqual(check("paused")["card"]["stamp"], blocked["card"]["stamp"])
        self.p.share(True)
        t.dan.task(**t.request(t.dan, "update"), progress=dict(unknown_progress(), blockers=""))
        check("working")
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="closed")
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            self.assertNotIn("work_state", owner.read(dict(item=key))["card"])
            self.assertNotIn("work_state", owner.read({})["items"][0])

    def test_handoff_submission_revision_approval_and_closure(self):
        t = self.t
        t.act(t.dan, "volunteer")
        t.act(t.dan, "update", body="Old worker progress.")
        t.act(t.dan, "transfer", t.bob)
        pending = self.one("working", "working")
        self.assertEqual(pending["assignees"], [self.dan])
        offer, = [c for c in pending["commitments"] if c["state"] == "offered"]
        self.assertEqual((offer["member"], offer["from_member"]), (self.bob, self.dan))
        t.act(t.bob, "accept")
        accepted = self.one("ready", "accepted")
        self.assertEqual(accepted["assignees"], [self.bob])
        self.assertNotIn("Old worker progress", str(accepted))
        t.act(t.bob, "submit")
        self.assertEqual(self.one("review", "submitted")["reviewer"], "")
        t.act(t.ada, "changes", t.bob, "Check both versions.")
        self.assertEqual(self.one("attention", "changes")["update"], "Check both versions.")
        t.act(t.bob, "submit")
        t.act(t.ada, "approve", t.bob)
        approved = self.one("review", "approved")
        self.assertFalse(approved["closed"])
        self.assertEqual(approved["commitments"][0]["reviewer"], t.ada.sync()["actor"])
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            card, = owner.read(dict(member=self.bob))["items"]
            self.assertEqual((card["assignees"], card["work_assignees"]), ([self.bob], []))
            self.assertEqual(owner.read(dict(item=card["key"]))["card"], card)
            signed = org_worklog.View(db, self.p.now, self.bob).read(dict(item=card["key"]))["card"]
            self.assertEqual(signed["assignees"], [self.bob])
            self.assertNotIn("work_assignees", signed)
        self.p.now += 10
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="closed")
        done = self.one("done", "closed")
        self.assertEqual((done["updated"], done["assignees"]), (self.p.now, [self.bob]))
        self.assertFalse(cards(self.read(start=self.p.now - store.DAY)))
        self.assertIn(done["key"], cards(self.read(start=self.p.now)))
        with self.p.db() as db:
            db.execute("UPDATE org_members SET role='New role' WHERE id=%s", (self.bob,))
        self.assertFalse(cards(self.read()))

    def test_withdrawn_delivery_and_unapproved_or_duplicate_closures_never_count_as_done(self):
        t = self.t
        output = t.post(t.dan, recipe(t.key))
        t.act(t.ada, "approve", t.dan)
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="closed")
        self.one("done", "closed")
        t.dan.withdraw(output, grant=t.dan.sync()["grant"], operation="withdraw")
        self.assertFalse(cards(self.read()))
        t.key = t.post(t.bob, need())
        t.act(t.ada, "duplicate")
        self.assertFalse(cards(self.read()))
        with store.database(self.p.path) as db:
            card = org_worklog.View(db, self.p.now, "owner").read(dict(item=f"peer:{t.key}"))["card"]
            self.assertEqual(card["state"], "duplicate")
            self.assertNotIn("work_state", card)
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="duplicate")
        t.key = t.post(t.bob, need())
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="unfilled")
        self.assertFalse(cards(self.read()))

    def test_reservation_expires_without_retaining_its_owner_or_progress(self):
        t = self.t
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="retire")
        t.key = t.post(t.bob, need(exclusive=True))
        t.dan.claim(t.key, grant=t.dan.sync()["grant"], operation="claim", seconds=10)
        self.assertEqual(self.one("ready", "claimed")["assignees"], [self.dan])
        t.act(t.dan, "volunteer")
        t.act(t.dan, "update", body="First reservation only.")
        self.one("working", "working")
        self.p.now += 10
        item = self.one("ready", "open")
        self.assertEqual((item["assignees"], item["commitments"]), ([], []))
        self.assertNotIn("First reservation", str(item))

    def test_peer_pages_are_bound_to_the_day_lane_and_current_grant(self):
        t = self.t
        keys = {t.key, *(t.post(t.bob, need()) for _ in range(5))}
        before = lane(self.read(), "ready")["before"]
        for change in (dict(start=self.p.now + store.DAY), dict(lane="working"), dict(before=before+"x"),
                       dict(lane="decisions"), dict(lane="missing"), dict(before=""), dict(lane="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.read(**{**dict(lane="ready", before=before), **change})
        self.p.share(False)
        self.p.share(True)
        with self.assertRaises(ValueError):
            self.read(lane="ready", before=before)
        # Exclude the older closed roots before projecting branches.
        self.p.now += store.DAY
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="history")
        self.p.now += store.DAY
        revision = self.p.path.revision()
        with patch.object(org_peer_tasks, "_project", wraps=org_peer_tasks._project) as projected:
            with patch.object(org_worklog.View, "detail", side_effect=AssertionError("No task detail fan-out")):
                page = self.read()
        self.assertEqual({c.args[1]["id"] for c in projected.call_args_list}, keys - {t.key})
        more = self.read(lane="ready", before=lane(page, "ready")["before"])
        self.assertEqual(lane(more, "ready")["count"], 5)
        self.assertEqual({*cards(page), *cards(more)}, {f"peer:{ref}" for ref in keys - {t.key}})
        self.assertEqual(self.p.path.revision(), revision)


class Assignments(TestCase):
    def setUp(self):
        self.p = p = projects.OrganizationProjects()
        self.addCleanup(p.doCleanups)
        p.setUp()

    def test_project_progress_visibility_and_same_time_pages(self):
        p = self.p
        p.decide("protocol", title="Release guide", lead="auxpow", status="active")
        p.decide("protocol", 1, body="Waiting on a sample.", status="blocked")
        p.decide("auxpow", 1, body="One sample checked.")
        item, = lane(board(p.db, p.now), "attention")["items"]
        self.assertEqual((item["blocker"], item["update"]), ("Waiting on a sample.", "One sample checked."))
        detail = org_worklog.View(p.db, p.now, "owner").read(dict(item=item["key"]))["card"]
        self.assertEqual(detail["state"], item["state"])
        self.assertNotIn("work_state", detail)
        p.decide("protocol", 1, status="paused")
        self.assertEqual(cards(board(p.db, p.now))["project:1"]["state"], "paused")
        p.decide("protocol", 1, lead="zk-research", status="active")
        self.assertEqual(cards(board(p.db, p.now))["project:1"]["assignees"], ["zk-research"])
        with trace_statements() as baseline:
            board(p.db, p.now)
        for index in range(35):
            org_projects.apply(p.db, p.person("protocol"), p.now,
                dict(action="create", id=0, title=f"Guide {index}", body="Private initial brief.",
                     status="active", lead_id="zk-research"))
        p.checkpoint(write=False)
        with store.database(p.path) as db, patch.object(org_activity, "card", side_effect=AssertionError("No fan-out")):
            with trace_statements() as measured:
                page = board(db, p.now)
            self.assertLessEqual(len(measured), len(baseline) + 1)
            self.assertNotIn("Private initial brief", str(page))
            keys = []
            for size in (3, 12, 12, 9):
                group = lane(page, "working")
                self.assertEqual((group["count"], len(group["items"])), (36, size))
                keys.extend(item["key"] for item in group["items"])
                if group["before"]:
                    page = board(db, p.now, lane="working", before=group["before"])
            self.assertEqual(keys, sorted({f"project:{i}" for i in range(1, 37)}, reverse=True))
            self.assertFalse(group["before"])

    def test_project_evidence_is_not_another_task_or_a_private_draft(self):
        p = self.p
        store.event(p.db, p.now, "owner", "message", "Re: project", "Message only.", peer="auxpow")
        work = p.work("auxpow")
        self.assertFalse(cards(board(p.db, p.now)))
        p.decide("protocol", title="Package review", lead="auxpow", status="active")
        p.decide("auxpow", 1, work=work)
        p.decide("protocol", 1, status="done", body="Reviewed both samples.")
        result = board(p.db, p.now)
        item, = lane(result, "done")["items"]
        self.assertEqual((item["key"], item["state"]), ("project:1", "done"))
        self.assertEqual(sum(row["count"] for row in result["lanes"]), 1)
        self.assertNotIn("Private implementation", str(result))
        self.assertNotIn("Message only", str(result))
        self.assertFalse(cards(board(p.db, p.now, p.now - store.DAY)))
        p.db.execute("INSERT INTO org_simulated_work VALUES(%s)", (work,))
        self.assertFalse(cards(board(p.db, p.now)))

    def test_workflow_changes_pending_reviewer_without_duplicating_handoffs(self):
        p = self.p
        key = archive.brief(p.db, p.now, dict(track="joint", title="Rollout", body="Two stages."))["project_id"]

        def advance(actor, lead="", status="", work=None):
            p.now += 1
            row = org_coordination.brief(p.db, key)
            context = dict(studio=dict(briefs=[dict(project_id=key, revision=row["revision"])]),
                           my_work=dict(also_attached=[dict(id=i) for i in org_coordination.work_refs(row)]))
            org_projects.apply(p.db, p.person(actor), p.now, dict(action="update", id=key, title="",
                body="Follow the approved scope.", lead_id=lead, status=status), work, context=context)

        for sector in ("engineering", "marketing"):
            advance("coordinator", sector, "active")
            advance(sector, work=p.work(sector))
            item, = lane(board(p.db, p.now), "review")["items"]
            self.assertEqual((item["reviewer"], item["assignees"]), ("coordinator", [sector]))
        advance("coordinator", status="done")
        item, = lane(board(p.db, p.now), "review")["items"]
        self.assertEqual((item["reviewer"], item["closed"]), ("owner", False))
        row = org_coordination.brief(p.db, key)
        p.now += 1
        org_coordination.owner_review(p.db, p.now, dict(project_id=key, revision=row["revision"], decision="accept"))
        item, = lane(board(p.db, p.now), "done")["items"]
        self.assertEqual((item["updated"], item["state"]), (p.now, "accepted"))
        p.work("engineering", previous=row["engineering_work"])
        self.assertFalse(cards(board(p.db, p.now)))

    def test_case_owner_decision_and_suppressed_project_are_separate(self):
        p = self.p
        org_cases.act(p.db, p.now, dict(cases.BRIEF, action="case_create", url=cases.ISSUE))
        org_cases.act(p.db, p.now+1, dict(action="case_update", case_id=1, revision=1,
                                          operation="wait", note="Waiting for release."))
        direct = store.event(p.db, p.now, "engineering", "owner", "Private choice", "Proceed?", attention=True)
        archive.direct(p.db, p.now, direct)
        store.event(p.db, p.now, "engineering", "progress", "Nondecision", "FYI", attention=True)
        store.event(p.db, p.now, "engineering", "owner", "Not yet routed", "Question", attention=True)
        key = p.decide("protocol", title="Simulated reading", lead="auxpow", status="active")
        p.db.execute("INSERT INTO org_reading VALUES(%s,%s)", ("auxpow", key))
        result = board(p.db, p.now)
        item, = lane(result, "attention")["items"]
        self.assertEqual((item["key"], item["next_action"]), ("case:1", cases.BRIEF["next_action"]))
        self.assertEqual(list(cards(result)), ["case:1"])
        self.assertEqual(result["decisions"]["count"], 1)
        question, = result["decisions"]["items"]
        self.assertEqual((question["id"], question["question"]), (direct, "Proceed?"))
        org_decisions.owner_answer(p.db, p.now, dict(event_id=direct, revision=direct,
            member_id="engineering", work_id=0, work_version=0, body="Wait."))
        self.assertFalse(board(p.db, p.now)["decisions"]["count"])
        org_cases.act(p.db, p.now+1, dict(action="case_update", case_id=1, revision=2,
                                          operation="decision", note="Approve the response plan?"))
        result = board(p.db, p.now+1)
        item, = lane(result, "attention")["items"]
        self.assertEqual((item["state"], item["blocker"]), ("needs_decision", "Approve the response plan?"))
        self.assertFalse(result["decisions"]["count"])
        owner = org_worklog.View(p.db, p.now+1, "owner")
        detail = owner.read(dict(item=item["key"]))["card"]
        self.assertEqual(detail["work_state"], item["state"])
        self.assertEqual(detail["state"], "waiting_release")
        self.assertEqual(owner.read({})["items"], [detail])
        self.assertNotIn(item["blocker"], str(detail))
        p.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",
                     (p.now+1, cases.BRIEF["lead_id"]))
        current = cards(board(p.db, p.now+1))[item["key"]]
        self.assertEqual((current["state"], current["assignees"]), ("needs_assignment", []))
        owner = org_worklog.View(p.db, p.now+1, "owner")
        filtered, = owner.read(dict(search=cases.BRIEF["title"]))["items"]
        self.assertEqual(filtered["work_state"], current["state"])
        self.assertEqual((filtered["work_assignees"], filtered["assignees"]), ([], [cases.BRIEF["lead_id"]]))
        self.assertEqual(filtered["stamp"], detail["stamp"])


class RetainedAssignments(TestCase):
    def test_current_project_fields_and_pending_review_recheck_exact_sources(self):
        from tests import test_org_project_sources as sources
        f = sources.ProjectSources()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.project(sources.create())
        f.review(sources.update(sources.QUOTE, status="blocked", title=sources.FACT))
        with store.database(f.f.path, write=True) as db:
            db.execute("UPDATE org_quality SET status='pending', reviewed=NULL")
        with store.database(f.f.path) as db:
            result = board(db, f.f.now)
            review, = lane(result, "review")["items"]
            self.assertEqual((review["key"], review["reviewer"]), ("session:1", f.boss))
            item, = lane(result, "attention")["items"]
            self.assertEqual((item["title"], item["blocker"]), (sources.FACT, sources.QUOTE))
        f.t.withdraw(f.source)
        with store.database(f.f.path) as db:
            result = board(db, f.f.now)
            self.assertNotIn(sources.FACT, str(result))
            self.assertEqual(list(cards(result)), ["project:1"])
            item, = lane(result, "attention")["items"]
            self.assertEqual((item["title"], item["blocker"], item["update"]), ("Project #1", "", ""))

    def test_cancelled_failed_and_withdrawn_sessions_are_not_successes(self):
        from tests import historical_session_fixture as sessions, seeded_roster
        now = 1_800_000_000
        path = seeded_roster.init(self, now)
        with store.database(path, write=True) as db:
            for state in ("completed", "failed", "cancelled", "rejected", "allowance", "limit"):
                key, note = sessions.seed_completed(db, now, "auxpow", "Private result", title=state)
                db.execute("UPDATE org_sessions SET state=%s WHERE id=%s", (state, key))
                if state == "completed":
                    completed = note
        with store.database(path) as db:
            result = board(db, now)
            self.assertEqual(list(cards(result)), ["session:1"])
            self.assertNotIn("Private result", str(result))
        with store.database(path, write=True) as db:
            org_knowledge.withdraw(db, completed, now=now + 1)
        with store.database(path) as db:
            self.assertFalse(cards(board(db, now+1)))

    def test_research_scope_only_survives_current_source_access(self):
        from tests import seeded_roster, test_org_quality as quality
        from studio import org_research
        now = quality.NOW
        path = seeded_roster.init(self, now)
        with store.database(path, write=True) as db:
            actor = store.member(db, quality.AUTHOR)
            source = store.remember(db, now, "owner", "personal", actor,
                                    "note", "Source", "Private experiment.", "Owner")
            org_research._create(db, now, actor, "Review samples", quality.BRIEF, quality.CRITERION,
                                 ["Red", "Blue", "Green", "Amber"], notes=[source], rule=None)
        with store.database(path) as db:
            result = board(db, now)
            item, = lane(result, "ready")["items"]
            self.assertEqual(item["key"], "research:1")
            self.assertNotIn("Private experiment", str(result))
            self.assertEqual(org_activity.detail(db, now, item["key"])["card"]["title"], item["title"])
        with store.database(path, write=True) as db:
            org_knowledge.withdraw(db, source, now=now+1)
        with store.database(path) as db:
            self.assertFalse(cards(board(db, now+1)))

    def test_historical_patch_needs_current_registration_and_approval(self):
        from tests import historical_engineering_fixture as jobs
        f = jobs.PriorEngineering()
        self.addCleanup(f.doCleanups)
        f.setUp()
        for i, state in enumerate(("accepted", "failed", "cancelled", "ready", "working"), 1):
            f.job(i, state=state)
        with store.database(f.path) as db:
            result = board(db, f.now)
            self.assertEqual(list(cards(result)), ["job:1"])
            self.assertNotIn(jobs.PATCH, str(result))
        with patch.dict("os.environ", CLOUD_REPOSITORIES=""), store.database(f.path) as db:
            self.assertFalse(cards(board(db, f.now)))
