"""Signed CPU list metadata: exact projected row shape, no guest or PostgreSQL claim."""
import json
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from studio import agent_arrival as wire, client_peer_numeric as numeric
from studio import org_peer_compute as compute, org_peer_cpu_alerts
from studio.agent_store import encode


FIELDS = ("id","grant_id","state","created","started","finished")


class Adapter:
    """Execute only the job projections on SQLite; model already authorized grants."""
    def __init__(self, db, grants):
        self.db,self.grants,self.transferred = db,grants,[]
    def execute(self, query, params):
        normalized=" ".join(query.split())
        if "SELECT * FROM org_peer_cpu_grants WHERE id IN" in normalized:
            bindings=json.loads(params["bindings"]) if "bindings" in params else None
            return [g for g in reversed(self.grants)
                    if bindings is None or bindings.get(g["actor"])==g["binding"]]
        if normalized.startswith("SELECT * FROM org_peer_cpu_grants WHERE actor="):
            actor,now=params
            return [g for g in self.grants if g["actor"]==actor and g["expires"]>now and not g["revoked"]]
        if normalized.startswith("SELECT g.id,j.state,j.n"):
            keys=params[0]
            return self.db.execute("SELECT grant_id,state,count(*) FROM org_peer_cpu_jobs "
                "WHERE grant_id IN ("+",".join("?" for _ in keys)+") GROUP BY grant_id,state",keys)
        if "FROM org_peer_cpu_jobs" in normalized:
            if "ANY(%s::bigint[])" in query:
                keys=params[0]
                query=query.replace("= ANY(%s::bigint[])","IN ("+",".join("?" for _ in keys)+")")
                params=keys
            query=query.replace("%s","?").replace("request::jsonb->'data'->>'purpose'","json_extract(request,'$.data.purpose')")
            result=self.db.execute(query,params).fetchall()
            self.transferred.append(result)
            return result
        raise AssertionError(normalized)


class CpuSummaryRows(TestCase):
    NOW=3200
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("""CREATE TABLE org_peer_cpu_jobs(
            id INTEGER PRIMARY KEY,grant_id INTEGER,request TEXT,program_sha256 TEXT,state TEXT,
            created INTEGER,deadline INTEGER,started INTEGER,finished INTEGER,output TEXT,proof TEXT)""")
        self.grants,self.expected=[],{}
        workspace=Ed25519PrivateKey.generate()
        suffix="result=[10**23+i for i in range(64)]\nprint(result)"
        program="# "+"ordinary synthetic numeric note ".ljust(6000-len(suffix)-3," ")+"\n"+suffix
        self.assertEqual(len(program.encode()),6000)
        self.assertEqual(numeric.program(program),program)
        numbers=numeric.output(encode([10**23+i for i in range(64)]))
        purposes=('Review "café" 漢字','Line one\nLine two','NFD E\u0301, emoji 🧪, quote \\ "',
                  'Tab\tvalue','Synthetic numerical summary')
        for i in range(1,10):
            member=f"synthetic-{i}"
            key=Ed25519PrivateKey.generate()
            grant=dict(id=i,actor=member,name=f"Member {i}",binding=compute.digest(member),
                       slot=f"synthetic-host-{i}",revision=1,image="sha256:"+"f"*64,deployment="synthetic",
                       created=100,expires=3700,quota=8,used=8,revoked=0,revoker="",reason="")
            self.grants.append(grant)
            states=("cancelled","failed","unknown","completed","failed","completed",
                    "claimed" if i%2 else "running","queued")
            for offset,state in enumerate(states):
                ident=(i-1)*8+offset+1
                purpose=purposes[ident%len(purposes)]+" "+str(ident)
                self.assertEqual(numeric.public(purpose,240,"purpose"),purpose)
                data=dict(action="submit",grant=compute._token(grant),purpose=purpose,program=program,
                          operation=f"synthetic-{ident}")
                packet=wire._signed(key,b"request",dict(action="compute",data=data,invitation="",
                    identity=f"{i:032x}",public_key=wire._public(key),workspace=wire._public(workspace),
                    reference=f"{100+i:032x}",serial=offset+1,nonce=f"{ident:032x}"))
                self.assertEqual(wire._verify(wire._public(key),b"request",packet)["data"],data)
                created=110+400*offset if offset<6 else self.NOW-(30 if offset==6 else 1)
                started=0 if state in ("queued","claimed","cancelled") else created+1
                deadline=0 if state=="queued" else (started+150 if started else created+46)
                finished=deadline if state=="unknown" else (created+2 if offset<6 else 0)
                row=dict(id=ident,grant_id=i,request=encode(packet),program_sha256=compute._sha(program),
                         state=state,created=created,deadline=deadline,started=started,finished=finished,
                         output=numbers if state=="completed" else "")
                evidence=compute._evidence(row,grant,packet)
                proof=wire._signed(workspace,b"compute",evidence)
                self.assertEqual(wire._verify(wire._public(workspace),b"compute",proof),evidence)
                row["proof"]=encode(proof)
                self.db.execute("INSERT INTO org_peer_cpu_jobs VALUES("+",".join("?" for _ in row)+")",tuple(row.values()))
                self.expected[ident]=dict(compute._summary(row),actor=member,name=grant["name"],
                                          purpose=purpose,program_sha256=row["program_sha256"])
        self.adapter=Adapter(self.db,self.grants)
        self.view=SimpleNamespace(db=self.adapter,now=self.NOW,
            members={g["actor"]:(None,g["binding"],("supervisor",) if g["id"]<=4 else (),None) for g in self.grants},
            hosts={g["slot"]:dict(revision=1,available=True,load100=0,cores=4,ram_available_mib=2048) for g in self.grants},
            state=lambda g:"exhausted",manages=lambda actor,g:actor=="supervisor" and g["id"]<=4)
        self.enterContext(patch.object(compute,"installed",return_value=True))
        self.enterContext(patch.object(org_peer_cpu_alerts,"reader",return_value=lambda g:None))

    def test_own_status_requests_only_summary_fields(self):
        report=compute._status(self.view,"synthetic-1")
        expected=[{k:self.expected[i][k] for k in FIELDS} for i in range(8,0,-1)]
        self.assertEqual(report["jobs"],expected)
        self.assertEqual([g["id"] for g in report["grants"]],[1])
        [rows]=self.adapter.transferred
        self.assertEqual(len(rows),8)
        self.assertEqual(compute._status(self.view,"unplaced"),dict(grants=[],jobs=[]))
        self.assertEqual(tuple(rows[0].keys()),FIELDS)
        self.assertLess(sum(len(encode(dict(r)).encode()) for r in rows),2000)

    def test_reports_keep_exact_purpose_order_scope_and_bound(self):
        self.assertEqual(compute._report(self.view,"unplaced"),dict(grants=[],jobs=[]))
        for actor,identifiers in ((None,range(72,8,-1)),("supervisor",range(32,0,-1))):
            with self.subTest(actor=actor):
                self.adapter.transferred.clear()
                report=compute._report(self.view,actor)
                self.assertEqual(report["jobs"],[self.expected[i] for i in identifiers])
                self.assertEqual([g["id"] for g in report["grants"]],
                                 list(range(9 if actor is None else 4,0,-1)))
                [rows]=self.adapter.transferred
                self.assertEqual(len(rows),len(identifiers))
                self.assertEqual(tuple(rows[0].keys()),(*FIELDS,"program_sha256","purpose"))
                self.assertLess(sum(len(encode(dict(r)).encode()) for r in rows),len(rows)*400)
