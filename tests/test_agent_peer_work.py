"""Operator agreements and cold worker recovery over the real signed board."""
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from scripts import peer_build as pilot
from studio.agent_store import Slot
from studio import agent_accounts, agent_arrival, agent_inference, agent_models, agent_peer_work as work
from studio import agent_peers, agent_tools, agent_wasm, org_store, organization
from tests import peer_reviews
from tests.peer_workspace import PeerWorkspace, peer_workspace
from tests.test_agent_tools import BLIND, TRAIN


def diagnostic(package):
    return dict(input=f"Failed build first{{{package}}} check dependencies", output=package)


def kinds(report):
    return [a["kind"] for a in report["attempts"]]


class Interrupted(BaseException):
    """Abrupt exit without the worker's ordinary error handling."""


class Workers(TestCase):
    def start(self, *, third=False, one_operator=False, deny_network=True):
        if deny_network:
            for target in ("socket.socket.connect", "socket.getaddrinfo"):
                self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        if third:
            self.enterContext(patch.object(PeerWorkspace, "names", PeerWorkspace.names + ("Kira Sun",)))
            self.enterContext(patch.object(PeerWorkspace, "actors", PeerWorkspace.actors + ("alternate",)))
        if one_operator:
            # Two separate agent files hosted by a single deployment.
            def sibling(team, index):
                return team.fleet(0).slot(team.actors[index])
            self.enterContext(patch.object(PeerWorkspace, "_slot", sibling))
        self.shared = one_operator
        self.team = self.enterContext(peer_workspace(signed_only=True))
        from tests.activity_fixture import track_activity_reporters
        track_activity_reporters(self, owns=lambda agent:
            isinstance(agent.path, Slot) and agent.path.file.parent in self.team.directories)
        self.packets = []
        self.presence = []
        self.workspace_costs = pilot._workspace_costs(self.team)
        self.grants = self.authority()

    def authority(self):
        personal = []
        for index in range(len(self.team.actors)):
            with self.team.reopen(index).store() as db:
                personal.append(list(map(tuple, db.execute("SELECT * FROM agent_model_grants"))))
        with self.team.db() as db:
            self.assertFalse(db.table_exists("org_improve_grant"))
        return personal

    def transport(self, packet):
        if packet["action"] == "presence":
            self.assertEqual(set(packet["data"]), {"state","at"})
            self.presence.append(packet)
        else:
            self.packets.append(packet)
        try:
            return self.team.transport(packet)
        except HTTPStatusError as error:
            self.assertIn(error.response.status_code, (403, 409))
            # The real arrival transport exposes HTTP denial as unavailability.
            raise OSError("Check placement.") from None

    def approve(self, index, operation, cases, *, share=True, batches=2, **options):
        return work.approve(self.team.reopen(index), operation=operation, objective=self.team.goal,
                            topic=pilot.TOPIC, cases=cases, calls=1, batches=batches,
                            share=share, transport=self.transport, **options)

    def tick(self, index, transport=None):
        fleet = self.team.fleet(0 if self.shared else index)
        name = self.team.actors[index] if self.shared else "worker"
        return fleet.tick([name], peers={name: transport or self.transport})[name]

    def report(self, index, operation):
        return work.report(self.team.reopen(index), operation)

    def finish(self, index, operation, *, state="completed", transport=None):
        for _ in range(20):
            status = self.tick(index, transport)
            if status != "ready":
                break
        self.assertEqual(status, state)
        report = self.report(index, operation)
        self.assertEqual(report["state"], state)
        return report

    def page(self, index=0):
        return agent_peers.Client(self.team.reopen(index), self.transport).sync()

    def published(self):
        return [p["data"]["item"] for p in self.packets if p["data"]["action"] == "publish"]

    def review(self, ref):
        with self.team.db(write=True) as db:
            peer_reviews.review(db, self.team.now, ref, peer_reviews.LABELS)

    def make(self):
        self.approve(0, "author", [diagnostic("makerCase")], examples=TRAIN)
        result = self.finish(0, "author")
        self.assertEqual(kinds(result), ["model", "create", "own"])
        self.assertEqual(result["answers"], {"0": "makerCase"})
        self.assertGreater(result["posted"], 0)
        self.review(result["posted"])
        return result

    def method(self):
        tool, = [r for r in self.page()["records"] if r["kind"] == "contribution"]
        return tool

    def restart(self):
        before = self.page(1)["grant"]
        self.team.share(False)
        self.team.share(True)
        self.assertNotEqual(before, self.page(1)["grant"])


class WorkerLifetime(TestCase):
    def test_final_activity_finishes_before_peer_workspace_closes(self):
        from contextlib import contextmanager
        from threading import Event, current_thread
        from time import time
        from unittest import TestResult
        from studio import org_presence

        entered, release = Event(), Event()
        threads, accepted, closing = [], [], []
        workspace, report, send = peer_workspace, org_presence.report, agent_arrival.report_activity

        def observe(*args, **kwargs):
            threads.append(current_thread())
            reply = send(*args, **kwargs)
            accepted.append(reply["accepted"])
            return reply

        def held(*args, **kwargs):
            result = report(*args, **kwargs)
            entered.set()
            if not release.wait(10):
                raise AssertionError("The fixture did not drain the activity report.")
            return result

        @contextmanager
        def watched(**kwargs):
            with workspace(**kwargs) as team:
                try:
                    yield team
                finally:
                    closing.append([thread.is_alive() for thread in threads])
                    # Protect the real disposable schema even on a regression.
                    release.set()
                    for thread in threads:
                        thread.join(5)

        outer = self
        class Owner(Workers):
            def runTest(self):
                self.start()
                # Setup can outlast the activity window. Start the frozen
                # server clock at the tick that signs the real idle report.
                self.team.now = int(time())
                self.assertEqual(self.tick(1), "idle")
                self.assertTrue(entered.wait(5))
                thread, = threads
                self.assertTrue(thread.is_alive())
                join = thread.join

                def drain(timeout=None):
                    release.set()
                    join(timeout)

                # Only the fixture join after the ordinary tick releases the transaction.
                outer.enterContext(patch.object(thread, "join", drain))

        with (patch(__name__+".peer_workspace", watched), patch.object(org_presence, "report", held),
              patch.object(agent_arrival, "report_activity", observe)):
            result = Owner().run(TestResult())
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(accepted, [True])
        self.assertEqual(closing, [[False]])


class Recovery(Workers):
    def queue(self):
        self.approve(1, "ask", BLIND[:1])
        self.assertEqual([self.tick(1), self.tick(1)], ["ready", "ready"])
        self.assertEqual(kinds(self.report(1, "ask")), ["model"])
        self.assertFalse(self.published())

    def test_local_study_scores_the_exact_text_once_after_restart(self):
        self.start()
        answer="\tα β\n"
        self.approve(1,"literal",[dict(input="known",output=answer)],share=False,batches=0)
        with patch.object(agent_models,"complete",return_value=(answer,(8,3))) as model:
            with patch.object(work.Study,"finish",side_effect=Interrupted),self.assertRaises(Interrupted):
                self.tick(1)
            result=self.finish(1,"literal")
            self.assertEqual(result["answers"],{"0":answer})
            self.assertEqual(model.call_count,1)
            self.assertEqual(result["model_calls"],1)
            self.assertFalse(self.published())

    def test_local_answer_rejoins_the_receipt_after_exit_before_checkpoint(self):
        self.start()
        cases = [dict(input="known", output="known")]
        self.approve(1, "local", cases, share=False, batches=0)
        with patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            with patch.object(work.Study, "finish", side_effect=Interrupted), self.assertRaises(Interrupted):
                self.tick(1)
            self.assertFalse(self.report(1, "local")["attempts"])
            self.approve(1, "local", cases, share=False, batches=0)
            report = self.finish(1, "local")
            self.assertEqual(model.call_count, 1)
        self.assertEqual(report["answers"], {"0": "known"})
        self.assertFalse(self.packets)
        pilot._reconcile(self.team, 1, report["attempts"])

    def test_normal_goal_and_personal_pause_take_precedence_over_board_work(self):
        self.start()
        self.approve(1, "background", BLIND[:1])
        reader = self.team.reopen(1)
        reader.goal("Repeat this line", text="blue")
        self.assertEqual(self.tick(1), "completed")
        reader.pause()
        self.assertEqual(self.tick(1), "paused")
        self.assertEqual(self.report(1, "background")["attempts"], [])
        self.assertEqual(len(self.packets), 1)  # Only the signed approval read.
        reader.resume()
        self.assertEqual(self.tick(1), "ready")
        self.assertEqual(self.report(1, "background")["model_calls"], 1)

    def test_departure_settles_already_committed_work_without_resending(self):
        self.start()
        self.queue()

        def lose_ack(packet):
            self.transport(packet)
            raise TimeoutError("Reply lost after commit.")

        self.assertEqual(self.tick(1, lose_ack), "check slot")
        reader = self.team.reopen(1)
        agent_arrival.call(reader, "leave", {}, self.team.transport)
        self.assertEqual(self.tick(1), "ready")
        self.assertEqual(self.packets[-1]["data"]["action"], "receipt")
        self.assertEqual(len(self.published()), 1)
        with reader.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM peer_outbox WHERE result IS NOT NULL")
                             .fetchone()[0], 1)
        self.assertEqual(self.report(1, "ask")["model_calls"], 1)

    def test_stop_while_reconciling_an_uncommitted_write(self):
        self.start()
        self.queue()

        def drop(packet):
            self.assertEqual(packet["data"]["action"], "publish")
            raise TimeoutError("Offline before dispatch.")

        def stop_at_receipt(packet):
            answer = self.transport(packet)
            if packet["data"]["action"] == "receipt":
                work.stop(self.team.reopen(1), "ask")
            return answer

        self.assertEqual(self.tick(1, drop), "check slot")
        self.tick(1, stop_at_receipt)
        self.assertEqual(self.report(1, "ask")["state"], "stopped")
        self.assertEqual(self.tick(1), "idle")
        self.assertFalse(self.published())
        self.assertFalse(self.page()["records"])

    def test_another_worker_settles_before_the_first_worker_gets_its_ack(self):
        self.start()
        self.queue()

        def delayed_ack(packet):
            answer = self.transport(packet)
            # Presence runs asynchronously and is not the delayed work reply.
            if packet["action"] == "presence":
                return answer
            self.assertEqual((packet["action"], packet["data"]["action"]), ("board", "publish"))
            # An overlapping poll reopens the same slot after remote commit.
            self.assertEqual(self.tick(1), "ready")
            self.assertEqual(self.packets[-1]["data"]["action"], "receipt")
            return answer

        self.assertEqual(self.tick(1, delayed_ack), "check slot")
        finished = self.finish(1, "ask", state="waiting")
        self.assertEqual(len(self.published()), 1)
        self.assertEqual(len(self.page()["records"]), 1)
        self.assertEqual(finished["model_calls"], 1)
        pilot._reconcile(self.team, 1, finished["attempts"])

    def test_offline_intent_yields_to_private_work_then_resumes_once(self):
        self.start()
        self.queue()
        self.approve(1, "local", [dict(input="known", output="known")], share=False, batches=0)
        failed = []

        def offline(packet):
            if packet["action"]!="presence":
                failed.append(packet["data"])
            raise TimeoutError("No Studio connection.")

        self.assertEqual(self.tick(1, offline), "check slot")
        self.assertEqual(self.tick(1, offline), "ready")
        self.assertEqual(self.report(1, "local")["answers"], {"0": "known"})
        self.assertEqual(self.tick(1, offline), "check slot")
        self.assertEqual(self.tick(1, offline), "completed")
        self.assertEqual([row["action"] for row in failed], ["publish", "receipt"])
        ask = self.finish(1, "ask", state="waiting")
        sent, = [p["data"] for p in self.packets if p["data"]["action"] == "publish"]
        self.assertEqual(sent, failed[0])
        self.assertEqual(len(self.page()["records"]), 1)
        pilot._reconcile(self.team, 1, ask["attempts"] + self.report(1, "local")["attempts"])

    def test_departure_cannot_publish_or_block_other_local_work(self):
        self.start()
        self.queue()
        self.assertEqual(agent_arrival.call(self.team.reopen(1), "leave", {},
                                            self.team.transport)["state"], "left")
        self.approve(1, "local", [dict(input="ready", output="ready")], share=False, batches=0)
        for _ in range(4):
            self.tick(1)
        local = self.report(1, "local")
        self.assertEqual((local["state"], local["passed"]), ("completed", 1))
        self.assertFalse(self.page()["records"])
        pilot._reconcile(self.team, 1, self.report(1, "ask")["attempts"] + local["attempts"])

    def test_restarting_the_team_does_not_renew_an_approval(self):
        self.start()
        self.queue()
        self.restart()
        self.assertEqual(self.tick(1), "check slot")
        self.approve(1, "ask", BLIND[:1])
        self.assertEqual(self.tick(1), "check slot")
        self.assertEqual(self.report(1, "ask")["model_calls"], 1)
        self.assertFalse(self.page()["records"])
        work.stop(self.team.reopen(1), "ask")
        self.approve(1, "fresh", BLIND[:1])
        self.finish(1, "fresh", state="waiting")
        self.assertEqual(len(self.page()["records"]), 1)


@skipUnless(agent_wasm.engine_path(), "Requires the tools extra.")
class Collaboration(Workers):
    def test_local_miss_uses_the_same_budgeted_strategy_for_input_format(self):
        for case_text in ("first{amber}","first {amber}","first{amber} again"):
            for budget in (0,3):
                with self.subTest(case=case_text,batches=budget):
                    actor=Workers()
                    try:
                        actor.start(deny_network=True)
                        work.approve(actor.team.reopen(1),operation="case",objective=actor.team.goal,
                            topic="Read the first field",cases=[diagnostic("missing"),dict(input=case_text,output="amber")],
                            calls=2,batches=budget,examples=TRAIN,share=False)
                        self.assertEqual(actor.tick(1),"ready")
                        initial=actor.report(1,"case")
                        self.assertEqual([(a["kind"],a["ok"]) for a in initial["attempts"]],[("model",False)])
                        actor.tick(1)
                        result=actor.report(1,"case")
                        self.assertEqual(kinds(result),["model","create" if budget else "model"])
                        self.assertEqual(result["model_calls"],1 if budget else 2)
                        self.assertEqual(result["tool_calls"],1 if budget else 0)
                        self.assertEqual(actor.published(),[])
                    finally:
                        actor.doCleanups()

    def test_opportunity_boilerplate_cannot_merge_unrelated_public_topics(self):
        self.start()
        maker = agent_peers.Client(self.team.reopen(0),self.transport)
        maker.publish(dict(kind="opportunity",title="Invoice parser",
            body="Can a reusable method help with this case?",
            expected="Pass independent cases and work on a fresh input."),
            grant=maker.sync()["grant"],operation="invoice")
        for i,topic in enumerate(("Help with calendar","Ayuda con calendario","Invoice parser","INVOICE  PARSER")):
            with self.subTest(topic=topic):
                operation=f"topic-{i}"
                work.approve(self.team.reopen(1),operation=operation,objective=self.team.goal,
                    topic=topic,cases=[diagnostic(f"miss-{i}")],calls=1,batches=1,
                    share=True,transport=self.transport)
                result=self.finish(1,operation,state="waiting")
                self.assertEqual(kinds(result),["model"])
                work.stop(self.team.reopen(1),operation)
                titles={r["title"] for r in self.page(1)["records"] if r["kind"]=="opportunity"}
                self.assertEqual(titles,{"Invoice parser","Help with calendar"} |
                    ({"Ayuda con calendario"} if i else set()))
        self.assertEqual(self.authority(),self.grants)

    def test_current_pinned_receipts_share_one_validated_inventory(self):
        self._pinned_inventory(deny_network=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_pinned_receipts_share_one_validated_inventory_unguarded(self):
        self._pinned_inventory(deny_network=False)

    def _pinned_inventory(self, *, deny_network):
        from studio import agent_peer_tools as methods, agent_store
        from tests.test_agent_peer_tools import echo
        from tests.test_agent_tools import module
        from tests.test_peer_records import need, recipe
        self.start(deny_network=deny_network)
        self.approve(1,"pinned-inventory",[diagnostic("futureCase")],batches=64)
        agent=self.team.reopen(1)
        maker=agent_peers.Client(self.team.reopen(0),self.transport)
        grant=maker.sync()["grant"]
        root=maker.publish(need(),grant=grant,operation="pinned-opportunity")["id"]

        def study(db):
            return work.Study(agent,work._row(db,"pinned-inventory"),
                              db.execute("SELECT epoch FROM person").fetchone()[0],self.transport)

        def cells(label):
            return [dict(input=f"Review {label} example {j}",output=f"Review {label} example {j}") for j in (1,2)]

        methods_kept, receipts, expected = [], [], {}
        for i in range(16):
            method=dict(echo(),name=f"Review helper {i}",source=module(
                f"(drop (i32.const {i})) (memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) (local.get 0)"))
            target=maker.publish(dict(recipe(root),format="tool",title=method["name"],artifact=method),
                                 grant=grant,operation=f"pinned-method-{i}")["id"]
            with agent.store(write=True) as db:
                s=study(db)
                check=methods.evaluate(db,agent.actor,method,cells(str(i)),objective=s.goal,
                                       request_id=f"current-eval-{i}",now=self.team.now,pin=i%2==0)
                self.assertTrue(check["ok"])
                if i%2:
                    methods.pin(db,agent.actor,method,objective=s.goal,request_id=f"current-pin-{i}",now=self.team.now)
                ref=check["receipt_id"]
                db.execute("INSERT INTO peer_validations VALUES(?,?,?)",(agent_store.digest(s.binding),target,ref))
                expected[target]=s.commitment(target,ref)
                methods_kept.append(method); receipts.append((target,ref))

        with agent.store() as db, patch.object(agent_wasm,"run",side_effect=AssertionError("Read only")):
            s=study(db)
            self.assertEqual(methods.pinned(db,agent.actor,objective=s.goal),methods_kept)
            trace=[]; changes=db.total_changes
            db.set_trace_callback(trace.append)
            try:
                self.assertEqual(s._pins(db),expected)
            finally:
                db.set_trace_callback(None)
            self.assertEqual(db.total_changes,changes)
            # Every retained row already represents its own current exact
            # fingerprint. Do not reselect it twice to return a commitment.
            self.assertFalse(any("SELECT * FROM agent_peer_tool_receipts" in q and
                "kind IN ('evaluate','suspend','pin')" in q for q in trace))

        with agent.store(write=True) as db:
            s=study(db); binding=agent_store.digest(s.binding)
            target,old=receipts[0]
            # A check of the same program under a different objective cannot
            # revive a suspended study's original public proof.
            other=methods.evaluate(db,agent.actor,methods_kept[0],cells("other objective"),
                objective="Different private objective",request_id="other-check",now=self.team.now,pin=True)
            self.assertTrue(other["ok"])
            db.execute("INSERT INTO peer_validations VALUES(?,?,?)",(binding,target,other["receipt_id"]))
            methods.suspend(db,agent.actor,methods_kept[0],objective=s.goal,
                            reason="Check the cases again",request_id="suspend",now=self.team.now)
            del expected[target]
            target,old=receipts[1]
            renamed=dict(methods_kept[1],name="Revised caption")
            new=methods.evaluate(db,agent.actor,renamed,cells("renamed"),objective=s.goal,
                                 request_id="new-caption",now=self.team.now,pin=True)
            self.assertTrue(new["ok"])
            self.assertIsNone(methods.validation(db,agent.actor,methods_kept[1],objective=s.goal))
            del expected[target]
            self.assertEqual(s._pins(db),expected)
            db.execute("INSERT INTO peer_validations VALUES(?,?,?)",(binding,target,new["receipt_id"]))
            expected[target]=s.commitment(target,new["receipt_id"])
            bad_cells=cells("failed check"); bad_cells[1]["output"]="Wrong"
            failed=methods.evaluate(db,agent.actor,methods_kept[2],bad_cells,objective=s.goal,
                                    request_id="failed-check",now=self.team.now,pin=True)
            self.assertFalse(failed["ok"]); del expected[receipts[2][0]]
            self.assertEqual(s._pins(db),expected)
            # Independently verify the selected pin and its earlier validation
            # receipt; damaged retained proofs cannot turn into public evidence.
            linked=receipts[3][1]
            current=db.execute("SELECT ref FROM agent_peer_tool_receipts WHERE fingerprint=? AND goal=? ORDER BY seq DESC LIMIT 1",
                               (methods.fingerprint(methods_kept[3]),s.goal)).fetchone()[0]
            for ref in (linked,current):
                proof=db.execute("SELECT proof FROM agent_peer_tool_receipts WHERE ref=?",(ref,)).fetchone()[0]
                db.execute("UPDATE agent_peer_tool_receipts SET proof='' WHERE ref=?",(ref,))
                with self.assertRaisesRegex(ValueError,"Missing or damaged"):
                    s._pins(db)
                db.execute("UPDATE agent_peer_tool_receipts SET proof=? WHERE ref=?",(proof,ref))
            self.assertEqual(s._pins(db),expected)

    def _tested_own_method(self, *, deny_network, cases=None):
        self.start(deny_network=deny_network)
        cases=cases or [diagnostic("offlineCase")]
        self.approve(0,"offline-own",cases,examples=TRAIN,batches=len(cases)+1)
        self.assertEqual([self.tick(0),self.tick(0)],["ready","ready"])
        before=self.report(0,"offline-own")
        self.assertEqual(kinds(before),["model","create"])
        self.assertEqual((before["passed"],before["model_calls"],before["tool_calls"]),(0,1,1))
        self.assertFalse(self.published())
        return self.team.reopen(0)

    def _offline_own(self, *, deny_network):
        self._tested_own_method(deny_network=deny_network)
        attempts=[]
        def offline(packet):
            if packet["action"]!="presence":
                attempts.append(packet["data"]["action"])
            raise TimeoutError("No Studio connection.")
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
            self.assertEqual(self.tick(0,offline),"ready")
            mid=self.report(0,"offline-own")
            self.assertEqual(mid["answers"],{"0":"offlineCase"})
            self.assertEqual((mid["model_calls"],mid["tool_calls"],sandbox.call_count),(1,2,1))
            self.assertFalse(attempts)
            # The local result is durable. A new outbound publication still
            # needs the exact current board grant, even during another poll.
            self.assertEqual(self.tick(0,offline),"check slot")
            self.assertEqual(self.report(0,"offline-own")["answers"],mid["answers"])
            self.assertEqual(attempts,["sync"])
            final=self.finish(0,"offline-own")
            self.assertEqual(kinds(final),["model","create","own"])
            self.assertGreater(final["posted"],0)
            self.assertEqual(sandbox.call_count,1)
        self.assertEqual([r["kind"] for r in self.published()],["opportunity","contribution"])
        self.assertEqual(self.report(0,"offline-own"),final)
        self.assertEqual(self.tick(0),"idle")
        self.assertEqual(self.authority(),self.grants)
        self.assertEqual(pilot._workspace_costs(self.team),self.workspace_costs)
        pilot._reconcile(self.team,0,final["attempts"])

    def test_own_tested_method_continues_offline_then_shares_once(self):
        self._offline_own(deny_network=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_own_tested_method_continues_offline_then_shares_once_unguarded(self):
        self._offline_own(deny_network=False)

    def _remaining_offline_cases(self, *, deny_network):
        names=("firstCase","offlineCase","thirdCase")
        self._tested_own_method(deny_network=deny_network,cases=[diagnostic(n) for n in names])
        def offline(packet):
            if packet["action"]!="presence":
                self.fail("An already-authorized private case needs no board request.")
            raise TimeoutError("No Studio connection.")
        before=len(self.packets)
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as sandbox:
            self.assertEqual([self.tick(0),self.tick(0,offline),self.tick(0)],["ready"]*3)
            mid=self.report(0,"offline-own")
            self.assertEqual(mid["answers"],{str(i):name for i,name in enumerate(names)})
            self.assertEqual((mid["model_calls"],mid["tool_calls"],sandbox.call_count),(1,4,3))
            self.assertEqual(len(self.packets),before)
            final=self.finish(0,"offline-own")
            self.assertEqual(kinds(final),["model","create","own","own","own"])
            self.assertEqual(sandbox.call_count,3)
            self.assertGreater(final["posted"],0)
        self.assertEqual([r["kind"] for r in self.published()],["opportunity","contribution"])
        self.assertEqual(self.tick(0),"idle")
        pilot._reconcile(self.team,0,final["attempts"])

    def test_remaining_private_cases_precede_optional_publication(self):
        self._remaining_offline_cases(deny_network=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_remaining_private_cases_precede_optional_publication_unguarded(self):
        self._remaining_offline_cases(deny_network=False)

    def test_later_private_case_failure_does_not_publish_a_disproved_method(self):
        cases=[diagnostic("firstCase"),dict(diagnostic("secondCase"),output="Different result")]
        self._tested_own_method(deny_network=True,cases=cases)
        result=self.finish(0,"offline-own")
        self.assertEqual(kinds(result),["model","create","own","own"])
        self.assertEqual(result["answers"],{"0":"firstCase"})
        self.assertFalse(result["attempts"][-1]["ok"])
        self.assertEqual((result["model_calls"],result["tool_calls"],result["posted"]),(1,3,0))
        self.assertFalse(self.published())

    def _offline_own_rollback(self, *, deny_network):
        author=self._tested_own_method(deny_network=deny_network)
        with author.store() as db:
            method,=agent_tools.discover(db,author.actor)
        author.rollback_tool(method["id"],method["version"],reason="Wrong source.")
        def unavailable(packet):
            if packet["action"]=="presence":
                raise TimeoutError("No Studio connection.")
            self.fail("A rolled-back private method needs no board request.")
        with patch.object(agent_wasm,"run",side_effect=AssertionError("Revoked method cannot run.")) as sandbox:
            self.assertEqual(self.tick(0,unavailable),"check slot")
            sandbox.assert_not_called()
        result=self.report(0,"offline-own")
        self.assertEqual((kinds(result),result["passed"],result["tool_calls"]),(["model","create"],0,1))
        self.assertFalse(self.published())

    def test_offline_own_method_rollback_still_blocks_execution(self):
        self._offline_own_rollback(deny_network=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_offline_own_method_rollback_still_blocks_execution_unguarded(self):
        self._offline_own_rollback(deny_network=False)

    def _local_own_after_shared_pause(self, *, deny_network):
        self._tested_own_method(deny_network=deny_network)
        self.team.share(False)
        self.assertEqual(self.tick(0),"ready")
        result=self.report(0,"offline-own")
        self.assertEqual(result["answers"],{"0":"offlineCase"})
        self.assertEqual((result["model_calls"],result["tool_calls"]),(1,2))
        self.assertEqual(self.tick(0),"check slot")
        self.team.share(True)
        self.assertEqual(self.tick(0),"check slot")
        self.assertFalse(self.published())  # A new grant cannot renew the original sharing approval.
        self.assertEqual(self.report(0,"offline-own"),result)

    def test_shared_pause_does_not_revoke_private_work_or_renew_publication(self):
        self._local_own_after_shared_pause(deny_network=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_shared_pause_does_not_revoke_private_work_or_renew_publication_unguarded(self):
        self._local_own_after_shared_pause(deny_network=False)

    def test_cold_peer_waits_for_help_with_private_operator_data(self):
        self.start()
        author, reader = self.team.agents
        reader.remember("Private fixture note cobaltBeacon")
        ref, _ = agent_accounts._add(reader, "Archive desk", "api-key", value="fixtureAmberSeed")
        models = self.enterContext(patch.object(agent_models, "complete", wraps=agent_models.complete))
        self.approve(1, "waiting", [diagnostic("readerCase")], checks=BLIND)
        awaiting = self.finish(1, "waiting", state="waiting")
        self.assertEqual(kinds(awaiting), ["model"])
        made = self.make()
        read = self.finish(1, "waiting")
        self.assertEqual(kinds(read), ["model", "check", "reuse"])
        self.assertEqual(read["answers"], {"0": "readerCase"})
        self.assertEqual([row["kind"] for row in self.published()],
                         ["opportunity", "contribution", "evidence", "evidence"])
        self.assertEqual(self.method()["uses"], 1)
        self.assertEqual(models.call_count, 2)
        for marker in ["cobaltBeacon", "fixtureAmberSeed", ref, "Archive desk"]:
            self.assertNotIn(marker, str(models.call_args_list))
        from tests.native_signed_checks import stored_text
        with self.team.db() as db, author.store() as other:
            shared = stored_text(db).encode()
            exposed = shared + other.serialize() + json.dumps(self.packets, ensure_ascii=False).encode()
        for marker in ["cobaltBeacon", "fixtureAmberSeed", ref, "Archive desk", "readerCase",
                       BLIND[0]["output"], BLIND[1]["output"]]:
            self.assertFalse(marker.encode() in exposed, "Private fixture data left its slot.")
            # Native row JSON renders BYTEA fields as hex. Preserve the
            # original raw storage exclusion check for these too.
            self.assertNotIn(marker.encode().hex().encode(),shared)
        with self.team.reopen(1).store() as db:
            self.assertEqual(agent_accounts._account(db, reader, ref)["state"], "stored")
        with self.assertRaises(ValueError):
            work.report(author, "waiting")
        self.assertEqual(self.authority(), self.grants)
        self.assertEqual(pilot._workspace_costs(self.team), self.workspace_costs)
        pilot._reconcile(self.team, 0, made["attempts"])
        pilot._reconcile(self.team, 1, read["attempts"])

    def test_private_output_literals_do_not_become_public_method_code(self):
        self.start()
        examples = [dict(r, output="cobaltBeacon: " + r["output"]) for r in TRAIN]
        case = dict(diagnostic("delta"), output="cobaltBeacon: delta")
        self.approve(0, "private", [case], examples=examples)
        report = self.finish(0, "private")
        self.assertEqual(report["answers"], {"0": case["output"]})
        self.assertEqual(report["posted"], 0)
        self.assertFalse(any(row.get("artifact") for row in self.published()))
        self.assertNotIn("cobaltBeacon", json.dumps(self.packets))

    def queued_method(self):
        self.approve(0, "maker", [diagnostic("newCase")], examples=TRAIN)
        for _ in range(6):
            self.assertEqual(self.tick(0), "ready")
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity"])
        author = self.team.reopen(0)
        with author.store() as db:
            method, = agent_tools.discover(db, author.actor, now=self.team.now)
        return author, method

    def _stopped_publication(self, *, deny_network, known):
        self.start(deny_network=deny_network)
        author, _ = self.queued_method()
        before = self.report(0, "maker")
        self.assertEqual(before["posted"], 0)
        with author.store() as db:
            pending = json.loads(work._row(db, "maker")["progress"])["pending"]
        operation = pending["operation"]

        def lose_remote_ack(packet):
            reply = self.transport(packet)
            if packet["action"] == "board" and packet["data"].get("operation") == operation:
                raise Interrupted
            return reply

        with self.assertRaises(Interrupted):
            if known:
                # The signed acknowledgement is durable locally, but the
                # study's own progress checkpoint never gets saved.
                with patch.object(work.Study, "finish", side_effect=Interrupted):
                    self.tick(0)
            else:
                self.tick(0, lose_remote_ack)
        posted = self.method()["id"]
        with author.store() as db:
            proof = dict(db.execute("SELECT * FROM peer_outbox WHERE operation=?", (operation,)).fetchone())
        self.assertEqual(json.loads(proof["payload"])["item"], pending["item"])
        self.assertEqual(json.loads(proof["result"])["id"] if known else proof["result"], posted if known else None)
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity", "contribution"])
        self.assertEqual(self.report(0, "maker")["posted"], posted if known else 0)

        work.stop(self.team.reopen(0), "maker")
        self.assertEqual(self.tick(0), "idle")
        calls = len(self.packets)
        # This is historical reporting, not another approval or a receipt
        # probe. Even reopening a stopped study must stay local.
        with patch.object(agent_models, "complete", side_effect=AssertionError("No inference.")), \
             patch.object(agent_wasm, "run", side_effect=AssertionError("No sandbox.")):
            after = self.report(0, "maker")
            self.assertEqual(after, dict(before, state="stopped", posted=posted if known else 0))
            if known:
                # A receipt from another (synthetic) placement or request
                # must not be mistaken for this exact original publication.
                for field in ("workspace", "reference", "operation", "checksum"):
                    other = "older-" + proof[field]
                    with author.store(write=True) as db:
                        db.execute(f"UPDATE peer_outbox SET {field}=? WHERE operation=?", (other, operation))
                    self.assertEqual(self.report(0, "maker")["posted"], 0)
                    with author.store(write=True) as db:
                        db.execute(f"UPDATE peer_outbox SET {field}=? WHERE operation=?",
                                   (proof[field], other if field == "operation" else operation))
                self.assertEqual(self.report(0, "maker"), after)
        self.assertEqual(len(self.packets), calls)
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity", "contribution"])

    def test_stopped_publication_reports_original_known_receipt(self):
        self._stopped_publication(deny_network=True, known=True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_stopped_publication_reports_original_known_receipt_unguarded(self):
        self._stopped_publication(deny_network=False, known=True)

    def test_stopped_publication_without_local_ack_remains_unconfirmed(self):
        self._stopped_publication(deny_network=True, known=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_stopped_publication_without_local_ack_remains_unconfirmed_unguarded(self):
        self._stopped_publication(deny_network=False, known=False)

    def test_rollback_after_staging_prevents_first_publication(self):
        self.start()
        author, method = self.queued_method()
        self.assertEqual(author.rollback_tool(method["id"], method["version"], reason="Wrong source."), 0)
        self.assertEqual(self.tick(0), "completed")
        self.assertEqual(self.tick(0), "idle")
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity"])
        self.assertEqual(self.report(0, "maker")["posted"], 0)

    def test_rollback_while_checking_lost_receipt_prevents_new_write(self):
        self.start()
        author, method = self.queued_method()

        def drop(packet):
            self.assertEqual(packet["data"]["item"]["kind"], "contribution")
            raise TimeoutError("Before submission.")

        def revoke_on_receipt(packet):
            result = self.transport(packet)
            if packet["data"]["action"] == "receipt":
                author.rollback_tool(method["id"], method["version"], reason="Wrong examples.")
            return result

        self.assertEqual(self.tick(0, drop), "check slot")
        self.assertEqual(self.tick(0, revoke_on_receipt), "completed")
        self.assertEqual(self.tick(0), "idle")
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity"])
        self.assertEqual(self.report(0, "maker")["posted"], 0)

    def test_rollback_does_not_hide_an_already_committed_contribution(self):
        self.start()
        author, method = self.queued_method()

        def lose_ack(packet):
            self.transport(packet)
            raise TimeoutError("Reply lost after publication.")

        self.assertEqual(self.tick(0, lose_ack), "check slot")
        author.rollback_tool(method["id"], method["version"], reason="Recheck the examples.")
        report = self.finish(0, "maker")
        self.assertEqual(report["posted"], self.method()["id"])
        self.assertEqual([r["kind"] for r in self.published()], ["opportunity", "contribution"])
        pilot._reconcile(self.team, 0, report["attempts"])

    def test_withdrawal_before_execution_fences_the_reader(self):
        self.start()
        target = self.make()["posted"]
        self.approve(1, "reader", [diagnostic("caseR")], checks=BLIND)
        self.assertEqual(self.tick(1), "ready")
        author = agent_peers.Client(self.team.reopen(0), self.team.transport)

        def latest(packet):
            if packet["data"]["action"] == "fetch":
                author.withdraw(target, grant=author.sync()["grant"], operation="remove")
            return self.transport(packet)

        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as sandbox:
            self.assertEqual(self.tick(1, latest), "check slot")
            self.assertEqual(self.tick(1), "waiting")
            sandbox.assert_not_called()
        self.assertEqual(kinds(self.report(1, "reader")), ["model"])
        self.assertEqual(self.method()["state"], "withdrawn")
        self.assertEqual(self.authority(), self.grants)

    def test_lost_publication_and_evidence_are_settled_without_reexecution(self):
        self.start()
        lost = []

        def commit_then_exit(packet):
            reply = self.transport(packet)
            data = packet["data"]
            if data["action"] == "publish":
                self.assertNotIn(data["operation"], lost)
                lost.append(data["operation"])
                raise Interrupted
            return reply

        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as sandbox:
            for index, args in enumerate((dict(examples=TRAIN), dict(checks=BLIND))):
                cases = [diagnostic(("alphaCase", "betaCase")[index])]
                self.approve(index, "same-name", cases, **args)
                for _ in range(2):
                    with self.assertRaises(Interrupted):
                        self.finish(index, "same-name", transport=commit_then_exit)
                final = self.finish(index, "same-name")
                self.assertEqual((final["model_calls"], final["tool_calls"], final["passed"]), (1, 2, 1))
                self.approve(index, "same-name", cases, **args)
                self.assertEqual(self.tick(index), "idle")
                self.assertEqual(self.report(index, "same-name"), final)
                with self.assertRaises(ValueError):
                    self.approve(index, "same-name", cases, batches=4, **args)
                pilot._reconcile(self.team, index, final["attempts"])
                if index == 0:
                    self.review(final["posted"])
            self.assertEqual(sandbox.call_count, 4 + 1)  # Four personal batches plus the manager's check.
        self.assertEqual(len(lost), 4)
        self.assertCountEqual([p["data"]["operation"] for p in self.packets
                               if p["data"]["action"] == "receipt"], lost)
        self.assertEqual(pilot._evidence(self.team)["fresh_uses"], 1)
        self.assertEqual(self.authority(), self.grants)
        self.assertEqual(pilot._workspace_costs(self.team), self.workspace_costs)

    def test_same_operator_counts_local_use_only(self):
        self.start(one_operator=True)
        self.make()
        self.approve(1, "try", [diagnostic("sibling")], checks=BLIND)
        self.assertEqual(self.finish(1, "try")["passed"], 1)
        tool = self.method()
        self.assertEqual((tool["checks"], tool["uses"], tool["local_checks"], tool["local_uses"]),
                         (0, 0, 1, 1))
        evidence = [r for r in self.page()["records"] if r["kind"] == "evidence"]
        self.assertEqual([e["independent"] for e in evidence], [False, False])

    def test_repeat_work_is_local_and_a_new_reader_must_check_for_itself(self):
        self.start(third=True)
        self.make()
        self.approve(1, "initial", [diagnostic("firstCase")], checks=BLIND)
        initial = self.finish(1, "initial")
        self.approve(1, "second", [diagnostic("firstCase"), diagnostic("otherCase")])
        later = self.finish(1, "second")
        self.assertEqual(kinds(later), ["model", "reuse", "reuse"])
        self.assertEqual(later["passed"], 2)
        self.assertEqual(pilot._evidence(self.team)["fresh_uses"], 2)
        self.assertEqual(self.method()["uses"], 1)
        self.approve(2, "other", [diagnostic("outside")])
        unchecked = self.finish(2, "other", state="waiting")
        self.assertEqual((unchecked["passed"], unchecked["tool_calls"]), (0, 0))
        work.stop(self.team.reopen(2), "other")
        self.approve(2, "checked", [diagnostic("lastCase")], checks=BLIND)
        checked = self.finish(2, "checked")
        self.assertEqual(kinds(checked), ["model", "check", "reuse"])
        self.assertEqual(self.method()["uses"], 2)
        pilot._reconcile(self.team, 1, initial["attempts"] + later["attempts"])
        pilot._reconcile(self.team, 2, unchecked["attempts"] + checked["attempts"])
        self.assertEqual(self.authority(), self.grants)

    def test_returning_reader_needs_fresh_checks_under_new_authority(self):
        self.start()
        self.make()
        self.approve(1, "prior", [diagnostic("firstCase")], checks=BLIND)
        prior = self.finish(1, "prior")
        self.assertEqual(kinds(prior), ["model", "check", "reuse"])
        self.restart()
        self.assertTrue(self.method()["recommended"])
        self.approve(1, "no-checks", [diagnostic("unchecked")])
        blocked = self.finish(1, "no-checks", state="waiting")
        self.assertEqual((blocked["passed"], blocked["tool_calls"]), (0, 0))
        work.stop(self.team.reopen(1), "no-checks")
        self.approve(1, "repeated", [diagnostic("oldTests")], checks=BLIND)
        repeated = self.finish(1, "repeated", state="waiting")
        self.assertEqual((repeated["passed"], repeated["tool_calls"]), (0, 0))
        work.stop(self.team.reopen(1), "repeated")

        self.approve(1, "refresh", [diagnostic("newCase")],
                     checks=[diagnostic("firstCheck"), diagnostic("secondCheck")])
        approved = self.finish(1, "refresh")
        self.assertEqual(kinds(approved), ["model", "check", "reuse"])
        self.assertEqual(approved["answers"], {"0": "newCase"})
        self.assertNotEqual(prior["attempts"][1]["receipt"], approved["attempts"][1]["receipt"])
        self.assertEqual(self.method()["uses"], 1)  # Still one independent operator.
        self.assertEqual([item["result"] for item in self.published() if item["kind"] == "evidence"],
                         ["pass", "used", "pass", "used"])
        attempts = prior["attempts"] + blocked["attempts"] + repeated["attempts"] + approved["attempts"]
        pilot._reconcile(self.team, 1, attempts)

    def test_new_scope_does_not_inherit_an_unpublished_check(self):
        self.start()
        self.make()
        self.approve(1, "pending", [diagnostic("oldCase")], checks=BLIND)
        self.assertEqual([self.tick(1), self.tick(1)], ["ready", "ready"])
        pending = self.report(1, "pending")
        self.assertEqual(kinds(pending), ["model", "check"])
        self.restart()
        self.assertEqual(self.tick(1), "check slot")
        self.assertEqual(self.method()["checks"], 0)
        work.stop(self.team.reopen(1), "pending")
        self.approve(1, "new", [diagnostic("nextWork")])
        blocked = self.finish(1, "new", state="waiting")
        self.assertEqual(kinds(blocked), ["model"])
        self.assertEqual(self.method()["uses"], 0)
        self.assertEqual(self.authority(), self.grants)
        pilot._reconcile(self.team, 1, pending["attempts"] + blocked["attempts"])

    def test_failed_validation_does_not_authorize_fresh_use(self):
        self.start()
        self.make()
        checks = [BLIND[0], dict(BLIND[1], output="different")]
        self.approve(1, "bad", [diagnostic("fresh")], checks=checks)
        bad = self.finish(1, "bad", state="waiting")
        self.assertEqual(kinds(bad), ["model", "check"])
        self.assertFalse(bad["attempts"][-1]["ok"])
        self.assertEqual(bad["passed"], 0)
        self.assertTrue(self.method()["contested"])
        self.assertEqual([e["result"] for e in self.published() if e["kind"] == "evidence"], ["fail"])
        self.assertEqual(self.tick(1), "waiting")
        self.assertEqual(self.report(1, "bad")["attempts"], bad["attempts"])
        pilot._reconcile(self.team, 1, bad["attempts"])

    def test_a_third_operator_can_contest_a_previously_useful_method(self):
        self.start(third=True)
        self.make()
        self.approve(1, "first", [diagnostic("success")], checks=BLIND)
        first = self.finish(1, "first")
        self.assertTrue(self.method()["recommended"])

        # A later log contains both a resolved diagnostic and the actual failure.
        case = dict(input="Resolved first{old} then failed first{next}", output="next")
        self.approve(2, "challenge", [case], checks=BLIND)
        adverse = self.finish(2, "challenge")  # The check and use exhausted the two batches.
        self.assertEqual(kinds(adverse), ["model", "check", "reuse"])
        self.assertEqual([a["ok"] for a in adverse["attempts"]], [False, True, False])
        self.assertEqual(adverse["answers"], {})
        method = self.method()
        self.assertTrue(method["contested"])
        self.assertFalse(method["recommended"])
        self.assertEqual([r["result"] for r in self.published() if r["kind"] == "evidence"],
                         ["pass", "used", "pass", "stopped"])

        self.approve(1, "later", [diagnostic("incoming")])
        later = self.finish(1, "later", state="waiting")
        self.assertEqual(kinds(later), ["model"])
        pilot._reconcile(self.team, 1, first["attempts"] + later["attempts"])
        pilot._reconcile(self.team, 2, adverse["attempts"])

    def _study_reuses_same_writer_revision(self, *, deny_network=True):
        self.start(deny_network=deny_network)
        from studio import agent_peer_tools as methods
        a=self.team.reopen(0)
        for i in range(20):
            result=a.synthesize(pilot.TOPIC,TRAIN,objective="Prior private revision exercise",request_id=f"prior-{i}")
            self.assertTrue(result["ok"])
            self.assertEqual(result["version"],i+1)
        tool=result["id"]
        self.approve(0,"tiny",[diagnostic("report")],examples=BLIND,batches=1,share=False)
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as runner:
            held=self.finish(0,"tiny",state="held")
            self.assertEqual(held["tool_calls"],0)
            runner.assert_not_called()
        self.approve(0,"revision",[diagnostic("report")],examples=BLIND,batches=3,share=False)
        self.assertEqual(self.tick(0),"ready")  # Initial ordinary inference.
        original=methods._create
        def change_parent(db,*args,**kwargs):
            # A changed exact parent is never allowed to consume the preflight
            # suite, even in this writer. The surrounding transaction rolls back.
            db.execute("UPDATE agent_tools SET personal=19 WHERE id=?",(tool,))
            return original(db,*args,**kwargs)
        with patch.object(methods,"_create",side_effect=change_parent), \
                patch.object(agent_wasm,"run",side_effect=AssertionError("Stale parent cannot run.")):
            self.assertEqual(self.tick(0),"check slot")
        with a.store() as db:
            self.assertEqual(db.execute("SELECT personal FROM agent_tools WHERE id=?",(tool,)).fetchone()[0],20)
            self.assertEqual(db.execute("SELECT max(version) FROM agent_tool_versions WHERE tool=?",(tool,)).fetchone()[0],20)
        seen=[]
        history=agent_tools._history
        with a.store() as db:
            prior=history(db,tool,20,dict(input="string",output="string"),self.team.now)
            self.assertTrue(all(case in prior for case in TRAIN))
            suite=agent_wasm.digest(prior)
        def measured(db,tool_id,prior,contract,now):
            with patch.object(agent_tools,"_version",wraps=agent_tools._version) as versions:
                cases=history(db,tool_id,prior,contract,now)
            seen.append((tool_id,prior,agent_wasm.digest(cases),versions.call_count))
            return cases
        with patch.object(agent_tools,"_history",side_effect=measured), \
                patch.object(agent_wasm,"run",wraps=agent_wasm.run) as runner, \
                patch.object(agent_models,"complete",side_effect=AssertionError("Do not repeat inference.")):
            allowed=self.finish(0,"revision")
            self.assertEqual(seen,[(tool,20,suite,20)])
            self.assertEqual(allowed["attempts"][1]["calls"],2)
            self.assertEqual(allowed["tool_calls"],runner.call_count)
            self.assertEqual(runner.call_count,3)
            self.assertEqual(work.advance(self.team.reopen(0),operation="revision"),"completed")
            self.assertEqual(runner.call_count,3)
        with a.store() as db:
            saved=db.execute("SELECT parent,validation FROM agent_tool_versions WHERE tool=? AND version=21",(tool,)).fetchone()
            self.assertEqual(saved["parent"],20)
            regression=json.loads(saved["validation"])["regression"]
            self.assertEqual((regression["suite_sha256"],regression["total"],regression["passed"]),
                             (suite,len(prior),len(prior)))
            receipt=methods.receipt(db,a.actor,allowed["attempts"][1]["receipt"])
            self.assertEqual(receipt["regression"],regression)
        pilot._reconcile(self.team,0,held["attempts"]+allowed["attempts"])
        self.assertEqual(self.authority(),self.grants)
        self.assertFalse(self.packets)
        # The reused suite is evidence, not an approval shortcut. A candidate
        # that passes new examples but fails the old parser leaves v21 active.
        changed=[dict(c,input=c["input"].replace("first","second")) for c in TRAIN]
        self.approve(0,"bad-revision",[diagnostic("anotherCase")],examples=changed,batches=3,share=False)
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as runner:
            failed=self.finish(0,"bad-revision",state="completed")
            self.assertEqual(failed["passed"],0)
            self.assertIn("No more authorized attempts",failed["waiting"])
            self.assertEqual(failed["attempts"][1]["kind"],"create")
            self.assertFalse(failed["attempts"][1]["ok"])
            self.assertEqual(failed["tool_calls"],2)
            self.assertEqual(runner.call_count,2)
        with a.store() as db:
            self.assertEqual(db.execute("SELECT personal FROM agent_tools WHERE id=?",(tool,)).fetchone()[0],21)
            self.assertEqual(db.execute("SELECT state FROM agent_tool_versions WHERE tool=? AND version=22",(tool,)).fetchone()[0],"failed")
        pilot._reconcile(self.team,0,held["attempts"]+allowed["attempts"]+failed["attempts"])
        self.assertEqual(self.authority(),self.grants)
        self.assertFalse(self.packets)

    def test_study_reuses_same_writer_revision(self):
        self._study_reuses_same_writer_revision()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
    def test_study_reuses_same_writer_revision_unguarded(self):
        self._study_reuses_same_writer_revision(deny_network=False)

    def test_historical_regression_runs_must_fit_within_batch_allowance(self):
        self.start()
        self.approve(0, "first", BLIND[:1], examples=TRAIN, share=False)
        first = self.finish(0, "first")
        self.assertEqual(first["tool_calls"], 2)
        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as sandbox:
            self.approve(0, "tiny", [diagnostic("report")], examples=BLIND, batches=1, share=False)
            held = self.finish(0, "tiny", state="held")
            self.assertEqual(held["passed"], 0)
            self.assertIn("batches", held["waiting"])
            self.assertEqual(held["tool_calls"], 0)
            self.assertEqual(sandbox.call_count, held["tool_calls"])
            self.approve(0, "enough", [diagnostic("report")], examples=BLIND, batches=3, share=False)
            allowed = self.finish(0, "enough")
            self.assertEqual(allowed["attempts"][1]["calls"], 2)
            self.assertEqual(allowed["tool_calls"] + held["tool_calls"], sandbox.call_count)
        self.assertFalse(self.packets)
        pilot._reconcile(self.team, 0, first["attempts"] + held["attempts"] + allowed["attempts"])

    def approve_tiny_revision(self, *, share=False):
        self.start()
        self.approve(0, "first", BLIND[:1], examples=TRAIN, share=False)
        first = self.finish(0, "first")
        easy = dict(input="Build succeeded.", output="Build succeeded.")
        work.approve(self.team.reopen(0), operation="tiny", objective=self.team.goal, topic=pilot.TOPIC,
                     cases=[diagnostic("report"), easy], examples=BLIND, calls=2, batches=1,
                     share=share, transport=self.transport)
        return first, easy

    def test_blocked_revision_keeps_independent_local_work_and_rejoins_its_receipt(self):
        first, easy = self.approve_tiny_revision()
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Revision cannot fit.")), \
                patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            self.assertEqual(self.tick(0), "ready")  # First model answer misses.
            self.assertEqual(self.tick(0), "ready")  # The revision cannot run.
            with patch.object(work.Study, "finish", side_effect=Interrupted), self.assertRaises(Interrupted):
                self.tick(0)
            pending = self.report(0, "tiny")
            self.assertEqual((pending["model_calls"], pending["passed"]), (2, 0))
            held = self.finish(0, "tiny", state="held")
            self.assertEqual(self.tick(0), "idle")
            self.assertEqual(model.call_count, 2)
        self.assertEqual(held["answers"], {"1": easy["output"]})
        self.assertIn("batches", held["waiting"])
        self.assertEqual(held["attempts"][1]["receipt"], pending["applying"][0]["receipt"])
        self.assertEqual([a["case"] for a in held["attempts"]], [0, 1])
        self.assertEqual((held["model_calls"], held["tool_calls"], held["executions"]), (2, 0, 0))
        self.assertFalse(self.packets)
        pilot._reconcile(self.team, 0, first["attempts"] + held["attempts"])

    def test_local_case_after_blocked_revision_needs_no_new_board_request(self):
        _, easy = self.approve_tiny_revision(share=True)

        def offline(packet):
            self.fail("Independent local work made a Studio request.")

        self.assertEqual([self.tick(0, offline) for _ in range(3)], ["ready"] * 3)
        self.assertEqual(self.report(0, "tiny")["answers"], {"1": easy["output"]})
        self.assertEqual(self.finish(0, "tiny", state="waiting")["model_calls"], 2)
        self.assertEqual(self.tick(0), "waiting")
        self.assertEqual([item["kind"] for item in self.published()], ["opportunity"])

    def test_blocked_revision_cannot_bypass_a_revoked_local_grant(self):
        self.approve_tiny_revision()
        self.assertEqual([self.tick(0), self.tick(0)], ["ready", "ready"])
        agent = self.team.reopen(0)
        with agent.store(write=True) as db:
            agent_inference.revoke(db, agent.actor, "local:extractive")
        with patch.object(agent_models, "complete", side_effect=AssertionError("No approved route.")):
            result = self.finish(0, "tiny", state="held")
        self.assertIn("grants", result["waiting"])
        self.assertEqual((result["model_calls"], result["tool_calls"], result["passed"]), (1, 0, 0))
        self.assertFalse(self.packets)
