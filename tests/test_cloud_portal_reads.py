"""Actual native PostgreSQL portal snapshots, current sessions and pool boundaries."""
from contextlib import contextmanager, nullcontext
import json
from threading import local
from unittest import TestCase
from unittest.mock import call, patch

from tests import test_cloud_portal_stream as portal
from tests.native_pg_fixture import reopen_workspace
from studio import cloud, cloud_identity, org_store, pg_org, pg_store


class PortalReads(TestCase):
    def setUp(self):
        self.web=web=portal.Stream()
        self.addCleanup(web.doCleanups)
        web.setUp()
        self.service=service=web.service
        self.path=service.swarm.db_path
        self.pool=service.pool
        self.auth=service.identity=cloud_identity.Identity("test.apps.googleusercontent.com",web.user.email,
            ["viewer@example.invalid"],pool=self.pool,clock=lambda:web.user.expires_at-900)
        with self.pool.connection() as pg:
            schema,=pg.execute("SELECT current_schema()").fetchone()
        self.revocations=pg_store.Pool(self.pool.fixture_dsn,schema=schema,shared=True)
        self.addCleanup(self.revocations.close)
        self.session(web.user)
        self.budget(0)
        self.checkouts=[]
        self.modes=[]
        self.read_modes=[]
        self.trace=local()
        self.revoke_on_read=False
        self.raw_open=self.pool._connections.connection
        self.enterContext(patch.object(self.pool._connections,"connection",self.checkout))
        execute=pg_org.Database.execute
        def observed(db,query,params=None):
            record=getattr(self.trace,"record",None)
            if record is not None and db._pg is self.trace.pg and "shared" not in record:
                record.append("shared")
                mode=db._pg.execute("SHOW transaction_read_only").fetchone()[0]
                isolation=db._pg.execute("SHOW transaction_isolation").fetchone()[0]
                self.read_modes.append((mode,isolation))
                if self.revoke_on_read:
                    self.revoke_on_read=False
                    self.session(None)
            return execute(db,query,params)
        self.enterContext(patch.object(pg_org.Database,"execute",observed))

    @contextmanager
    def checkout(self,*args,**kwargs):
        # Observe the actual connection lease and native queries; no synthetic
        # storage transport or fabricated projection result.
        with self.raw_open(*args,**kwargs) as pg:
            record=[]
            self.checkouts.append(record)
            prior=(getattr(self.trace,"record",None),getattr(self.trace,"pg",None))
            self.trace.record,self.trace.pg=record,pg
            execute=pg.execute
            def observed(query,*args,**kwargs):
                if isinstance(query,str):
                    if "FROM studio_auth_sessions" in query:
                        record.append("auth")
                        self.modes.append(pg.autocommit)
                    elif "studio_media" in query and "media" not in record:
                        record.append("media")
                    elif "FROM studio_calendar_check" in query:
                        record.append("calendar")
                    elif "FROM studio_presence_workers" in query:
                        record.append("presence")
                    self.assertNotIn("studio_block",query)
                return execute(query,*args,**kwargs)
            try:
                with patch.object(pg,"execute",side_effect=observed):
                    yield pg
            finally:
                self.trace.record,self.trace.pg=prior

    def session(self,user):
        # Separate actual connection: revocation cannot join the read-only
        # portal snapshot even when triggered halfway through a projection.
        with self.revocations.connection() as pg:
            pg.execute("DELETE FROM studio_auth_sessions WHERE token=%s",(cloud_identity._key(portal.TOKEN),))
            if user:
                address=cloud_identity._digest(user.email)
                pg.execute("INSERT INTO studio_auth_accounts(address,subject) VALUES(%s,%s) ON CONFLICT(address) DO NOTHING",
                           (address,cloud_identity._digest("fixture:"+user.email)))
                pg.execute("""INSERT INTO studio_auth_sessions(token,scope,address,expires_at,fresh_until)
                    VALUES(%s,%s,%s,%s,%s)""",(cloud_identity._key(portal.TOKEN),self.auth._scope,address,
                    user.expires_at,user.fresh_until))

    def budget(self,value):
        with org_store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET budget=%s",(value,))

    def get(self,op,**query):
        return self.web.client.get("/api/studio",params=dict(op=op,**query),headers=self.web.http)

    def snapshot(self):
        result=self.service.handle("snapshot",{},portal.TOKEN,None,"")
        self.assertEqual(result.status_code,200)
        return json.loads(result.body)["usage"]["budget"]

    def test_warm_projections_use_one_current_native_snapshot_and_optional_voice_separately(self):
        self.assertFalse(cloud._PROJECTIONS & cloud.WRITES)
        self.assertEqual(self.snapshot(),0)
        self.assertEqual(self.checkouts,[["auth","shared"]])
        for op in ("messages","snapshot","conversations","worklog","briefing","inbox","knowledge"):
            with self.subTest(op=op):
                self.checkouts.clear()
                self.read_modes.clear()
                reply=self.get(op,**({"member":"coordinator"} if op=="messages" else {}))
                self.assertEqual(reply.status_code,200,reply.text)
                self.assertEqual(self.checkouts[0],["auth","shared"])
                self.assertTrue(all("auth" not in checkout for checkout in self.checkouts[1:]))
                if op!="messages":
                    self.assertEqual(len(self.checkouts),1)
                self.assertTrue(self.read_modes)
                self.assertTrue(all(mode==( "on","repeatable read") for mode in self.read_modes))

    def test_cold_and_changed_native_rows_are_visible_without_a_shared_image(self):
        self.assertEqual(self.snapshot(),0)
        revision=self.path.revision()
        for value in (13,28):
            self.budget(value)
            self.assertEqual(self.path.revision(),revision+1)
            revision+=1
            self.assertEqual(self.snapshot(),value)
            self.assertEqual(self.snapshot(),value)
            cold=reopen_workspace(self,self.path)
            with org_store.database(cold) as db:
                self.assertEqual(db.execute("SELECT budget FROM org_control").fetchone()[0],value)
                self.assertFalse(db.table_exists("studio_block"))

    def test_enclosing_edit_rollback_cannot_publish_an_uncommitted_revision(self):
        self.assertEqual(self.snapshot(),0)
        revision=self.path.revision()
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with self.pool.connection():
                self.budget(83)
                self.assertEqual(self.snapshot(),83)
                self.assertEqual(self.path.revision(),revision)
                raise RuntimeError("rollback")
        self.assertEqual(self.snapshot(),0)
        self.assertEqual(self.path.revision(),revision)
        self.budget(14)
        self.assertEqual(self.snapshot(),14)
        self.assertEqual(self.path.revision(),revision+1)

    def test_projection_cannot_write_or_leave_a_stale_scope(self):
        with self.assertRaisesRegex(RuntimeError,"Overlapping shared workspace edits"):
            with self.pool.portal_read(),self.path.org_database(write=True):
                self.fail("Unexpected mutation")
        self.assertFalse(vars(self.pool.local))
        self.assertEqual(self.snapshot(),0)
        self.assertFalse(vars(self.pool.local))
        def check(*args):
            # The read scope has ended. A message has its own transaction
            # through the final owner check, including nested store calls.
            self.assertNotIn("portal_read", vars(self.pool.local))
            outer = self.pool.local.connection
            with self.pool.connection() as pg:
                self.assertIs(pg, outer)
                self.assertEqual(pg.execute("SHOW transaction_read_only").fetchone()[0], "off")
            return cloud.response({})
        with patch.object(self.service,"owner_action",side_effect=check) as invoke:
            result = self.service.handle("message",{},portal.TOKEN,None,"")
            self.assertEqual(result.status_code, 200)
            invoke.assert_called_once()
        self.assertFalse(vars(self.pool.local))

    def test_workspace_releases_before_optional_actor_voice_check(self):
        for unavailable in (None,False,True):
            for relay_available in (True,False):
                with self.subTest(unavailable=unavailable,relay_available=relay_available):
                    def media(*args,**kwargs):
                        self.assertFalse(vars(self.pool.local))
                        if unavailable is kwargs.get("meeting",False):
                            raise ValueError("Route unavailable.")
                        return None
                    def relay():
                        self.assertFalse(vars(self.pool.local))
                        return relay_available
                    with patch("studio.org_voice_access.funding",return_value="operator"), \
                            patch("studio.cloud_voice.media_for",side_effect=media) as lookup, \
                            patch("studio.cloud_ice.available",side_effect=relay):
                        reply=self.get("messages",member="coordinator")
                    self.assertEqual(reply.status_code,200)
                    history=reply.json()
                    available=unavailable is not False and relay_available
                    self.assertIn("items",history)
                    self.assertEqual(history["voice"],available)
                    self.assertEqual(history["meet_voice"],unavailable is not True)
                    self.assertTrue(history["private_transcript"])
                    if available:
                        self.assertEqual(history["voice_transport"],"worker_relay")
                    else:
                        self.assertNotIn("voice_transport",history)
                        self.assertEqual(history["voice_provider"],"unavailable")
                    self.assertEqual(lookup.call_args_list,[
                        call(self.service,"coordinator"),call(self.service,"coordinator",meeting=True)])
                    self.service.vault.metadata.assert_not_called()

    def test_settings_reads_fresh_status_after_releasing_workspace(self):
        self.service.config.deployment="fixture"
        for age in (5,15):
            with self.revocations.connection() as pg:
                stamp,=pg.execute("SELECT floor(extract(epoch FROM clock_timestamp()))::bigint-%s",(age,)).fetchone()
                pg.execute("""INSERT INTO studio_calendar_check VALUES(1,to_timestamp(%s),%s,true)
                    ON CONFLICT(id) DO UPDATE SET seen=excluded.seen,deployment=excluded.deployment,ok=excluded.ok""",
                    (stamp,"fixture"))
                pg.execute("""INSERT INTO studio_presence_workers VALUES(%s,%s,%s,to_timestamp(%s))
                    ON CONFLICT(deployment,model,capacity) DO UPDATE SET seen=excluded.seen""",
                    ("fixture",self.service.config.model,self.service.config.workers,stamp))
            self.checkouts.clear()
            reply=self.get("settings")
            self.assertEqual(reply.status_code,200,reply.text)
            self.assertEqual(reply.json()["calendar"],{"seen":stamp,"state":"checked"})
            self.assertEqual(reply.json()["last_seen"],stamp)
            self.assertTrue(reply.json()["worker_online"])
            self.assertTrue(reply.json()["independent"])
            self.assertNotIn("key",reply.json())
            self.assertNotIn("routes",reply.json())
            self.service.vault.read.assert_not_called()
            self.assertEqual(self.checkouts,[["auth","shared"],["media","calendar","presence"]])

    def test_session_missing_or_viewer_cannot_open_owner_messages(self):
        for token in (None,"","malformed"):
            self.assertEqual(self.service.handle("messages",{},token,None,"coordinator").status_code,401)
            self.assertFalse(vars(self.pool.local))
        self.assertEqual(self.checkouts,[])
        self.session(cloud_identity.Principal("viewer@example.invalid","viewer",self.web.user.expires_at,0))
        self.assertEqual(self.get("messages",member="coordinator").status_code,403)
        self.session(None)
        self.assertEqual(self.get("messages",member="coordinator").status_code,401)
        self.assertEqual(self.checkouts,[["auth"],["auth"]])

    def test_owner_attachment_reads_recheck_exact_session_after_projection(self):
        for op in ("media","thread_files"):
            with self.subTest(op=op):
                self.session(self.web.user)
                original=cloud.response({"private":"Synthetic attachment result"})
                def project(*args):
                    with org_store.database(self.path) as db:
                        self.assertTrue(db.execute("SELECT 1 FROM org_members WHERE id='coordinator'").fetchone())
                    return original
                with patch.object(self.service,"owner_action",side_effect=project):
                    self.assertIs(self.service.handle(op,{},portal.TOKEN,None,""),original)
                def revoked(*args):
                    result=project(*args)
                    self.session(None)
                    return result
                with patch.object(self.service,"owner_action",side_effect=revoked):
                    result=self.service.handle(op,{},portal.TOKEN,None,"")
                self.assertEqual(result.status_code,401)
                self.assertNotIn(b"Synthetic attachment result",result.body)

    def test_socket_retains_before_and_after_checks_including_mid_read_logout(self):
        with self.web.ready() as ws:
            self.checkouts.clear()
            self.modes.clear()
            self.assertEqual(self.web.request(ws,1,"messages",member="coordinator")["items"],[])
            self.assertEqual(self.checkouts[0],["auth"])
            self.assertEqual(self.checkouts[1],["auth","shared"])
            self.assertEqual(self.checkouts[-1],["auth"])
            self.assertEqual(self.modes,[True,False,True])
            self.revoke_on_read=True
            ws.send_json(portal.frame(2,"messages",member="coordinator"))
            self.web.close_code(ws,4401)
            self.assertEqual(self.checkouts[-1],["auth"])
            self.assertFalse(self.revoke_on_read)
        with self.pool.connection() as pg:
            self.assertFalse(pg.autocommit)

    def test_only_independent_session_reads_change_mode_even_after_failure(self):
        self.assertEqual(self.auth.validate(portal.TOKEN),self.web.user)
        with self.pool.connection() as pg:
            self.assertEqual(self.auth.validate(portal.TOKEN),self.web.user)
            self.assertFalse(pg.autocommit)
        self.assertEqual(self.modes,[True,False])
        with patch.object(self.auth,"_session",side_effect=OSError("lost read")):
            with self.assertRaises(cloud_identity.Unavailable):
                self.auth.validate(portal.TOKEN)
        with self.pool.connection() as pg:
            self.assertFalse(pg.autocommit)
        self.assertEqual(self.snapshot(),0)

    def test_mode_restoration_failure_discards_connection(self):
        with self.raw_open() as pg:
            mode=type(pg).autocommit
            def restore(connection,value):
                if connection is pg and value is False:
                    raise OSError("lost connection")
                mode.fset(connection,value)
            with patch.object(type(pg),"autocommit",property(mode.fget,restore)), \
                    patch.object(self.pool._connections,"connection",return_value=nullcontext(pg)), \
                    patch.object(pg,"close",wraps=pg.close) as close:
                with self.assertRaisesRegex(OSError,"lost connection"):
                    with self.pool.session_read():
                        self.assertTrue(pg.autocommit)
                close.assert_called_once_with()
            self.assertTrue(pg.closed)
        with self.pool.connection() as replacement:
            self.assertFalse(replacement.closed)
            self.assertFalse(replacement.autocommit)
