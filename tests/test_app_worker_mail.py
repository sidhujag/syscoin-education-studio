"""All-external owner sign-in and real worker signatures with simulated AgentMail transport."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from studio import agent_apps, app_mail, cloud_apps, cloud_correspondence, cloud_learning, cloud_mail
from studio import org_apps, org_correspondence as mail, org_mail, org_store as store
from studio.agent import Agent
from tests import test_independent_founder as founder, test_org_outbound as fixture
from tests import seeded_roster


class WorkerMail(TestCase):
    def setUp(self):
        self.f = f = founder.Independent()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.user.expires_at = 2**60
        self.s = s = f.service
        s.config.model = s.swarm.org_api_model = ""
        s.swarm.org_deployment = s.config.deployment
        s.swarm.org_shutdown = Event()
        s.apps = s.swarm.org_apps = org_apps.Hub(owner="test", native=(app_mail.APP,))
        self.clock = lambda: f.now
        self.enterContext(patch.object(cloud_apps,"time",SimpleNamespace(time=self.clock)))
        self.assertEqual(f.join(f.invite())["member"],"coordinator")
        self.assertEqual(f.api()["hosted"],0)
        self.sharing(True)
        self.slot = "agentmail:coordinator"
        self.requests, self.posts = [], []
        self.remote, self.incoming = fixture.OWNER.copy(), fixture.incoming(timestamp=f.now+1)
        self.after_check = None
        self.lost = False
        self.enterContext(patch.object(org_mail,"_request",side_effect=self.provider))
        self.key = self.enterContext(patch.object(cloud_mail,"_key",side_effect=self.vault))
        self.configure()

    def configure(self, revision=1, enabled=True):
        cloud_mail.configure(self.f.path,self.slot,revision,enabled,self.f.now)

    def sharing(self, enabled):
        self.f.api(dict(action="access",enabled=enabled,goal="Review builds",
                        preview=self.f.api()["access"]["preview"]))

    def vault(self, service, slot, revision):
        self.assertEqual((service,slot,revision),(self.s,self.slot,1))
        return fixture.KEY

    def provider(self, host, key, path, *, params=None, body=None, before_send=None):
        self.assertEqual((host,key),(org_mail.HOST,fixture.KEY))
        self.requests.append(path)
        if path=="/v0/inboxes":
            self.remote.update(client_id=body["client_id"])
            return self.remote
        if before_send:
            if self.after_check:
                self.after_check()
            before_send()
            self.posts.append((path,body))
            if self.lost:
                raise TimeoutError
            return fixture.RECEIPT
        if path.endswith("/messages"):
            return dict(messages=[self.incoming])
        if "/messages/" in path:
            return self.incoming
        return self.remote

    def owner(self, **data):
        return cloud_apps.portal(self.s,"session",self.f.user,data)

    def owner_fields(self, name, /, **args):
        app, = self.owner(action="catalog")["items"]
        key = dict(app=app["id"],revision=app["revision"])
        tool = next(t for t in self.owner(action="tools",**key)["items"] if t["name"]==name)
        return dict(action="call",**key,tool=name,version=tool["version"],arguments=args,request_id=uuid4().hex)

    def call(self, name, /, **args):
        return self.owner(**self.owner_fields(name,**args))["item"]["data"]

    def client(self):
        return agent_apps.Client(Agent(self.f.agent.path), self.f.send)

    def worker(self, name, *, reqid=None, **args):
        client = self.client()
        app, = client.catalog()["items"]
        tool = next(t for t in client.tools(app)["items"] if t["name"]==name)
        answer = client.call(app,tool,args,request_id=reqid or uuid4().hex)
        for value in (fixture.KEY, fixture.SENDER, fixture.NATIVE, fixture.THREAD, *fixture.OWNER.values()):
            self.assertNotIn(value, str(answer))
        return answer

    def option(self, action):
        return next(row for row in self.call("inboxes")["items"] if row.get("action")==action)

    def approve(self):
        item = self.option("provision")
        self.assertEqual(item["seat"],"coordinator")
        self.inbox = self.call("open_inbox",selection=item["selection"],confirm=True)["id"]
        self.f.now+=1
        cloud_mail.tick(self.s,clock=self.clock)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")

    def grant(self, action="email_reply", **changes):
        fields = dict(hours=1,day_limit=1,max_micros=7,limit_micros=7,included=False,confirm=True,
                      selection=self.option(action)["selection"],evidence="Receipt",remedy="Correct the reply")
        result = self.call("grant_mail",**dict(fields,**changes))
        self.grant_id = result["id"]

    def review(self, action="email_reply"):
        item, = self.worker("choices")["data"]["items"]
        self.assertEqual(item["action"],action)
        if action=="email_reply":
            self.assertEqual(item["question"], self.incoming["text"])
        choice = dict(action=item["action"], id=item["id"], text="Please try the second example.")
        if action=="email_send":
            choice["subject"]="An example"
        preview = self.worker("draft",**choice)["data"]
        self.assertTrue(preview["text"].endswith("Sent by a Syscoin Studio digital member."))
        return dict(choice,draft=preview["draft"],confirm=True)

    def submit(self, args):
        self.request = uuid4().hex
        self.receipt = self.worker("submit",reqid=self.request,**args)["data"]
        self.assertEqual(self.receipt["status"],"queued")

    def deliver(self):
        return cloud_correspondence.tick(self.s,clock=self.clock)

    def status(self):
        return self.worker("mail_status",request=self.request)["data"]["submissions"][0]["status"]

    def test_signed_busy_inbox_never_extends_original_queue_window(self):
        self.related()
        with self.f.db(True) as db:
            row = db.execute("SELECT deadline,claim FROM org_mail_outbox WHERE id=?",(self.receipt["id"],)).fetchone()
            deadline, claim = row
            db.execute("UPDATE org_accounts SET lease='poll',deadline=? WHERE member_id='coordinator'",(deadline+60,))
        self.requests.clear()
        self.key.reset_mock()
        self.f.now=deadline-1
        self.assertFalse(self.deliver())
        self.f.now=deadline
        self.assertTrue(self.deliver())
        self.assertFalse(self.deliver())
        self.assertFalse(self.requests or self.posts or self.key.called)
        self.assertEqual(self.status(),"cancelled")
        with self.f.db() as db:
            self.assertEqual(tuple(db.execute("SELECT outcome,spent_micros FROM org_grant_claims WHERE id=?",(claim,)).fetchone()),("failed",0))

    def test_owner_refresh_sees_settings_without_an_external_app_or_provider_read(self):
        from studio import cloud_view

        def revision():
            return cloud_view.snapshot(self.s.swarm, now=self.f.now, owner=True).get("app_revision")

        initial = revision()
        self.assertIsNone(initial)
        app, = self.owner(action="catalog")["items"]
        self.assertEqual(initial, revision())
        stamps = [initial]
        for enabled in (False, True):
            self.owner(action="preferences", app=app["id"], revision=app["revision"], enabled=enabled)
            stamps.append(revision())
            self.assertEqual(stamps[-1], revision())
        self.assertEqual(len(set(stamps)), 3)
        self.assertFalse(self.requests or self.posts or self.key.called)

    def test_inbox_result_carries_the_preference_stamp_from_its_own_read(self):
        from studio import cloud_view
        def revision():
            return cloud_view.snapshot(self.s.swarm, now=self.f.now, owner=True).get("app_revision")

        fields = self.owner_fields("inboxes")
        self.assertNotIn("app_revision", self.owner(**fields))
        app = dict(app=fields["app"], revision=fields["revision"])
        self.owner(action="preferences", **app, pinned=True)
        result = self.owner(**self.owner_fields("inboxes"))
        self.assertTrue(result["app_revision"])
        self.assertEqual(result["app_revision"], revision())
        self.owner(action="preferences", **app, enabled=False)
        self.assertNotEqual(result["app_revision"], revision())
        self.assertFalse(self.requests or self.posts or self.key.called)

    def test_private_view_follows_access_through_pin_and_follow_but_never_reactivation(self):
        fields = self.owner_fields("inboxes")
        app = dict(app=fields["app"], revision=fields["revision"])
        original = self.owner(**fields)
        stamp = original["view_stamp"]
        self.assertTrue(stamp)
        self.assertNotIn("view_stamp", original["item"])
        for patch in (dict(pinned=True), dict(subscribed=True), dict(pinned=False)):
            saved = self.owner(action="preferences", **app, **patch)["item"]
            self.assertEqual(saved["view_stamp"], stamp)
            listed, = self.owner(action="catalog", query=app["app"])["items"]
            self.assertEqual(listed["view_stamp"], stamp)
            self.assertEqual(self.owner(**self.owner_fields("inboxes"))["view_stamp"], stamp)
        disabled = self.owner(action="preferences", **app, enabled=False)["item"]
        self.assertNotIn("view_stamp", disabled)
        enabled = self.owner(action="preferences", **app, enabled=True)["item"]
        self.assertNotEqual(enabled["view_stamp"], stamp)
        receipt = self.owner(action="receipt", **app, request_id=fields["request_id"])
        self.assertNotIn("view_stamp", receipt)
        self.assertNotIn("data", receipt["item"])
        self.assertFalse(self.requests or self.posts or self.key.called)

    def test_end_to_end(self):
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.requests or self.key.called)
        self.approve()
        self.assertFalse(self.worker("choices")["data"]["items"])
        self.grant()
        args = self.review()
        self.assertFalse(self.posts)
        self.submit(args)
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")
        self.assertEqual(len(self.posts),1)
        self.assertTrue(self.posts[0][0].endswith("/reply"))
        self.s.swarm.org_api_request.assert_not_called()

    def related(self, action="email_reply"):
        self.approve()
        if action=="email_send":
            inquiry = self.option("confirm_contact")
            self.assertEqual(inquiry["sender"],fixture.SENDER)
            result = self.call("confirm_contact",id=inquiry["id"],name="Robot",purpose="Answer the question",
                               hours=1,confirm=True)
            self.contact = result["id"]
            self.assertFalse(self.worker("choices")["data"]["items"])
        self.grant(action)
        args = self.review(action)
        self.submit(args)
        return args

    def test_verification_is_not_permission_and_never_a_hosted_turn(self):
        self.approve()
        with self.f.db(True) as db:
            board = cloud_learning._scope(db,self.f.now,deployment="build")
            target = next(t for t in board["targets"] if t["action"]=="email_reply")
            payload = dict(action="grant",operation="email_reply",actor="coordinator",team=False,
                target=target["target"],request_id=uuid4().hex,scope=board["scope"],evidence="Provider receipt",
                remedy="Correct it",day_limit=1,expires_at=self.f.now+3600,limit_micros=7,max_micros=7,confirm=True)
            self.assertTrue(cloud_learning.decide(db,self.f.now,payload,deployment="build")["result"]["id"])
            self.assertFalse(mail.turn(db,store.member(db,"coordinator"),{},self.f.now))
        self.assertFalse(self.worker("choices")["data"]["items"])
        self.assertNotIn("selection",self.option("email_reply"))
        self.assertEqual(self.worker("mail_status")["data"]["permissions"],[])
        self.assertFalse(self.posts or self.deliver())

    def test_owner_grant_replays_same_learning_receipt_and_cannot_be_rebound(self):
        self.approve()
        fields = dict(hours=2, day_limit=1, max_micros=7, limit_micros=7, included=False, confirm=True,
                      evidence="Provider receipt", remedy="Correct the reply")
        selection = self.option("email_reply")["selection"]
        request = self.owner_fields("grant_mail", selection=selection, **fields)
        deployment = self.s.config.deployment
        with self.f.db() as db:
            board = cloud_learning._scope(db, self.f.now, deployment=deployment)
        target = next(t for t in board["targets"] if t["action"] == "email_reply")
        fields.pop("hours")
        decision = dict(fields, request_id=request["request_id"], action="grant", team=False,
                        actor="coordinator", operation=target["action"], target=target["target"],
                        scope=board["scope"], expires_at=self.f.now+7200)
        result = self.owner(**request)["item"]["data"]
        self.f.now += 1
        seeded_roster.init(self.f.path, self.f.now)
        with self.f.db(True) as db:
            saved = cloud_learning.decide(db, self.f.now, decision, deployment=deployment)
            self.assertEqual(saved["result"], result)
            with self.assertRaises(store.Conflict):
                cloud_learning.decide(db, self.f.now, dict(decision, day_limit=2), deployment=deployment)
            self.assertEqual(list(map(tuple, db.execute("SELECT * FROM org_worker_mail_grants"))),
                             [(result["id"], self.inbox)])
        self.assertNotIn("data", self.owner(**request)["item"])
        self.assertEqual(self.worker("mail_status")["data"]["permissions"], ["email_reply"])
        self.assertFalse(self.posts)

    def test_signed_submit_checks_the_exact_bound_preview_once_before_claim(self):
        self.approve()
        self.grant()
        args = self.review()
        with patch.object(mail, "_prepare", wraps=mail._prepare) as prepare:
            with self.assertRaises(ValueError):
                self.worker("submit", **dict(args, text="Other reply"))
            self.assertEqual(prepare.call_count, 1)
            self.assertFalse(self.deliver())
            prepare.reset_mock()
            self.submit(args)
            self.assertEqual(prepare.call_count, 1)
        self.assertFalse(self.posts)
        self.after_check = lambda: self.call("stop_inbox", id=self.inbox, confirm=True)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts or self.deliver())
        self.assertEqual(self.call("status", id=self.receipt["id"])["status"], "cancelled")

    def test_profile_and_shared_scope_survive_cold_restart(self):
        self.related()
        self.f.now += 3
        seeded_roster.init(self.f.path,self.f.now)
        self.s.apps = self.s.swarm.org_apps = org_apps.Hub(owner="test",native=(app_mail.APP,))
        self.assertEqual(self.status(),"queued")
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")
        self.assertEqual(len(self.posts),1)
        self.assertFalse(self.deliver())

    def test_named_contact(self):
        self.related("email_send")
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")
        (path, body), = self.posts
        self.assertTrue(path.endswith("/send"))
        self.assertEqual(body["to"],[fixture.SENDER])
        self.assertEqual(body["subject"],"An example")
        self.assertFalse(self.worker("choices")["data"]["items"])

    def test_withdrawal_during_preflight(self):
        self.related("email_send")
        self.after_check = lambda: self.call("withdraw",id=self.contact,confirm=True)
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts or self.deliver())

    def test_before_send_checks_existing_grant_again(self):
        self.related()
        def pause():
            with self.f.db(True) as db:
                result = cloud_learning.decide(db,self.f.now,dict(action="pause",id=self.grant_id,
                    revision=1,request_id=uuid4().hex),deployment="build")
                self.assertEqual(result["result"]["revision"],2)
        self.after_check = pause
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts or self.deliver())

    def test_interrupted_preflight_and_provider_key_rotation(self):
        self.related()
        self.after_check = lambda: self.configure(2)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts or self.deliver())
        self.assertEqual(self.worker("mail_status")["data"],dict(status="on hold"))
        self.f.now += 123
        calls = len(self.requests)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(len(self.requests),calls)

    def test_exact_account_and_current_owner(self):
        selection = self.option("provision")["selection"]
        request = self.owner_fields("open_inbox",selection=selection,confirm=True)
        self.s.identity.validate.side_effect=lambda token, fresh=False: None if fresh else self.f.user
        with self.assertRaises(PermissionError):
            self.owner(**request)
        self.s.identity.validate.side_effect=None
        self.configure(2)
        with self.assertRaises(store.Conflict):
            self.owner(**request)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.requests or self.key.called)

    def test_personal_pause_does_not_use_a_cached_draft(self):
        self.approve()
        self.grant()
        args = self.review()
        client = self.client()
        app, = client.catalog()["items"]
        tool = next(t for t in client.tools(app)["items"] if t["name"]=="submit")
        self.f.agent.pause()
        with self.assertRaises(ValueError):
            client.call(app,tool,args,request_id=uuid4().hex)
        self.assertFalse(self.posts or self.deliver())
        self.f.agent.resume()
        self.submit(args)
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")

    def test_cannot_reuse_old_mail_after_owner_stops_it(self):
        self.related()
        self.call("stop_inbox",id=self.inbox,confirm=True)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.f.now += 120
        old = len(self.requests)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(len(self.requests),old)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
        selection=self.option("recheck")["selection"]
        renewed=self.call("open_inbox",selection=selection,confirm=True)
        self.assertNotEqual(renewed["id"], self.inbox)
        self.f.now += 1
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.worker("choices")["data"]["items"])
        self.assertFalse(self.deliver())

    def test_expired_draft_and_exact_preview(self):
        self.approve()
        self.grant()
        args = self.review()
        for change in (dict(text="A different answer."),dict(id="different"),dict(confirm=False),
                       dict(to=fixture.SENDER),dict(action="email_send"),dict(draft=uuid4().hex)):
            with self.assertRaises(ValueError):
                self.worker("submit",**dict(args,**change))
        self.f.now += 90
        with self.assertRaises(ValueError):
            self.worker("submit",**args)
        self.assertFalse(self.posts or self.deliver())
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_claims").fetchone()[0],0)
        self.submit(self.review())
        self.assertTrue(self.deliver())
        self.assertEqual(len(self.posts),1)

    def test_same_worker_cold_lost_acks_do_not_duplicate(self):
        self.approve()
        self.grant()
        args = self.review()
        cold = self.client()
        app, = cold.catalog()["items"]
        tool = next(t for t in cold.tools(app)["items"] if t["name"]=="submit")
        self.request = uuid4().hex
        def dropped(packet):
            self.f.send(packet)
            raise TimeoutError()
        with self.assertRaises((TimeoutError,ValueError)):
            agent_apps.Client(self.f.agent,dropped).call(app,tool,args,request_id=self.request)
        seeded_roster.init(self.f.path,self.f.now+1)
        self.assertEqual(self.status(),"queued")
        self.assertNotIn("data",self.client().call(app,tool,args,request_id=self.request))
        self.assertEqual(self.client().receipt(app,self.request)["state"],"succeeded")
        self.assertRaises(ValueError,self.worker,"submit",**args)
        self.lost = True
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"unknown")
        self.assertEqual(len(self.posts),1)
        seeded_roster.init(self.f.path,self.f.now+2)
        self.assertFalse(self.deliver())
        with self.f.db() as db:
            claims = list(map(tuple,db.execute("SELECT outcome,max_micros FROM org_grant_claims")))
            self.assertEqual(claims,[("unknown",7)])
            rows = str(list(map(tuple,db.execute("SELECT summary,data FROM org_app_results"))))
            self.assertNotIn(args["text"],rows)
            self.assertNotIn(self.incoming["text"],rows)
            self.assertNotIn(fixture.SENDER,rows)

    def test_stale_installation_does_not_provision(self):
        self.call("open_inbox",selection=self.option("provision")["selection"],confirm=True)
        self.s.swarm.org_apps = org_apps.Hub(owner="test")
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.requests or self.key.called)

    def test_replacement_installation_does_not_deliver(self):
        from dataclasses import replace
        self.related()
        self.s.swarm.org_apps = org_apps.Hub(owner="test",native=(replace(app_mail.APP,revision="2"),))
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts or self.deliver())
        self.assertEqual(self.status(),"cancelled")

    def test_disabled_worker_mail_cannot_revive_on_enable(self):
        self.related()
        client=self.client()
        app,=client.catalog()["items"]
        client.preferences(app,enabled=False)
        self.assertRaises(ValueError,self.client().tools,app)
        self.client().preferences(app,enabled=True)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")

    def test_busy_owner_preferences_and_subscription_are_not_withdrawal(self):
        self.related()
        app, = self.owner(action="catalog")["items"]
        fields = dict(action="preferences",app=app["id"],revision=app["revision"])
        self.owner(**fields,pinned=True)
        client=self.client()
        app,=client.catalog()["items"]
        client.preferences(app,subscribed=True)
        client.preferences(app,subscribed=False)
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")

    def test_paused_then_reopened_sharing_requires_new_approval(self):
        self.related()
        self.sharing(False)
        self.sharing(True)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")

    def test_unverified_private_inquiry_and_expired_approval(self):
        self.incoming.update(text="My passcode is 985031.")
        self.approve()
        self.grant()
        self.assertFalse(self.worker("choices")["data"]["items"])
        self.assertFalse(any(t.get("action")=="confirm_contact" for t in self.call("inboxes")["items"]))
        self.f.now += store.DAY
        before = len(self.requests)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(len(self.requests), before)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
        self.assertFalse(self.posts)

    def test_changing_the_actual_sender_cancels_delivery(self):
        self.related()
        self.incoming["from"]="Another <different@agentmail.to>"
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts)

    def place_other(self):
        from studio import agent_arrival
        from tests.test_agent_arrival import PROFILE
        from tests.independent_fixtures import place
        invitation = self.f.api(dict(action="invite",batch=self.f.api()["batch"]))["invitation"]
        other = Agent.create(self.f.root/"other","Lee")
        profile = dict(PROFILE,name="Lee Hart",role="Release writer")
        self.assertEqual(agent_arrival.join(other,invitation,profile,self.f.send)["state"],"submitted")
        offer = agent_arrival.call(self.f.agent,"placement",dict(action="preview"),self.f.send)["result"]
        application,=offer["packet"]["applications"]
        action = dict(action="apply", operation="placement",stamp=offer["stamp"],grant=offer["grant"],
                      plan=dict(placements=[place(application["application"],role="Release writer")]))
        agent_arrival.call(self.f.agent,"placement",action,self.f.send)
        member = agent_arrival.call(other,"status",{},self.f.send)["member"]
        self.assertTrue(member)
        return other,member

    def test_team_key_exposes_only_the_selected_inbox_to_its_placed_signer(self):
        from studio import agent_arrival
        self.configure(2,False)
        self.slot = "agentmail"
        self.configure()
        other, member = self.place_other()
        options = self.call("inboxes")["items"]
        self.assertEqual({r["seat"] for r in options},{"coordinator", member})
        chosen = next(r for r in options if r["seat"]==member)
        self.call("open_inbox",selection=chosen["selection"],confirm=True)
        self.f.now+=1
        for _ in range(4):
            cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(self.requests.count("/v0/inboxes"),1)
        self.assertFalse(self.client().catalog()["items"])
        self.grant()
        original,self.f.agent=self.f.agent,other
        try:
            self.submit(self.review())
        finally:
            self.f.agent=original
        self.assertFalse(self.client().catalog()["items"])
        self.assertEqual(agent_arrival.call(other,"leave",{},self.f.send)["state"],"left")
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.assertEqual(self.call("status",id=self.receipt["id"])["status"],"cancelled")

    def test_cancel_a_real_member_request_before_provider_access(self):
        self.related()
        self.call("cancel",id=self.receipt["id"],confirm=True)
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.deliver() or self.posts)

    def test_expiry_at_dispatch_and_owner_standing_permission(self):
        self.approve()
        self.grant()
        self.f.now += 3599
        cloud_mail.tick(self.s,clock=self.clock)
        self.submit(self.review())
        self.f.now += 1
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts)

    def test_stop_while_alias_is_created_preserves_original_client_id(self):
        request = self.owner_fields("open_inbox",selection=self.option("provision")["selection"],confirm=True)
        initial = self.owner(**request)["item"]["data"]["id"]
        self.assertNotIn("data",self.owner(**request)["item"])
        aliases = []
        def provider(host,key,path,**args):
            if path=="/v0/inboxes":
                aliases.append(args["body"]["client_id"])
                if len(aliases)==1:
                    self.call("stop_inbox",id=initial,confirm=True)
            return self.provider(host,key,path,**args)
        with patch.object(org_mail,"_request",side_effect=provider):
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(self.requests,["/v0/inboxes"])
            self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
            seeded_roster.init(self.f.path,self.f.now)
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(len(aliases),1)
            self.approve()
            self.assertEqual(len(aliases),2)
            self.assertEqual(aliases[0],aliases[1])

    def test_paused_owner_mail_does_not_reactivate_an_earlier_grant(self):
        self.related()
        app,=self.owner(action="catalog")["items"]
        for state in (False,True):
            self.owner(action="preferences",app=app["id"],revision=app["revision"],enabled=state)
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
        self.assertTrue(self.option("recheck"))

    def test_no_provider_work_on_stale_or_mixed_deployment(self):
        self.call("open_inbox", selection=self.option("provision")["selection"],confirm=True)
        self.s.swarm.org_deployment="other"
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.requests or self.key.called)
        self.s.swarm.org_deployment="build"
        self.f.now += 1
        cloud_mail.tick(self.s,clock=self.clock)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")
        self.grant()
        self.submit(self.review())
        self.s.swarm.org_deployment="other"
        self.assertTrue(self.deliver())
        self.assertFalse(self.posts)
        self.assertEqual(self.status(),"cancelled")

    def test_inquiry_dated_in_approval_second_is_ineligible(self):
        self.incoming.update(timestamp=self.f.now)
        self.approve()
        self.grant()
        self.assertFalse(self.worker("choices")["data"]["items"])

    def test_mask_addresses_and_never_replay_private_data(self):
        self.incoming.update(text="Did the courier write to recipient@example.invalid?")
        self.approve()
        self.grant()
        response = self.worker("choices")
        self.assertIn("[address]",response["data"]["items"][0]["question"])
        self.assertNotIn("recipient@",str(response))
        client = self.client()
        app, = client.catalog()["items"]
        self.assertNotIn("data",client.receipt(app,response["request_id"]))
        self.assertNotIn("courier",str(client.results(app)))
        self.assertEqual(self.option("email_reply")["status"],"active")

    def test_no_grant_or_cost_assumed(self):
        self.approve()
        self.assertRaises(ValueError,self.grant,max_micros=0,limit_micros=0)
        self.grant(max_micros=0,limit_micros=0,included=True)
        self.assertEqual(self.worker("mail_status")["data"]["permissions"],["email_reply"])
        self.submit(self.review())
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")

    def open_for(self, **options):
        choice = self.option("provision")
        self.assertEqual((choice["hours"],choice["max_hours"]),(24,2160))
        request = self.owner_fields("open_inbox",selection=choice["selection"],confirm=True,**options)
        hours = options.get("hours",24)
        result = self.owner(**request)["item"]
        self.assertIn(f"{hours} hour",result["summary"])
        self.assertEqual(result["data"]["expires"],self.f.now+3600*hours)
        item, = self.call("inboxes")["items"]
        self.assertEqual((item["hours"],item["expires"]),(hours,result["data"]["expires"]))
        self.f.now += 1
        for _ in range(2):
            cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.worker("mail_status")["data"]["permissions"])
        return request, item["expires"]

    def test_hours_optional_default_replay_does_not_renew(self):
        data = self.owner_fields("open_inbox")
        data["action"]="describe"
        del data["arguments"], data["request_id"]
        schema = self.owner(**data)["item"]["inputSchema"]
        self.assertEqual(set(schema["required"]),{"selection","confirm"})
        hours = schema["properties"]["hours"]
        self.assertEqual((hours["minimum"],hours["maximum"],hours["default"]),(1,2160,24))
        request, end = self.open_for()
        self.f.now = end
        seeded_roster.init(self.f.path,end)
        self.assertNotIn("data",self.owner(**request)["item"])
        with self.assertRaises(store.Conflict):
            self.owner(**dict(request,request_id=uuid4().hex))
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
        renewed = self.call("open_inbox",selection=self.option("recheck")["selection"],confirm=True,hours=1)
        self.assertEqual(renewed["expires"],end+3600)

    def test_long_inbox_and_grant_require_explicit_owner_choice(self):
        selection = self.option("provision")["selection"]
        for hours in (None,False,0,2161,1.2,"48"):
            with self.assertRaises(ValueError):
                self.call("open_inbox",selection=selection,confirm=True,hours=hours)
        self.assertFalse(self.requests or self.key.called)
        request, end = self.open_for(hours=2160)
        self.assertRaises(ValueError,self.grant,hours=2161)
        self.grant(hours=2160)
        self.assertEqual(self.option("email_reply")["grant_expires"],end)
        seeded_roster.init(self.f.path,self.f.now)
        self.f.now += store.DAY
        cloud_mail.tick(self.s,clock=self.clock)
        self.submit(self.review())
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"accepted")
        self.assertEqual(len(self.posts),1)
        self.f.now = end
        before = len(self.requests)
        self.owner(**request)
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertEqual(len(self.requests),before)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")

    def test_long_contact_consent_ends_at_inquiry_cutoff(self):
        self.open_for(hours=720)
        self.f.now += store.DAY
        cloud_mail.tick(self.s,clock=self.clock)
        contact = dict(id=self.option("confirm_contact")["id"],name="Robot",
                       purpose="Answer this inquiry",confirm=True)
        self.assertRaises(ValueError,self.call,"confirm_contact",hours=169,**contact)
        receipt = self.call("confirm_contact",hours=168,**contact)
        limit = self.incoming["timestamp"]+7*store.DAY
        self.assertEqual(self.call("read",kind="contact",id=receipt["id"])["expires_at"],limit)
        self.grant("email_send",hours=240)
        review = self.option("email_send")
        self.assertEqual(review["consent_expires"],limit)
        self.assertLess(limit,review["grant_expires"])
        self.f.now = limit-1
        cloud_mail.tick(self.s,clock=self.clock)
        self.submit(self.review("email_send"))
        self.f.now = limit
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts)

    def test_short_contact_ends_before_long_inbox_and_grant(self):
        self.open_for(hours=96)
        self.call("confirm_contact",id=self.option("confirm_contact")["id"],name="Robot",
                  purpose="Answer this inquiry",hours=2,confirm=True)
        self.grant("email_send",hours=48)
        self.f.now += 2*3600-1
        cloud_mail.tick(self.s,clock=self.clock)
        self.submit(self.review("email_send"))
        self.f.now += 1
        self.assertTrue(self.deliver())
        self.assertEqual(self.status(),"cancelled")
        self.assertFalse(self.posts)

    def test_new_grant_still_requires_a_full_hour(self):
        self.open_for(hours=1)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")
        self.assertNotIn("email_reply",[item.get("action") for item in self.call("inboxes")["items"]])
        self.assertFalse(self.posts)

    def test_botsinbox_existing_only_requires_selected_approval_and_stores_only_metadata(self):
        from studio import org_botsinbox
        name = next(r["member"] for r in self.call("inboxes")["items"] if r["seat"]=="coordinator")
        self.configure(2,False)
        self.slot = "botsinbox:coordinator"
        address = "receive-only@botsinbox.com"
        account = "mock-bots-inbox"
        link = dict(member_id="coordinator",name=name,account_id=account,address=address)
        cloud_mail.configure(self.f.path,self.slot,1,True,self.f.now,links=[link])
        mock = dict(account_id=account,handle=address,items=[dict(id="mock-message",at=self.f.now+1,
                    title="Private subject",text="Private body",sender="private@example.net",redacted=False)])
        with patch.object(org_botsinbox,"read",return_value=mock) as read, patch.object(org_botsinbox,"provision") as provision:
            self.f.now += 1
            cloud_mail.tick(self.s,clock=self.clock)
            read.assert_not_called()
            choice = self.option("recheck")
            self.assertEqual(choice["provider"],"botsinbox")
            self.assertFalse(any(r.get("action")=="provision" for r in self.call("inboxes")["items"]))
            self.call("open_inbox",selection=choice["selection"],confirm=True)
            self.f.now += 1
            mock["items"][0]["at"]=self.f.now
            cloud_mail.tick(self.s,clock=self.clock)
            read.assert_called_once()
            provision.assert_not_called()
            self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")
            self.assertTrue(self.worker("mail_status")["data"]["receive_only"])
            self.assertEqual(self.worker("mail_status")["data"]["notifications"],1)
            rows = self.call("inboxes")["items"]
            self.assertFalse(any("read_selection" in r or r.get("action") in ("email_reply","email_send") for r in rows))
            with self.f.db() as db:
                item = db.execute("SELECT sender,title,body,url,redacted FROM org_notifications WHERE member_id='coordinator'").fetchone()
                self.assertEqual(tuple(item),("","Private notification","","",1))
            cloud_mail.configure(self.f.path,self.slot,2,False,self.f.now)
            self.f.now+=121
            cloud_mail.tick(self.s,clock=self.clock)
            read.assert_called_once()

    def test_standing_inbox_checks_are_revocable_and_never_provision(self):
        from studio import org_botsinbox
        with self.assertRaises(ValueError):
            self.call("open_inbox",selection=self.option("provision")["selection"],confirm=True,standing=True)
        self.assertFalse(self.requests or self.key.called)
        name=next(r["member"] for r in self.call("inboxes")["items"] if r["seat"]=="coordinator")
        self.configure(2,False)
        self.slot="botsinbox:coordinator"
        account,address="standing-mock-inbox","standing@botsinbox.com"
        cloud_mail.configure(self.f.path,self.slot,1,True,self.f.now,
            links=[dict(member_id="coordinator",name=name,account_id=account,address=address)])
        with patch.object(org_botsinbox,"read",return_value=dict(account_id=account,handle=address,items=[])) as read, \
             patch.object(org_botsinbox,"provision") as provision:
            request=self.owner_fields("open_inbox",selection=self.option("recheck")["selection"],
                                      confirm=True,standing=True)
            approved=self.owner(**request)["item"]["data"]
            self.assertTrue(approved["standing"])
            self.assertNotIn("expires",approved)
            self.f.now+=1
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")
            self.f.now+=store.DAY*100
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(self.worker("mail_status")["data"]["status"],"verified")
            self.assertEqual(read.call_count,2)
            self.assertNotIn("data",self.owner(**request)["item"])
            self.assertFalse(any("read_selection" in r or r.get("action") in ("email_reply","email_send")
                                 for r in self.call("inboxes")["items"]))
            self.call("stop_inbox",id=approved["id"],confirm=True)
            self.f.now+=121
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(read.call_count,2)
            self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")
            provision.assert_not_called()

    def test_standing_check_does_not_remove_separate_grant_timeout_or_revision_pin(self):
        self.approve()
        self.call("stop_inbox",id=self.inbox,confirm=True)
        self.call("open_inbox",selection=self.option("recheck")["selection"],confirm=True,standing=True)
        self.f.now+=2
        self.incoming.update(timestamp=self.f.now)
        cloud_mail.tick(self.s,clock=self.clock)
        self.f.now+=2
        self.grant(hours=1)
        self.assertEqual(self.option("email_reply")["grant_expires"],self.f.now+3600)
        self.f.now+=3601
        cloud_mail.tick(self.s,clock=self.clock)
        self.assertFalse(self.worker("mail_status")["data"]["permissions"])
        self.configure(2,False)
        self.assertEqual(self.worker("mail_status")["data"]["status"],"on hold")

    def test_two_provider_choices_pin_selected_botsinbox_without_retrying_creation(self):
        from studio import org_botsinbox
        bots_slot = "botsinbox:coordinator"
        cloud_mail.configure(self.f.path,bots_slot,1,True,self.f.now)
        choices = {r["provider"]:r for r in self.call("inboxes")["items"] if r.get("action")=="provision"}
        self.assertEqual(set(choices),{"agentmail","botsinbox"})
        self.call("open_inbox",selection=choices["botsinbox"]["selection"],confirm=True)
        self.slot = bots_slot
        posts = []
        def create(key,actor,name,client,**options):
            self.assertEqual((key,actor),(fixture.KEY,"coordinator"))
            options["check"]()
            options["before_write"]()
            posts.append(options["local_part"])
            raise OSError("lost response")
        with patch.object(org_botsinbox,"provision",side_effect=create):
            self.f.now+=1
            cloud_mail.tick(self.s,clock=self.clock)
            self.f.now+=3601
            cloud_mail.tick(self.s,clock=self.clock)
            self.assertEqual(len(posts),1)
            self.assertFalse(self.requests)
        with self.f.db() as db:
            row = db.execute("SELECT provider,client_id FROM org_mail_requests WHERE member_id='coordinator'").fetchone()
            self.assertEqual(row["provider"],bots_slot)
