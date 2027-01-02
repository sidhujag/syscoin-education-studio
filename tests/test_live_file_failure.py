"""Admitted Live file failures retain only their private outcome."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_arrival as wire, agent_context, agent_files, agent_inference as ai, agent_recall
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_live import Live

class LiveFileFailure(TestCase):
    def probe(self,channel):
        f=setup_fixture(self,Live())
        a=f.agent
        route="llama:local-reminder"
        with a.store(write=True) as db:
            ai.grant(db,a.actor,route=route,private=True,payer="own",calls=12)
        a.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        a.memory(enabled=True)
        old=a.file("create",name="synthetic.txt",text="Fictional old file")
        current=a.file("append",id=old["id"],sha256=old["sha256"],offset=old["bytes"],text=" updated")
        call=f.open(channel)
        f.outside(call.ticket,state="live",seconds=0,channel=channel)
        source="meet" if channel=="Meet" else "private_call"
        def read(meta,offset=0):
            return json.dumps(dict(action="read",id=meta["id"],sha256=meta["sha256"],offset=offset,name="",text=""))
        with patch.object(wire,"https",return_value=f.f.send):
            self.assertTrue(call.current())
            self.assertTrue(call.observer_current())
            self.assertIn(agent_files.NAME,{t["name"] for t in call.file_tools()})
            with a.store() as db:
                request,=db.execute("SELECT request FROM agent_live_calls WHERE ticket=?",(call.ticket,)).fetchone()
            cold=Agent(a.path)
            def observations():
                with cold.store() as db:
                    raw=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0] or "{}")
                    effects=raw.get("own_effects",[])
                    ids=[f"effect:{request}:{i}" for i in range(len(effects)+1)]
                    page=agent_recall.model_page(db,cold,dict(query="",cursor="",open=ids))["items"]
                    return effects,[(r["id"],r["tool"],r["source_context"],r["ok"],r["audience"]) for r in page]
            # The exact signed observer is still current; only the old local
            # file revision is invalid, with an honest semantic error.
            error={"result":{"error":"Choose a current actor-local file action."}}
            for _ in range(2):
                self.assertEqual(call.local_file("stale-file",read(old)),error)
            self.assertTrue(call.current())
            self.assertTrue(call.observer_current())
            self.assertEqual(cold.file("read",id=current["id"],sha256=current["sha256"])["text"],"Fictional old file updated")
            failed,failed_page=observations()
            failure,=failed
            self.assertEqual(failure["result"],dict(ok=False))
            self.assertEqual(failed_page,[(f"effect:{request}:0",agent_files.NAME,source,False,"agent_private")])
            self.assertNotIn(old["sha256"],json.dumps(failed))
            keys=call.private_keys()
            key=next(k for k in keys if isinstance(k,str) and k)
            # A configured credential in the argument or returned bytes must
            # not become a retained admitted failure.
            self.assertEqual(call.local_file("protected-args",json.dumps(dict(action="create",id="",sha256="",offset=0,name="protected.txt",text=key))),error)
            secret=a.file("create",name="private-credential.txt",text=key)
            self.assertEqual(call.local_file("protected-result",read(secret)),error)
            self.assertEqual(observations(),(failed,failed_page))
            result=call.local_file("current-file",read(current))
            self.assertEqual(result["result"]["text"],"Fictional old file updated")
            self.assertEqual(call.local_file("current-file",read(current)),result)
            controls,page=observations()
            self.assertEqual(len(controls),2)
            self.assertEqual(page,[(f"effect:{request}:0",agent_files.NAME,source,False,"agent_private"),
                                  (f"effect:{request}:1",agent_files.NAME,source,True,"agent_private")])
            self.assertEqual(controls[1]["result"]["sha256"],current["sha256"])
            self.assertNotIn(key,json.dumps(controls))
            # Old digest and failed attempt did not leak into the current
            # success, and the signed server row never authorizes later calls.
            self.assertNotIn(old["sha256"],json.dumps(controls))
            with f.f.db() as db:
                db.execute("UPDATE org_calls SET status='ended' WHERE ticket=%s",(call.ticket,))
            self.assertFalse(call.observer_current())
            self.assertIsNone(call.local_file("denied-file",read(current)))
            self.assertEqual(observations(),(controls,page))
            print("LIVE_FILE_FAILURE",source,"admitted",len(failed),"positive",len(controls),"denied",len(observations()[0]),flush=True)

    def test_private_call_stale_file(self): self.probe("Studio call")
    def test_meet_stale_file(self): self.probe("Meet")
