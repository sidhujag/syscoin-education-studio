"""Signed host polling reads only the next visible FIFO batch and closes its cursor."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
from studio import agent_arrival, org_peer_hosts
from studio.agent_resources import Client
from studio.agent_store import encode
from studio.pg_org import Database
from tests.borrowed_fixture import setup_fixture
from tests.independent_fixtures import place
from tests.native_pg_metrics import plan_blocks
from tests import test_peer_placement as fixture


class HostPollBuffer(TestCase):
    def test_signed_host_idle_and_pull_over_current_audience(self):
        p=setup_fixture(self,fixture.Placement())
        people=[p.submit(f"Requester {i}") for i in range(8)]
        def chart(packet):
            refs={r["name"]:r["application"] for r in packet["applications"]}
            lead=refs["Requester 0"]
            return dict(placements=[place(lead,sector="engineering",rank="manager",role="Service lead")]
                        +[place(refs[f"Requester {i}"],lead,"engineering",role="Researcher")
                          for i in range(1,len(people))])
        self.assertEqual(p.call(p.decision(policy=chart))["placed"],len(people))
        provider=Client(p.agent,p.exchange)
        clients=[Client(agent,p.exchange) for agent in people]
        offer=provider.resource(dict(action="host_offer",label="Synthetic service",
            audience=[agent_arrival.public_key(agent) for agent in people],
            methods=[dict(name="review",description="Read a synthetic summary")],version="a"*64))
        hosts=[]
        for client in clients:
            host,=client.hosts()["hosts"]
            self.assertEqual(host["host"],offer["host"])
            hosts.append(host)
        jobs=[]
        expected=[]
        bodies=[]
        members=[agent_arrival.call(agent,"status",{},p.exchange)["member"] for agent in people]
        # All 64 admitted jobs are genuine signed requests from the current
        # audience, not old generations or jobs without matching use receipts.
        for step in range(org_peer_hosts._PENDING_PER_REQUESTER):
            for i,(client,host) in enumerate(zip(clients,hosts)):
                args={"body":"x"*20000,"step":step,"actor":i}
                operation=f"live-{i}-{step}"
                receipt=client.resource(dict(action="host_request",host=host["host"],grant=host["grant"],
                    operation=operation,method="review",purpose="Check build",arguments=args))
                self.assertEqual(receipt["state"],"queued")
                jobs.append(receipt["id"])
                bodies.append(len(encode(args).encode()))
                expected.append(dict(id=receipt["id"],actor=members[i],public_key=agent_arrival.public_key(people[i]),
                    method="review",arguments=args,operation=operation,purpose="Check build"))

        def incoming(query):
            return (isinstance(query,str) and "FROM unnest(%s::text[],%s::text[]) p(actor,permission)" in query
                    and "org_peer_host_jobs" in query and "ORDER BY j.id" in query)

        def read(action):
            execute,stream=Database.execute,Database.stream
            samples=[]
            def ordinary(db,query,params=None):
                self.assertFalse(incoming(query),"Host polling materialized the entire queue.")
                return execute(db,query,params)
            @contextmanager
            def observe(db,query,params=None):
                if not incoming(query):
                    with stream(db,query,params) as cursor:
                        yield cursor
                    return
                report=execute(db,"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+query,params).fetchone()[0]
                sample=dict(rows=0,bytes=0,batches=[],closed=False,blocks=plan_blocks(report[0]["Plan"]))
                samples.append(sample)
                try:
                    with stream(db,query,params) as cursor:
                        class Batches:
                            def fetchmany(_,size):
                                self.assertEqual(size,org_peer_hosts._PULL)
                                rows=cursor.fetchmany(size)
                                sample["rows"]+=len(rows)
                                sample["bytes"]+=sum(len(row["arguments"].encode()) for row in rows)
                                sample["batches"].append(len(rows))
                                return rows
                        yield Batches()
                finally:
                    sample["closed"]=True
            with patch.object(Database,"execute",ordinary),patch.object(Database,"stream",observe):
                result=provider.resource(dict(action=action,host=offer["host"]))
            self.assertEqual(len(samples),1,(action,samples))
            return result,samples[0]

        def compare(label,eligible,rows_expected):
            for action in ("host_idle","host_pull"):
                result,streamed=read(action)
                if action=="host_idle":
                    self.assertEqual(result,{"idle":not bool(eligible)})
                else:
                    self.assertEqual(result,{"jobs":eligible[:org_peer_hosts._PULL]})
                count=rows_expected[action]
                self.assertEqual(streamed["rows"],count)
                self.assertEqual(streamed["bytes"],sum(bodies[:count]))
                self.assertTrue(streamed["closed"])
                print("HOST_QUEUE_TRANSFER",label,action,streamed,flush=True)

        compare("all_current",expected,{"host_idle":4,"host_pull":4})
        # The exact receipt eligibility check still advances through a
        # rejected prefix until the original visible page has been filled.
        with p.db() as db:
            db.executemany("DELETE FROM org_peer_use WHERE resource='services' AND reference=%s",
                           ((-ident,) for ident in jobs[:5]))
        compare("rejected_prefix",expected[5:],{"host_idle":8,"host_pull":12})
        # No eligible result anywhere: scan every candidate and close, not a
        # new cap or synthetic end of queue.
        with p.db() as db:
            db.executemany("DELETE FROM org_peer_use WHERE resource='services' AND reference=%s",
                           ((-ident,) for ident in jobs[5:]))
        compare("none_current",[],{"host_idle":len(jobs),"host_pull":len(jobs)})
