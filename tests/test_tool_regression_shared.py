"""Shared native/local regression ordering and receipt construction, no model/network."""
from contextlib import closing
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from studio import agent_tools as local, org_portable_tools as native, agent_wasm as wasm
from studio import client_expenses, org_expenses, org_skills

TOOL="1"*32
CONTRACT=dict(input="string",output="string")
MODULE="a"*64
SOURCE='(module (memory (export "memory") 1 1) (func (export "run") (param i32) (result i32) (local.get 0)))'


def examples(*values):
    return [dict(input=value,output=value) for value in values]


class NativeSQL:
    """SQLite-equivalent exact registry keys (no native PostgreSQL claim)."""
    def __init__(self,db): self.db=db
    def execute(self,sql,args=()): return self.db.execute(sql.replace("%s","?"),args)
    def table_exists(self,name):
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


class SharedRegression(TestCase):
    def setUp(self):
        self.db=self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory=sqlite3.Row
        local.install(self.db)
        client_expenses.install(self.db)
        self.db.execute("INSERT INTO agent_tools VALUES(?, 'author', 'echo', 4, 2)",(TOOL,))
        lineage=[(1,0,0,"private",examples("a","b","c")),
                 (2,1,0,"approved",examples("c","d","e")),
                 (3,2,0,"withdrawn",examples("discarded")),
                 (4,3,2,"private",examples("six","seven","a"))]
        self.manifests={}
        for version,parent,fallback,state,cases in lineage:
            manifest=local._manifest(dict(name="echo",purpose="Echo input.",source=SOURCE,contract=CONTRACT,tests=cases))
            checksum=wasm.digest(manifest)
            val=wasm.canonical(dict(ok=True,module_sha256=MODULE))
            self.db.execute("""INSERT INTO agent_tool_versions(tool,version,parent,manifest,digest,origin,created,
                validation,state,reviewer,evidence,fallback) VALUES(?,?,?,?,?,'authored',1,?,?,?,?,?)""",
                (TOOL,version,parent,wasm.canonical(manifest),checksum,val,state,"reviewer","review:two" if version==2 else "",fallback))
            self.manifests[version]=manifest
        holdout=examples("blind","fresh")
        result=dict(id=TOOL,version=2,digest=wasm.digest(self.manifests[2]),ok=True,total=2,passed=2,
                    module_sha256=MODULE,suite_sha256=wasm.digest(holdout))
        self.db.execute("INSERT INTO agent_tool_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("review:two","reviewer",TOOL,2,"review","signature",wasm.canonical(local._tests(holdout,CONTRACT)),
             wasm.canonical(result),wasm.digest(result),1))
        self.db.execute("INSERT INTO agent_tool_holdouts VALUES(?,?)",("review:two",wasm.canonical(holdout)))
        self.pg=NativeSQL(self.db)
        # Only native workspace authorization and actual provider engine are
        # outside this local fixture; source rows and receipt SQL are real.
        self.authority=self.enterContext(patch.object(org_skills,"portable_supported",return_value=True))
        self.native_costs=[]
        self.enterContext(patch.object(org_expenses,"record",side_effect=lambda db,now,**kw:self.native_costs.append((now,kw))))
        self.runner=self.enterContext(patch.object(wasm,"run",side_effect=self.measure))

    def measure(self,source,contract,inputs,**kwargs):
        return dict(cases=[dict(value=value,fuel=2) for value in inputs],module_sha256=MODULE,elapsed_ns=7)

    def test_exact_lineage_case_order_and_withdrawn_ancestor_traversal(self):
        expected=examples("six","seven","a","c","d","e","blind","fresh","b")
        self.assertEqual(local._history(self.db,TOOL,4,CONTRACT,10),expected)
        self.assertEqual(native._history(self.pg,TOOL,4,CONTRACT,10),expected)
        self.assertEqual([call.args[1]["version"] for call in self.authority.call_args_list],[4,2,1])
        self.db.execute("UPDATE agent_tool_holdouts SET cases='[]' WHERE ref='review:two'")
        for backend,db in ((local,self.db),(native,self.pg)):
            with self.assertRaises(ValueError):
                backend._history(db,TOOL,4,CONTRACT,10)

    def test_equal_regression_batches_and_independent_charges(self):
        request=local._request("reviewer","build","request","review",["same"])
        check=lambda:dict(ok=True,module_sha256=MODULE)
        manifest=self.manifests[4]
        now=10
        a=check();local._regress(self.db,"reviewer",now,request,TOOL,4,manifest,4,a)
        saved=list(map(tuple,self.db.execute("SELECT * FROM agent_tool_runs WHERE phase='regression' ORDER BY ref")))
        self.assertEqual(len(saved),2)
        self.assertEqual((a["regression"]["total"],a["regression"]["passed"],a["regression"]["fuel"]),(9,9,18))
        self.assertTrue(a["ok"])
        self.db.execute("DELETE FROM agent_tool_runs WHERE phase='regression'")
        b=check();native._regress(self.pg,"reviewer",now,request,TOOL,4,manifest,4,b)
        self.assertEqual(a,b)
        self.assertEqual(saved,list(map(tuple,self.db.execute("SELECT * FROM agent_tool_runs WHERE phase='regression' ORDER BY ref"))))
        self.assertEqual([kw["usage_ref"] for _,kw in self.native_costs],a["regression"]["usage_refs"])
        self.assertTrue(all(kw["state"]=="completed" for _,kw in self.native_costs))
        self.db.execute("DELETE FROM agent_tool_runs WHERE phase='regression'")
        request=local._request("reviewer","build","different-request","review",["same"])
        self.runner.side_effect=lambda source,contract,inputs,**kw:dict(
            cases=[dict(value=value,fuel=2) for value in inputs],module_sha256="b"*64,elapsed_ns=7)
        a=check();local._regress(self.db,"reviewer",now,request,TOOL,4,manifest,4,a)
        self.assertTrue(a["fresh_ok"])
        self.assertFalse(a["ok"])
        self.assertIn("Compiled tool changed",a["error"])
        self.db.execute("DELETE FROM agent_tool_runs WHERE phase='regression'")
        b=check();native._regress(self.pg,"reviewer",now,request,TOOL,4,manifest,4,b)
        self.assertEqual(a,b)

    def test_rejected_lineage_never_executes_or_charges_regression(self):
        request=local._request("reviewer","build","rejected","review",["same"])
        manifest=self.manifests[4]
        self.db.execute("UPDATE agent_tool_versions SET parent=4 WHERE version=4")
        for backend,db in ((local,self.db),(native,self.pg)):
            with self.subTest(backend=backend.__name__):
                before=self.runner.call_count
                checked=dict(ok=True,module_sha256=MODULE)
                backend._regress(db,"reviewer",10,request,TOOL,4,manifest,4,checked)
                self.assertFalse(checked["ok"])
                self.assertEqual(checked["error"],"Invalid tool lineage.")
                self.assertEqual(checked["regression"]["usage_refs"],[])
                self.assertEqual(self.runner.call_count,before)
        self.db.execute("UPDATE agent_tool_versions SET parent=3 WHERE version=4")
        self.authority.return_value=False
        checked=dict(ok=True,module_sha256=MODULE)
        native._regress(self.pg,"reviewer",10,request,TOOL,4,manifest,4,checked)
        self.assertEqual(checked["error"],"Earlier tool evidence is unavailable.")
        self.assertEqual(self.native_costs,[])
        self.assertFalse(self.runner.called)
        self.assertFalse(self.db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='regression'").fetchone())
        # Explicitly supplied empty suites do not silently reopen missing
        # lineage, nor charge another attempt for the same rejected revision.
        for backend,db in ((local,self.db),(native,self.pg)):
            checked=dict(ok=True,module_sha256=MODULE)
            with patch.object(backend,"_history",side_effect=AssertionError("Do not reopen the explicit suite.")):
                backend._regress(db,"reviewer",10,request,TOOL,4,manifest,4,checked,cases=[])
            self.assertFalse(checked["ok"])
            self.assertEqual(checked["error"],"No previous cases available.")
            self.assertEqual(checked["regression"]["usage_refs"],[])
