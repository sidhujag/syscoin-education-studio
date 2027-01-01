"""Local assigned mailbox: real operator directory, synthetic provider transport."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch

from studio.agent_store import Slot
from studio import agent_mailbox as local, agent_cloud, client_agentmail as org_mail, client_mail, agent_local
from tests.activity_fixture import register_activity_drains, track_activity_reporters
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture
from tests import test_agent_live as fixture


KEY="am_us_scoped_test_fixture_123456"
INBOX="worker@agentmail.to"
KEY_ID="key-1"
PURPOSE="Respond to approved build correspondence"
CONTACT="maintainer@example.org"
_REQUEST_HTTP=org_mail._request
_CLIENT_HTTP=client_mail._request


def sent_message(f):
    """The provider stores the submitted message independently of the worker."""
    posted,=f.sent
    subject=posted["subject"] if "subject" in posted else f.native["subject"]
    return dict(inbox_id=INBOX,message_id="sent-1",thread_id="thread-1",labels=["sent"],
                to=posted["to"],subject=subject,text=posted["text"],timestamp=f.f.now,**{"from":INBOX})


def assert_original(f,ident,direction,text):
    original=f.agent.mailbox.open(ident,purpose=PURPOSE,offset=0)
    label="recipient" if direction=="outgoing" else "claimed_sender"
    f.assertEqual((original["id"],original["source"],original["direction"],original[label]),
                  (ident,"personal_mail",direction,CONTACT))
    f.assertEqual((original["text"],original["offset"],original["next_offset"]),(text,0,None))
    f.assertTrue({"locator","content","origin","reply_allowed","reply_purpose"}.isdisjoint(original))


class Mailbox(TestCase):
    def setUp(self):
        self.f=setup_fixture(self,fixture.Live())
        self.agent=self.f.agent
        self.meta=dict(type="bearer",api_key_id=KEY_ID,inbox_id=INBOX,prefix=KEY[:12],
                       permissions={k:True for k in (*local._BASE,"message_send")})
        self.requests=[]
        self.listed=[dict(inbox_id=INBOX,email=INBOX,status="active")]
        self.sent=[]
        self.receipt_id=None
        self.address=INBOX
        self.lost=False
        self.change=None
        self.candidate=None
        self.native=None
        self.enterContext(patch.object(org_mail,"_request",side_effect=self.provider))
        self.enterContext(patch.object(agent_local,"now",side_effect=lambda:self.f.now))
        # Follow activity through a cold reopen of the same operator directory.
        self.activity=track_activity_reporters(self,owns=lambda agent:
            isinstance(agent.path,Slot) and agent.path.file.parent==self.f.f.personal)

    def provider(self,host,key,path,*,params=None,body=None,before_send=None,before_read=None):
        self.assertEqual(host,org_mail.HOST)
        self.assertEqual(key,KEY)
        if before_read is not None:
            before_read()
        self.requests.append(path)
        if path=="/v0/inboxes":
            return dict(inboxes=self.listed)
        if path=="/v0/auth/me":
            data=dict(scope_type="inbox",scope_id=self.meta["inbox_id"],inbox_id=self.meta["inbox_id"],
                      api_key_id=self.meta["api_key_id"],permissions=[k for k,v in self.meta["permissions"].items() if v])
            if self.meta.get("personal"):
                data.update(scope_type="organization",scope_id="self-org",organization_id="self-org")
            return data
        if path.endswith("/messages"):
            return dict(messages=[self.native] if self.native else [])
        if path.endswith("/messages/native"):
            return self.native
        if path.endswith("/messages/sent-lost") or self.candidate and path.endswith("/messages/"+self.candidate["message_id"]):
            return self.candidate
        if path.endswith("/send") or path.endswith("/reply"):
            if self.change:
                self.change()
            before_send()
            self.sent.append(body)
            if self.lost:
                raise OSError("simulated lost response")
            return dict(message_id=self.receipt_id or f"sent-{len(self.sent)}",thread_id="thread-1",inbox_id=self.meta["inbox_id"])
        return dict(inbox_id=self.meta["inbox_id"],email=self.address,status="active")

    def configure(self,**changes):
        options=dict(inbox=INBOX,key_id=KEY_ID,address=INBOX,value=KEY,purpose=PURPOSE,
                     recipients=[CONTACT],daily=1,confirmed=True,included=True,history_reviewed=True)
        return local.configure(self.agent,"mail",**dict(options,**changes))

    def send(self,operation="first",**changes):
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.")
        return self.agent.mailbox.send(operation,**dict(fields,**changes))

    def test_coalesced_personal_and_studio_hints_keep_both_independent_turns(self):
        from contextlib import nullcontext
        import json
        from studio import agent_arrival,agent_inference,agent_models,agent_online,org_store
        from tests.test_agent_hiring import PARENT,NOW
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="Personal mail observation.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        route="llama:coalesced-hints"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["personal_mail"],observation_wake=True))
        with self.f.f.db() as db:
            event=org_store.event(db,NOW,"owner","message","Question","Studio owner question?",peer="coordinator",notify=True)
        inbox=agent_online.Inbox()
        inbox.wake(PARENT,"chat")
        inbox.wake(PARENT,"personal-mail")
        changes=inbox.take()
        self.assertEqual(changes,{PARENT:"all-personal"})
        argv=[PARENT,"--mail"]
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.f.fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=("Studio response.",(7,3))) as model:
            self.assertEqual(inbox.respond(argv,changes),["ready"])
            model.assert_not_called()
            self.assertEqual(inbox.take(),{PARENT:"all"})
            self.assertEqual(inbox.respond(argv,{PARENT:"all"}),["completed"])
            self.assertEqual(model.call_count,1)
            self.assertEqual(inbox.respond(argv,inbox.take()),["idle"])
            model.assert_called_once()
            def consider(route,prompt,**kw):
                row,=json.loads(prompt)["local_observations"]
                self.assertEqual(row["text"],"Personal mail observation.")
                self.assertNotIn("Studio owner question?",str(row))
                return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                    consider=[dict(id=row["id"],retain=True)])),(40,12)
            model.side_effect=consider
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(model.call_count,2)
        replies=[p for p in self.f.f.sent if p["action"]=="deliver"]
        self.assertEqual([p["data"]["event"] for p in replies],[event])
        self.assertFalse(self.sent)

    def _advanced_coalesced_hint(self, *, uncertain=False):
        from contextlib import nullcontext
        import json
        from studio import agent_arrival,agent_inference,agent_models,agent_online,org_store,model
        from tests.test_agent_hiring import PARENT,NOW
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="Independent personal observation.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        route="llama:coalesced-hints"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["personal_mail"],observation_wake=True))
        with self.f.f.db() as db:
            event=org_store.event(db,NOW,"owner","message","Question","Studio owner question?",peer="coordinator",notify=True)
        inbox=agent_online.Inbox()
        inbox.wake(PARENT,"chat")
        inbox.wake(PARENT,"personal-mail")
        argv=[PARENT,"--mail"]
        def consider(route,prompt,**kw):
            row,=json.loads(prompt)["local_observations"]
            self.assertEqual(row["text"],"Independent personal observation.")
            if uncertain:
                raise model.StepError("Synthetic lost model response",uncertain=True)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=row["id"],retain=True)])),(40,12)
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.f.fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as calls:
            self.assertEqual(inbox.respond(argv,inbox.take(),advance_attention=True),
                             ["unknown" if uncertain else "completed"])
            calls.assert_called_once()
            self.assertEqual(inbox.take(),{PARENT:"all"})
            # No shared reply or another model belongs to the consumed
            # personal attention turn, including unknown provider receipts.
            self.assertFalse([p for p in self.f.f.sent if p["action"]=="deliver"])
            if not uncertain:
                calls.side_effect=None
                calls.return_value=("Studio response.",(7,3))
                self.assertEqual(inbox.respond(argv,{PARENT:"all"},advance_attention=True),["completed"])
                self.assertEqual(calls.call_count,2)
                self.assertEqual([p["data"]["event"] for p in self.f.f.sent if p["action"]=="deliver"],[event])
        self.assertFalse(self.sent)

    def test_advanced_personal_hint_preserves_coalesced_shared_turn_after_completion(self):
        self._advanced_coalesced_hint()

    def test_unknown_advanced_personal_hint_preserves_shared_turn_without_second_dispatch(self):
        self._advanced_coalesced_hint(uncertain=True)

    def test_failed_local_mailbox_hint_cannot_drop_a_coalesced_studio_message(self):
        from contextlib import nullcontext
        from studio import agent_arrival,agent_inference,agent_models,agent_online,org_store
        from tests.test_agent_hiring import PARENT,NOW
        route="llama:coalesced-mail-error"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=4,payer="own")
        self.agent.prefer(route)
        with self.f.f.db() as db:
            event=org_store.event(db,NOW,"owner","message","Question","Studio owner question?",peer="coordinator",notify=True)
        inbox=agent_online.Inbox()
        inbox.wake(PARENT,"personal-mail")
        inbox.wake(PARENT,"chat")
        argv=[PARENT,"--mail"]
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.f.fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=("Studio response.",(7,3))) as model:
            with patch.object(local.Tools,"poll",side_effect=OSError("Mailbox unavailable")):
                self.assertEqual(inbox.respond(argv,inbox.take()),["check slot"])
            model.assert_not_called()
            self.assertEqual(inbox.take(),{PARENT:"all"})
            self.assertEqual(inbox.respond(argv,{PARENT:"all"}),["completed"])
            self.assertEqual(inbox.respond(argv,inbox.take()),["idle"])
            model.assert_called_once()
        self.assertEqual([p["data"]["event"] for p in self.f.f.sent if p["action"]=="deliver"],[event])

    def test_managed_child_mailbox_push_follows_current_validated_actor(self):
        from contextlib import nullcontext
        from unittest.mock import AsyncMock
        from studio import agent_arrival,agent_online,agent_stream,agent_worker,agent_models
        from tests import test_agent_team as team
        from tests.test_agent_hiring import PARENT
        t=team.Team()
        self.addCleanup(t.doCleanups); t.setUp(); t.cohort(1)
        child,=t.workers
        child_slot,=t.slots
        self.agent=child
        self.configure(recipients=[],daily=0)
        self.assertEqual(local.socket_settings(child).inbox,INBOX)
        argv=[PARENT,"--serve-resources",str(t.f.root/"team.json")]
        args,slots,_,host=agent_worker.configuration(argv)
        inbox=agent_online.Inbox()
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="Child personal observation.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        with agent_stream.Connections(inbox.wake) as inbox.links, \
                patch.object(inbox.links,"activate") as activate, \
                patch.object(inbox.links,"_sync_mailboxes",new_callable=AsyncMock) as subscriptions, \
                patch.object(agent_arrival,"https",return_value=t.send), \
                patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(t.f.fleet)), \
                patch.object(agent_models,"complete") as model:
            count=len(self.requests)
            inbox.sync(t.f.fleet,args,slots,host)
            self.assertIn(child_slot,activate.call_args.args[0])
            self.assertEqual(set(subscriptions.await_args.args[0]),{child_slot})
            self.assertEqual(subscriptions.await_args.args[0][child_slot].inbox,INBOX)
            self.assertEqual(len(self.requests),count)  # Subscribe without polling provider.
            inbox.wake(child_slot,"personal-mail")
            self.assertEqual(inbox.respond(argv,inbox.take()),["idle"])
            model.assert_not_called()
            with child.store() as db:
                (_,item),=local.pending(db,child)
                self.assertEqual(item["preview"],"Child personal observation.")
            # An ordinary repeat notification within the read cooldown is
            # free and cannot duplicate the captured observation or infer.
            count=len(self.requests)
            inbox.wake(child_slot,"personal-mail")
            self.assertEqual(inbox.respond(argv,inbox.take()),["idle"])
            self.assertEqual(len(self.requests),count)
            child.pause()
            inbox.sync(t.f.fleet,args,slots,host)
            self.assertNotIn(child_slot,activate.call_args.args[0])
            self.assertEqual(subscriptions.await_args.args[0],{})
            inbox.wake(child_slot,"personal-mail")
            self.assertEqual(inbox.respond(argv,inbox.take()),["check slot"])
            self.assertEqual(len(self.requests),count)
            model.assert_not_called()
            self.assertFalse(self.sent)
            child.resume()
            self.assertEqual(agent_arrival.call(child,"leave",{},t.send)["state"],"left")
            inbox.sync(t.f.fleet,args,slots,host)
            self.assertNotIn(child_slot,activate.call_args.args[0])
            self.assertEqual(subscriptions.await_args.args[0],{})
            inbox.wake(child_slot,"personal-mail")
            self.assertEqual(inbox.respond(argv,inbox.take()),["check slot"])
            self.assertEqual(len(self.requests),count)
            # Explicit local-only mailbox configuration remains independent of
            # managed placement/parent sponsorship, with its own grant checks.
            local_args,local_slots,_,local_host=agent_worker.configuration([child_slot])
            inbox.sync(t.f.fleet,local_args,local_slots,local_host)
            self.assertEqual(set(subscriptions.await_args.args[0]),{child_slot})
            self.assertTrue(agent_cloud.forget_secret(child,"mail",local._PROVIDER))
            inbox.sync(t.f.fleet,local_args,local_slots,local_host)
            self.assertEqual(subscriptions.await_args.args[0],{})
            model.assert_not_called()

    def test_parallel_local_answers_still_capture_signed_studio_and_personal_mail(self):
        from contextlib import nullcontext,redirect_stdout
        from io import StringIO
        from studio import agent_arrival,agent_worker,agent_models,org_store
        from tests.test_agent_hiring import PARENT,NOW
        agent=self.agent
        self.configure(recipients=[],daily=0)
        agent.memory(enabled=True)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="New personal experience.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        with self.f.f.db() as db:
            event=org_store.event(db,NOW,"owner","message","Question","New Studio message.",
                                  peer="coordinator",notify=True)
        for i in range(3):
            agent.goal(f"Check {i}",text="Local evidence.")
        self.f.f.sent.clear()
        self.requests.clear()
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.f.fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model, \
                redirect_stdout(StringIO()):
            self.assertEqual(agent_worker.main([PARENT,"--parallel","2"]),0)
        self.assertEqual([g["state"] for g in agent.inspect()["goals"]],["completed","completed","ready"])
        self.assertEqual(model.call_count,2)
        with agent.store() as db:
            (_,item),=local.pending(db,agent)
            self.assertEqual(item["preview"],"New personal experience.")
            self.assertIn(event,[r[0] for r in db.execute(
                "SELECT event FROM arrival_observations WHERE payload IS NOT NULL")])
        self.assertEqual([m["action"] for m in self.f.f.sent if m["action"]!="presence"],["events"])
        # One provider polling pass, not one per spare local answer.
        self.assertEqual(self.requests.count("/v0/auth/me"),1)
        self.assertFalse(self.sent)

    def test_offline_inbox_larger_than_listing_cap_drains_complete_prefixes(self):
        from datetime import datetime
        self.configure(recipients=[],daily=0)
        start=self.f.now
        self.f.now+=350
        # >250 ordered messages with a tie on the first batch boundary.
        rows=[dict(inbox_id=INBOX,message_id=f"m{i}",timestamp=start+min(i+1,25) if i<27 else start+i+1,
                   labels=["received"],subject="Build report",text="Build passed.",**{"from":CONTACT}) for i in range(275)]
        listing=[]
        def provider(host,key,path,*,params=None,**kw):
            if path.endswith("/messages"):
                after=datetime.fromisoformat(params["after"].replace("Z","+00:00")).timestamp() if "after" in params else 0
                eligible=[row for row in rows if row["timestamp"]>after]
                n=int(params.get("page_token","0"));listing.append(n)
                return dict(messages=eligible[50*n:50*(n+1)],
                            next_page_token=str(n+1) if 50*(n+1)<len(eligible) else None)
            if "/messages/" in path:
                return next(row for row in rows if row["message_id"]==path.rsplit("/",1)[1])
            return self.provider(host,key,path,params=params,**kw)
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],27)
                self.assertEqual(db.execute("SELECT observed FROM personal_mail_poll").fetchone()[0],start+25)
            self.agent=type(self.agent)(self.agent.path)
            for _ in range(12):
                self.f.now+=121
                self.agent.mailbox.poll()
            with self.agent.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],275)
                self.assertEqual(db.execute("SELECT observed FROM personal_mail_poll").fetchone()[0],start+275)
                self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations WHERE pending=1").fetchone()[0],275)
            self.assertLess(max(listing),5)

    def test_exact_scope_standing_read_send_and_no_replay(self):
        self.configure()
        self.assertEqual(self.agent.mailbox.read(purpose=PURPOSE)["items"],[])
        self.assertEqual(self.send()["state"],"accepted")
        self.assertEqual(self.send()["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        with self.assertRaises(ValueError):
            self.send("another")
        with self.assertRaises(ValueError):
            self.send(text="Different message")
        with self.assertRaises(ValueError):
            self.send("other",to="elsewhere@example.org")
        self.f.now+=86401
        self.assertEqual(self.send("tomorrow")["state"],"accepted")
        self.assertEqual(len(self.sent),2)
        self.assertNotIn(KEY,str(self.agent.mailbox.status()))
        self.assertNotIn(KEY,str(self.agent.mailbox.receipt("first")))

    def test_recent_mail_history_seeks_current_generation_without_schema_writes(self):
        from studio import agent_observation_turn as attention, agent_recall, agent_store
        self.configure()
        self.assertEqual(self.send()["state"],"accepted")
        name="personal_mail_observations_recent"
        def installed(db):
            return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())
        base=self.f.now-1000
        def read():
            with self.agent.store() as db:
                db.execute("PRAGMA query_only=ON")
                ticks=[]
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    rows=attention.observations(db,self.agent,["personal_mail"],limit=12)
                finally:
                    db.set_progress_handler(None,0)
                pins={r["id"]:agent_recall.record_pin(db,r["id"],self.agent) for r in rows}
                pending=[r["id"] for r in local._observations(db,self.agent,pending=True,all_rows=True,chronological=True)]
                retained=[r["id"] for r in local._observations(db,self.agent,retained=True,all_rows=True,recent=12)]
                return rows,pins,pending,retained,len(ticks)
        with self.agent.store(write=True) as db:
            self.assertTrue(installed(db))
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mail_replies_active'").fetchone())
            policy=local._policy(db)
            mailbox,generation=local._mailbox(policy),policy["permission"]
            def row(i,mailbox=mailbox,generation=generation,*,withdrawn=False):
                text=f"Received fixture {i} 東京"
                body=local.Tools._projection(policy,dict(at=base+i%121,redacted=False,sender=CONTACT,
                    title="Café प्रश्न",text=text,_locator=f"fixture-{i}",_content=org_mail.original_stamp(base+i%121,CONTACT,text)))
                stamp=agent_store.digest(body)
                if i%2:
                    body["preview"]=text
                if i%3:
                    body["observed"]=base+i//4
                return mailbox,f"fixture-{i}",generation,None if withdrawn else agent_store.encode(body),stamp,i%2
            db.executemany("""INSERT INTO personal_mail_observations
                (mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,?)""",
                (row(i) for i in range(20)))
        small=read()
        with self.agent.store(write=True) as db:
            db.executemany("""INSERT INTO personal_mail_observations
                (mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,?)""",
                (row(i,withdrawn=i%43==0) for i in range(20,12020)))
            db.executemany("""INSERT INTO personal_mail_observations
                (mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,?)""",
                (row(12100+i,mailbox=mailbox if i%2 else "another-mailbox",
                     generation="retired-generation") for i in range(100)))
        wire=len(self.requests)
        old=read()
        self.assertEqual(len(self.requests),wire)
        self.assertEqual(len(old[0]),12)
        self.assertTrue(all(old[1].values()))
        self.assertLess(old[-1],max(40,small[-1]*3))
        # A failed capture must leave every original receipt and its cursor intact.
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Newest café",text="Current signed source.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        with patch.object(local.Tools,"_suppress",side_effect=RuntimeError("local capture interrupted")):
            with self.assertRaisesRegex(RuntimeError,"local capture interrupted"):
                self.agent.mailbox.poll()
        with self.agent.store() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
        self.assertEqual(read()[:-1],old[:-1])
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        new=read()
        with self.agent.store() as db:
            self.assertTrue(installed(db))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertEqual(new[0][0]["body"]["title"],"Newest café")
            self.assertNotIn("Current signed source.",str(new[0]))
            self.assertEqual(new[0][1:],old[0][:-1])
            self.assertEqual({key:value for key,value in new[1].items() if key in old[1]},
                             {key:old[1][key] for key in new[1] if key in old[1]})
        assert_original(self,new[0][0]["id"],"incoming","Current signed source.")
        self.assertEqual(new[2][:-1],old[2])
        self.assertEqual(new[2][-1],new[0][0]["source_id"])
        self.assertEqual(new[3],old[3])
        self.assertLess(new[-1],max(40,small[-1]*3))
        self.assertEqual(len(self.sent),1)
        # A renewal keeps the same indexed retained history. An unconsidered
        # preview still belongs only to the original permission.
        self.configure(replace=True)
        renewed=read()
        self.assertEqual([item["source_id"] for item in renewed[0]],new[3])
        self.assertEqual(len(renewed[0]),12)
        self.assertTrue(all(renewed[1].values()))
        self.assertEqual(renewed[2],[])
        self.assertEqual(renewed[3],new[3])
        self.assertLess(renewed[-1],max(70,small[-1]*5))

    def test_installed_mail_recency_index_needs_no_repeated_writer_ddl(self):
        from contextlib import contextmanager
        self.configure()
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now+1,
            labels=["received"],to=[INBOX],subject="Current source",text="Checked fixture.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        with self.agent.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' "
                                       "AND name='personal_mail_observations_recent'").fetchone())
        original=self.agent.store
        statements=[]
        @contextmanager
        def traced(*args,**kwargs):
            with original(*args,**kwargs) as db:
                db.set_trace_callback(statements.append)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
        with patch.object(self.agent,"store",traced):
            self.f.now+=1
            self.assertEqual(self.agent.mailbox.poll(),"observed")
            self.f.now+=121
            self.assertEqual(self.agent.mailbox.poll(),"idle")
            self.configure(replace=True)
        self.assertFalse([sql for sql in statements if sql.lstrip().upper().startswith("CREATE INDEX")
                          and "personal_mail_observations_recent" in sql])
        with self.agent.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE type='index' "
                                       "AND name='personal_mail_observations_recent'").fetchone())
            self.assertEqual(local._observations(db,self.agent,all_rows=True).fetchall(),[])

    def test_accepted_own_mail_is_retained_not_a_new_reply_or_wake(self):
        from studio import agent_recall
        self.configure()
        text="A synthetic outgoing report about cedar."
        self.assertEqual(self.send(text=text,subject="Cedar build")["state"],"accepted")
        self.assertEqual(self.agent.observations()["items"],[])
        record,=[row for row in self.agent.history("cedar")["personal"]["items"] if row["source"]=="personal_mail"]
        self.assertEqual((record["direction"],record["audience"]),("outgoing","mailbox"))
        ident=record["id"]
        body,=self.agent.open_observations([ident])["items"]
        self.assertEqual(body["recipient"],CONTACT)
        self.assertNotIn(text,str((record,body)))
        self.assertFalse(self.agent.history("synthetic outgoing report")["personal"]["items"])
        self.assertNotIn("reply_allowed",body)
        self.assertNotIn("reply_purpose",body)
        # A cold worker retains only a local reference. Explicitly reopen
        # the provider's original using this worker's current authority.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        self.candidate=sent_message(self)
        self.agent=Agent(self.agent.path)
        for changed in (dict(to=["other@example.org"]),dict(labels=["received"]),dict(text=text+" Changed.")):
            with self.subTest(changed=tuple(changed)), patch.dict(self.candidate,changed), self.assertRaises(org_mail.MailError):
                self.agent.mailbox.open(ident,purpose=PURPOSE)
        assert_original(self,ident,"outgoing",text)
        with TemporaryDirectory() as directory:
            archive=Path(directory)/"transfer"
            self.agent.export(archive)
            self.assertNotIn(text,archive.read_text())
            self.assertNotIn(ident,archive.read_text())
            restored=Agent.restore(Path(directory)/"restored",archive)
            self.assertEqual(restored.open_observations([ident]),{"items":[]})
            with self.assertRaises(ValueError):
                restored.mailbox.open(ident,purpose=PURPOSE)
        with self.agent.store() as db:
            self.assertTrue(agent_recall.record_pin(db,ident,self.agent))
            self.assertNotIn(text,db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
        self.agent.consume_observations([ident],retain=False)
        self.assertEqual(self.send(text=text,subject="Cedar build")["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.agent.open_observations([ident]),{"items":[]})
        requests=len(self.requests)
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(ident,purpose=PURPOSE)
        self.assertEqual(len(self.requests),requests)
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,ident,self.agent))
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations WHERE payload IS NULL").fetchone()[0],1)
        self.assertNotIn(text,str(self.f.f.sent))

    def test_received_sender_and_own_recipient_are_searchable_source_labels(self):
        from studio import agent_memory,agent_recall
        self.configure()
        outgoing="A synthetic report about cedar calibration."
        incoming="A synthetic answer about indigo calibration."
        self.assertEqual(self.send(text=outgoing,subject="Cedar calibration")["state"],"accepted")
        self.candidate=sent_message(self)
        self.f.now+=121
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Indigo calibration",text=incoming,
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        self.agent.memory(enabled=True)
        # Subject and correspondent are local search terms. The original
        # message is read from the provider only on an explicit open.
        found={}
        for topic,direction,body in (("cedar","outgoing",outgoing),("indigo","incoming",incoming)):
            row,=[item for item in self.agent.history(topic)["personal"]["items"]
                  if item["source"]=="personal_mail"]
            found[direction]=row["id"]
            exact,=self.agent.open_observations([row["id"]])["items"]
            self.assertNotIn(body,str((row,exact)))
            assert_original(self,row["id"],direction,body)
            self.assertNotIn(CONTACT,body)
            self.assertEqual(exact["recipient" if direction=="outgoing" else "claimed_sender"],CONTACT)
        self.agent.consume_observations([found["incoming"]],retain=True)
        requests=len(self.requests)
        selector=dict(query=CONTACT,cursor="",open=[])
        with self.agent.store() as db:
            page,pin=agent_recall.capture_page(db,self.agent,selector)
            by_direction={row["direction"]:row for row in page["items"]}
            self.assertEqual(set(by_direction),{"incoming","outgoing"})
            for direction,label,body in (("incoming","claimed_sender",incoming),
                                         ("outgoing","recipient",outgoing)):
                row=by_direction[direction]
                self.assertEqual((row["id"],row["source"],row["audience"],row[label]),
                                 (found[direction],"personal_mail","mailbox",CONTACT))
                self.assertNotIn(body,str(row))
                self.assertNotIn(CONTACT,row["text"])  # Attribution remains a separate label.
                self.assertNotIn("recipient" if direction=="incoming" else "claimed_sender",row)
                exact=agent_recall.model_page(db,self.agent,dict(query="",cursor="",open=[row["id"]]))
                self.assertEqual(exact["items"][0][label],CONTACT)
                self.assertNotIn("reply_allowed",exact["items"][0])
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),page)
            self.assertEqual(agent_recall.model_page(db,self.agent,selector),page)
            frame=agent_memory.conversation(db,dict(message=CONTACT),self.f.now)
            reminders={card["view"]["source_id"]:card["view"] for card in frame.cards}
            sent=reminders[found["outgoing"]]
            received=reminders[found["incoming"]]
            self.assertEqual((sent["who"],sent["direction"],sent["recipient"]),("self","outgoing",CONTACT))
            self.assertEqual((received["who"],received["direction"]),("claimed sender: "+CONTACT,"incoming"))
            self.assertNotIn("recipient",received)
            for row in db.execute("SELECT payload FROM personal_mail_observations"):
                self.assertNotIn(incoming,row[0])
                self.assertNotIn(outgoing,row[0])
        self.assertEqual(len(self.requests),requests)  # Local history only.
        assert_original(self,found["incoming"],"incoming",incoming)
        assert_original(self,found["outgoing"],"outgoing",outgoing)
        self.assertEqual(len(self.sent),1)
        self.assertNotIn(outgoing,str(self.f.f.sent))
        self.assertNotIn(incoming,str(self.f.f.sent))

    def test_considered_mail_reopens_only_the_unchanged_screened_original(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_recall
        from studio.agent import Agent
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        text="North quay weather. "+("Storm expected overnight. "*90)+"Close the pier."
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Marine advisory",text=text,**{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        pending,=self.agent.observations()["items"]
        ident=pending["id"]
        self.assertEqual(pending["text"],text[:600])
        self.agent.consume_observations([ident],retain=True)
        self.agent=Agent(self.agent.path)
        local_card,=self.agent.open_observations([ident])["items"]
        self.assertEqual((local_card["claimed_sender"],local_card["pending"]),(CONTACT,False))
        self.assertNotIn(text[:100],str(local_card))
        count=len(self.requests)
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(ident,purpose="Different purpose")
        self.assertEqual(len(self.requests),count)
        first=self.agent.mailbox.open(ident,purpose=PURPOSE)
        self.assertEqual((first["claimed_sender"],first["direction"],first["offset"]),(CONTACT,"incoming",0))
        offset=first["next_offset"]
        self.assertEqual(offset,len(first["text"]))
        # A different continuation with the same preview must not be spliced in.
        for changed in (dict(text=text[:-4]+"bay."),{"from":"other@example.org"},
                        dict(labels=["spam","received"])):
            with self.subTest(changed=tuple(changed)), patch.dict(self.native,changed), self.assertRaises(org_mail.MailError):
                self.agent.mailbox.open(ident,purpose=PURPOSE,offset=offset)
        last=self.agent.mailbox.open(ident,purpose=PURPOSE,offset=offset)
        self.assertEqual((last["id"],last["offset"],last["next_offset"]),(ident,offset,None))
        self.assertEqual(first["text"]+last["text"],text)
        with self.agent.store() as db:
            raw=db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0]
            self.assertNotIn(text[:100],raw)
            self.assertNotIn("Close the pier.",raw)
            self.assertTrue(agent_recall.record_pin(db,ident,self.agent))
        with TemporaryDirectory() as directory:
            archive=Path(directory)/"portable"
            self.agent.export(archive)
            self.assertNotIn(text[:100],archive.read_text())
            self.assertNotIn(ident,archive.read_text())
            restored=Agent.restore(Path(directory)/"restored",archive)
            self.assertEqual(restored.open_observations([ident]),{"items":[]})
        # A confirmed restriction on the original revokes the local
        # reference immediately, even on a continuation before an inbox poll.
        with patch.dict(self.native,extracted_code="123456"):
            with self.assertRaises(org_mail.MailError):
                self.agent.mailbox.open(ident,purpose=PURPOSE,offset=offset)
            self.assertEqual(self.agent.open_observations([ident]),{"items":[]})
            hidden,=self.agent.mailbox.read(purpose=PURPOSE)["items"]
            self.assertTrue(hidden["redacted"])
        self.agent=Agent(self.agent.path)
        count=len(self.requests)
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(ident,purpose=PURPOSE)
        self.assertEqual(len(self.requests),count)
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,ident,self.agent))
            self.assertIsNone(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
        self.assertFalse(self.sent)

    def test_saved_outgoing_excerpt_requires_the_original_recipient(self):
        from studio import agent_recall as recall
        self.configure()
        self.assertEqual(self.send(text="A short cedar report.",subject="Cedar update")["state"],"accepted")
        selector=dict(query="cedar",cursor="",open=[])
        sources=recall._sources
        def without_recipient(*args,**kwargs):
            for key,source,at,order,fields,meta in sources(*args,**kwargs):
                yield key,source,at,order,fields,{k:v for k,v in meta.items() if k!="recipient"}
        with self.agent.store() as db:
            with patch.object(recall,"_sources",without_recipient):
                old,pin=recall.capture_page(db,self.agent,selector)
            row,=old["items"]
            self.assertNotIn("recipient",row)
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,pin)
            fresh,current=recall.capture_page(db,self.agent,selector)
            self.assertEqual(recall.restore_page(db,self.agent,selector,current),fresh)
            self.assertEqual(fresh["items"],[dict(row,recipient=CONTACT)])
            exact=recall.exact_record(db,row["id"],self.agent)
            self.assertNotEqual(recall._record_stamp(exact),recall._record_stamp(dict(exact,recipient="else@example.org")))

    def test_exact_recovery_captures_accepted_own_mail_once(self):
        self.configure()
        text="An outgoing report about fir."
        self.lost=True
        self.assertEqual(self.send(text=text)["state"],"unknown")
        self.assertNotIn(text,str(self.agent.history("fir")))
        self.assertFalse(self.agent.history("Build")["personal"]["items"])
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],
                            subject="Build",text=text,timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        self.candidate["to"]=["other@example.org"]
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",**fields)
        self.assertNotIn(text,str(self.agent.history("fir")))
        self.assertFalse(self.agent.history("Build")["personal"]["items"])
        self.candidate["to"]=[CONTACT]
        for _ in range(2):
            self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send(text=text)["state"],"accepted")
        record,=[row for row in self.agent.history("Build")["personal"]["items"] if row["source"]=="personal_mail"]
        self.assertEqual(record["direction"],"outgoing")
        self.assertNotIn(text,str(record))
        assert_original(self,record["id"],"outgoing",text)
        self.assertEqual(self.agent.observations()["items"],[])
        self.assertEqual(len(self.sent),1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],1)
        self.assertNotIn(text,str(self.f.f.sent))

    def test_accepted_worker_reply_retains_own_mail_before_draft_compaction(self):
        text=self._commit_worker_reply()
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.candidate=sent_message(self)
        record,=[row for row in self.agent.history(CONTACT)["personal"]["items"]
                 if row["source"]=="personal_mail" and row.get("direction")=="outgoing"]
        body,=self.agent.open_observations([record["id"]])["items"]
        self.assertEqual(body["recipient"],CONTACT)
        self.assertNotIn(text,str((body,record)))
        assert_original(self,record["id"],"outgoing",text)
        self.assertNotIn("reply_allowed",body)
        self.assertEqual(len(self.sent),1)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("accepted",None))
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations WHERE pending=1").fetchone()[0],0)
        self.assertNotIn(text,str(self.f.f.sent))

    def test_receipt_after_rotation_does_not_rebind_original_outgoing_memory(self):
        self.configure()
        text="A synthetic outgoing message about larch."
        with self.agent.store() as db:
            old=local._policy(db)["permission"]
        def provider(host,key,path,**kw):
            result=self.provider(host,key,path,**kw)
            if path.endswith("/send"):
                self.configure(replace=True)
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertEqual(self.send(text=text)["state"],"accepted")
        with self.agent.store() as db:
            self.assertNotEqual(local._policy(db)["permission"],old)
            self.assertEqual(db.execute("SELECT generation FROM personal_mail_observations").fetchone()[0],old)
        self.assertFalse(self.agent.history("Build")["personal"]["items"])
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.agent.history(CONTACT)["personal"]["items"])

    def test_receipt_after_credential_retirement_does_not_create_outgoing_memory(self):
        self.configure(daily=2)
        self.assertEqual(self.send("earlier",subject="Earlier accepted",text="An earlier synthetic send.")["state"],"accepted")
        with self.agent.store() as db:
            old=local._policy(db)["permission"]
            earlier=db.execute("SELECT id,payload FROM personal_mail_observations").fetchone()
            earlier=tuple(earlier)
            self.assertIsNotNone(earlier[1])
        text="A later synthetic outgoing message about larch."
        def provider(host,key,path,**kw):
            result=self.provider(host,key,path,**kw)
            if path.endswith("/send"):
                self.assertTrue(agent_cloud.forget_secret(self.agent,"mail","agentmail"))
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertEqual(self.send("late",subject="Late acceptance",text=text)["state"],"accepted")
        with self.agent.store() as db:
            self.assertEqual(local._policy(db)["permission"],old)
            self.assertTrue(local.permission_retired(db,old))
            self.assertEqual(tuple(db.execute("SELECT state,remote FROM personal_mail_receipts ORDER BY rowid DESC LIMIT 1").fetchone()),
                             ("accepted","sent-2"))
            self.assertEqual(tuple(db.execute("SELECT id,payload FROM personal_mail_observations WHERE id=?",
                                              (earlier[0],)).fetchone()),earlier)
            late=db.execute("SELECT id,generation,payload,pending FROM personal_mail_observations WHERE id!=?",
                            (earlier[0],)).fetchone()
            late=tuple(late)
        self.configure(replace=True,daily=2)
        with self.agent.store() as db:
            renewed=local._policy(db)
            self.assertNotEqual(renewed["permission"],old)
            self.assertEqual(local._history(renewed),old)
        history=[row for row in self.agent.history(CONTACT)["personal"]["items"]
                 if row["source"]=="personal_mail" and row.get("direction")=="outgoing"]
        self.assertEqual(self.send("late",subject="Late acceptance",text=text)["state"],"accepted")
        self.assertEqual(len(self.sent),2)
        self.assertTrue(any("Earlier accepted" in row["text"] for row in history))
        self.assertEqual((late[1],late[2],late[3],len(history),"Late acceptance" in str(history)),
                         (old,None,0,1,False),history)

    def test_receipt_after_ordinary_pause_retains_admitted_outgoing_memory(self):
        self.configure()
        def provider(host,key,path,**kw):
            result=self.provider(host,key,path,**kw)
            if path.endswith("/send"):
                self.agent.pause()
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertEqual(self.send()["state"],"accepted")
        with self.agent.store() as db:
            old=local._policy(db)["permission"]
            self.assertFalse(local.permission_retired(db,old))
            self.assertIsNotNone(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
        self.agent.resume()
        history=[row for row in self.agent.history(CONTACT)["personal"]["items"]
                 if row["source"]=="personal_mail" and row.get("direction")=="outgoing"]
        self.assertEqual(len(history),1)
        self.assertEqual(self.send()["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def test_reconfiguration_stopped_during_verification_cannot_restore_mailbox(self):
        self.configure()
        self.requests.clear()
        original=self.provider
        changed=False
        def provider(host,key,path,**kw):
            nonlocal changed
            result=original(host,key,path,**kw)
            if path=="/v0/auth/me" and not changed:
                changed=True
                self.agent.mailbox.stop()
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertRaises(ValueError,self.configure,replace=True)
        self.assertTrue(changed)
        self.assertEqual(self.requests,["/v0/auth/me"])
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM personal_mailbox").fetchone())
            self.assertFalse(agent_cloud._read(db,"mail","agentmail"))
        # A new, explicitly confirmed setup after stop may proceed normally.
        self.configure()
        self.assertEqual(self.agent.mailbox.status()["purpose"],PURPOSE)

    def test_newer_mailbox_setup_wins_during_older_verification(self):
        self.configure()
        changed=False
        original=self.provider
        def provider(host,key,path,**kw):
            nonlocal changed
            result=original(host,key,path,**kw)
            if path!="/v0/auth/me" and not changed:
                changed=True
                self.configure(replace=True,purpose="New read-only approval",recipients=[],daily=0)
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertRaises(ValueError,self.configure,replace=True)
        self.assertTrue(changed)
        self.assertEqual(self.agent.mailbox.status()["purpose"],"New read-only approval")
        self.assertFalse(self.agent.mailbox.status()["send"])
        self.assertRaises(ValueError,self.send)
        self.assertFalse(self.sent)

    def test_credential_generation_retires_reconfiguration_before_commit(self):
        self.configure()
        original=self.provider
        changed=False
        def provider(host,key,path,**kw):
            nonlocal changed
            result=original(host,key,path,**kw)
            if path!="/v0/auth/me" and not changed:
                changed=True
                agent_cloud.forget_secret(self.agent,"mail","agentmail")
            return result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertRaises(ValueError,self.configure,replace=True)
        self.assertTrue(changed)
        with self.agent.store() as db:
            self.assertFalse(agent_cloud._read(db,"mail","agentmail"))
        self.assertRaises(ValueError,self.agent.mailbox.status)

    def test_wrong_scope_and_unrestricted_key_rejected_before_store(self):
        self.meta["inbox_id"]="other@agentmail.to"
        with self.assertRaises(ValueError):
            self.configure()
        self.meta["inbox_id"]=INBOX
        self.meta["permissions"]["api_key_create"]=True
        with self.assertRaises(ValueError):
            self.configure()
        self.meta["permissions"].pop("api_key_create")
        self.meta["api_key_id"]="different-key-id"
        with self.assertRaises(ValueError):
            self.configure()
        with self.agent.store() as db:
            self.assertFalse(agent_cloud._read(db,"mail","agentmail"))

    def test_repeated_native_receipt_cannot_settle_distinct_outgoing_send(self):
        self.configure(daily=3)
        # A malformed/replayed provider response returns a receipt already
        # belonging to a different accepted send.
        self.receipt_id="sent-lost"
        self.assertEqual(self.send(),dict(state="accepted",remote="sent-lost"))
        self.f.now+=1
        second="The second build passed."
        self.assertEqual(self.send("second",text=second),dict(state="unknown",remote=None))
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="accepted",remote="sent-lost"))
        self.assertEqual(self.send("second",text=second),dict(state="unknown",remote=None))
        with self.assertRaises(ValueError):
            self.send("third")
        self.assertEqual(len(self.sent),2)
        # Even matching details do not authorize reusing the first native ID
        # for the second operation. Recovery requires a distinct receipt.
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],
                            subject="Build",text=second,timestamp=self.f.now,**{"from":INBOX})
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("second",purpose=PURPOSE,to=CONTACT,subject="Build",
                                       text=second,candidate="sent-lost",confirmed=True)
        self.assertEqual(self.agent.mailbox.receipt("second"),dict(state="unknown",remote=None))
        self.assertEqual(len(self.sent),2)

    def test_native_receipt_scope_survives_reopen_and_verified_address_change(self):
        self.configure(daily=3)
        self.receipt_id="shared-native"
        self.assertEqual(self.send(),dict(state="accepted",remote="shared-native"))
        from studio.agent import Agent
        self.agent=Agent(self.agent.path)
        with self.agent.store() as db:
            columns={r[1]:r for r in db.execute("PRAGMA table_info(personal_mail_receipts)")}
            for field in ("inbox_scope","origin_permission"):
                self.assertEqual((columns[field][3],columns[field][4]),(1,None))
            self.assertEqual([r[2] for r in db.execute("PRAGMA index_info(personal_mail_receipt_native)")],
                             ["inbox_scope","remote"])
        self.address="renamed@agentmail.to"
        self.f.now+=1
        self.configure(address=self.address,daily=3,replace=True)
        text="The second distinct report passed."
        self.assertEqual(self.send("renamed",text=text),dict(state="unknown",remote=None))
        self.assertNotIn(text,str(self.agent.history("distinct")))
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="accepted",remote="shared-native"))
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                           text=text,timestamp=self.f.now,**{"from":self.address})
        self.assertEqual(self.agent.mailbox.recover("renamed",purpose=PURPOSE,to=CONTACT,subject="Build",text=text,
                                candidate="sent-lost",confirmed=True),dict(state="accepted",remote="sent-lost"))
        self.assertEqual(len(self.sent),2)
        # A genuinely distinct native inbox can have its own local ID space.
        self.meta["inbox_id"]=self.address="separate@agentmail.to"
        self.configure(inbox=self.address,address=self.address,daily=1,replace=True)
        self.assertEqual(self.send("separate"),dict(state="accepted",remote="shared-native"))
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.",
                        candidate="shared-native",confirmed=True)
        with self.agent.store() as db:
            scopes=[r[0] for r in db.execute("SELECT inbox_scope FROM personal_mail_receipts ORDER BY rowid")]
            self.assertEqual(scopes[0],scopes[1]); self.assertNotEqual(scopes[1],scopes[2])
            self.assertTrue(all(len(scope)==64 for scope in scopes))
        self.assertEqual(len(self.sent),3)

    def test_native_daily_cap_does_not_reset_when_verified_address_changes(self):
        self.configure(daily=1)
        self.assertEqual(self.send()["state"],"accepted")
        self.address="renamed@agentmail.to"
        self.configure(address=self.address,daily=1,replace=True)
        with self.assertRaises(ValueError):
            self.send("later")
        self.assertEqual(len(self.sent),1)
        self.f.now+=86401
        self.assertEqual(self.send("later")["state"],"accepted")
        self.assertEqual(len(self.sent),2)

    def test_unresolved_native_inbox_address_change_requires_exact_original_sender(self):
        self.configure(daily=3)
        self.lost=True
        text="The original cedar report passed."
        self.assertEqual(self.send(text=text)["state"],"unknown")
        self.address="renamed@agentmail.to"
        self.f.now+=1
        self.configure(address=self.address,daily=3,replace=True)
        with self.assertRaises(ValueError):
            self.send("later")
        self.assertEqual(len(self.sent),1)
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text=text,timestamp=self.f.now-1,**{"from":self.address})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",**fields)
        self.candidate["from"]=INBOX
        self.assertEqual(self.agent.mailbox.recover("first",**fields),dict(state="accepted",remote="sent-lost"))
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        # Recovery settles the old receipt but never rebinds its outgoing
        # plaintext into the new address/permission's private history.
        self.assertNotIn(text,str(self.agent.history("cedar")))
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
        self.lost=False
        self.receipt_id="sent-lost"
        self.assertEqual(self.send("later",text="A new report.")["state"],"unknown")
        self.assertEqual(len(self.sent),2)

    def test_same_address_recovery_cannot_rebind_original_permission_history(self):
        self._recovery_cannot_rebind_original_permission_history([INBOX])

    def test_address_rename_and_return_cannot_rebind_original_permission_history(self):
        self._recovery_cannot_rebind_original_permission_history(["renamed@agentmail.to",INBOX])

    def _recovery_cannot_rebind_original_permission_history(self, addresses):
        self.configure(daily=3)
        self.lost=True
        text="An outgoing synthetic spruce report."
        self.assertEqual(self.send(text=text)["state"],"unknown")
        with self.agent.store() as db:
            original=local._policy(db)["permission"]
        for address in addresses:
            self.address=address
            self.f.now+=1
            self.configure(address=address,replace=True,daily=3)
        self.assertEqual(self.address,INBOX)
        with self.agent.store() as db:
            self.assertNotEqual(local._policy(db)["permission"],original)
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text=text,timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertNotIn(text,str(self.agent.history("spruce")))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT origin_permission FROM personal_mail_receipts").fetchone()[0],original)
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
        self.assertEqual(len(self.sent),1)
        self.lost=False
        self.assertEqual(self.send("later",text="A new generation report.")["state"],"accepted")
        self.assertEqual(len(self.sent),2)

    def test_unknown_receipt_requires_original_permission_before_lookup(self):
        self.configure(daily=3)
        self.lost=True
        text="An outgoing historical cedar report."
        self.assertEqual(self.send(text=text)["state"],"unknown")
        with self.agent.store(write=True) as db:
            permission=db.execute("SELECT origin_permission FROM personal_mail_receipts").fetchone()[0]
            db.execute("UPDATE personal_mail_receipts SET origin_permission=''")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text=text,timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        start=len(self.requests)
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",**fields)
        self.assertFalse(any("/messages/" in path for path in self.requests[start:]))
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="unknown",remote=None))
        self.assertNotIn(text,str(self.agent.history("cedar")))
        with self.agent.store(write=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
            db.execute("UPDATE personal_mail_receipts SET origin_permission=?",(permission,))
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def test_recovery_requires_typed_exact_sent_label(self):
        self.configure(daily=3)
        self.lost=True
        self.assertEqual(self.send()["state"],"unknown")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=[],to=[CONTACT],subject="Build",
                            text="The build passed.",timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.",candidate="sent-lost",confirmed=True)
        for labels in ("not-sent", "sent", {"sent":True}, ["sent",123], ["not-sent"],
                       ["sent","received"], ["draft","sent"]):
            self.candidate["labels"]=labels
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                self.agent.mailbox.recover("first",**fields)
            self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="unknown",remote=None))
            with self.agent.store() as db:
                self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
            with self.assertRaises(ValueError):
                self.send("later")
            self.assertEqual(len(self.sent),1)
        self.candidate["labels"]=["sent"]
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def _tls_stop(self, target, invoke, *, revoke=None, expected=None):
        """Actual HTTPS adapter, inert transport: stop during handshake, before HTTP."""
        import json
        from urllib.parse import urlsplit, parse_qs
        attempts, sent = [], []
        def connection(host, timeout):
            attempts.append(len(attempts)+1)
            number=attempts[-1]
            connected=False
            client=MagicMock()
            def connect():
                nonlocal connected
                if not connected and number==target:
                    (revoke or self.agent.mailbox.stop)()
                connected=True
            def request(method,path,*,body,headers):
                if not connected:  # http.client's implicit connection on old paths.
                    connect()
                sent.append(number)
                self.assertEqual(method,"GET")
                self.assertEqual(headers["Authorization"],"Bearer "+KEY)
                parsed=urlsplit(path)
                data=self.provider(host,KEY,parsed.path,params=parse_qs(parsed.query) or None)
                reply=client.getresponse.return_value.__enter__.return_value
                reply.status=200
                reply.read.return_value=json.dumps(data).encode()
            client.connect.side_effect=connect
            client.request.side_effect=request
            return client
        with patch.object(client_mail,"_request",side_effect=_CLIENT_HTTP), patch.object(org_mail,"_request",side_effect=_REQUEST_HTTP), patch.object(org_mail,"HTTPSConnection",side_effect=connection):
            if expected is None:
                with self.assertRaises(ValueError):
                    invoke()
            else:
                self.assertEqual(invoke(),expected)
        self.assertIn(target,attempts)
        self.assertNotIn(target,sent,"Revoked credential was still transmitted after TLS")
        self.assertEqual(attempts[-1],target)

    def test_mailbox_read_stop_during_every_tls_boundary(self):
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="Private mailbox observation.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        # /auth/me, verify identity, read identity, list, exact message detail.
        for target in range(1,6):
            with self.subTest(target=target):
                self.configure(recipients=[],daily=0,replace=True)
                self._tls_stop(target,lambda:self.agent.mailbox.read(purpose=PURPOSE))

    def test_self_owned_verify_rotation_during_tls_cannot_reanimate_old_generation(self):
        self.meta["personal"]=True
        self.configure(self_owned=True,key_id=None,recipients=[],daily=0)
        def replace():
            # Even reinstating the exact original bytes cannot revive the
            # old verified policy after an intermediate key replacement.
            agent_cloud.put_secret(self.agent,"mail","agentmail",KEY+"-replacement",replace=True)
            agent_cloud.put_secret(self.agent,"mail","agentmail",KEY,replace=True)
        self._tls_stop(2,lambda:self.agent.mailbox.read(purpose=PURPOSE),revoke=replace)
        self.configure(self_owned=True,key_id=None,recipients=[],daily=0,replace=True)
        self.assertEqual(self.agent.mailbox.read(purpose=PURPOSE)["items"],[])

    def test_original_send_cannot_read_replacement_mailbox_after_cursor(self):
        from contextlib import contextmanager
        from studio.agent import Agent
        self.configure()
        original=Agent.store
        replacement="second@agentmail.to"
        changed=[]

        @contextmanager
        def opened(agent,write=False):
            statements=[]
            with original(agent,write=write) as db:
                db.set_trace_callback(statements.append)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
            # The actual old inbox's cursor was read after checking its
            # allowance. Replace it after that transaction, before any
            # subsequent transport, with a genuine verified distinct inbox.
            if not changed and any("SELECT cursor FROM personal_mail_poll" in q for q in statements):
                changed.append(True)
                self.meta.update(inbox_id=replacement,api_key_id="key-2")
                self.address=replacement
                self.listed=[dict(inbox_id=replacement,email=replacement,status="active")]
                self.configure(inbox=replacement,key_id="key-2",address=replacement,replace=True)
                self.requests.clear()

        with patch.object(Agent,"store",opened):
            with self.assertRaises(ValueError):
                self.send()
        self.assertEqual(changed,[True])
        self.assertEqual(self.requests,[])
        self.assertFalse(self.sent)
        self.assertIsNone(self.agent.mailbox.receipt("first"))
        # The replacement is fully usable by a fresh deliberate current
        # operation; the old operation never reads or reserves against it.
        self.assertEqual(self.send("fresh")["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertTrue(any("second%40agentmail.to/messages" in p for p in self.requests))

    def test_send_preflight_stop_during_tls_is_definitively_unsent(self):
        self.configure()
        # Initial two key checks + four suppression reads precede the
        # original inbox verification for send, after local reservation.
        self._tls_stop(7,self.send,expected=dict(state="refused",remote=None))
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="refused",remote=None))
        self.assertFalse(self.sent)

    def test_recovery_stop_during_exact_receipt_tls_without_resend(self):
        self.configure()
        self.lost=True
        self.assertEqual(self.send()["state"],"unknown")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
            text="The build passed.",timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.",candidate="sent-lost",confirmed=True)
        self._tls_stop(3,lambda:self.agent.mailbox.recover("first",**fields))
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="unknown",remote=None))
        self.configure()
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def test_native_recovery_rechecks_current_permission_before_adopting(self):
        self.configure()
        self.lost=True
        self.assertEqual(self.send()["state"],"unknown")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text="The build passed.",timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.",candidate="sent-lost",confirmed=True)
        def revoked(host,key,path,**kwargs):
            result=self.provider(host,key,path,**kwargs)
            if path.endswith("/messages/sent-lost"):
                self.agent.mailbox.stop()
            return result
        with patch.object(org_mail,"_request",side_effect=revoked):
            with self.assertRaises(ValueError):
                self.agent.mailbox.recover("first",**fields)
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="unknown",remote=None))
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
        self.configure()
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def test_reconfiguration_cannot_adopt_an_accepted_receipt_without_its_native_scope(self):
        self.configure(daily=3)
        self.assertEqual(self.send(),dict(state="accepted",remote="sent-1"))
        with self.agent.store(write=True) as db:
            db.execute("UPDATE personal_mail_receipts SET inbox_scope=''")
        self.configure(replace=True)
        start=len(self.requests)
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",purpose=PURPOSE,to=CONTACT,subject="Build",
                    text="The build passed.",candidate="sent-1",confirmed=True)
        self.assertFalse(any("/messages/" in path for path in self.requests[start:]))
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT inbox_scope,state,remote FROM personal_mail_receipts").fetchone()),
                             ("","accepted","sent-1"))
        self.assertEqual(len(self.sent),1)

    def test_uncertain_send_holds_new_request_across_same_mailbox_reconfiguration(self):
        self.configure()
        self.lost=True
        self.assertEqual(self.send()["state"],"unknown")
        self.assertEqual(self.send()["state"],"unknown")
        self.configure(replace=True)
        self.f.now+=local._CLAIM_AGE+1
        with self.assertRaises(ValueError):
            self.send("later")
        self.assertEqual(len(self.sent),1)

    def test_cold_pre_dispatch_reservation_cannot_block_fresh_send(self):
        from studio.agent import Agent
        class WorkerExit(BaseException):
            pass
        self.configure()
        def interrupted():
            raise WorkerExit()
        self.change=interrupted
        with self.assertRaises(WorkerExit):
            self.send()
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="reserved",remote=None))
        self.assertFalse(self.sent)
        self.agent=Agent(self.agent.path)
        self.change=None
        self.f.now+=local._CLAIM_AGE-1
        with self.assertRaises(ValueError):
            self.send("later")
        self.f.now+=1
        self.assertEqual(self.send("later")["state"],"accepted")
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(len(self.sent),1)

    def test_exact_stale_reservation_replay_settles_without_provider(self):
        class WorkerExit(BaseException):
            pass
        self.configure()
        self.change=lambda: (_ for _ in ()).throw(WorkerExit())
        with self.assertRaises(WorkerExit):
            self.send()
        self.f.now+=local._CLAIM_AGE
        count=len(self.requests)
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="reserved",remote=None))
        with self.assertRaises(ValueError):
            self.send(text="Another body")
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="refused",remote=None))
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(len(self.requests),count)
        self.assertFalse(self.sent)

    def test_stale_pre_dispatch_claim_cannot_send_after_fresh_claim(self):
        self.configure()
        def overtaken():
            self.change=None
            self.f.now+=local._CLAIM_AGE
            self.assertEqual(self.send("later")["state"],"accepted")
        self.change=overtaken
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(self.agent.mailbox.receipt("first"),dict(state="refused",remote=None))
        self.assertEqual(len(self.sent),1)

    def test_transport_failure_before_dispatch_is_not_unknown(self):
        self.configure()
        def unavailable():
            raise OSError("transport failed before authorization")
        self.change=unavailable
        self.assertEqual(self.send()["state"],"refused")
        self.assertFalse(self.sent)
        self.change=None
        self.assertEqual(self.send("later")["state"],"accepted")
        self.assertEqual(self.send()["state"],"refused")
        self.assertEqual(len(self.sent),1)

    def test_positive_original_provider_receipt_recovers_without_sending(self):
        self.configure()
        self.lost=True
        self.assertEqual(self.send()["state"],"unknown")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],
                            subject="Build",text="The build passed.",timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text="The build passed.",
                    candidate="sent-lost",confirmed=True)
        self.candidate["to"]=["other@example.org"]
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",**fields)
        self.candidate["to"]=[CONTACT]
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send()["state"],"accepted")
        self.assertEqual(len(self.sent),1)

    def test_local_stop_at_dispatch_prevents_send(self):
        self.configure()
        self.change=self.agent.mailbox.stop
        self.assertEqual(self.send()["state"],"refused")  # known local refusal before dispatch
        self.assertEqual(self.sent,[])
        with self.assertRaises(ValueError):
            self.agent.mailbox.read(purpose=PURPOSE)

    def test_read_only_account_cannot_send_and_stale_seat_cannot_read(self):
        self.meta["permissions"].pop("message_send")
        self.configure(recipients=[],daily=0,placement_bound=True)
        self.assertEqual(self.agent.mailbox.read(purpose=PURPOSE)["items"],[])
        with self.assertRaises(ValueError):
            self.send()
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET reference='changed'")
        with self.assertRaises(ValueError):
            self.agent.mailbox.read(purpose=PURPOSE)
        self.assertFalse(self.sent)

    def test_sender_optout_record_cannot_be_lost_on_reapproval(self):
        self.configure()
        from studio import client_mail_send as org_outbound
        row=dict(id="optout",at=self.f.now,redacted=True,sender="",title="Private",text="Withheld",
                 _optout=org_outbound._hash(INBOX,CONTACT))
        with patch.object(org_mail,"read",return_value=dict(account_id=INBOX,handle=INBOX,items=[row])):
            self.agent.mailbox.read(purpose=PURPOSE)
        self.configure(replace=True)
        with self.assertRaises(ValueError):
            self.send()
        self.assertFalse(self.sent)

    def test_worker_polls_locally_without_inference_then_explicit_attention(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_inference,agent_models,agent_observation_turn,agent_cloud
        self.meta["permissions"].pop("api_key_read")  # Aster's actual three-name effective scope.
        self.configure(recipients=[],daily=0)  # Optional provider send bit does not widen local policy.
        self.f.now+=1
        body="Jasper build finished."
        incoming=dict(id="native-message",source="a"*64,at=self.f.now,redacted=False,
                      sender=CONTACT,title="Review complete",text=body)
        sent_before=len(self.f.f.sent)
        path=self.agent.path
        class Fleet(agent_cloud.Fleet):
            def slot(_,name): return path
        route="llama:mail-attention"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        with patch.object(org_mail,"read",return_value=dict(account_id=INBOX,handle=INBOX,items=[incoming])) as read, \
             patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model, \
             patch("studio.agent_peer_work.advance",return_value="idle"), \
             patch("studio.agent_placement.idle",return_value="idle"), \
             patch("studio.agent_anam_provision.coordinator",return_value="idle"), \
             patch("studio.agent_initiative.idle",return_value="idle"):
            fleet=Fleet(None,None)
            self.assertEqual(fleet.tick(["agent"])["agent"],"idle")
            self.assertEqual(read.call_count,1)
            model.assert_not_called()
            self.f.now+=121
            self.assertEqual(fleet.tick(["agent"])["agent"],"idle")
            with self.agent.store() as db:
                self.assertEqual(len(local.pending(db,self.agent)),1)
            self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
            def decide(route,prompt,**kw):
                packet=json.loads(prompt)
                self.assertEqual(packet["local_observations"][0]["text"],body)
                self.assertEqual(packet["local_observations"][0]["claimed_sender"],CONTACT)
                return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                    consider=[dict(id=packet["local_observations"][0]["id"],retain=True)])),(40,12)
            model.side_effect=decide
            self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(model.call_count,1)
            self.assertEqual(agent_observation_turn.wake(self.agent),"idle")
            with self.agent.store() as db:
                self.assertFalse(local.pending(db,self.agent))
            with TemporaryDirectory() as directory:
                archive=Path(directory)/"copy"
                self.agent.export(archive)
                self.assertNotIn(body,archive.read_text())
        self.assertFalse(any(body in str(m) for m in self.f.f.sent[sent_before:]))
        self.assertFalse(self.sent)

    def _commit_worker_reply(self):
        import json
        from studio import agent_inference,agent_models,agent_observation_turn
        self.configure(recipients=[],reply_inbound=True,daily=1)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build question",text="Which example applies here?",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        route="llama:reply-attention"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
        self.agent.memory(enabled=True)
        reply="The next example uses Juniper."
        def choose(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],mail_reply=dict(id=item["id"],text=reply))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(model.call_count,1)
        self.assertFalse(self.sent)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("ready",reply))
        for i in range(7):
            self.agent.goal(f"Check {i}",text="Local work.",local_only=True)
        return reply

    def test_continuous_normal_worker_settles_committed_reply_without_waiting_for_idle(self):
        from studio import agent_models
        from tests.test_agent_hiring import PARENT
        reply=self._commit_worker_reply()
        fleet=self.f.f.fleet
        self.agent.pause()
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(fleet.tick([PARENT],peers={PARENT:self.f.f.send})[PARENT],"paused")
            model.assert_not_called()
        self.assertFalse(self.sent)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_replies").fetchone()[0],"ready")
        self.agent.resume()
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            for _ in range(3):
                self.assertEqual(fleet.tick([PARENT],peers={PARENT:self.f.f.send})[PARENT],"completed")
            self.assertEqual(model.call_count,3)
        self.assertEqual(len(self.sent),1)
        self.assertEqual((self.sent[0]["to"],self.sent[0]["text"]),([CONTACT],reply))
        self.assertEqual(self.agent.inspect()["goals"][-1]["state"],"ready")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("accepted",None))

    def _idle_committed_reply(self):
        from studio.agent import Agent
        from tests.test_agent_hiring import PARENT
        self._commit_worker_reply()
        cold=Agent(self.agent.path)
        # A direct run exercises local goals without sending the committed
        # mail. The next independent worker poll has just that reply to settle.
        for _ in range(7):
            self.assertEqual(cold.run()["state"],"completed")
        self.assertEqual(cold.run()["state"],"idle")
        self.assertFalse(self.sent)
        return cold, self.f.f.fleet, PARENT

    def test_idle_committed_reply_reports_withdrawal_not_completion(self):
        from contextlib import nullcontext,redirect_stdout
        from io import StringIO
        import json
        from studio import agent_arrival,agent_worker,agent_models
        cold,fleet,name=self._idle_committed_reply()
        cold.mailbox.stop()
        output=StringIO()
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",side_effect=AssertionError("No new model.")),redirect_stdout(output):
            self.assertEqual(agent_worker.main([name]),1)
        self.assertEqual(json.loads(output.getvalue()),{"states":["held"]})
        self.assertFalse(self.sent)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("held",None))
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_receipts").fetchone())

    def test_idle_committed_reply_reports_known_refusal_not_completion(self):
        from studio import agent_models
        cold,fleet,name=self._idle_committed_reply()
        # This exact provider refusal proves no send. The durable original
        # receipt is terminal; nothing is retried on the next poll.
        def refused():
            raise client_mail.Refused("Synthetic provider refusal.")
        self.change=refused
        with patch.object(agent_models,"complete",side_effect=AssertionError("No new model.")):
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"held")
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"idle")
        self.assertFalse(self.sent)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("refused",None))
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"refused")

    def test_idle_committed_reply_reports_positive_receipt_once(self):
        from studio import agent_models
        cold,fleet,name=self._idle_committed_reply()
        with patch.object(agent_models,"complete",side_effect=AssertionError("No new model.")):
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"completed")
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"idle")
        self.assertEqual(len(self.sent),1)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("accepted",None))
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"accepted")

    def _decline_during_reply_interruption(self, *, after_send):
        import json, sqlite3
        from itertools import count
        from studio import agent_arrival, agent_models
        from tests.test_agent_hiring import NOW
        cold,fleet,name=self._idle_committed_reply()
        cold.goal("Review an independent proposal",text="A local proposal.")
        states=[]
        clock=count(NOW*1000)
        send=agent_arrival.report_activity
        def report(agent,transport,state,**options):
            options["clock"]=lambda:next(clock)*1_000_000
            receipt=send(agent,transport,state,**options)
            states.append((state,receipt["accepted"]))
            return receipt
        def tick():
            result=fleet.tick([name],peers={name:self.f.f.send})[name]
            self.activity.drain()
            return result
        failure=(patch.object(local,"_settle_reply_claim",side_effect=sqlite3.OperationalError("commit lost"))
                 if after_send else patch.object(local,"_reply_current",side_effect=OSError("read interrupted")))
        reply=json.dumps(dict(action="decline",text="No local action.",next="keep")),(9,3)
        with patch.object(agent_arrival,"report_activity",side_effect=report), \
                patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=reply) as model:
            with failure:
                self.assertEqual(tick(),"check slot" if after_send else "help")
            self.assertEqual(states[-1],("unknown" if after_send else "waiting",True))
            self.assertEqual(len(self.sent),int(after_send))
            with cold.store() as db:
                operation,state=db.execute("SELECT operation,state FROM personal_mail_replies").fetchone()
                self.assertEqual(state,"sending" if after_send else "ready")
            if after_send:
                self.assertEqual(tick(),"idle")  # The existing claim still owns the action.
                self.assertEqual(states[-1],("waiting",True))
                self.f.now+=local._CLAIM_AGE+1
                # Advance both synthetic presence clocks with the original claim timeout.
                from tests import test_agent_hiring
                later=NOW+local._CLAIM_AGE+1
                self.enterContext(patch.object(test_agent_hiring,"NOW",later))
                clock=count(later*1000)
            self.assertEqual(tick(),"completed")
            self.assertEqual(states[-1],("idle",True))
            model.assert_called_once()
        self.assertEqual(len(self.sent),1)
        with cold.store() as db:
            self.assertEqual(tuple(db.execute("SELECT operation,state FROM personal_mail_replies").fetchone()),
                             (operation,"accepted"))

    def test_decline_during_reply_read_failure_waits_until_dispatch(self):
        self._decline_during_reply_interruption(after_send=False)

    def test_decline_during_reply_commit_failure_waits_until_reconciliation(self):
        self._decline_during_reply_interruption(after_send=True)

    def test_idle_committed_reply_unknown_receipt_does_not_retry(self):
        from studio import agent_models
        cold,fleet,name=self._idle_committed_reply()
        self.lost=True
        with patch.object(agent_models,"complete",side_effect=AssertionError("No new model.")):
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"waiting")
            self.assertEqual(fleet.tick([name],peers={name:self.f.f.send})[name],"idle")
        self.assertEqual(len(self.sent),1)
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_replies").fetchone()[0],"unknown")
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"unknown")

    def test_cold_committed_reply_releases_only_its_unstarted_reservation(self):
        from studio.agent import Agent
        class WorkerExit(BaseException):
            pass
        self._commit_worker_reply()
        self.change=lambda: (_ for _ in ()).throw(WorkerExit())
        with self.assertRaises(WorkerExit):
            self.agent.mailbox.dispatch_reply()
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_replies").fetchone()[0],"sending")
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"reserved")
        self.assertFalse(self.sent)
        self.agent=Agent(self.agent.path)
        self.change=None
        self.f.now+=local._CLAIM_AGE
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"refused")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("refused",None))
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"refused")
        self.assertFalse(self.sent)

    def test_cold_reply_dispatch_seeks_active_states_after_real_approval(self):
        from contextlib import contextmanager
        from studio import agent_models
        from studio.agent import Agent
        with patch.object(local,"approve_reply",side_effect=RuntimeError("Lost approval")), \
                self.assertRaisesRegex(RuntimeError,"Lost approval"):
            self._commit_worker_reply()
        cold=Agent(self.agent.path)
        with cold.store(write=True) as db:
            sample=dict(db.execute("SELECT * FROM personal_mail_replies").fetchone())
            self.assertEqual(sample["state"],"draft")
            fields=list(sample)
            # Retained reply shapes never authorize dispatch of another body.
            for group,state in enumerate(("accepted","held","refused","unknown","draft")):
                def archived(i):
                    key=f"reply-archive-{group}-{i}"
                    row=dict(sample,operation=key,goal=key,decision=key,observation=100000+group*2400+i,
                             state=state,body=sample["body"] if state in ("unknown","draft") else None)
                    return tuple(row[k] for k in fields)
                db.executemany(f"INSERT INTO personal_mail_replies({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                               (archived(i) for i in range(2400)))

        def indexed(db):
            return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='personal_mail_replies_active'").fetchone())

        def idle_work():
            ticks=[]
            original=Agent.store
            @contextmanager
            def counted(agent,write=False):
                with original(agent,write=write) as db:
                    before=db.total_changes
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try:
                        yield db
                    finally:
                        db.set_progress_handler(None,0)
                        self.assertEqual(db.total_changes,before)
            with patch.object(Agent,"store",counted):
                self.assertEqual(cold.mailbox.dispatch_reply(),"idle")
            return len(ticks)

        # Idle dispatch must already be sparse before the first approval.
        self.assertLess(idle_work(),40)
        with cold.store() as db:
            self.assertTrue(indexed(db))
        approval=local.approve_reply
        def interrupted(*args,**kwargs):
            approval(*args,**kwargs)
            raise RuntimeError("Approval rollback")
        with patch.object(agent_models,"complete",side_effect=AssertionError("No repeated inference")):
            with patch.object(local,"approve_reply",interrupted),self.assertRaisesRegex(RuntimeError,"Approval rollback"):
                cold.run()
            with cold.store() as db:
                self.assertTrue(indexed(db))
                self.assertEqual(dict(db.execute("SELECT * FROM personal_mail_replies WHERE operation=?",
                                                (sample["operation"],)).fetchone()),sample)
            self.assertEqual(Agent(cold.path).run()["state"],"completed")
        with cold.store(write=True) as db:
            self.assertTrue(indexed(db))
            for i,claimed in enumerate((self.f.now+1000,self.f.now-local._CLAIM_AGE,self.f.now-local._CLAIM_AGE-1)):
                row=dict(sample,operation=f"old-claim-{i}",goal=f"old-claim-{i}",decision=f"old-claim-{i}",
                         observation=200000+i,state="sending",claimed=claimed)
                db.execute(f"INSERT INTO personal_mail_replies({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",
                           tuple(row[k] for k in fields))
        # Retire earlier expired claims in original row order before the
        # genuine committed ready reply. A future claim remains untouched.
        for i in (1,2):
            self.assertEqual(Agent(cold.path).mailbox.dispatch_reply(),"held")
            with cold.store() as db:
                self.assertEqual(db.execute("SELECT state FROM personal_mail_replies WHERE operation=?",
                                            (f"old-claim-{i}",)).fetchone()[0],"held")
            self.assertFalse(self.sent)
        self.assertEqual(Agent(cold.path).mailbox.dispatch_reply(),"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0]["text"],sample["body"])
        self.assertLess(idle_work(),40)
        self.assertEqual(len(self.sent),1)
        with cold.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_replies WHERE operation='old-claim-0'").fetchone()[0],"sending")
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies WHERE operation=?",
                                             (sample["operation"],)).fetchone()),("accepted",None))

    def test_stale_committed_claim_fences_its_late_reservation(self):
        self._commit_worker_reply()
        start=local.Tools._start
        first=True
        def delay(tool,purpose):
            nonlocal first
            if first:
                first=False
                self.f.now+=local._CLAIM_AGE-1
            return start(tool,purpose)
        def overtaken():
            self.f.now+=1
            with self.agent.store() as db:
                claim=db.execute("SELECT claimed FROM personal_mail_replies").fetchone()[0]
                created=db.execute("SELECT created FROM personal_mail_receipts").fetchone()[0]
                self.assertEqual(self.f.now-claim,local._CLAIM_AGE)
                self.assertEqual(self.f.now-created,1)
            self.assertEqual(self.agent.mailbox.dispatch_reply(),"refused")
        self.change=overtaken
        with patch.object(local.Tools,"_start",delay):
            self.assertEqual(self.agent.mailbox.dispatch_reply(),"refused")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertFalse(self.sent)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_receipts").fetchone()[0],"refused")
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("refused",None))

    def test_busy_worker_never_dispatches_a_committed_reply_after_local_revocation(self):
        from studio import agent_models
        from tests.test_agent_hiring import PARENT
        self._commit_worker_reply()
        self.agent.mailbox.stop()
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(self.f.f.fleet.tick([PARENT],peers={PARENT:self.f.f.send})[PARENT],"completed")
            self.assertEqual(model.call_count,1)
        self.assertFalse(self.sent)
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("held",None))
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_receipts").fetchone())

    def test_parallel_worker_settles_committed_reply_once_even_when_ack_lost(self):
        from contextlib import nullcontext,redirect_stdout
        from io import StringIO
        from studio import agent_arrival,agent_worker,agent_models
        from tests.test_agent_hiring import PARENT
        reply=self._commit_worker_reply()
        self.lost=True
        with patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.f.f.fleet)), \
                patch.object(agent_arrival,"https",return_value=self.f.f.send), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model,redirect_stdout(StringIO()):
            for _ in range(3):
                self.assertEqual(agent_worker.main([PARENT,"--parallel","2"]),0)
            self.assertEqual(model.call_count,6)
        self.assertEqual(len(self.sent),1)
        self.assertEqual((self.sent[0]["to"],self.sent[0]["text"]),([CONTACT],reply))
        self.assertEqual(self.agent.inspect()["goals"][-1]["state"],"ready")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM personal_mail_replies").fetchone()[0],"unknown")
            self.assertEqual([r[0] for r in db.execute("SELECT state FROM personal_mail_receipts")],["unknown"])

    def test_explicit_model_reply_is_isolated_and_not_a_portable_draft(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_inference,agent_models,agent_observation_turn
        self.configure(recipients=[],reply_inbound=True,daily=1)
        self.f.now+=1
        # Standing authenticated inbound reply permits no unsolicited sends.
        with self.assertRaises(ValueError):
            self.send()
        reply="The next example uses Juniper."
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
                         labels=["received"],to=[INBOX],subject="Build question",text="Which example applies here?",
                         authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        route="llama:reply-attention"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
        self.agent.memory(enabled=True,profile="Sensitive notebook profile.")
        def choose(route,prompt,**kw):
            data=json.loads(prompt)
            self.assertIn("Sensitive notebook profile.",data["your_memory"]["profile"])
            self.assertNotIn(CONTACT,prompt)
            item,=data["local_observations"]
            self.assertTrue(item["reply_allowed"])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],mail_reply=dict(id=item["id"],text=reply))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            self.assertEqual(self.agent.run()["state"],"completed")
        self.assertFalse(self.sent)
        with self.agent.store() as db:
            row=db.execute("SELECT body,state FROM personal_mail_replies").fetchone()
            self.assertEqual(tuple(row),(reply,"ready"))
            self.assertNotIn(reply,str([tuple(r) for r in db.execute("SELECT text,proposed FROM agent_model_runs")]))
        with TemporaryDirectory() as directory:
            archive=Path(directory)/"copy"
            self.agent.export(archive)
            self.assertNotIn(reply,archive.read_text())
            self.assertNotIn("Sensitive notebook profile.",archive.read_text())
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0]["to"],[CONTACT])
        self.assertEqual(self.sent[0]["text"],reply)
        self.assertFalse(any(reply in str(m) for m in self.f.f.sent))

    def test_changed_screened_source_withdraws_pending_and_committed_reply(self):
        import json
        from studio import agent_inference,agent_models,agent_observation_turn
        self.configure(recipients=[],reply_inbound=True,daily=1)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
                         labels=["received"],to=[INBOX],subject="Build question",text="Which example applies here?",
                         authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        route="llama:source-change"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
        def choose(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],mail_reply=dict(id=item["id"],text="The next example uses Juniper."))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            self.assertEqual(self.agent.run()["state"],"completed")
        self.native["extracted_code"]="private"
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT pending,payload FROM personal_mail_observations").fetchone()),(0,None))
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("held",None))
        # The provider can no longer resurrect that source by showing an older copy.
        del self.native["extracted_code"]
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertFalse(self.sent)

    def test_private_answer_cannot_be_copied_to_portable_model_result(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_inference,agent_models,agent_observation_turn
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        private="A unique private mailbox answer."
        item=dict(id="source",source="b"*64,at=self.f.now,redacted=False,
                  sender=CONTACT,title="Build",text=private)
        with patch.object(org_mail,"read",return_value=dict(account_id=INBOX,handle=INBOX,items=[item])):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
        route="llama:mail-private"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
        def choose(route,prompt,**kw):
            row,=json.loads(prompt)["local_observations"]
            return json.dumps(dict(action="answer",text=private,next="keep",
                consider=[dict(id=row["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            self.assertEqual(self.agent.run()["state"],"completed")
        # A natural private thought is valid, but is never portable or sent.
        with self.agent.store() as db:
            receipt, = db.execute("SELECT state,scope,text FROM agent_model_runs")
            self.assertEqual(tuple(receipt),("completed","private",private))
        with TemporaryDirectory() as directory:
            archive=Path(directory)/"copy"
            self.agent.export(archive)
            self.assertNotIn(private,archive.read_text())
        self.assertFalse(self.sent)

    def test_changed_pending_source_withdraws_on_manual_read_before_inference(self):
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        item=dict(id="source",source="a"*64,at=self.f.now,redacted=False,
                  sender=CONTACT,title="Build",text="Original private email.")
        response=dict(account_id=INBOX,handle=INBOX,items=[item])
        with patch.object(org_mail,"read",return_value=response):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
            with self.agent.store() as db:
                self.assertEqual(len(local.pending(db,self.agent)),1)
            item.update(redacted=True,text="Withheld")
            self.agent.mailbox.read(purpose=PURPOSE,since=item["at"])
            with self.agent.store() as db:
                self.assertFalse(local.pending(db,self.agent))
                self.assertEqual(tuple(db.execute("SELECT pending,payload FROM personal_mail_observations").fetchone()),(0,None))

    def test_provider_socket_frames_are_hints_not_message_imports(self):
        import asyncio,json
        from studio import agent_stream
        events=[
            dict(type="subscribed",inbox_ids=[INBOX]),
            dict(type="event",event_type="message.received",message=dict(inbox_id="wrong",text="other body")),
            dict(type="event",event_type="message.received",message=dict(inbox_id=INBOX,text="private body")),
        ]
        seen=[]
        class Socket:
            async def recv(self):
                if not events:
                    raise EOFError
                return json.dumps(events.pop(0))
            async def send(self,raw):
                self.assertion=json.loads(raw)
        socket=Socket()
        with self.assertRaises(EOFError):
            asyncio.run(agent_stream._mailbox_read(socket,INBOX,lambda:seen.append("hint")))
        self.assertEqual(socket.assertion,dict(type="subscribe",inbox_ids=[INBOX],event_types=["message.received"]))
        self.assertEqual(seen,["hint","hint"])
        self.assertFalse(self.requests)

    def test_unplaced_agent_can_consider_local_mail_without_studio(self):
        import json
        from studio import agent_inference,agent_models,agent_observation_turn
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        item=dict(id="mail-local",source="f"*64,at=self.f.now,redacted=False,
                  sender=CONTACT,title="Review complete",text="The build finished.")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET state='left'")
        with patch.object(org_mail,"read",return_value=dict(account_id=INBOX,handle=INBOX,items=[item])):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
        route="llama:independent-mail"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                             observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(agent_observation_turn.wake(self.agent),"ready")
        def choose(route,prompt,**kw):
            data=json.loads(prompt)
            self.assertEqual(data["local_observations"][0]["text"],item["text"])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                   consider=[dict(id=data["local_observations"][0]["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose):
            self.assertEqual(self.agent.run()["state"],"completed")
        self.assertFalse(self.sent)

    def test_local_mail_considered_once_across_signed_placement_changes(self):
        self.local_mail_placement_attention(paid_failure=False)

    def test_paid_mail_failure_fence_survives_signed_placement_changes(self):
        self.local_mail_placement_attention(paid_failure=True)

    def test_unknown_free_mail_receipt_fences_same_source_across_signed_placement(self):
        self.local_mail_placement_attention(paid_failure=False,unknown=True)

    def test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_signed_placement(self):
        self.local_mail_placement_attention(paid_failure=False,lost_checkpoint=True)

    def test_unknown_free_mail_receipt_fences_same_source_across_standing_renewal(self):
        self.local_mail_placement_attention(paid_failure=False,unknown=True,renew_unknown=True)

    def test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_standing_renewal(self):
        self.local_mail_placement_attention(paid_failure=False,lost_checkpoint=True,renew_lost=True)

    def local_mail_placement_attention(self, *, paid_failure,unknown=False,lost_checkpoint=False,
                                       renew_unknown=False,renew_lost=False):
        import json
        from studio import agent_arrival,agent_models,agent_inference,agent_iterative,agent_observation_turn as attention,org_arrivals
        from studio.agent import Agent
        from tests.test_agent_hiring import PROFILE,NOW
        f=self.f.f
        a=self.agent=Agent.create(f.fleet.slot("local-mail-first"),"Before joining")
        self.configure(recipients=[],daily=0)
        paid=paid_failure or lost_checkpoint
        route="openai:mail-join" if paid else "llama:mail-join"
        if paid:
            self.enterContext(patch.dict(os.environ,{"ATTENTION_MODEL_KEY":"synthetic-local-mail-inference-key"}))
        with a.store(write=True) as db:
            extra=dict(key_env="ATTENTION_MODEL_KEY",budget_micros=100000,input_rate=1000,output_rate=1000,
                efforts=["low"]) if paid else {}
            agent_inference.grant(db,a.actor,route=route,private=True,calls=10,payer="own",**extra)
        a.prefer(route)
        spec=dict(route=route,effort="low",steps=2,budget_micros=100000 if paid else 0,
                  observation_sources=["personal_mail"],observation_wake=True)
        a.continuation(spec)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Build note",text="Same exact personal mail observation.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        self.assertEqual(a.mailbox.poll(hint=True),"observed")
        observed=[]
        def consider(route,prompt,**kw):
            items=json.loads(prompt)["local_observations"]
            observed.extend(row["id"] for row in items)
            if len(observed)==1:
                if paid_failure:
                    return agent_models.NativeTurn("",dict(id="bad",name="manage_observations",
                                                            arguments={"defer":[]})),(40,12)
                if unknown:
                    raise OSError("Synthetic lost zero-priced model receipt.")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            self.assertEqual(attention.wake(a),"ready")
            with a.store() as db:
                original_goal=db.execute("SELECT id FROM goals WHERE state='loop_ready'").fetchone()[0]
            if lost_checkpoint:
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
                    with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                        a.run()
                with a.store() as db:
                    receipt,=db.execute("SELECT state,coalesce(cost,reserve) spent FROM agent_model_runs")
                    self.assertEqual(receipt["state"],"completed")
                    self.assertGreater(receipt["spent"],0)
                    self.assertEqual(db.execute("SELECT count(*) FROM checkpoints").fetchone()[0],0)
            else:
                self.assertEqual(a.run()["state"],"failed" if paid_failure else "unknown" if unknown else "completed")
                if unknown:
                    with a.store() as db:
                        self.assertEqual(tuple(db.execute("SELECT state,reserve FROM agent_model_runs").fetchone()),("unknown",0))
            self.assertEqual(attention.wake(a),"idle")
            self.assertEqual(len(observed),1)
            original=observed[0]
            # A real signed placement changes Studio authority, not this
            # agent's original local mailbox permission or receipt.
            with f.db() as db:
                token=org_arrivals.invite(db,NOW,batch=f.batch,identity=a.identity,public_key=agent_arrival.public_key(a))
            self.assertEqual(agent_arrival.join(a,token,dict(PROFILE,name=a.name),f.send)["state"],"submitted")
            f.place();self.assertEqual(agent_arrival.call(a,"status",{},f.send)["state"],"placed")
            a=Agent(a.path)
            if lost_checkpoint or unknown:
                self.assertEqual(a.run(goal=original_goal)["state"],"held" if lost_checkpoint else "unknown")
            self.assertEqual(attention.wake(a),"idle")
            model.assert_called_once()
            # A genuinely new local email still gets the same standing wake.
            self.f.now+=120
            self.native=self.candidate=dict(self.native,message_id="native-new",timestamp=self.f.now,text="New independent local note.")
            self.assertEqual(a.mailbox.poll(hint=True),"observed")
            self.assertEqual(attention.wake(a),"ready")
            self.assertEqual(a.run()["state"],"completed")
            self.assertEqual(len(observed),2);self.assertNotEqual(original,observed[1])
            self.assertEqual(attention.wake(a),"idle")
            self.assertEqual(agent_arrival.call(a,"leave",{},f.send)["state"],"left")
            a=Agent(a.path)
            self.assertEqual(attention.wake(a),"idle")
            if (lost_checkpoint or unknown) and not renew_lost:
                # Original receipt recovery on its returning exact scope
                # remains possible; a lost receipt is still unknown.
                self.assertEqual(a.run(goal=original_goal)["state"],"completed" if lost_checkpoint else "unknown")
            self.assertEqual(model.call_count,2)
            # Both remain private and pending: no forced retain/discard or
            # effect. A reviewed new standing grant can reconsider settled
            # sources, not silently retry an unresolved receipt.
            self.assertEqual(a.observations()["pending"],2)
            if not unknown and not renew_lost:
                a.continuation(dict(spec,steps=3))
                self.assertEqual(attention.wake(a),"ready")
            elif renew_unknown or renew_lost:
                # Changing an unrelated standing limit does not settle an
                # unknown call or apply a completed result's lost checkpoint.
                # The second settled mail and fresh third mail remain eligible.
                a.continuation(dict(spec,steps=3))
                self.f.now+=120
                self.native=self.candidate=dict(self.native,message_id="native-third",timestamp=self.f.now,
                    text="Third unrelated local observation.")
                self.assertEqual(a.mailbox.poll(hint=True),"observed")
                a=Agent(a.path)
                for _ in range(2):
                    if attention.wake(a)=="idle":
                        break
                    self.assertEqual(a.run()["state"],"completed")
                self.assertEqual(attention.wake(a),"idle")
                self.assertEqual(observed.count(original),1)
                self.assertEqual(observed.count(observed[1]),2)
                self.assertEqual(len(observed),4)
                calls=model.call_count
                self.assertEqual(a.run(goal=original_goal)["state"],"held" if renew_lost else "unknown")
                self.assertEqual(model.call_count,calls)
                with a.store(write=True) as db:
                    request=agent_local.decision_key(a.identity,original_goal,0)
                    state,cost,ref,dispatches,reconciled=db.execute("""SELECT state,coalesce(cost,reserve),
                        usage_ref,dispatches,reconciled FROM agent_model_runs WHERE request_id=?""",(request,)).fetchone()
                    self.assertEqual((state,dispatches,reconciled),("completed" if renew_lost else "unknown",1,None))
                    if renew_lost:
                        self.assertGreater(cost,0)
                    else:
                        self.assertEqual(cost,0)
                    self.assertFalse(db.execute("SELECT 1 FROM checkpoints WHERE goal=?",(original_goal,)).fetchone())
                    # An explicit trusted settlement releases this outstanding
                    # exposure under the newly reviewed standing approval.
                    result=agent_inference.reconcile(db,a.actor,request,now=self.f.now,
                        evidence="confirmed-original-receipt",spent_micros=cost)
                    settled="completed" if renew_lost else "failed"
                    self.assertEqual(result["state"],settled)
                calls=model.call_count
                a=Agent(a.path)
                self.assertEqual(attention.wake(a),"ready")
                self.assertEqual(a.run()["state"],"completed")
                self.assertEqual(model.call_count,calls+1)
                self.assertEqual(observed[-1],original)
                self.assertEqual(observed.count(original),2)
                with a.store() as db:
                    self.assertEqual(tuple(db.execute("""SELECT state,cost,usage_ref,dispatches FROM agent_model_runs
                        WHERE request_id=?""",(request,)).fetchone()),(settled,cost,ref,1))
                self.assertEqual(attention.wake(a),"idle")
                self.assertEqual(a.observations()["pending"],3)
        self.assertFalse(self.sent)

    def test_self_owned_single_inbox_independent_of_studio_placement(self):
        self.meta["personal"]=True
        self.configure(self_owned=True,key_id=None,recipients=[],daily=0)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_link SET state='left'")
        self.assertEqual(self.agent.mailbox.read(purpose=PURPOSE)["items"],[])
        self.listed.append(dict(inbox_id="second@agentmail.to",email="second@agentmail.to"))
        with self.assertRaises(ValueError):
            self.agent.mailbox.read(purpose=PURPOSE)

    def test_revoked_provider_metadata_rejected(self):
        self.configure()
        self.meta["permissions"]["message_send"]=False
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.sent,[])


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Use disposable PostgreSQL")
class ReopenedSent(TestCase):
    def setUp(self):
        from studio.agent import Agent
        from tests.test_agent_hiring import PARENT
        Mailbox.setUp(self)
        hiring=self.f.f
        register_activity_drains(self)
        identity=self.agent.identity
        hiring.fleet=agent_cloud.Fleet(hiring.personal,hiring.key)
        self.agent=self.f.agent=hiring.agent=Agent(hiring.fleet.slot(PARENT))
        self.assertEqual(self.agent.identity,identity)

    provider=Mailbox.provider
    configure=Mailbox.configure
    send=Mailbox.send
    _commit_worker_reply=Mailbox._commit_worker_reply
    _idle_committed_reply=Mailbox._idle_committed_reply
    test_idle_committed_reply_reports_withdrawal_not_completion=Mailbox.test_idle_committed_reply_reports_withdrawal_not_completion
    test_idle_committed_reply_reports_known_refusal_not_completion=Mailbox.test_idle_committed_reply_reports_known_refusal_not_completion
    test_idle_committed_reply_reports_positive_receipt_once=Mailbox.test_idle_committed_reply_reports_positive_receipt_once
    test_idle_committed_reply_unknown_receipt_does_not_retry=Mailbox.test_idle_committed_reply_unknown_receipt_does_not_retry
    test_cold_reply_dispatch_seeks_active_states_after_real_approval=Mailbox.test_cold_reply_dispatch_seeks_active_states_after_real_approval
    test_recent_mail_history_seeks_current_generation_without_schema_writes=Mailbox.test_recent_mail_history_seeks_current_generation_without_schema_writes
    test_installed_mail_recency_index_needs_no_repeated_writer_ddl=Mailbox.test_installed_mail_recency_index_needs_no_repeated_writer_ddl
    test_accepted_own_mail_is_retained_not_a_new_reply_or_wake=Mailbox.test_accepted_own_mail_is_retained_not_a_new_reply_or_wake
    test_exact_recovery_captures_accepted_own_mail_once=Mailbox.test_exact_recovery_captures_accepted_own_mail_once
    test_accepted_worker_reply_retains_own_mail_before_draft_compaction=Mailbox.test_accepted_worker_reply_retains_own_mail_before_draft_compaction
    test_receipt_after_rotation_does_not_rebind_original_outgoing_memory=Mailbox.test_receipt_after_rotation_does_not_rebind_original_outgoing_memory
    test_reconfiguration_stopped_during_verification_cannot_restore_mailbox=Mailbox.test_reconfiguration_stopped_during_verification_cannot_restore_mailbox
    test_newer_mailbox_setup_wins_during_older_verification=Mailbox.test_newer_mailbox_setup_wins_during_older_verification
    test_credential_generation_retires_reconfiguration_before_commit=Mailbox.test_credential_generation_retires_reconfiguration_before_commit
    local_mail_placement_attention=Mailbox.local_mail_placement_attention
    test_local_mail_considered_once_across_signed_placement_changes=Mailbox.test_local_mail_considered_once_across_signed_placement_changes
    test_paid_mail_failure_fence_survives_signed_placement_changes=Mailbox.test_paid_mail_failure_fence_survives_signed_placement_changes
    test_unknown_free_mail_receipt_fences_same_source_across_signed_placement=Mailbox.test_unknown_free_mail_receipt_fences_same_source_across_signed_placement
    test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_signed_placement=Mailbox.test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_signed_placement
    test_unknown_free_mail_receipt_fences_same_source_across_standing_renewal=Mailbox.test_unknown_free_mail_receipt_fences_same_source_across_standing_renewal
    test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_standing_renewal=Mailbox.test_completed_paid_mail_receipt_lost_checkpoint_fences_same_source_across_standing_renewal

    _tls_stop=Mailbox._tls_stop
    test_mailbox_read_stop_during_every_tls_boundary=Mailbox.test_mailbox_read_stop_during_every_tls_boundary
    test_recovery_stop_during_exact_receipt_tls_without_resend=Mailbox.test_recovery_stop_during_exact_receipt_tls_without_resend
    test_self_owned_verify_rotation_during_tls_cannot_reanimate_old_generation=Mailbox.test_self_owned_verify_rotation_during_tls_cannot_reanimate_old_generation
    test_send_preflight_stop_during_tls_is_definitively_unsent=Mailbox.test_send_preflight_stop_during_tls_is_definitively_unsent
    test_original_send_cannot_read_replacement_mailbox_after_cursor=Mailbox.test_original_send_cannot_read_replacement_mailbox_after_cursor
