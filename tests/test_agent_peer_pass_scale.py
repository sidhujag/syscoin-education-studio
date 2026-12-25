"""Reopen only a study's exact current signed pass receipts."""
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


class PassReceipts(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as team:
            packets=[]
            lose=False

            def transport(packet):
                packets.append(packet)
                result=team.transport(packet)
                if lose and packet["action"]=="board" and packet["data"].get("action")=="publish":
                    raise OSError("Original committed pass acknowledgement lost.")
                return result

            maker=agent_peers.Client(team.reopen(0),transport)
            agent=team.reopen(1)
            grant=maker.sync()["grant"]
            root=maker.publish(need(audience="team"),grant=grant,operation="pin-root")["id"]
            first_method=echo()
            second_method=dict(first_method,name="Second checked method",source=module(
                "(drop (i32.const 1234)) (memory.copy (i32.const 32768) "
                "(i32.const 0) (local.get 0)) (local.get 0)"))

            def publish(artifact, op):
                return maker.publish(dict(recipe(root),format="tool",title=artifact["name"],artifact=artifact),
                                     grant=grant,operation=op)["id"]

            third_method=dict(first_method,name="Third checked method",source=module(
                "(drop (i32.const 5678)) (memory.copy (i32.const 32768) "
                "(i32.const 0) (local.get 0)) (local.get 0)"))
            first,second=publish(first_method,"first-method"),publish(second_method,"second-method")
            third=publish(third_method,"third-method")
            cells=[dict(input=f"Check {i}",output=f"Check {i}") for i in range(2)]

            def approve(operation):
                work.approve(agent,operation=operation,objective=team.goal,topic="Build checks",calls=0,batches=3,
                             cases=[dict(input="New example",output="New example")],checks=cells,
                             share=True,transport=transport)

            approve("pins")

            def current(operation="pins"):
                with agent.store() as db:
                    study=work.Study(agent,work._row(db,operation),
                                     db.execute("SELECT epoch FROM person").fetchone()[0],transport)
                study.snapshot()
                return study

            def measure(study, expected):
                ticks=[]
                original=agent.store

                @contextmanager
                def traced(*args,**kwargs):
                    with original(*args,**kwargs) as db:
                        db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                        try:
                            yield db
                        finally:
                            db.set_progress_handler(None,0)
                packets.clear()
                with patch.object(agent,"store",traced):
                    self.assertEqual(study.checked(),expected)
                self.assertEqual(packets,[])
                return len(ticks)

            with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as runner:
                study=current()
                self.assertEqual(study.consider(study.public[first],0),"ready")
                lose=True
                with self.assertRaises(OSError):
                    current().send()
                lose=False
                study=current()
                packets.clear()
                self.assertEqual(study.checked(),{first})
                self.assertEqual([p["data"]["action"] for p in packets],["receipt"])
                self.assertEqual(runner.call_count,1)
                # The exact local intent can settle its original receipt, not
                # publish another pass.
                packets.clear()
                self.assertEqual(current().send(),"ready")
                self.assertFalse(any(p["data"]["action"]=="publish" for p in packets))
                study=current()
                small=measure(study,{first})
                with agent.store(write=True) as db:
                    row=db.execute("SELECT * FROM peer_outbox WHERE json_extract(payload,'$.item.result')='pass'").fetchone()
                    self.assertTrue(row)
                    self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(agent_peers._PASS_INDEX,)).fetchone())
                    original=tuple(row)

                    # Keep the genuine current receipt. Large retained archive
                    # shapes use distinct operation/target references. A stale
                    # proof, other grant and other placement are also exact
                    # negatives, including unresolved local acknowledgements.
                    def archive(i, *, target=None, proof=None, binding=None, scope=None):
                        data=json.loads(row["payload"])
                        data["operation"]=f"old-{i}"
                        data["item"]["target"]=10000+i if target is None else target
                        if proof is not None:
                            data["item"]["receipt"]=proof
                        if binding is not None:
                            data["grant"]=binding
                        return (*(scope or (row["workspace"],row["reference"])),data["operation"],row["epoch"],
                                agent_store.digest(data),agent_store.encode(data),None)

                    db.executemany("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,?)",
                                   (archive(i) for i in range(12000)))
                    db.executemany("INSERT INTO peer_outbox VALUES(?,?,?,?,?,?,?)",[
                        archive(12001,target=first,proof="stale-proof"),
                        archive(12002,target=first,binding="stale-grant"),
                        archive(12003,target=first,scope=("other-workspace",row["reference"])),
                        archive(12004,target=first,scope=(row["workspace"],"other-reference")),
                    ])
                    db.execute("ANALYZE")
                mature=measure(study,{first})
                self.assertLess(mature,small+20)

                # Restored indexless image remains readable without schema
                # changes or new acknowledgements. A new actual publication
                # intent, not a read, installs the sparse index again.
                with agent.store(write=True) as db:
                    db.execute("DROP INDEX "+agent_peers._PASS_INDEX)
                    db.execute("ANALYZE")
                old=measure(study,{first})
                self.assertGreater(old,mature*20)
                with agent.store() as db:
                    self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(agent_peers._PASS_INDEX,)).fetchone())
                    self.assertEqual(tuple(db.execute("SELECT * FROM peer_outbox WHERE operation=?",(original[2],)).fetchone()),original)
                self.assertEqual(study.consider(study.public[second],0),"ready")
                pending=current()
                install=agent_peers._index_passes
                def interrupted(db):
                    install(db)
                    raise RuntimeError("Local writer interrupted")
                packets.clear()
                with patch.object(agent_peers,"_index_passes",side_effect=interrupted):
                    with self.assertRaisesRegex(RuntimeError,"Local writer interrupted"):
                        pending.send()
                self.assertEqual(packets,[])
                with agent.store() as db:
                    self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(agent_peers._PASS_INDEX,)).fetchone())
                    self.assertFalse(db.execute("SELECT 1 FROM peer_outbox WHERE operation=?",
                                                (pending.progress["pending"]["operation"],)).fetchone())
                self.assertEqual(current().send(),"ready")
                study=current()
                self.assertLess(measure(study,{first,second}),small+30)
                self.assertEqual(runner.call_count,2)

                # A new genuine pass publication with the index already
                # installed must not submit repeated schema DDL.
                self.assertEqual(study.consider(study.public[third],0),"ready")
                trace=[]
                original_store=agent.store
                @contextmanager
                def traced(*args,**kwargs):
                    with original_store(*args,**kwargs) as db:
                        db.set_trace_callback(trace.append)
                        try:yield db
                        finally:db.set_trace_callback(None)
                with patch.object(agent,"store",traced):
                    self.assertEqual(current().send(),"ready")
                self.assertTrue(any("INSERT INTO peer_outbox" in query for query in trace))
                self.assertFalse(any("CREATE INDEX" in query and agent_peers._PASS_INDEX in query for query in trace))
                study=current()
                self.assertEqual(study.checked(),{first,second,third})
                self.assertEqual(runner.call_count,3)
                reader=agent_peers.Client(agent,transport)
                third_pass=next(r["id"] for r in study.public.values() if r["target"]==third and r["result"]=="pass")
                reader.withdraw(third_pass,grant=study.binding["grant"],operation="withdraw-third")
                study=current()

                # The current signed board can withdraw the exact pass. A
                # suspended local validation also cannot open an older receipt.
                pass_id=next(r["id"] for r in study.public.values() if r["target"]==first and r["result"]=="pass")
                reader=agent_peers.Client(agent,transport)
                reader.withdraw(pass_id,grant=study.binding["grant"],operation="withdraw-first")
                study=current()
                measure(study,{second})
                with agent.store(write=True) as db:
                    methods.suspend(db,agent.actor,second_method,objective=study.goal,
                                    reason="Retired.",request_id="suspend-second",now=team.now)
                measure(current(),set())
                team.share(False)
                team.share(True)
                with self.assertRaises(ValueError):
                    current()
                approve("new-grant")
                measure(current("new-grant"),set())
                self.assertEqual(runner.call_count,3)
            team.service.swarm.org_api_request.assert_not_called()
            print("Study current pass SQL VM ticks:",small,mature,old)

    def test_current_pass_receipts_seek_exact_pairs(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_pass_receipts_seek_exact_pairs_postgres(self):
        self.exercise(True)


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
                self.assertEqual(counts["visited"],6001)
                self.assertLessEqual(counts["peak"],3)
                self.assertEqual(packets,[])

                # The indexless restored image still uses the streaming
                # filter: all original archive rows are visited, but not held.
                with agent.store(write=True) as db:
                    db.execute("DROP INDEX "+agent_peers._PASS_INDEX)
                counts.update(live=0,peak=0,visited=0)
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
