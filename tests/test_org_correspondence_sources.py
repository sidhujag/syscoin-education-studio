"""A reviewed quotation in queued mail stays bound across a worker restart and provider reads."""
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_correspondence, cloud_mail, cloud_provider, cloud_tools, org_capacity, org_chat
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
        self.t.turn(ACTOR,quality=review.q.vote(job),memory=NOTE)
        self.note=f.one("SELECT id FROM org_notes WHERE body=?",NOTE)[0]
        f.now+=4*store.DAY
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

        def provider(*args,**kwargs):
            self.assertNotIn(review.FACT,str(args[2]))
            if "continuation" not in kwargs:
                kwargs["before_send"]()
                query=f"@notes:{self.note}" if subject else "@reflections"
                return cloud_tools.Search(query,"query_1",[]),review.scripted.USAGE
            item,=kwargs["continuation"][1]["matches"]
            self.assertEqual(item["body"],NOTE)
            choice,=args[2]["mail_choices"]
            f.answer["correspondence"]=dict(action=action,id=choice["id"],subject=subject,text=body)
            return f.provider(*args,**kwargs)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        f.swarm.org_api_request=request
        f.update("UPDATE org_minds SET next_at=?,review_at=0",f.now+86400)
        f.ask(ACTOR,"Please answer the incoming inquiry. What did you learn last week?")
        self.assertTrue(f.tick(after=10,task=review.IDLE,other_answer=review.FACT,during=during))
        self.assertEqual(request.call_count,2)
        if not during:
            self.assertEqual(f.one("SELECT status FROM org_mail_outbox")[0],"queued")

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now,
                                    body="Red failed verification.",source="Repeat trial")

    def dispatch(self,status,methods):
        self.restart()
        service=SimpleNamespace(swarm=self.f.swarm)
        self.assertTrue(cloud_correspondence.tick(service,clock=lambda:self.f.now+1))
        self.assertFalse(cloud_correspondence.tick(service,clock=lambda:self.f.now+1000))
        self.assertEqual(self.remote.timeline,methods)
        self.assertEqual(tuple(self.f.one("SELECT status,subject,body FROM org_mail_outbox")),(status,"",""))

    def test_corrected_body_cancelled_before_credential_lookup(self):
        self.queue()
        self.correct()
        self.dispatch("cancelled",[])
        self.key.assert_not_called()
        self.assertEqual(self.f.one("SELECT outcome FROM org_grant_claims")[0],"failed")

    def test_subject_only_quote_withdrawn_after_recipient_checks(self):
        self.queue(subject=review.FACT,body=OTHER)
        self.connect.side_effect=lambda:self.t.withdraw(self.source)
        self.dispatch("cancelled",["GET","GET"])
        self.connect.assert_called_once()

    def test_withdrawn_owner_answer_does_not_cancel_unrelated_reply(self):
        self.queue(body=OTHER)
        self.correct()
        self.dispatch("accepted",["GET","GET","POST"])
        self.assertIn(OTHER,self.remote.requests[-1][-1]["text"])
        with store.database(self.f.path) as db:
            history=org_chat.history(db,self.f.now+1,"dm:"+ACTOR)["items"]
        self.assertFalse(any(review.FACT in row["body"] and not row.get("held") for row in history))

    def test_correction_during_lookup_never_queues(self):
        self.queue(during=self.correct)
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",1))
        with store.database(self.f.path) as db:
            self.assertEqual(mail.view(db,self.f.now)["items"],[])
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def test_uncertain_post_stays_unknown_even_after_correction(self):
        self.queue()
        self.remote.responses[-1]=TimeoutError()
        self.dispatch("unknown",["GET","GET","POST"])
        self.assertIn(review.FACT,self.remote.requests[-1][-1]["text"])
        self.correct()
        self.restart()
        self.assertFalse(cloud_correspondence.tick(SimpleNamespace(swarm=self.f.swarm),clock=lambda:self.f.now+1000))
        self.assertEqual(self.f.one("SELECT outcome FROM org_grant_claims")[0],"unknown")
        self.assertEqual(self.remote.timeline.count("POST"),1)
