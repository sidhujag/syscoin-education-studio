"""Public account permissions and receipt boundaries. No provider or model network access."""
import json
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

from scripts import media_pilot as pilot
from studio import (cloud_learning, organization, org_distribution as distribution, org_grants,
                    org_public, org_social, org_store as store, org_storyboard, project_channels as drivers)
from tests.test_org_social import Reply, TOKEN


GUIDE="Check the chain ID before building the sample."
# Only a byte-binding fixture. scripts/media_pilot.py encodes and decodes an actual movie.
VIDEO=b"\x1aE\xdf\xa3mockdata"
ACCOUNT=dict(id="42",username="SyscoinGuide",bot=True)
QUESTION=dict(id="701",account=dict(id="87",bot=False),visibility="public",
              content="<p><a>@SyscoinGuide</a> Which network should I select for zkSYS Genesis?</p>",
              mentions=[dict(id="42")])

connected=unittest.skipUnless(find_spec("studio.agent_connector"),"Requires the personal Studio connector.")


class ChannelChecks(unittest.TestCase):
    def setUp(self):
        # Refuse real sockets, including DNS, even if the adapter changes.
        for name in ("socket.getaddrinfo","socket.socket.connect"):
            guard=patch(name,side_effect=AssertionError("No network in these checks."))
            guard.start()
            self.addCleanup(guard.stop)
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.swarm=pilot.workspace(self.root/"workspace.db")
        self.clock=pilot.NOW+10

    def db(self,write=False):
        return store.database(self.swarm.db_path,write=write)

    def state(self,op):
        with self.db() as db:
            version=store.settings(db)["version"]
        organization.act(self.swarm,dict(action=op,version=version,request_id=f"{op}{self.clock}",
                         **(dict(budget=24) if op=="start" else {})),now=self.clock)
        self.clock+=1

    def reopen(self):
        self.channel=distribution.Channel(self.swarm,self.driver,clock=lambda:self.clock)

    def approval(self,mode="text",copy=GUIDE,**kwargs):
        key=self.channel.draft("community" if mode=="reply" else "marketing",mode,copy,**kwargs)
        packet=self.channel.proposal(key,"coordinator")
        self.channel.review(key,"coordinator",packet["digest"],approved=True)
        return key

    def permission(self,mode):
        with self.db() as db:
            return db.execute("SELECT * FROM org_grants WHERE target LIKE ?",("%:"+mode,)).fetchone()

    def revoke(self,mode):
        grant=self.permission(mode)
        with self.db(True) as db:
            org_grants.manage(db,self.clock,dict(action="revoke",id=grant["id"],revision=grant["revision"]),[])

    def selection(self,key,*,body=GUIDE,objective=pilot.OBJECTIVE,video=None):
        from studio.agent import Agent
        from studio.agent_connector import Studio
        agent=Agent.create(self.root/"author.db","Desk",actor="marketing")
        transport=distribution.Publication(self.channel,key,video=video)
        service=Studio(self.swarm.db_path,"marketing",transport=transport,clock=lambda:self.clock)
        service.authorize(agent,kinds=["publication"],expires=self.clock+1000)
        agent.connect(service)
        agent.disconnect()
        goal=agent.goal(objective,text=body)
        result=agent.run(goal=goal,route="local:extractive")
        self.assertEqual(result["text"],body)
        agent.share("publication",goal)
        return agent,service


class LocalFeed(ChannelChecks):
    def setUp(self):
        super().setUp()
        self.feed=self.root/"feed"
        self.feed.mkdir()
        self.driver=drivers.Folder(self.feed,"42","SyscoinGuide")
        self.reopen()

    def enable(self):
        pilot._allow(self.channel,self.clock)
        self.assertEqual(self.channel.provision(),"ready")

    def test_no_creation_without_both_checks(self):
        self.assertRaises(distribution.Handoff,self.channel.provision)
        self.channel.request("marketing")
        self.assertRaises(distribution.Handoff,self.channel.approve_account,custodian="Desk",
                          policy_confirmed=False,modes=["text"],fee_micros=0)
        self.assertRaises(distribution.Handoff,self.channel.provision)
        self.channel.approve_account(custodian="Desk",policy_confirmed=True,modes=["text"],fee_micros=0)
        self.assertRaises(distribution.Handoff,self.channel.provision)
        self.assertFalse(list(self.feed.iterdir()))

    def test_lost_local_provision_recovers_by_read(self):
        pilot._allow(self.channel,self.clock)
        real=drivers._put
        def drop(path,data):
            real(path,data)
            raise TimeoutError()
        with patch.object(drivers,"_put",side_effect=drop):
            self.assertRaises(distribution.Handoff,self.channel.provision)
        self.reopen()
        with patch.object(drivers,"_put",side_effect=AssertionError("duplicate provision")):
            self.assertEqual(self.channel.provision(),"ready")
        with self.db() as db:
            self.assertEqual(list(map(tuple,db.execute("SELECT action,outcome FROM org_grant_claims ORDER BY id"))),
                             [("publish","succeeded"),("social_read","succeeded")])

    def test_reviewer_approval_and_ledger(self):
        self.enable()
        channel=self.channel
        key=channel.draft("marketing","text",GUIDE)
        self.assertEqual(channel.deliver(key),"draft")
        self.assertRaises(distribution.Handoff,channel.proposal,key,"marketing")
        exact=channel.proposal(key,"coordinator")
        self.assertRaises(distribution.Handoff,channel.review,key,"coordinator","stale",approved=True)
        channel.review(key,"coordinator",exact["digest"],approved=True)
        self.assertEqual(channel.deliver(key),"accepted")
        self.assertIsNone(channel.status(key)["observations"])
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertEqual(self.channel.observe(key),{})
        self.assertEqual(self.channel.deliver(key),"verified")
        self.assertEqual(len(list(self.feed.glob("post-*.json"))),1)
        self.assertEqual(self.channel.draft("marketing","text",GUIDE),key)
        with self.db() as db:
            item=org_public.view(db,self.clock)["channels"][0]
            self.assertEqual((item["state"],item["author"],item["remote"]),
                             ("verified","marketing",self.channel.status(key)["remote"]))
            self.assertNotIn("data",item)
            self.assertNotIn(str(self.root),json.dumps(item))

    def test_daily_limit_no_second_submission(self):
        self.enable()
        self.channel.deliver(self.approval())
        another=self.approval(copy="The chain ID identifies the intended network.")
        self.assertRaises(distribution.Handoff,self.channel.deliver,another)
        self.assertEqual(len(list(self.feed.glob("post-*.json"))),1)

    def test_independent_permissions_and_sources(self):
        self.enable()
        self.assertRaises(distribution.Handoff,self.channel.draft,"community","text",GUIDE)
        self.assertRaises(distribution.Handoff,self.channel.draft,"marketing","text","Use 123456 as your chain ID.")
        self.assertRaises(ValueError,self.channel.draft,"marketing","text","Here is a private contact @someone.")
        self.assertRaises(distribution.Handoff,self.channel.draft,"community","reply",pilot.ANSWER,parent="701")
        self.assertRaises(distribution.Handoff,self.channel.draft,"marketing","correct",GUIDE,prior=1)
        key=self.approval()
        self.revoke("text")
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.assertFalse(list(self.feed.glob("post-*.json")))

    def test_cancel_expiry_and_restart(self):
        self.enable()
        key=self.approval()
        self.state("stop")
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.state("start")
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.channel.cancel(key,"marketing")
        self.assertEqual(self.channel.deliver(key),"declined")
        fresh=self.approval()
        self.assertNotEqual(fresh,key)
        self.clock+=store.DAY
        self.assertRaises(distribution.Handoff,self.channel.deliver,fresh)
        self.assertFalse(list(self.feed.glob("post-*.json")))

    def test_video_held_or_changed(self):
        story,*_=pilot.storyboard(self.swarm)
        self.enable()
        key=self.approval("media",story=story,video=VIDEO)
        self.assertRaises(distribution.Handoff,self.channel.deliver,key,video=VIDEO+b"edited")
        org_storyboard.action(self.swarm,dict(action="hold",**{k:story[k] for k in (
            "project_id","work_id","review_id","pin")}),self.clock)
        self.assertRaises(ValueError,self.channel.deliver,key,video=VIDEO)
        self.assertFalse(list(self.feed.glob("*.webm")))

    def test_replaced_video_is_not_verified(self):
        story,*_=pilot.storyboard(self.swarm)
        self.enable()
        key=self.approval("media",story=story,video=VIDEO)
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"accepted")
        next(self.feed.glob("*.webm")).write_bytes(VIDEO+b"edited")
        self.assertRaises(distribution.Handoff,self.channel.observe,key)
        self.assertEqual(self.channel.status(key)["state"],"accepted")

    def test_pilot_without_encoder_leaves_exact_handoff(self):
        with patch("scripts.media_pilot.shutil.which",return_value=None):
            result=pilot.run(self.root)
        self.assertEqual(result["state"],"incomplete")
        self.assertTrue(result["results"]["manual_step"])
        self.assertEqual([r["mode"] for r in result["results"]["receipts"]],["text","reply","correct"])
        folder=Path(result["artifact"]).parent
        self.assertTrue((folder/"lesson.svg").is_file())
        self.assertEqual((folder/"lesson.es.vtt").read_text().count("-->"),4)
        self.assertFalse((folder/"lesson.webm").exists())
        self.assertIn("57057",(folder/"answer.txt").read_text())

    @connected
    def test_restored_agents_reconcile_one_approved_grant_without_rebilling(self):
        from studio.agent import Agent
        self.enable()
        key=self.approval()
        agent,service=self.selection(key)
        archive=self.root/"archive.json"
        agent.export(archive)
        original=service.transport.submit
        def dropped(**fields):
            original(**fields)
            raise TimeoutError()
        with patch.object(service.transport,"submit",side_effect=dropped):
            self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        with patch.object(service.transport,"submit",side_effect=AssertionError("No second send")):
            for name in ("one","two"):
                result=Agent.restore(self.root/name,archive).connect(service)[0]
                self.assertEqual(result["state"],"accepted")
                self.assertEqual(result["usage_ref"],"operation:2")
        self.assertEqual(len(list(self.feed.glob("post-*.json"))),1)
        self.assertEqual(self.channel.status(key)["state"],"accepted")
        self.channel.observe(key)
        with self.db() as db:
            # Account creation, the single publication and one separate readback.
            self.assertEqual(list(map(tuple,db.execute("SELECT usage_ref,kind FROM org_cost_usage ORDER BY 1"))),
                             [("operation:1","publish"),("operation:2","publish"),("operation:3","social_read")])
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_claims").fetchone()[0],3)

    @connected
    def test_wrong_objective_never_reserves_a_grant(self):
        self.enable()
        agent,service=self.selection(self.approval(),objective="Publish a different project guide.")
        self.assertEqual(agent.connect(service)[0]["state"],"held")
        self.assertFalse(list(self.feed.glob("post-*.json")))

    @connected
    def test_identical_goal_cannot_rewrite_copy(self):
        self.enable()
        agent,service=self.selection(self.approval(),body="Check the first block.")
        self.assertEqual(agent.connect(service)[0]["state"],"held")
        self.assertFalse(list(self.feed.glob("post-*.json")))

    @connected
    def test_native_grant_revoke_after_connector_authorization(self):
        self.enable()
        key=self.approval()
        agent,service=self.selection(key)
        original=service.transport.submit
        def withdraw(**fields):
            self.revoke("text")
            return original(**fields)
        with patch.object(service.transport,"submit",side_effect=withdraw):
            receipt=agent.connect(service)[0]
        self.assertEqual(receipt["state"],"refused")
        self.assertNotIn("usage_ref",receipt)
        self.assertFalse(list(self.feed.glob("post-*.json")))


class ProjectBot(ChannelChecks):
    """Exercise the actual adapter, replacing only its socket-level dependency."""
    def setUp(self):
        super().setUp()
        self.calls=[]
        self.account=ACCOUNT.copy()
        self.question=QUESTION.copy()
        self.statuses={}
        self.slow=0
        self.media_upload=(dict(id="303",url=None),202)
        self.media_ready=dict(id="303",url="provider-url")
        self.hook=None
        self.token=TOKEN
        self.driver=drivers.Mastodon("bot.example","42","SyscoinGuide",1,lambda:self.token)
        self.reopen()
        connection=patch.object(drivers,"HTTPSConnection",side_effect=self.transport)
        connection.start()
        self.addCleanup(connection.stop)

    def transport(self,host,timeout):
        self.assertEqual(host,"bot.example")
        self.assertGreater(timeout,0)
        test=self
        class Socket:
            def request(self,method,path,headers,body):
                test.calls.append((method,path,headers,body))
                test.assertEqual(headers["Authorization"],"Bearer "+TOKEN)
                self.reply=test.provider(method,path,headers,body)
                if test.hook:
                    test.hook(method,path)
            def set_debuglevel(self,level):
                test.assertEqual(level,0)
            def getresponse(self):
                return self.reply
            def close(self):
                pass
        return Socket()

    def provider(self,method,path,headers,body):
        if path=="/api/v1/accounts/verify_credentials":
            return Reply(self.account)
        if path=="/api/v1/statuses/701":
            return Reply(self.question)
        if method=="POST" and path=="/api/v2/media":
            self.assertIn(b'name="description"',body)
            self.assertIn(b"Chain ID 5700",body)
            self.assertIn(b"Content-Type: video/webm",body)
            self.assertIn(VIDEO,body)
            return Reply(*self.media_upload)
        if path=="/api/v1/media/303":
            if self.slow:
                self.slow-=1
                return Reply(dict(id="303",url=None),206)
            return Reply(self.media_ready)
        if method=="POST" and path=="/api/v1/statuses":
            self.assertEqual(headers["Content-Type"],"application/x-www-form-urlencoded")
            self.assertRegex(headers["Idempotency-Key"],"^[a-f0-9]{64}$")
            form=parse_qs(body.decode())
            self.assertEqual(form["visibility"],["public"])
            key=str(801+len(self.statuses))
            text=form["status"][0]
            native=dict(id=key,account=self.account,visibility="public",replies_count=3,reblogs_count=0,
                        created_at=org_social._iso(self.clock),in_reply_to_id=form.get("in_reply_to_id",[None])[0],
                        media_attachments=[dict(id=i) for i in form.get("media_ids[]",[])])
            self.statuses[key]=(native,dict(id=key,text=text,spoiler_text=""))
            return Reply(native)
        if path.startswith("/api/v1/statuses/"):
            row=self.statuses[path.split("/")[4]]
            return Reply(row[int(path.endswith("/source"))])
        self.fail("Unexpected provider path")

    def allow(self,*,modes=("text","media","reply","correct"),fee=0,verify=True):
        binding=self.channel.request("marketing")
        self.channel.approve_account(custodian="Desk",policy_confirmed=True,modes=modes,
                                     responder="community",fee_micros=fee)
        with self.db(True) as db:
            items=[target for target,revision in distribution.targets(db,self.clock) if revision==binding]
            self.assertTrue(all("bot.example" in target["label"] for target in items))
            for target in items:
                # Grant through the same scoped owner decision as the hosted control.
                scope=cloud_learning._scope(db,self.clock)
                cloud_learning._grant(db,self.clock,dict(action="grant",scope=scope["scope"],
                    operation=target["action"],target=target["target"],actor=target["operator"],
                    team=False,day_limit=20,expires_at=self.clock+store.DAY,max_micros=fee,
                    limit_micros=fee*20,evidence="Verify published copy",remedy="Hold on mismatch",confirm=True))
        if verify:
            self.assertEqual(self.channel.provision(),"ready")

    def posts(self):
        return [c[1] for c in self.calls if c[0]=="POST"]

    def inbound(self):
        proof=self.channel.inspect_question("701")
        self.channel.consent("701",proof,allowed=True)
        return proof

    def test_no_signup_or_public_writes_for_ineligible_accounts(self):
        self.assertRaises(ValueError,pilot._allow,self.channel,self.clock)
        self.allow(verify=False)
        self.account["bot"]=False
        self.assertRaises(distribution.Handoff,self.channel.provision)
        self.account["bot"]=True
        self.assertEqual(self.channel.provision(),"ready")
        self.assertEqual(self.posts(),[])
        self.assertNotIn(TOKEN,repr(self.driver))
        self.assertNotIn(TOKEN.encode(),self.swarm.db_path.read_bytes())

    def test_accepted_then_measured_and_corrected(self):
        self.allow(fee=31)
        key=self.approval()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertRaises(distribution.Handoff,self.channel.draft,"marketing","correct",GUIDE,prior=key)
        self.reopen()
        self.assertEqual(self.channel.observe(key),{"replies_count":3,"reblogs_count":0})
        self.assertEqual(self.channel.status(key)["state"],"verified")
        edit=self.approval("correct","Confirm both the network name and the chain ID.",prior=key)
        self.assertEqual(self.channel.deliver(edit),"accepted")
        self.assertEqual(self.statuses["802"][0]["in_reply_to_id"],"801")
        self.assertIn("Correction",self.statuses["802"][1]["text"])
        self.channel.observe(edit)
        self.assertEqual(self.posts(),["/api/v1/statuses"]*2)
        with self.db() as db:
            grants=org_grants.view(db,self.clock)
            self.assertEqual(sum(g["held_micros"] for g in grants),5*31)
            self.assertEqual(sum(g["spent_micros"] for g in grants),0)

    def test_media_async_reopen_and_verify(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        self.slow=1
        key=self.approval("media",story=story,video=VIDEO)
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"processing")
        self.assertEqual(self.posts(),["/api/v2/media"])
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertEqual(self.channel.status(key)["media"],"303")
        self.assertEqual(self.statuses["801"][0]["media_attachments"],[{"id":"303"}])
        self.channel.observe(key)
        self.assertEqual(self.channel.deliver(key),"verified")
        self.assertEqual(self.posts(),["/api/v2/media","/api/v1/statuses"])

    def test_media_conflict_holds_same_claim_until_positive_match(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow(fee=31)
        key=self.approval("media",story=story,video=VIDEO)
        reviewed=self.channel.proposal(key,"coordinator")
        self.media_upload=(dict(self.media_ready,description=""),200)
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"processing")
        self.assertEqual(self.channel.status(key)["hold"],"media_description_mismatch")
        self.assertFalse(any(path=="/api/v1/media/303" for _,path,*_ in self.calls))
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"processing")  # An omission cannot clear a conflict.
        self.assertEqual(self.channel.status(key)["media"],"303")
        self.assertEqual(self.posts(),["/api/v2/media"])
        self.media_ready["description"]=reviewed["description"]
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertNotIn("hold",self.channel.status(key))
        self.assertEqual(self.posts(),["/api/v2/media","/api/v1/statuses"])
        self.assertEqual(self.calls[-1][2]["Idempotency-Key"],reviewed["digest"])
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_claims WHERE action='publish'").fetchone()[0],1)
        media=self.statuses["801"][0]["media_attachments"][0]
        media["description"]="Another film."
        self.assertRaises(distribution.Handoff,self.channel.observe,key)
        self.assertEqual(self.channel.status(key)["state"],"accepted")
        media["description"]=reviewed["description"]
        self.channel.observe(key)
        self.assertEqual(self.channel.status(key)["state"],"verified")

    def test_media_processing_mismatch_is_bounded_across_restarts(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        key=self.approval("media",story=story,video=VIDEO)
        self.media_ready["description"]="Earlier story."
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"processing")
        self.assertEqual(self.channel.status(key)["hold"],"media_description_mismatch")
        for state in ("processing","unknown","unknown"):
            self.reopen()
            self.assertEqual(self.channel.deliver(key),state)
            self.assertEqual(self.channel.status(key)["media"],"303")
        self.assertEqual(sum(path=="/api/v1/media/303" for _,path,*_ in self.calls),3)
        self.assertEqual(self.posts(),["/api/v2/media"])

    def test_media_processing_mismatch_cannot_bypass_revocation(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        key=self.approval("media",story=story,video=VIDEO)
        description=self.channel.proposal(key,"coordinator")["description"]
        self.media_ready["description"]=None
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"processing")
        self.revoke("media")
        self.media_ready["description"]=description
        self.reopen()
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.assertEqual(self.posts(),["/api/v2/media"])

    @connected
    def test_portable_media_conflict_replays_without_upload_or_poll(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        key=self.approval("media",story=story,video=VIDEO)
        description=self.channel.proposal(key,"coordinator")["description"]
        agent,service=self.selection(key,video=VIDEO)
        self.media_ready["description"]="Different."
        self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        count=len(self.calls)
        self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        self.assertEqual(len(self.calls),count)
        self.media_ready["description"]=description
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertEqual(agent.connect(service)[0]["state"],"accepted")
        self.assertEqual(self.posts(),["/api/v2/media","/api/v1/statuses"])

    def test_stop_after_upload_prevents_submission(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        key=self.approval("media",story=story,video=VIDEO)
        def hook(method,path):
            if path=="/api/v2/media":
                self.state("stop")
        self.hook=hook
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"unknown")
        self.reopen()
        self.assertEqual(self.channel.deliver(key,video=VIDEO),"unknown")
        self.assertEqual(self.posts(),["/api/v2/media"])
        self.channel.retire_unpublished(key,custodian="Desk",proof="Manually removed unattached asset 303",
                                        confirmed_absent=True)
        self.assertEqual(self.channel.deliver(key),"archived")

    def test_identity_rotated_after_verification(self):
        self.allow()
        key=self.approval()
        def hook(method,path):
            self.token="another-synthetic-token"
        self.hook=hook
        self.assertEqual(self.channel.deliver(key),"unknown")
        self.assertEqual(self.posts(),[])

    def test_lost_receipt_and_exact_reconciliation(self):
        self.allow()
        key=self.approval()
        def hook(method,path):
            if method=="POST":
                raise TimeoutError()
        self.hook=hook
        self.assertEqual(self.channel.deliver(key),"unknown")
        self.hook=None
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"unknown")
        another=self.approval(copy="Double-check the configured network before a run.")
        self.assertRaises(distribution.Handoff,self.channel.deliver,another)
        native,source=self.statuses["801"]
        native["created_at"]=org_social._iso(self.clock-5)
        self.assertRaises(distribution.Handoff,self.channel.observe,key,candidate="801")
        native["created_at"]=org_social._iso(self.clock)
        real=source["text"]
        source["text"]="Other copy."
        self.assertRaises(distribution.Handoff,self.channel.observe,key,candidate="801")
        source["text"]=real
        self.channel.observe(key,candidate="801")
        self.assertEqual(self.channel.status(key)["state"],"verified")
        self.assertEqual(self.posts(),["/api/v1/statuses"])
        with self.db() as db:
            rows=db.execute("SELECT outcome FROM org_grant_claims WHERE action='publish'").fetchall()
            self.assertEqual([r[0] for r in rows],["succeeded"])

    def test_reply_consent_and_authority(self):
        self.allow()
        self.inbound()
        self.assertRaises(distribution.Handoff,self.channel.draft,"marketing","reply",pilot.ANSWER,parent="701")
        key=self.approval("reply",pilot.ANSWER,parent="701")
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertEqual(self.statuses["801"][0]["in_reply_to_id"],"701")
        self.assertIn("57057",self.statuses["801"][1]["text"])
        self.channel.observe(key)
        self.reopen()
        self.assertRaises(distribution.Handoff,self.approval,"reply","Another answer for the same question.",
                          parent="701")
        self.assertEqual(self.posts(),["/api/v1/statuses"])

    def test_edited_question_blocks_reply(self):
        self.allow()
        self.inbound()
        key=self.approval("reply",pilot.ANSWER,parent="701")
        self.question["edited_at"]=org_social._iso(self.clock)
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"held")
        self.assertEqual(self.posts(),[])

    def test_revoked_consent_blocks_reply(self):
        self.allow()
        proof=self.inbound()
        key=self.approval("reply",pilot.ANSWER,parent="701")
        self.channel.consent("701",proof,allowed=False)
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.assertEqual(self.posts(),[])

    def test_lost_read_permission_blocks_a_second_read_and_submission(self):
        self.allow()
        self.inbound()
        key=self.approval("reply",pilot.ANSWER,parent="701")
        self.revoke("observe")
        count=len(self.calls)
        self.assertRaises(distribution.Handoff,self.channel.deliver,key)
        self.assertEqual(len(self.calls),count)

    def test_permission_revoked_after_read(self):
        self.allow()
        self.inbound()
        key=self.approval("reply",pilot.ANSWER,parent="701")
        def hook(method,path):
            if path.endswith("/701"):
                self.revoke("reply")
        self.hook=hook
        self.assertEqual(self.channel.deliver(key),"held")
        self.assertEqual(self.posts(),[])

    def test_no_private_or_unaddressed_questions(self):
        self.allow()
        for bad in ({"visibility":"private"},{"mentions":[]},{"account":{"id":"87","bot":True}},
                    {"content":"@SyscoinGuide Which network? Por favor no responder."},
                    {"content":"@SyscoinGuide Is this my private address?"},{"account":ACCOUNT}):
            with self.subTest(bad=bad):
                self.question={**QUESTION,**bad}
                self.assertRaises(distribution.Handoff,self.channel.inspect_question,"701")
        self.assertEqual(self.posts(),[])

    def test_text_only_grant_cannot_post_a_reply(self):
        self.allow(modes=["text"])
        proof=self.channel.inspect_question("701")
        self.assertRaises(distribution.Handoff,self.channel.consent,"701",proof,allowed=True)
        self.assertRaises(distribution.Handoff,self.channel.draft,"community","reply",pilot.ANSWER,parent="701")
        self.assertEqual(self.posts(),[])

    @connected
    def test_connector_permission_change_during_identity_read(self):
        self.allow()
        agent,service=self.selection(self.approval())
        def change(method,path):
            if method=="GET":
                service.bump(agent)
        self.hook=change
        result=agent.connect(service)[0]
        self.assertEqual(result["state"],"refused")
        self.assertRegex(result["usage_ref"],r"^operation:\d+$")
        self.assertEqual(self.posts(),[])

    @connected
    def test_connector_unknown_status_manual_reconciliation_and_replay(self):
        self.allow()
        key=self.approval()
        agent,service=self.selection(key)
        def drop(method,path):
            if method=="POST":
                raise TimeoutError()
        self.hook=drop
        self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        self.hook=None
        self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        self.reopen()
        self.channel.observe(key,candidate="801")
        self.assertEqual(agent.connect(service)[0]["state"],"accepted")
        self.assertEqual(self.posts(),["/api/v1/statuses"])

    @connected
    def test_connector_media_waits_for_existing_upload_only(self):
        story,*_=pilot.storyboard(self.swarm)
        self.allow()
        self.slow=1
        key=self.approval("media",story=story,video=VIDEO)
        agent,service=self.selection(key,video=VIDEO)
        self.assertEqual(agent.connect(service)[0]["state"],"unknown")
        self.assertEqual(self.posts(),["/api/v2/media"])
        self.reopen()
        self.assertEqual(self.channel.deliver(key),"accepted")
        self.assertEqual(agent.connect(service)[0]["state"],"accepted")
        self.assertEqual(self.posts(),["/api/v2/media","/api/v1/statuses"])


class PilotEvidence(ChannelChecks):
    GUIDE="Use zkSYS Genesis, chain ID 57057 (0xdee1). Tanenbaum 5700 is a different network."

    def test_supported_rewordings_and_reversed_order(self):
        for finding in (self.GUIDE,"Build the sample on zkSYS Genesis (57057), not Tanenbaum NEVM (5700).",
                        "Avoid Tanenbaum 5700. Select chain 57057 on zkSYS Genesis for this sample.",
                        "Choose 57057 for Genesis rather than 5700 for Tanenbaum."):
            with self.subTest(finding=finding):
                self.assertEqual(pilot.campaign(finding)["focus"],"wrong_chain")

    def test_unsupported_findings_stop_before_any_operation(self):
        for finding in ("Build on Tanenbaum (5700), not Genesis (57057).",
                        "Use zkSYS Genesis 5700 and avoid Tanenbaum 57057.",
                        "Choose Genesis 57057. Tanenbaum 5700 is the correct target.",
                        self.GUIDE.replace("0xdee1","0xdee2"),self.GUIDE+" Live on mainnet now.",
                        self.GUIDE+" It improves completion by 70%.",
                        "Which testnet?", "Use 57057 for an investment.", {}):
            with self.subTest(finding=finding),patch.object(pilot,"workspace",side_effect=AssertionError):
                result=pilot.run(self.root,hint=finding)
                self.assertEqual(result["state"],"declined")
                self.assertEqual(result["results"]["receipts"],[])
                self.assertTrue(Path(result["artifact"]).is_file())

    def test_replication_changes_both_tracks_guide_and_reviewed_answer(self):
        with patch("scripts.media_pilot.shutil.which",return_value=None):
            initial=pilot.run(self.root,hint=self.GUIDE)["results"]
            fixed=pilot.run(self.root,hint=self.GUIDE+" Convert 0x-prefixed values from hexadecimal.")["results"]
        self.assertEqual(fixed["campaign"]["focus"],"hex_input")
        self.assertIn("0xdee1",fixed["frames"][0]["caption"])
        self.assertNotEqual(initial["lesson"]["vtt_sha256"],fixed["lesson"]["vtt_sha256"])
        self.assertNotEqual(initial["receipts"][0]["approved_sha256"],fixed["receipts"][0]["approved_sha256"])
        self.assertIn("hexadecimal",Path(fixed["answer"]).read_text())
        self.assertIn("0xdee1",Path(fixed["answer"]).with_name("lesson.es.vtt").read_text())
