"""Exact portable selection sync seeks the operation before relay fallback."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_relay, agent_store
from studio.agent import Agent
from studio.client_connector import operation_key


class Store:
    def __init__(self,retained):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        for prefix in ("CREATE TABLE person (","CREATE TABLE memories (","CREATE TABLE selected (",
                       "CREATE INDEX selected_withdrawals "):
            self.db.execute(next(sql for sql in agent_store._SCHEMA if sql.startswith(prefix)))
        # Same existing secondary point lookup created in the actual
        # fresh personal store, with no new output queue index.
        self.db.execute("CREATE INDEX agent_selected_ref ON selected(ref,kind,state)")
        self._binding=SimpleNamespace(workspace="a"*32,actor="b"*32,identity="c"*32,revision=1)
        self._studio=None
        self.db.execute("INSERT INTO person VALUES(1,?,?,?,?,1,0)",
                        (self._binding.identity,self._binding.actor,"Worker","{}"))
        self.keys={}
        states=["shared" if i%2 else "withdrawn" for i in range(retained)]
        states+=["held","queued","withdrawing","unknown"]
        for i,state in enumerate(states):
            ref=format(i+1,"032x")
            text=f"Synthetic note {i}."
            self.db.execute("INSERT INTO memories(id,text,provenance,created) VALUES(?,?,?,?)",(ref,text,"personal",i+1))
            key=operation_key(self._binding,"memory",ref)
            self.db.execute("INSERT INTO selected VALUES(?,?,?,?,?,?,?,?,?)",
                (key,"memory",ref,agent_store.digest(dict(text=text)),self._binding.workspace,
                 self._binding.revision,state,"",i+1))
            if i>=retained or i<2:
                self.keys[state]=key
        self.db.commit()
        self.blocks=0

    @contextmanager
    def store(self,write=False):
        if write:
            raise AssertionError("Paused/disconnected selection must not write.")
        yield self

    def execute(self,sql,args=()):
        if sql.lstrip().startswith("SELECT * FROM selected"):
            return self._selection(sql,args)
        return self.db.execute(sql,args)

    def _selection(self,sql,args):
        self.blocks=0
        def progress():
            self.blocks+=1
            return 0
        self.db.set_progress_handler(progress,100)
        try:
            yield from self.db.execute(sql,args)
        finally:
            self.db.set_progress_handler(None,0)

    def snapshot(self):
        return [tuple(r) for r in self.db.execute("SELECT * FROM selected ORDER BY rowid")]


class NoTransport:
    def __getattr__(self,name):
        raise AssertionError("No external action: "+name)


class SelectionSync(TestCase):
    def make_store(self,retained):
        store=Store(retained)
        self.addCleanup(store.db.close)
        return store

    def check(self,store,only,expected,*,assigned=None,relay=False):
        before=store.db.total_changes
        response=[dict(operation="synthetic-relay",state="queued")]
        with patch.object(agent_relay,"exchange",return_value=response) as exchange:
            result=Agent._sync(store,only,assigned=assigned)
            self.assertEqual(result,expected+(response if relay else []))
            if relay:
                if only is None:
                    exchange.assert_called_once_with(store)
                else:
                    exchange.assert_called_once_with(store,only=only,assigned=assigned)
            else:
                exchange.assert_not_called()
        self.assertEqual(store.db.total_changes,before)
        return store.blocks

    def test_named_operation_uses_existing_primary_key(self):
        for retained in (1000,10000):
            store=self.make_store(retained)
            before=store.snapshot()
            for paused in (False,True):
                store._studio=NoTransport() if paused else None
                store.db.execute("UPDATE person SET paused=?",(int(paused),))
                store.db.commit()
                for state in ("held","queued","withdrawing","unknown","shared","withdrawn","missing"):
                    with self.subTest(retained=retained,paused=paused,state=state):
                        key=store.keys.get(state,"f"*64)
                        eligible=state in ("held","queued","withdrawing","unknown")
                        expected=[dict(operation=key,state=state,reason="Resume and reconnect before transferring.")] if eligible else []
                        guard=lambda db:False
                        blocks=self.check(store,key,expected,assigned=guard,relay=not eligible)
                        self.assertLessEqual(blocks,2)
            self.assertEqual(store.snapshot(),before)

    def test_all_pending_and_invalid_named_preserve_exact_order(self):
        store=self.make_store(1000)
        before=store.snapshot()
        expected=[dict(operation=store.keys[state],state=state,reason="Resume and reconnect before transferring.")
                  for state in ("held","queued","withdrawing","unknown")]
        self.check(store,None,expected,relay=True)
        store._studio=NoTransport()
        store.db.execute("UPDATE person SET paused=1")
        store.db.commit()
        self.check(store,None,expected,relay=True)
        for invalid in (0,b"operation",""):
            with patch.object(agent_relay,"exchange",side_effect=AssertionError("No relay on invalid identifier")):
                with self.assertRaises(ValueError):
                    Agent._sync(store,invalid)
        self.assertEqual(store.snapshot(),before)
