"""Offline owner approvals with real encrypted inventory and synthetic identity."""
import hashlib
import hmac
import json
import os
from threading import Event
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud, cloud_meet_host as meet, cloud_operator_live, cloud_resources as vault
from studio import cloud_servers, cloud_vault, org_store
from tests.independent_fixtures import ROOT
from tests.native_pg_fixture import native_workspace


class OperatorMeet(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("Offline only")))
        self.enterContext(patch.dict(os.environ, STUDIO_OPERATOR_MEET="1", STUDIO_LIVE_OPERATOR="synthetic"))
        workspace=self.enterContext(native_workspace())
        self.pool=p=workspace.pool
        with p.connection() as pg:
            self.clock=pg.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint").fetchone()[0]
        self.enterContext(patch.object(meet, "time", Item(time=lambda:self.clock)))
        self.settings = cloud_operator_live._settings
        self.operator = self.enterContext(patch.object(cloud_operator_live, "_settings",
            return_value=("f"*64,"a"*64,"example.invalid","test-user","host-pin","test-key")))
        self.owner = Item(role="owner")
        self.auth = Mock(return_value=self.owner)
        self.session = "session"
        def confirm(token,expected,pg,*,fresh=True):
            from psycopg.pq import TransactionStatus
            self.assertIs(self.pool.local.connection,pg)
            self.assertFalse(pg.autocommit)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            return token==self.session and self.auth(token,fresh=fresh)==expected
        self.config = Item(deployment="release-one", google_id="account", owner="owner@example.invalid",
                           encryption=ROOT)
        self.service = Item(config=self.config, calendar_reader=Item(reader="calendar", provider="provider"),
                            swarm=Item(db_path=workspace),
                            pool=p, identity=Item(validate=self.auth,confirm_owner_commit=confirm))

    def handle(self, data=None):
        return cloud.Service.handle(self.service, "meet-host" if data is None else "set-meet-host",
                                    data or {}, self.session, "", "")

    def choose(self, slot="operator"):
        view = json.loads(self.handle().body)
        row, = (r for r in view["options"] if r["slot"]==slot)
        return dict(action="auto", revision=view["revision"], slot=slot, proof=row["proof"])

    def connect(self, slot="operator"):
        chosen = self.choose(slot)
        self.assertEqual(json.loads(self.handle(chosen).body)["state"], "waiting")
        return meet.current(self.service)

    def row(self,sql):
        with self.pool.connection() as pg:
            return pg.execute(sql).fetchone()

    def calendar(self):
        return self.row("SELECT deployment,ok FROM studio_calendar_check")

    def pair(self, label="Faucet"):
        profile = dict(label=label, private="synthetic-only", host="server.invalid", username="tester",
                       unit="", fingerprint="synthetic-pin", host_key="pin", jobs=False)
        with vault._database(self.service) as (pg, cipher):
            nonce, sealed = vault._seal(cipher, "server-1111111111111111", 1, 100, org_store.compact(profile).encode())
            pg.execute("INSERT INTO studio_resources(slot,revision,updated_at,nonce,sealed) VALUES('server-1111111111111111',1,100,%s,%s)",
                       (nonce, sealed))

    def test_flag_is_not_consent_and_enrollment_is_not_server_access(self):
        view = json.loads(self.handle().body)
        self.assertEqual(set(view), {"revision","slot","options","state","reader","seen"})
        self.assertEqual((view["state"], view["slot"], view["revision"]), ("off","",0))
        option, = view["options"]
        self.assertEqual(option, dict(slot="operator", label="Agent operator", proof=self.choose()["proof"]))
        self.assertIsNone(meet.current(self.service))
        self.assertFalse(cloud_servers.server("operator"))
        with patch.object(vault,"_open",side_effect=AssertionError), patch.object(vault,"_locked",side_effect=AssertionError):
            binding, info = self.connect()
            self.assertEqual(info, dict(operator=True, route="a"*64))
            self.assertNotEqual(binding,option["proof"])
            meet.observed(self.service, binding, "connected")
            public = self.handle().body.decode()
        self.assertEqual(self.calendar(), ("release-one",1))
        self.assertFalse(self.row("SELECT 1 FROM studio_resources WHERE slot='operator'"))
        persisted = self.row("SELECT * FROM studio_meet_host")
        for private in (*self.operator.return_value, binding):
            self.assertNotIn(private,public)
        self.assertNotIn(info["route"],str(persisted))

    def test_missing_flag_bad_route_or_missing_reader_never_offers_or_accepts(self):
        proposed = self.choose()
        for value in ("","true","0"):
            with patch.dict(os.environ, STUDIO_OPERATOR_MEET=value):
                self.assertFalse(meet.status(self.service)["options"])
                self.assertRaises(cloud_vault.Conflict, self.handle, proposed)
        with patch.dict(os.environ, STUDIO_LIVE_OPERATOR=""):
            self.assertFalse(meet.status(self.service)["options"])
        with patch.object(self.service, "calendar_reader", None):
            self.assertFalse(meet.status(self.service)["options"])
            self.assertRaises(cloud_vault.Conflict, self.handle, proposed)
        self.operator.side_effect = ValueError("invalid")
        self.assertFalse(meet.status(self.service)["options"])
        self.assertRaises(cloud_vault.Conflict, self.handle, proposed)
        self.assertIsNone(meet.current(self.service))

    def test_owner_and_fresh_confirmation_at_commit(self):
        proposed = self.choose()
        for user,status in ((None,401),(Item(role="viewer"),403)):
            self.auth.return_value = user
            self.assertEqual(self.handle().status_code, status)
            self.assertEqual(self.handle(proposed).status_code, status)
        self.auth.side_effect = [self.owner,self.owner,None]
        self.assertEqual(self.handle(proposed).status_code,428)
        self.assertIsNone(meet.current(self.service))

    def _current_owner_session(self,identity,*,stale=False):
        now=self.clock
        with patch.object(identity,"_claims",return_value=(self.config.owner,"synthetic-owner",now,now+3600)):
            self.session,user=identity.login("fixture",identity.nonce())
        if stale:
            with self.pool.connection() as pg:
                pg.execute("UPDATE studio_auth_sessions SET fresh_until=0")
            self.assertIsNone(identity.validate(self.session,fresh=True))
            self.assertIsNotNone(identity.validate(self.session))
        return user

    def _owner_final_binding(self,*,disabling):
        from concurrent.futures import ThreadPoolExecutor
        from psycopg.pq import TransactionStatus
        from studio import cloud_identity

        self.config.google_id="fixture.apps.googleusercontent.com"
        identity=cloud_identity.Identity(self.config.google_id,self.config.owner,[],pool=self.pool,
                                        clock=lambda:self.clock)
        self.service.identity=identity
        self._current_owner_session(identity)
        if disabling:
            binding,_=self.connect()
            meet.observed(self.service,binding,"connected")
            self._current_owner_session(identity,stale=True)
            data=dict(action="disable",revision=1)
        else:
            data=self.choose()

        token=self.session
        def saved():
            return (self.row("SELECT * FROM studio_meet_host WHERE id=1"),
                    self.row("SELECT * FROM studio_calendar_check WHERE id=1"))
        before=saved()
        current=meet.current(self.service)
        original=meet._view
        observed=[]
        def revoke_after_view(service,pg,cipher):
            result=original(service,pg,cipher)
            self.assertIs(self.pool.local.connection,pg)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            self.assertFalse(pg.autocommit)
            host=pg.execute("SELECT * FROM studio_meet_host WHERE id=1").fetchone()
            calendar=pg.execute("SELECT * FROM studio_calendar_check WHERE id=1").fetchone()
            self.assertEqual((result["revision"],result["slot"]),
                             (data["revision"]+1,"" if disabling else "operator"))
            self.assertEqual(host[1],data["revision"]+1)
            if disabling:
                self.assertFalse(calendar[-1])
            observed.append((host,calendar))
            with ThreadPoolExecutor(1) as worker:
                worker.submit(identity.logout,token).result(timeout=5)
            self.assertIsNone(identity.validate(token))
            return result

        with patch.object(meet,"_view",side_effect=revoke_after_view):
            reply=self.handle(data)
        self.assertEqual(len(observed),1)
        self.assertIsNone(identity.validate(token))
        if reply.status_code==200:
            self.assertEqual(saved(),observed[0])
            self.assertNotEqual(saved(),before)
            self.fail("Meet host binding committed after the exact owner session was revoked.")
        self.assertEqual(reply.status_code,428,reply.body)
        self.assertEqual(saved(),before)
        self.assertEqual(meet.current(self.service),current)
        self._current_owner_session(identity,stale=disabling)
        result=json.loads(self.handle(data).body)
        self.assertEqual((result["revision"],result["slot"]),
                         (data["revision"]+1,"" if disabling else "operator"))
        self.assertEqual(meet.current(self.service) is None,disabling)

    def test_owner_auto_cannot_commit_after_final_session_read(self):
        self._owner_final_binding(disabling=False)

    def test_owner_disable_cannot_commit_after_final_session_read(self):
        self._owner_final_binding(disabling=True)

    def test_preview_is_exact_and_no_api_route_override(self):
        proposed = self.choose()
        self.assertRaises(ValueError,self.handle,dict(proposed,host="another.invalid"))
        self.assertRaises(cloud_vault.Conflict,self.handle,dict(proposed,proof="wrong"))
        for obj,attr in ((self.service.swarm.db_path,"record_namespace"), (self.config,"owner"),
                         (self.config,"google_id"), (self.config,"deployment"),
                         (self.service.calendar_reader,"reader"), (self.service.calendar_reader,"provider")):
            with patch.object(obj, attr, "changed"):
                self.assertRaises(cloud_vault.Conflict,self.handle,proposed)
        self.operator.return_value=("f"*64,"b"*64)
        self.assertRaises(cloud_vault.Conflict,self.handle,proposed)
        self.assertIsNone(meet.current(self.service))

    def test_same_display_label_cannot_hide_the_choice_of_transport(self):
        self.pair("Agent operator")
        view = meet.status(self.service)
        self.assertEqual([row["label"] for row in view["options"]],
                         ["Agent operator · Paired server","Agent operator"])
        with patch.dict(os.environ,STUDIO_OPERATOR_MEET=""):
            self.assertEqual(meet.status(self.service)["options"][0]["label"],"Agent operator")

    def test_operator_rotation_while_confirming_aborts(self):
        def rotate():
            self.operator.return_value=("f"*64,"b"*64)
            return True
        with self.assertRaises(cloud_vault.Conflict):
            meet.change(self.service,self.choose(),authorize=rotate)
        self.assertEqual(meet.status(self.service)["revision"],0)

    def test_real_route_binds_both_key_fingerprints_without_network(self):
        from studio import cloud_ssh
        ssh = cloud_ssh._library()
        key = lambda:ssh.generate_private_key("ssh-ed25519")
        self.enterContext(patch.object(cloud_operator_live, "_settings", self.settings))
        self.addCleanup(self.settings.cache_clear)
        config = dict(host="8.8.8.8", username="voice", operator="f"*64,
                      host_key=key().export_public_key().decode(), private=key().export_private_key().decode())
        with patch.dict(os.environ, STUDIO_LIVE_OPERATOR=json.dumps(config)):
            _, info = self.connect()
            self.assertEqual(info,dict(operator=True,route=cloud_operator_live.route()))
            for field, value in (("host_key",key().export_public_key().decode()),
                                 ("private",key().export_private_key().decode()),
                                 ("operator","e"*64), ("username","another"), ("host","8.8.4.4")):
                with patch.dict(os.environ, STUDIO_LIVE_OPERATOR=json.dumps(dict(config,**{field:value}))):
                    self.assertIsNone(meet.current(self.service))
                    self.assertEqual(meet.status(self.service)["state"],"changed")
            self.assertEqual(meet.current(self.service)[1],info)

    def test_disconnect_and_reselect_never_accept_old_attempt(self):
        first = self.choose()
        original,_ = self.connect()
        self.assertRaises(cloud_vault.Conflict,self.handle,first)
        self.assertRaises(cloud_vault.Conflict,self.handle,self.choose())
        with patch.dict(os.environ, STUDIO_OPERATOR_MEET=""):
            self.assertIsNone(meet.current(self.service))
            self.assertEqual(meet.status(self.service)["state"],"changed")
            self.assertEqual(self.handle(dict(action="disable",revision=1)).status_code,200)
            self.assertEqual(self.calendar(),(meet.MEET_DISCONNECTED,0))
        self.assertRaises(cloud_vault.Conflict,self.handle,first)
        new,_ = self.connect()
        self.assertNotEqual(original,new)
        meet.observed(self.service, original, "connected")
        self.assertEqual(meet.status(self.service)["state"],"waiting")
        meet.observed(self.service, new, "connected")
        self.assertEqual(meet.status(self.service)["state"],"connected")

    def test_approved_restarts_require_a_fresh_check_on_the_new_release(self):
        binding,info = self.connect()
        meet.observed(self.service,binding,"connected",attempt="old")
        self.config.deployment="release-two"
        self.assertEqual(meet.current(self.service),(binding,info))
        self.assertEqual(meet.status(self.service)["state"],"waiting")
        meet.observed(self.service,binding,"connected",attempt="new")
        meet.observed(self.service,binding,"stopped",attempt="old")
        stale = Event()
        stale.set()
        meet.observed(self.service,binding,"calendar",attempt="old",released=stale)
        self.assertEqual(meet.status(self.service)["state"],"connected")
        self.assertEqual(self.calendar(),("release-two",1))
        seen,=self.row("SELECT floor(extract(epoch FROM seen))::bigint FROM studio_meet_host")
        self.clock=seen+60
        self.assertEqual(meet.status(self.service)["state"],"waiting")

    def test_route_replacement_or_reader_change_holds_without_fallback(self):
        self.pair()
        binding,_ = self.connect()
        with patch.object(self.service.calendar_reader,"reader","other"):
            self.assertIsNone(meet.current(self.service))
        self.operator.return_value=("f"*64,"b"*64)
        self.assertEqual(meet.status(self.service)["state"],"changed")
        self.assertIsNone(meet.current(self.service))
        meet.observed(self.service,binding,"connected")
        self.assertEqual(self.calendar(),(meet.MEET_DISCONNECTED,0))
        self.assertRaises(cloud_vault.Conflict,self.handle,self.choose("server-1111111111111111"))

    def test_encrypted_server_proofs_and_active_bindings_remain_compatible(self):
        self.pair()
        first = self.choose("server-1111111111111111")
        self.assertRaises(cloud_vault.Conflict,self.handle,dict(first,slot="operator"))
        self.assertRaises(cloud_vault.Conflict,self.handle,dict(self.choose(),slot="server-1111111111111111"))
        binding,settings = self.connect("server-1111111111111111")
        self.assertEqual(settings["private"],"synthetic-only")
        sealed, = self.row("SELECT sealed FROM studio_resources WHERE slot='server-1111111111111111'")
        for rev,suffix,actual in [(0,["preview","release-one"],first["proof"]), (1,["automatic"],binding)]:
            fields = [self.service.swarm.db_path.record_namespace,self.config.owner,"account","calendar","provider",rev,"server-1111111111111111",1,
                      hashlib.sha256(sealed).hexdigest(),suffix]
            self.assertEqual(actual,hmac.new(cloud_vault._material(ROOT),
                b"studio/meet-host/v1/"+org_store.compact(fields).encode(),"sha256").hexdigest())
        with patch.dict(os.environ,STUDIO_OPERATOR_MEET=""):
            self.operator.reset_mock()
            meet.observed(self.service,binding,"connected")
            self.assertEqual(meet.current(self.service),(binding,settings))
            view=meet.status(self.service)
            self.assertEqual([row["slot"] for row in view["options"]],["server-1111111111111111"])
            self.assertEqual(view["state"],"connected")
            self.operator.assert_not_called()
