"""The current signed handoff duplicate window skips acknowledged history."""
import os
import sqlite3
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_messages, org_agent_history, org_store as store
from studio.agent_store import digest
from tests.peer_workspace import peer_workspace
from tests.test_peer_records import HTTPStatusError


class HandoffHistory(TestCase):
    def exercise(self, postgres=False):
        w=self.enterContext(peer_workspace(postgres=postgres))
        a,b=w.reopen(0),w.reopen(1)
        actor,recipient=w.members
        index="org_handoff_recent"

        def post(body,operation,subject="Release note"):
            return agent_messages.post(a,recipient,body,w.transport,
                operation=operation,subject=subject)["result"]

        def inbox(agent,event):
            return next(m for m in agent_messages.poll(agent,w.transport)["result"]["messages"] if m["id"]==event)

        def ack(agent,event):
            msg=inbox(agent,event)
            self.assertEqual(agent_messages.deliver(agent,event,"",w.transport,source=msg["source"])["result"]["state"],"read")

        def measure(body,operation):
            steps,queries,duplicates=[],[],[]
            database=store.database
            @contextmanager
            def counted(path,write=False):
                with database(path,write=write) as db:
                    last=[None,0]
                    ticks=[0]
                    def progress():
                        steps.append(1)
                        ticks[0]+=1
                        return 0
                    def finish():
                        if last[0] is not None and "AND body=" in last[0] and "reply_to IS" in last[0]:
                            duplicates.append(ticks[0]-last[1])
                    def trace(query):
                        finish()
                        queries.append(query)
                        last[:]=[query,ticks[0]]
                    db.set_progress_handler(progress,100)
                    db.set_trace_callback(trace)
                    try:
                        yield db
                    finally:
                        finish()
                        db.set_progress_handler(None,0)
                        db.set_trace_callback(None)
            with patch.object(store,"database",counted):
                value=post(body,operation)
            self.assertEqual(len(duplicates),1)
            return value,len(steps),duplicates[0],queries

        def has_index(db):
            return db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",(index,)).fetchone()

        first,small,small_duplicate,_=measure("A genuine release note.","first")
        self.assertEqual(first["state"],"delivered")
        ack(b,first["event"])
        with w.db(write=True) as db:
            # A restored workspace need not have this later writer index.
            db.execute(f"DROP INDEX IF EXISTS {index}")
            start=w.now
            applicant=db.execute("SELECT applicant FROM org_arrival_mail WHERE event=?",(first["event"],)).fetchone()[0]
            for i in range(4000):
                when=start+120*i+1
                body=f"Retained release note {i}."
                key=store.event(db,when,actor,"handoff","Release note",body,peer=recipient,notify=False)
                operation=f"archived-{i}"
                data=dict(to=recipient,body=body,operation=operation,subject="Release note",needs_reply=False)
                db.execute("INSERT INTO org_arrival_mail VALUES(?,?,?,?)",
                           (applicant,"post:"+operation,digest(data),key))
            w.now=when+300
            db.execute("ANALYZE")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        # Current poll/read is not a migration. A same-text duplicate with a
        # different subject is still refused at this time, and changes no row.
        agent_messages.poll(b,w.transport)
        with self.assertRaises((HTTPStatusError,ValueError)):
            post("Retained release note 3999.","duplicate","Different subject")
        with w.db() as db:
            self.assertFalse(has_index(db))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
        with w.db(write=True) as db:
            db.execute("""CREATE TRIGGER fixture_abort_handoff BEFORE INSERT ON org_arrival_mail
                WHEN NEW.operation='post:rollback' BEGIN SELECT RAISE(ABORT,'Synthetic rollback'); END""")
            counts=tuple(db.execute("SELECT (SELECT count(*) FROM org_events),(SELECT count(*) FROM org_arrival_mail)").fetchone())
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        with self.assertRaises((sqlite3.IntegrityError,HTTPStatusError)):
            post("A new ordinary release note.","rollback")
        with w.db() as db:
            self.assertFalse(has_index(db))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertEqual(tuple(db.execute("SELECT (SELECT count(*) FROM org_events),(SELECT count(*) FROM org_arrival_mail)").fetchone()),counts)
        with w.db(write=True) as db:
            db.execute("DROP TRIGGER fixture_abort_handoff")
        installed=post("A new ordinary release note.","rollback")
        self.assertEqual(installed["state"],"delivered")
        ack(b,installed["event"])
        novel,work,duplicate_work,queries=measure("Another ordinary release note.","measured")
        self.assertEqual(novel["state"],"delivered")
        # The first successful cold writer installs the sparse exact seek;
        # subsequent full signed posts no longer scan the unrelated age suffix.
        self.assertLessEqual(duplicate_work,small_duplicate+20,(small_duplicate,duplicate_work))
        # The acknowledged exact authored observation is also a bounded
        # point read, even with the thread's mature historical statistics.
        self.assertLessEqual(work,small+100,(small,work))
        self.assertTrue(any(f"INDEXED BY {index}" in q for q in queries))
        self.assertFalse(any(f"CREATE INDEX IF NOT EXISTS {index}" in q for q in queries))
        with w.db() as db:
            self.assertTrue(has_index(db))
        ack(b,novel["event"])
        self.assertEqual(post("Another ordinary release note.","measured"),novel)

        # A second pending handoff still fills the ordinary limit of two;
        # neither the index nor the replay path alters that check.
        one=post("Pending release note A.","pending-a")
        two=post("Pending release note B.","pending-b")
        with self.assertRaises((HTTPStatusError,ValueError)):
            post("Pending release note C.","pending-c")
        ack(b,one["event"])
        ack(b,two["event"])
        # The one-hour predicate is strict; exactly the boundary is allowed.
        w.now=when+3600
        boundary=post("Retained release note 3999.","boundary")
        ack(b,boundary["event"])
        # A distinct reply source is still a new handoff even when its text
        # matches a recent direct post to the same current recipient.
        question=agent_messages.post(b,actor,"Which release note?",w.transport,
            operation="question",needs_reply=True)["result"]["event"]
        msg=inbox(a,question)
        reply=agent_messages.deliver(a,question,"Retained release note 3999.",w.transport,source=msg["source"])["result"]
        self.assertEqual(reply["state"],"delivered")
        with w.db() as db:
            self.assertEqual(tuple(db.execute("SELECT peer_id,reply_to FROM org_events WHERE id=?",(reply["event"],)).fetchone()),
                             (recipient,question))
        ack(b,reply["event"])
        w.service.swarm.org_api_request.assert_not_called()

    def quote(self, postgres=False):
        w=self.enterContext(peer_workspace(postgres=postgres))
        actor=w.members[0]
        with w.db(write=True) as db:
            quoted=store.event(db,w.now,"owner","message","Original reference",
                "Use the amber revision identifier.",peer=actor)
            for i in range(40):
                store.event(db,w.now+i+1,"owner","message","Earlier note",
                    f"Archived ordinary note {i}.",peer=actor)
            w.now+=42
            event=store.event(db,w.now,"owner","message","Review question",
                "Can you verify this detail?",peer=actor,notify=True,reply_to=quoted)
            db.execute("ANALYZE")
        # The current signed worker's exact owner question predates none of
        # those notes; the quoted source must survive the four-line cutoff.
        self.assertEqual(next(m["id"] for m in agent_messages.poll(
            w.reopen(0),w.transport)["result"]["messages"] if m["id"]==event),event)
        with w.db() as db:
            db.execute("PRAGMA query_only=ON")
            question,=org_agent_history.anchors(db,w.now,actor,event,[event])
            self.assertEqual(question["reply_to"],quoted)
            self.assertEqual([r["id"] for r in question["earlier"]],[quoted,event-4,event-3,event-2,event-1])
            self.assertTrue(question["earlier"][0]["quoted"])
            self.assertEqual(question["earlier"][0]["text"],"Use the amber revision identifier.")
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_held_events VALUES(?,?)",(quoted,w.now+1))
        with w.db() as db:
            db.execute("PRAGMA query_only=ON")
            question,=org_agent_history.anchors(db,w.now,actor,event,[event])
            self.assertNotIn("earlier",question)
            self.assertNotIn("reply_to",question)

    def test_current_quote_uses_exact_original_thread(self):
        self.quote()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_quote_uses_exact_original_thread_postgres(self):
        self.quote(postgres=True)

    def test_current_signed_handoff_bounds_duplicate_history(self):
        self.exercise()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_signed_handoff_bounds_duplicate_history_postgres(self):
        self.exercise(postgres=True)
