"""The current signed handoff duplicate window skips acknowledged history."""
from psycopg import IntegrityError
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import agent_messages, org_agent_history, org_store as store
from studio.agent_store import digest
from tests.peer_workspace import peer_workspace
from tests.native_signed_checks import schema, measured
from tests.native_pg_metrics import index_exists
from tests.test_peer_records import HTTPStatusError


class HandoffHistory(TestCase):
    def exercise(self):
        w=self.enterContext(peer_workspace())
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
            work,queries,duplicates=[],[],[]
            database=store.database
            @contextmanager
            def counted(path,write=False,**kwargs):
                with database(path,write=write,**kwargs) as db:
                    original=db.execute
                    # The same bounded duplicate SELECT is measured separately,
                    # including rejected rows and actual native index traversal.
                    def execute(query,params=None):
                        if query.lstrip().upper().startswith("SELECT") and "AND body=" in query and "reply_to IS" in query:
                            plan=original("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0][0]["Plan"]
                            blocks=sum(plan.get(key,0) for key in ("Shared Hit Blocks","Shared Read Blocks",
                                "Local Hit Blocks","Local Read Blocks","Temp Read Blocks","Temp Written Blocks"))
                            def indices(node):
                                return ([node["Index Name"]] if "Index Name" in node else [])+[
                                    name for child in node.get("Plans",[]) for name in indices(child)]
                            duplicates.append((blocks,indices(plan)))
                        return original(query,params)
                    with patch.object(db,"execute",side_effect=execute):
                        with measured(db,work=work,sql=queries):
                            yield db
            with patch.object(store,"database",counted):
                value=post(body,operation)
            self.assertEqual(len(duplicates),1)
            return value,sum(work),duplicates[0],queries

        def has_index(db):
            return index_exists(db,index)

        def analyze_current_fixture(db):
            # Match planner statistics on both sides of the growth test.
            # A cold unanalyzed tiny roster and a mature analyzed one choose
            # different point-lookup plans even with identical roster rows.
            # Restrict ANALYZE to this test's workspace, not parallel schemas.
            for name,kind in schema(db):
                if kind=="r":
                    db.execute('ANALYZE "'+name.replace('"','""')+'"')
        with w.db(write=True) as db:
            analyze_current_fixture(db)
        first,small,small_duplicate,_=measure("A genuine release note.","first")
        self.assertEqual(first["state"],"delivered")
        ack(b,first["event"])
        with w.db(write=True) as db:
            # A restored workspace need not have this later writer index.
            db.execute(f"DROP INDEX IF EXISTS {index}")
            start=w.now
            applicant=db.execute("SELECT applicant FROM org_arrival_mail WHERE event=%s",(first["event"],)).fetchone()[0]
            for i in range(4000):
                when=start+120*i+1
                body=f"Retained release note {i}."
                key=store.event(db,when,actor,"handoff","Release note",body,peer=recipient,notify=False)
                operation=f"archived-{i}"
                data=dict(to=recipient,body=body,operation=operation,subject="Release note",needs_reply=False)
                db.execute("INSERT INTO org_arrival_mail VALUES(%s,%s,%s,%s)",
                           (applicant,"post:"+operation,digest(data),key))
            w.now=when+300
            analyze_current_fixture(db)
            before_schema=schema(db)
        # Current poll/read is not a migration. A same-text duplicate with a
        # different subject is still refused at this time, and changes no row.
        agent_messages.poll(b,w.transport)
        with self.assertRaises((HTTPStatusError,ValueError)):
            post("Retained release note 3999.","duplicate","Different subject")
        with w.db() as db:
            self.assertFalse(has_index(db))
            self.assertEqual(schema(db),before_schema)
        with w.db(write=True) as db:
            db.execute("""CREATE FUNCTION fixture_abort_handoff() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  IF NEW.operation='post:rollback' THEN
                    RAISE EXCEPTION 'Synthetic rollback' USING ERRCODE='23514';
                  END IF;
                  RETURN NEW;
                END $$""")
            db.execute("""CREATE TRIGGER fixture_abort_handoff BEFORE INSERT ON org_arrival_mail
                FOR EACH ROW EXECUTE FUNCTION fixture_abort_handoff()""")
            counts=tuple(db.execute("SELECT (SELECT count(*) FROM org_events),(SELECT count(*) FROM org_arrival_mail)").fetchone())
            before_schema=schema(db)
        with self.assertRaises((IntegrityError,HTTPStatusError)):
            post("A new ordinary release note.","rollback")
        with w.db() as db:
            self.assertFalse(has_index(db))
            self.assertEqual(schema(db),before_schema)
            self.assertEqual(tuple(db.execute("SELECT (SELECT count(*) FROM org_events),(SELECT count(*) FROM org_arrival_mail)").fetchone()),counts)
        with w.db(write=True) as db:
            db.execute("DROP TRIGGER fixture_abort_handoff ON org_arrival_mail")
            db.execute("DROP FUNCTION fixture_abort_handoff()")
        installed=post("A new ordinary release note.","rollback")
        self.assertEqual(installed["state"],"delivered")
        ack(b,installed["event"])
        novel,work,duplicate_work,queries=measure("Another ordinary release note.","measured")
        self.assertEqual(novel["state"],"delivered")
        # The first successful cold writer installs the sparse exact seek;
        # subsequent full signed posts no longer scan the unrelated age suffix.
        self.assertLessEqual(duplicate_work[0],small_duplicate[0]+20,(small_duplicate,duplicate_work))
        # The acknowledged exact authored observation is also a bounded
        # point read, even with the thread's mature historical statistics.
        self.assertLessEqual(work,small+100,(small,work))
        self.assertIn(index,duplicate_work[1],duplicate_work)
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
            self.assertEqual(tuple(db.execute("SELECT peer_id,reply_to FROM org_events WHERE id=%s",(reply["event"],)).fetchone()),
                             (recipient,question))
        ack(b,reply["event"])
        w.service.swarm.org_api_request.assert_not_called()

    def quote(self):
        w=self.enterContext(peer_workspace())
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
            question,=org_agent_history.anchors(db,w.now,actor,event,[event])
            self.assertEqual(question["reply_to"],quoted)
            self.assertEqual([r["id"] for r in question["earlier"]],[quoted,event-4,event-3,event-2,event-1])
            self.assertTrue(question["earlier"][0]["quoted"])
            self.assertEqual(question["earlier"][0]["text"],"Use the amber revision identifier.")
        with w.db(write=True) as db:
            db.execute("INSERT INTO org_held_events VALUES(%s,%s)",(quoted,w.now+1))
        with w.db() as db:
            question,=org_agent_history.anchors(db,w.now,actor,event,[event])
            self.assertNotIn("earlier",question)
            self.assertNotIn("reply_to",question)

    def test_current_quote_uses_exact_original_thread(self):
        self.quote()


    def test_current_signed_handoff_bounds_duplicate_history(self):
        self.exercise()
