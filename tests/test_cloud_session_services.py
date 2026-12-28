"""Historical managed-service source authority; no central dispatcher."""
from tests import historical_session_fixture as historical_sessions
from unittest import TestCase
from studio import cloud_session_services as services


class HistoricalSources(TestCase):
    def test_original_used_grant_controls_history_not_new_dispatch(self):
        from studio import cloud_requests, org_sessions, org_store as store
        from tests.test_org_requests import Requests, ACTOR
        f = Requests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.permit(managed=True)
        # Explicit historical assignment offer, selected from its exact
        # current grant. No hosted model context is manufactured.
        from studio import org_grants
        offer=f.inventory()
        with store.database(f.path) as db:
            self.assertIn(f.grant["id"],org_grants.managed(db))
        self.assertEqual(offer["services"][0]["grant_id"],f.grant["id"])
        offer["services"][0]["managed"]=True
        with store.database(f.path,write=True) as db:
            historical_sessions.install(db,include_workflow=False)
            who=store.member(db,ACTOR)
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status)
                VALUES(%s,1,%s,%s,'fixture','completed') RETURNING id""",(ACTOR,f.now,f.now+60)).fetchone()[0]
            event=store.event(db,f.now,ACTOR,"session","Retained fixture")
            job=db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,
                title,kind,brief,helpers,cents,created,updated,state,event_id)
                VALUES(%s,%s,%s,'fixture','past-job',1,1,'Prior task','check','Public evidence',0,10,%s,%s,
                'completed',%s) RETURNING id""",(turn,ACTOR,who["sector"],f.now,f.now,event)).fetchone()[0]
            historical_sessions.pin_service(db,job,who,offer)
            db.execute("INSERT INTO org_session_service_calls VALUES(%s,%s,%s,%s,%s,%s)",(
                job,"prior-call","historical-signature",store.compact([f.grant["id"]]),None,None))
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(job,)).fetchone()
            self.assertTrue(services.current(db,row,f.now))
            self.assertFalse(hasattr(org_sessions,"valid"))
            self.assertFalse(cloud_requests._current(db,f.swarm,{"request":"managed:old"},None,f.now))
            self.assertFalse(db.execute("SELECT 1 FROM org_service_requests LIMIT 1").fetchone())
        f.revoke()
        with store.database(f.path) as db:
            self.assertFalse(services.current(db,row,f.now))
        f.permit(managed=True)
        with store.database(f.path) as db:
            self.assertFalse(services.current(db,row,f.now))
            self.assertEqual(db.execute("SELECT count(*) FROM org_session_service_calls").fetchone()[0],1)
        self.assertEqual(f.calls,0)
