"""No actor-owned prompt or credential leaves on a retired pre-POST reservation."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cloud, agent_inference as ai, agent_models, client_provider
from tests.peer_workspace import peer_workspace
from tests.test_agent_model_pool import LIMITS


class PostBoundary(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            a=w.reopen(0)
            for route,transport,provider in (
                ("openai:test-chat",client_provider,"openai"),
                ("anthropic:claude-sonnet-5-5",agent_models,"anthropic"),
                ("llama:fixture",agent_models,None),
            ):
                label="original"
                if provider:
                    agent_cloud.grant_model(a,label,route,value="synthetic-actor-local-credential",
                                            private=True,**LIMITS)
                else:
                    with a.store(write=True) as db:
                        ai.grant(db,a.actor,route=route,private=True,calls=8)
                def revoked():
                    if provider:
                        self.assertTrue(agent_cloud.forget_secret(w.reopen(0),label,provider))
                    else:
                        with w.reopen(0).store(write=True) as db:
                            ai.revoke(db,a.actor,route)
                adapter="HTTPSConnection" if provider else "HTTPConnection"
                def infer(agent):
                    return ai.infer(agent.path,agent.actor,"Private synthetic source.",objective="build",
                                    route=route,context="private",request_id="retired-"+route,now=w.now)
                with patch.object(transport,adapter) as connector:
                    connection=connector.return_value
                    connection.connect.side_effect=revoked
                    result=infer(a)
                    self.assertEqual((result["state"],result["cost_micros"],result["text"]),("failed",0,""))
                    self.assertEqual(result["reason"],"Authorization changed before dispatch.")
                    connection.request.assert_not_called()
                    connection.getresponse.assert_not_called()
                    self.assertEqual(infer(w.reopen(0)),result)
                    connection.connect.assert_called_once()

    def test_native(self): self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
    def test_postgres(self): self.exercise(True)

    def local_source(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            a=w.reopen(0)
            route="openai:test-chat"
            agent_cloud.grant_model(a,"original",route,value="synthetic-actor-local-credential",
                                    private=True,**LIMITS)
            root=a.remember("Private synthetic source.")
            def current(db):
                return bool(db.execute("SELECT 1 FROM memories WHERE id=?",(root,)).fetchone())
            def withdrawn():
                with w.reopen(0).store(write=True) as db:
                    db.execute("DELETE FROM memories WHERE id=?",(root,))
            with patch.object(client_provider,"HTTPSConnection") as connector:
                connector.return_value.connect.side_effect=withdrawn
                result=ai.infer(a.path,a.actor,"Private synthetic source.",objective="build",
                    route=route,context="private",request_id="source",now=w.now,before_send=current)
                self.assertEqual((result["state"],result["cost_micros"]),("failed",0))
                connector.return_value.request.assert_not_called()
            with a.store() as db:
                self.assertTrue(any(r["route"]==route and r["available"] for r in ai.discover(db,a.actor)))
            self.assertEqual(result["reason"],"Authorization changed before dispatch.")

    def test_current_source_native(self): self.local_source(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
    def test_current_source_postgres(self): self.local_source(True)


    def test_original_receipt_settled_during_connect_is_not_redispatched(self):
        with peer_workspace(postgres=False) as w:
            a=w.reopen(0)
            route="openai:test-chat"
            agent_cloud.grant_model(a,"original",route,value="synthetic-actor-local-credential",
                                    private=True,**LIMITS)
            confirmed=[]
            def settle():
                with w.reopen(0).store(write=True) as db:
                    confirmed.append(ai.reconcile(db,a.actor,"settled",now=w.now,
                        evidence="synthetic-receipt",spent_micros=0))
            with patch.object(client_provider,"HTTPSConnection") as connector:
                connector.return_value.connect.side_effect=settle
                result=ai.infer(a.path,a.actor,"Private synthetic source.",objective="build",
                    route=route,context="private",request_id="settled",now=w.now)
                self.assertEqual([result],confirmed)
                connector.return_value.request.assert_not_called()

    def uncertain(self, postgres):
        with peer_workspace(postgres=postgres) as w:
            a=w.reopen(0)
            route="openai:test-chat"
            agent_cloud.grant_model(a,"original",route,value="synthetic-actor-local-credential",
                                    private=True,**LIMITS)
            def infer(agent,request):
                return ai.infer(agent.path,agent.actor,"Private synthetic source.",objective="build",
                                route=route,context="private",request_id=request,now=w.now)
            def unknown(*args,**kwargs):
                # Request bytes have already been handed to the transport.
                # Neither the revoke nor the timeout proves no provider send.
                self.assertTrue(agent_cloud.forget_secret(w.reopen(0),"original","openai"))
                raise TimeoutError()
            with patch.object(client_provider,"HTTPSConnection") as connector:
                connection=connector.return_value
                connection.request.side_effect=unknown
                result=infer(a,"original")
                self.assertEqual((result["state"],result["cost_micros"],result["text"]),("unknown",None,""))
                agent_cloud.grant_model(w.reopen(0),"original",route,value="synthetic-new-credential",
                                        private=True,**LIMITS)
                self.assertEqual(infer(w.reopen(0),"original"),result)
                self.assertEqual(infer(w.reopen(0),"new")["state"],"held")
                connection.request.assert_called_once()
                connection.connect.assert_called_once()

    def test_unknown_after_attempted_post_native(self): self.uncertain(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
    def test_unknown_after_attempted_post_postgres(self): self.uncertain(True)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL")
    def test_alternate_revocation_postgres(self):
        from studio import agent_model_pool as pools
        from tests.test_agent_model_pool import LABEL
        from tests.test_agent_operator_accounts import NAMES,KEYS,config,BUSY,success
        from tests.provider_fixtures import reply
        with peer_workspace(postgres=True) as w, patch.dict(os.environ,
                dict(zip(NAMES,KEYS)),AGENT_MODEL_POOLS=config(accounts=NAMES)):
            a=w.reopen(0)
            route="openai:test-chat"
            agent_cloud.grant_pool(a,LABEL,route,private=True,**LIMITS)
            with patch.object(client_provider,"HTTPSConnection") as connector, \
                    patch.object(pools.secrets,"choice",side_effect=lambda items:items[0]):
                connection=connector.return_value
                def connected():
                    if connection.connect.call_count==2:
                        with w.reopen(0).store(write=True) as db:
                            ai.revoke(db,a.actor,route)
                connection.connect.side_effect=connected
                connection.getresponse.side_effect=[reply(BUSY,503),success()]
                def infer():
                    return ai.infer(a.path,a.actor,"Private synthetic source.",objective="build",
                                    route=route,context="private",request_id="alternate",now=w.now)
                result=infer()
                self.assertEqual((result["state"],result["cost_micros"],result["dispatches"]),("failed",0,2))
                self.assertEqual(infer(),result)
                self.assertEqual(connection.connect.call_count,2)
                connection.request.assert_called_once()
                connection.getresponse.assert_called_once()
