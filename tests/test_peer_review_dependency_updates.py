"""A held private draft has no reviewer to remove after its dependencies change."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_updates, org_peers, org_updates
from studio.agent_peers import Client
from tests import peer_reviews
from tests.independent_fixtures import current
from tests.peer_workspace import peer_workspace
from tests.test_org_agent_library import method
from tests.test_peer_records import need, records


class ReviewDependencyUpdates(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            a, b = (Client(worker, w.transport) for worker in w.agents)
            lead, founder = w.leads["engineering"].work, w.founder.work
            actor = a.sync()["actor"]
            ag = a.sync()["grant"]

            def page(client):
                return records(client.sync())

            def draft(root, op, **kw):
                result = a.publish(method(root, **kw), grant=ag, operation=op)
                self.assertEqual(result["state"], "pending")
                return result["id"]

            def root(op):
                return b.publish(need(), grant=b.sync()["grant"], operation=op)["id"]

            def review(client, ref, op, decision, **fields):
                view = client.sync()
                return client.review_tool(records(view)[ref], grant=view["grant"], operation=op,
                                          decision=decision, **fields)

            collect = org_updates.collect
            def scoped_collect(db, watched):
                with patch.object(org_peers, "Board", side_effect=AssertionError("Expanded a Board for a hint")):
                    return collect(db, watched)

            with patch.object(cloud_updates, "publish") as publish, \
                 patch.object(org_updates, "collect", side_effect=scoped_collect):
                def held_cancel(ref, reviewer, label):
                    self.assertEqual(page(a)[ref]["state"], "held")
                    self.assertNotIn(ref, page(reviewer))
                    publish.reset_mock()  # dependency/placement change was already notified
                    result = a.withdraw(ref, grant=ag, operation=label, reason="Withdraw held draft.")
                    self.assertEqual(result["state"], "withdrawn")
                    self.assertNotIn(ref, page(reviewer))
                    with self.subTest(stage=label):
                        self.assertEqual([c.args[2:] for c in publish.call_args_list],
                                         [("work", {actor:"work"})])
                    publish.reset_mock()
                    self.assertEqual(a.withdraw(ref, grant=ag, operation=label,
                                                reason="Withdraw held draft."), result)
                    publish.assert_not_called()

                first = root("withdrawn-parent")
                ref = draft(first, "draft-parent-withdrawal")
                self.assertEqual(page(lead)[ref]["state"], "pending")
                self.assertEqual(b.withdraw(first, grant=b.sync()["grant"], operation="remove-parent",
                                            reason="Work ended.")["state"], "withdrawn")
                held_cancel(ref, lead, "cancel-after-parent-withdrawal")

                second = root("stale-parent")
                ref = draft(second, "draft-parent-role")
                self.assertEqual(page(lead)[ref]["state"], "pending")
                chart = w.founder.work.placements()
                roles = current(chart["packet"])
                roles[w.names[1]].update(role="Release packaging")
                self.assertEqual(w.founder.work.place(chart, dict(placements=list(roles.values())),
                                                      operation="parent-role-change")["changed"], 1)
                held_cancel(ref, lead, "cancel-after-parent-role")

                third = root("replacement-parent")
                published = draft(third, "previous-method")
                self.assertEqual(review(lead, published, "evaluate-original", "evaluate",
                                        cases=peer_reviews.COPY)["state"], "checked")
                self.assertEqual(review(lead, published, "endorse-original", "approve",
                                        reason="Examples passed.")["state"], "checked")
                self.assertEqual(review(founder, published, "publish-original", "approve",
                                        reason="Approved for Studio.")["state"], "active")
                ref = draft(third, "replacement-method", replaces=published)
                self.assertEqual(review(lead, ref, "evaluate-replacement", "evaluate",
                                        cases=peer_reviews.COPY)["state"], "checked")
                self.assertEqual(review(lead, ref, "endorse-replacement", "approve",
                                        reason="Examples passed.")["state"], "checked")
                self.assertEqual(page(founder)[ref]["state"], "checked")
                self.assertEqual(a.withdraw(published, grant=ag, operation="withdraw-predecessor",
                                            reason="Older version withdrawn.")["state"], "withdrawn")
                held_cancel(ref, founder, "cancel-after-predecessor-withdrawal")
            w.service.swarm.org_api_request.assert_not_called()

    def test_sqlite(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set a disposable loopback PostgreSQL URL")
    def test_postgres(self):
        self.exercise(True)
