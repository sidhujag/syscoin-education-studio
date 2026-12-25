"""Keep only exact current pass receipts across the personal store boundary."""
from contextlib import contextmanager
import json
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_peer_tools as methods, agent_peer_work as work
from studio import agent_peers, agent_store, agent_wasm
from tests.peer_workspace import peer_workspace
from tests.test_agent_peer_tools import echo
from tests.test_agent_tools import module
from tests.test_peer_records import need, recipe


class PassHistory(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as team:
            packets = []
            def transport(packet):
                packets.append(packet)
                return team.transport(packet)

            maker = agent_peers.Client(team.reopen(0),transport)
            agent = team.reopen(1)
            reader = agent_peers.Client(agent,transport)
            grant = maker.sync()["grant"]
            root = maker.publish(need(audience="team"),grant=grant,operation="passes-root")["id"]
            artifact = echo()
            other = dict(artifact,name="Second copy helper",source=module(
                "(drop (i32.const 88)) (memory.copy (i32.const 32768) "
                "(i32.const 0) (local.get 0)) (local.get 0)"))

            def publish(tool,op):
                return maker.publish(dict(recipe(root),format="tool",title=tool["name"],artifact=tool),
                                     grant=grant,operation=op)["id"]

            first,second = publish(artifact,"passes-first"),publish(other,"passes-other")
            cells = [dict(input=f"Check {i}",output=f"Check {i}") for i in range(2)]
            work.approve(agent,operation="passes",objective=team.goal,topic="Build checks",calls=0,batches=2,
                         cases=[dict(input="New example",output="New example")],checks=cells,
                         share=True,transport=transport)

            def current():
                with agent.store() as db:
                    study = work.Study(agent,work._row(db,"passes"),
                                      db.execute("SELECT epoch FROM person").fetchone()[0],transport)
                study.snapshot()
                return study

            # Deterministic test runner only. The actual local pin, signed
            # pass publication and receipt transactions remain genuine.
            def copy(source,contract,inputs,**options):
                return dict(cases=[dict(value=v,fuel=1) for v in inputs],
                            module_sha256=agent_store.digest(source),elapsed_ns=1)

            with patch.object(agent_wasm,"run",side_effect=copy) as runner:
                for target in (first,second):
                    study = current()
                    self.assertEqual(study.consider(study.public[target],0),"ready")
                    self.assertEqual(current().send(),"ready")
                study = current()
                packets.clear()
                self.assertEqual(study.checked(),{first,second})
                self.assertEqual(packets,[])
                prior = next(r for r in study.public.values() if r["kind"]=="evidence"
                             and r["target"]==second and r["actor"]==study.binding["member"] and r["result"]=="pass")
                reader.withdraw(prior["id"],grant=study.binding["grant"],operation="passes-withdraw",
                                reason="Earlier check retired.")
                study = current()
                packets.clear()
                expected = study._passes()
                self.assertEqual(set(expected),{first})
                self.assertEqual(packets,[])

                with agent.store(write=True) as db:
                    for target in (first,second):
                        row = db.execute("""SELECT * FROM peer_outbox WHERE json_extract(payload,'$.item.target')=?
                            AND json_extract(payload,'$.item.result')='pass'""",(target,)).fetchone()
                        payload,result = json.loads(row["payload"]),json.loads(row["result"])
                        if target==first:
                            current_op = row["operation"]
                        # Retain old acknowledged passes of the current target
                        # AND obsolete target, including unresolved old ACKs.
                        # No new board action or authority comes from history.
                        for i in range(6000):
                            op = f"retained-pass-{target}-{i}"
                            value = dict(payload,operation=op)
                            receipt = None if target==second and i%2 else agent_store.encode(
                                dict(result,id=result["id"]+10000+i))
                            db.execute("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,?)",
                                       (row["workspace"],row["reference"],op,row["epoch"],agent_store.digest(value),
                                        agent_store.encode(value),receipt))
                    db.execute("ANALYZE")

                # Deterministically count live rows of the actual receipt
                # cursor, rather than relying on wall time or RSS sampling.
                counts = dict(live=0,peak=0,visited=0)
                class Row:
                    def __init__(self,row):
                        self.row = row
                        counts["live"] += 1
                        counts["visited"] += 1
                        counts["peak"] = max(counts["peak"],counts["live"])
                    def __iter__(self):
                        return iter(self.row)
                    def __del__(self):
                        counts["live"] -= 1

                class Counted:
                    def __init__(self,db):
                        self.db = db
                    def __getattr__(self,name):
                        return getattr(self.db,name)
                    def execute(self,sql,*args):
                        cursor = self.db.execute(sql,*args)
                        if "SELECT operation,json_extract(result,'$.id')" in sql:
                            return (Row(row) for row in cursor)
                        return cursor

                original = agent.store
                @contextmanager
                def counted(*,write=False):
                    self.assertFalse(write)
                    with original() as db:
                        changes = db.total_changes
                        version = db.execute("PRAGMA schema_version").fetchone()[0]
                        yield Counted(db)
                        self.assertEqual(db.total_changes,changes)
                        self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],version)

                packets.clear()
                with patch.object(agent,"store",counted):
                    self.assertEqual(agent_store.encode(study._passes()),agent_store.encode(expected))
                self.assertEqual(counts["visited"],12002)
                self.assertLessEqual(counts["peak"],3)
                self.assertEqual(packets,[])

                # Simulate a lost local acknowledgement of a genuinely
                # committed current pass. Recover only that exact receipt.
                with agent.store(write=True) as db:
                    db.execute("UPDATE peer_outbox SET result=NULL WHERE operation=?",(current_op,))
                packets.clear()
                self.assertEqual(study._passes(),expected)
                self.assertEqual([(p["data"]["action"],p["data"]["operation"]) for p in packets],
                                 [("receipt",current_op)])
                with agent.store(write=True) as db:
                    methods.suspend(db,agent.actor,artifact,objective=study.goal,now=team.now,
                                    request_id="passes-suspend-current",reason="Retired current check.")
                packets.clear()
                self.assertEqual(study.checked(),set())
                self.assertEqual(packets,[])
                self.assertEqual(runner.call_count,2)
            team.service.swarm.org_api_request.assert_not_called()

    def test_current_passes_do_not_retain_acknowledged_history(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_passes_do_not_retain_acknowledged_history_postgres(self):
        self.exercise(True)
