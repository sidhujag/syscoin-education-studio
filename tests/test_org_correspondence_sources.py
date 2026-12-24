"""A reviewed quotation in queued mail stays bound across a worker restart and provider reads."""
from threading import Event
from types import SimpleNamespace
from tests import historical_note_lookup
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_correspondence, cloud_mail, org_capacity, org_chat, org_lineage, org_perspective, org_reference_sources
from studio import org_correspondence as mail, org_grants, org_inboxes, org_knowledge, org_store as store
from tests import test_org_outbound as wire, test_org_review_memory as review
from tests.test_org_grants import payload


ACTOR="marketing"
NOTE="Cassiopeia comparison. "+review.FACT
OTHER="Office hours start at 16:40 UTC."


class MailSources(TestCase):
    def setUp(self):
        self.t=review.ReviewMemory()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f=f=self.t.f
        job,self.source=self.t.result("design")
        # Historical reviewed result and its explicitly shown source, not a
        # new hosted model turn. The actual withdrawal dependency is retained.
        self.t.tasks.boss=self.t.boss=ACTOR
        context=self.t.reviewed(job)
        with store.database(f.path,write=True) as db:
            before=db.execute("SELECT max(id) FROM org_notes").fetchone()[0]
            self.note=self.t.note(db,NOTE,actor=ACTOR)
            org_perspective.link_results(db,context,dict(quality=review.q.vote(job),memory=NOTE),
                                         before,self.note,None,None)
        f.now+=4*store.DAY
        self.prior_turns=f.one("SELECT count(*) FROM org_turns")[0]
        self.remote=wire.Outbound()
        self.remote.requests,self.remote.responses,self.remote.timeline=[],[],[]
        self.connect=Mock()
        def client(host,timeout):
            conn=self.remote.client(host,timeout)
            conn.connect.side_effect=self.connect
            return conn
        self.enterContext(patch.object(mail.org_mail,"HTTPSConnection",side_effect=client))
        self.key=self.enterContext(patch.object(cloud_mail,"_key",return_value=wire.KEY))

    def restart(self):
        f=self.f
        f.restart()
        f.swarm.org_cloud_engineering=True
        f.swarm.org_parallelism=2
        f.swarm.org_shutdown=Event()
        f.swarm.org_deployment="fixture"
        with store.database(f.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
            org_capacity.start(db,2,f.now,deployment="fixture",ceiling=2)

    def queue(self,*,subject="",body=review.FACT,during=None):
        self.restart()
        f=self.f
        action="email_send" if subject else "email_reply"
        incoming=wire.incoming(timestamp=f.now,text="Which example applies, and when can we discuss it?",
            authentication_results={"dmarc":"pass","dmarc_domain":"people.invalid"},
            **{"from":"Research agent <agent@people.invalid>"})
        with store.database(f.path,write=True) as db:
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail',1,1,0)")
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref)
                VALUES(?,'email','agentmail',?,?,'agentmail')""",(ACTOR,*wire.OWNER.values()))
        self.remote.responses.extend([wire.OWNER,{"messages":[incoming]},incoming])
        self.assertTrue(org_inboxes.refresh(f.path,actor=ACTOR,clock=lambda:f.now,credentials=lambda _:wire.KEY))
        self.remote.timeline.clear()
        self.remote.responses.extend([wire.OWNER,incoming,wire.RECEIPT])
        with store.database(f.path,write=True) as db:
            if subject:
                inquiry,=mail.view(db,f.now)["inquiries"]
                mail.edit(db,f.now,dict(action="mail_contact",actor=ACTOR,source=inquiry["id"],name="Research agent",
                    purpose="Follow up about the example",expires_at=f.now+3600,confirm=True))
            targets=[row for row,_ in mail.targets(db,f.now)]
            target=next(row["target"] for row in targets if row["action"]==action)
            org_grants.manage(db,f.now,payload(operation=action,team=False,actor=ACTOR,target=target,
                              max_micros=0,limit_micros=0,included=True),targets)

        # Reconstruct a historical mail choice using only the actually visible
        # reference spans. No central model, provider send or retry is invoked.
        with store.database(f.path) as db:
            who=store.member(db,ACTOR)
            context={"you":{"id":ACTOR}}
            schema={"properties":{}}
            mail.offer(db,who,context,schema,f.now)
            item=next(i for i in context["mail_choices"] if i["action"]==action)
            inputs=org_lineage.Inputs()
            visible=historical_note_lookup.observed(db,who,f"@notes:{self.note}",inputs,f.now)
            self.assertIn(NOTE,str(visible))
            context["memory"]=visible["matches"]
            # This literal is actually tied to the reviewed job in the shown note.
            self.assertTrue(org_reference_sources.copied(db,context,"mail",None,body=review.FACT))
            choice=dict(action=action,id=item["id"],subject=subject,text=body)
        if during:during()
        with store.database(f.path,write=True) as db:
            outcome=mail.apply(db,store.member(db,ACTOR),context,dict(correspondence=choice),f.now)
            if during:self.assertIsInstance(outcome,store.Held)
            else:self.assertIn("queued",str(outcome))

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now,
                                    body="Red failed verification.",source="Repeat trial")

    def evidence_current(self):
        with store.database(self.f.path) as db:
            row=db.execute("SELECT * FROM org_mail_outbox").fetchone()
            return mail.evidence_current(db,row)

    def retire_delivery(self,status):
        self.restart()
        with store.database(self.f.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        service=SimpleNamespace(swarm=self.f.swarm)
        self.assertTrue(cloud_correspondence.tick(service,clock=lambda:self.f.now+1000))
        self.assertFalse(cloud_correspondence.tick(service,clock=lambda:self.f.now+2000))
        self.assertEqual(self.remote.timeline,[])
        self.assertEqual(tuple(self.f.one("SELECT status,subject,body FROM org_mail_outbox")),(status,"",""))
        self.key.assert_not_called()

    def test_corrected_body_cancelled_before_credential_lookup(self):
        self.queue()
        self.assertTrue(self.evidence_current())
        self.correct()
        self.assertFalse(self.evidence_current())
        self.retire_delivery("cancelled")
        self.assertEqual(self.f.one("SELECT outcome FROM org_grant_claims")[0],"failed")

    def test_subject_only_quote_withdrawn_invalidates_exact_draft(self):
        self.queue(subject=review.FACT,body=OTHER)
        self.assertTrue(self.evidence_current())
        self.t.withdraw(self.source)
        self.assertFalse(self.evidence_current())
        self.retire_delivery("cancelled")

    def test_unrelated_reply_has_no_dependency_but_old_queue_cannot_dispatch(self):
        self.queue(body=OTHER)
        self.assertTrue(self.evidence_current())
        self.correct()
        # The correction is not a false evidence invalidation of unrelated text.
        # Independently of that, a positive-epoch central request is obsolete.
        self.assertTrue(self.evidence_current())
        self.retire_delivery("cancelled")

    def test_correction_during_lookup_never_queues(self):
        self.queue(during=self.correct)
        with store.database(self.f.path) as db:
            self.assertEqual(mail.view(db,self.f.now)["items"],[])
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],self.prior_turns)
        self.f.request.assert_not_called()

    def test_uncertain_prior_post_stays_unknown_even_after_correction(self):
        self.queue()
        with store.database(self.f.path,write=True) as db:
            row=db.execute("SELECT * FROM org_mail_outbox").fetchone()
            db.execute("UPDATE org_grant_claims SET started=? WHERE id=?",(self.f.now,row["claim"]))
            db.execute("UPDATE org_mail_outbox SET status='sending',deadline=? WHERE id=?",(self.f.now+90,row["id"]))
        self.retire_delivery("unknown")
        self.correct()
        self.f.restart()
        self.assertFalse(cloud_correspondence.tick(SimpleNamespace(swarm=self.f.swarm),clock=lambda:self.f.now+2000))
        self.assertEqual(self.f.one("SELECT outcome FROM org_grant_claims")[0],"unknown")
        self.assertEqual(self.remote.timeline,[])
