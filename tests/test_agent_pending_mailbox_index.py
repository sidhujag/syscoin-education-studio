"""Bound local pending mailbox reads without changing retained history or permission."""
import itertools
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_mailbox as mail, agent_store as store, client_agentmail as wire
from studio.agent import Agent


class PendingMailboxIndex(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only.")))
        root=Path(self.enterContext(TemporaryDirectory()))
        self.agent=Agent.create(store.Slot(root,"worker",b"x"*32),"Local reader")
        self.configure()

    def configure(self, *, replace=False):
        # Only the synthetic provider credential verification is mocked.
        # The production local credential, permission and generation checks run.
        with patch.object(mail,"_verify",side_effect=lambda p,key,check=None:check()) as verify:
            mail.configure(self.agent,"mail",inbox="worker@agentmail.to",key_id="key-1",
                           address="worker@agentmail.to",value="fictional-only-key-123",
                           purpose="Local fixture",confirmed=True,included=True,replace=replace)
            verify.assert_called_once()

    def seed(self, db, n, pending, *, analyzed=False, reverse=False):
        if reverse:
            # Planner pressure only; fresh installations create recent first.
            sql=db.execute("SELECT sql FROM sqlite_master WHERE name='personal_mail_observations_recent'").fetchone()[0]
            db.execute("DROP INDEX personal_mail_observations_recent")
            db.execute(sql)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone() and not analyzed:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl='personal_mail_observations'").fetchone())
        p=mail._policy(db)
        mailbox,generation=mail._mailbox(p),mail._history(p)
        def record(i, selected, *, mb=mailbox, gen=generation, withdrawn=False):
            at=100+i//3
            text=f"Fictional message {i}"
            item=mail.Tools._projection(p,dict(at=at,redacted=False,sender="reader@example.org",
                title="Fictional title",text=text,_locator=f"source-{i}",_content=wire.original_stamp(at,"reader@example.org",text)))
            if selected:
                item["preview"]=text
            item["observed"]=at+i%2
            return i+1,mb,f"source-{i}",gen,None if withdrawn else store.encode(item),store.digest(item),int(selected)
        rows=[record(i,i>=n-pending) for i in range(n)]
        rows.extend((record(n,True,withdrawn=True),record(n+1,True,mb="other-mailbox"),
                     record(n+2,True,gen="former-generation")))
        db.executemany("""INSERT INTO personal_mail_observations
            (id,mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,?,?)""",rows)
        if analyzed:
            db.execute("ANALYZE")

    def measured(self, db, kind):
        opts=dict(first=dict(pending=True,all_rows=True,chronological=True),
                  count=dict(pending=True,count_only=True),
                  exists=dict(pending=True,exists_only=True),
                  default=dict(pending=True))
        ticks=[]
        before=db.total_changes
        db.set_progress_handler(lambda:ticks.append(1) or 0,100)
        try:
            value=mail._observations(db,self.agent,**opts[kind])
            if kind=="first":
                value=[r["id"] for r in itertools.islice(value,24)]
            elif kind=="default":
                value=[r["id"] for r in value]
        finally:
            db.set_progress_handler(None,0)
        self.assertEqual(db.total_changes,before)
        return value,len(ticks)

    def chronology(self, ids):
        return sorted(ids,key=lambda i:(100+(i-1)//3,100+(i-1)//3+(i-1)%2,i))

    def check_sparse(self, *, analyzed=False, reverse=False):
        with self.agent.store(write=True) as db:
            self.seed(db,6000,24,analyzed=analyzed,reverse=reverse)
        expected=list(range(5977,6001))
        with self.agent.store() as db:
            want=dict(first=self.chronology(expected),count=24,exists=True,default=expected)
            for kind,value in want.items():
                got,ticks=self.measured(db,kind)
                self.assertEqual(got,value)
                self.assertLessEqual(ticks,100)
            self.assertEqual([r["id"] for r in mail._observations(db,self.agent,pending=True,event=5977)], [5977])
            self.assertEqual(mail._observations(db,self.agent,pending=True,event=6001),[])
            retained=[r["id"] for r in mail._observations(db,self.agent,retained=True,all_rows=True,recent=24)]
            # Source time is nondecreasing in this fixture. Recent history breaks
            # ties by insertion position, while pending intake uses observation time.
            self.assertEqual(retained,list(reversed(range(1,5977)))[:24])
            prefix=mail._observations(db,self.agent,retained=True,all_rows=True,recent=4)
            self.assertEqual([r["id"] for r in prefix],retained[:4])
        with self.assertRaisesRegex(RuntimeError,"rollback fixture"):
            with self.agent.store(write=True) as db:
                mail.consider(db,self.agent,5977,True)
                self.assertEqual(mail._observations(db,self.agent,pending=True,event=5977),[])
                raise RuntimeError("rollback fixture")
        with self.agent.store() as db:
            self.assertEqual(self.measured(db,"count")[0],24)
            self.assertEqual([r["id"] for r in mail._observations(db,self.agent,pending=True,event=5977)],[5977])
        with self.agent.store(write=True) as db:
            mail.consider(db,self.agent,5977,True)
            mail.consider(db,self.agent,5978,False)
        with self.agent.store() as db:
            self.assertEqual(self.measured(db,"count")[0],22)
            self.assertEqual(self.measured(db,"first")[0],self.chronology(range(5979,6001)))
            self.assertIsNone(db.execute("SELECT payload FROM personal_mail_observations WHERE id=5978").fetchone()[0])
            retained=[r["id"] for r in mail._observations(db,self.agent,retained=True,all_rows=True,recent=24)]
            self.assertIn(5977,retained)
        self.configure(replace=True)
        with self.agent.store() as db:
            for kind,value in dict(first=[],count=0,exists=False,default=[]).items():
                got,ticks=self.measured(db,kind)
                self.assertEqual(got,value)
                self.assertLessEqual(ticks,100)
            self.assertEqual([r["id"] for r in mail._observations(db,self.agent,all_rows=True,recent=24)],retained)
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],6003)
        with self.agent.store(write=True) as db:
            # A new current-permission source remains actionable after
            # renewal, while old pending previews stay ineligible.
            p=mail._policy(db)
            text="New current permission observation."
            fresh=mail.Tools._projection(p,dict(at=100000,redacted=False,sender="reader@example.org",
                title="Current title",text=text,_locator="fresh-source",_content=wire.original_stamp(100000,"reader@example.org",text)))
            fresh["preview"]=text
            db.execute("""INSERT INTO personal_mail_observations
                (mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,1)""",
                (mail._mailbox(p),"fresh-source",mail._history(p),store.encode(fresh),store.digest(fresh)))
            self.assertEqual(mail._observations(db,self.agent,pending=True,event=5979),[])
            self.assertEqual([r["id"] for r in mail._observations(db,self.agent,pending=True,event=6004)],[6004])
        with self.agent.store() as db:
            for kind,value in dict(first=[6004],count=1,exists=True,default=[6004]).items():
                got,ticks=self.measured(db,kind)
                self.assertEqual(got,value)
                self.assertLessEqual(ticks,100)
            self.assertEqual([r["id"] for r in mail._observations(db,self.agent,all_rows=True,recent=24)],
                             [6004,*retained[:-1]])
        with self.agent.store(write=True) as db:
            # Reconfiguration must not repeat any schema writes.
            trace=[]
            db.set_trace_callback(trace.append)
            try:
                mail._install(db)
                mail._install(db)
            finally:
                db.set_trace_callback(None)
            self.assertFalse([q for q in trace if q.lstrip().upper().startswith("CREATE")])

    def test_fresh_sparse_pending(self):
        self.check_sparse()

    def test_analyzed_sparse_pending(self):
        self.check_sparse(analyzed=True)

    def test_fresh_reverse_sparse_pending(self):
        self.check_sparse(reverse=True)

    def test_analyzed_reverse_sparse_pending(self):
        self.check_sparse(analyzed=True,reverse=True)

    def test_dense_pending_exact_order_and_count(self):
        with self.agent.store(write=True) as db:
            self.seed(db,6000,6000,analyzed=True,reverse=True)
        with self.agent.store() as db:
            rows,ticks=self.measured(db,"first")
            self.assertEqual(rows,self.chronology(range(1,6001))[:24])
            self.assertLessEqual(ticks,100)
            self.assertEqual(self.measured(db,"count")[0],6000)
            self.assertEqual(self.measured(db,"exists")[0],True)
            self.assertEqual(self.measured(db,"default")[0],list(range(1,258)))
            self.assertFalse(mail._observations(db,self.agent,retained=True,all_rows=True,recent=24).fetchall())
