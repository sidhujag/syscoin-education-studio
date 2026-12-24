"""Historical managed-service wire parser is bounded; no central dispatcher."""
from types import SimpleNamespace as NS
from unittest import TestCase
from studio import cloud_session_services as services


class ServiceContract(TestCase):
    def remote(self,helpers=1):
        return NS(id="session_1",agent=NS(id="parent_1",tools=[NS(**services.schema())],
            multi_agent=NS(enabled=bool(helpers),max_concurrent_subagents=helpers)))

    def action(self,**changes):
        return NS(arguments=dict(dict(action="preview",connection="sample",operation="check",arguments='{"id":"public"}'),**changes))

    def test_only_exact_parent_private_signature_is_accepted(self):
        remote=self.remote()
        result=services.arguments(remote,1,self.action())
        self.assertEqual((result.session,result.parent,result.connection,result.operation),
                         ("session_1","parent_1","sample","check"))
        for attr in ("subagent_id","caller"):
            action=self.action()
            setattr(action,attr,"child")
            with self.assertRaises(ValueError):
                services.arguments(remote,1,action)
        for helpers in (0,2):
            with self.assertRaises(ValueError):
                services.arguments(remote,helpers,self.action())
        remote.agent.tools=[]
        with self.assertRaises(ValueError):
            services.arguments(remote,1,self.action())

    def test_reject_raw_http_extra_fields_and_overlength(self):
        for fields in (dict(action="post"),dict(url="https://example.invalid"),dict(key="secret"),
                       dict(connection="x"*33),dict(operation="x"*241),dict(arguments="x"*4097)):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                services.arguments(self.remote(),1,self.action(**fields))


class HistoricalSources(TestCase):
    def test_original_used_grant_controls_history_not_new_dispatch(self):
        from studio import cloud_requests, org_sessions, org_store as store
        from tests.test_org_requests import Requests, ACTOR
        f = Requests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.permit(managed=True)
        offer = f.offer(session_offer={"historical":True})
        self.assertTrue(offer["services"][0]["managed"])
        with store.database(f.path,write=True) as db:
            org_sessions.install(db)
            who=store.member(db,ACTOR)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(?,1,?,?,'fixture','completed')""",(ACTOR,f.now,f.now+60)).lastrowid
            event=store.event(db,f.now,ACTOR,"session","Retained fixture")
            job=db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,
                title,kind,brief,helpers,cents,created,updated,state,event_id)
                VALUES(?,?,?,'fixture','past-job',1,1,'Prior task','check','Public evidence',0,10,?,?,
                'completed',?)""",(turn,ACTOR,who["sector"],f.now,f.now,event)).lastrowid
            services.pin(db,job,who,offer)
            db.execute("INSERT INTO org_session_service_calls VALUES(?,?,?,?,?,?)",(
                job,"prior-call","historical-signature",store.compact([f.grant["id"]]),None,None))
            row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
            self.assertTrue(services.current(db,row,f.now))
            self.assertFalse(org_sessions.valid(db,row,f.now,f.swarm))
            self.assertFalse(cloud_requests._current(db,f.swarm,{"request":"managed:old"},None,f.now))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_service_requests'").fetchone())
        f.revoke()
        with store.database(f.path) as db:
            self.assertFalse(services.current(db,row,f.now))
        f.permit(managed=True)
        with store.database(f.path) as db:
            self.assertFalse(services.current(db,row,f.now))
            self.assertEqual(db.execute("SELECT count(*) FROM org_session_service_calls").fetchone()[0],1)
        self.assertEqual(f.calls,0)
