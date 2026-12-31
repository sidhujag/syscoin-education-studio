"""Only exact current callback outputs are needed by the local reservation."""
import sqlite3
from types import SimpleNamespace as S
from unittest import TestCase

from studio import agent_session_tools as callbacks, agent_session_skills as skills
from studio import agent_store, agent_tools, agent_wasm
from studio import client_session_api as inspect


class _Observed(sqlite3.Connection):
    def execute(self, statement, parameters=()):
        cursor=super().execute(statement,parameters)
        if statement.lstrip().startswith("SELECT") and "FROM agent_session_callbacks WHERE request=?" in statement:
            rows=cursor.fetchall()
            self.transferred.append(sum(len(row["output"].encode()) for row in rows if row["output"] is not None))
            return rows
        return cursor


class CallbackProjection(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:",factory=_Observed)
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.transferred=[]
        # Exact legal maximum raw string result of a private typed tool.
        # JSON escapes expand it; both existing writer validators accept it.
        value=chr(92)*4096
        raw=agent_wasm.encode(value,"string",output=True)
        agent_tools._plain(raw,agent_wasm.LIMITS["output_bytes"],allow_empty=True)
        self.answer=agent_store.text(agent_store.encode(dict(ok=True,value=value)),16384)
        self.assertEqual(agent_store.text(self.answer,65536),self.answer)
        self.read=agent_store.text(agent_store.encode(dict(current_turn=dict(id="turn",status="waiting"),
                                      operations=inspect.operations())),65536)

    def calls(self, start, count, read=False):
        q=inspect.Request("session","root","/v1/agents/sessions/session") if read else S(name="skill_fixture")
        return [("turn",f"call-{i}",q) for i in range(start,start+count)]

    def reserve(self, calls, stamp):
        return callbacks._reserve(self.db,"fixture-request",calls,agent_store.digest(stamp))

    def stored(self):
        return [tuple(row) for row in self.db.execute("SELECT * FROM agent_session_callbacks ORDER BY request,call_id")]

    def complete(self, calls, stamp, output, accepted):
        self.assertEqual(self.reserve(calls,stamp),({},False))
        for _,key,_ in calls:
            self.db.execute("UPDATE agent_session_callbacks SET output=? WHERE request=? AND call_id=?",
                            (output,"fixture-request",key))
        if accepted:
            self.db.execute("UPDATE agent_session_callbacks SET accepted=1 WHERE request=? AND stamp=?",
                            ("fixture-request",agent_store.digest(stamp)))

    def test_current_batch_does_not_transfer_other_saved_outputs(self):
        size=len(self.answer.encode())
        read_size=len(self.read.encode())
        self.assertGreater(size,8000)
        # Seven ordinary skill batches and two read batches are legal.
        for start in range(0,28,skills.MAX_CALLS):
            self.complete(self.calls(start,4),f"skill-{start}",self.answer,True)
        for start in (100,104):
            self.complete(self.calls(start,4,True),f"read-{start}",self.read,True)
        other=self.calls(28,1)
        self.assertEqual(callbacks._reserve(self.db,"other-request",other,agent_store.digest("other")),({},False))
        self.db.execute("UPDATE agent_session_callbacks SET output=?,accepted=1 WHERE request=? AND call_id=?",
                        (self.answer,"other-request","call-28"))
        before=self.stored()
        calls=self.calls(28,4)
        self.assertEqual(self.reserve(calls,"skill-28"),({},False))
        with self.subTest(batch="new"):
            self.assertEqual(self.db.transferred[-1],0,"Fresh batch transferred unrelated completed callback outputs.")
        current_ids={key for _,key,_ in calls}
        self.assertEqual([row for row in self.stored() if row[0]!="fixture-request" or row[1] not in current_ids],before)
        for _,key,_ in calls:
            self.db.execute("UPDATE agent_session_callbacks SET output=? WHERE request=? AND call_id=?",
                            (self.answer,"fixture-request",key))
        saved=self.stored()
        expected={key:self.answer for _,key,_ in calls}
        self.assertEqual(self.reserve(calls,"skill-28"),(expected,False))
        with self.subTest(batch="replay",accepted=self.db.execute("SELECT accepted FROM agent_session_callbacks WHERE request='fixture-request' AND call_id='call-28'").fetchone()[0]):
            self.assertEqual(self.db.transferred[-1],4*size)
        self.assertEqual(self.stored(),saved)
        self.db.execute("UPDATE agent_session_callbacks SET accepted=1 WHERE request=? AND stamp=?",
                        ("fixture-request",agent_store.digest("skill-28")))
        saved=self.stored()
        self.assertEqual(self.reserve(calls,"skill-28"),(expected,True))
        with self.subTest(batch="replay",accepted=self.db.execute("SELECT accepted FROM agent_session_callbacks WHERE request='fixture-request' AND call_id='call-28'").fetchone()[0]):
            self.assertEqual(self.db.transferred[-1],4*size)
        self.assertEqual(self.stored(),saved)
        read=self.calls(100,4,True)
        self.assertEqual(self.reserve(read,"read-100"),({key:self.read for _,key,_ in read},True))
        with self.subTest(batch="read replay"):
            self.assertEqual(self.db.transferred[-1],4*read_size)
        for extra in (self.calls(32,1),self.calls(108,1,True)):
            with self.assertRaises(ValueError):
                self.reserve(extra,"new")
            self.assertEqual(self.stored(),saved)

    def test_exact_replay_and_mixed_callbacks_keep_existing_rejections(self):
        calls=self.calls(0,2)+self.calls(2,2,True)
        self.assertEqual(self.reserve(calls,"mixed"),({},False))
        initial=self.stored()
        with self.assertRaises(ValueError):
            self.reserve(calls,"mixed")
        self.assertEqual(self.stored(),initial)
        for _,key,q in calls:
            self.db.execute("UPDATE agent_session_callbacks SET output=? WHERE request=? AND call_id=?",
                            (self.read if isinstance(q,inspect.Request) else self.answer,"fixture-request",key))
        # Damaged mixed acknowledgement is rejected rather than replayed.
        self.db.execute("UPDATE agent_session_callbacks SET accepted=1 WHERE call_id='call-0'")
        saved=self.stored()
        for selected,stamp in ((calls,"mixed"),(calls,"changed"),(calls[:1]+self.calls(8,1),"mixed")):
            with self.assertRaises(ValueError):
                self.reserve(selected,stamp)
            self.assertEqual(self.stored(),saved)
        self.db.execute("UPDATE agent_session_callbacks SET accepted=0 WHERE call_id='call-0'")
        expected={key:self.read if isinstance(q,inspect.Request) else self.answer for _,key,q in calls}
        saved=self.stored()
        self.assertEqual(self.reserve(calls,"mixed"),(expected,False))
        self.assertEqual(self.stored(),saved)
        for selected,stamp in ((calls,"changed"),(calls[:1],"different-subset-stamp"),
                               (calls[:1]+self.calls(8,1),"mixed")):
            with self.assertRaises(ValueError):
                self.reserve(selected,stamp)
            self.assertEqual(self.stored(),saved)
