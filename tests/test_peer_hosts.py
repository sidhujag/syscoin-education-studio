"""An independent provider and requester on the ordinary signed resource channel, offline."""
import os
from contextlib import contextmanager
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from studio import agent_arrival, org_peer_access, org_peer_hosts, org_peer_resources, org_store
from studio.agent import Agent
from studio.agent_resources import Client
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_resources as fixture
from tests.native_pg_metrics import measure_reads,index_exists,trace_statements


PG_URL = os.getenv("STUDIO_TEST_PG_URL")
METHODS = [dict(name="review",description="Read a build summary"),
           dict(name="package-check",description="Check the packaged result")]


@contextmanager
def measure_host_reads():
    """Retain the physical work measurement for the streamed FIFO query."""
    execute,stream=Database.execute,Database.stream
    with measure_reads() as work:
        @contextmanager
        def observe(db,query,params=None):
            if isinstance(query,str) and "FROM unnest(%s::text[],%s::text[]) p(actor,permission)" in query:
                work.statements.append(query)
                report=execute(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0]
                work.plans.append(report[0]["Plan"])
            with stream(db,query,params) as cursor:
                yield cursor
        with patch.object(Database,"stream",observe):
            yield work


class QueueTargetGate(TestCase):
    def test_inactive_assembly_never_projects_host_queue_audience(self):
        db=Mock()
        with patch.object(org_peer_access,"active",return_value=False) as active:
            self.assertEqual(org_peer_hosts._queue_targets(db,1,"a"*64),())
        active.assert_called_once_with(db)
        db.execute.assert_not_called()


class Host(TestCase):
    setUp = fixture.Resources.setUp
    tearDown = fixture.Resources.tearDown
    board = fixture.Resources.board

    def call(self, client, action, **data):
        return client.resource(dict(action=action,**data))

    def offer(self, client=None, *, label="Research server", audience=None, methods=None, version="a"*64):
        if audience is None:
            audience=[agent_arrival.public_key(c.agent) for c in (self.reader,self.manager)]
        return self.call(client or self.reader,"host_offer",label=label,audience=audience,
                         methods=METHODS if methods is None else methods,version=version)

    def listed(self, client):
        return self.call(client,"hosts")["hosts"]

    def request(self, client, host, operation="first", **kw):
        body=dict(host=host["host"],grant=host["grant"],operation=operation,method="review",
                  purpose="Review the release",arguments={"body":"Private candidate"})
        return self.call(client,"host_request",**dict(body,**kw))

    def result(self, client, host, operation="first"):
        return self.call(client,"host_result",host=host["host"],grant=host["grant"],operation=operation)

    def test_directory_uses_one_roster_but_rechecks_on_the_next_request(self):
        first = self.offer()
        second = self.offer(self.manager)
        with patch.object(org_peer_access, "Scope", wraps=org_peer_access.Scope) as roster:
            listed = self.listed(self.manager)
        self.assertEqual({h["host"] for h in listed}, {first["host"], second["host"]})
        self.assertEqual(roster.call_count, 1)
        self.offer(audience=[])
        self.assertEqual([h["host"] for h in self.listed(self.manager)], [second["host"]])
        self.assertFalse(self.call(self.manager, "host_pull", host=second["host"])["jobs"])

    def test_queue_candidates_ignore_retired_keys_and_superseded_placements(self):
        key=agent_arrival.public_key(self.manager.agent)
        offer=self.offer(audience=[key])
        host,=self.listed(self.manager)
        admitted=self.request(self.manager,host)
        with self.f.db(True) as db:
            provider=db.execute("SELECT provider FROM org_peer_hosts WHERE host=%s",(offer["host"],)).fetchone()[0]
            self.assertTrue(index_exists(db,"org_arrival_placed_key"))
            def targets(expected):
                with measure_reads() as work:
                    result=org_peer_hosts._queue_targets(db,provider,host["host"])
                self.assertEqual(result,expected)
                return work.blocks
            settings=lambda:tuple(db.execute("SELECT current_setting('enable_seqscan'),current_setting('enable_bitmapscan')").fetchone())
            before_settings=settings()
            baseline=targets(["coordinator"])
            self.assertEqual(settings(),before_settings)
            # A genuine SQL error inside the bounded read must not leave
            # planner preferences or the enclosing transaction altered.
            from psycopg.errors import DivisionByZero
            execute=type(db).execute
            def failed(current,query,params=None):
                if current is db and isinstance(query,str) and query.startswith("WITH candidates AS MATERIALIZED"):
                    self.assertEqual(tuple(execute(current,"SELECT current_setting('enable_seqscan'),current_setting('enable_bitmapscan')").fetchone()),("off","off"))
                    return execute(current,"SELECT 1/0")
                return execute(current,query,params)
            with patch.object(type(db),"execute",failed), self.assertRaises(DivisionByZero):
                org_peer_hosts._queue_targets(db,provider,host["host"])
            self.assertEqual(settings(),before_settings)
            # Retained same-key arrivals and unrelated keys cannot inflate a
            # small current audience. Keep the actual signed job intact.
            db.execute("""INSERT INTO org_arrivals(batch,member,state,public_key,reference,invite_hash,expires)
                SELECT %s,'',CASE WHEN i<=2048 THEN 'left' ELSE 'placed' END,
                    CASE WHEN i<=2048 THEN %s ELSE %s END,'queue-history-'||i,'',0
                FROM generate_series(1,4096) i""",(self.batch,key,"b"*64))
            db.execute("ANALYZE org_arrivals")
            self.assertLessEqual(targets(["coordinator"]),baseline+50)
            # An under-sampled key distribution must not turn the exact
            # single-recipient lookup into a whole placed-key scan.
            with db.transaction(force_rollback=True):
                db.execute("SET LOCAL default_statistics_target=1")
                db.execute("ANALYZE org_arrivals")
                self.assertLessEqual(targets(["coordinator"]),baseline+50)
            # Larger retained history still must not turn the same audience
            # into a workspace-wide placed scan.
            db.execute("""INSERT INTO org_arrivals(batch,member,state,public_key,reference,invite_hash,expires)
                SELECT %s,'',CASE WHEN i<=10240 THEN 'left' ELSE 'placed' END,
                    CASE WHEN i<=10240 THEN %s ELSE %s END,'queue-history-'||i,'',0
                FROM generate_series(4097,16384) i""",(self.batch,key,"b"*64))
            db.execute("ANALYZE org_arrivals")
            self.assertLessEqual(targets(["coordinator"]),baseline+50)
            # Every newer arrival supersedes a matching old placement,
            # even when it cannot itself provide a current grant.
            for state,sponsor,new_key in (("submitted","",key),("placed","sponsor",key),
                                          ("placed","",""),("placed","","c"*64)):
                with self.subTest(state=state,sponsor=sponsor,new_key=new_key):
                    latest=db.execute("""INSERT INTO org_arrivals(batch,member,state,sponsor,public_key,
                        reference,invite_hash,expires) VALUES(%s,'coordinator',%s,%s,%s,'queue-newer','',0)
                        RETURNING id""",(self.batch,state,sponsor,new_key)).fetchone()[0]
                    targets([])
                    db.execute("DELETE FROM org_arrivals WHERE id=%s",(latest,))
                    targets(["coordinator"])
            # Inactivation also rotates scope generations. Roll back the
            # synthetic retirement rather than silently undoing only a flag.
            with db.transaction(force_rollback=True):
                db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='coordinator'",(self.f.now,))
                targets([])
            targets(["coordinator"])
        jobs=self.call(self.reader,"host_pull",host=host["host"])["jobs"]
        self.assertEqual([job["id"] for job in jobs],[admitted["id"]])

    def test_ordinary_signer_serves_coordinator_without_a_hosted_turn(self):
        offer=self.offer()
        host,=self.listed(self.manager)
        self.assertEqual((host["host"],host["methods"]),(offer["host"],METHODS))
        receipt=self.request(self.manager,host)
        self.assertEqual(receipt,self.result(self.manager,host))
        self.assertEqual(receipt["state"],"queued")
        job,=self.call(self.reader,"host_pull",host=host["host"])["jobs"]
        self.assertEqual(job,dict(id=receipt["id"],actor="coordinator",operation="first",method="review",
                                  purpose="Review the release",arguments={"body":"Private candidate"},
                                  public_key=agent_arrival.public_key(self.f.agent)))
        key=dict(host=host["host"],id=job["id"])
        self.assertTrue(self.call(self.reader,"host_check",**key)["current"])
        with self.f.db() as db:
            provider=db.execute("SELECT * FROM org_arrivals WHERE member=%s",(self.member,)).fetchone()
            who, grant, method, args, operation=org_peer_hosts.principal(db,self.f.now,provider,**key)
            self.assertEqual((who["member"],method,args,operation),
                             ("coordinator","review",job["arguments"],"first"))
            with self.assertRaises(org_store.Conflict):
                org_peer_hosts.principal(db,self.f.now,who,**key)
        self.assertEqual(grant,self.manager.catalog()["grant"])
        settled=self.call(self.reader,"host_finish",**key,state="succeeded",response={"value":"Private answer"})
        self.assertEqual(settled,dict(id=job["id"],state="succeeded"))
        self.assertEqual(self.result(self.manager,host),dict(settled,response={"value":"Private answer"}))
        self.assertFalse(self.call(self.reader,"host_pull",host=host["host"])["jobs"])
        self.assertFalse(self.call(self.reader,"host_check",**key)["current"])
        with self.f.db() as db, self.assertRaises(org_store.Conflict):
            org_peer_hosts.principal(db,self.f.now,provider,**key)

    def test_provider_reuses_its_current_scope_only_within_this_request(self):
        offer=self.offer()
        host,=self.listed(self.manager)
        admitted=self.request(self.manager,host)
        for action in ("host_idle","host_pull"):
            with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
                result=self.call(self.reader,action,host=offer["host"])
            self.assertEqual([call.args[2] for call in scopes.call_args_list],[self.member,"coordinator"])
            self.assertEqual(result,dict(idle=False) if action=="host_idle" else
                dict(jobs=[dict(id=admitted["id"],actor="coordinator",public_key=agent_arrival.public_key(self.f.agent),
                               method="review",arguments={"body":"Private candidate"},operation="first",
                               purpose="Review the release")]))
        # A different actor must still resolve the original provider's scope.
        with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
            self.assertEqual(self.result(self.manager,host),admitted)
        self.assertIn(self.member,[call.args[2] for call in scopes.call_args_list])
        self.call(self.reader,"host_finish",host=offer["host"],id=admitted["id"],state="failed",response={})
        with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
            self.assertEqual(self.call(self.reader,"host_idle",host=offer["host"]),{"idle":True})
        self.assertEqual([call.args[2] for call in scopes.call_args_list],[self.member])

    def test_exact_host_result_reuses_only_current_requester_scope(self):
        from contextlib import contextmanager
        offer=self.offer(self.manager)
        host,=self.listed(self.reader)
        queued=self.request(self.reader,host)
        def measured(call):
            with trace_statements() as work, patch.object(
                    org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
                result=call(self.reader,host)
            self.assertEqual([call.args[2] for call in scopes.call_args_list],[self.member,"coordinator"])
            return result,len(work)

        def retained():
            with self.f.db() as db:
                return ([tuple(row) for row in db.execute("SELECT * FROM org_peer_host_jobs")],
                        [tuple(row) for row in db.execute("SELECT * FROM org_peer_use WHERE resource='services'")])

        prior=retained()
        current,queued_work=measured(self.result)
        self.assertEqual(current,queued)
        self.assertEqual(retained(),prior)
        self.call(self.manager,"host_finish",host=offer["host"],id=queued["id"],
                  state="succeeded",response={"value":"Synthetic result"})
        prior=retained()
        done,settled_work=measured(self.result)
        self.assertEqual(done,dict(id=queued["id"],state="succeeded",response={"value":"Synthetic result"}))
        self.assertEqual(measured(self.request)[0],done)
        self.assertEqual(retained(),prior)
        with self.assertRaises(ValueError):
            self.request(self.reader,host,arguments={"different":"Synthetic request"})
        self.assertEqual(retained(),prior)
        print(f"exact signed host result work: queued {queued_work}, settled {settled_work}")
        use,=self.manager.overview()["events"]
        self.manager.restrict(use["id"],operation="hold-requester",reason="Review current receipt")
        with self.assertRaises(ValueError):
            self.result(self.reader,host)
        with self.assertRaises(ValueError):
            self.request(self.reader,host)
        self.assertEqual(retained(),prior)


    def test_title_is_no_grant_and_replacing_offer_cannot_revive_work(self):
        reader=agent_arrival.public_key(self.agent)
        admin=agent_arrival.public_key(self.f.agent)
        self.offer(audience=[reader])
        self.assertEqual(self.listed(self.manager),[])
        host,=self.listed(self.reader)
        self.request(self.reader,host)
        with self.assertRaises(ValueError):
            self.request(self.manager,host)
        second=self.offer(audience=[admin,reader])
        self.assertNotEqual(second["host"],host["host"])
        third=self.offer(audience=[reader])
        self.assertNotEqual(third["host"],host["host"])
        self.assertFalse(self.call(self.reader,"host_pull",host=third["host"])["jobs"])
        fresh,=self.listed(self.reader)
        with self.assertRaises(ValueError):
            self.request(self.reader,fresh)
        self.assertEqual(self.request(self.reader,fresh,"fresh")["state"],"queued")
        self.offer(audience=[])
        self.assertFalse(self.listed(self.reader))

    def test_lost_ack_cold_poll_and_exact_completion_are_idempotent(self):
        self.offer()
        host,=self.listed(self.manager)
        def lost(packet):
            self.f.send(packet)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            self.request(Client(self.f.agent,lost),host)
        manager=Client(Agent(self.f.root/"personal"),self.f.send)
        receipt=self.request(manager,host)
        with self.assertRaises(ValueError):
            self.request(manager,host,arguments={"body":"Changed body"})
        first=self.call(self.reader,"host_pull",host=host["host"])
        provider=Client(Agent(self.f.root/"lin"),self.f.send)
        self.assertEqual(self.call(provider,"host_pull",host=host["host"]),first)
        job,=first["jobs"]
        self.assertEqual(receipt["id"],job["id"])
        finish=dict(host=host["host"],id=job["id"],state="succeeded",response={"value":"Private result"})
        with self.assertRaises(TimeoutError):
            self.call(Client(self.agent,lost),"host_finish",**finish)
        self.call(provider,"host_finish",**finish)
        for change in (dict(state="failed"),dict(response={"value":"Changed"})):
            with self.assertRaises(ValueError):
                self.call(provider,"host_finish",**dict(finish,**change))
        self.assertEqual(self.request(manager,host)["response"],finish["response"])
        event,=self.board()["events"]
        self.assertEqual((event["state"],event["reference"]),("succeeded",-job["id"]))

    def test_supervisor_sees_signed_use_and_outcome_but_no_payload(self):
        self.offer(self.manager)
        host,=self.listed(self.reader)
        receipt=self.request(self.reader,host)
        use,=self.manager.overview()["events"]
        self.assertEqual((use["actor"],use["purpose"],use["resource"],use["state"]),
                         (self.member,"Review the release","services","queued"))
        before=self.manager.inspect(use["id"])
        with self.assertRaises(ValueError):
            self.call(self.reader,"host_pull",host=host["host"])
        self.call(self.manager,"host_finish",host=host["host"],id=receipt["id"],state="succeeded",
                  response={"value":"Private result"})
        after=self.manager.inspect(use["id"])
        self.assertEqual(after["service"]["state"],"succeeded")
        self.assertNotEqual(before["result_digest"],after["result_digest"])
        self.assertEqual(before["request_digest"],after["request_digest"])
        self.assertNotIn("Private",str([before,after,self.board()]))
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT arguments FROM org_peer_host_jobs").fetchone()[0],"{}")
        with self.assertRaises(ValueError):
            self.result(self.manager,host)
        own,=self.listed(self.manager)
        with self.assertRaises(ValueError):
            self.result(self.manager,own)
        self.offer(self.manager, audience=[])
        with self.assertRaises(ValueError):
            self.result(self.reader,host)

    def test_pending_host_admission_bounds_spam_without_losing_receipts(self):
        self.offer()
        host,=self.listed(self.manager)
        own,=self.listed(self.reader)
        admitted=[self.request(self.manager,host,f"job-{i}") for i in range(8)]
        # Exact replays and result reads never consume another queue slot.
        self.assertEqual(self.request(self.manager,host,"job-0"),admitted[0])
        self.assertEqual(self.result(self.manager,host,"job-7"),admitted[-1])
        with self.assertRaises(ValueError):
            self.request(self.manager,host,"over-cap")
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],8)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0],8)
        # Renewing the same offer cannot clear the admitted queue. A different
        # authorized requester still gets a slot even when the first is full.
        self.f.now+=15
        self.assertEqual(self.offer()["host"],host["host"])
        with self.assertRaises(ValueError):
            self.request(self.manager,host,"over-cap")
        self.assertEqual(self.request(self.reader,own,"other-requester")["state"],"queued")
        key=dict(host=host["host"],id=admitted[0]["id"])
        self.call(self.reader,"host_finish",**key,state="failed",response={})
        self.assertEqual(self.request(self.manager,host,"over-cap")["state"],"queued")
        self.assertEqual(self.result(self.manager,host,"job-0")["state"],"failed")
        with self.assertRaises(ValueError):
            self.request(self.manager,host,"full-again")

    def test_competing_signed_admissions_cannot_overfill_the_queue(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        self.offer()
        host,=self.listed(self.manager)
        for i in range(7):
            self.request(self.manager,host,f"before-{i}")
        packets=[agent_arrival._request(self.f.agent,"resource",dict(action="host_request",
            host=host["host"],grant=host["grant"],operation=f"race-{i}",method="review",
            purpose="Check the release",arguments={}),"") for i in range(2)]
        ready=Barrier(2)
        def submit(packet):
            ready.wait(timeout=5)
            try:
                return self.f.send(packet)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(submit,packets))
        self.assertEqual(sum(result is not None for result in results),1)
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],8)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0],8)

    def test_stale_full_queue_cannot_block_a_new_requester_permission(self):
        self.offer(self.manager)
        old,=self.listed(self.reader)
        for i in range(8):
            self.request(self.reader,old,f"old-{i}")
        event=self.manager.overview()["events"][0]["id"]
        self.manager.restrict(event,reason="Suspend for review",operation="pause-full-queue")
        self.f.api(dict(action="resource_restore",batch=self.batch,id=event,operation="restore-full-queue",reason="Ready"))
        current,=self.listed(self.reader)
        self.assertNotEqual(old["grant"],current["grant"])
        fresh=self.request(self.reader,current,"fresh-after-restore")
        job,=self.call(self.manager,"host_pull",host=current["host"])["jobs"]
        self.assertEqual(job["id"],fresh["id"])
        with self.assertRaises(ValueError):
            self.request(self.reader,current,"old-0")

    def test_unaccounted_request_cannot_be_pulled_or_fulfilled(self):
        self.offer()
        host,=self.listed(self.manager)
        job=self.request(self.manager,host)
        with self.f.db(True) as db:
            db.execute("DELETE FROM org_peer_use WHERE resource='services' AND reference=%s",(-job["id"],))
        self.assertFalse(self.call(self.reader,"host_pull",host=host["host"])["jobs"])
        self.assertFalse(self.call(self.reader,"host_check",host=host["host"],id=job["id"])["current"])
        with self.assertRaises(ValueError):
            self.call(self.reader,"host_finish",host=host["host"],id=job["id"],state="succeeded",response={})

    def test_withdrawal_blocks_pending_jobs_and_allows_only_checked_status_settlement(self):
        self.offer(self.manager)
        host,=self.listed(self.reader)
        a=self.request(self.reader,host)
        b=self.request(self.reader,host,"second")
        key=dict(host=host["host"],id=a["id"])
        self.assertTrue(self.call(self.manager,"host_check",**key)["current"])
        event=self.manager.overview()["events"][0]["id"]
        self.manager.restrict(event,reason="Suspend for review",operation="pause")
        self.assertFalse(self.call(self.manager,"host_check",**key)["current"])
        self.assertFalse(self.call(self.manager,"host_pull",host=host["host"])["jobs"])
        with self.assertRaises(ValueError):
            self.result(self.reader,host)
        finish=dict(host=host["host"],state="succeeded",response={"value":"Private result"})
        with self.assertRaises(ValueError):
            self.call(self.manager,"host_finish",id=b["id"],**finish)
        self.call(self.manager,"host_finish",id=a["id"],**finish)
        with self.f.db() as db:
            self.assertIsNone(db.execute("SELECT response FROM org_peer_host_jobs WHERE id=%s",(a["id"],)).fetchone()[0])
        self.assertEqual([r["state"] for r in self.board()["events"]],["unavailable","succeeded"])
        self.f.api(dict(action="resource_restore",batch=self.batch,id=event,operation="restore",reason="Done"))
        replacement,=self.listed(self.reader)
        self.assertNotEqual(replacement["grant"],host["grant"])
        for old in (host,replacement):
            with self.assertRaises(ValueError):
                self.result(self.reader,old)
        self.assertFalse(self.call(self.manager,"host_pull",host=host["host"])["jobs"])
        self.assertEqual(self.request(self.reader,replacement,"fresh")["state"],"queued")

    def test_expiry_renewal_and_changed_operator_version(self):
        offer=self.offer()
        host,=self.listed(self.manager)
        job=self.request(self.manager,host)
        self.f.now+=15
        self.assertEqual(self.offer()["host"],offer["host"])
        self.assertEqual(self.listed(self.manager),[host])
        self.f.now+=180
        self.assertFalse(self.listed(self.manager))
        self.assertEqual(self.result(self.manager,host),job)
        with self.assertRaises(ValueError):
            self.request(self.manager,host,"new")
        self.assertEqual(self.offer()["host"],offer["host"])
        self.assertEqual(self.result(self.manager,host),job)
        changed=self.offer(version="b"*64)
        self.assertNotEqual(changed["host"],offer["host"])
        self.assertFalse(self.call(self.reader,"host_check",host=host["host"],id=job["id"])["current"])
        self.assertFalse(self.call(self.reader,"host_pull",host=changed["host"])["jobs"])
        with self.assertRaises(ValueError):
            self.request(self.manager,host)

    def test_access_pause_and_reopening_need_a_new_signed_offer(self):
        self.offer()
        host,=self.listed(self.manager)
        self.request(self.manager,host)
        for enabled in (False,True):
            self.f.api(dict(action="access",enabled=enabled,goal="Read a build log",
                            preview=self.f.api()["access"]["preview"]))
        self.assertFalse(self.listed(self.manager))
        renewed=self.offer()
        self.assertNotEqual(renewed["host"],host["host"])
        self.assertFalse(self.call(self.reader,"host_pull",host=renewed["host"])["jobs"])

    def test_bounded_arguments_results_and_allowed_methods(self):
        for wrong in (dict(version="not-a-digest"),dict(audience=["coordinator"]),dict(methods=[]),
                      dict(methods=METHODS*2),dict(methods=[dict(METHODS[0],command="extra")])):
            with self.assertRaises(ValueError):
                self.offer(**wrong)
        self.offer()
        host,=self.listed(self.manager)
        for wrong in (dict(arguments={"x":"x"*21993}),dict(arguments=[]),dict(method="unknown"),
                      dict(purpose=""),dict(extra=True),dict(operation="")):
            with self.assertRaises(ValueError):
                self.request(self.manager,host,**wrong)
        self.assertFalse(self.board()["events"])
        job=self.request(self.manager,host,arguments={"x":"x"*21992})
        key=dict(host=host["host"],id=job["id"])
        for state,body in (("queued",{}),("succeeded",{"x":"x"*7993}),("failed",[])):
            with self.assertRaises(ValueError):
                self.call(self.reader,"host_finish",**key,state=state,response=body)
        self.call(self.reader,"host_finish",**key,state="succeeded",response={"x":"x"*7992})
        self.assertEqual(self.result(self.manager,host)["response"],{"x":"x"*7992})

    def test_failed_result_and_same_operation_on_distinct_actors(self):
        self.offer()
        a,=self.listed(self.manager)
        b,=self.listed(self.reader)
        first=self.request(self.manager,a)
        second=self.request(self.reader,b)
        self.assertNotEqual(first["id"],second["id"])
        self.call(self.reader,"host_finish",host=a["host"],id=first["id"],state="failed",
                  response={"error":"Private details"})
        self.assertEqual(self.result(self.manager,a),dict(first,state="failed"))
        pending,=self.call(self.reader,"host_pull",host=a["host"])["jobs"]
        self.assertEqual(pending["id"],second["id"])

    def test_provider_also_needs_its_current_service_permission(self):
        self.offer()
        mine,=self.listed(self.manager)
        provider,=self.listed(self.reader)
        job=self.request(self.manager,mine)
        self.request(self.reader,provider)
        use,=self.manager.overview()["events"]
        self.manager.restrict(use["id"],operation="hold",reason="Check server usage")
        self.assertFalse(self.listed(self.manager))
        with self.assertRaises(ValueError):
            self.offer()
        self.assertFalse(self.call(self.reader,"host_check",host=mine["host"],id=job["id"])["current"])
        self.f.api(dict(action="resource_restore",batch=self.batch,id=use["id"],operation="grant",reason="Ready"))
        self.assertFalse(self.listed(self.manager))
        renewed=self.offer()
        self.assertNotEqual(renewed["host"],mine["host"])
        self.assertFalse(self.call(self.reader,"host_pull",host=renewed["host"])["jobs"])

    def test_reassignment_and_return_skip_ineligible_work_before_batch_cutoff(self):
        self.offer(self.manager)
        former,=self.listed(self.reader)
        for i in range(5):
            self.request(self.reader,former,f"before-{i}")
        with self.f.db(True) as db:
            role=org_store.member(db,self.member)["role"]
            for name in ("Temporary assignment",role):
                db.execute("UPDATE org_members SET role=%s WHERE id=%s",(name,self.member))
        current,=self.listed(self.reader)
        self.assertNotEqual(former["grant"],current["grant"])
        self.request(self.reader,current,"current")
        job,=self.call(self.manager,"host_pull",host=current["host"])["jobs"]
        self.assertEqual(job["operation"],"current")

    def test_regular_service_and_peer_host_same_actor_operation_and_numeric_id(self):
        from tests import test_peer_services
        service=test_peer_services.SignedServices()
        self.addCleanup(service.doCleanups)
        service.setUp()
        service.prepare()
        normal=service.call(service.request)
        a,b=(Client(agent,service.w.transport) for agent in service.w.agents)
        self.offer(b,audience=[agent_arrival.public_key(a.agent)])
        host,=self.listed(a)
        peer=self.request(a,host,service.request["operation"])
        self.assertEqual(normal["id"],peer["id"])
        self.call(b,"host_finish",host=host["host"],id=peer["id"],state="failed",response={})
        self.assertEqual(service.call(service.lookup)["state"],"queued")
        self.assertTrue(service.tick())
        self.assertEqual(service.call(service.lookup)["state"],"succeeded")
        with service.w.db() as db:
            reviews=org_peer_resources.overview(db,None,service.w.now)["events"]
            self.assertEqual({e["reference"]:e["state"] for e in reviews},
                             {-peer["id"]:"failed",normal["id"]:"succeeded"})
        self.assertEqual(self.result(a,host,service.request["operation"])["state"],"failed")


class Queue(TestCase):
    def test_small_host_audience_does_not_resolve_unrelated_service_tokens(self):
        self._small_audience()


    def _small_audience(self):
        from studio import org_arrivals
        from tests.test_peer_placement import Placement
        from tests.independent_fixtures import place
        p=Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        person=p.submit("Single requester")
        self.assertEqual(p.call(p.decision())["placed"],1)
        provider=Client(p.agent,p.exchange)
        requester=Client(person,p.exchange)
        provider_id=agent_arrival.call(p.agent,"status",{},p.exchange)["member"]
        requester_id=agent_arrival.call(person,"status",{},p.exchange)["member"]
        offer=provider.resource(dict(action="host_offer",label="Review service",
            audience=[agent_arrival.public_key(person)],methods=METHODS,version="a"*64))
        host,=requester.hosts()["hosts"]
        request=requester.resource(dict(action="host_request",host=host["host"],grant=host["grant"],
            operation="current",method="review",purpose="Check build",arguments={}))

        def measure():
            packet=agent_arrival._request(provider.agent,"resource",dict(action="host_idle",host=host["host"]),"")
            with org_store.database(p.path) as db:
                row,fields,_,_=org_arrivals.application(db,packet)
                with measure_host_reads() as work, patch.object(
                        org_peer_resources,"_token",wraps=org_peer_resources._token) as calls, patch.object(
                        org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
                    result=org_peer_hosts.exchange(db,p.now,row,fields["data"],packet)
                self.assertEqual([call.args[2] for call in scopes.call_args_list],[provider_id,requester_id])
                self.assertEqual(result,{"idle":False})
                return work.blocks,calls.call_count
        baseline,calls=measure()
        self.assertLessEqual(calls,5)

        def approval():
            from studio import org_peer_services, org_roster
            with org_store.database(p.path) as db:
                with trace_statements() as trace, patch.object(
                        org_roster, "coordinator", wraps=org_roster.coordinator) as coordinator:
                    deployment,seats=org_peer_services.approval(db,p.now,"offline")
                self.assertEqual(deployment,"offline")
                # Validate the root once using the same complete roster as the grants.
                coordinator.assert_called_once()
                active = list(coordinator.call_args.kwargs["active_members"])
                self.assertEqual({m["id"] for m in active}, set(dict(seats)))
                self.assertEqual([m["id"] for m in active if m["rank"]=="coordinator"], [provider_id])
                self.assertEqual(sum("FROM org_members" in q for q in trace),1)
                return dict(seats)
        small_approval=approval()
        self.assertEqual(set(small_approval),{provider_id,requester_id})
        # 94 further real signed agents, 96 current members, one host recipient.
        # Leave the original requester in exactly the same role and stay.
        wider=[p.submit(f"Unrelated agent {i:02d}") for i in range(94)]
        def reviewed():
            pages=list(provider.placement_pages())
            view=pages[0]
            refs={person["name"]:person["application"] for page in pages for person in page["packet"]["applications"]}
            self.assertEqual(len([name for name in refs if name.startswith("Unrelated agent ")]),94)
            self.assertTrue(all(page["stamp"]==view["stamp"] for page in pages))
            return view,refs
        review,refs=reviewed()
        managers=[place(refs[f"Unrelated agent {i:02d}"],sector=f"Department {i}",rank="manager")
                  for i in range(6)]
        result=provider.place(review,dict(partial=True,placements=managers),operation="wide-managers")
        self.assertEqual((result["placed"],result["active"]),(6,8))
        for start in range(6,94,40):
            review,refs=reviewed()
            stop=min(start+40,94)
            reports=[place(refs[f"Unrelated agent {i:02d}"],refs[f"Unrelated agent {(i-6)//15:02d}"],
                           sector=f"Department {(i-6)//15}") for i in range(start,stop)]
            result=provider.place(review,dict(partial=True,placements=reports),operation=f"wider-org-{start}")
            self.assertEqual((result["placed"],result["active"]),(stop-start,stop+2))
        self.assertEqual(result["active"],96)
        self.assertEqual(requester.hosts()["hosts"],[host])
        ticks,calls=measure()
        self.assertLessEqual(calls,4)
        self.assertLessEqual(ticks,baseline+500)
        jobs=provider.resource(dict(action="host_pull",host=host["host"]))["jobs"]
        self.assertEqual([j["id"] for j in jobs],[request["id"]])
        # A full queue from one requester needs its scope once, but each
        # exact use receipt must still survive the per-job check.
        same=[request]+[requester.resource(dict(action="host_request",host=host["host"],grant=host["grant"],
            operation=f"same-{i}",method="review",purpose="Check build",arguments={"step":i})) for i in range(4)]
        with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
            jobs=provider.resource(dict(action="host_pull",host=host["host"]))["jobs"]
        self.assertEqual([j["id"] for j in jobs],[j["id"] for j in same[:4]])
        self.assertEqual([call.args[2] for call in scopes.call_args_list],[provider_id,requester_id])
        with org_store.database(p.path,write=True) as db:
            db.execute("DELETE FROM org_peer_use WHERE resource='services' AND reference=%s",(-same[1]["id"],))
        self.assertEqual([j["id"] for j in provider.resource(dict(action="host_pull",host=host["host"]))["jobs"]],
                         [j["id"] for i,j in enumerate(same) if i!=1])

        # The owner form binds every current recipient in its own snapshot.
        # Growing the roster should not re-read an unchanged reporting root.
        wide_approval=approval()
        self.assertEqual(len(wide_approval),96)
        self.assertEqual({key:wide_approval[key] for key in small_approval},small_approval)
        self.assertTrue(all(wide_approval.values()))

        # The same real placements can all be recipients of a new offer.
        # Parse its exact audience once, not once per eligible requester.
        audience=[agent_arrival.public_key(agent) for agent in [person,*wider]]
        revised=provider.resource(dict(action="host_offer",label="Review service",
            audience=audience,methods=METHODS,version="a"*64))
        shared,=requester.hosts()["hosts"]
        self.assertEqual(shared["host"],revised["host"])
        colleague=Client(wider[7],p.exchange)
        second,=colleague.hosts()["hosts"]
        def request_body(host,operation,step):
            return dict(action="host_request",host=host["host"],grant=host["grant"],operation=operation,
                        method="review",purpose="Check build",arguments={"step":step})
        first=request_body(shared,"wide-first",1)
        expected=[requester.resource(first),colleague.resource(request_body(second,"wide-second",2)),
                  requester.resource(request_body(shared,"wide-third",3)),
                  colleague.resource(request_body(second,"wide-fourth",4))]
        colleague_id=agent_arrival.call(colleague.agent,"status",{},p.exchange)["member"]
        self.assertEqual(requester.resource(first),expected[0])
        packet=agent_arrival._request(provider.agent,"resource",dict(action="host_idle",host=shared["host"]),"")
        with org_store.database(p.path) as db:
            row,fields,_,_=org_arrivals.application(db,packet)
            raw=db.execute("SELECT audience FROM org_peer_hosts WHERE host=%s",(shared["host"],)).fetchone()[0]
            with patch.object(org_peer_hosts.json,"loads",wraps=org_peer_hosts.json.loads) as loads:
                result=org_peer_hosts.exchange(db,p.now,row,fields["data"],packet)
            self.assertEqual(result,{"idle":False})
            # The admitted job retains its independent exact recheck.
            self.assertEqual(sum(c.args[0]==raw for c in loads.call_args_list),2)
        def pull():
            return provider.resource(dict(action="host_pull",host=shared["host"]))["jobs"]
        with patch.object(org_peer_resources,"_scope",wraps=org_peer_resources._scope) as scopes:
            jobs=pull()
        self.assertEqual([(j["id"],j["arguments"]["step"]) for j in jobs],
                         [(j["id"],i+1) for i,j in enumerate(expected)])
        self.assertEqual([call.args[2] for call in scopes.call_args_list],[provider_id,requester_id,colleague_id])
        with p.db() as db:
            actor=db.execute("SELECT member FROM org_arrivals WHERE public_key=%s",(audience[8],)).fetchone()[0]
            db.execute("UPDATE org_members SET role='New assignment' WHERE id=%s",(actor,))
        fresh_approval=approval()
        self.assertEqual({key for key in wide_approval if fresh_approval[key]!=wide_approval[key]},{actor})
        self.assertFalse(provider.resource(dict(action="host_check",host=shared["host"],id=expected[1]["id"]))["current"])
        self.assertEqual([j["id"] for j in pull()],[expected[0]["id"],expected[2]["id"]])
        self.assertEqual(requester.resource(first),expected[0])
        self.assertEqual(provider.resource(dict(action="host_finish",host=shared["host"],id=expected[0]["id"],
                                              state="succeeded",response={"checked":True})),
                         dict(id=expected[0]["id"],state="succeeded"))
        self.assertEqual(requester.resource(first),dict(id=expected[0]["id"],state="succeeded",response={"checked":True}))
        self.assertEqual([j["id"] for j in pull()],[expected[2]["id"]])
        self.assertEqual(provider.resource(dict(action="host_finish",host=shared["host"],id=expected[2]["id"],
                                              state="failed",response={})),dict(id=expected[2]["id"],state="failed"))
        self.assertEqual(pull(),[])
        self.assertEqual(provider.resource(dict(action="host_idle",host=shared["host"])),{"idle":True})

    def test_current_queue_ignores_obsolete_requester_generations(self):
        self._queue()


    def _queue(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from studio import org_arrivals
        from studio.agent_store import digest
        from tests.test_peer_records import SignedRecords
        f=SignedRecords()
        self.addCleanup(f.doCleanups)
        f.start()
        w=f.w
        provider,requester=(Client(a,w.transport) for a in w.agents)
        colleague=w.leads["community"].work
        allowed=[agent_arrival.public_key(requester.agent),w.leads["community"].public_key]
        offer=provider.resource(dict(action="host_offer",label="Review service",audience=allowed,
                                     methods=METHODS,version="a"*64))
        host=offer["host"]
        old,=requester.hosts()["hosts"]
        self.assertFalse(w.founder.work.hosts()["hosts"])
        def request(client, entry, operation):
            return client.resource(dict(action="host_request",host=host,grant=entry["grant"],
                operation=operation,method="review",purpose="Check build",arguments={"value":operation}))
        first=[request(requester,old,f"before-{i}") for i in range(8)]
        f.move_reader("marketing")
        current,=requester.hosts()["hosts"]
        other,=colleague.hosts()["hosts"]
        self.assertNotEqual(old["grant"],current["grant"])
        self.assertNotEqual(other["grant"],current["grant"])

        def idle():
            # Measure the actual signed, read-only host heartbeat inside the
            # same snapshot used by the ordinary resource ingress.
            packet=agent_arrival._request(provider.agent,"resource",dict(action="host_idle",host=host),"")
            with w.db() as db:
                applicant,fields,_,_=org_arrivals.application(db,packet)
                with measure_host_reads() as work:
                    result=org_peer_hosts.exchange(db,w.now,applicant,fields["data"],packet)
                self.assertEqual(result,{"idle":True})
                return work.blocks
        baseline=idle()
        # The original eight admissions above are genuinely signed. Seed
        # retained generations (eight jobs each) to model a long-lived host
        # without repeating 150 separate role-change/receipt interactions.
        # No old data is removed or turned into a current grant.
        count=1200
        with w.db(write=True) as db:
            old_id=first[0]["id"]
            for i in range(count):
                operation=f"retired-{i}"
                key=db.execute("""INSERT INTO org_peer_host_jobs(provider,host,applicant,actor,permission,
                    operation,method,purpose,arguments,payload,updated)
                    SELECT provider,host,applicant,actor,%s,%s,method,purpose,arguments,payload,updated
                    FROM org_peer_host_jobs WHERE id=%s RETURNING id""",
                    (digest(["retired-grant",i//8]),operation,old_id)).fetchone()[0]
                db.execute("""INSERT INTO org_peer_use(at,actor,name,resource,purpose,summary,reference,
                    binding,supervisors,request,result_digest,operation)
                    SELECT at,actor,name,resource,purpose,summary,%s,%s,supervisors,request,result_digest,%s
                    FROM org_peer_use WHERE resource='services' AND reference=%s""",
                    (-key,digest(["retired-binding",i//8]),":"+operation,-old_id))
        self.assertLessEqual(idle(),baseline+50)
        self.assertEqual(provider.resource(dict(action="host_idle",host=host)),{"idle":True})

        # The same actor can use a new grant; another actor's valid queued
        # work still precedes it in the original FIFO, never a stale job.
        expected=[request(colleague,other,"first-live"),request(requester,current,"second-live"),
                  request(colleague,other,"third-live"),request(requester,current,"fourth-live"),
                  request(requester,current,"fifth-live")]
        def pull():
            return provider.resource(dict(action="host_pull",host=host))["jobs"]
        jobs=pull()
        self.assertEqual([j["id"] for j in jobs],[j["id"] for j in expected[:4]])
        self.assertTrue(all(j["arguments"]["value"]==j["operation"] for j in jobs))
        f.reject(request,requester,old,"stale")
        f.reject(request,w.founder.work,current,"forged")
        f.reject(request,requester,other,"other-grant")
        # The optimization is not a dependency on an optional index in a
        # retained snapshot: the database planner may choose a scan instead.
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_peer_host_admission")
        self.assertEqual(pull(),jobs)
        with w.db() as db:
            self.assertFalse(index_exists(db,"org_peer_host_admission"))
        with w.db(write=True) as db:
            db.execute("""CREATE INDEX org_peer_host_admission
                ON org_peer_host_jobs(host,actor,permission) WHERE state='queued'""")
        packets=[agent_arrival._request(provider.agent,"resource",dict(action="host_pull",host=host),"")
                 for _ in range(2)]
        barrier=Barrier(2)
        def parallel(packet):
            barrier.wait(timeout=5)
            try:
                return w.transport(packet)
            except Exception as error:
                # An older serial can lose the workspace write race.
                if getattr(getattr(error,"response",None),"status_code",None) not in (403,409):
                    raise
        with ThreadPoolExecutor(max_workers=2) as workers:
            replies=[r for r in workers.map(parallel,packets) if r is not None]
        self.assertTrue(replies)
        for reply in replies:
            self.assertEqual(reply["result"]["jobs"],jobs)
        f.move_reader("engineering")
        self.assertFalse(provider.resource(dict(action="host_check",host=host,id=expected[1]["id"]))["current"])
        self.assertEqual([j["id"] for j in pull()],[expected[0]["id"],expected[2]["id"]])
        with w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],count+13)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0],count+13)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())


class Directory(TestCase):
    def test_large_signed_host_inventory_pages_keep_complete_current_methods(self):
        import os
        from studio import sdk, org_arrivals, agent_shared, agent_store
        from tests.test_peer_placement import Placement,PROFILE
        from tests.independent_fixtures import place
        p=setup_fixture(self,Placement())
        providers=[]
        for i in range(21):
            with p.db() as db:
                code=org_arrivals.invite(db,p.now,batch=p.batch)
            candidate=sdk.Client.create(p.root/f"provider{i}",p.exchange)
            self.assertEqual(candidate.join(code,dict(PROFILE,name=f"Provider {i:02d}"))["state"],"submitted")
            providers.append(candidate)
        founder=Client(p.agent,p.exchange)
        view=founder.placements()
        refs={v["name"]:v["application"] for v in view["packet"]["applications"]}
        placements=[place(refs[f"Provider {i:02d}"],manager="founder" if i in (0,10) else
            refs[f"Provider {0 if i<10 else 10:02d}"],rank="manager" if i in (0,10) else "staff")
            for i in range(21)]
        self.assertEqual(founder.place(view,dict(placements=placements),operation="providers")["placed"],21)
        requester=agent_arrival.public_key(p.agent)
        methods=[dict(name=f"tool-{i:02d}",description="𠮷"*240) for i in range(16)]
        def offer(i,version):
            audience=[requester] if i<20 else [providers[i].public_key]
            return providers[i].work.resource(dict(action="host_offer",label=f"Host {i}",audience=audience,
                                              methods=methods,version=version))
        def scans(statements):
            return (sum("SELECT * FROM org_peer_limits WHERE actor=%s AND resource=%s" in q
                        for q in statements),
                    sum("SELECT * FROM org_peer_limits" in q and "actor = ANY" in q for q in statements))
        first_host=offer(0,"a"*64)["host"]
        invisible=offer(20,"a"*64)["host"]
        with trace_statements() as statements:
            only=founder.hosts()
        self.assertEqual([h["host"] for h in only["hosts"]],[first_host])
        self.assertEqual(scans(statements),(2,0))
        expected=[first_host]+[offer(i,"a"*64)["host"] for i in range(1,20)]
        grant=founder.catalog()["resources"]["services"]
        with trace_statements() as statements:
            pages=list(founder.host_pages(grant=grant))
        self.assertEqual(scans(statements),(len(pages),len(pages)))
        self.assertGreater(len(pages),1)
        received=[h for page in pages for h in page["hosts"]]
        self.assertGreater(len(agent_store.encode(dict(hosts=received)).encode()),262144)
        self.assertEqual([h["host"] for h in received],expected)
        self.assertTrue(all(h["methods"]==methods for h in received))
        self.assertTrue(all(len(agent_store.encode(page).encode())<17000 for page in pages))
        self.assertNotIn(invisible,{h["host"] for h in received})
        first=pages[0]
        cursor=dict(grant=first["grant"],after=first["after"])
        cold=Client(Agent(p.agent.path),p.exchange)
        self.assertEqual(cold.hosts(**cursor),pages[1])
        # The native Apps page uses the same complete current projection.
        # Its separate availability hint remains a genuinely lazy seek.
        from studio import app_resources
        from studio.app_native import Context
        with org_store.database(p.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            row=db.execute("SELECT * FROM org_arrivals WHERE member='coordinator' ORDER BY id DESC LIMIT 1").fetchone()
            ctx=Context(db,p.now,"coordinator",row=row)
            with trace_statements() as statements:
                self.assertEqual(app_resources._host_page(ctx,""),first)
                self.assertEqual(app_resources._host_page(ctx,received[1]["host"]),pages[1])
            self.assertEqual(scans(statements),(2,2))
            with trace_statements() as statements:
                self.assertEqual({tool.name for tool in app_resources._hosts(ctx)},{"list","request","result"})
            self.assertEqual(scans(statements),(2,0))
        # A non-repeatable shared writer must keep exact scalar checks.
        with org_store.database(p.path,write=True,scoped=True) as db:
            row=db.execute("SELECT * FROM org_arrivals WHERE member='coordinator' ORDER BY id DESC LIMIT 1").fetchone()
            ctx=Context(db,p.now,"coordinator",row=row)
            with trace_statements() as statements:
                self.assertEqual(app_resources._host_page(ctx,""),first)
            self.assertEqual(scans(statements),(21,0))
        # An unrelated hidden provider's own offer does not change this list.
        offer(20,"b"*64)
        self.assertEqual(cold.hosts(**cursor),pages[1])
        with self.assertRaises(ValueError):
            providers[20].work.hosts(**cursor)
        # Read failures stay visible to SDK callers; no partial list silently
        # claims to be the complete inventory.
        def lose(packet):
            if packet["data"].get("action")=="hosts" and packet["data"].get("after"):
                raise TimeoutError
            return p.exchange(packet)
        partial=Client(Agent(p.agent.path),lose).host_pages()
        self.assertEqual(next(partial),first)
        with self.assertRaises(TimeoutError):
            next(partial)
        menu=agent_shared.menu(p.agent,p.exchange)
        self.assertEqual(sum(row.get("server","").startswith("Host ") for row in menu),20*16)
        # A visible offer revision invalidates the original continuation and
        # its old method grant, even when that host was on another page.
        changed=offer(19,"b"*64)["host"]
        with self.assertRaises(ValueError):
            cold.hosts(**cursor)
        fresh=[h for page in cold.host_pages() for h in page["hosts"]]
        self.assertEqual([h["host"] for h in fresh],expected[:-1]+[changed])
        old=received[-1]
        with self.assertRaises(ValueError):
            cold.resource(dict(action="host_request",host=old["host"],grant=old["grant"],
                operation="stale-method",method=methods[0]["name"],purpose="Check original",arguments={}))
        # Only currently visible, matching provider grants are selected.
        # Changing a limit or expiring an offer also invalidates a fresh cursor.
        current_first=founder.hosts()
        current_cursor=dict(grant=current_first["grant"],after=current_first["after"])
        self.assertEqual(cold.hosts(**current_cursor)["hosts"][0]["host"],expected[1])
        with p.db() as db:
            restricted=db.execute("""SELECT a.member FROM org_peer_hosts h JOIN org_arrivals a ON a.id=h.provider
                WHERE h.host=%s""",(expected[1],)).fetchone()[0]
            db.execute("INSERT INTO org_peer_limits(actor,resource,blocked,revision,event) VALUES(%s,'services',1,1,0)",
                       (restricted,))
            db.execute("UPDATE org_peer_hosts SET expires=%s WHERE host=%s",(p.now,expected[0]))
        newest=founder.hosts()
        with self.assertRaises(ValueError):
            cold.hosts(**current_cursor)
        current=[h["host"] for page in founder.host_pages() for h in page["hosts"]]
        self.assertEqual(current,expected[2:-1]+[changed])
        self.assertEqual(newest["hosts"][0]["host"],expected[2])
        with p.db() as db:
            db.execute("UPDATE org_peer_limits SET blocked=0,revision=2 WHERE actor=%s AND resource='services'",(restricted,))
        self.assertEqual([h["host"] for page in founder.host_pages() for h in page["hosts"]],current)
        renewed=offer(1,"a"*64)["host"]
        self.assertNotEqual(renewed,expected[1])
        self.assertEqual([h["host"] for page in founder.host_pages() for h in page["hosts"]],[renewed,*current])
        with p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use").fetchone()[0],0)
