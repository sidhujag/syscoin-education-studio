"""Owner Work projection on the native, isolated PostgreSQL test workspace."""

from collections import Counter
from unittest import TestCase
from unittest.mock import patch

from studio import org_activity, org_cases, org_coordination, org_decisions, org_knowledge
from studio import org_peer_access, org_peers, org_tool_review
from studio import org_peer_tasks, org_projects, org_store as store, org_team_board, org_worklog
from studio.peer_participation import unknown_progress
from tests import historical_hosted_receipts as archive, test_org_cases as cases
from tests import test_org_projects as projects, test_peer_tasks as tasks
from tests.native_pg_metrics import trace_statements
from tests.borrowed_fixture import setup_fixture
from tests.independent_fixtures import current, place
from tests.test_agent_peer_tools import echo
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
        self.t = t = setup_fixture(self, tasks.Tasks())
        self.p = t.p
        self.dan, self.bob = t.dan.sync()["actor"], t.bob.sync()["actor"]

    def read(self, **options):
        with store.database(self.p.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            return board(db, self.p.now, **options)

    def test_repeated_tool_authors_share_only_one_board_snapshot(self):
        t, p = self.t, self.p
        cam, ada = t.cam.sync()["actor"], t.ada.sync()["actor"]
        roots, authors = [], {}

        def submit(client, title):
            root = t.post(t.ada, dict(need(), title=title))
            roots.append(root)
            item = t.post(client, dict(recipe(root), format="tool", artifact=echo()))
            authors[item] = client.sync()["actor"]
            return item

        for name, client in (("Dan", t.dan), ("Bob", t.bob)):
            for index in range(2):
                submit(client, f"{name} tool {index}")

        def read(db, *, snapshot):
            level = db.execute("SHOW transaction_isolation").fetchone()[0]
            self.assertEqual(level, "repeatable read" if snapshot else "read committed")
            scope = org_peer_access.Scope(db, p.now, "owner", owner=True, read_only=not db.write)
            with patch.object(org_tool_review, "path", wraps=org_tool_review.path) as paths:
                projection = org_peers.Board(scope, opportunities=roots, task_order=True)
            calls = Counter(call.args[1] for call in paths.call_args_list)
            expected = Counter(set(authors.values()) if snapshot else authors.values())
            self.assertEqual(calls, expected)
            return {key: projection.records[key] for key in authors if key in projection.records}

        with store.database(p.path) as db:
            first = read(db, snapshot=True)
            # A second board, even on this same connection, resolves its own routes.
            self.assertEqual(read(db, snapshot=True), first)
        self.assertEqual(set(first), set(authors))
        for key, actor in authors.items():
            self.assertEqual(first[key]["state"], "pending")
            self.assertEqual(first[key]["review"]["awaiting"], cam if actor == self.dan else ada)
        with p.path.pool.portal_read(), store.database(p.path) as db:
            self.assertEqual(read(db, snapshot=True), first)
        with p.db() as db:
            self.assertEqual(read(db, snapshot=False), first)
        with store.database(p.path, current_media=True) as db:
            self.assertEqual(read(db, snapshot=False), first)
        with p.path.pool.connection() as pg:
            pg.execute("SELECT 1")
            with store.database(p.path) as db:
                self.assertEqual(read(db, snapshot=False), first)

        # A genuine reporting change invalidates the old requests. Only a
        # fresh submission can offer the new manager a review.
        chart = t.aster.placements()
        plan = current(chart["packet"])
        plan["Dan"] = place(plan["Dan"]["application"], plan["Ada"]["application"],
                            "engineering", role="Writer")
        t.aster.place(chart, dict(placements=list(plan.values())), operation="change-review-line")
        new = submit(t.dan, "New reporting line")
        with store.database(p.path) as db:
            moved = read(db, snapshot=True)
        self.assertEqual(moved[new]["review"]["awaiting"], ada)
        for key, original in first.items():
            if authors[key] == self.bob:
                self.assertEqual(moved[key], original)
            elif key in moved:
                self.assertEqual(moved[key]["state"], "held")
                self.assertFalse(moved[key].get("review"))

    def one(self, name, state):
        result = self.read()
        self.assertEqual(sum(row["count"] for row in result["lanes"]), 1)
        item, = lane(result, name)["items"]
        self.assertEqual((item["key"], item["state"]), (f"peer:{self.t.key}", state))
        self.assertNotIn("commitments", item)
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            card = owner.read(dict(item=item["key"]))["card"]
            if item["closed"]:
                self.assertNotIn("work_state", card)
            else:
                self.assertEqual(card["work_state"], state)
            current = card.get("work_assignees", card["assignees"])
            self.assertEqual((item["assignees"], item["assignee_count"]), (current[:2], len(current)))
        return item

    def commitments(self):
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            return owner.read(dict(item=f"peer:{self.t.key}"))["commitments"]

    def test_earlier_volunteer_can_supply_the_current_blocker_or_help(self):
        t = self.t
        blocked = dict(unknown_progress(), blockers="Waiting for build")
        help_needed = dict(unknown_progress(), intervention=dict(requested=True, when="By noon"))
        t.dan.task(**t.request(t.dan, "volunteer"), progress=blocked)
        t.bob.task(**t.request(t.bob, "volunteer"), progress=help_needed)
        t.act(t.cam, "volunteer")
        t.act(t.ada, "volunteer")
        item = self.one("attention", "blocked")
        self.assertEqual((item["reporter"], item["blocker"]), (self.dan, "Waiting for build"))
        t.act(t.dan, "decline")
        t.act(t.dan, "volunteer")
        t.act(t.dan, "update")
        item = self.one("attention", "help_requested")
        self.assertEqual((item["reporter"], item["help_when"]), (self.bob, "By noon"))

    def test_compact_ownership_and_actual_report_clock_with_one_timeline_merge(self):
        t = self.t
        people = {client.sync()["actor"]: client for client in (t.dan, t.cam, t.bob, t.ada)}
        actor = max(people)
        for client in people.values():
            t.act(client, "volunteer", body="Read this only in Work.")
        first = self.p.now
        progress = dict(unknown_progress(), next_action="Review the second sample.")
        people[actor].task(**t.request(people[actor], "update"), progress=progress)
        self.p.now += 90
        t.act(people[actor], "update", body="A new report since the structured step.")
        with patch.object(org_peer_tasks, "_timeline", wraps=org_peer_tasks._timeline) as merged:
            result = self.read()
        item, = lane(result, "working")["items"]
        self.assertEqual(merged.call_count, 1)
        self.assertEqual((item["assignees"], item["assignee_count"]), (sorted(people)[:2], 4))
        self.assertEqual(item["department_count"], 2)
        self.assertNotIn(actor, item["assignees"])
        self.assertEqual((item["reporter"], item["reported_at"]), (actor, first + 90))
        self.assertEqual(item["update"], "A new report since the structured step.")
        self.assertEqual(item["next_action"], progress["next_action"])
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            detail = owner.read(dict(item=item["key"]))
            current = detail["current"]
            self.assertEqual((current["reporter"], current["update"], current["event"]),
                             (actor, item["update"], detail["events"][0]["id"]))
            older = owner.read(dict(item=item["key"], before=current["event"]))
            self.assertEqual(older["current"], current)
            self.assertNotIn("current", owner.read({})["items"][0])
            reader = org_worklog.View(db, self.p.now, self.dan)
            self.assertNotIn("current", reader.read(dict(item=item["key"])))
        self.assertNotIn("commitments", item)
        self.assertNotIn("Read this only in Work.", str(result))
        self.assertEqual(set(result["names"]), {actor, *item["assignees"], item["creator"], item["supervisor"]})
        self.assertEqual({c["member"] for c in self.commitments()}, set(people))

    def test_acceptance_and_joint_progress_are_distinct_and_not_decisions(self):
        t = self.t
        self.assertEqual(self.one("ready", "open")["assignees"], [])
        t.act(t.ada, "offer", t.dan, "Please check both samples.")
        self.assertEqual(self.one("ready", "offered")["assignees"], [])
        t.act(t.dan, "accept")
        item = self.one("ready", "accepted")
        self.assertEqual(item["assignees"], [self.dan])
        self.assertEqual(self.commitments()[0]["progress"], unknown_progress())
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
        self.assertEqual((item["help_requested"], item["help_when"]), (True, "Before review."))
        self.assertNotIn("Other component ready.", str(item))
        by_member = {c["member"]: c for c in self.commitments()}
        self.assertEqual(by_member[self.dan]["progress"], report)
        self.assertEqual(by_member[self.bob]["body"], "Other component ready.")
        self.assertEqual(self.read()["decisions"]["count"], 0)
        # A plain update preserves the last explicit report. An explicit
        # clearance is different from a field whose value is unknown.
        t.act(t.dan, "update")
        self.assertEqual(self.one("attention", "blocked")["reported_at"], self.p.now - 1)
        t.dan.task(**t.request(t.dan, "update"), progress=dict(report, blockers=""))
        self.p.now += 1
        t.act(t.dan, "update")
        help_item = self.one("attention", "help_requested")
        self.assertEqual((help_item["blocker"], help_item["help_when"], help_item["reported_at"]),
                         ("", "Before review.", self.p.now - 1))
        t.dan.task(**t.request(t.dan, "update"), progress=dict(unknown_progress(), blockers=""))
        self.assertFalse(self.one("working", "working")["help_requested"])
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

    def test_question_keeps_its_own_author_and_time_after_another_offer(self):
        t = self.t
        t.act(t.ada, "question", body="Which architecture failed?")
        self.p.now += 60
        t.act(t.aster, "offer", t.dan)
        item = self.one("attention", "question")
        self.assertEqual((item["reporter"], item["reported_at"], item["updated"]),
                         (t.ada.sync()["actor"], self.p.now - 60, self.p.now))
        self.assertEqual(item["update"], "Which architecture failed?")
        with store.database(self.p.path) as db:
            detail = org_worklog.View(db, self.p.now, "owner").read(dict(item=item["key"], before=1))
            self.assertFalse(detail["events"])
            self.assertEqual(detail["current"], {k:item[k] for k in ("reporter", "reported_at", "update")})
            self.assertIn(item["reporter"], detail["names"])
        self.assertEqual(item["assignee_count"], 0)

    def test_delayed_same_second_release_uses_publication_order(self):
        from studio import agent_wasm
        from tests import peer_reviews
        from tests.test_agent_tools import copy_tool
        from tests.test_peer_records import records

        t = self.t
        tool = copy_tool()
        tool.pop("tests")
        tool.update(abi=agent_wasm.ABI, runtime="wasmtime==" + agent_wasm.ENGINE)
        candidate = t.post(t.dan, dict(recipe(t.key), format="tool", artifact=tool))
        t.act(t.bob, "volunteer")
        t.act(t.bob, "submit")
        self.assertEqual(self.one("review", "submitted")["reporter"], self.bob)
        for i, (reviewer, action) in enumerate(((t.cam, "evaluate"), (t.cam, "approve"), (t.aster, "approve"))):
            page = reviewer.sync()
            fields = dict(cases=peer_reviews.COPY) if action == "evaluate" else {}
            reviewer.review_tool(records(page)[candidate], grant=page["grant"], operation=f"release-{i}",
                                 decision=action, reason="Verified independently.", **fields)
        item = self.one("review", "submitted")
        self.assertEqual((item["reporter"], item["reported_at"]), (self.dan, self.p.now))
        self.assertNotIn("task_steps", str(self.commitments()))

    def test_reopened_review_restores_the_contributors_original_submission(self):
        t = self.t
        t.act(t.dan, "volunteer")
        t.act(t.dan, "submit", body="Verified the missing package.")
        submitted = t.worker(t.dan)
        self.p.now += 10
        t.act(t.ada, "approve", t.dan)
        self.assertEqual(t.worker(t.dan)["at"], self.p.now)
        self.p.now += 10
        t.act(t.ada, "revise", body="Specify the target version.")
        self.p.now += 10
        t.act(t.bob, "answer", body="Build 311.")

        self.assertEqual(t.worker(t.dan), submitted)
        item = self.one("review", "submitted")
        self.assertEqual((item["reporter"], item["reported_at"], item["update"], item["updated"]),
                         (self.dan, submitted["at"], submitted["body"], self.p.now))
        with store.database(self.p.path) as db:
            headline = org_worklog.headlines(db, self.p.now)[self.dan]
            self.assertEqual((headline["state"], headline["at"]), ("submitted", submitted["at"]))

    def test_invalidated_approval_cannot_reorder_same_second_submissions(self):
        t = self.t
        output = t.post(t.dan, recipe(t.key))
        t.act(t.bob, "volunteer")
        t.act(t.bob, "submit", body="A later result.")
        t.act(t.ada, "approve", t.dan)
        t.act(t.aster, "duplicate")
        t.act(t.ada, "useful")

        item = self.one("review", "submitted")
        self.assertEqual((item["reporter"], item["update"]), (self.bob, "A later result."))
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            self.assertEqual(owner.board.task_receipts[t.key, self.dan], ("output", output))
        t.act(t.aster, "approve", t.dan)
        self.assertEqual(t.worker(t.dan)["state"], "approved")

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

    def test_owner_headlines_keep_personal_receipts_and_show_current_work(self):
        from tests.test_peer_records import evidence

        t = self.t

        def check(lane, state, dan, bob=None):
            # one() checks the Team board and the owner's full Work card.
            item = self.one(lane, state)
            with store.database(self.p.path) as db:
                rows = org_worklog.headlines(db, self.p.now)
            for member, receipt in ((self.dan, dan), (self.bob, bob)):
                if receipt is None:
                    self.assertNotIn(member, rows)
                    continue
                row = rows[member]
                active = receipt != "approved"
                self.assertEqual((row["key"], row["state"], row["active"]), (item["key"], receipt, active))
                if active:
                    self.assertEqual(row["work_state"], item["state"])

        t.act(t.ada, "offer", t.dan)
        t.act(t.dan, "accept")
        check("ready", "accepted", "working")
        t.act(t.dan, "update", body="Checked the first sample.")
        check("working", "working", "working")
        report = dict(unknown_progress(), blockers="Missing the second sample.")
        t.dan.task(**t.request(t.dan, "update"), progress=report)
        t.act(t.bob, "volunteer")
        t.act(t.bob, "submit")
        check("attention", "blocked", "working", "submitted")
        t.dan.task(**t.request(t.dan, "update"), progress=dict(report, blockers=""))
        check("review", "submitted", "working", "submitted")
        t.act(t.ada, "changes", t.bob, "Include the second version.")
        check("attention", "changes", "working", "changes")
        t.act(t.bob, "submit")
        t.act(t.ada, "approve", t.bob)
        check("working", "working", "working", "approved")

        self.p.now += 1
        output = t.post(t.dan, recipe(t.key))
        t.post(t.bob, evidence(output, "fail", "Another runner"))
        check("attention", "contested", "submitted", "approved")
        with store.database(self.p.path) as db:
            member = org_worklog.View(db, self.p.now, self.dan)
            self.assertNotIn("work_state", member.read(dict(item=f"peer:{t.key}"))["card"])

    def test_handoff_submission_revision_approval_and_closure(self):
        t = self.t
        t.act(t.dan, "volunteer")
        t.act(t.dan, "update", body="Old worker progress.")
        t.act(t.dan, "transfer", t.bob)
        pending = self.one("working", "working")
        self.assertEqual(pending["assignees"], [self.dan])
        offer, = [c for c in self.commitments() if c["state"] == "offered"]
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
        approved_part, = [c for c in self.commitments() if c["state"] == "approved"]
        self.assertEqual(approved_part["reviewer"], t.ada.sync()["actor"])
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

    def test_closed_delivery_credits_only_approved_contributors_without_losing_participation(self):
        from studio.agent_store import digest

        t = self.t
        t.act(t.dan, "volunteer")
        t.act(t.bob, "volunteer")
        t.act(t.dan, "submit")
        receipt = t.act(t.ada, "approve", t.dan)
        t.bob.close(t.key, grant=t.bob.sync()["grant"], operation="finished")
        item = self.one("done", "closed")
        self.assertEqual(item["assignees"], [self.dan])
        with store.database(self.p.path) as db:
            owner = org_worklog.View(db, self.p.now, "owner")
            detail = owner.read(dict(item=item["key"]))
            card = detail["card"]
            self.assertTrue(card["closed"])
            self.assertEqual(card["work_assignees"], [self.dan])
            self.assertCountEqual(card["assignees"], [self.dan, self.bob])
            self.assertEqual(owner.read(dict(member=self.bob))["items"], [card])
            self.assertEqual({c["member"]: c["state"] for c in detail["commitments"]},
                             {self.dan: "approved", self.bob: "working"})
            original = {k: v for k, v in card.items() if k not in ("stamp", "work_assignees")}
            self.assertEqual(card["stamp"], digest(["owner", original, [receipt["id"], []]]))
            participant = org_worklog.View(db, self.p.now, self.bob).read(dict(item=item["key"]))["card"]
            self.assertEqual(participant["assignees"], card["assignees"])
            self.assertNotIn("work_assignees", participant)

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
        self.assertEqual((item["assignees"], item["assignee_count"]), ([], 0))
        self.assertFalse(self.commitments())
        self.assertNotIn("First reservation", str(item))
        with store.database(self.p.path) as db:
            self.assertNotIn("current", org_worklog.View(db, self.p.now, "owner").read(dict(item=item["key"])))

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
        self.p = setup_fixture(self, projects.OrganizationProjects())

    def test_project_progress_visibility_and_same_time_pages(self):
        p = self.p
        p.decide("protocol", title="Release guide", lead="auxpow", status="active")
        p.decide("protocol", 1, body="Waiting on a sample.", status="blocked")
        p.decide("auxpow", 1, body="One sample checked.")
        item, = lane(board(p.db, p.now), "attention")["items"]
        self.assertEqual((item["blocker"], item["update"]), ("Waiting on a sample.", "One sample checked."))
        self.assertEqual((item["reporter"], item["reported_at"], item["updated"]),
                         ("protocol", p.now - 1, p.now))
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

    def test_each_lane_continues_the_same_project_and_case_set(self):
        p = self.p
        expected = {name: set() for name in ("ready", "working", "attention", "review", "done")}
        for i in range(4):
            for state, name in (("proposed", "ready"), ("active", "working"), ("blocked", "attention"),
                                ("done", "done")):
                work = p.work("protocol") if state == "done" else None
                key = p.decide("protocol", title=f"{state} {i}", status=state, work=work)
                expected[name].add(f"project:{key}")
            for slot, name in enumerate(("ready", "attention", "review", "done")):
                url = f"{cases.ISSUE}{i}{slot}"
                data = dict(cases.BRIEF, action="case_create", url=url, due_at=p.now+store.DAY)
                key = org_cases.act(p.db, p.now, data)["case_id"]
                expected[name].add(f"case:{key}")
                if name == "ready":
                    continue
                update = dict(action="case_update", case_id=key, revision=1)
                if name == "attention":
                    org_cases.act(p.db, p.now, dict(update, operation="wait", note="Waiting for release."))
                else:
                    org_cases.act(p.db, p.now, dict(update, operation="draft", draft=cases.ANSWER,
                                                   evidence=cases.EVIDENCE))
                    if name == "done":
                        org_cases.act(p.db, p.now, dict(update, revision=2, operation="verify", approved=True,
                            url=url, reply_url=f"{url}#issuecomment-{i+100}", observed=cases.ANSWER))
        overview = board(p.db, p.now)
        for name, keys in expected.items():
            first = lane(overview, name)
            self.assertEqual(first["count"], len(keys), name)
            tail = lane(board(p.db, p.now, lane=name, before=first["before"]), name)
            self.assertEqual((tail["count"], tail["offset"], tail["before"]), (len(keys), 3, ""))
            self.assertCountEqual([c["key"] for c in first["items"] + tail["items"]], keys)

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

    def test_reassignment_preserves_the_current_blocker_and_its_original_author(self):
        p = self.p
        p.decide("protocol", title="Open issue", lead="auxpow", status="blocked", body="Sample unavailable.")
        reported = p.now
        successor = p.depart("auxpow", replace=True)
        manager = p.depart("protocol", replace=False)
        item, = lane(board(p.db, p.now), "attention")["items"]
        self.assertEqual((item["assignees"], item["assignee_count"], item["supervisor"]), ([successor], 1, manager))
        self.assertEqual((item["blocker"], item["reporter"], item["reported_at"], item["updated"]),
                         ("Sample unavailable.", "protocol", reported, p.now))
        self.assertFalse(item["update"])

        owner = org_worklog.View(p.db, p.now, "owner")
        detail = owner.read(dict(item=item["key"], before=1))
        self.assertEqual(detail["current"], dict(blocker="Sample unavailable.", reporter="protocol",
                                                 reported_at=reported))
        self.assertIn("protocol", detail["names"])

    def test_returned_project_shows_owner_feedback_on_the_current_plan(self):
        p = self.p
        key = archive.brief(p.db, p.now, dict(track="joint", title="Revision", body="Test the brief."))["project_id"]
        revision = org_coordination.brief(p.db, key)["revision"]
        p.now += 1
        org_coordination.owner_review(p.db, p.now, dict(project_id=key, revision=revision,
                                                       decision="return", body="Check both versions."))
        item, = lane(board(p.db, p.now), "ready")["items"]
        self.assertEqual((item["state"], item["reporter"], item["reported_at"], item["update"]),
                         ("plan", "owner", p.now, "Check both versions."))
        detail = org_activity.detail(p.db, p.now, item["key"])
        self.assertEqual(item["reporter"], detail["events"][0]["actor"])
        self.assertEqual(item["assignees"], detail["card"]["assignees"])
        current = org_worklog.View(p.db, p.now, "owner").read(dict(item=item["key"], before=1))["current"]
        self.assertEqual((current["reporter"], current["update"]), ("owner", "Check both versions."))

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
            reader = org_worklog.View(p.db, p.now, "owner")
            self.assertEqual(reader.read(dict(item=item["key"]))["current"], dict(reviewer="coordinator"))
        advance("coordinator", status="done")
        item, = lane(board(p.db, p.now), "review")["items"]
        self.assertEqual((item["reviewer"], item["closed"]), ("owner", False))
        reader = org_worklog.View(p.db, p.now, "owner")
        self.assertEqual(reader.read(dict(item=item["key"]))["current"], dict(reviewer="owner"))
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
        org_cases.act(p.db, p.now+2, dict(action="case_update", case_id=1, revision=3, operation="evidence",
                                          note="New evidence.", evidence=cases.EVIDENCE))
        pending = cards(board(p.db, p.now+2))[item["key"]]
        self.assertEqual((pending["reported_at"], pending["updated"]), (p.now+1, p.now+2))
        reader = org_worklog.View(p.db, p.now+2, "owner")
        latest = reader.read(dict(item=item["key"], before=1))
        self.assertEqual(latest["current"], dict(blocker="Approve the response plan?",
                                                 next_action=cases.BRIEF["next_action"], reported_at=p.now+1))
        self.assertNotIn("current", reader.read({})["items"][0])
        p.now += 2
        detail = org_worklog.View(p.db, p.now, "owner").read(dict(item=item["key"]))["card"]
        p.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",
                     (p.now+1, cases.BRIEF["lead_id"]))
        current = cards(board(p.db, p.now+1))[item["key"]]
        self.assertEqual((current["state"], current["assignees"]), ("needs_assignment", []))
        owner = org_worklog.View(p.db, p.now+1, "owner")
        filtered, = owner.read(dict(search=cases.BRIEF["title"]))["items"]
        self.assertEqual(filtered["work_state"], current["state"])
        self.assertEqual((filtered["work_assignees"], filtered["assignees"]), ([], [cases.BRIEF["lead_id"]]))
        self.assertEqual(filtered["stamp"], detail["stamp"])

    def test_case_decision_survives_a_retired_lead_until_resolved(self):
        p = self.p
        case = org_cases.act(p.db, p.now, dict(cases.BRIEF, action="case_create", url=cases.ISSUE))
        question = "Approve the corrected instructions?"
        requested = p.now + 1
        case = org_cases.act(p.db, requested, dict(case, action="case_update", operation="decision", note=question))
        case = org_cases.act(p.db, p.now+90, dict(case, action="case_update", operation="evidence",
                                                 note="New evidence.", evidence=cases.EVIDENCE))
        lead = cases.BRIEF["lead_id"]
        for state, assignees in (("needs_decision", [lead]), ("needs_assignment", [])):
            if not assignees:
                p.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s", (p.now+91, lead))
            result = board(p.db, p.now+92)
            item, = lane(result, "attention")["items"]
            self.assertEqual((item["state"], item["assignees"], item["assignee_count"]),
                             (state, assignees, len(assignees)))
            self.assertEqual((item["blocker"], item.get("reported_at"), item["updated"]),
                             (question, requested, p.now+90))
            self.assertEqual(result["decisions"]["count"], 0)
            owner = org_worklog.View(p.db, p.now+92, "owner")
            detail = owner.read(dict(item=item["key"], before=1))
            self.assertEqual(detail["events"], [])
            self.assertEqual(detail["current"], dict(blocker=question, reported_at=requested,
                                                     next_action=cases.BRIEF["next_action"]))
            self.assertNotIn(question, str(owner.read({})["items"]))

        org_cases.act(p.db, p.now+93, dict(case, action="case_update", operation="resolve", note="Confirmed."))
        item, = lane(board(p.db, p.now+93), "attention")["items"]
        self.assertEqual((item["state"], item["assignees"], item["blocker"]), ("needs_assignment", [], ""))
        self.assertNotIn("reported_at", item)
        owner = org_worklog.View(p.db, p.now+93, "owner")
        self.assertEqual(owner.read(dict(item=item["key"], before=1))["current"],
                         dict(next_action=cases.BRIEF["next_action"]))


class AssignmentHistory(TestCase):
    def test_current_project_fields_recheck_exact_sources_without_hosted_review(self):
        from tests import test_org_project_sources as sources
        f = setup_fixture(self, sources.ProjectSources())
        f.project(sources.create())
        f.review(sources.update(sources.QUOTE, status="blocked", title=sources.FACT))
        with store.database(f.f.path, write=True) as db:
            db.execute("UPDATE org_quality SET status='pending', reviewed=NULL")
        with store.database(f.f.path) as db:
            result = board(db, f.f.now)
            self.assertEqual(list(cards(result)), ["project:1"])
            previous = org_activity.card(db, f.f.now, "session:1")
            self.assertEqual((previous["supervisor"], previous["state"], previous["closed"]),
                             (f.boss, "completed", True))
            detail = org_worklog.View(db, f.f.now, "owner").read(dict(item="session:1"))
            self.assertEqual(detail["card"]["state"], previous["state"])
            self.assertNotIn("work_state", detail["card"])
            item, = lane(result, "attention")["items"]
            self.assertEqual((item["title"], item["blocker"], item["update"]),
                             (sources.FACT, sources.QUOTE, sources.QUOTE))
        f.t.withdraw(f.source)
        with store.database(f.f.path) as db:
            result = board(db, f.f.now)
            self.assertNotIn(sources.FACT, str(result))
            self.assertEqual(list(cards(result)), ["project:1"])
            item, = lane(result, "attention")["items"]
            self.assertEqual((item["title"], item["blocker"], item["update"]), ("Project #1", "", ""))
            self.assertNotIn("reporter", item)
            self.assertNotIn("reported_at", item)
            detail = org_worklog.View(db, f.f.now, "owner").read(dict(item=item["key"]))
            self.assertNotIn(sources.QUOTE, str(detail.get("current")))
            self.assertNotIn(sources.FACT, str(detail.get("current")))

    def test_hosted_sessions_remain_history_even_when_answered_today(self):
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
            self.assertFalse(cards(result))
            self.assertEqual(org_activity.card(db, now, "session:1")["state"], "completed")
            self.assertNotIn("Private result", str(result))
        with store.database(path, write=True) as db:
            org_knowledge.withdraw(db, completed, now=now + 1)
        with store.database(path) as db:
            self.assertFalse(cards(board(db, now+1)))

    def test_hosted_research_scope_remains_history_with_source_controls(self):
        from tests import seeded_roster, org_quality_fixture as quality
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
            self.assertFalse(cards(result))
            self.assertNotIn("Private experiment", str(result))
            self.assertEqual(org_activity.detail(db, now, "research:1")["card"]["title"], "Review samples")
        with store.database(path, write=True) as db:
            org_knowledge.withdraw(db, source, now=now+1)
        with store.database(path) as db:
            self.assertFalse(cards(board(db, now+1)))
            self.assertIsNone(org_activity.card(db, now+1, "research:1"))
