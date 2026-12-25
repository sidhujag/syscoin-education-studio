"""Exercise real session checks and workspace reads with a synthetic Postgres transport."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import sqlite3
from threading import Lock, local
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, call, patch
import zlib

from tests import test_cloud_portal_stream as portal
from studio import cloud, cloud_identity, pg_store, pg_workspace
from tests import seeded_roster


class Blocks:
    """A header, changed blocks and one revocable test session. Count outer checkouts."""

    autocommit = False
    closed = False

    def __init__(self, user):
        self.user = user
        self.checkouts = []
        self.modes = []
        self.images = {0:b""}
        self.revision = 1
        self.images[1] = seeded_roster.image(None, founder_only=True)
        self.since = []
        self.revoke_on_read = False
        self.status = None

    def budget(self, revision, value):
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(self.images[1])
            db.execute("UPDATE org_control SET budget=?", (value,))
            db.commit()
            self.images[revision] = db.serialize()
        self.revision = revision

    @contextmanager
    def connection(self):
        self.checkouts.append([])
        yield self

    def execute(self, query, args=()):
        events = self.checkouts[-1]
        if "FROM studio_auth_sessions" in query:
            events.append("auth")
            self.modes.append(self.autocommit)
            row = None
            if self.user and args == (cloud_identity._key(portal.TOKEN),):
                row = (cloud_identity._digest(self.user.email), self.user.expires_at,
                       self.user.fresh_until, self.scope)
            return Mock(fetchone=lambda:row)
        if "FROM studio_workspace" in query and "FOR SHARE" in query:
            events.append("share")
            if self.revoke_on_read:
                self.user = None
            image = self.images[self.revision]
            size = pg_workspace.BLOCK
            header = pg_workspace.FORMAT,self.revision,(len(image)+size-1)//size,sha256(image).digest()
            return Mock(fetchone=lambda:header)
        if "FROM studio_block" in query:
            events.append("blocks")
            self.since.append(args[0])
            prior, image = self.images[args[0]], self.images[self.revision]
            size = pg_workspace.BLOCK
            return [(i//size,zlib.compress(image[i:i+size])) for i in range(0,len(image),size)
                    if image[i:i+size] != prior[i:i+size]]
        if "FROM studio_media" in query:
            events.append("media")
            return Mock(fetchone=lambda:(0,))
        if "FROM studio_calendar_check" in query:
            events.append("calendar")
            return Mock(fetchone=lambda:(self.status,"current") if self.status else None)
        if "FROM studio_presence_workers" in query:
            events.append("presence")
            return Mock(fetchone=lambda:(self.status, True, True) if self.status else None)
        if "advisory_xact_lock" in query or "CREATE TABLE" in query:
            return []
        raise AssertionError(query)


class PortalReads(TestCase):
    def setUp(self):
        self.web = web = portal.Stream()
        self.addCleanup(web.doCleanups)
        web.setUp()
        self.service = service = web.service
        self.pool = pool = service.pool = pg_store.Pool.__new__(pg_store.Pool)
        pool.local = local()
        self.pg = pool._connections = Blocks(web.user)
        service.identity = cloud_identity.Identity("test.apps.googleusercontent.com", web.user.email,
            ["viewer@example.invalid"], pool=pool, clock=lambda:web.user.expires_at-900)
        self.pg.scope = service.identity._scope
        self.path = path = service.swarm.db_path = pg_workspace.Workspace.__new__(pg_workspace.Workspace)
        path.pool, path._loading, path._cache = pool,Lock(),None
        self.pg.checkouts.clear()

    def get(self, op, **query):
        return self.web.client.get("/api/studio",params=dict(op=op,**query),headers=self.web.http)

    def snapshot(self):
        result = self.service.handle("snapshot",{},portal.TOKEN,None,"")
        self.assertEqual(result.status_code,200)
        return json.loads(result.body)["usage"]["budget"]

    def test_warm_projections_read_fresh_headers_and_optional_voice_separately(self):
        self.assertFalse(cloud._PROJECTIONS & cloud.WRITES)
        self.assertEqual(self.snapshot(),0)
        self.assertEqual(self.pg.checkouts,[["auth","share","blocks"]])
        for op in ("messages","snapshot","conversations","worklog","briefing","inbox","knowledge"):
            with self.subTest(op=op):
                self.pg.checkouts.clear()
                reply = self.get(op,**({"member":"coordinator"} if op=="messages" else {}))
                self.assertEqual(reply.status_code,200,reply.text)
                self.assertEqual(self.pg.checkouts,[["auth","share"]]+([["share"]] if op=="messages" else []))

    def test_cold_and_changed_images_become_incremental_bases(self):
        self.assertEqual(self.snapshot(),0)
        for revision, value in [(2,13),(3,28)]:
            self.pg.budget(revision,value)
            self.assertEqual(self.snapshot(),value)
            self.assertEqual(self.snapshot(),value)
        self.assertEqual(self.pg.since,[0,1,2])

    def test_enclosing_edit_rollback_cannot_become_a_delta_base(self):
        self.assertEqual(self.snapshot(),0)
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with self.pool.connection():
                self.pg.budget(2,83)
                self.assertEqual(self.snapshot(),83)
                self.assertEqual(self.path._cache[0],1)
                raise RuntimeError("rollback")
        self.pg.revision = 1
        self.assertEqual(self.snapshot(),0)
        self.pg.budget(2,14)
        self.assertEqual(self.snapshot(),14)
        self.assertEqual(self.pg.since,[0,1,1])

    def test_projection_cannot_write_or_leave_a_stale_scope(self):
        with self.assertRaisesRegex(RuntimeError,"portal read"):
            with self.pool.portal_read(), self.path.org_database(write=True):
                self.fail("Unexpected mutation")
        self.assertFalse(vars(self.pool.local))
        self.assertEqual(self.snapshot(),0)
        def check(*args):
            self.assertFalse(vars(self.pool.local))
            return cloud.response({})
        with patch.object(self.service,"owner_action",side_effect=check) as invoke:
            self.service.handle("message",{},portal.TOKEN,None,"")
            invoke.assert_called_once()

    def test_workspace_releases_before_optional_actor_voice_check(self):
        # Both independent grants are evaluated in the workspace. Optional
        # current private/Meet lookups run after that projection, and failure
        # of either route cannot close text or authorize the other route.
        for unavailable in (None, False, True):
            for relay_available in (True,False):
                with self.subTest(unavailable=unavailable,relay_available=relay_available):
                    def media(*args, **kwargs):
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
                        reply = self.get("messages",member="coordinator")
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
                    self.assertEqual(lookup.call_args_list, [
                        call(self.service,"coordinator"),call(self.service,"coordinator",meeting=True)])
                    self.service.vault.metadata.assert_not_called()

    def test_settings_reads_fresh_status_after_releasing_the_workspace(self):
        self.service.config.deployment = "fixture"
        for version in (1,2):
            self.pg.status = self.web.user.expires_at-100*version
            self.pg.checkouts.clear()
            reply = self.get("settings")
            self.assertEqual(reply.status_code,200,reply.text)
            self.assertEqual(reply.json()["calendar"],{"seen":self.pg.status,"state":"current"})
            self.assertEqual(reply.json()["last_seen"],self.pg.status)
            self.assertTrue(reply.json()["worker_online"])
            self.assertTrue(reply.json()["independent"])
            self.assertNotIn("key",reply.json())
            self.assertNotIn("routes",reply.json())
            self.service.vault.routes.assert_not_called()
            self.assertEqual(self.pg.checkouts,[["auth","share"]+(["blocks"] if version==1 else []),
                                               ["media","calendar","presence"]])

    def test_session_missing_or_viewer_cannot_open_owner_messages(self):
        for token in (None, "", "malformed"):
            self.assertEqual(self.service.handle("messages",{},token,None,"coordinator").status_code,401)
            self.assertFalse(vars(self.pool.local))
        self.assertEqual(self.pg.checkouts,[])
        self.pg.user = cloud_identity.Principal("viewer@example.invalid","viewer",self.web.user.expires_at,0)
        self.assertEqual(self.get("messages",member="coordinator").status_code,403)
        self.pg.user = None
        self.assertEqual(self.get("messages",member="coordinator").status_code,401)
        self.assertEqual(self.pg.checkouts,[["auth"],["auth"]])

    def test_owner_attachment_reads_recheck_exact_session_after_projection(self):
        for op in ("media", "thread_files"):
            with self.subTest(op=op):
                self.pg.user=self.web.user
                original=cloud.response({"private":"Synthetic attachment result"})
                with patch.object(self.service,"owner_action",return_value=original):
                    self.assertIs(self.service.handle(op,{},portal.TOKEN,None,""),original)
                def revoked(*args):
                    self.pg.user=None
                    return original
                with patch.object(self.service,"owner_action",side_effect=revoked):
                    result=self.service.handle(op,{},portal.TOKEN,None,"")
                self.assertEqual(result.status_code,401)
                self.assertNotIn(b"Synthetic attachment result",result.body)

    def test_socket_retains_before_and_after_checks_including_mid_read_logout(self):
        with self.web.ready() as ws:
            self.pg.checkouts.clear()
            self.pg.modes.clear()
            self.assertEqual(self.web.request(ws,1,"messages",member="coordinator")["items"],[])
            self.assertEqual(self.pg.checkouts,[["auth"],["auth","share","blocks"],["share"],["auth"]])
            self.assertEqual(self.pg.modes,[True,False,True])
            self.pg.revoke_on_read = True
            ws.send_json(portal.frame(2,"messages",member="coordinator"))
            self.web.close_code(ws,4401)
            self.assertEqual(self.pg.checkouts[-4:],[["auth"],["auth","share"],["share"],["auth"]])
            self.assertFalse(self.pg.autocommit)

    def test_only_independent_session_reads_change_mode_even_after_failure(self):
        auth = self.service.identity
        self.assertEqual(auth.validate(portal.TOKEN),self.web.user)
        with self.pool.connection() as pg:
            self.assertEqual(auth.validate(portal.TOKEN),self.web.user)
            self.assertFalse(pg.autocommit)
        self.assertEqual(self.pg.modes,[True,False])
        with patch.object(self.pg,"execute",side_effect=OSError("lost read")):
            with self.assertRaises(cloud_identity.Unavailable):
                auth.validate(portal.TOKEN)
        self.assertFalse(self.pg.autocommit)
        self.assertEqual(self.snapshot(),0)

    def test_mode_restoration_failure_discards_connection(self):
        with patch.object(Blocks,"autocommit",new_callable=PropertyMock,
                          side_effect=[False,None,OSError("lost connection")]), \
                patch.object(self.pg,"close",create=True) as close:
            with self.assertRaisesRegex(OSError,"lost connection"):
                with self.pool.session_read():
                    pass
            close.assert_called_once_with()
