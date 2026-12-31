"""Synthetic native shared-search benchmark; explicit disposable local PG only.

Run with STUDIO_TEST_PG_URL and python -m scripts.bench_native_shared. Measures
organization notes, not end-to-end model/worker latency or signed replay.
"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import statistics
import time

from studio import org_knowledge, org_roster, org_store
from tests.native_pg_fixture import native_workspace


def stats(samples):
    ordered = sorted(samples)
    # Match the nearest-rank p95 used by the signed and board benchmarks.
    return dict(n=len(ordered), median_ms=round(statistics.median(ordered)*1000, 2),
                p95_ms=round(ordered[(95*len(ordered)-1)//100]*1000, 2))


def seed(workspace, count):
    # A bounded synthetic hierarchy. No identities are registered externally.
    ids = ["bench-" + str(i) for i in range(count)]
    with org_store.database(workspace, write=True) as db:
        root = org_roster.coordinator(db)
        db.executemany("""INSERT INTO org_members
            (id,parent_id,sector,rank,name,role,region,personality,interests,created_at)
            VALUES(%s,%s,'engineering',%s,%s,'Researcher','Global','','',1)""",
            ((key, ids[(i-1)//8] if i else root,
              "manager" if i*8+1<count else "staff", "Benchmark "+str(i))
             for i,key in enumerate(ids)))
        for i,actor in enumerate(ids):
            for j in range(20):
                # Deterministic unique bodies and private/global scopes.
                words = " ".join(sha256(f"{i}:{j}:{k}".encode()).hexdigest()
                                 for k in range(8))
                org_knowledge.remember(db, sector="engineering", kind="note",
                    title=f"Bridge research {i}-{j}", body="proof "+words,
                    source="Synthetic fixture", now=1+j,
                    member_id=actor if j%5 else "")
    return ids


def trial(workspace, ids, i):
    actor=ids[i%len(ids)]
    scope=dict(sector="engineering",member_id=actor,group_ids=())
    t=time.perf_counter()
    if i%10==0:
        with org_store.database(workspace, write=True) as db:
            ref=org_knowledge.remember(db,sector="engineering",kind="note",
                group_id="bench-permission",title="Permission fixture",body="Proof",
                source="Synthetic fixture",now=1)
            db.execute("INSERT INTO org_inherited_groups VALUES (%s,%s,%s,0) ON CONFLICT DO NOTHING",
                       ("engineering",actor,"bench-permission"))
            assert org_knowledge.visible(db,[ref],**scope)
            db.execute("DELETE FROM org_inherited_groups WHERE sector=%s AND holder_id=%s AND group_id=%s",
                       ("engineering",actor,"bench-permission"))
            assert not org_knowledge.visible(db,[ref],**scope)
        category="permission"
    elif i%4==0:
        with org_store.database(workspace, write=True) as db:
            kwargs=dict(sector="engineering",member_id=actor,kind="note",
                title=f"Review {i}",body="Bridge qualification",source="Fixture",now=25+i)
            first=org_knowledge.remember(db,**kwargs)
            assert org_knowledge.remember(db,**kwargs)==first
        category="write_retry"
    else:
        with org_store.database(workspace) as db:
            rows=org_knowledge.search(db,"bridge proof",limit=20,**scope)
            assert all(row["member_id"] in ("",actor) for row in rows)
        category="read"
    return category,time.perf_counter()-t


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--sizes",type=int,nargs="+",choices=(10,100,1000),default=[10,100,1000])
    args=parser.parse_args()
    for n in args.sizes:
        with native_workspace() as workspace:
            seed_start=time.perf_counter()
            ids=seed(workspace,n)
            seeded=time.perf_counter()-seed_start
            start=time.perf_counter()
            with ThreadPoolExecutor(max_workers=4) as pool:
                result=list(pool.map(lambda i:trial(workspace,ids,i),range(80)))
            wall=time.perf_counter()-start
            print(json.dumps(dict(agents=n,notes=n*20,seed_seconds=round(seeded,2),
                operations_per_sec=round(len(result)/wall,2),
                **{kind:stats([s for k,s in result if k==kind])
                   for kind in ("read","write_retry","permission")})),flush=True)

if __name__=="__main__":
    main()
