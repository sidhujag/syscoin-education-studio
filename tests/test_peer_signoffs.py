"""A live reporting line owns publication of Studio-wide peer tools."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_wasm, org_formation, org_peer_methods as review, org_store, org_tool_review
from studio.agent_peers import Client
from tests import peer_reviews
from tests.peer_workspace import peer_workspace
from tests.test_agent_peer_tools import echo
from tests.test_agent_tools import module
from tests.independent_fixtures import current
from tests.test_peer_records import HTTPStatusError, need, recipe, records


CASES = [dict(input=s, output=s) for s in ("A checked value.", "A second example.")]


class PeerReview(TestCase):
    def start(self, signed=False):
        w = self.w = self.enterContext(peer_workspace())
        if signed:
            w.now += 1
            with w.db(write=True) as db:
                plan = current(org_formation.packet(db, "", w.now, reorganize=True))
                child, lead = (plan[name] for name in w.names)
                lead.update(rank="manager")
                child.update(sector=lead["sector"], manager=lead["application"])
                org_formation.apply(db, "", w.now, dict(placements=list(plan.values())), reorganize=True)
        self.a, self.b = (Client(agent,w.transport) for agent in w.agents)
        self.ga, self.gb = self.a.sync()["grant"], self.b.sync()["grant"]
        self.root = self.a.publish(need(),grant=self.ga,operation="root")["id"]
        self.item = dict(recipe(self.root),format="tool",artifact=echo())
        with w.db() as db:
            self.line = org_tool_review.path(db,w.members[0])
        with patch.object(agent_wasm,"run",side_effect=AssertionError("No code at upload")):
            receipt = self.a.publish(self.item,grant=self.ga,operation="submit")
        self.assertEqual(receipt["state"],"pending")
        self.key = receipt["id"]

    def offer(self, db, member):
        return next(row for row in review.reviews(db,member,self.w.now)
                    if row["id"]==review.key(self.key))

    def denied(self):
        with self.assertRaises(HTTPStatusError):
            self.b.fetch(self.key,grant=self.gb)

    def test_check_and_sign_in_sequence(self):
        self.start()
        self.assertNotIn(self.key,records(self.b.sync()))
        self.denied()
        self.assertGreaterEqual(len(self.line),2)
        with self.w.db(write=True) as db:
            first = self.line[0]
            card = self.offer(db,first)
            self.assertEqual(card["awaiting"],first)
            with patch.object(agent_wasm,"run",side_effect=AssertionError("Inspection is read only")):
                read = review.source(db,first,card["id"],1,self.w.now)
            self.assertEqual(read["manifest"],echo())
            with self.assertRaises((ValueError,org_store.Conflict)):
                review.act(db,first,card,self.w.now,"approve",reason="Skipped test")
            measured = peer_reviews.report(db,self.w.now,card,CASES)
            with self.assertRaises((ValueError,org_store.Conflict)):
                review.act(db,self.line[-1],card,self.w.now,"evaluate",report=measured)
            self.assertEqual(review.act(db,first,card,self.w.now,"evaluate",report=measured)["state"],"checked")
            with self.assertRaises((ValueError,org_store.Conflict)):
                review.act(db,first,card,self.w.now,"approve",reason="Old offer")
        for i,manager in enumerate(self.line):
            self.denied()
            with self.w.db(write=True) as db:
                card = self.offer(db,manager)
                self.assertEqual(card["evaluation"]["passed"],2)
                action = review.act(db,manager,card,self.w.now,"approve",reason="Source and results agree.")
                self.assertEqual(action["state"],"active" if i==len(self.line)-1 else "checked")
        self.assertEqual(self.b.fetch(self.key,grant=self.gb)["artifact"],echo())
        original = self.key
        revised = dict(echo(), source=module("(i32.const 0)"))
        self.key = self.a.publish(dict(self.item,replaces=original,artifact=revised),
                                  grant=self.ga,operation="replace")["id"]
        with self.w.db(write=True) as db:
            state = review.act(db,first,self.offer(db,first),self.w.now,"reject",reason="Explain the limitations.")
            self.assertEqual(state["state"],"rejected")
        self.assertEqual(records(self.a.sync())[self.key]["reason"],"Explain the limitations.")
        self.assertEqual(self.b.fetch(original,grant=self.gb)["artifact"],echo())
        self.denied()

    def test_private_draft_does_not_move_the_visible_task_between_owner_pages(self):
        from studio import org_worklog

        self.start()
        with self.w.db(write=True) as db:
            card = self.offer(db,self.line[0])
            review.act(db,self.line[0],card,self.w.now,"evaluate",report=peer_reviews.report(db,self.w.now,card,CASES))
            for member in self.line:
                review.act(db,member,self.offer(db,member),self.w.now,"approve",reason="Reviewed.")
        for i in range(16):
            self.w.now += 1
            self.a.publish(dict(need(),title=f"Request {i}"),grant=self.ga,operation=f"request-{i}")
        self.w.now += 1
        draft = self.a.publish(dict(self.item,replaces=self.key,artifact=dict(echo(),source=module("(i32.const 0)"))),
                               grant=self.ga,operation="replace")["id"]
        for cancel in (False,True):
            if cancel:
                self.a.withdraw(draft,grant=self.ga,operation="drop",reason="Rework it.")
            with self.w.db() as db:
                view = lambda: org_worklog.View(db,self.w.now,"owner")
                first = view().page()
                self.assertEqual(len(first["items"]),16)
                self.assertTrue(first["before"])
                last = view().page(before=first["before"])
                self.assertEqual([item["key"] for item in last["items"]],[f"peer:{self.root}"])
                self.assertFalse(last["before"])

    def test_publication_follows_updates_even_when_another_contribution_arrived_first(self):
        self.start()
        self.assertFalse(records(self.a.sync())[self.key]["published"])
        def task(step):
            snapshot = records(self.a.sync())[self.root]["task"]
            self.a.task(self.root,step,member="",body="I am working on it.",operation=step,
                        stamp=snapshot["stamp"],grant=self.ga)
        task("volunteer")
        self.b.publish(dict(recipe(self.root),format="note"), grant=self.gb, operation="note")
        task("update")
        with self.w.db(write=True) as db:
            first = self.line[0]
            card = self.offer(db,first)
            review.act(db,first,card,self.w.now,"evaluate",report=peer_reviews.report(db,self.w.now,card,CASES))
            for manager in self.line:
                review.act(db,manager,self.offer(db,manager),self.w.now,"approve",reason="Reviewed.")
        board = records(self.a.sync())
        self.assertTrue(board[self.key]["published"])
        delivered = next(r for r in board[self.root]["task"]["commitments"] if r["member"]==self.w.members[0])
        self.assertEqual((delivered["state"],delivered["output"]),("submitted",self.key))

    def test_withdrawing_an_unpublished_program_keeps_it_private_and_preserves_the_task(self):
        self.start()
        task = records(self.a.sync())[self.root]["task"]
        self.a.task(self.root,"volunteer",member="",body="I can help.",operation="help",
                    stamp=task["stamp"],grant=self.ga)
        before = records(self.a.sync())[self.root]["task"]
        self.assertIn("update", before["offers"])
        self.a.withdraw(self.key, grant=self.ga, operation="drop", reason="Rework the examples.")
        self.assertNotIn(self.key,records(self.b.sync()))
        self.assertEqual(records(self.a.sync())[self.root]["task"],before)
        self.denied()

    def test_signed_manager_can_recover_a_check_but_cannot_publish_alone(self):
        self.start(signed=True)
        self.assertEqual(self.w.members[1],self.line[0])
        self.denied()
        card = records(self.b.sync())[self.key]
        self.assertEqual(self.b.review_source(card,grant=self.gb)["artifact"],echo())
        with self.assertRaises(HTTPStatusError):
            self.a.review_source(card,grant=self.ga)
        def drop(packet):
            answer = self.w.transport(packet)
            if packet["data"]["action"]=="review_tool":
                raise TimeoutError("Reply lost after check")
            return answer
        broken = Client(self.w.agents[1],drop)
        with self.assertRaises(TimeoutError):
            broken.review_tool(card,grant=self.gb,operation="check",decision="evaluate",cases=CASES)
        self.assertEqual(self.b.resume("check")["state"],"checked")
        with self.assertRaises(HTTPStatusError):
            self.b.review_tool(card,grant=self.gb,operation="stale",decision="approve",reason="Old offer")
        card = records(self.b.sync())[self.key]
        self.assertEqual(self.b.review_tool(card,grant=self.gb,operation="sign",
            decision="approve",reason="Appropriate for release.")["state"],"checked")
        self.denied()
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='peer_review'").fetchone()[0],1)
            self.assertEqual(self.offer(db,self.line[1])["awaiting"],self.line[1])

    def test_review_queue_exposes_only_current_signed_manager_and_exact_version(self):
        from studio import cloud_inspection
        self.start()
        ident=review.key(self.key)
        # Real independent managers and founder use the same signed review wire.
        clients=[Client(a,self.w.transport) for a in [self.w.founder,*self.w.leads.values()]]
        by={client.sync()["actor"]:client for client in clients}
        first=self.line[0]
        with self.w.db() as db:
            self.assertFalse(any(c["id"]==ident for c in review.reviews(db,self.line[-1],self.w.now)))
        def step(member,choice):
            client=by[member]
            snapshot=client.sync()
            card=records(snapshot)[self.key]
            with self.w.db() as db:
                visible,=[r for r in cloud_inspection._tools(db,member,self.w.now) if r["id"]==ident]
                self.assertEqual(visible["awaiting"],member)
                self.assertNotIn("source",visible)
            self.assertEqual(client.review_source(card,grant=snapshot["grant"])["artifact"],echo())
            values=dict(grant=snapshot["grant"],operation=f"{member}-{choice}",decision=choice,
                        reason="Inspected the proposed function.")
            if choice=="evaluate": values["cases"]=CASES
            result=client.review_tool(card,**values)
            # A review advances the exact card stamp; stale reads cannot reuse it.
            with self.assertRaises(HTTPStatusError):
                client.review_tool(card,grant=snapshot["grant"],operation=f"{member}-stale-{choice}",
                                   decision="approve",reason="Stale offer")
            return result["state"]
        self.assertEqual(step(first,"evaluate"),"checked")
        for i,member in enumerate(self.line):
            self.assertEqual(step(member,"approve"),"active" if i==len(self.line)-1 else "checked")
        self.assertEqual(self.b.fetch(self.key,grant=self.gb)["artifact"],echo())
        candidate = dict(self.item,replaces=self.key,artifact=dict(echo(),source=module("(i32.const 0)")))
        second = self.a.publish(candidate, grant=self.ga, operation="revise")["id"]
        first = self.line[0]
        with self.w.db() as db:
            card, = [row for row in review.reviews(db,first,self.w.now) if row["id"]==review.key(second)]
            measured = peer_reviews.report(db,self.w.now,card,CASES)
        self.a.withdraw(self.key, grant=self.ga, operation="retire", reason="The input format changed.")
        self.assertEqual(records(self.b.sync())[self.key]["state"],"withdrawn")
        self.assertEqual(records(self.a.sync())[second]["state"],"held")
        with self.w.db(write=True) as db, patch.object(agent_wasm,"run",side_effect=AssertionError("Stale review")):
            self.assertNotIn(card["id"],[row["id"] for row in review.reviews(db,first,self.w.now)])
            with self.assertRaises((ValueError,org_store.Conflict)):
                review.act(db,first,card,self.w.now,"evaluate",report=measured)
        self.a.withdraw(second,grant=self.ga,operation="cancel")
        self.assertNotIn(second,records(self.b.sync()))

    def test_failed_check_never_advances(self):
        self.start()
        with self.w.db(write=True) as db:
            first = self.line[0]
            card = self.offer(db,first)
            cases = [CASES[0],dict(CASES[1],output="Another result")]
            check = review.act(db,first,card,self.w.now,"evaluate",report=peer_reviews.report(db,self.w.now,card,cases))
            self.assertEqual(check["state"],"rejected")
        self.denied()
