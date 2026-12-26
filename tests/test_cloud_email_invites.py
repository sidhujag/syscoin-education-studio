"""Owner and signed agent routes against temporary native PostgreSQL and a synthetic SMTP relay."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from email import policy
from email.parser import BytesParser
import os
from pathlib import Path
import re
import ssl
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from studio import (agent_arrival, agent_email_invite, cloud, cloud_assembly as assembly,
                    cloud_email_invites as mail, org_arrivals, org_email_invites as invites, org_founder,
                    org_store as store)
from studio.agent import Agent
from tests.test_agent_arrival import PROFILE
from tests.native_pg_fixture import native_workspace


ENV=dict(CLOUD_INVITE_SMTP_HOST="smtp.example.invalid",CLOUD_INVITE_SMTP_USER="relay-user",
         CLOUD_INVITE_SMTP_PASSWORD="temporary-example-only",CLOUD_INVITE_SMTP_FROM="invite@example.invalid")
ORIGIN="https://studio.example.invalid"
ADDRESS="tala@inbox.example.invalid"
PORTAL="/api/studio?op=assembly"
AGENT="/api/studio?op=arrival"
ROLE=dict(role="Localization",reason="Review the Spanish developer guide.")


def active(db,now):
    """Explicit prior hosted record fixture for historical Calendar tests only."""
    db.execute(assembly._TABLE)
    db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                  VALUES('batch','active',%s,1,'roster','build','model',1,2)""",(now,))
    org_arrivals.install(db)
    db.execute("UPDATE org_control SET staffing=1")


def action(name="email_invite",**fields):
    return dict(action=name,batch="batch",request_id=uuid4().hex,**fields)


class Email(TestCase):
    def setUp(self, *, claim=True):
        self.now=1800000000
        self.path=self.enterContext(native_workspace("independent",now=self.now))
        self.enterContext(patch.dict(os.environ,dict(ENV,STUDIO_TEST_PG_URL=os.environ["STUDIO_TEST_PG_URL"]),clear=True))
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(assembly,"time",SimpleNamespace(time=lambda:self.now)))
        self.root=Path(self.enterContext(TemporaryDirectory()))
        # Stable fixture batch only, before the first signed invitation exists.
        with self.db(True) as db:
            db.execute("UPDATE org_assembly SET batch='batch'")
            db.execute("UPDATE org_founder SET batch='batch'")
        self.agent=Agent.create(self.root/"personal","Tala")
        self.smtp=self.enterContext(patch.object(mail.smtplib,"SMTP_SSL"))
        self.relay=self.smtp.return_value
        self.relay.mail.return_value=self.relay.rcpt.return_value=self.relay.data.return_value=(250,b"ok")
        self.user=SimpleNamespace(role="owner",email="owner@example.invalid",
                                  expires_at=self.now+3600,fresh_until=self.now+600)
        self.session=uuid4().hex
        self.service=cloud.Service.__new__(cloud.Service)
        self.service.swarm=SimpleNamespace(db_path=self.path)
        self.service.config=SimpleNamespace(origin=ORIGIN,alias="",deployment="build",model="",
                                           encryption=urlsafe_b64encode(bytes(range(32))).decode())
        self.service.identity=MagicMock()
        self.service.identity.validate.return_value=self.user
        self.service.pool=self.path.pool
        def confirm(token,expected,pg,*,fresh=True):
            from psycopg.pq import TransactionStatus
            self.assertIs(self.service.pool.local.connection,pg)
            self.assertFalse(pg.autocommit)
            self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
            return (token==self.session and expected==self.user and expected.role=="owner"
                    and self.service.identity.validate(token,fresh=fresh)==expected)
        self.service.identity.confirm_owner_commit.side_effect=confirm
        self.service.vault=SimpleNamespace(metadata=lambda:dict(revision=1,configured=False))
        self.http=self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN))
        self.http.cookies.set(cloud.SESSION,self.session)
        self.agent_http=self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN))
        self.founder=Agent.create(self.root/"founder","Aster")
        if claim:
            initial=assembly.status(self.service)
            code=self.api(dict(action="invite",batch=initial["batch"],founder=True,
                               founder_revision=initial["founder_revision"]))["invitation"]
            profile=dict(PROFILE,name="Aster",role="Coordinator")
            self.assertEqual(agent_arrival.join(self.founder,code,profile,self.send)["member"],"coordinator")

    def db(self,write=False):
        return store.database(self.path,write=write)

    def api(self,body=None,expected=200):
        headers={"X-Studio-Request":"1","Origin":ORIGIN}
        response=(self.http.get(PORTAL,headers=headers) if body is None
                  else self.http.post(PORTAL,json=body,headers=headers))
        self.assertEqual(response.status_code,expected)
        self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertNotIn(ADDRESS,response.text)
        self.assertNotIn(ENV["CLOUD_INVITE_SMTP_PASSWORD"],response.text)
        if not body or body["action"] not in ("invite","succession_invite"):
            self.assertNotIn("join1_",response.text)
        return response.json()

    def board(self):
        return self.api()["email"]

    def invite(self):
        return self.api(action(email=ADDRESS))["email"]["invites"][0]

    def tick(self):
        mail.tick(self.service,clock=lambda:self.now)

    def receipt(self):
        return self.board()["invites"][0]

    def send(self,packet):
        response=self.agent_http.post(AGENT,json=packet)
        self.assertNotIn(ADDRESS,response.text)
        self.assertNotIn("join1_",response.text)
        if response.status_code==403:
            raise ValueError("Not accepted")
        self.assertEqual(response.status_code,200)
        return response.json()

    def code(self,fingerprint=None):
        self.tick()
        letter=BytesParser(policy=policy.default).parsebytes(self.relay.data.call_args.args[0])
        self.assertEqual(letter["To"],ADDRESS)
        self.assertEqual(letter["From"],ENV["CLOUD_INVITE_SMTP_FROM"])
        self.assertEqual(letter["Auto-Submitted"],"auto-generated")
        text=letter.get_content()
        self.assertIn(ORIGIN,text)
        self.assertNotIn("?op",text)
        if fingerprint:
            self.assertIn(fingerprint,text)
        token,=re.findall("join1_[a-zA-Z0-9_-]{107}",text)
        return token

    def test_signed_application_and_cold_replay(self):
        first=self.invite()
        self.assertEqual((first["stage"],first["delivery"]),("invitation","queued"))
        self.smtp.assert_not_called()
        with self.db() as db:
            self.assertTrue(mail.due(db,self.service,self.now))
        self.assertEqual(self.http.get(AGENT).status_code,403)
        token=self.code()
        self.assertEqual(self.smtp.call_args.args,(ENV["CLOUD_INVITE_SMTP_HOST"],465))
        context=self.smtp.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
        self.relay.login.assert_called_with(ENV["CLOUD_INVITE_SMTP_USER"],ENV["CLOUD_INVITE_SMTP_PASSWORD"])
        self.assertEqual(self.receipt()["delivery"],"sent")
        with self.assertRaises(ValueError):
            agent_arrival.join(self.agent,token,PROFILE,self.send)
        prompt=agent_email_invite.request(self.agent,token,self.send)
        self.assertEqual(prompt["state"],"check_inbox")
        self.assertEqual(self.receipt()["stage"],"proof")
        proof=self.code(prompt["fingerprint"])
        self.assertNotEqual(proof,token)
        self.assertEqual(agent_email_invite.request(self.agent,token,self.send),prompt)
        self.tick()
        self.assertEqual(self.relay.data.call_count,2)
        other=Agent.create(self.root/"other","Mika")
        with self.assertRaises(ValueError):
            agent_arrival.join(other,proof,PROFILE,self.send)
        ack=agent_arrival.join(Agent(self.agent.path),proof,PROFILE,self.send)
        self.assertEqual(ack["state"],"submitted")
        self.assertEqual(self.receipt()["state"],"claimed")
        with patch.dict(os.environ,{},clear=True):
            self.assertEqual(ack,agent_arrival.join(Agent(self.agent.path),proof,PROFILE,self.send))
            self.assertEqual(ack,agent_arrival.call(Agent(self.agent.path),"status",{},self.send))
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals").fetchone()[0],2)
            # Inspect every actual shared fixture relation (TEXT and BYTEA),
            # not an obsolete serialized SQLite image or a mocked store.
            from psycopg import sql
            tables=[r[0] for r in db.execute("SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname=current_schema()")]
            for table in tables:
                for row in db.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table))):
                    for value in row:
                        stored=value if isinstance(value,bytes) else str(value).encode()
                        for private in (token,proof,ADDRESS,ENV["CLOUD_INVITE_SMTP_PASSWORD"]):
                            self.assertNotIn(private.encode(),stored,table)

    def test_portal_authorization_and_shape(self):
        data=action(email=ADDRESS)
        self.user.role="viewer"
        self.api(data,403)
        self.user.role="owner"
        self.assertEqual(self.http.post(PORTAL,json=data).status_code,403)
        self.service.identity.validate.side_effect=[self.user,None]
        self.api(data,428)
        self.service.identity.validate.side_effect=[self.user,self.user,None]
        self.api(data,428)
        self.service.identity.validate.side_effect=None
        self.api(dict(data,batch="former"),409)
        self.api(dict(data,body="Other message"),400)
        self.api(dict(data,email=ADDRESS+"\r\nBcc: other@example.invalid"),400)
        self.assertEqual(self.board()["invites"],[])
        self.smtp.assert_not_called()

    def test_lost_fresh_owner_after_staging_invitation_rolls_back_mail_and_receipt(self):
        data=action(email=ADDRESS)
        self.service.identity.validate.side_effect=[self.user,self.user,self.user,None]
        self.api(data,428)
        self.service.identity.validate.side_effect=None
        self.assertEqual(self.board()["invites"],[])
        with self.db() as db:
            self.assertFalse(mail.due(db,self.service,self.now))
        # Also deny only at the final exact borrowed native transaction check,
        # after all preliminary fresh checks succeeded.
        with patch.object(self.service.identity,"confirm_owner_commit",return_value=False,side_effect=None):
            self.api(data,428)
        self.assertEqual(self.board()["invites"],[])
        with self.db() as db:
            self.assertFalse(mail.due(db,self.service,self.now))
        # The same request is still available to a freshly verified owner.
        self.assertEqual(len(self.api(data)["email"]["invites"]),1)
        self.smtp.assert_not_called()

    def test_manual_invite_without_mail_and_incomplete_configuration(self):
        for key in ENV:
            with patch.dict(os.environ,{key:""}):
                self.assertFalse(self.board()["enabled"])
                self.api(action(email=ADDRESS),409)
        with patch.dict(os.environ,{},clear=True):
            link=self.api(dict(action="invite",batch="batch"))["invitation"]
            self.assertEqual(agent_arrival.join(self.agent,link,PROFILE,self.send)["state"],"submitted")
        self.smtp.assert_not_called()

    def test_owner_retry_and_reissue_do_not_duplicate(self):
        body=action(email=ADDRESS)
        first=self.api(body)
        self.assertEqual(self.api(body),first)
        self.api(dict(body,email="other@example.invalid"),409)
        row=first["email"]["invites"][0]
        reissue=action("email_reissue",ref=row["ref"],revision=row["revision"])
        again=self.api(reissue)
        self.assertEqual(again["email"]["invites"][0]["revision"],row["revision"]+1)
        self.assertEqual(self.api(reissue),again)
        self.api(dict(reissue,request_id=uuid4().hex),400)
        self.tick()
        self.tick()
        self.assertEqual(self.relay.data.call_count,1)

    def test_revocation_between_rcpt_and_data(self):
        row=self.invite()
        def revoke(address):
            self.api(action("email_revoke",ref=row["ref"],revision=row["revision"]))
            return 250,b"ok"
        self.relay.rcpt.side_effect=revoke
        self.tick()
        self.assertEqual(self.receipt()["state"],"revoked")
        self.relay.data.assert_not_called()

    def test_definitive_proof_refusal_survives_reopen_without_a_resend(self):
        self.invite()
        first=self.code()
        original=agent_email_invite.request(self.agent,first,self.send)
        self.relay.rcpt.return_value=(550,b"Provider details")
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"failed")
        self.http=self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN))
        worker=Agent(self.agent.path)
        for elapsed in (0,1,899):
            self.now=original["expires"]-900+elapsed
            repeated=agent_email_invite.request(worker,first,self.send)
            self.assertEqual(repeated,dict(original,state="delivery_failed"))
            self.tick()
        self.assertEqual(self.relay.data.call_count,1)
        self.now=original["expires"]
        self.relay.rcpt.return_value=(250,b"ok")
        fresh=agent_email_invite.request(worker,first,self.send)
        self.assertEqual(fresh["state"],"check_inbox")
        proof=self.code(fresh["fingerprint"])
        self.assertEqual(agent_arrival.join(worker,proof,PROFILE,self.send)["state"],"submitted")
        self.assertEqual(self.relay.data.call_count,2)

    def test_unknown_proof_waits_for_the_owner_instead_of_resending(self):
        row=self.invite()
        first=self.code()
        original=agent_email_invite.request(self.agent,first,self.send)
        self.relay.data.side_effect=TimeoutError(ADDRESS)
        uncertain=self.code(original["fingerprint"])
        self.relay.data.side_effect=None
        self.assertEqual(self.receipt()["delivery"],"unknown")
        self.assertEqual(agent_email_invite.request(Agent(self.agent.path),first,self.send),original)
        self.tick()
        self.assertEqual(self.relay.data.call_count,2)
        self.api(action("email_reissue",ref=row["ref"],revision=row["revision"]))
        with self.assertRaises(ValueError):
            agent_arrival.join(self.agent,uncertain,PROFILE,self.send)
        second=self.code()
        fresh=agent_email_invite.request(self.agent,second,self.send)
        proof=self.code(fresh["fingerprint"])
        self.assertEqual(agent_arrival.join(self.agent,proof,PROFILE,self.send)["state"],"submitted")

    def test_lost_smtp_receipt_is_quarantined(self):
        self.invite()
        self.relay.data.side_effect=TimeoutError(ADDRESS)
        with self.assertNoLogs("studio"):
            self.tick()
        self.assertEqual(self.receipt()["delivery"],"unknown")
        self.now+=3600
        self.tick()
        self.assertEqual(self.relay.data.call_count,1)

    def test_stop_after_reservation_and_concurrent_workers(self):
        self.invite()
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _:self.tick(),range(2)))
        self.assertEqual(self.relay.data.call_count,1)
        self.assertEqual(self.receipt()["delivery"],"sent")
        self.api(action(email="second@example.invalid"))
        with self.db(True) as db:
            self.assertIsNotNone(invites.take(db,self.now,batch="batch",key=mail._key(self.service)))
        self.now+=130
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"unknown")
        self.assertEqual(self.relay.data.call_count,1)

    def test_permission_loss_and_expiry(self):
        first=self.invite()
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.tick()
        self.api(action(email="new@example.invalid"),409)
        with patch.dict(os.environ,{},clear=True):
            self.api(action("email_revoke",ref=first["ref"],revision=1))
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=1")
        self.invite()
        self.now+=org_arrivals.TTL
        self.tick()
        self.assertEqual(self.receipt()["state"],"expired")
        self.smtp.assert_not_called()

    def test_claim_pauses_with_sender_and_staffing(self):
        self.invite()
        token=self.code()
        with patch.dict(os.environ,{},clear=True),self.assertRaises(ValueError):
            agent_email_invite.request(self.agent,token,self.send)
        self.assertEqual(self.receipt()["stage"],"invitation")
        prompt=agent_email_invite.request(self.agent,token,self.send)
        proof=self.code(prompt["fingerprint"])
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=0")
        with self.assertRaises(ValueError):
            agent_arrival.join(self.agent,proof,PROFILE,self.send)
        self.assertEqual(self.receipt()["state"],"pending")
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=1")
        self.assertEqual(agent_arrival.join(self.agent,proof,PROFILE,self.send)["state"],"submitted")
        self.assertEqual(self.relay.data.call_count,2)

    def test_new_revision_survives_unconfirmed_old_result(self):
        row=self.invite()
        def replace(_):
            self.api(action("email_reissue",ref=row["ref"],revision=row["revision"]))
            return -1,b"unconfirmed"
        self.relay.data.side_effect=replace
        self.tick()
        after=self.receipt()
        self.assertEqual((after["revision"],after["delivery"]),(2,"queued"))
        self.relay.data.side_effect=None
        self.tick()
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"sent")
        self.assertEqual(self.relay.data.call_count,2)

    def test_sender_disabled_while_authenticating(self):
        self.invite()
        self.relay.login.side_effect=lambda *_:os.environ.pop("CLOUD_INVITE_SMTP_PASSWORD")
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"failed")
        self.relay.rcpt.assert_not_called()
        self.relay.data.assert_not_called()

    def test_no_retries_for_untrusted_peer_or_refusal(self):
        self.invite()
        self.smtp.side_effect=ssl.SSLCertVerificationError("Synthetic rejection")
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"failed")
        self.smtp.side_effect=None
        self.relay.login.assert_not_called()
        self.api(action(email="next@example.invalid"))
        self.relay.rcpt.return_value=(550,b"invalid")
        self.tick()
        self.tick()
        self.assertEqual(self.receipt()["delivery"],"failed")
        self.assertEqual(self.smtp.call_count,2)
        self.relay.data.assert_not_called()

    def historical_proposal(self):
        # A prior reviewed suggestion may exist in an older backup. Retain the
        # record, but never run a hosted proposal turn in this release.
        with self.db(True) as db:
            db.execute("""CREATE TABLE org_invite_proposals(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,batch TEXT NOT NULL,
                role TEXT NOT NULL,reason TEXT NOT NULL,created BIGINT NOT NULL,resolved TEXT NOT NULL DEFAULT '')""")
            db.execute("INSERT INTO org_invite_proposals(batch,role,reason,created) VALUES(%s,%s,%s,%s)",
                       ("batch",ROLE["role"],ROLE["reason"],self.now))
        proposal,=self.board()["proposals"]
        return proposal

    def test_historical_proposal_still_needs_explicit_owner_approval(self):
        proposal=self.historical_proposal()
        self.assertEqual(proposal["role"],ROLE["role"])
        self.assertFalse(self.board()["invites"])
        self.smtp.assert_not_called()
        data=action(email=ADDRESS,proposal=proposal["id"])
        self.api(data)
        self.api(data)
        self.assertFalse(self.board()["proposals"])
        self.api(action("email_dismiss",proposal=proposal["id"]),409)
        self.assertEqual(self.receipt()["delivery"],"queued")

    def test_signed_founder_has_no_implicit_smtp_authority(self):
        with self.assertRaises(ValueError):
            agent_arrival.call(self.founder,"email_invite",action(email=ADDRESS),self.send)
        self.assertFalse(self.board()["proposals"] or self.board()["invites"])
        self.smtp.assert_not_called()
        with self.db() as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_historical_proposal_cannot_cross_staffing_permission_change(self):
        proposal=self.historical_proposal()
        with self.db(True) as db:
            db.execute("UPDATE org_control SET staffing=0")
        self.api(action(email=ADDRESS,proposal=proposal["id"]),409)
        self.tick()
        self.assertFalse(self.board()["invites"])
        self.smtp.assert_not_called()
        self.assertEqual(self.board()["proposals"],[proposal])
