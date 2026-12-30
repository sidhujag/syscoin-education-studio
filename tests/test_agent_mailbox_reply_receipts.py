"""Exact local threaded reply settlement, with real SQLite writes and no external service."""
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_cloud, agent_mailbox as local, agent_observation_turn as attention, agent_store
from studio import client_agentmail as org_mail
from studio.agent import Agent
from studio.agent_store import digest
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_mailbox as fixture
from tests.test_agent_hiring import PARENT


class WorkerExit(BaseException):
    pass


class ReplyReceipts(TestCase):
    def setUp(self):
        self.f=fixture.Mailbox()
        setup_fixture(self,self.f)

    def cold(self):
        f=self.f
        f.agent=Agent(agent_cloud.Fleet(f.f.f.personal,f.f.f.key).slot(PARENT))

    def rows(self):
        with self.f.agent.store() as db:
            draft=dict(db.execute("SELECT * FROM personal_mail_replies").fetchone())
            receipt=db.execute("SELECT * FROM personal_mail_receipts").fetchone()
            source=dict(db.execute("SELECT * FROM personal_mail_observations WHERE id=?",(draft["observation"],)).fetchone())
            return draft,dict(receipt) if receipt else None,source

    def commit(self,*,direct=False):
        f=self.f
        if direct:
            original=f.configure
            with patch.object(f,"configure",side_effect=lambda **kw:original(**dict(kw,recipients=[fixture.CONTACT]))):
                return f._commit_worker_reply()
        return f._commit_worker_reply()

    def uncertain(self):
        f=self.f
        body=self.commit()
        f.lost=True
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"unknown")
        draft,receipt,raw=self.rows()
        self.assertEqual((draft["state"],draft["body"],receipt["state"]),("unknown",body,"unknown"))
        source=json.loads(raw["payload"])
        f.candidate=dict(inbox_id=fixture.INBOX,message_id="sent-lost",thread_id="thread-1",
            labels=["sent"],to=[fixture.CONTACT],subject=source["title"],text=body,
            timestamp=f.f.now,**{"from":fixture.INBOX})
        return draft

    def recover(self,operation,candidate="sent-lost"):
        return self.f.agent.mailbox.recover_reply(operation,candidate=candidate,confirmed=True)

    def evidence(self):
        return self.f.agent.path.file.read_bytes()

    def interrupt_compaction(self):
        # Interrupt the real transaction after both updates, before commit.
        cut=[]
        original=agent_store.database
        target=self.f.agent.path.file
        @contextmanager
        def interrupted(path,**options):
            with original(path,**options) as db:
                target_write=(options.get("write") and isinstance(path,agent_store.Slot)
                              and path.file==target and not cut)
                if target_write:
                    before=self.evidence()
                yield db
                if target_write:
                    draft=db.execute("SELECT state FROM personal_mail_replies").fetchone()
                    receipt=db.execute("SELECT state FROM personal_mail_receipts").fetchone()
                    if draft and receipt and draft[0]==receipt[0]=="accepted":
                        self.assertTrue(db.in_transaction)
                        cut.append(before)
                        raise InterruptedError("Lost compaction commit after SQLite writes.")
        return interrupted,cut

    def local_source_id(self,observation):
        with self.f.agent.store() as db:
            return next(row["id"] for row in attention.iter_observations(db,self.f.agent,["personal_mail"])
                        if row["source_id"]==observation)

    def late_accepted(self):
        """A real admitted dispatch returns after another worker sees its stale claim."""
        f=self.f
        body=self.commit()
        provider=f.provider
        overtaken=[]
        def late(host,key,path,**kwargs):
            result=provider(host,key,path,**kwargs)
            if path.endswith("/reply"):
                draft,receipt,_=self.rows()
                self.assertEqual((draft["state"],receipt["state"]),("sending","unknown"))
                f.f.now+=local._CLAIM_AGE
                other=Agent(agent_cloud.Fleet(f.f.f.personal,f.f.f.key).slot(PARENT))
                self.assertEqual(other.mailbox.dispatch_reply(),"unknown")
                draft,receipt,_=self.rows()
                self.assertEqual((draft["state"],draft["body"],receipt["state"]),("unknown",body,"unknown"))
                overtaken.append(True)
            return result
        with patch.object(org_mail,"_request",side_effect=late):
            self.assertEqual(f.agent.mailbox.dispatch_reply(),"unknown")
        self.assertEqual(overtaken,[True])
        self.cold()
        draft,receipt,source=self.rows()
        self.assertEqual((draft["state"],draft["body"],receipt["state"],receipt["remote"]),
                         ("unknown",body,"accepted","sent-1"))
        self.assertEqual(len(f.sent),1)
        return draft,receipt,source

    def test_provider_recovery_receipt_and_compaction_rollback_together(self):
        f=self.f
        original=self.uncertain()
        draft,receipt,source=self.rows()
        # Wrong native thread is never proof.
        f.candidate["thread_id"]="other-thread"
        with self.assertRaises(ValueError):
            self.recover(original["operation"])
        self.assertEqual(self.rows(),(draft,receipt,source))
        f.candidate["thread_id"]="thread-1"
        crash,cut=self.interrupt_compaction()
        with patch.object(agent_store,"database",crash),self.assertRaisesRegex(InterruptedError,"Lost compaction"):
            self.recover(original["operation"])
        self.assertEqual(len(cut),1)
        self.assertEqual(self.evidence(),cut[0])
        self.cold()
        self.assertEqual(self.rows(),(draft,receipt,source))
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],1)
        self.assertEqual(self.recover(original["operation"]),dict(state="accepted",remote="sent-lost"))
        draft,receipt,_=self.rows()
        self.assertEqual((draft["state"],draft["body"],receipt["state"],receipt["remote"]),("accepted",None,"accepted","sent-lost"))
        self.assertEqual(len(f.sent),1)
        with f.agent.store() as db:
            bodies=[json.loads(r[0]) for r in db.execute("SELECT payload FROM personal_mail_observations WHERE payload IS NOT NULL")]
            outgoing,=[row for row in bodies if row.get("direction")=="outgoing"]
            self.assertEqual((outgoing["locator"],outgoing["recipient"]),("sent-lost",fixture.CONTACT))
            self.assertNotIn(original["body"],str(bodies))
        self.cold()
        record,=[r for r in f.agent.history(fixture.CONTACT)["personal"]["items"]
                 if r["source"]=="personal_mail" and r["direction"]=="outgoing"]
        fixture.assert_original(f,record["id"],"outgoing",original["body"])
        self.assertEqual(len(f.sent),1)

    def test_late_accepted_retires_exact_body_without_current_permission(self):
        f=self.f
        draft,receipt,source=self.late_accepted()
        f.agent.mailbox.stop()
        self.cold()
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"idle")
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"],"different-candidate")
        self.assertEqual(self.rows(),(draft,receipt,source))
        self.assertEqual(len(f.requests),reads)
        # Replacement policy, current standing and paused state cannot
        # prevent purely local retirement of an already committed receipt.
        f.configure(recipients=[],reply_inbound=True,daily=1,replace=True)
        f.agent.continuation(False)
        f.agent.pause()
        self.cold()
        reads=len(f.requests)
        self.assertEqual(self.recover(draft["operation"],receipt["remote"]),dict(state="accepted",remote="sent-1"))
        after,original,retained=self.rows()
        self.assertEqual((after["state"],after["body"]),("accepted",None))
        self.assertEqual((original,retained),(receipt,source))
        self.assertEqual(len(f.requests),reads)
        self.assertEqual(len(f.sent),1)
        with f.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],2)

    def test_late_accepted_exact_compaction_while_stopped(self):
        f=self.f
        draft,receipt,source=self.late_accepted()
        f.agent.mailbox.stop()
        self.cold()
        reads=len(f.requests)
        crash,cut=self.interrupt_compaction()
        with patch.object(agent_store,"database",crash),self.assertRaisesRegex(InterruptedError,"Lost compaction"):
            self.recover(draft["operation"],receipt["remote"])
        self.assertEqual(len(cut),1)
        self.assertEqual(self.evidence(),cut[0])
        self.cold()
        self.assertEqual(self.rows(),(draft,receipt,source))
        self.assertEqual(self.recover(draft["operation"],receipt["remote"]),dict(state="accepted",remote="sent-1"))
        after,original,retained=self.rows()
        self.assertEqual((after["state"],after["body"]),("accepted",None))
        self.assertEqual((original,retained),(receipt,source))
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_late_accepted_missing_original_proof_fails_closed_without_provider_read(self):
        f=self.f
        draft,receipt,source=self.late_accepted()
        ident=self.local_source_id(draft["observation"])
        f.agent.consume_observations([ident],retain=False)
        self.cold()
        before=self.rows()
        self.assertIsNone(before[2]["payload"])
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"],receipt["remote"])
        self.assertEqual(self.rows(),before)
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_unresolved_reply_still_requires_current_original_permission(self):
        f=self.f
        draft=self.uncertain()
        before=self.rows()
        f.agent.mailbox.stop()
        f.configure(recipients=[],reply_inbound=True,daily=1,replace=True)
        self.cold()
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"])
        self.assertEqual(self.rows(),before)
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_late_accepted_changed_checkpoint_and_receipt_binding_deny_compaction(self):
        f=self.f
        draft,receipt,source=self.late_accepted()
        with f.agent.store() as db:
            step,value=db.execute("SELECT step,value FROM checkpoints WHERE goal=? AND phase='iterate'",(draft["goal"],)).fetchone()
        choice=json.loads(value)
        choice["mail_reply"]["stamp"]="a"*64
        with f.agent.store(write=True) as db:
            db.execute("UPDATE checkpoints SET value=? WHERE goal=? AND step=?",(json.dumps(choice),draft["goal"],step))
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"],receipt["remote"])
        self.assertEqual(self.rows(),(draft,receipt,source))
        with f.agent.store(write=True) as db:
            db.execute("UPDATE checkpoints SET value=? WHERE goal=? AND step=?",(value,draft["goal"],step))
        for field,changed in (("binding","b"*64),("mailbox","c"*64),("origin_permission","d"*64),
                              ("origin_permission",""),("inbox_scope","malformed-native-scope")):
            with self.subTest(field=field):
                with f.agent.store(write=True) as db:
                    db.execute("UPDATE personal_mail_receipts SET "+field+"=? WHERE operation=?",(changed,receipt["operation"]))
                before=self.rows()
                with self.assertRaises(ValueError):
                    self.recover(draft["operation"],receipt["remote"])
                self.assertEqual(self.rows(),before)
                with f.agent.store(write=True) as db:
                    db.execute("UPDATE personal_mail_receipts SET "+field+"=? WHERE operation=?",(receipt[field],receipt["operation"]))
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))
        self.assertEqual(self.recover(draft["operation"],receipt["remote"]),dict(state="accepted",remote="sent-1"))

    def test_late_accepted_missing_native_scope_denied_even_under_current_authority(self):
        f=self.f
        draft,receipt,source=self.late_accepted()
        with f.agent.store(write=True) as db:
            # Simulate damaged proof, not an old supported-client format:
            # all current sends reserve the exact inbox scope before POST.
            db.execute("UPDATE personal_mail_receipts SET inbox_scope='' WHERE operation=?",(receipt["operation"],))
        self.cold()
        before=self.rows()
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"],receipt["remote"])
        self.assertEqual(self.rows(),before)
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_unresolved_missing_native_scope_denied_before_any_provider_read(self):
        f=self.f
        draft=self.uncertain()
        with f.agent.store(write=True) as db:
            db.execute("UPDATE personal_mail_receipts SET inbox_scope=''")
        self.cold()
        before=self.rows()
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"])
        self.assertEqual(self.rows(),before)
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_different_direct_accepted_binding_never_acknowledges_threaded_draft(self):
        f=self.f
        body=self.commit(direct=True)
        draft,_,raw=self.rows()
        self.assertEqual(f.agent.mailbox.send(draft["operation"],purpose=fixture.PURPOSE,to=fixture.CONTACT,
                         subject="Separate report",text="Only this direct report was sent.")["state"],"accepted")
        _,receipt,_=self.rows()
        source=json.loads(raw["payload"])
        binding=digest([source["reply_purpose"],source["sender"].lower(),source["title"],body,source["origin"]])
        self.assertNotEqual(receipt["binding"],binding)
        self.assertEqual(receipt["origin_permission"],draft["permission"])
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"held")
        after,actual,_=self.rows()
        self.assertEqual((after["state"],after["body"]),("held",body))
        self.assertEqual(actual,receipt)
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"idle")
        self.assertEqual(len(f.sent),1)
        self.assertEqual(f.sent[0]["text"],"Only this direct report was sent.")

    def test_expired_threaded_claim_cannot_release_unrelated_direct_reservation(self):
        f=self.f
        body=self.commit(direct=True)
        draft,_,_=self.rows()
        f.change=lambda: (_ for _ in ()).throw(WorkerExit())
        with self.assertRaises(WorkerExit):
            f.agent.mailbox.send(draft["operation"],purpose=fixture.PURPOSE,to=fixture.CONTACT,
                                 subject="Separate report",text="Only a direct reservation.")
        reserved=self.rows()[1]
        self.assertEqual(reserved["state"],"reserved")
        # Interrupt the real threaded claimant after its ready→sending CAS,
        # before it can inspect the unrelated direct receipt.
        with patch.object(local.Tools,"_send",side_effect=WorkerExit),self.assertRaises(WorkerExit):
            f.agent.mailbox.dispatch_reply()
        self.assertEqual(self.rows()[0]["state"],"sending")
        self.cold()
        f.f.now+=local._CLAIM_AGE
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"held")
        after,actual,_=self.rows()
        self.assertEqual((after["state"],after["body"]),("held",body))
        self.assertEqual(actual,reserved)
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"idle")
        self.assertFalse(f.sent)

    def test_cold_stale_accepted_dispatch_settles_exact_retained_proof_after_stop(self):
        f=self.f
        body=self.commit()
        crash,cut=self.interrupt_compaction()
        with patch.object(agent_store,"database",crash),self.assertRaisesRegex(InterruptedError,"Lost compaction"):
            f.agent.mailbox.dispatch_reply()
        self.assertEqual(len(cut),1)
        self.assertEqual(self.evidence(),cut[0])
        self.cold()
        draft,receipt,source=self.rows()
        self.assertEqual((draft["state"],draft["body"],receipt["state"],receipt["remote"]),("sending",body,"accepted","sent-1"))
        f.agent.mailbox.stop()
        f.f.now+=local._CLAIM_AGE
        self.cold()
        reads=len(f.requests)
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"accepted")
        after,actual,retained=self.rows()
        self.assertEqual((after["state"],after["body"]),("accepted",None))
        self.assertEqual((actual,retained),(receipt,source))
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_cold_stale_accepted_without_retained_source_never_adopts_receipt(self):
        f=self.f
        body=self.commit()
        crash,cut=self.interrupt_compaction()
        with patch.object(agent_store,"database",crash),self.assertRaisesRegex(InterruptedError,"Lost compaction"):
            f.agent.mailbox.dispatch_reply()
        self.assertEqual(len(cut),1)
        self.cold()
        draft,receipt,_=self.rows()
        ident=self.local_source_id(draft["observation"])
        f.agent.consume_observations([ident],retain=False)
        f.f.now+=local._CLAIM_AGE
        self.cold()
        reads=len(f.requests)
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"held")
        after,actual,source=self.rows()
        self.assertEqual((after["state"],after["body"]),("held",body))
        self.assertEqual(actual,receipt)
        self.assertIsNone(source["payload"])
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_withdrawal_during_exact_recovery_read_cannot_settle_stale_source(self):
        f=self.f
        draft=self.uncertain()
        ident=self.local_source_id(draft["observation"])
        prior=self.rows()[1]
        provider=f.provider
        def withdraw(host,key,path,**kwargs):
            result=provider(host,key,path,**kwargs)
            if path.endswith("/messages/sent-lost"):
                f.agent.consume_observations([ident],retain=False)
            return result
        with patch.object(org_mail,"_request",side_effect=withdraw),self.assertRaises(ValueError):
            self.recover(draft["operation"])
        after,receipt,source=self.rows()
        self.assertEqual(after,draft)
        self.assertEqual(receipt,prior)
        self.assertIsNone(source["payload"])
        self.assertEqual(len(f.sent),1)
        self.cold()
        reads=len(f.requests)
        with self.assertRaises(ValueError):
            self.recover(draft["operation"])
        self.assertEqual((len(f.requests),len(f.sent)),(reads,1))

    def test_live_already_admitted_send_retires_body_after_response_withdrawal(self):
        f=self.f
        body=self.commit()
        draft,_,_=self.rows()
        ident=self.local_source_id(draft["observation"])
        provider=f.provider
        def withdraw(host,key,path,**kwargs):
            result=provider(host,key,path,**kwargs)
            if path.endswith("/reply"):
                # The native POST was admitted and accepted. This is a
                # deliberate local source discard before receipt compaction.
                f.agent.consume_observations([ident],retain=False)
            return result
        with patch.object(org_mail,"_request",side_effect=withdraw):
            self.assertEqual(f.agent.mailbox.dispatch_reply(),"accepted")
        after,receipt,source=self.rows()
        self.assertEqual((after["state"],after["body"],receipt["state"],receipt["remote"]),("accepted",None,"accepted","sent-1"))
        self.assertIsNone(source["payload"])
        self.assertEqual(len(f.sent),1)
        self.assertEqual(f.sent[0]["text"],body)
        self.assertEqual(f.agent.mailbox.dispatch_reply(),"idle")
