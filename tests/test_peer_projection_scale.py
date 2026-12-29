"""One approval snapshot for a Team overview, including expanded release pages."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_skill, org_peer_access, org_peer_methods as methods
from studio import org_store, org_team_board
from tests import peer_reviews, test_peer_signoffs
from tests.borrowed_fixture import borrow_fixture
from tests.test_peer_records import need, recipe


class PeerProjection(TestCase):
    def setUp(self):
        self.p = borrow_fixture(self, test_peer_signoffs.PeerReview())
        self.p.start()
        self.w = self.p.w

    def read(self, **selection):
        revision = self.w.workspace.revision()
        start = self.w.now - 2 * org_store.DAY
        with self.w.db() as db, patch.object(methods, "artifact", side_effect=AssertionError("No code on Team")):
            self.assertTrue(db.repeatable_snapshot)
            def current():
                return org_team_board.read(db, self.w.now, day_start=start, day_end=start + org_store.DAY, **selection)
            with patch.object(db, "execute", wraps=db.execute) as execute, \
                    patch.object(db, "stream", wraps=db.stream) as stream, \
                    patch.object(methods, "_reference_board", wraps=methods._reference_board) as project:
                value = current()
            self.assertFalse(any("org_peer_artifacts" in call.args[0] for call in execute.call_args_list))
            # Exercise the ordinary non-caching reader against precisely the same rows.
            with patch.object(db, "repeatable_snapshot", False):
                self.assertEqual(org_store.compact(value), org_store.compact(current()))
        self.assertEqual(revision, self.w.workspace.revision())
        return value, execute.call_count + stream.call_count, project.call_count

    def test_pending_versions_share_the_request_and_decision_reads(self):
        p = self.p
        first, small, _ = self.read()
        self.assertEqual(first["tool_reviews"]["count"], 1)
        for i in range(16):
            p.a.publish(dict(p.item, title=f"Variant {i}"), grant=p.ga, operation=f"version-{i}")
        overview, large, _ = self.read()
        page = overview["tool_reviews"]
        self.assertEqual((page["count"], len(page["items"])), (17, 3))
        expanded, extra, _ = self.read(expanded={"tool_reviews": page["before"]})
        self.assertEqual(expanded["tool_reviews"], page)
        self.assertEqual(len(expanded["expanded"]["tool_reviews"]["items"]), 12)
        self.assertEqual((large, extra), (small, small))

    def test_approved_versions_share_one_read_after_their_tasks_close(self):
        p = self.p
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, p.key)
        p.a.close(p.root, grant=p.ga, operation="close")
        single, small, _ = self.read()
        self.assertEqual(single["approved_tools"]["count"], 1)
        keys = {f"peer:{p.key}:1"}
        for i in range(15):
            root = p.a.publish(need(), grant=p.ga, operation=f"root-{i}")["id"]
            key = p.a.publish(dict(p.item, target=root), grant=p.ga, operation=f"release-{i}")["id"]
            with self.w.db(write=True) as db:
                peer_reviews.review(db, self.w.now, key)
            p.a.close(root, grant=p.ga, operation=f"close-{i}")
            keys.add(f"peer:{key}:1")
        overview, large, _ = self.read()
        first = overview["approved_tools"]
        expanded, extra, _ = self.read(expanded={"approved_tools": first["before"]})
        second = expanded["expanded"]["approved_tools"]
        last, _, _ = self.read(lane="approved_tools", before=second["before"])
        self.assertEqual((first["count"], large, extra), (len(keys), small, small))
        self.assertEqual({r["key"] for page in (first, second, last["approved_tools"]) for r in page["items"]}, keys)

    def test_review_handoff_reads_all_current_reviewer_limits_once(self):
        p = self.p
        first, second = p.line[:2]
        other = p.a.publish(dict(p.item, title="Another review"), grant=p.ga, operation="other")["id"]
        with self.w.db(write=True) as db:
            card = p.offer(db, first)
            report = peer_reviews.report(db, self.w.now, card, test_peer_signoffs.CASES)
            methods.act(db, first, card, self.w.now, "evaluate", report=report)
        same, one, _ = self.read()
        self.assertEqual([r["reviewer"] for r in same["tool_reviews"]["items"]], [first, first])
        with self.w.db(write=True) as db:
            methods.act(db, first, p.offer(db, first), self.w.now, "approve", reason="Examples passed.")
        split, two, _ = self.read()
        self.assertEqual({r["key"]: r["reviewer"] for r in split["tool_reviews"]["items"]},
                         {f"peer:{other}:1": first, f"peer:{p.key}:1": second})
        with self.w.db(write=True) as db:
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'tools',1,1,0)", (second,))
        blocked, _, _ = self.read()
        self.assertEqual([r["key"] for r in blocked["tool_reviews"]["items"]], [f"peer:{other}:1"])
        with self.w.db(write=True) as db:
            db.execute("UPDATE org_peer_limits SET blocked=0,revision=revision+1 WHERE actor=%s", (second,))
        recovered, _, _ = self.read()
        self.assertEqual(recovered, split)
        self.assertEqual(two, one)

    def test_shared_older_reference_is_projected_once_and_withdrawal_is_current(self):
        p = self.p
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, p.key)
        p.a.close(p.root, grant=p.ga, operation="close")
        root = p.a.publish(need(), grant=p.ga, operation="another")["id"]
        pin = f"peer:{p.key}:1"
        for i in range(16):
            skill = agent_skill.compose(name="Recheck", purpose="Verify the release",
                instructions=f"Compare sample {i} with the signed release.", references=[pin])
            p.a.publish(dict(recipe(root), format="tool", artifact=skill), grant=p.ga, operation=f"skill-{i}")
        overview, _, initial = self.read()
        page = overview["tool_reviews"]
        self.assertEqual(page["count"], 16)
        expanded, _, loaded = self.read(expanded={"tool_reviews": page["before"]})
        more, _, continued = self.read(lane="tool_reviews", before=page["before"])
        self.assertEqual(expanded["expanded"]["tool_reviews"], more["tool_reviews"])
        self.assertEqual((initial, loaded, continued), (1, 1, 0))
        with self.w.db() as db:
            scope = org_peer_access.Scope(db, self.w.now, "", owner=True)
            with self.assertRaises(org_store.Conflict):
                methods.references(scope, [f"peer:{p.key}:2", pin])
        keep = p.a.publish(dict(p.item, target=root), grant=p.ga, operation="independent")
        p.a.withdraw(p.key, grant=p.ga, operation="withdraw", reason="Retire the old reference.")
        fresh, _, _ = self.read()
        self.assertEqual([r["key"] for r in fresh["tool_reviews"]["items"]], [f"peer:{keep['id']}:1"])

    def test_changed_review_receipts_hold_and_recover_the_same_version(self):
        p = self.p
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, p.key)
        initial, _, _ = self.read()
        self.assertEqual(initial["approved_tools"]["count"], 1)
        for table, column, ident in (("org_tool_reviews", "reviewers", str(p.key)),
                                     ("agent_tool_runs", "proof", methods.key(p.key))):
            with self.w.db(write=True) as db:
                original = db.execute(f"SELECT {column} FROM {table} WHERE tool=%s", (ident,)).fetchone()[0]
                db.execute(f"UPDATE {table} SET {column}='changed' WHERE tool=%s", (ident,))
            held, _, _ = self.read()
            self.assertNotIn("approved_tools", held)
            with self.w.db(write=True) as db:
                db.execute(f"UPDATE {table} SET {column}=%s WHERE tool=%s", (original, ident))
            recovered, _, _ = self.read()
            self.assertEqual(recovered["approved_tools"], initial["approved_tools"])
