"""In-process HTTP, a disposable PostgreSQL schema and synthetic model responses."""
from base64 import urlsafe_b64encode
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from studio import (agent_arrival, agent_arrival_mail, cloud, cloud_assembly as assembly, cloud_direct,
                    cloud_arrival_host, cloud_personal_slots,
                    cloud_identity, cloud_provider, cloud_sponsor, cloud_voice, org_arrival_mail,
                    org_runtime, org_store, organization)
from studio.agent import Agent
from tests.pg_fixture import pg_pool
from tests.test_agent_arrival import PROFILE
from tests.test_cloud_identity import CLIENT, OWNER, VIEWER, CREDENTIAL, claims
from tests.test_cloud_provider import response, reply


class Team(TestCase):
    origin="https://workspace.example.invalid"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"))
        self.pool=self.enterContext(pg_pool())
        self.model="gpt-6.2-astra"
        self.cfg=cloud.Config(self.origin,CLIENT,OWNER,(VIEWER,),urlsafe_b64encode(os.urandom(32)).decode(),
                              self.model,deployment="disposable-team")
        self.service=cloud.Service(self.cfg,self.pool)
        self.portal=self.client()
        self.login()
        self.worker=self.client()
        self.workspace=self.service.swarm.db_path
        self.service.vault.write("fixture-only",0)
        self.provider=self.enterContext(patch.object(cloud_provider,"HTTPSConnection")).return_value
        self.provider.getresponse.side_effect=self.answer
        self.packets=[]
        with self.workspace.org_database(write=True) as db:
            db.execute("UPDATE org_control SET budget=5000,staffing=1,goal='Grow the developer community'")
            org_store.event(db,int(time.time()),"owner","message","Old demo","Earlier private conversation",
                            peer="coordinator",notify=True)

    def client(self):
        return self.enterContext(TestClient(cloud.routes(self.service),base_url=self.origin))

    def login(self,*,viewer=False,age=0):
        nonce=self.service.identity.nonce()
        extra=dict(email=VIEWER,hd="example.org",sub="second") if viewer else {}
        verified=claims(int(time.time())-age,nonce,**extra)
        with patch.object(cloud_identity,"_verify",return_value=verified):
            token,_=self.service.identity.login(CREDENTIAL,nonce)
        self.portal.cookies.set(cloud.SESSION,token)

    def api(self,body=None,status=200):
        path="/api/studio?op=assembly"
        headers={"X-Studio-Request":"1","Origin":self.origin}
        response=(self.portal.get(path,headers=headers) if body is None
                  else self.portal.post(path,headers=headers,json=body))
        self.assertEqual(response.status_code,status,response.text[:160] if status!=response.status_code else "")
        return response.json()

    def send(self,message):
        op=self.worker.post("/api/studio?op=arrival",json=message)
        self.assertEqual(op.status_code,200)
        return op.json()

    def answer(self):
        payload=json.loads(self.provider.request.call_args.kwargs["body"])
        packet=json.loads(payload["input"])
        self.packets.append(packet)
        placements=[]
        # Exercise the offered refs including nested managers and later direct placement.
        for i,p in enumerate(packet["applications"]):
            if packet["reorganize"]:
                choice=p.get("assignment",dict(rank="staff",sector="studio",manager="founder"))
            elif i<4:
                choice=dict(rank="manager",sector="studio",manager="founder")
            else:
                choice=dict(rank="staff",sector="studio",manager=placements[i%4]["application"])
            placements.append(dict(application=p["application"],role=p["role"],**choice))
        return reply(response(dict(placements=placements)))

    def form(self):
        initial=self.api()
        self.assertEqual((initial["state"],initial["hosted"],initial["cap"]),("new",42,3))
        self.assertTrue(initial["preview"],initial)
        self.assertEqual(initial["goal"],"Grow the developer community")
        approval=dict(action="form",preview=initial["preview"])
        self.assertEqual(self.api(approval)["state"],"enrolling")
        self.api(approval,status=409)
        for stage in ("review","active","active"):
            assembly.tick(cloud.Service(self.cfg,self.pool))
            snapshot=self.api()
            self.assertEqual(snapshot["state"],stage,snapshot)
        self.assertEqual((snapshot["hosted"],snapshot["placed"],snapshot["pending"]),(42,42,0))
        self.assertEqual(self.provider.request.call_count,1)
        self.assertEqual(len(self.packets),1)
        text=json.dumps(self.packets)
        for old in ("fixture-only","Earlier private conversation","parent_id","public_key","agent_key"):
            self.assertNotIn(old,text)
        self.assertEqual(self.packets[0]["objective"],"Grow the developer community")
        self.assertEqual(len(self.packets[0]["applications"]),41)
        with self.workspace.org_database() as db:
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertEqual(assembly.current(db)["synced"],1)
            self.assertFalse(assembly.due(db,self.service,int(time.time())+900))
            self.assertEqual(org_runtime.allowance(db,int(time.time()))["calls"],1)
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Earlier private conversation'").fetchone())
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchone())
            self.assertIn("meet",self.service.setup_status(db,int(time.time())))
        return snapshot

    def test_new_worker_signed_arrival_and_later_review(self):
        snapshot=self.form()
        invitation=self.api(dict(action="invite",batch=snapshot["batch"]))["invitation"]
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"outside","Tala")
        registration=agent_arrival.join(agent,invitation,PROFILE,self.send)
        self.assertEqual(registration["state"],"submitted")
        self.assertEqual(self.api()["pending"],1)
        self.assertNotIn(invitation,json.dumps(self.api()))
        self.assertFalse(org_runtime.process_one(self.service.swarm))
        self.assertEqual(self.provider.request.call_count,1)
        with self.workspace.org_database() as db:
            version=org_store.settings(db)["version"]
        organization.act(self.service.swarm,dict(action="start",version=version,budget=5000,
                                                 request_id="authorized-test-start"))
        with self.workspace.org_database(write=True) as db:
            # Aster has already handled the start notice. Give the applicant first priority.
            db.execute("UPDATE org_events SET unread=0")
        self.assertTrue(org_runtime.process_one(self.service.swarm))
        decision=agent_arrival.call(agent,"status",{},self.send)
        self.assertEqual(decision["state"],"placed")
        self.assertTrue(self.packets[1]["reorganize"])
        self.assertEqual(self.provider.request.call_count,2)
        self.assertEqual(self.api()["hosted"],42)
        self.assertEqual(self.api()["placed"],43)
        actor=decision["member"]
        headers={"X-Studio-Request":"1","Origin":self.origin}
        state=self.portal.get("/api/studio?op=snapshot",headers=headers).json()
        self.assertEqual([p["id"] for p in state["members"] if p.get("independent")],[actor])
        dm=dict(member_id=actor,version=state["version"],request_id="outside-worker",
                body="Which build failed?\nBuild 1 passed. Build 2 failed.")
        active=self.portal.post("/api/studio?op=message",headers=headers,json=dm)
        self.assertEqual(active.status_code,200,active.text)
        agent_arrival_mail.run_one(agent,self.send)
        messages=self.portal.get("/api/studio?op=messages&member="+actor,headers=headers).json()
        self.assertNotIn("preferences",messages)
        self.assertEqual(messages["items"][-1]["body"],"Build 2 failed.")
        self.assertEqual(messages["items"][-1]["answers"],[active.json()["event_id"]])
        self.assertFalse(agent_arrival_mail.poll(agent,self.send)["result"]["messages"])
        with self.workspace.org_database(write=True) as db:
            self.assertEqual(org_arrival_mail.external(db),{actor})
            self.assertIsNone(cloud_direct.latest(db,actor,int(time.time())))
            self.assertEqual(org_runtime.allowance(db,int(time.time()))["calls"],2)
            key,_,_=org_runtime._reserve(db,org_store.settings(db),actor,int(time.time()),model=self.model)
            with self.assertRaisesRegex(ValueError,"independent worker"):
                cloud_sponsor.turn(db,key,actor,"studio",self.model)
            org_runtime._receipt(db,key,int(time.time()),None,"interrupted",unspent=True)
        with self.assertRaisesRegex(ValueError,"independent worker"):
            cloud_voice.reserve(self.service,actor,"x"*32)
        self.assertEqual(agent_arrival.call(agent,"leave",{},self.send)["state"],"left")
        self.assertEqual(self.api()["placed"],42)
        self.assertEqual(self.provider.request.call_count,2)

    def private_call(self,*,work=False):
        actor="engineering"
        ticket="private_"+uuid4().hex
        cloud_voice.reserve(self.service,actor,ticket)
        cloud_voice.mark_live(self.service,ticket,"synthetic-call")
        if work:
            payload=dict(tools=[dict(name="studio_work",call_id="work_call_1",
                arguments=json.dumps({"request":"Compare the latest SDK builds."}))])
        else:
            payload=dict(lines=[dict(id="input_1",role="user",text="Keep my new feedback.",
                                     **{"from":0,"to":100})])
        receipt=cloud_voice.process(self.service,ticket,payload)
        cloud_voice.end(self.service,ticket)
        if work:
            self.assertTrue(json.loads(receipt["events"][0]["item"]["output"])["saved"])
        else:
            self.assertEqual(receipt["saved"],1)

    def test_new_transcript_expires_preview(self):
        preview=self.api()["preview"]
        self.private_call()
        self.api(dict(action="form",preview=preview),status=409)
        self.assertEqual(self.api()["state"],"new")
        self.assertEqual(self.provider.request.call_count,0)

    def test_new_voice_work_without_transcript_blocks_swap_until_new_consent(self):
        from studio import org_spoken
        self.api(dict(action="form",preview=self.api()["preview"]))
        assembly.tick(self.service)
        self.assertEqual(self.api()["state"],"review")
        self.private_call(work=True)
        assembly.tick(cloud.Service(self.cfg,self.pool))
        after=self.api()
        self.assertEqual(after["state"],"held")
        self.assertTrue(after["publish_only"])
        self.assertEqual(after["cap"],0)
        with self.workspace.org_database() as db:
            work=org_spoken.work_status(db,org_store.member(db,"engineering"),int(time.time()))
            self.assertEqual([w["request"] for w in work],["Compare the latest SDK builds."])
        self.api(dict(action="form",preview=after["preview"]))
        assembly.tick(cloud.Service(self.cfg,self.pool))
        self.assertEqual(self.api()["state"],"active")
        self.assertEqual(self.provider.request.call_count,1)

    def test_prepared_operator_activates_same_identities(self):
        status=cloud_personal_slots.status(self.service)
        cloud_personal_slots.change(self.service,dict(preview=status["preview"]),authorize=lambda:True)
        with self.workspace.org_database() as db:
            people=assembly._people(db)
        original={p["member"]:Agent(cloud_personal_slots.slot(self.service,p["member"])).identity for p in people}
        self.assertEqual(len(set(original.values())),42)
        batch=self.form()["batch"]
        reopened=cloud.Service(self.cfg,self.pool)
        for actor,identity in original.items():
            current=cloud_arrival_host.agent(reopened,batch,actor)
            self.assertEqual((current.identity,current.actor),(identity,actor))
            self.assertEqual(agent_arrival.receipt(current)["member"],actor)
            self.assertTrue(current.inspect()["person"]["paused"])
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0],42)

    def test_single_daemon_assembles_while_ordinary_work_stays_off(self):
        from studio import cloud_daemon, cloud_servers, cloud_rental, cloud_mail
        for monitor in (cloud_servers,cloud_rental,cloud_mail):
            self.enterContext(patch.object(monitor,"tick"))
        self.enterContext(patch.object(cloud_daemon.cloud_source,"configure",return_value=True))
        routine=self.enterContext(patch.object(org_runtime,"process_one"))
        service=cloud.Service(self.cfg,self.pool)
        self.api(dict(action="form",preview=self.api()["preview"]))
        sync=cloud_arrival_host.sync
        def finish(*args,**kwargs):
            counts=sync(*args,**kwargs)
            if not counts["missing"]:
                service.swarm.org_shutdown.set()
            return counts
        timer=Timer(30,service.swarm.org_shutdown.set)
        timer.start()
        try:
            with patch.object(cloud_arrival_host,"sync",side_effect=finish):
                cloud_daemon._schedule(service,0.15,30)
        finally:
            timer.cancel()
        status=self.api()
        self.assertEqual((status["state"],status["hosted"]),("active",42),status)
        self.assertEqual(self.provider.request.call_count,1)
        routine.assert_not_called()
        with service.swarm.db_path.org_database() as db:
            self.assertTrue(assembly.current(db)["synced"])
            self.assertFalse(org_store.settings(db)["enabled"])

    def test_owner_identity_and_stale_preview(self):
        preview=self.api()["preview"]
        with self.workspace.org_database(write=True) as db:
            org_store.event(db,int(time.time()),"owner","message","New question","Keep this",peer="coordinator",notify=True)
        self.api(dict(action="form",preview=preview),status=409)
        self.assertNotEqual(self.api()["preview"],preview)
        self.portal.cookies.clear()
        self.login(viewer=True)
        self.api(status=403)
        self.api(dict(action="form",preview=preview),status=403)
        self.assertFalse(self.provider.request.called)

    def test_bound_attachments_expire_atomically(self):
        bound,draft=uuid4(),uuid4()
        with self.pool.connection() as pg:
            for key,event in ((bound,1),(draft,None)):
                pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                    VALUES(%s,'image/png',4,%s,%s,0)""",(key,b"test",event))
                pg.execute("INSERT INTO studio_media_chunk VALUES(%s,0,%s)",(key,b"demo"))
        preview=cloud_personal_slots.status(self.service)["preview"]
        self.form()
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT size,preview FROM studio_media WHERE id=%s",(bound,)).fetchone(),
                             (0,b""))
            self.assertEqual(pg.execute("SELECT id,data FROM studio_media_chunk").fetchall(),[(draft,b"demo")])
        self.assertTrue(cloud_personal_slots.status(self.service)["managed"])
        with self.assertRaises(org_store.Conflict):
            cloud_personal_slots.change(self.service,dict(preview=preview),authorize=lambda:True)
