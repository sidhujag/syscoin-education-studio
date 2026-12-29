"""Signed current history does not scan unrelated portable relay receipts."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import org_agent_relay, org_chat, org_store as store
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_metrics import advance_fixture_identity, plan_blocks
from tests import test_agent_chat as fixture

OLD = "e.id NOT IN (SELECT event FROM org_portable_relay)"
NEW = "NOT EXISTS (SELECT 1 FROM org_portable_relay rly WHERE rly.event=e.id)"


def relay_nodes(plan):
    result = []
    if plan.get("Relation Name") == "org_portable_relay":
        result.append(dict(node=plan.get("Node Type"),index=plan.get("Index Name"),
                           rows=plan.get("Actual Rows"),loops=plan.get("Actual Loops"),
                           blocks=plan_blocks(plan),rejected=plan.get("Rows Removed by Filter",0)+plan.get("Rows Removed by Index Recheck",0)))
    for child in plan.get("Plans", []):
        result += relay_nodes(child)
    return result


class PortableRelayArchiveScale(TestCase):
    def test_signed_mail_replay_and_history_with_unrelated_portable_receipts(self):
        f = setup_fixture(self, fixture.Channels())
        bob, ada, cam, dan = (f.ids[k] for k in ("Bob", "Ada", "Cam", "Dan"))
        with f.team.db() as db:
            floor = db.execute("SELECT coalesce(max(id),0) FROM org_events").fetchone()[0]
        actual = f.ada.post(bob, "Current selected report.", operation="relay-scope-current",
                            needs_reply=False)["result"]["event"]
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            hidden = store.event(db, f.team.now, ada, "handoff", "Portable fixture",
                                 "An independently retained relay source.", peer=bob, notify=True)
            org_agent_relay._record(db,"selected-portable-fixture",hidden,ada,bob,
                "fixture-source","fixture-target","question","","fixture-checksum")

        reads = {
            "inbox": lambda: f.bob.inbox()["result"],
            "replay": lambda: f.bob.events(after=floor, limit=20),
            "history": lambda: f.bob.history(person=ada, limit=20),
            "stamps": lambda: f.bob.event_stamps([actual, hidden]),
        }

        def observe():
            execute, stream = Database.execute, Database.stream
            report, values = {}, {}
            for name, read in reads.items():
                plans = []
                def inspect(db,query,params):
                    if not isinstance(query,str) or not (OLD in query or NEW in query):
                        return
                    plan=execute(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,
                                 params).fetchone()[0][0]["Plan"]
                    plans.append(dict(blocks=plan_blocks(plan),relay=relay_nodes(plan)))
                def ordinary(db,query,params=None):
                    inspect(db,query,params)
                    return execute(db,query,params)
                @contextmanager
                def buffered(db,query,params=None):
                    inspect(db,query,params)
                    with stream(db,query,params) as rows:
                        yield rows
                with patch.object(Database,"execute",ordinary),patch.object(Database,"stream",buffered):
                    values[name] = read()
                self.assertTrue(plans,name)
                relay=[item for p in plans for item in p["relay"]]
                report[name] = (sum(p["blocks"] for p in plans),
                                sum((item["rows"]+item["rejected"])*item["loops"] for item in relay))
            received={x["id"] for x in values["inbox"]["messages"]}
            self.assertIn(actual,received)
            self.assertNotIn(hidden,received)
            self.assertEqual([x["id"] for x in values["replay"]["events"]],[actual])
            self.assertEqual([x["id"] for x in values["history"]["items"]],[actual])
            self.assertEqual(set(values["stamps"]),{actual})
            return values, report

        small, baseline = observe()
        with f.team.db() as db:
            db.execute("SELECT set_config('studio.watch','off',true)")
            tail = db.execute("SELECT max(id) FROM org_events").fetchone()[0]
            count = 12000
            db.executemany("""INSERT INTO org_events(id,member_id,peer_id,kind,title,body,created_at)
                VALUES(%s,%s,%s,'handoff','Other relay','Unrelated retained message.',%s)""",
                ((tail+i+1,cam,dan,f.team.now) for i in range(count)))
            db.executemany("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s)",
                ((tail+i+1,org_chat.pair(cam,dan)) for i in range(count)))
            db.executemany("""INSERT INTO org_portable_relay
                (operation,event,sender,recipient,source,target,kind,parent,checksum,received,origin)
                VALUES(%s,%s,%s,%s,'fixture-source','fixture-target','question','','fixture-checksum',%s,'null')""",
                ((f"unrelated-relay-{i}",tail+i+1,cam,dan,f.team.now) for i in range(count)))
            advance_fixture_identity(db,"org_events")
            db.execute("ANALYZE org_events, org_chat_log, org_portable_relay")
        large, work = observe()
        self.assertEqual(large,small)
        for name,(blocks,rows) in work.items():
            initial_blocks,initial_rows=baseline[name]
            # Permit planner/index-height variation, not a full 12,000-row
            # unrelated relay scan on a signed one-message history page.
            with self.subTest(read=name):
                self.assertLessEqual(blocks,initial_blocks+64,(name,baseline,work))
                self.assertLessEqual(rows,initial_rows+32,(name,baseline,work))
