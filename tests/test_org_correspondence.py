"""Durable mail actions in synthetic SQLite workspaces. No services or credentials."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import (cloud_correspondence as worker, cloud_mail, model, org_capacity,
                    org_correspondence as mail, org_grants as grants, org_store as store)
from tests.test_org_grants import payload

NOW=1_800_000_000
ACTOR="visual"
ADDRESS="studio@example.invalid"
AGENT="news-agent@people.invalid"


class Transport:
    class Refused(ValueError):
        pass

    def __init__(self):
        self.origins={}
        self.suppressed=set()
        self.posts=[]
        self.before=self.after=lambda:None

    def replies(self,db,actor,now):
        return [row for key,row in self.origins.items() if key[0]==actor]

    def blocked(self,db,actor,address):
        return (actor,address) in self.suppressed

    def send(self,token,inbox_id,*,before_send,**fields):
        self.before()
        before_send()
        self.posts.append((inbox_id,fields))
        self.after()
        return "<private-native-"+str(len(self.posts))+"@example.invalid>"


class Correspondence(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"example.db"
        for name in ("socket.socket.connect","socket.getaddrinfo","subprocess.Popen"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
        self.swarm=SimpleNamespace(org_shutdown=Event(),db_path=self.path,org_deployment="workspace-a",
            org_api_model="test-local",org_parallelism=1,model_provider="api",org_api_request=Mock())
        self.service=SimpleNamespace(swarm=self.swarm)
        self.adapter=Transport()
        self.enterContext(patch.object(mail,"_adapter",return_value=self.adapter))
        self.links=[]
        self.meetings=self.enterContext(patch.object(mail,"_meetings",side_effect=lambda db,actor,now,ident=None:
            [row for row in self.links if actor==ACTOR and (ident is None or ident==row["id"])]))
        self.key=self.enterContext(patch.object(cloud_mail,"_key",return_value=object()))
        store.init(self.path,NOW)
        with self.write() as db:
            db.execute("UPDATE org_control SET enabled=1,budget=36")
            org_capacity.start(db,1,NOW,deployment="workspace-a",ceiling=1)
            db.execute("CREATE TABLE org_api_start(id INTEGER PRIMARY KEY,epoch,model,budget)")
            db.execute("INSERT INTO org_api_start VALUES(1,0,'test-local',36)")
            db.execute("INSERT INTO org_mail_pool VALUES('agentmail',4,1,0)")
            self.account(db,ACTOR,ADDRESS)
            self.inbound(db,1)

    def write(self):
        return store.database(self.path,write=True)

    def account(self,db,actor,address):
        db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at,next_at)
            VALUES(?,'email','agentmail',?,?,'agentmail',?,?)""",(actor,actor+"-account",address,NOW,NOW+120))

    def inbound(self,db,i,*,actor=ACTOR,sender=AGENT,thread=None,calendar=False):
        mid=f"<message-{i}@example.invalid>"
        source="v2:"+sha256(mid.encode()).hexdigest()
        db.execute("""INSERT INTO org_notifications(id,member_id,channel,source,at,received_at,sender,
            title,body,url,redacted,calendar) VALUES(?,?,'email',?,?,?,?,?,?,?,0,?)""",
            (i,actor,source,NOW,NOW,sender,"Discuss the release","Which example is ready?","",calendar))
        self.adapter.origins[actor,i]=dict(id=i,message_id=mid,sender=sender,title="Discuss the release",
            body="Which example is ready?",source=source,binding=mail._hash(mid,sender),
            thread=mail._hash(thread or i),calendar=calendar)

    def issue(self,db,operation="email_reply",actor=ACTOR,**extra):
        targets=[entry for entry,_ in mail.targets(db,NOW)]
        target=next(e["target"] for e in targets if e["action"]==operation and e["operator"]==actor)
        grant=payload(operation=operation,team=False,actor=actor,target=target,
                      **dict(dict(max_micros=0,limit_micros=0,included=True),**extra))
        return grants.manage(db,NOW,grant,targets)

    def contact(self,db,**changes):
        return mail.edit(db,NOW,dict(dict(action="mail_contact",actor=ACTOR,source=1,name="Outreach agent",
            purpose="Answer the approved release question",expires_at=NOW+3600,confirm=True),**changes))

    def packet(self,db,actor=ACTOR,now=NOW,**extra):
        schema={"properties":{}}
        context=dict(extra)
        mail.offer(db,store.member(db,actor),context,schema,now)
        return context,schema

    def select(self,db,action="email_reply",actor=ACTOR,**changes):
        context,schema=self.packet(db,actor)
        item=next(c for c in context["mail_choices"] if c["action"]==action)
        fields=dict(action=action,id=item["id"],subject="" if action=="email_reply" else "Requested information",
                    text="The example is ready for review.")
        self.assertTrue(model._matches(fields,schema["properties"]["correspondence"]))
        return context,dict(correspondence=dict(fields,**changes))

    def stage(self,db,action="email_reply",actor=ACTOR):
        context,result=self.select(db,action,actor)
        message=mail.apply(db,store.member(db,actor),context,result,NOW)
        self.assertIn("queued",message)
        return context,result

    def tick(self,now=NOW+1):
        return worker.tick(self.service,clock=lambda:now)

    def rows(self,sql,*params):
        with store.database(self.path) as db:
            return list(map(tuple,db.execute(sql,params)))

    def test_no_authority_from_pool_or_setup_and_no_wrong_member(self):
        with self.write() as db:
            self.assertFalse(self.packet(db)[0])
            self.assertFalse(mail.installed(db))
            db.execute("UPDATE org_mail_pool SET enabled=2")
            self.assertFalse(list(mail.targets(db,NOW)))
            self.assertFalse(self.packet(db)[0])
            db.execute("UPDATE org_mail_pool SET enabled=1")
            for changes in (dict(included=False),dict(included=1),dict(max_micros=9,limit_micros=10,included=True)):
                with self.assertRaises(ValueError):
                    self.issue(db,**changes)
            self.issue(db)
            for options in (dict(simulation=True),dict(group_request={}),dict(huddle={}),
                            dict(voice_request={"source":"Meet"})):
                self.assertNotIn("mail_choices",self.packet(db,**options)[0])
            context,schema=self.packet(db)
            self.assertIn("correspondence",schema["properties"])
            for private in (AGENT,ADDRESS,"message-1","visual-account","v2:"):
                self.assertNotIn(private,store.compact(context))
            self.account(db,"operations","peer@example.invalid")
            self.assertFalse(self.packet(db,"operations")[0])
            db.execute("INSERT INTO org_mail_pool VALUES('botsinbox',9,1,0)")
            db.execute("UPDATE org_accounts SET provider='botsinbox',key_ref='botsinbox'")
            self.assertFalse(list(mail.targets(db,NOW)))
            self.assertFalse(self.packet(db)[0])
        self.assertFalse(self.tick())
        self.key.assert_not_called()

    def test_worker_exact_once_competing_restarts_actor_and_receipt(self):
        with self.write() as db:
            self.issue(db)
            context,result=self.stage(db)
            self.assertIsInstance(mail.apply(db,store.member(db,ACTOR),context,result,NOW),store.Held)
            self.assertEqual(grants._usage(db,NOW,1)[2],1)
        store.init(self.path,NOW+1)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(self.tick,[NOW+1]*8)),1)
        self.assertEqual(len(self.adapter.posts),1)
        account,args=self.adapter.posts[0]
        self.assertEqual((account,args["to"],args["expected"]),("visual-account",AGENT,ADDRESS))
        self.assertEqual(args["message_id"],self.adapter.origins[ACTOR,1]["message_id"])
        self.assertIn("digital member",args["text"])
        self.assertFalse(self.tick(NOW+2000))
        with self.write() as db:
            row,=mail.view(db,NOW+2)["items"]
            self.assertEqual(row["status"],"accepted")
            self.assertIn("unconfirmed",row["issue"])
            self.assertNotIn("private-native",str(row))
            self.assertFalse(self.packet(db)[0].get("mail_choices"))
            self.assertFalse(self.packet(db,"operations")[0])
            self.assertEqual(self.packet(db)[0]["mail_receipts"][0]["status"],"accepted")
            self.assertEqual(tuple(db.execute("SELECT subject,body FROM org_mail_outbox").fetchone()),("",""))
            self.assertEqual(tuple(db.execute("SELECT outcome,spent_micros FROM org_grant_claims").fetchone()),("succeeded",0))

    def test_contact_requires_current_inquiry_and_distinct_owner_consent(self):
        with self.write() as db:
            for change in (dict(source=8),dict(actor="operations"),dict(name=""),dict(confirm=False),
                           dict(address="cold@example.invalid"),dict(expires_at=NOW-1)):
                with self.assertRaises(ValueError):
                    self.contact(db,**change)
            self.assertEqual(mail.view(db,NOW)["inquiries"][0]["sender"],AGENT)
            contact=self.contact(db)
            with self.assertRaises(ValueError):
                self.contact(db)
            self.assertFalse(self.packet(db)[0].get("mail_choices"))
            self.issue(db,"email_send")
            self.issue(db)
            context,result=self.select(db)
            self.stage(db,"email_send")
            self.assertIsInstance(mail.apply(db,store.member(db,ACTOR),context,result,NOW),store.Held)
        self.assertTrue(self.tick())
        _,args=self.adapter.posts[0]
        self.assertEqual(args["to"],AGENT)
        self.assertIn("consent_id",args)
        self.assertNotIn("message_id",args)
        with self.write() as db:
            mail.edit(db,NOW+3,dict(action="mail_withdraw",id=contact["id"]))
            c=mail.view(db,NOW+3)["contacts"][0]
            self.assertEqual((c["status"],c["confirmed_at"],c["withdrawn"]),("withdrawn",NOW,NOW+3))
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("accepted",)])

    def test_withdraw_while_checking_cancels_before_submission(self):
        with self.write() as db:
            self.contact(db)
            self.issue(db,"email_send")
            self.stage(db,"email_send")
        def withdraw():
            with self.write() as db:
                mail.edit(db,NOW+1,dict(action="mail_withdraw",id=1))
        self.adapter.before=withdraw
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])

    def test_no_unoffered_target_unsafe_body_or_changed_incoming_field(self):
        with self.write() as db:
            self.issue(db)
            who=store.member(db,ACTOR)
            for values in (dict(id="other"),dict(to="cold@example.invalid"),dict(text=""),dict(subject="A header"),
                           dict(text="Account password"),dict(text="Look at https://example.invalid/"),
                           dict(text="Bcc: extra@example.invalid"),dict(text="Hide\u202ethis")):
                context,result=self.select(db,**values)
                self.assertIsInstance(mail.apply(db,who,context,result,NOW),store.Held)
            context,result=self.select(db)
            self.adapter.origins[ACTOR,1].update(binding="changed")
            self.assertIsInstance(mail.apply(db,who,context,result,NOW),store.Held)
            self.assertFalse(mail.installed(db))
        self.assertFalse(self.tick())

    def test_permission_account_role_source_or_stop_change_at_final_boundary(self):
        changes=("UPDATE org_control SET enabled=0","UPDATE org_control SET epoch=epoch+1",
             "UPDATE org_accounts SET handle='other@example.invalid'","UPDATE org_accounts SET account_id='other'",
             "UPDATE org_mail_pool SET revision=revision+1","UPDATE org_accounts SET key_ref=''",
             "UPDATE org_api_capacity SET deployment='older'","UPDATE org_notifications SET redacted=1",
             "UPDATE org_accounts SET lease='reading'","UPDATE org_accounts SET lease='reading',deadline=1800000180",
             "UPDATE org_notifications SET calendar=1",
             "UPDATE org_grant_claims SET evidence='other'",
             "UPDATE org_members SET role='New role' WHERE id='visual'",
             "INSERT INTO org_reading(member_id) VALUES('visual')","UPDATE org_grants SET status='paused'",
             "UPDATE org_members SET active=0,retired_at=1800000001 WHERE id='visual'")
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            snapshot=db.serialize()
        for change in changes:
            with self.subTest(change=change):
                self.path.write_bytes(snapshot)
                def edit():
                    with self.write() as db:
                        db.execute(change)
                self.adapter.before=edit
                self.assertTrue(self.tick())
                self.assertFalse(self.adapter.posts)
                self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])
                self.assertFalse(self.tick())

    def invite(self):
        self.links=[dict(id="local-card",origin="stable-instance",sender="host@example.invalid",
                         title="Planning",at=NOW+10,ends=NOW+60)]

    def test_meeting_email_is_not_an_rsvp_or_contact_and_retime_does_not_reopen(self):
        self.invite()
        with self.write() as db:
            self.issue(db)
            context,_=self.stage(db,"meeting")
            self.assertNotIn("host@example.invalid",str(context))
            self.assertNotIn("local-card",str(context))
        self.assertTrue(self.tick())
        _,args=self.adapter.posts[0]
        self.assertEqual(args["to"],"host@example.invalid")
        self.assertFalse({"message_id","consent_id","binding"}.intersection(args))
        self.links[0].update(id="changed",at=NOW+20)
        with self.write() as db:
            self.assertNotIn("meeting",[c["action"] for c in self.packet(db)[0]["mail_choices"]])
            self.assertFalse(mail.view(db,NOW)["contacts"])
            self.assertEqual([t["action"] for t,_ in mail.targets(db,NOW)],["email_reply"])

    def test_meeting_and_sender_revalidated_after_offer_stage_and_final_check(self):
        self.invite()
        with self.write() as db:
            self.issue(db)
            context,result=self.select(db,"meeting")
            self.links[0].update(id="changed")
            self.assertIsInstance(mail.apply(db,store.member(db,ACTOR),context,result,NOW),store.Held)
            self.stage(db,"meeting")
        self.adapter.before=self.links.clear
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])

    def test_unconfirmed_send_never_retries_and_preserves_the_upper_bound(self):
        with self.write() as db:
            self.issue(db,max_micros=19,limit_micros=19,included=False)
            self.stage(db)
        def timeout():
            raise TimeoutError("private provider detail")
        self.adapter.after=timeout
        self.assertTrue(self.tick())
        store.init(self.path,NOW+2)
        with self.write() as db:
            self.inbound(db,2,sender="another@example.invalid")
            self.assertNotIn("mail_choices",self.packet(db)[0])
            row,=mail.view(db,NOW)["items"]
            self.assertEqual(row["status"],"unknown")
            self.assertNotIn("provider detail",store.compact(row))
            self.assertEqual(grants.view(db,NOW+3)[0]["held_micros"],19)
            self.assertEqual(tuple(grants._usage(db,NOW+2*store.DAY,1)),(0,19,1))
            with self.assertRaises(store.Conflict):
                mail.edit(db,NOW+4,dict(action="mail_cancel",id=1))
        self.assertFalse(self.tick(NOW+2*store.DAY))
        self.assertEqual(len(self.adapter.posts),1)

    def test_crash_during_post_is_unknown_on_next_worker_never_resent(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        def exit_worker():
            raise SystemExit
        self.adapter.after=exit_worker
        with self.assertRaises(SystemExit):
            self.tick()
        with self.write() as db:
            db.execute("UPDATE org_accounts SET lease='poll',deadline=?",(NOW+180,))
        self.assertFalse(self.tick(NOW+2))
        self.assertTrue(self.tick(NOW+92))
        self.assertFalse(self.tick(NOW+3600))
        self.assertEqual(len(self.adapter.posts),1)
        self.assertEqual(self.rows("SELECT outcome FROM org_grant_claims"),[("unknown",)])

    def test_late_native_confirmation_resolves_only_original_claim(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        def confirm_later():
            self.assertTrue(self.tick(NOW+92))
            self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("unknown",)])
            with self.write() as db:
                db.execute("UPDATE org_control SET enabled=0")
                grants.manage(db,NOW+93,dict(action="revoke",id=1,revision=1),[])
        self.adapter.after=confirm_later
        self.assertTrue(worker.tick(self.service,clock=lambda:NOW+(94 if self.adapter.posts else 1)))
        self.assertEqual(len(self.adapter.posts),1)
        self.assertEqual(self.rows("SELECT outcome FROM org_grant_claims"),[("succeeded",)])
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("accepted",)])

    def test_explicit_refusal_and_cancelled_queue_are_never_reposted(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            self.assertEqual(mail.edit(db,NOW,dict(action="mail_cancel",id=1))["status"],"cancelled")
            self.inbound(db,2)
            self.stage(db)
        def refuse():
            raise self.adapter.Refused("private detail")
        self.adapter.after=refuse
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(len(self.adapter.posts),1)
        self.assertEqual(self.rows("SELECT outcome FROM org_grant_claims"),[("failed",),("failed",)])
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox ORDER BY id"),[("cancelled",),("failed",)])

    def test_named_contact_opt_out_and_already_expired_invite_never_submit(self):
        self.invite()
        with self.write() as db:
            self.contact(db)
            self.issue(db)
            self.issue(db,"email_send")
            self.stage(db,"meeting")
            self.stage(db,"email_send")
        self.adapter.suppressed.add((ACTOR,AGENT))
        self.assertTrue(self.tick(NOW+60))
        self.assertTrue(self.tick(NOW+61))
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)]*2)

    def test_thread_and_unordered_address_pair_have_independent_caps(self):
        with self.write() as db:
            self.issue(db)
            self.account(db,"operations",AGENT)
            self.issue(db,actor="operations")
            self.inbound(db,2,actor="operations",sender=ADDRESS)
            self.inbound(db,3,thread=1)
            self.stage(db)
            self.stage(db,actor="operations")
            self.assertNotIn("mail_choices",self.packet(db)[0])
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.assertEqual(len(self.adapter.posts),2)
        with self.write() as db:
            later=NOW+store.DAY+1
            db.execute("UPDATE org_accounts SET checked_at=?",(later,))
            ctx,_=self.packet(db,now=later)
            entry,=ctx["mail_choices"]
            self.assertIn("queued",mail.apply(db,store.member(db,ACTOR),ctx,dict(correspondence=dict(
                action="email_reply",id=entry["id"],subject="",text="One more example.")),later))
            self.inbound(db,4,thread=1)
            self.assertNotIn("mail_choices",self.packet(db,now=later)[0])
            self.inbound(db,5,thread=2)
            self.assertEqual(len(self.packet(db,now=later)[0]["mail_choices"]),1)

    def rolling_mail(self,*,pair,lost=False):
        with self.write() as db:
            self.issue(db,day_limit=5 if pair else 2)
            self.inbound(db,2,sender=AGENT if pair else "blue@example.invalid")
            self.inbound(db,3,sender=AGENT if pair else "green@example.invalid")
            self.stage(db)
            self.stage(db)
            self.assertNotIn("mail_choices",self.packet(db)[0])
        now=NOW+119
        def before():
            nonlocal now
            now=NOW+121
        def after():
            nonlocal now
            now=NOW+125
            if lost:
                raise TimeoutError
        self.adapter.before,self.adapter.after=before,after
        self.assertTrue(worker.tick(self.service,clock=lambda:now))
        self.adapter.before=self.adapter.after=lambda:None
        self.assertTrue(self.tick(NOW+126))
        rollover=NOW+121+store.DAY
        store.init(self.path,rollover-1)
        self.assertFalse(self.tick(rollover-1))
        with self.write() as db:
            db.execute("UPDATE org_accounts SET checked_at=?",(rollover-1,))
            self.assertNotIn("mail_choices",self.packet(db,now=rollover-1)[0])
            self.assertEqual(grants._usage(db,rollover-1,1)[2],2)
            self.assertEqual(grants._usage(db,rollover,1)[2],2 if lost else 1)
            ctx,_=self.packet(db,now=rollover)
            item,=ctx["mail_choices"]
            picked=dict(correspondence=dict(id=item["id"],action="email_reply",subject="",text="Third example."))
            self.assertIn("queued",mail.apply(db,store.member(db,ACTOR),ctx,picked,rollover))
        self.assertTrue(self.tick(rollover+1))
        self.assertFalse(self.tick(rollover+2))
        self.assertEqual(len({p["message_id"] for _,p in self.adapter.posts}),3)
        self.assertEqual(len(self.adapter.posts),3)
        self.assertEqual(self.rows("""SELECT created,started,finished,status FROM org_mail_outbox o
            JOIN org_grant_claims c ON c.id=o.claim WHERE o.id=1"""),
            [(NOW,NOW+121,NOW+125,"unknown" if lost else "accepted")])

    def test_pair_day_starts_at_dispatch_after_two_queued_replies(self):
        self.rolling_mail(pair=True)

    def test_grant_day_starts_at_dispatch_across_different_recipients(self):
        self.rolling_mail(pair=False)

    def test_lost_receipt_keeps_pair_window_and_unknown_grant_hold(self):
        self.rolling_mail(pair=True,lost=True)

    def test_team_grant_pins_one_operator_and_never_underreserves(self):
        with self.write() as db:
            self.account(db,"operations","peer@example.invalid")
            targets=[entry for entry,_ in mail.targets(db,NOW)]
            target=next(t["target"] for t in targets if t["operator"]==ACTOR)
            request=payload(operation="email_reply",actor="coordinator",team=True,
                            target=target,max_micros=6,limit_micros=6)
            grants.manage(db,NOW,request,targets)
            self.assertEqual(grants.view(db,NOW)[0]["status"],"active")
            self.assertEqual([r[0] for r in db.execute("SELECT member FROM org_grant_members")],[ACTOR])
            for actor in ("operations","coordinator"):
                self.assertIsNone(grants.find(db,NOW,actor,"email_reply",target))
                self.assertIsNone(grants.claim(db,NOW,actor,"email_reply",target,"wrong",
                                              max_micros=6,evidence="proof"))
            self.assertIsNone(grants.claim(db,NOW,ACTOR,"email_reply",target,"under",
                                          max_micros=5,evidence="proof"))
            self.stage(db)
            self.assertEqual(tuple(grants._usage(db,NOW,1)),(0,6,1))
            db.execute("UPDATE org_mail_pool SET revision=revision+1")
            self.assertEqual(grants.view(db,NOW)[0]["status"],"paused")
        self.assertTrue(self.tick())
        self.key.assert_not_called()
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])

    def test_missing_key_before_verification_releases_reservation_and_stays_closed(self):
        with self.write() as db:
            self.issue(db,max_micros=31,limit_micros=31,included=False)
            self.stage(db)
        self.key.side_effect=ValueError("Private connection data")
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])
        with self.write() as db:
            self.assertFalse(self.packet(db)[0].get("mail_choices"))
            status,=mail.view(db,NOW)["items"]
            self.assertEqual(status["status"],"cancelled")
            self.assertNotIn("Private connection data",str(status))

    def test_grant_bound_to_contact_until_optout_or_withdrawal(self):
        with self.write() as db:
            contact=self.contact(db)
            self.issue(db,"email_send")
            key=grants.view(db,NOW)[0]["target"]
            self.assertTrue(grants.find(db,NOW,ACTOR,"email_send",key))
            self.adapter.suppressed.add((ACTOR,AGENT))
            self.assertIsNone(grants.find(db,NOW,ACTOR,"email_send",key))
            self.adapter.suppressed.clear()
            mail.edit(db,NOW,dict(action="mail_withdraw",id=contact["id"]))
            self.assertIsNone(grants.find(db,NOW,ACTOR,"email_send",key))
            self.assertFalse(self.packet(db)[0].get("mail_choices"))

    def test_stale_meeting_offer_needs_current_even_at_stage(self):
        self.invite()
        with self.write() as db:
            self.issue(db)
            context,result=self.select(db,"meeting")
            self.meetings.side_effect=lambda db,actor,now,ident=None: self.links if ident is None else []
            self.assertIsInstance(mail.apply(db,store.member(db,ACTOR),context,result,NOW),store.Held)
            self.assertFalse(mail.installed(db))
            self.assertEqual(grants._usage(db,NOW,1)[2],0)

    def test_different_model_cannot_take_the_same_deployments_mail(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        with patch.object(self.swarm,"org_api_model","other"):
            self.assertFalse(self.tick())
            self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("queued",)])
            self.key.assert_not_called()
        self.assertTrue(self.tick())
        self.assertEqual(len(self.adapter.posts),1)

    def test_preflight_timeout_and_superseded_worker_do_not_start_submission(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        self.swarm.org_deployment="old"
        self.assertFalse(self.tick())
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("queued",)])
        self.swarm.org_deployment="workspace-a"
        self.adapter.before=lambda:self.assertTrue(self.tick(NOW+92))
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])
        self.assertFalse(self.tick(NOW+400))

    def test_rotated_credential_or_lost_dispatch_evidence_blocks_post(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        self.key.side_effect=[object(),object()]
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])
        with self.write() as db:
            self.inbound(db,2)
            self.stage(db)
            db.execute("UPDATE org_mail_outbox SET body='Changed' WHERE id=2")
        self.assertTrue(self.tick())
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)]*2)

    def test_reused_native_receipt_gives_no_second_success(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            self.inbound(db,2,sender="different@example.invalid")
            self.stage(db)
        send=self.adapter.send
        self.adapter.send=lambda *args,**kwargs: send(*args,**kwargs) and "one-native-receipt"
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.assertFalse(self.tick(NOW+180))
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox ORDER BY id"),
                         [("accepted",),("unknown",)])
        self.assertEqual(self.rows("SELECT outcome FROM org_grant_claims ORDER BY id"),
                         [("succeeded",),("unknown",)])

    def test_ineligible_nonmail_context_excludes_private_receipts(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            self.assertTrue(self.packet(db,voice_request={"source":"Studio call"})[0]["mail_receipts"])
            for shared in (dict(roleplay=True,huddle={}),dict(group_request={}),
                           dict(voice_followup={"source":"Google Meet"}),dict(simulation=True)):
                self.assertNotIn("mail_receipts",self.packet(db,**shared)[0])

    def test_calendar_has_only_organizer_route_even_with_independent_contact_permission(self):
        self.invite()
        with self.write() as db:
            db.execute("UPDATE org_notifications SET calendar=1")
            self.issue(db)
            self.assertEqual([c["action"] for c in self.packet(db)[0]["mail_choices"]],["meeting"])
            self.assertFalse(mail.view(db,NOW)["inquiries"])
            with self.assertRaises(store.Conflict):
                self.contact(db)
            self.links.clear()
            self.assertNotIn("mail_choices",self.packet(db)[0])
            # The same sender's separate ordinary inquiry is still usable.
            self.inbound(db,2)
            self.contact(db,source=2)
            self.issue(db,"email_send")
            self.assertEqual([c["action"] for c in self.packet(db)[0]["mail_choices"]],
                             ["email_reply","email_send"])
            self.stage(db,"email_send")
        self.assertTrue(self.tick())
        _,fields=self.adapter.posts[0]
        self.assertEqual((fields["to"],fields["consent_id"]),(AGENT,self.adapter.origins[ACTOR,2]["message_id"]))

    def test_restored_calendar_cancels_both_ordinary_routes_before_key_access(self):
        with self.write() as db:
            self.inbound(db,2,sender="second@example.invalid")
            self.contact(db,source=2)
            self.issue(db)
            self.issue(db,"email_send")
            target=next(t["target"] for t,_ in mail.targets(db,NOW) if t["action"]=="email_send")
            self.stage(db)
            self.stage(db,"email_send")
            db.execute("UPDATE org_notifications SET calendar=1")
        store.init(self.path,NOW+1)
        with self.write() as db:
            self.assertIsNone(grants.find(db,NOW+1,ACTOR,"email_send",target))
            self.assertEqual(mail.view(db,NOW+1)["contacts"][0]["status"],"unavailable")
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)]*2)

    def test_calendar_reclassification_invalidates_offer_and_contact_target(self):
        with self.write() as db:
            self.contact(db)
            self.issue(db,"email_send")
            context,result=self.select(db,"email_send")
            db.execute("UPDATE org_notifications SET calendar=1")
            self.assertEqual([t["action"] for t,_ in mail.targets(db,NOW)],["email_reply"])
            self.assertIsInstance(mail.apply(db,store.member(db,ACTOR),context,result,NOW),store.Held)
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def polling(self,db):
        self.issue(db,max_micros=6,limit_micros=6,included=False)
        self.stage(db)
        db.execute("UPDATE org_accounts SET lease='poll',deadline=? WHERE member_id=?",(NOW+180,ACTOR))

    def test_poll_defers_only_queued_actor_then_sends_once_under_original_claim(self):
        with self.write() as db:
            self.polling(db)
            self.account(db,"operations","operations@example.invalid")
            self.inbound(db,2,actor="operations")
            self.issue(db,actor="operations")
            self.stage(db,actor="operations")
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual([a for a,_ in self.adapter.posts],["operations-account"])
        self.assertEqual(self.rows("SELECT status,deadline,claim FROM org_mail_outbox WHERE actor=?",ACTOR),
                         [("queued",NOW+900,1)])
        store.init(self.path,NOW+2)
        with self.write() as db:
            self.assertEqual(tuple(grants._usage(db,NOW+2,1)),(0,6,1))
            db.execute("UPDATE org_accounts SET lease=NULL,deadline=0,checked_at=?",(NOW+2,))
        self.assertTrue(self.tick(NOW+3))
        self.assertFalse(self.tick(NOW+4))
        self.assertEqual([a for a,_ in self.adapter.posts],["operations-account","visual-account"])
        self.assertEqual(self.rows("SELECT outcome FROM org_grant_claims ORDER BY id"),[("succeeded",)]*2)

    def test_poll_opt_out_rechecked_before_preclaim(self):
        with self.write() as db:
            self.polling(db)
        self.assertFalse(self.tick())
        self.adapter.suppressed.add((ACTOR,AGENT))
        with self.write() as db:
            db.execute("UPDATE org_accounts SET lease=NULL,deadline=0,checked_at=?",(NOW+2,))
        self.assertTrue(self.tick(NOW+3))
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])

    def test_poll_never_extends_original_queue_window(self):
        with self.write() as db:
            self.polling(db)
            db.execute("UPDATE org_accounts SET deadline=?,checked_at=?",(NOW+980,NOW+800))
        self.assertFalse(self.tick(NOW+899))
        self.assertTrue(self.tick(NOW+900))
        self.assertFalse(self.tick(NOW+901))
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])

    def test_automatic_poll_skips_checking_sender_only_then_resumes(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            self.account(db,"operations","second@example.invalid")
            db.execute("UPDATE org_accounts SET next_at=?",(NOW,))
        reads=[]
        def read(_,row,*,check):
            check()
            reads.append(row["member_id"])
            return []
        def refresh():
            return mail.org_inboxes.refresh(self.path,clock=lambda:NOW+1,providers={"agentmail":4})
        def during_verification():
            refresh()
            refresh()
        self.adapter.before=during_verification
        with patch.object(mail.org_inboxes,"_read",side_effect=read):
            self.assertTrue(self.tick())
            self.assertEqual(reads,["operations"])
            self.assertTrue(refresh())
            self.assertEqual(reads,["operations",ACTOR])
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("accepted",)])
        self.assertFalse(self.tick())
        self.assertEqual(len(self.adapter.posts),1)

    def test_manual_poll_can_still_observe_an_opt_out_during_verification(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        def read(_,row,*,check):
            check()
            self.adapter.suppressed.add((row["member_id"],AGENT))
            return []
        self.adapter.before=lambda:mail.org_inboxes.refresh(self.path,actor=ACTOR,clock=lambda:NOW+1)
        with patch.object(mail.org_inboxes,"_read",side_effect=read) as poll:
            self.assertTrue(self.tick())
            poll.assert_called_once()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])

    def test_expired_preflight_never_starves_automatic_poll(self):
        with self.write() as db:
            self.issue(db)
            self.stage(db)
            db.execute("UPDATE org_accounts SET next_at=?",(NOW,))
            db.execute("UPDATE org_mail_outbox SET status='checking',deadline=?",(NOW+90,))
        with patch.object(mail.org_inboxes,"_read",return_value=[]) as read:
            self.assertFalse(mail.org_inboxes.refresh(self.path,clock=lambda:NOW+89))
            self.assertTrue(mail.org_inboxes.refresh(self.path,clock=lambda:NOW+90))
            read.assert_called_once()
        self.assertTrue(self.tick(NOW+90))
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])

    def _handover(self,*,start=False):
        from studio import organization
        swarm=SimpleNamespace(**{**vars(self.swarm),"org_deployment":"workspace-b","org_shutdown":Event()})
        now=NOW if start else NOW+5
        for action in (("stop","start") if start else ("stop",)):
            with store.database(self.path) as db:
                version=store.settings(db)["version"]
            organization.act(swarm,dict(action=action,request_id="switch-"+action,version=version,budget=36),now=now)
        store.init(self.path,now)
        return SimpleNamespace(swarm=swarm)

    def test_replacement_worker_releases_stopped_queue_without_a_new_start(self):
        with self.write() as db:
            self.issue(db,max_micros=60,limit_micros=60,included=False)
            self.stage(db)
            self.assertEqual(grants.view(db,NOW)[0]["held_micros"],60)
        self.swarm.org_shutdown.set()
        replacement=self._handover()
        self.assertTrue(worker.tick(replacement,clock=lambda:NOW+15))
        self.assertFalse(worker.tick(replacement,clock=lambda:NOW+3600))
        self.assertEqual(self.rows("SELECT status,subject,body FROM org_mail_outbox"),[("cancelled","","")])
        self.assertEqual(self.rows("SELECT outcome,spent_micros FROM org_grant_claims"),[("failed",0)])
        with store.database(self.path) as db:
            self.assertEqual(grants.view(db,NOW+15)[0]["held_micros"],0)
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)

    def test_old_worker_cannot_cancel_or_send_after_another_build_starts(self):
        replacement=self._handover(start=True)
        with self.write() as db:
            self.issue(db)
            self.stage(db)
        self.assertFalse(self.tick(NOW+15))
        self.key.assert_not_called()
        self.assertEqual(self.rows("SELECT status,deployment FROM org_mail_outbox"),[("queued","workspace-b")])
        self.assertTrue(worker.tick(replacement,clock=lambda:NOW+16))
        self.assertFalse(worker.tick(replacement,clock=lambda:NOW+17))
        self.assertEqual(len(self.adapter.posts),1)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("accepted",)])

    def test_replacement_keeps_possible_charge_after_stop_during_submission(self):
        with self.write() as db:
            self.issue(db,max_micros=60,limit_micros=60,included=False)
            self.stage(db)
        def crash():
            raise SystemExit
        self.adapter.after=crash
        with self.assertRaises(SystemExit):
            self.tick()
        self.swarm.org_shutdown.set()
        self.key.reset_mock()
        replacement=self._handover()
        self.assertFalse(worker.tick(replacement,clock=lambda:NOW+15))
        self.assertTrue(worker.tick(replacement,clock=lambda:NOW+92))
        self.assertFalse(worker.tick(replacement,clock=lambda:NOW+3600))
        self.assertEqual(self.rows("SELECT status,subject,body FROM org_mail_outbox"),[("unknown","","")])
        with store.database(self.path) as db:
            self.assertEqual(grants.view(db,NOW+92)[0]["held_micros"],60)
        self.key.assert_not_called()
        self.assertEqual(len(self.adapter.posts),1)

    def test_stop_settles_queue_even_during_active_poll(self):
        with self.write() as db:
            self.polling(db)
            db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.key.assert_not_called()
        self.assertFalse(self.adapter.posts)
        self.assertEqual(self.rows("SELECT status FROM org_mail_outbox"),[("cancelled",)])
