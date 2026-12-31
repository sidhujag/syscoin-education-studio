"""Signed peer choices and receipts across two independent personal stores."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from studio import agent_arrival, agent_wasm, org_formation, org_peers, org_store, organization
from studio.agent_peers import Client
from studio.agent_store import digest
from tests import peer_reviews
from tests.peer_workspace import PeerWorkspace, peer_workspace
from tests.test_agent_tools import copy_tool
from tests.independent_fixtures import current


def need(**options):
    return dict(kind="opportunity", title="Failed build", body="Find the missing package.",
                expected="Package and failing step", **options)


def recipe(target, **options):
    return dict(kind="contribution", title="Find first error", body="Read the first missing-target line.",
                source="Build instructions", format="recipe", target=target, **options)


def evidence(target, result, case, **options):
    # The sender shares digests, never their private case or full check log.
    return dict(kind="evidence", title="Build replay", body="Checked the missing target.",
                target=target, result=result, sample=digest(case),
                receipt=digest([target, case, result]), **options)


def offline(packet):
    raise TimeoutError("Offline before dispatch.")


def records(page):
    return {r["id"]: r for r in page["records"]}


class SignedRecords(TestCase):
    def start(self):
        for call in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(call, side_effect=AssertionError("Stay offline.")))
        self.w = self.enterContext(peer_workspace())
        self.a, self.b = (Client(x, self.w.transport) for x in self.w.agents)
        self.grant_a, self.grant_b = self.a.sync()["grant"], self.b.sync()["grant"]

    def reject(self, fn, *args, **kwargs):
        with self.assertRaises(HTTPStatusError) as error:
            fn(*args, **kwargs)
        self.assertIn(error.exception.response.status_code, (403, 409))

    def lost(self, packet):
        self.w.transport(packet)
        raise TimeoutError("Committed without acknowledgment.")

    def move_reader(self, sector):
        self.w.now += 1
        view=self.w.founder.work.placements()
        plan=current(view["packet"])
        lead,=[p for p in plan.values() if p["manager"]=="founder" and p["sector"]==sector]
        plan[self.w.names[1]].update(sector=sector,manager=lead["application"])
        result=self.w.founder.work.place(view,dict(placements=list(plan.values())),
                                         operation="move-"+str(self.w.now))
        self.assertGreater(result["changed"],0)

    def control(self, action, **options):
        if action not in ("start","stop"):
            raise AssertionError(action)
        self.w.share(action=="start",options.get("goal"))

    def offer(self, **options):
        return self.a.publish(need(**options), grant=self.grant_a, operation="offer")["id"]

    def test_current_direction_is_available_on_signed_placement_status(self):
        self._placement_context()


    def _placement_context(self):
        from studio import cloud_assembly, cloud_updates, sdk
        from tests.independent_fixtures import place
        self.start()
        w=self.w
        signer=sdk.Client.create(w.root/"new-signer",w.transport)
        profile=dict(name="New signer",role="Developer",region="Global",
                     qualifications="Build checks",introduction="I can help the team.")
        def invite():
            return cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),
                                         authorize=lambda:True)["invitation"]
        def submit_and_place(operation):
            joined=signer.join(invite(),profile)
            self.assertEqual(joined["state"],"submitted")
            self.assertNotIn("direction",signer.status()["result"] or {})
            chart=w.founder.work.placements()
            candidate=next(p for p in chart["packet"]["applications"] if not p["current"])
            lead=next(p["application"] for p in chart["packet"]["applications"] if p["name"]=="Engineering lead")
            w.founder.work.place(chart,dict(partial=True,placements=[place(candidate["application"],lead,
                "engineering",role="Release tester")]),operation=operation)
            return signer.status()
        def context(status, direction):
            self.assertEqual(status["state"],"placed")
            result=status["result"]
            board=signer.work.sync()
            self.assertEqual(result["direction"],direction)
            self.assertEqual({k:result[k] for k in ("direction","organization","rank","role")},
                             {k:board[k] for k in ("direction","organization","rank","role")})
            self.assertEqual(result["role"],"Release tester")
            self.assertEqual(result["rank"],"staff")
            self.assertEqual(result["organization"]["supervisor"],"Engineering lead")
            self.assertNotIn("grant",result)
            self.assertNotIn("orientation",result)
        status=submit_and_place("first-stay")
        old=status["member"]
        context(status,w.goal)
        # The owner can provide an ordinary multiline, UTF-8 direction. It
        # remains text, not a new grant, score, or hardcoded set of rules.
        goal="Ship well.\n"+ "\n".join(f"{i}. Review the evidence — item {i}." for i in range(1,12))
        with patch.object(cloud_updates,"publish") as publish:
            w.share(True,goal)
            publish.assert_called_once()
            self.assertEqual(publish.call_args.args[-1][old],"all")
        context(signer.status(),goal)
        with patch.object(cloud_updates,"publish") as publish:
            w.share(False,goal)
            publish.assert_called_once()
            self.assertNotIn(old,publish.call_args.args[-1])
        self.assertNotIn("direction",signer.status()["result"])
        self.assertNotIn("organization",signer.status()["result"])
        w.share(True,goal)
        context(signer.status(),goal)
        signer.leave()
        self.assertEqual(signer.status()["state"],"left")
        self.assertIsNone(signer.status()["result"])
        w.now+=1
        returned=submit_and_place("new-stay")
        self.assertNotEqual(old,returned["member"])
        context(returned,goal)
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES(%s)",(returned["member"],))
        self.assertNotIn("direction",signer.status()["result"])

    def test_owner_author_witness_tracks_current_original_placement(self):
        self._author_witness()


    def _author_witness(self):
        from studio import cloud_assembly
        from tests.independent_fixtures import place

        self.start()
        w=self.w
        root=self.offer()
        with w.db() as db:
            version=org_store.settings(db)["version"]
        note=dict(kind="record",target=root,title="Original question",body="Check the release.")
        old=self.b.publish(note,grant=self.grant_b,operation="original-question")["id"]
        terminal=self.b.publish(recipe(root),grant=self.grant_b,operation="old-method")["id"]
        self.b.withdraw(terminal,grant=self.grant_b,operation="withdraw-old-method",reason="Retained evidence")
        def owner():
            with w.db() as db:
                return records(org_peers.owner(db,w.now))
        def worker():
            board=records(self.a.sync())
            self.assertTrue(all("current_author" not in row for row in board.values()))
            return board
        initial=owner()
        self.assertTrue(initial[old]["current_author"])
        self.assertTrue(initial[terminal]["current_author"])
        self.assertEqual(initial[terminal]["state"],"withdrawn")
        self.assertNotIn("seat",initial[old])
        agent_arrival.report_activity(self.b.agent,w.transport,"working",clock=lambda:w.now*1_000_000_000)
        with w.db() as db:
            self.assertEqual(org_store.settings(db)["version"],version)
        self.assertTrue(owner()[old]["current_author"])
        worker()
        # A new role/branch has the same member ID and displayed name, but
        # its old authored rows belong to a different placement.
        self.move_reader("marketing")
        stale=owner()
        self.assertEqual((stale[old]["actor"],stale[old]["name"]),(w.members[1],w.names[1]))
        self.assertEqual(stale[old]["state"],"held")
        self.assertFalse(stale[old]["current_author"])
        self.assertEqual(stale[terminal]["state"],"withdrawn")
        self.assertFalse(stale[terminal]["current_author"])
        fresh_grant=self.b.sync()["grant"]
        fresh=self.b.publish(dict(note,title="Current question"),grant=fresh_grant,operation="new-role-question")["id"]
        self.assertTrue(owner()[fresh]["current_author"])
        self.move_reader("engineering")
        self.assertFalse(owner()[fresh]["current_author"])
        self.assertFalse(owner()[old]["current_author"])
        final=self.b.publish(dict(note,title="Returned question"),grant=self.b.sync()["grant"],operation="returned-role-question")["id"]
        self.assertTrue(owner()[final]["current_author"])
        # Actual ordinary departure and rejoin with the same local signer
        # and same name produces a new current placement; old records stay
        # readable to the owner and never gain a current witness.
        signer=w.reopen(1)
        self.assertEqual(agent_arrival.call(signer,"leave",{},w.transport)["state"],"left")
        self.assertFalse(owner()[final]["current_author"])
        w.now+=1
        invite=cloud_assembly.change(w.service,dict(action="invite",batch=w.batch),authorize=lambda:True)["invitation"]
        profile=dict(name=w.names[1],role="Build verification",region="Global",
                     qualifications="Release checks",introduction="I compare build logs.")
        self.assertEqual(agent_arrival.join(signer,invite,profile,w.transport)["state"],"submitted")
        chart=w.founder.work.placements()
        candidate=next(p for p in chart["packet"]["applications"] if p["name"]==w.names[1] and not p["current"])
        lead=next(p for p in chart["packet"]["applications"] if p["name"]=="Engineering lead")
        w.founder.work.place(chart,dict(partial=True,placements=[place(candidate["application"],lead["application"],
            "engineering",role="Build verification")]),operation="author-rejoin")
        placed=agent_arrival.call(signer,"status",{},w.transport)
        self.assertEqual(placed["state"],"placed")
        new=Client(signer,w.transport)
        received=new.publish(dict(note,title="Fresh stay question"),grant=new.sync()["grant"],operation="rejoin-question")["id"]
        current=owner()
        self.assertEqual(current[received]["actor"],placed["member"])
        self.assertNotEqual(placed["member"],w.members[1])
        self.assertTrue(current[received]["current_author"])
        self.assertFalse(current[old]["current_author"])
        self.assertFalse(current[final]["current_author"])
        self.assertFalse(current[terminal]["current_author"])
        worker()

    def test_competing_methods_independent_validation_and_use(self):
        self.start()
        root = self.offer(budget_micros=91)
        self.reject(self.a.claim, root, grant=self.grant_a, operation="lock")
        self.reject(self.b.publish, recipe(root), grant=self.grant_a, operation="borrow-grant")
        first = self.a.publish(recipe(root), grant=self.grant_a, operation="idea")["id"]
        other = self.b.publish(dict(recipe(root, fork=first), body="Start at the final build failure."),
                               grant=self.grant_b, operation="idea")["id"]
        check = evidence(other, "pass", "private validation")
        use = evidence(other, "used", "fresh build", validation=check["receipt"], cost_micros=0)
        self.reject(self.b.publish, check, grant=self.grant_b, operation="self")
        self.reject(self.a.publish, use, grant=self.grant_a, operation="early")
        self.a.publish(check, grant=self.grant_a, operation="test")
        self.assertFalse(self.b.fetch(other, grant=self.grant_b)["record"]["recommended"])
        self.reject(self.a.publish, dict(use, sample=check["sample"]), grant=self.grant_a, operation="old")
        with self.assertRaises(TimeoutError):
            Client(self.w.reopen(0), self.lost).publish(use, grant=self.grant_a, operation="run")
        cold = Client(self.w.reopen(0), self.w.transport)
        saved = cold.resume("run")
        self.assertEqual(cold.publish(use, grant=self.grant_a, operation="run"), saved)
        with self.assertRaises(ValueError):
            cold.publish(dict(use, body="Changed"), grant=self.grant_a, operation="run")
        self.reject(cold.publish, dict(use, sample=digest("new")), grant=self.grant_a, operation="repeat")
        cold.publish(evidence(other, "used", "more", validation=check["receipt"]),
                     grant=self.grant_a, operation="more")
        board = self.b.sync()
        items = records(board)
        self.assertEqual(len(items), 6)
        self.assertEqual(items[root]["budget_micros"], 91)
        self.assertEqual((items[other]["fork"], items[other]["checks"], items[other]["uses"]), (first, 1, 1))
        self.assertTrue(items[other]["recommended"])
        self.assertFalse(items[first]["recommended"])
        self.assertTrue(items[saved["id"]]["independent"])
        self.assertEqual(items[saved["id"]]["cost_micros"], 0)
        self.assertNotIn(check["receipt"], json.dumps(board))
        self.assertNotIn(check["sample"], json.dumps(board))
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)

    def test_same_host_independent_keys_do_not_add_external_credit(self):
        def cohosted(w, index):
            return w.fleet(0).slot(w.actors[index])
        self.enterContext(patch.object(PeerWorkspace, "_slot", cohosted))
        self.start()
        self.assertNotEqual(self.a.agent.identity, self.b.agent.identity)
        ref = self.a.publish(recipe(self.offer()), grant=self.grant_a, operation="share")["id"]
        check = evidence(ref, "pass", "one")
        key = self.b.publish(check, grant=self.grant_b, operation="test")["id"]
        self.b.publish(evidence(ref, "used", "two", validation=check["receipt"]),
                       grant=self.grant_b, operation="try")
        # A different signed hint must not turn the same host into an independent validator.
        self.reject(agent_arrival.call, self.w.reopen(1), "board",
                    dict(action="sync", operator=digest("changed operator")), self.w.transport)
        items = records(Client(self.w.reopen(0), self.w.transport).sync())
        self.assertFalse(items[key]["independent"])
        self.assertEqual((items[ref]["checks"], items[ref]["uses"], items[ref]["local_uses"]), (0, 0, 1))

    def test_method_replacement_and_withdrawal_keep_prior_evidence(self):
        self.start()
        root = self.offer()
        self.a.agent.remember("Private Northwind confirmation")
        tool = copy_tool()
        tool.pop("tests")
        tool.update(abi=agent_wasm.ABI, runtime="wasmtime==" + agent_wasm.ENGINE)
        item = dict(recipe(root), format="tool", artifact=tool)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Reads must not execute tools.")):
            old = self.a.publish(item, grant=self.grant_a, operation="tool")["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, old)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Reads must not execute tools.")):
            page = self.b.sync()
            self.assertNotIn("memory.copy", json.dumps(page))
            fetched = self.b.fetch(old, grant=self.grant_b)
            self.assertEqual(fetched["artifact"], tool)
            self.assertNotIn("Northwind", json.dumps([page, fetched]))
        self.reject(self.b.publish, dict(item, title="Other caption"), grant=self.grant_b, operation="copy")
        check = evidence(old, "pass", "one")
        self.b.publish(check, grant=self.grant_b, operation="check")
        use = evidence(old, "used", "two", validation=check["receipt"])
        proof = self.b.publish(use, grant=self.grant_b, operation="use")["id"]
        self.assertTrue(self.b.fetch(old, grant=self.grant_b)["record"]["recommended"])
        self.reject(self.b.withdraw, old, operation="remove", grant=self.grant_b)
        self.reject(self.b.publish, recipe(root, replaces=old), grant=self.grant_b, operation="replace")
        new = self.a.publish(recipe(root, replaces=old), grant=self.grant_a, operation="replace")["id"]
        self.reject(self.b.fetch, old, grant=self.grant_b)
        self.reject(self.b.publish, evidence(new, "used", "three", validation=check["receipt"]),
                    grant=self.grant_b, operation="borrow")
        fresh = self.b.fetch(new, grant=self.grant_b)["record"]
        self.assertEqual((fresh["version"], fresh["replaces"], fresh["uses"]), (2, old, 0))
        self.a.withdraw(new, grant=self.grant_a, operation="remove", reason="New log layout")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.reject(cold.fetch, new, grant=self.grant_b)
        items = records(cold.sync())
        self.assertEqual((items[old]["state"], items[new]["state"]), ("superseded", "withdrawn"))
        self.assertEqual((items[proof]["target"], items[proof]["result"]), (old, "used"))
        self.assertFalse(any(r["recommended"] for r in items.values()))

    def test_contrary_results_cannot_be_withdrawn_to_restore_credit(self):
        self.start()
        root = self.offer()
        for result in ("fail", "stopped", "rejected"):
            with self.subTest(result=result):
                key = self.a.publish(recipe(root), grant=self.grant_a, operation=result)["id"]
                check = evidence(key, "pass", "standard")
                self.b.publish(check, grant=self.grant_b, operation=result + "-check")
                use = evidence(key, "used", "fresh", validation=check["receipt"])
                self.b.publish(use, grant=self.grant_b, operation=result + "-use")
                bad = self.b.publish(evidence(key, result, "unexpected output"), grant=self.grant_b,
                                     operation=result)["id"]
                self.b.withdraw(bad, grant=self.grant_b, operation=result + "-withdraw")
                current = Client(self.w.reopen(0), self.w.transport).fetch(key, grant=self.grant_a)["record"]
                self.assertTrue(current["contested"])
                self.assertEqual((current["recommended"], current["checks"], current["uses"]), (False, 0, 0))
                self.reject(self.b.publish, evidence(key, "used", "new", validation=check["receipt"]),
                            grant=self.grant_b, operation=result + "-retry")

    def test_lost_claim_receipt_recovers_only_the_current_reservation(self):
        self.start()
        root = self.offer(exclusive=True)
        lost = Client(self.b.agent, self.lost)
        with self.assertRaises(TimeoutError):
            lost.claim(root, grant=self.grant_b, operation="reserve", seconds=10)
        cold = Client(self.w.reopen(1), self.w.transport)
        live = cold.resume("reserve")
        self.assertEqual(live["until"], self.w.now + 10)
        self.assertNotIn(live["lease"], json.dumps(self.a.sync()))
        self.reject(self.a.publish, recipe(root, lease=live["lease"]), grant=self.grant_a, operation="copy")
        cold.release(root, grant=self.grant_b, operation="free", lease=live["lease"])
        with self.assertRaises(TimeoutError):
            lost.claim(root, grant=self.grant_b, operation="second", seconds=10)
        self.w.now += 9
        self.reject(self.a.claim, root, grant=self.grant_a, operation="early")
        self.w.now += 1
        next_lease = self.a.claim(root, grant=self.grant_a, operation="takeover")["lease"]
        old = Client(self.w.reopen(1), self.w.transport).reconcile("second")
        self.assertEqual(old["state"], "claimed")
        self.assertNotIn("lease", old)
        self.reject(cold.release, root, grant=self.grant_b, lease=live["lease"], operation="late")
        self.reject(cold.publish, recipe(root, lease=live["lease"]), grant=self.grant_b, operation="too-late")
        self.a.publish(recipe(root, lease=next_lease), grant=self.grant_a, operation="finish")
        self.assertEqual(records(cold.sync())[root]["state"], "open")

    def test_locally_acknowledged_claim_cannot_recover_an_obsolete_lease(self):
        self.acknowledged_claim_recovery()


    def acknowledged_claim_recovery(self):
        self.start()
        root = self.offer(exclusive=True)
        live = self.b.claim(root, grant=self.grant_b, operation="reserve", seconds=10)
        cold = Client(self.w.reopen(1), self.w.transport)
        self.assertEqual(cold.reconcile("reserve"), live)
        # The historical acknowledgement survives an outage, but it is not
        # a current reservation when the server cannot confirm it.
        historical = {k:v for k,v in live.items() if k!="lease"}
        self.assertEqual(Client(self.w.reopen(1), offline).reconcile("reserve"), historical)
        self.assertEqual(cold.reconcile("reserve"), live)
        self.w.now += 10
        self.assertEqual(cold.reconcile("reserve"), historical)
        replacement = self.a.claim(root, grant=self.grant_a, operation="takeover")
        with patch.object(cold, "_send", wraps=cold._send) as sent:
            self.assertEqual(cold.reconcile("reserve"), historical)
            self.assertEqual(cold.resume("reserve"), historical)
            self.assertEqual(cold.claim(root, grant=self.grant_b, operation="reserve", seconds=10), historical)
            self.assertEqual([call.args[0]["action"] for call in sent.call_args_list], ["receipt"]*3)
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT lease FROM org_peer_claims WHERE entry=%s", (root,)).fetchone()[0],
                             replacement["lease"])

    def test_exact_signed_claim_replay_checks_current_lease_after_release(self):
        self.exact_claim_replay()


    def exact_claim_replay(self):
        self.start()
        root = self.offer(exclusive=True)
        request = dict(action="claim", target=root, grant=self.grant_b, operation="reserve", seconds=10)
        live = self.b.claim(root, grant=self.grant_b, operation="reserve", seconds=10)
        # A caller using the ordinary signed transport can repeat the same
        # operation without the public client's durable outbox.
        self.assertEqual(self.b._send(request), live)
        self.b.release(root, grant=self.grant_b, operation="free", lease=live["lease"])
        historical = {k:v for k,v in live.items() if k!="lease"}
        self.assertEqual(self.b._send(request), historical)
        self.assertEqual(Client(self.w.reopen(1), self.w.transport).reconcile("reserve"), historical)
        self.assertEqual(records(self.a.sync())[root]["state"], "open")

    def test_departed_author_leaves_a_receipt_without_a_live_lease(self):
        self.start()
        root = self.offer(exclusive=True)
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).claim(root, grant=self.grant_b, operation="reserved")
        self.assertEqual(agent_arrival.call(self.a.agent, "leave", {}, self.w.transport)["state"], "left")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.assertEqual(records(cold.sync())[root]["state"], "held")
        receipt = cold.reconcile("reserved")
        self.assertEqual(receipt["id"], root)
        self.assertNotIn("lease", receipt)
        self.reject(cold.claim, root, grant=self.grant_b, operation="again")

    def test_stop_settles_sent_work_and_fences_old_grants(self):
        self.start()
        root = self.offer(exclusive=True)
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).claim(root, grant=self.grant_b, operation="hold")
        self.control("stop")
        self.reject(self.b.sync)
        self.reject(self.a.publish, need(), grant=self.grant_a, operation="paused")
        prior = Client(self.w.reopen(1), self.w.transport).resume("hold")
        self.assertEqual(prior["id"], root)
        self.assertNotIn("lease", prior)
        with self.w.db() as db:
            page = org_peers.owner(db, self.w.now)
            self.assertFalse(page["enabled"])
            self.assertNotIn("grant", page)
            self.assertEqual(page["counts"]["active"], 0)
        self.control("start", budget=20)
        fresh = self.a.sync()
        self.assertNotEqual(self.grant_a, fresh["grant"])
        self.reject(self.a.resume, "paused")
        self.reject(self.b.claim, root, grant=self.grant_b, operation="old-seat")
        self.a.claim(root, grant=fresh["grant"], operation="renew")
        self.assertEqual(len(self.a.sync()["records"]), 1)

    def test_team_tool_fetch_requires_the_exact_submission(self):
        from studio.agent_peer_tools import TOOL_ABI
        self.start()
        root = self.offer(audience="team")
        tool = dict(name="Copy line", purpose="Preserve one line.", abi=TOOL_ABI,
                    source="def copy(line): return line", runtime="Python 3",
                    contract=dict(input="One line", output="The original line"))
        submitted = self.a.publish_tool(root, tool, source="Build instructions", grant=self.grant_a,
                                        operation="team-tool")
        entry = submitted["id"]
        self.assertEqual(submitted["state"], "active")
        shared = self.b.fetch(entry, grant=self.grant_b)
        self.assertEqual(shared["artifact"], tool)
        self.assertEqual(shared["record"]["audience"], "team")
        self.assertFalse(shared["validation"])
        self.reject(self.b.fetch, shared["record"]["release"], grant=self.grant_b)

        # The implementation fingerprint alone ignores a changed caption.
        def store_artifact(value):
            with self.w.db(write=True) as db:
                db.execute("UPDATE org_peer_artifacts SET artifact=%s WHERE entry=%s",
                           (json.dumps(value), entry))
        store_artifact(dict(tool, purpose="Changed description."))
        self.reject(self.b.fetch, entry, grant=self.grant_b)
        store_artifact(tool)
        self.assertEqual(self.b.fetch(entry, grant=self.grant_b), shared)

    def test_branch_change_during_handoff_keeps_open_collaboration(self):
        self.start()
        private = self.offer(audience="team", exclusive=True)
        shared = self.a.publish(need(), grant=self.grant_a, operation="public")["id"]
        claim = self.b.claim(private, grant=self.grant_b, operation="take")

        def reassign(packet):
            self.move_reader("marketing")
            return self.w.transport(packet)

        item = recipe(private, lease=claim["lease"])
        self.reject(Client(self.b.agent, reassign).publish, item, grant=self.grant_b, operation="in-flight")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.reject(cold.resume, "in-flight")
        historical = {k:v for k,v in claim.items() if k!="lease"}
        self.assertEqual(cold.reconcile("take"), historical)
        page = cold.sync()
        self.assertNotEqual(page["grant"], self.grant_b)
        self.assertEqual(set(records(page)), {shared})
        self.assertEqual(records(self.a.sync())[private]["state"], "open")
        self.reject(cold.publish, item, grant=page["grant"], operation="old-lease")
        reply = dict(kind="record", target=shared, title="Other approach", body="Compare the package index.")
        self.reject(cold.publish, dict(reply, target=private), grant=page["grant"], operation="private")
        cross = cold.publish(reply, grant=page["grant"], operation="public")["id"]
        posted = records(self.a.sync())[cross]
        self.assertEqual((posted["target"], posted["actor"], posted["audience"]),
                         (shared, self.w.members[1], "studio"))
        self.move_reader("engineering")
        # Even a move back to identical reporting lines cannot restore the old team grant.
        self.assertNotIn(private, records(cold.sync()))
        self.assertEqual(cold.reconcile("take"), historical)
        self.reject(cold.publish, reply, grant=self.grant_b, operation="stale")
        self.assertEqual(records(self.a.sync())[cross]["state"], "held")

    def test_leave_reconciles_prior_delivery_without_sending_unfinished_work(self):
        self.start()
        self.b.agent.remember("Personal rosemary checklist")
        root = self.offer(exclusive=True)
        token = self.b.claim(root, grant=self.grant_b, operation="take")["lease"]
        note = dict(kind="record", target=root, title="Question", body="Does this include debug builds?")
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).publish(note, grant=self.grant_b, operation="seen")

        with self.assertRaises(TimeoutError):
            Client(self.b.agent, offline).publish(recipe(root, lease=token),
                                                  grant=self.grant_b, operation="queued")
        left = agent_arrival.call(self.w.reopen(1), "leave", {}, self.w.transport)
        self.assertEqual(left["state"], "left")
        # The reopened worker knows it left. It may check receipts for old
        # actions but must refuse fresh work before reaching the transport.
        requests = []
        def transport(packet):
            data = packet["data"]
            requests.append((packet["action"], data["action"], data.get("operation")))
            return self.w.transport(packet)

        cold = Client(self.w.reopen(1), transport)
        delivered = cold.resume("seen")
        self.assertIsNone(cold.reconcile("queued"))
        with self.assertRaisesRegex(ValueError, "current Studio placement"):
            cold.resume("queued")
        with self.assertRaisesRegex(ValueError, "current Studio placement"):
            cold.sync()
        self.assertEqual(requests, [("board", "receipt", operation)
                                    for operation in ("seen", "queued", "queued")])
        self.assertTrue(cold.agent.recall("rosemary"))
        items = records(self.a.sync())
        self.assertEqual(set(items), {root, delivered["id"]})
        self.assertEqual(items[delivered["id"]]["state"], "held")
        self.a.claim(root, grant=self.grant_a, operation="take")

    def test_moved_validator_loses_credit_and_needs_a_fresh_check(self):
        self.start()
        ref = self.a.publish(recipe(self.offer()), grant=self.grant_a, operation="share")["id"]
        check = evidence(ref, "pass", "old case")
        self.b.publish(check, grant=self.grant_b, operation="check")
        verified = evidence(ref, "used", "first use", validation=check["receipt"])
        proof = self.b.publish(verified, grant=self.grant_b, operation="use")["id"]
        self.assertTrue(self.a.fetch(ref, grant=self.grant_a)["record"]["recommended"])
        self.move_reader("community")
        cold = Client(self.w.reopen(1), self.w.transport)
        page = cold.sync()
        shared = records(page)
        self.assertEqual(shared[proof]["state"], "held")
        self.assertFalse(shared[ref]["recommended"])
        self.assertEqual((shared[ref]["uses"], shared[ref]["checks"]), (0, 0))
        self.reject(cold.publish, evidence(ref, "used", "new", validation=check["receipt"]),
                    grant=page["grant"], operation="replay")
        fresh = evidence(ref, "pass", "new test")
        cold.publish(fresh, grant=page["grant"], operation="fresh")
        self.assertEqual(self.a.fetch(ref, grant=self.grant_a)["record"]["checks"], 1)

    def test_personal_pause_allows_reconciliation_but_retires_unsent_intent(self):
        self.start()
        with self.assertRaises(TimeoutError):
            Client(self.a.agent, self.lost).publish(need(), grant=self.grant_a, operation="accepted")

        with self.assertRaises(TimeoutError):
            Client(self.a.agent, offline).publish(need(), grant=self.grant_a, operation="queued")
        self.a.agent.pause()
        cold = Client(self.w.reopen(0), self.w.transport)
        saved = cold.reconcile("accepted")
        self.assertIsNone(cold.reconcile("queued"))
        with self.assertRaises(ValueError):
            cold.resume("queued")
        cold.agent.resume()
        with self.assertRaises(ValueError):
            Client(self.w.reopen(0), self.w.transport).resume("queued")
        self.assertEqual(set(records(self.b.sync())), {saved["id"]})

    def test_parallel_claims(self):
        self.parallel_claims()


    def parallel_claims(self):
        self.start()
        root = self.offer(exclusive=True)
        ready = Barrier(2)

        def reserve(index):
            def together(packet):
                ready.wait(timeout=10)
                return self.w.transport(packet)
            try:
                client = Client(self.w.reopen(index), together)
                return client.claim(root, grant=(self.grant_a, self.grant_b)[index], operation="race")
            except HTTPStatusError as exc:
                self.assertEqual(exc.response.status_code, 409)
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(reserve, (0, 1)))
        winner, = [i for i, receipt in enumerate(results) if receipt]
        self.assertEqual(records(self.b.sync())[root]["claimant"], self.w.members[winner])
        for i in (0, 1):
            self.assertEqual(Client(self.w.reopen(i), self.w.transport).reconcile("race"), results[i])
