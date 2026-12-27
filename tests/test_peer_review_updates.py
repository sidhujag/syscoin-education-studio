"""Actual signed private peer-tool review stages and refresh recipients."""
import os
from unittest import TestCase,skipUnless
from unittest.mock import patch

from studio import cloud_updates, org_peers
from studio.agent_peers import Client
from tests import peer_reviews
from tests.independent_fixtures import current
from tests.peer_workspace import peer_workspace
from tests.test_org_agent_library import method
from tests.test_peer_records import evidence, need, recipe, records

class PrivateReviewUpdates(TestCase):
    def exercise(self):
        with peer_workspace() as w:
            a,b=(Client(agent,w.transport) for agent in w.agents)
            lead=w.leads["engineering"].work
            founder=w.founder.work
            others=[b,w.leads["marketing"].work,w.leads["community"].work]
            actor,manager,head=[x.sync()["actor"] for x in (a,lead,founder)]
            unrelated={x.sync()["actor"] for x in others}
            anyone={actor,manager,head,*unrelated}
            grant=a.sync()["grant"]
            root=a.publish(need(),grant=grant,operation="root")["id"]
            def board(client):
                return records(client.sync())
            def private(ref,awaiting):
                for client in (a,lead,founder,*others):
                    view=client.sync()
                    member=view["actor"]
                    self.assertEqual(ref in records(view), member in (actor,awaiting), member)
                with w.db() as db:
                    owner=records(org_peers.owner(db,w.now))
                    self.assertIn(ref,owner)
                return owner[ref]
            original={x.sync()["actor"]:board(x) for x in (founder,*others)}
            with patch.object(cloud_updates,"publish") as publish:
                def observe(label,recipients):
                    hints=[c.args[2:] for c in publish.call_args_list]
                    publish.reset_mock()
                    with self.subTest(stage=label):
                        self.assertEqual(hints,[("work",dict.fromkeys(recipients,"work"))])
                request=method(root)
                draft=a.publish(request,grant=grant,operation="draft")
                ref=draft["id"]
                self.assertEqual(draft["state"],"pending")
                self.assertEqual(private(ref,manager)["state"],"pending")
                for x in (founder,*others):
                    self.assertEqual(board(x),original[x.sync()["actor"]])
                observe("submit",{actor,manager})
                self.assertEqual(a.publish(request,grant=grant,operation="draft"),draft)
                publish.assert_not_called()
                view=lead.sync()
                review=records(view)[ref]
                self.assertEqual(review["review"]["awaiting"],manager)
                checked=lead.review_tool(review,grant=view["grant"],operation="evaluate",decision="evaluate",cases=peer_reviews.COPY)
                self.assertEqual(checked["state"],"checked")
                self.assertEqual(private(ref,manager)["state"],"checked")
                for x in (founder,*others):
                    self.assertEqual(board(x),original[x.sync()["actor"]])
                observe("evaluate",{actor,manager})
                view=lead.sync()
                review=records(view)[ref]
                endorsed=lead.review_tool(review,grant=view["grant"],operation="endorse",decision="approve",reason="Examples passed.")
                self.assertEqual(endorsed["state"],"checked")
                self.assertEqual(private(ref,head)["state"],"checked")
                for x in others:
                    self.assertEqual(board(x),original[x.sync()["actor"]])
                observe("handoff",{actor,manager,head})
                self.assertEqual(lead.review_tool(review,grant=view["grant"],operation="endorse",decision="approve",reason="Examples passed."),endorsed)
                publish.assert_not_called()
                view=founder.sync()
                review=records(view)[ref]
                final=founder.review_tool(review,grant=view["grant"],operation="publish",decision="approve",reason="Release approved.")
                self.assertEqual(final["state"],"active")
                for x in (a,lead,founder,*others):
                    self.assertEqual(board(x)[ref]["state"],"active")
                observe("publish",anyone)
                # Negative evidence for a published tool remains public.
                bview=b.sync()
                b.publish(evidence(ref,"fail","reproduced"),grant=bview["grant"],operation="negative")
                self.assertTrue(all(board(x)[ref]["contested"] for x in (a,lead,founder,*others)))
                observe("public-negative",anyone)
                stable={x.sync()["actor"]:board(x) for x in others}
                def submit_replacement(operation):
                    item=method(root,replaces=ref,title="Compiler parser revision")
                    new=a.publish(item,grant=grant,operation=operation)
                    self.assertEqual(new["state"],"pending")
                    self.assertEqual(private(new["id"],manager)["state"],"pending")
                    observe("new-draft",{actor,manager})
                    return new["id"]
                def terminal(ref,operation,action,reviewer,recipients):
                    if action=="withdraw":
                        choose=lambda: a.withdraw(ref,grant=grant,operation=operation,reason="Withdraw candidate.")
                        state="withdrawn"
                    else:
                        view=reviewer.sync()
                        card=records(view)[ref]
                        fields=(dict(cases=[dict(peer_reviews.COPY[0],output="Wrong"),peer_reviews.COPY[1]])
                                if action=="evaluate" else dict(reason="Needs another example."))
                        choose=lambda: reviewer.review_tool(card,grant=view["grant"],operation=operation,
                                                           decision=action,**fields)
                        state="rejected"
                    result=choose()
                    self.assertEqual(result["state"],state)
                    self.assertEqual(private(ref,None)["state"],state)
                    observe(action,recipients)
                    self.assertEqual(choose(),result)
                    publish.assert_not_called()
                    self.assertEqual(board(a)[ref]["state"],state)
                    for x in others:
                        self.assertEqual(board(x),stable[x.sync()["actor"]])
                last=submit_replacement("pending-reject")
                terminal(last,"reject","reject",lead,{actor,manager})
                last=submit_replacement("pending-withdraw")
                terminal(last,"withdraw","withdraw",a,{actor,manager})
                last=submit_replacement("failed-evaluation")
                terminal(last,"fail-test","evaluate",lead,{actor,manager})
                last=submit_replacement("handoff-withdraw")
                view=lead.sync()
                self.assertEqual(lead.review_tool(records(view)[last],grant=view["grant"],operation="evaluate-withdraw",
                    decision="evaluate",cases=peer_reviews.COPY)["state"],"checked")
                observe("evaluate",{actor,manager})
                view=lead.sync()
                self.assertEqual(lead.review_tool(records(view)[last],grant=view["grant"],operation="endorse-withdraw",
                    decision="approve",reason="Examples passed.")["state"],"checked")
                observe("handoff",{actor,manager,head})
                self.assertEqual(private(last,head)["state"],"checked")
                terminal(last,"handoff-cancel","withdraw",a,{actor,head})
                self.assertEqual(board(b)[ref]["state"],"active")

                # A private draft that consumes a public reservation still
                # changes the public task. Do not hide that separate hint.
                exclusive=a.publish(need(exclusive=True),grant=grant,operation="exclusive")["id"]
                observe("exclusive-public",anyone)
                claim=a.claim(exclusive,grant=grant,operation="reserve")
                self.assertEqual(board(b)[exclusive]["state"],"claimed")
                publish.reset_mock()
                private_draft=a.publish(method(exclusive,lease=claim["lease"]),grant=grant,
                                        operation="exclusive-draft")
                self.assertEqual(private_draft["state"],"pending")
                self.assertEqual(board(b)[exclusive]["state"],"open")
                self.assertEqual(private(private_draft["id"],manager)["state"],"pending")
                observe("draft-releases-public-claim",anyone)
                terminal_stable={x.sync()["actor"]:board(x) for x in others}
                self.assertEqual(a.withdraw(private_draft["id"],grant=grant,
                    operation="exclusive-cancel",reason="Cancel private candidate.")["state"],"withdrawn")
                self.assertEqual(private(private_draft["id"],None)["state"],"withdrawn")
                observe("cancel-without-public-change",{actor,manager})
                for x in others:
                    self.assertEqual(board(x),terminal_stable[x.sync()["actor"]])

                # The checked trigger is specific to a tool endorsement.
                # Exercise the non-tool no-op inside a rolled-back savepoint;
                # normal signed recipe records never enter checked.
                ordinary=a.publish(recipe(root),grant=grant,operation="ordinary-recipe")["id"]
                observe("recipe",anyone)
                with w.db(write=True) as db:
                    def journal():
                        return tuple(tuple(r) for r in db.execute("SELECT source,ref,prior FROM pg_temp.studio_changes ORDER BY seq"))
                    before=journal()
                    db.execute("SAVEPOINT watch_probe")
                    db.execute("UPDATE org_peer_entries SET state='checked' WHERE id=%s",(ordinary,))
                    changed=journal()
                    self.assertEqual(changed,before+(("peer_entries",ordinary,"active"),))
                    db.execute("UPDATE org_peer_entries SET state='checked' WHERE id=%s",(ordinary,))
                    self.assertEqual(journal(),changed)
                    db.execute("ROLLBACK TO watch_probe")
                    db.execute("RELEASE watch_probe")
                    self.assertEqual(journal(),before)
                publish.assert_not_called()
                self.assertEqual(board(b)[ordinary]["state"],"active")

                # A new role on the same reporting path invalidates the old
                # draft's exact author seat and thus its awaiting reviewer.
                last=submit_replacement("stale-author")
                chart=w.founder.work.placements()
                roles=current(chart["packet"])
                roles[w.names[0]].update(role="Compatibility verification")
                self.assertEqual(w.founder.work.place(chart,dict(placements=list(roles.values())),
                                                      operation="change-role")["changed"],1)
                self.assertEqual(private(last,None)["state"],"held")
                publish.reset_mock()  # ordinary placement invalidation already sent
                new_grant=a.sync()["grant"]
                self.assertEqual(a.withdraw(last,grant=new_grant,operation="stale-cancel",
                                             reason="Withdraw held draft.")["state"],"withdrawn")
                self.assertEqual(private(last,None)["state"],"withdrawn")
                observe("cancel-stale-draft",{actor})
            w.service.swarm.org_api_request.assert_not_called()
    def test_native_signed_review_updates(self):
        self.exercise()
