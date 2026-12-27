"""Current owner inspection of the append-only signed tool decision audit."""
import os
from types import MethodType, SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import agent_wasm, cloud, cloud_identity, cloud_inspection, org_store, org_tool_review
from studio.agent_peers import Client
from tests.independent_fixtures import current
from tests.peer_workspace import peer_workspace
from tests.native_pg_metrics import measure_reads,index_exists,advance_fixture_identity
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import HTTPStatusError, need, records


_INDEX = "agent_tool_actor_audit"


class DecisionHistory(TestCase):
    def test_owner_profile_seeks_current_member_decisions(self):
        w = self.enterContext(peer_workspace())
        self.enterContext(patch.object(agent_wasm, "run", side_effect=AssertionError("Read or reject only.")))
        self.enterContext(patch.object(cloud, "time", SimpleNamespace(time=lambda: w.now)))
        if not hasattr(w.service, "handle"):
            w.service.handle = MethodType(cloud.Service.handle, w.service)
        owner = cloud_identity.Principal("owner@example.invalid", "owner", w.now+9000, w.now+3000)
        w.service.identity = Mock()
        w.service.identity.validate.return_value = owner
        a, b = (Client(x, w.transport) for x in w.agents)
        eng, mkt = (Client(w.leads[sector], w.transport) for sector in ("engineering", "marketing"))
        old, other, empty = (client.sync()["actor"] for client in (eng, mkt, a))

        def indexed(db):
            return index_exists(db,_INDEX)

        def proposal(author, op, root=None):
            if root is None:
                root = author.publish(need(), grant=author.sync()["grant"], operation="root-"+op)["id"]
            draft = dict(kind="contribution", title="Check the first missing target", body="Read the missing-target line.",
                         source="Local build instructions", format="tool", target=root, artifact=echo())
            key = author.publish(draft, grant=author.sync()["grant"], operation="proposal-"+op)["id"]
            return root, key

        def reject(manager, key, op):
            snap = manager.sync()
            card = records(snap)[key]
            self.assertEqual(card["review"]["awaiting"], snap["actor"])
            self.assertEqual(manager.review_tool(card, grant=snap["grant"], operation="reject-"+op,
                decision="reject", reason="Retained independent review.")["state"], "rejected")

        def profile(actor, status=200):
            history=[]
            original,decisions=cloud_inspection.view,cloud_inspection._decisions
            def decision_work(db,member):
                with measure_reads() as work:
                    result=decisions(db,member)
                history.append(work.blocks)
                return result
            def read(db,*args):
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                return original(db,*args)

            with patch.object(cloud_inspection, "view", side_effect=read), patch.object(
                    cloud_inspection, "_decisions", side_effect=decision_work):
                response = w._http.get(f"/api/studio?op=member-inspection&member={actor}",
                    headers={"X-Studio-Request":"1", "Origin":w.service.config.origin})
            self.assertEqual(response.status_code, status, response.text)
            return response.json(), history[0] if history else 0

        # Genuine retained decisions by an active manager, including a full
        # latest-six window, then newer work on another current reporting line.
        dates = []
        for i in range(7):
            w.now += 1
            _, key = proposal(a, f"old-{i}")
            reject(eng, key, f"old-{i}")
            dates.append(w.now)
        w.now += 1
        chart = w.founder.work.placements()
        plan = current(chart["packet"])
        lead, = [p for p in plan.values() if p["manager"]=="founder" and p["sector"]=="marketing"]
        plan[w.names[1]].update(sector="marketing", manager=lead["application"])
        self.assertGreater(w.founder.work.place(chart, dict(placements=list(plan.values())),
            operation="new-reporting-line")["changed"], 0)
        w.now += 1
        root, key = proposal(b, "newer")
        reject(mkt, key, "newer")
        expected = profile(old)[0]
        self.assertEqual([d["at"] for d in expected["decisions"]], dates[:0:-1])
        self.assertEqual([d["action"] for d in expected["decisions"]], ["reject"]*6)
        self.assertNotIn("Retained independent review", str(expected))
        self.assertEqual(profile(empty)[0]["decisions"], [])

        # A pre-index workspace remains readable without DDL. Even a failed
        # real signed submission rolls the index back with the proposal.
        with w.db(write=True) as db:
            db.execute(f"DROP INDEX IF EXISTS {_INDEX}")
            before = db.execute("SELECT count(*) FROM org_peer_entries").fetchone()[0]
        self.assertEqual(profile(old)[0], expected)
        with w.db() as db:
            self.assertFalse(indexed(db))
        # Obtain a fresh signed request but fail the downstream review insert
        # after the ordinary writer's schema migration inside that transaction.
        grant = b.sync()["grant"]
        item = dict(kind="contribution", title="Reject this test transaction", body="Local test only.",
                    source="Local build instructions", format="tool", target=root, artifact=echo())
        with patch.object(org_tool_review, "start", side_effect=org_store.Conflict("Test rollback.")):
            with self.assertRaises(HTTPStatusError):
                b.publish(item, grant=grant, operation="abort-migration")
        with w.db() as db:
            self.assertFalse(indexed(db))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_entries").fetchone()[0], before)
        _, key = proposal(b, "normal-migration", root)
        reject(mkt, key, "normal-migration")
        with w.db() as db:
            self.assertFalse(indexed(db))
        with w.db(write=True) as db:
            db.execute(f"CREATE INDEX {_INDEX} ON agent_tool_decisions(actor)")
            migrated=indexed(db)

        # Scale the already proven terminal receipt shape with distinct past
        # rejected proposals, their artifacts, frozen review routes and audit
        # rows. No executable tool or active review is manufactured.
        with w.db(write=True) as db:
            fields = "goal,actor,seat,name,created,kind,target,audience,circle,details,state,reason,changed"
            top = db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            entry = tuple(db.execute(f"SELECT {fields} FROM org_peer_entries WHERE id=%s", (key,)).fetchone())
            artifact = db.execute("SELECT artifact FROM org_peer_artifacts WHERE entry=%s", (key,)).fetchone()[0]
            review = tuple(db.execute("SELECT kind,version,author,digest,reviewers FROM org_tool_reviews WHERE kind='peer' AND tool=%s", (str(key),)).fetchone())
            decision = tuple(db.execute("SELECT version,actor,decision,reason,digest,evidence,fallback,created FROM agent_tool_decisions WHERE tool=%s", (f"peer-{key}",)).fetchone())
            ids = range(top+1, top+4001)
            db.executemany(f"INSERT INTO org_peer_entries(id,{fields}) VALUES({','.join(['%s']*14)})", ((i,*entry) for i in ids))
            db.executemany("INSERT INTO org_peer_artifacts VALUES(%s,%s)", ((i,artifact) for i in ids))
            db.executemany("INSERT INTO org_tool_reviews VALUES(%s,%s,%s,%s,%s,%s)", ((review[0],str(i),*review[1:]) for i in ids))
            db.executemany("""INSERT INTO agent_tool_decisions
                (tool,version,actor,decision,reason,digest,evidence,fallback,created)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""", ((f"peer-{i}",*decision) for i in ids))
            db.execute("ANALYZE agent_tool_decisions,org_peer_entries,org_peer_artifacts,org_tool_reviews")
            advance_fixture_identity(db,"org_peer_entries")
        actors = (old, other, empty)
        modern = {actor:profile(actor) for actor in actors}
        self.assertEqual(modern[old][0], expected)
        self.assertEqual(len(modern[other][0]["decisions"]), 6)
        self.assertEqual(modern[empty][0]["decisions"], [])
        with w.db(write=True) as db:
            db.execute(f"DROP INDEX IF EXISTS {_INDEX}")
            db.execute("ANALYZE agent_tool_decisions,org_peer_entries,org_peer_artifacts,org_tool_reviews")
        legacy = {actor:profile(actor) for actor in actors}
        for actor in actors:
            self.assertEqual(modern[actor][0], legacy[actor][0])
        # Actual old implementation fails the bounded historical-work gate.
        # No wall-clock assumption or exact EXPLAIN shape.
        self.assertLess(modern[old][1], legacy[old][1]//2, (modern[old][1],legacy[old][1]))
        self.assertLess(modern[empty][1], legacy[empty][1]//2, (modern[empty][1],legacy[empty][1]))
        self.assertLessEqual(modern[other][1], legacy[other][1]+5)
        self.assertTrue(migrated)
        with w.db() as db:
            self.assertFalse(indexed(db))
        w.service.identity.validate.return_value = cloud_identity.Principal("viewer@example.invalid", "viewer", w.now+9000, w.now+3000)
        profile(old, 403)
        w.service.swarm.org_api_request.assert_not_called()
