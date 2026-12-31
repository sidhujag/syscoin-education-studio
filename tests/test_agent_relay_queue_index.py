"""Offline SQLite coverage for the actual personal relay queue reader."""
from contextlib import nullcontext
import sqlite3
from types import SimpleNamespace
from unittest import TestCase

from studio import agent_relay


class RelayQueueIndex(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        agent_relay._install(self.db)
        # The disconnected exchange path uses the same queue query as a live
        # sync, then returns its original state rather than sending anything.
        self.agent = SimpleNamespace(_studio=None, store=lambda: nullcontext(self.db))

    def insert(self, rows):
        self.db.executemany("""INSERT INTO relay_out(operation,workspace,actor,revision,peer,target,nonce,kind,
            parent,checksum,subject,body,state,reason,created,reserved) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ((key,"workspace","actor",1,"peer","token","nonce","question","","checksum",
              "Synthetic subject","Synthetic question.",state,"",0,0) for key,state in rows))

    def project(self, only=None):
        work = 0

        def tick():
            nonlocal work
            work += 1
            return 0

        changes = self.db.total_changes
        self.db.set_progress_handler(tick,1)
        try:
            result = agent_relay.exchange(self.agent,only=only)
        finally:
            self.db.set_progress_handler(None,0)
        self.assertEqual(self.db.total_changes,changes)
        return result,work

    @staticmethod
    def expected(rows):
        return [dict(operation=key,state=state,reason="Resume and reconnect to Studio.")
                for key,state in rows]

    def test_repeated_setup_needs_no_schema_writes(self):
        self.insert([("ready","queued")])
        statements=[]
        self.db.set_trace_callback(statements.append)
        try:
            agent_relay._install(self.db)
        finally:
            self.db.set_trace_callback(None)
        self.assertFalse([sql for sql in statements if sql.lstrip().upper().startswith(("CREATE ","ALTER ","DROP "))])
        self.assertEqual(self.project()[0],self.expected([("ready","queued")]))

    def test_retained_history_is_not_examined_for_pending_queue(self):
        states = ("delivered","received","accepted","answered","declined")
        pending = [("early","queued"),("receipt","unknown"),("review","held"),("latest","queued")]
        self.insert(pending[:2])
        self.insert((f"history-{n}",states[n%len(states)]) for n in range(3000))
        self.insert(pending[2:3])
        self.insert((f"history-{n}",states[n%len(states)]) for n in range(3000,6000))
        self.insert([("grey",None),("unsupported","other"),pending[-1]])
        # Literal insertion order, not alphabetical state or operation order.
        self.db.execute("ANALYZE")
        actual,work = self.project()
        self.assertEqual(actual,self.expected(pending))
        self.assertLessEqual(work,1000)
        for item in pending:
            with self.subTest(operation=item[0]):
                actual,work = self.project(item[0])
                self.assertEqual(actual,self.expected([item]))
                self.assertLessEqual(work,1000)
        for key in ("history-0","history-5999","grey","unsupported","missing"):
            with self.subTest(operation=key):
                actual,work = self.project(key)
                self.assertEqual(actual,[])
                self.assertLessEqual(work,1000)

        # Existing install is idempotent, and settling/reopening an exact row
        # updates the index through ordinary state changes.
        agent_relay._install(self.db)
        self.db.execute("UPDATE relay_out SET state='delivered' WHERE operation IN (?,?,?,?)",
                        [key for key,_ in pending])
        actual,work = self.project()
        self.assertEqual(actual,[])
        self.assertLessEqual(work,1000)
        self.db.execute("UPDATE relay_out SET state='held' WHERE operation='receipt'")
        actual,work = self.project()
        self.assertEqual(actual,self.expected([("receipt","held")]))
        self.assertLessEqual(work,1000)

    def test_dense_active_queue_streams_original_fifo(self):
        states = ("held","queued","unknown")
        pending = [(f"pending-{n:04d}",states[n%len(states)]) for n in range(1000,0,-1)]
        self.insert(pending)
        # The single eligible expression key avoids sorting every active row
        # by its original rowid; a named operation must still use the unique key
        # rather than traversing that dense partial index.
        for analyzed in (False,True):
            with self.subTest(analyzed=analyzed):
                if analyzed:
                    self.db.execute("ANALYZE")
                actual,work = self.project()
                self.assertEqual(actual,self.expected(pending))
                self.assertLessEqual(work,32*len(pending)+500)
                for item in (pending[0],pending[len(pending)//2],pending[-1]):
                    actual,work = self.project(item[0])
                    self.assertEqual(actual,self.expected([item]))
                    self.assertLessEqual(work,120)
                for key in ("missing",""):
                    actual,work = self.project(key)
                    self.assertEqual(actual,[])
                    self.assertLessEqual(work,120)
        self.insert([("retired","delivered"),("grey",None),("unsupported","other")])
        self.db.execute("ANALYZE")
        for key in ("retired","grey","unsupported"):
            actual,work = self.project(key)
            self.assertEqual(actual,[])
            self.assertLessEqual(work,120)
        actual,work = self.project()
        self.assertEqual(actual,self.expected(pending))
        self.assertLessEqual(work,32*len(pending)+500)

    def test_never_configured_relay_has_no_queue(self):
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        agent = SimpleNamespace(_studio=None,store=lambda: nullcontext(fresh))
        self.assertEqual(agent_relay.exchange(agent),[])
        self.assertEqual(agent_relay.exchange(agent,only="missing"),[])
