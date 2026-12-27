"""Explicit immutable prior reviewed sources for current history readers.

No hosted execution, task scheduling, quality admission or model call occurs.
Only exact archived source rows and their recorded review span are seeded.
"""
from studio import cloud_session_outcomes, org_store as store
from tests import historical_session_fixture as archive, historical_workspace_fixture as history
from tests import test_org_review_memory as old, org_quality_fixture as q


class ArchivedReview(old.ReviewMemory):
    def setUp(self):
        self.f = history.History()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        with store.database(self.f.path) as db:
            self.boss=store.member(db,q.AUTHOR)["parent_id"]

    def result(self,actor=q.AUTHOR):
        with store.database(self.f.path,write=True) as db:
            job,note=archive.seed_completed(db,self.f.now,actor,q.REPORT,title=q.TASK["title"])
            archive.reference_proofs(db)
            # These exact archived reader tables are intentionally not
            # installed by current production bootstrap.
            db.execute("""CREATE TABLE IF NOT EXISTS org_quality(
                job BIGINT PRIMARY KEY REFERENCES org_sessions(id), reviewer TEXT NOT NULL,
                status TEXT NOT NULL, created BIGINT NOT NULL, reviewed BIGINT,
                reason TEXT NOT NULL DEFAULT '', route TEXT NOT NULL DEFAULT '',
                cents BIGINT NOT NULL DEFAULT 0, followup BIGINT UNIQUE REFERENCES org_sessions(id),
                depth BIGINT NOT NULL DEFAULT 0, offered BIGINT NOT NULL DEFAULT 0,
                checks TEXT NOT NULL DEFAULT '{}')""")
            db.execute("""CREATE TABLE IF NOT EXISTS org_task_tests(
                job BIGINT PRIMARY KEY REFERENCES org_sessions(id), targets TEXT NOT NULL,
                evidence TEXT NOT NULL DEFAULT '[]')""")
            db.execute("""CREATE TABLE IF NOT EXISTS org_task_outcomes(
                job BIGINT PRIMARY KEY REFERENCES org_task_tests(job), plan TEXT NOT NULL,
                receipt TEXT NOT NULL DEFAULT '{}')""")
            evidence=[]
            for item in q.EVIDENCE:
                start=q.REPORT.index(item["quote"])
                evidence.append(dict(target=item["target"],disposition=item["disposition"],
                                     start=start,end=start+len(item["quote"])))
            receipt=f"archived-reviewed-{job}"
            db.execute("UPDATE org_sessions SET session=%s,brief=%s,verify=%s WHERE id=%s",
                       (receipt,q.BRIEF,q.CRITERION,job))
            db.execute("""INSERT INTO org_quality(job,reviewer,status,created,reviewed,reason)
                VALUES(%s,%s,'met',%s,%s,%s)""",(job,store.member(db,actor)["parent_id"],self.f.now,self.f.now,q.vote(job)["reason"]))
            db.execute("INSERT INTO org_task_tests VALUES(%s,%s,%s)",
                       (job,store.compact(q.TARGETS),store.compact(evidence)))
            plan=dict(input=cloud_session_outcomes.criteria(q.BRIEF,q.CRITERION,q.TARGETS),
                      model="historical-fixture",max_iterations=2)
            db.execute("INSERT INTO org_task_outcomes VALUES(%s,%s,%s)",
                       (job,store.compact(plan),store.compact(q.passed(receipt))))
            return job,note

    def reviewed(self,job):
        with store.database(self.f.path) as db:
            rows=[dict(task_id=r[0],result=r[1]) for r in db.execute("""SELECT q.job,s.answer
                FROM org_quality q JOIN org_sessions s ON s.id=q.job
                WHERE q.reviewer=%s AND q.status='met' AND s.state='completed' AND s.cancel=0
                AND s.note IS NOT NULL AND q.job=%s ORDER BY q.job""",(self.boss,job))]
            self.assertIn(job,{r["task_id"] for r in rows})
            return dict(you=dict(id=self.boss),quality_inbox=rows)

    def active(self,text):
        return bool(self.f.rows("""SELECT id FROM org_notes WHERE body=%s AND withdrawn_at IS NULL
                                   AND superseded_by IS NULL""",text))
