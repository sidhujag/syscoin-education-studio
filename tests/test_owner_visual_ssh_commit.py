"""Commit-bound owner consent, synthetic local PG; no media or SSH dispatch."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import patch

from psycopg.pq import TransactionStatus
from studio import agent_arrival, call_media, cloud_operator_live, cloud_resources, cloud_servers, cloud_ssh
from tests import test_vercel_http as web, test_cloud_servers as ssh


class OwnerCommit(TestCase):
    setUp,open,cold,identity,login = (web.VercelHTTP.setUp,web.VercelHTTP.open,web.VercelHTTP.cold,
                                     web.VercelHTTP.identity,web.VercelHTTP.login)

    def _revoke(self, token):
        with ThreadPoolExecutor(1) as worker:
            worker.submit(self.service.identity.logout, token).result(timeout=5)
        self.assertIsNone(self.service.identity.validate(token))

    def _visuals(self, *, disabling):
        actor=self.fixture.agents["coordinator"]
        # Signed independent voice consent, not a forged permission row. No
        # room is started and no provider is contacted.
        self.fixture.owner.config=self.config
        with patch.dict("os.environ",STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="synthetic"), \
                patch.object(cloud_operator_live,"route",return_value="synthetic-paired-operator"), \
                patch.object(cloud_operator_live,"operator",return_value=agent_arrival.public_key(actor)):
            self.assertTrue(actor.voice(enabled=True,worker=True,meet=True)["enabled"])
            self.login()
            query=dict(action="visuals",member="coordinator")
            def request(data):
                return self.client.post(web.API+"voice",json=data)
            initial=request(query)
            self.assertEqual(initial.status_code,200,initial.text)
            if disabling:
                first=request(dict(query,revision=initial.json()["revision"],binding=initial.json()["binding"],
                                   camera=True,present=True))
                self.assertEqual(first.status_code,200,first.text)
                initial=first
            prior=initial.json()
            data=dict(query,revision=prior["revision"],binding=prior["binding"],
                      camera=not disabling,present=not disabling)
            path=self.service.swarm.db_path
            def state(pg):
                return tuple(pg.execute("SELECT * FROM org_meet_visuals ORDER BY actor").fetchall())
            def saved():
                with self.pool.connection() as pg:
                    return state(pg)
            before=saved()
            revision=path.revision()
            token=self.client.cookies[web.cloud.SESSION]
            user=self.service.identity.validate(token)
            old=call_media.media_options
            observed=[]
            def inspect(db,member):
                options=old(db,member)
                if options["revision"]==data["revision"]+1:
                    pg=db._pg
                    self.assertIs(self.pool.local.connection,pg)
                    self.assertFalse(pg.autocommit)
                    self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                    self.assertEqual((options["camera"],options["present"],options["binding"]),
                                     (data["camera"],data["present"],data["binding"]))
                    expected=prior["revision"] if disabling else data["revision"]+1
                    self.assertEqual(options["grants"],dict(camera=expected,present=expected))
                    observed.append(state(pg))
                    # Independent auth transaction commits after the final
                    # last valid ordinary owner read and the SQL write.
                    self._revoke(token)
                return options
            if disabling:
                clock=patch.object(self.service.identity,"_clock",return_value=user.fresh_until+1)
            else:
                clock=nullcontext()
            with clock,patch.object(call_media,"media_options",side_effect=inspect):
                if disabling:
                    self.assertIsNotNone(self.service.identity.validate(token))
                    self.assertIsNone(self.service.identity.validate(token,fresh=True))
                reply=request(data)
            self.assertEqual(len(observed),1)
            if reply.status_code==200:
                self.assertEqual(saved(),observed[0])
                self.assertNotEqual(saved(),before)
                self.assertGreater(path.revision(),revision)
                self.fail("Visual settings committed after owner session revocation.")
            self.assertEqual(reply.status_code,428,reply.text)
            self.assertEqual(saved(),before)
            self.assertEqual(path.revision(),revision)
            self.login()
            self.assertEqual(request(query).json(),prior)
            user=self.service.identity.validate(self.client.cookies[web.cloud.SESSION])
            with (patch.object(self.service.identity,"_clock",return_value=user.fresh_until+1)
                  if disabling else nullcontext()):
                retry=request(data)
            self.assertEqual(retry.status_code,200,retry.text)
            self.assertEqual(retry.json()["revision"],prior["revision"]+1)
            self.assertEqual((retry.json()["camera"],retry.json()["present"]),(not disabling,not disabling))
            self.assertEqual(request(query).json(),retry.json())

    def test_visual_enable_cannot_commit_after_owner_session_revoked(self):
        self._visuals(disabling=False)

    def test_visual_disable_requires_current_ordinary_owner_at_commit(self):
        self._visuals(disabling=True)

    def _ssh(self, *, updating):
        self.login()
        public=ssh.userkey()
        raw=ssh.request(dict(fingerprint=public.get_fingerprint(),
                             host_key=public.export_public_key().decode()),ssh.userkey())
        raw["host"]="8.8.8.8"  # parser only; socket/DNS guards and mock below.
        def request(data):
            return self.client.post(web.API+"resource",json=data)
        self.assertEqual(self.client.get(web.API+"resources").status_code,200)
        with patch.object(cloud_ssh,"call",return_value=(ssh.SAMPLE,"active",ssh.IMAGE)) as probe:
            if updating:
                initial=request(dict(raw,jobs=False))
                self.assertEqual(initial.status_code,200,initial.text)
                slot=initial.json()["selected"]
                data=dict(slot=slot,revision=1,action="update",label="Approved CPU",unit="rpc.service",jobs=True)
            else:
                slot=None
                data=raw
            path=self.service.swarm.db_path
            tables=("studio_resources","org_servers","org_server_observations","org_compute_hosts","org_peer_cpu_hosts")
            def state(pg):
                return tuple(tuple(pg.execute(f"SELECT * FROM {table} ORDER BY slot").fetchall()) for table in tables)
            def saved():
                with self.pool.connection() as pg:
                    return state(pg)
            before=saved()
            revision=path.revision()
            token=self.client.cookies[web.cloud.SESSION]
            report,authorize=cloud_resources._report,cloud_resources._authorize
            observed,revoked=[],[]
            def inspect(service,pg,cipher):
                result=report(service,pg,cipher)
                changed,=[name for name,row in result["servers"].items() if row["label"]==data["label"]]
                if slot:
                    self.assertEqual(changed,slot)
                row=pg.execute("SELECT slot,revision,updated_at,nonce,sealed FROM studio_resources WHERE slot=%s",(changed,)).fetchone()
                self.assertEqual(row[1],data["revision"]+1)
                self.assertTrue(cloud_servers.profile(changed,cloud_resources._open(cipher,row))["jobs"])
                self.assertTrue(result["servers"][changed]["available"])
                self.assertIs(self.pool.local.connection,pg)
                self.assertFalse(pg.autocommit)
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                observed.append(state(pg))
                return result
            def revoke_after_read(current):
                authorize(current)
                if observed and not revoked:
                    self._revoke(token)
                    revoked.append(True)
            with patch.object(cloud_resources,"_report",side_effect=inspect), \
                    patch.object(cloud_resources,"_authorize",side_effect=revoke_after_read):
                reply=request(data)
            self.assertEqual(len(observed),1)
            self.assertEqual(revoked,[True])
            if reply.status_code==200:
                self.assertEqual(saved(),observed[0])
                self.assertNotEqual(saved(),before)
                self.assertGreater(path.revision(),revision)
                self.fail("Standing SSH resource committed after owner session revocation.")
            self.assertEqual(reply.status_code,428,reply.text)
            self.assertEqual(saved(),before)
            self.assertEqual(path.revision(),revision)
            self.login()
            retry=request(data)
            self.assertEqual(retry.status_code,200,retry.text)
            selected=retry.json()["selected"]
            self.assertEqual(retry.json()["servers"][selected]["revision"],data["revision"]+1)
            self.assertTrue(retry.json()["servers"][selected]["available"])
            self.assertEqual(probe.call_count,3 if updating else 2)
            self.assertNotEqual(saved(),before)
            # Identify is a read, never a standing resource commit callback.
            before=saved()
            with patch.object(cloud_ssh,"identity",return_value={"fingerprint":public.get_fingerprint()}), \
                    patch.object(self.service.identity,"confirm_owner_commit",side_effect=AssertionError("Read must not fence")):
                identify=request(dict(slot="new",revision=0,action="identify",host=raw["host"]))
                self.assertEqual(identify.status_code,200,identify.text)
            self.assertEqual(saved(),before)

    def test_ssh_connect_cannot_commit_standing_offer_after_revocation(self):
        self._ssh(updating=False)

    def test_ssh_update_cannot_commit_standing_offer_after_revocation(self):
        self._ssh(updating=True)
