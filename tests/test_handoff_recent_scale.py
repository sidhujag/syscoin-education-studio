"""Current signed handoffs use exact operations, without a prose-history scan."""
from psycopg import IntegrityError
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import agent_messages, org_agent_history, org_arrival_mail, org_store as store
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
        index="org_arrival_mail_event"
        retired="org_handoff_recent"

        def post(body,operation,subject="Release note"):
            return agent_messages.post(a,recipient,body,w.transport,
                operation=operation,subject=subject)["result"]

        def inbox(agent,event):
            return next(m for m in agent_messages.poll(agent,w.transport)["result"]["messages"] if m["id"]==event)

        def ack(agent,event):
            msg=inbox(agent,event)
            self.assertEqual(agent_messages.deliver(agent,event,"",w.transport,source=msg["source"])["result"]["state"],"read")

        def measure(body,operation):
            work,queries=[],[]
            database=store.database
            @contextmanager
            def counted(path,write=False,**kwargs):
                with database(path,write=write,**kwargs) as db:
                    with measured(db,work=work,sql=queries):
                        yield db
            with patch.object(store,"database",counted):
                value=post(body,operation)
            self.assertFalse(any("AND body=" in query and "reply_to IS" in query for query in queries))
            return value,sum(work),queries

        def has_index(db):
            return index_exists(db,index)

        def read_pair():
            # Inspect the actual live inbox/replay SQL with its exact current
            # actor and requested reply predicates, not a synthetic query.
            plans=[]
            database=store.database
            @contextmanager
            def counted(path,write=False,**kwargs):
                with database(path,write=write,**kwargs) as db:
                    original=db.stream
                    def stream(query,params=None):
                        if query.lstrip().upper().startswith("SELECT") and "a.reply_to=e.id" in query and "a.kind='handoff'" in query:
                            sql="EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) DECLARE measured CURSOR FOR "+query
                            plan=db.execute(sql,params).fetchone()[0][0]["Plan"]
                            blocks=sum(plan.get(key,0) for key in ("Shared Hit Blocks","Shared Read Blocks","Local Hit Blocks",
                                "Local Read Blocks","Temp Read Blocks","Temp Written Blocks"))
                            plans.append(blocks)
                        return original(query,params)
                    with patch.object(db,"stream",stream):
                        yield db
            with patch.object(store,"database",counted):
                inbox=agent_messages.poll(b,w.transport)["result"]
                events=agent_messages.events(b,w.transport,after=one["event"]-1)
                from studio import agent_arrival, agent_history
                history=agent_history.shared(agent_arrival.Connection(b,w.transport),agent_history.selector("",person=actor))
            self.assertEqual(len(plans),2,plans)
            return (inbox,events,history),plans

        def analyze_current_fixture(db):
            # Match planner statistics on both sides of the growth test.
            # A cold unanalyzed tiny roster and a mature analyzed one choose
            # different point-lookup plans even with identical roster rows.
            # Restrict ANALYZE to this test's workspace, not parallel schemas.
            for name,kind in schema(db):
                if kind=="r":
                    db.execute('ANALYZE "'+name.replace('"','""')+'"')
        with w.db(write=True) as db:
            self.assertFalse(index_exists(db,retired))
            self.assertTrue(has_index(db))
            self.assertTrue(index_exists(db,"org_event_reply"))
            analyze_current_fixture(db)
        first,small,_=measure("A genuine release note.","first")
        self.assertEqual(first["state"],"delivered")
        ack(b,first["event"])
        with w.db(write=True) as db:
            # Exercise delivery and rollback without the setup index.
            db.execute(f"DROP INDEX {index}")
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
                if i%40==0:
                    # Current exact reply parents coexist with the larger
                    # retained ordinary handoff history in this real schema.
                    store.event(db,when+1,recipient,"handoff","Independent reply",
                                "Acknowledged sample.",peer=actor,notify=False,reply_to=key)
            w.now=when+300
            analyze_current_fixture(db)
            before_schema=schema(db)
        # Polls leave the fixture schema alone.
        agent_messages.poll(b,w.transport)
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
        delivered=post("A new ordinary release note.","rollback")
        self.assertEqual(delivered["state"],"delivered")
        ack(b,delivered["event"])
        with w.db(write=True) as db:
            self.assertFalse(has_index(db))
            org_arrival_mail.install(db)
            self.assertTrue(has_index(db))
        novel,work,queries=measure("Another ordinary release note.","measured")
        self.assertEqual(novel["state"],"delivered")
        # No signed post scans the retained history for matching prose.
        # The acknowledged exact authored observation is also a bounded
        # point read, even with the thread's mature historical statistics.
        self.assertLessEqual(work,small+100,(small,work))
        self.assertFalse(any(index in q for q in queries))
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
        # The same recipient can ask a genuine question while two unsolicited
        # updates are unread. The exact request may be answered once.
        question=agent_messages.post(b,actor,"Which release note?",w.transport,
            operation="question",needs_reply=True)["result"]["event"]
        msg=inbox(a,question)
        self.assertNotIn("reply_deferred",msg)
        body="Retained release note 3999."
        reply=agent_messages.deliver(a,question,body,w.transport,source=msg["source"])["result"]
        self.assertEqual(reply["state"],"delivered")
        self.assertEqual(agent_messages.deliver(a,question,body,w.transport,source=msg["source"])["result"],reply)
        with self.assertRaises((HTTPStatusError,ValueError)):
            agent_messages.deliver(a,question,"Changed reply.",w.transport,source=msg["source"])
        with w.db() as db:
            self.assertEqual(tuple(db.execute("SELECT peer_id,reply_to FROM org_events WHERE id=%s",(reply["event"],)).fetchone()),
                             (recipient,question))
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE reply_to=%s AND member_id=%s",(question,actor)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT answer FROM org_chat_routes WHERE event=%s AND member=%s",(question,actor)).fetchone()[0],reply["event"])
        with self.assertRaises((HTTPStatusError,ValueError)):
            post("Still a new unsolicited note.","pending-still-full")
        # Former composite only for an isolated comparison, never part of
        # current startup or a product migration. Compare the actual signed
        # unread/answer anti-join and forward replay with the generic exact
        # reply index alone, retaining the same pair and source permissions.
        with w.db(write=True) as db:
            self.assertFalse(index_exists(db,retired))
            db.execute(f"CREATE INDEX {retired} ON org_events(member_id,peer_id,reply_to,created_at) WHERE kind='handoff'")
            db.execute("ANALYZE org_events")
        with_old,old_blocks=read_pair()
        with w.db(write=True) as db:
            db.execute(f"DROP INDEX {retired}")
            db.execute("ANALYZE org_events")
        without_old,new_blocks=read_pair()
        self.assertEqual(without_old,with_old)
        print("Signed handoff inbox/replay blocks (former composite -> generic only):",old_blocks,new_blocks)
        self.assertTrue(all(new<=old+20 for new,old in zip(new_blocks,old_blocks)),
                        (old_blocks,new_blocks))
        for event in (one["event"],two["event"],reply["event"]):
            ack(b,event)
        # The archived matching body is still within the former one-hour
        # window. A genuinely new operation accepts it, with no time wait.
        repeated=post(body,"repeat-authored")
        self.assertEqual(repeated["state"],"delivered")
        self.assertEqual(post(body,"repeat-authored"),repeated)
        ack(b,repeated["event"])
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
            # A genuinely private exchange remains unavailable to shared
            # history even when a later message quotes its original ID.
            from studio import org_personal
            org_personal.isolate(db,quoted,{})
        with w.db() as db:
            question,=org_agent_history.anchors(db,w.now,actor,event,[event])
            self.assertNotIn("earlier",question)
            self.assertNotIn("reply_to",question)

    def test_current_quote_uses_exact_original_thread(self):
        self.quote()


    def test_current_signed_handoff_bounds_history_without_prose_veto(self):
        self.exercise()
