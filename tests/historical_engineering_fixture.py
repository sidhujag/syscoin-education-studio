"""Explicit historical coding and draft receipts; never prepare or publish repository code."""
from hashlib import sha1, sha256
from types import SimpleNamespace
from unittest.mock import patch
from studio import cloud_source, cloud_pull, org_cases, org_coding, org_engineering, org_improve
from studio import org_store as store
from tests.historical_workspace_fixture import History

REPO="synthetic/fixture"
BASE="a"*40
PATCH="Private historical patch"
RAW=f"tree {'b'*40}\nparent {BASE}\nauthor Studio Engineering <studio@example.invalid> 1800000000 +0000\ncommitter Studio Engineering <studio@example.invalid> 1800000000 +0000\n\nFixture patch\n"
HEAD=sha1(b"commit "+str(len(RAW.encode())).encode()+b"\0"+RAW.encode()).hexdigest()


class PriorEngineering(History):
    def setUp(self):
        super().setUp()
        self.service=SimpleNamespace(swarm=self.swarm)
        self.enterContext(patch.dict("os.environ",CLOUD_REPOSITORIES=REPO+"@"+BASE,CLOUD_NATIVE_RUNNERS=""))
        for symbol in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            guard=self.enterContext(patch(symbol,side_effect=AssertionError("No historical repo execution")))
            self.addCleanup(guard.assert_not_called)
        with store.database(self.path,write=True) as db:
            for schema in (org_cases.SCHEMA,org_coding.SCHEMA,org_engineering.SCHEMA,org_improve.SCHEMA):
                for stmt in schema.split(";"):
                    if stmt.strip(): db.execute(stmt)
            db.execute("""CREATE TABLE org_cloud_jobs(job_id INTEGER PRIMARY KEY,registration TEXT NOT NULL,
                repo TEXT NOT NULL,base TEXT NOT NULL,prior_turn INTEGER NOT NULL,sandbox_starts INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE org_drafts(job INTEGER PRIMARY KEY REFERENCES org_coding(id),
                grant_id INTEGER NOT NULL,grant_revision INTEGER NOT NULL,scope TEXT NOT NULL,binding TEXT NOT NULL,
                claim INTEGER,state TEXT NOT NULL,head TEXT NOT NULL DEFAULT '',raw TEXT NOT NULL DEFAULT '',
                number INTEGER NOT NULL DEFAULT 0,prior INTEGER NOT NULL DEFAULT 0,token TEXT NOT NULL DEFAULT '',
                due INTEGER NOT NULL DEFAULT 0,updated INTEGER NOT NULL,report TEXT NOT NULL DEFAULT '{}',tries INTEGER NOT NULL DEFAULT 0)""")
            self.repo=repo=cloud_source._registrations()[REPO]
            db.execute("""INSERT INTO org_repositories(name,path,identity,base,target,can_submit,registration,runner)
                VALUES(%(name)s,%(path)s,%(identity)s,%(base)s,%(target)s,%(can_submit)s,%(registration)s,%(runner)s)""",repo)

    def job(self, key=1, *, marker=True, receipt=True, state="ready", description="Original issue", case=None, head=HEAD):
        case=key if case is None else case
        with store.database(self.path,write=True) as db:
            db.execute("""INSERT INTO org_cases(id,revision,lead_id,title,criteria,next_action,due_at,
                call_budget,remaining_calls,status,created_at,updated_at)
                VALUES(%s,1,'engineering','Retained case','Check exact evidence','Review',%s,2,0,'unanswered',%s,%s) ON CONFLICT(id) DO NOTHING""",
                (case,self.now+100,self.now,self.now))
            evidence={name:dict(status="passed",commit=BASE if name=="reproduction" else head,
                         expected=0,exit=0,log_sha256="c"*64) for name in org_engineering._LOCAL}
            evidence.update(automated=True,local_review="accept")
            if receipt:
                db.execute("""INSERT INTO org_engineering_receipts(id,case_id,case_revision,lead_id,at,repo_digest,
                    base,head,patch_sha256,plan_sha256,phase,evidence)
                    VALUES(%s,%s,1,'engineering',%s,%s,%s,%s,%s,%s,'tested',%s)""",
                    (key,case,self.now,self.repo["identity"],BASE,head,sha256(PATCH.encode()).hexdigest(),"d"*64,
                     store.compact(evidence)))
            db.execute("""INSERT INTO org_coding(id,case_id,revision,lead,engineer_id,epoch,repo,registration,base,target,
                branch,description,submit_pr,request_id,status,detail,updated_at,head,patch,receipt_id)
                VALUES(%s,%s,1,'engineering','rpc',%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s,%s,%s,%s)""",
                (key,case,store.settings(db)["epoch"],REPO,self.repo["registration"],BASE,BASE,"prior-"+str(key),
                 description,"request-"+str(key),state,"Historical job",self.now,head,PATCH,key if receipt else None))
            if marker:
                db.execute("INSERT INTO org_cloud_jobs VALUES(%s,%s,%s,%s,0,2)",(key,self.repo["registration"],REPO,BASE))

    def draft(self,key=1,*,state="unknown",number=0,tries=0,report=None):
        with store.database(self.path,write=True) as db:
            row=db.execute("SELECT * FROM org_coding WHERE id=%s",(key,)).fetchone()
            db.execute("""INSERT INTO org_drafts(job,grant_id,grant_revision,scope,binding,state,head,raw,number,
                updated,report,tries) VALUES(%s,1,1,'prior-scope',%s,%s,%s,%s,%s,%s,%s,%s)""",
                (key,cloud_pull._binding(row),state,HEAD,RAW,number,self.now,store.compact(report or {}),tries))

    def read(self, key):
        with store.database(self.path) as db:
            job=db.execute("SELECT * FROM org_coding WHERE id=%s",(key,)).fetchone()
            return cloud_pull.read(db,job,now=self.now)
