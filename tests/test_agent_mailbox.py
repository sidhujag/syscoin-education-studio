"""Local assigned mailbox: real sealed-slot fixture, synthetic provider transport."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import MagicMock, patch

from studio import agent_mailbox as local, agent_cloud, client_agentmail as org_mail, client_mail, agent_local
from tests.activity_fixture import register_activity_drains, track_activity_reporters
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live as fixture


KEY="am_us_scoped_test_fixture_123456"
INBOX="worker@agentmail.to"
KEY_ID="key-1"
PURPOSE="Respond to approved build correspondence"
CONTACT="maintainer@example.org"
_REQUEST_HTTP=org_mail._request
_CLIENT_HTTP=client_mail._request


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
        # The cold-pool suite replaces the personal store before its first tick.
        track_activity_reporters(self,owns=lambda agent:
            getattr(agent.path,"_pool",None) is self.f.f.personal)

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
                patch.object(agent_models,"complete",return_value=("Studio response.",(7,3))) as model:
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
                patch.object(agent_models,"complete",return_value=("Studio response.",(7,3))) as model:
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
                self.assertEqual(item["text"],"Child personal observation.")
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
            self.assertEqual(item["text"],"New personal experience.")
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

    def test_recent_mail_history_seeks_current_generation_and_installs_on_write(self):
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
            db.execute("DROP INDEX "+name)  # Existing indexless encrypted store.
            policy=local._policy(db)
            mailbox,generation=local._mailbox(policy),policy["permission"]
            def row(i,mailbox=mailbox,generation=generation,*,withdrawn=False):
                body=dict(at=base+i%121,redacted=False,sender=CONTACT,title="Café प्रश्न",
                          text=f"Received fixture {i} 東京",direction="incoming")
                if i%3:
                    body["observed"]=base+i//4
                return mailbox,f"fixture-{i}",generation,None if withdrawn else agent_store.encode(body),agent_store.digest(body),i%2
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
        self.assertGreater(old[-1],1000)
        with self.agent.store() as db:
            self.assertFalse(installed(db))  # Read never installs or changes state.
        # Real current poll writes the index too. A failed capture rolls both
        # the schema change and source transaction back, with the same cursor.
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
            labels=["received"],to=[INBOX],subject="Newest café",text="Current signed source.",
            authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":CONTACT})
        with patch.object(local.Tools,"_suppress",side_effect=RuntimeError("local capture interrupted")):
            with self.assertRaisesRegex(RuntimeError,"local capture interrupted"):
                self.agent.mailbox.poll()
        with self.agent.store() as db:
            self.assertFalse(installed(db))
        self.assertEqual(read()[:-1],old[:-1])
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        new=read()
        with self.agent.store() as db:
            self.assertTrue(installed(db))
            self.assertEqual(new[0][0]["body"]["text"],"Current signed source.")
            self.assertEqual(new[0][1:],old[0][:-1])
            self.assertEqual({key:value for key,value in new[1].items() if key in old[1]},
                             {key:old[1][key] for key in new[1] if key in old[1]})
        self.assertEqual(new[2][:-1],old[2])
        self.assertEqual(new[2][-1],new[0][0]["source_id"])
        self.assertEqual(new[3],old[3])
        self.assertLess(new[-1],max(40,small[-1]*3))
        self.assertLess(new[-1]*20,old[-1])
        self.assertEqual(len(self.sent),1)
        # Index and receipt selection cannot make the former permission
        # visible after an authorized replacement.
        self.configure(replace=True)
        self.assertEqual(read()[0],[])
        self.assertEqual(read()[1],{})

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
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertEqual(self.agent.observations()["items"],[])
        record,=[row for row in self.agent.history("cedar")["personal"]["items"] if row["source"]=="personal_mail"]
        self.assertEqual((record["direction"],record["audience"]),("outgoing","mailbox"))
        ident=record["id"]
        body,=self.agent.open_observations([ident])["items"]
        self.assertEqual((body["text"],body["recipient"]),(text,CONTACT))
        self.assertNotIn("reply_allowed",body)
        self.assertNotIn("reply_purpose",body)
        # A cold actor still sees its own accepted local observation, never
        # through a provider, portable archive or Studio exchange.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio.agent import Agent
        self.agent=Agent(self.agent.path)
        with TemporaryDirectory() as directory:
            archive=Path(directory)/"transfer"
            self.agent.export(archive)
            self.assertNotIn(text,archive.read_text())
        with self.agent.store() as db:
            self.assertTrue(agent_recall.record_pin(db,ident,self.agent))
        self.agent.consume_observations([ident],retain=False)
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.agent.open_observations([ident]),{"items":[]})
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.record_pin(db,ident,self.agent))
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations WHERE payload IS NULL").fetchone()[0],1)
        self.assertNotIn(text,str(self.f.f.sent))

    def test_exact_recovery_captures_accepted_own_mail_once(self):
        self.configure()
        text="An outgoing report about fir."
        self.lost=True
        self.assertEqual(self.send(text=text)["state"],"unknown")
        self.assertNotIn(text,str(self.agent.history("fir")))
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],
                            subject="Build",text=text,timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        self.candidate["to"]=["other@example.org"]
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover("first",**fields)
        self.assertNotIn(text,str(self.agent.history("fir")))
        self.candidate["to"]=[CONTACT]
        for _ in range(2):
            self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send(text=text)["state"],"accepted")
        record,=[row for row in self.agent.history("fir")["personal"]["items"] if row["source"]=="personal_mail"]
        self.assertEqual(record["direction"],"outgoing")
        self.assertEqual(self.agent.observations()["items"],[])
        self.assertEqual(len(self.sent),1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM personal_mail_observations").fetchone()[0],1)
        self.assertNotIn(text,str(self.f.f.sent))

    def test_accepted_worker_reply_retains_own_mail_before_draft_compaction(self):
        text=self._commit_worker_reply()
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        record,=[row for row in self.agent.history(text)["personal"]["items"]
                 if row["source"]=="personal_mail" and row.get("direction")=="outgoing"]
        body,=self.agent.open_observations([record["id"]])["items"]
        self.assertEqual((body["text"],body["recipient"]),(text,CONTACT))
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
        self.assertNotIn(text,str(self.agent.history("larch")))
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertEqual(len(self.sent),1)
        self.assertNotIn(text,str(self.agent.history("larch")))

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

    def test_native_receipt_scope_survives_verified_address_change_and_legacy_schema(self):
        self.configure(daily=3)
        self.receipt_id="shared-native"
        self.assertEqual(self.send(),dict(state="accepted",remote="shared-native"))
        # A pre-upgrade database has only the original address-scoped digest.
        with self.agent.store(write=True) as db:
            db.execute("ALTER TABLE personal_mail_receipts RENAME TO prior_mail_receipts")
            db.execute("""CREATE TABLE personal_mail_receipts(operation TEXT PRIMARY KEY,binding TEXT NOT NULL,
                mailbox TEXT NOT NULL,created INTEGER NOT NULL,state TEXT NOT NULL,remote TEXT)""")
            db.execute("""INSERT INTO personal_mail_receipts SELECT operation,binding,mailbox,created,state,remote
                FROM prior_mail_receipts""")
            db.execute("DROP TABLE prior_mail_receipts")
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

    def test_legacy_recovery_settles_receipt_without_assuming_current_history_permission(self):
        self.configure(daily=3)
        self.lost=True
        text="An outgoing historical cedar report."
        self.assertEqual(self.send(text=text)["state"],"unknown")
        # Simulate an upgraded receipt that has native-inbox scope but lacks
        # proof of the permission which originally authorized that send.
        with self.agent.store(write=True) as db:
            db.execute("ALTER TABLE personal_mail_receipts DROP COLUMN origin_permission")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text=text,timestamp=self.f.now,**{"from":INBOX})
        fields=dict(purpose=PURPOSE,to=CONTACT,subject="Build",text=text,candidate="sent-lost",confirmed=True)
        self.assertEqual(self.agent.mailbox.recover("first",**fields)["state"],"accepted")
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.assertNotIn(text,str(self.agent.history("cedar")))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT origin_permission FROM personal_mail_receipts").fetchone()[0],"")
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_observations").fetchone())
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

    def test_unmapped_legacy_receipt_is_conservative_until_original_scope_is_proven(self):
        self.configure(daily=3)
        self.receipt_id="sent-lost"
        text="The original build passed."
        self.assertEqual(self.send(text=text)["state"],"accepted")
        self.address="renamed@agentmail.to"
        self.configure(address=self.address,daily=3,replace=True)
        with self.agent.store(write=True) as db:
            # Simulate a receipt from an address that was already rotated
            # before the new schema had any durable inbox binding.
            db.execute("UPDATE personal_mail_receipts SET inbox_scope=''")
        self.f.now+=1
        self.assertEqual(self.send("duplicate",text="A second report.")["state"],"unknown")
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",labels=["sent"],to=[CONTACT],subject="Build",
                            text=text,timestamp=self.f.now-1,**{"from":INBOX})
        self.assertEqual(self.agent.mailbox.recover("first",purpose=PURPOSE,to=CONTACT,subject="Build",text=text,
                        candidate="sent-lost",confirmed=True)["state"],"accepted")
        with self.agent.store() as db:
            scopes=[r[0] for r in db.execute("SELECT inbox_scope FROM personal_mail_receipts ORDER BY rowid")]
            self.assertEqual(scopes,[scopes[0]]*2)
            self.assertTrue(scopes[0])
        self.assertEqual(len(self.sent),2)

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
             patch.object(agent_models,"complete") as model, \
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
        with patch.object(agent_models,"complete",side_effect=choose) as model:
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

        before=idle_work()
        self.assertGreater(before,400)
        with cold.store() as db:
            self.assertFalse(indexed(db))
        approval=local.approve_reply
        def interrupted(*args,**kwargs):
            approval(*args,**kwargs)
            raise RuntimeError("Approval rollback")
        with patch.object(agent_models,"complete",side_effect=AssertionError("No repeated inference")):
            with patch.object(local,"approve_reply",interrupted),self.assertRaisesRegex(RuntimeError,"Approval rollback"):
                cold.run()
            with cold.store() as db:
                self.assertFalse(indexed(db))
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
        self.assertLess(idle_work(),before//20)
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
            self.assertNotIn("Sensitive notebook profile.",prompt)
            self.assertNotIn(CONTACT,prompt)
            item,=data["local_observations"]
            self.assertTrue(item["reply_allowed"])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],mail_reply=dict(id=item["id"],text=reply))),(40,12)
        with patch.object(agent_models,"complete",side_effect=choose):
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
        with patch.object(agent_models,"complete",side_effect=choose):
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

    def test_exact_blocked_detail_retires_pending_observation_without_new_inference(self):
        from studio import agent_inference, agent_models, agent_observation_turn as attention, agent_recall
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",timestamp=self.f.now,
                         labels=["received"],subject="Build report",text="Original private email.",
                         **{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        original,=self.agent.observations()["items"]
        selector=dict(query="",cursor="",open=[original["id"]])
        with self.agent.store() as db:
            stored=db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0]
            prior,oldpin=agent_recall.capture_page(db,self.agent,selector)
        route="llama:retired-source"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        def blocked(host,key,path,**kw):
            result=self.provider(host,key,path,**kw)
            return dict(result,labels=["received","spam"]) if path.endswith("/messages/native") else result
        self.f.now+=121
        with patch.object(org_mail,"_request",side_effect=blocked):
            self.assertEqual(self.agent.mailbox.poll(),"idle")
            self.assertEqual(self.agent.mailbox.read(purpose=PURPOSE,since=self.native["timestamp"])["items"],[])
        with patch.object(agent_models,"complete",side_effect=AssertionError("Retired source")) as model:
            self.assertIn(self.agent.run()["state"],("held","help","idle"))
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT pending,payload,reclassified FROM personal_mail_observations").fetchone()),(0,stored,1))
            self.assertEqual(db.execute("SELECT observed FROM personal_mail_poll").fetchone()[0],self.native["timestamp"])
            page,pin=agent_recall.capture_page(db,self.agent,selector)
            self.assertEqual(pin,oldpin)
            self.assertEqual(page["items"][0]["source_status"],"reclassified")
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,oldpin),page)
        # A later clear copy is neither a new pending source nor a reply.
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        historical,=self.agent.open_observations([original["id"]])["items"]
        self.assertEqual((historical["source_status"],historical["text"]),("reclassified",self.native["text"]))
        self.assertNotIn("reply_allowed",historical)
        self.assertFalse(self.sent)

    def test_positive_reclassification_retires_committed_body_not_unknown_receipt(self):
        self._commit_worker_reply()
        self.lost=True
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"unknown")
        with self.agent.store() as db:
            draft=dict(db.execute("SELECT * FROM personal_mail_replies").fetchone())
            receipt=tuple(db.execute("SELECT * FROM personal_mail_receipts").fetchone())
            stored=db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0]
        self.native["agent_armor"]={"status":"complete","verdict":"review"}
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT pending,payload,reclassified FROM personal_mail_observations").fetchone()),(0,stored,1))
            self.assertEqual(dict(db.execute("SELECT * FROM personal_mail_replies").fetchone()),draft)
            self.assertEqual(tuple(db.execute("SELECT * FROM personal_mail_receipts").fetchone()),receipt)
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        # Current source cannot send again, but a reviewed exact native sent
        # receipt may settle the original unknown dispatch.
        self.candidate=dict(inbox_id=INBOX,message_id="sent-lost",thread_id="wrong-thread",
                            labels=["sent"],to=[CONTACT],text=draft["body"],timestamp=self.f.now,
                            **{"from":INBOX})
        with self.assertRaises(ValueError):
            self.agent.mailbox.recover_reply(draft["operation"],candidate="sent-lost",confirmed=True)
        self.candidate["thread_id"]="thread-1"
        self.assertEqual(self.agent.mailbox.recover_reply(draft["operation"],candidate="sent-lost",confirmed=True),
                         dict(state="accepted",remote="sent-lost"))
        self.assertEqual(len(self.sent),1)

    def test_positive_reclassification_retires_unstarted_committed_reply(self):
        self._commit_worker_reply()
        with self.agent.store() as db:
            stored=db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0]
        self.native["agent_armor"]={"status":"complete","verdict":"review"}
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        with self.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT pending,payload,reclassified FROM personal_mail_observations").fetchone()),(0,stored,1))
            self.assertEqual(tuple(db.execute("SELECT state,body FROM personal_mail_replies").fetchone()),("held",None))
            self.assertFalse(db.execute("SELECT 1 FROM personal_mail_receipts").fetchone())
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertFalse(self.sent)

    def test_reclassification_retains_learned_pending_experience_as_historical(self):
        import json
        from dataclasses import replace
        from studio import agent_inference, agent_models, agent_observation_turn as attention, agent_recall, agent_memory, agent_reflection
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",timestamp=self.f.now,
                         labels=["received"],subject="Build excerpt",text="Original private build excerpt.",
                         **{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        original,=self.agent.observations()["items"]
        self.agent.memory(enabled=True)
        route="llama:historical-lesson"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                         observation_sources=["personal_mail"],observation_wake=True))
        goal=self.agent.goal("Review the original build excerpt privately.")
        lesson="Review the build evidence independently."
        def choose(route,prompt,**kw):
            self.assertIn(self.native["text"],prompt)
            return json.dumps(dict(action="answer",text="Reviewed privately.",next="keep",
                reflection=dict(topic="Build excerpt",insight=lesson,summary="Check independently.",
                                importance="normal",aspect="lesson",feeling=""))),(40,12)
        with patch.object(agent_models,"complete",side_effect=choose):
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        before,=self.agent.reflections("Build excerpt")
        self.assertEqual(self.agent.observations()["pending"],1)
        def only_learned(frame):
            return replace(frame,cards=tuple(c for c in frame.cards if c.get("key")==before["id"]),
                           recent_pins={},recent_observations=())
        with self.agent.store(write=True) as db:
            saved=dict(db.execute("SELECT * FROM agent_insights WHERE id=?",(before["id"],)).fetchone())
            origins=json.loads(saved["origins"])
            oldpin=origins["local_records"][original["id"]]
            frame=only_learned(agent_memory.conversation(db,dict(subject="Build excerpt"),self.f.now))
            self.assertEqual(len(frame.cards),1)
            self.assertTrue(frame.current(db))
            agent_memory.stage(db,"original-learned-frame",frame,{})
            self.assertTrue(agent_memory.pending_context_current(db,"original-learned-frame"))
        # A real next-step checkpoint binds the selected learned parent,
        # independently of the originally observed mail being in recent pins.
        cards=agent_memory._personal_cards
        active=self.agent.goal("Build excerpt continue prior reflection.")
        with patch.object(agent_reflection,"_recent",return_value=None),patch.object(
                agent_memory,"_personal_cards",side_effect=lambda *a,**kw:tuple(
                    c for c in cards(*a,**kw) if c.get("key")==before["id"])),patch.object(
                agent_models,"complete",return_value=(json.dumps(dict(action="reconsider",
                    text="Review the prior learned thought.",next="keep")),(40,12))):
            self.assertEqual(self.agent.run(goal=active,steps=1)["state"],"ready")
        historical=dict(self.native,labels=["received","trash"],text="Never ingest newly blocked content.")
        self.native=historical
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        after,=self.agent.reflections("Build excerpt")
        self.assertEqual((after["id"],after["insight"],after["source_status"]),(before["id"],lesson,"reclassified"))
        with self.agent.store() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM agent_insights WHERE id=?",(before["id"],)).fetchone()),saved)
            self.assertEqual(agent_recall.record_pin(db,original["id"]),oldpin)
            self.assertTrue(agent_memory._valid(db,origins))
            self.assertTrue(frame.current(db))
            self.assertTrue(agent_memory.pending_context_current(db,"original-learned-frame"))
        with self.agent.store(write=True) as db:
            fresh=only_learned(agent_memory.conversation(db,dict(subject="Build excerpt"),self.f.now))
            self.assertEqual(fresh.cards[0]["view"]["source_status"],"reclassified")
            self.assertTrue(fresh.current(db))
            agent_memory.stage(db,"historical-learned-frame",fresh,{})
            self.assertTrue(agent_memory.pending_context_current(db,"historical-learned-frame"))
        def continue_thought(route,prompt,**kw):
            self.assertIn(lesson,prompt)
            self.assertIn("reclassified",prompt)
            return json.dumps(dict(action="answer",text="Reviewed the learned thought.",next="keep")),(40,12)
        with patch.object(agent_reflection,"_recent",return_value=None),patch.object(
                agent_memory,"_personal_cards",side_effect=lambda *a,**kw:tuple(
                    c for c in cards(*a,**kw) if c.get("key")==before["id"])),patch.object(
                agent_models,"complete",side_effect=continue_thought) as model:
            self.assertEqual(self.agent.run(goal=active,steps=1)["state"],"completed")
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_called_once()
        opened,=self.agent.open_observations([original["id"]])["items"]
        self.assertEqual((opened["text"],opened["source_status"]),("Original private build excerpt.","reclassified"))
        self.agent.consume_observations([original["id"]],retain=False)
        self.assertFalse(self.agent.reflections("Build excerpt"))
        self.assertFalse(self.agent.open_observations([original["id"]])["items"])
        self.assertFalse(self.sent)

    def test_reclassified_learned_frame_keeps_thought_and_labels_each_displayed_origin(self):
        import json
        from studio import agent_inference, agent_models, agent_observation_turn as attention, agent_memory
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        rows={ident:dict(inbox_id=INBOX,message_id=ident,timestamp=self.f.now,
                   labels=["received"],subject="Iris build evidence",text=body,**{"from":CONTACT})
              for ident,body in (("native","Iris build evidence requires Cedar review."),
                                 ("other-native","Iris build evidence requires Walnut review."))}
        def provider(host,key,path,**kw):
            result=self.provider(host,key,path,**kw)
            if path.endswith("/messages"):
                return dict(messages=list(rows.values()))
            return rows.get(path.rsplit("/",1)[-1],result) if "/messages/" in path else result
        with patch.object(org_mail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
            first,second=self.agent.observations()["items"]
            self.agent.memory(enabled=True)
            route="llama:classified-origins"
            with self.agent.store(write=True) as db:
                agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
            self.agent.prefer(route)
            self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
                observation_sources=["personal_mail"],observation_wake=True))
            self.assertEqual(attention.wake(self.agent),"ready")
            def learn(route,prompt,**kw):
                visible=json.loads(prompt)["local_observations"]
                return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                    consider=[dict(id=item["id"],retain=True) for item in visible],
                    reflection=dict(topic="Iris build evidence",insight="Check both build reports independently.",
                                    summary="Check both.",importance="normal",aspect="lesson",feeling=""))),(40,12)
            with patch.object(agent_models,"complete",side_effect=learn):
                self.assertEqual(self.agent.run()["state"],"completed")
            lesson,=self.agent.reflections("Iris build")
            query="Iris build evidence Cedar review Walnut review"
            rows["native"]["labels"]=["received","trash"]
            self.f.now+=121
            self.assertEqual(self.agent.mailbox.poll(),"idle")
            def frame(db):
                result=agent_memory.conversation(db,dict(subject=query,message=query),self.f.now)
                card,=[c for c in result.cards if c.get("key")==lesson["id"]]
                self.assertEqual(card["view"]["source_status"],"reclassified")
                return result,{i["id"]:i.get("source_status") for i in card["view"]["sources"]}
            with self.agent.store(write=True) as db:
                before,statuses=frame(db)
                self.assertEqual(statuses,{first["id"]:"reclassified",second["id"]:None})
                self.assertTrue(before.current(db))
                agent_memory.stage(db,"one-classified",before,{})
                self.assertTrue(agent_memory.pending_context_current(db,"one-classified"))
            rows["other-native"]["agent_armor"]={"status":"complete","verdict":"review"}
            self.f.now+=121
            self.assertEqual(self.agent.mailbox.poll(),"idle")
            with self.agent.store(write=True) as db:
                fresh,statuses=frame(db)
                self.assertEqual(statuses,{first["id"]:"reclassified",second["id"]:"reclassified"})
                self.assertTrue(before.current(db))
                self.assertTrue(agent_memory.pending_context_current(db,"one-classified"))
                self.assertTrue(fresh.current(db))
                agent_memory.stage(db,"both-classified",fresh,{})
                self.assertTrue(agent_memory.pending_context_current(db,"both-classified"))
        self.assertFalse(self.sent)

    def test_reclassified_explicit_history_preserves_the_original_paid_checkpoint(self):
        import json
        from studio.cloud_usage import Usage
        from studio import agent_inference, agent_iterative, agent_models, agent_local, agent_store, agent_recall
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",timestamp=self.f.now,
                         labels=["received"],subject="Build excerpt",text="Original private build excerpt.",
                         **{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        original,=self.agent.observations()["items"]
        self.agent.memory(enabled=True)
        route="openai:synthetic-private-history"
        self.enterContext(patch.dict(os.environ,{"HISTORY_FIXTURE_KEY":"synthetic-not-a-real-key"}))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own",
                key_env="HISTORY_FIXTURE_KEY",budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=100000,
                         observation_sources=["personal_mail"],observation_wake=True))
        # Both records fit originally, with only ten bytes to spare. The
        # current classification and pending label later grow the same page.
        seed=self.agent.remember("Reference note. ")
        selector=dict(query="",cursor="",open=[original["id"],seed])
        with self.agent.store() as db:
            page=agent_recall.model_page(db,self.agent,selector)
        length=8990-len(agent_store.encode(page).encode())
        note=self.agent.remember("Reference note. "+("Review material. "*((length+16)//17))[:length])
        selector["open"][-1]=note
        with self.agent.store() as db:
            page,original_pin=agent_recall.capture_page(db,self.agent,selector)
            self.assertEqual((len(page["items"]),len(agent_store.encode(page).encode())),(2,8990))
        def receipt(goal):
            with self.agent.store() as db:
                return agent_inference.receipt(db,self.agent.actor,
                    agent_local.decision_key(self.agent.identity,goal,1))
        def interrupt():
            goal=self.agent.goal("Review the selected original build excerpt.")
            with patch.object(agent_models,"complete",return_value=(json.dumps(dict(
                    action="reconsider",text=selector,next="keep")),Usage((40,12),{},cost_micros=52))):
                self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
            def answer(route,prompt,**kw):
                cards=[r["record"] for r in json.loads(prompt)["your_memory"]["reminders"] if r.get("kind")=="history"]
                self.assertEqual([r["id"] for r in cards],selector["open"])
                self.assertNotIn("source_status",cards[0])
                return json.dumps(dict(action="answer",text="Reviewed original history.",next="keep")),Usage((40,12),{},cost_micros=52)
            with patch.object(agent_models,"complete",side_effect=answer),patch.object(
                    agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                    self.agent.run(goal=goal,steps=1)
            saved=receipt(goal)
            self.assertEqual((saved["state"],saved["text"],saved["cost_micros"]),("completed","Reviewed original history.",52))
            with self.agent.store() as db:
                pin=json.loads(agent_iterative.policy(db,goal)["offer"])["history_page"]
            return goal,saved,pin
        good,saved,pin=interrupt()
        bad_pin,bad_pin_receipt,_=interrupt()
        bad_body,bad_body_receipt,_=interrupt()
        self.native["labels"]=["received","spam"]
        self.f.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"idle")
        self.agent=type(self.agent)(self.agent.path)
        with self.agent.store() as db:
            current=agent_recall.restore_page(db,self.agent,selector,pin)
            self.assertEqual((len(current["items"]),len(agent_store.encode(current).encode())),(2,9022))
            self.assertEqual(current["items"][0],dict(page["items"][0],pending=False,source_status="reclassified"))
            self.assertEqual(current["items"][1],page["items"][1])
            self.assertEqual(agent_recall.capture_page(db,self.agent,selector),(current,original_pin))
            self.assertEqual(pin,original_pin)
        # A fresh ordinary selection still receives the current label and
        # complete records, under its own explicit model decision/allowance.
        fresh=self.agent.goal("Review these current historical sources.")
        def labelled(route,prompt,**kw):
            if "local_history" not in json.loads(prompt):
                action,value="reconsider",selector
            else:
                cards=[r["record"] for r in json.loads(prompt)["your_memory"]["reminders"] if r.get("kind")=="history"]
                self.assertEqual(cards,current["items"])
                action,value="answer","Historical sources reviewed."
            return json.dumps(dict(action=action,text=value,next="keep")),Usage((40,12),{},cost_micros=52)
        with patch.object(agent_models,"complete",side_effect=labelled) as model:
            self.assertEqual(self.agent.run(goal=fresh)["text"],"Historical sources reviewed.")
            self.assertEqual(model.call_count,2)
        with patch.object(agent_models,"complete",side_effect=AssertionError("Never redispatch a paid answer")) as model:
            self.assertEqual(self.agent.run(goal=good,steps=1)["text"],saved["text"])
            self.assertEqual(receipt(good),saved)
            with self.agent.store(write=True) as db:
                offer=json.loads(agent_iterative.policy(db,bad_pin)["offer"])
                offer["history_page"]["view"]="f"*64
                db.execute("UPDATE agent_goal_loops SET offer=? WHERE goal=?",(agent_store.encode(offer),bad_pin))
            self.assertEqual(self.agent.run(goal=bad_pin,steps=1)["state"],"held")
            self.assertEqual(receipt(bad_pin),bad_pin_receipt)
            with self.agent.store(write=True) as db:
                row=db.execute("SELECT id,payload FROM personal_mail_observations").fetchone()
                body=json.loads(row["payload"])
                body["text"]="Different immutable source."
                db.execute("UPDATE personal_mail_observations SET payload=? WHERE id=?",(agent_store.encode(body),row["id"]))
            self.assertEqual(self.agent.run(goal=bad_body,steps=1)["state"],"held")
            self.assertEqual(receipt(bad_body),bad_body_receipt)
            model.assert_not_called()
        self.assertFalse(self.sent)

    def test_reclassified_ranked_history_keeps_bound_cursor_and_original_sources(self):
        import json
        from studio import agent_inference, agent_models, agent_recall, agent_store
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",timestamp=self.f.now,
                         labels=["received"],subject="Build excerpt",text="Original private build excerpt.",
                         **{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        original,=self.agent.observations()["items"]
        a=self.agent
        a.memory(enabled=True)
        route="llama:ranked-history"
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=route,private=True,calls=2,payer="own")
        def prose(prefix,length):
            return (prefix+"Ordinary build evidence. "*(length//24+1))[:length]
        now=self.f.now
        # Hiring.setUp preserves one genuine personal note before the fixed
        # mailbox clock is installed. Keep it in the older tail on every clock.
        with a.store(write=True) as db:
            original_note,=db.execute("SELECT id,text FROM memories").fetchall()
            self.assertEqual(original_note["text"],"Keep this personal observation in Lena's private store.")
            db.execute("UPDATE memories SET created=? WHERE id=?",(now-200,original_note["id"]))
        self.f.now-=100
        oldest=a.remember("Oldest independent archive note.")
        self.f.now=now+10
        for i in range(2):
            self.f.now+=1
            goal=a.goal(prose(f"Objective {i}. ",1000),text=prose(f"Brief {i}. ",1000),
                        loop=dict(route=route,effort="low",steps=1,budget_micros=0))
            with patch.object(agent_models,"complete",return_value=(json.dumps(dict(action="answer",
                    text=prose(f"Result {i}. ",1000),next="keep")),(40,12))):
                self.assertEqual(a.run(goal=goal)["state"],"completed")
        for length in (700,700,100):
            self.f.now+=1
            note=a.remember(prose("Reference note. ",length))
        selector=dict(query="",cursor="",open=[])
        def size(page):
            return len(agent_store.encode(page).encode())
        with a.store() as db:
            initial=agent_recall.model_page(db,a,selector)
        self.assertEqual(len(initial["items"]),6)
        length=100+8990-size(initial)
        self.assertTrue(100<=length<=1000)
        # Set up the exact boundary before capturing any page or receipt.
        with a.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",(prose("Reference note. ",length),note))
        with a.store() as db:
            before,pin=agent_recall.capture_page(db,a,selector)
            self.assertEqual((size(before),len(before["items"])),(8990,6))
            self.assertEqual(before["items"][-1]["id"],original["id"])
            following=dict(selector,cursor=before["cursor"])
            tail,tail_pin=agent_recall.capture_page(db,a,following)
            self.assertEqual(tail["items"],[agent_recall.exact_record(db,key,a)
                for key in (oldest,original_note["id"])])
            self.assertNotIn("cursor",tail)
        self.native["labels"]=["received","spam"]
        self.f.now+=121
        self.assertEqual(a.mailbox.poll(),"idle")
        a=type(a)(a.path)
        with a.store() as db:
            after=agent_recall.restore_page(db,a,selector,pin)
            self.assertEqual((size(after),len(after["items"])),(9022,6))
            self.assertEqual(after,dict(before,items=[*before["items"][:-1],
                dict(before["items"][-1],pending=False,source_status="reclassified")]))
            self.assertEqual(agent_recall.capture_page(db,a,selector),(after,pin))
            self.assertEqual(agent_recall.capture_page(db,a,following),(tail,tail_pin))
            self.assertEqual(agent_recall.restore_page(db,a,following,tail_pin),tail)
        a.consume_observations([original["id"]],retain=False)
        with a.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,a,selector,pin)
        self.assertFalse(self.sent)

    def test_explicit_history_classifier_during_paid_connection_keeps_ordinary_cognition(self):
        import json, os
        from studio import agent_inference, agent_models, agent_local
        self.configure(recipients=[],daily=0)
        self.f.now+=1
        self.native=dict(inbox_id=INBOX,message_id="native",timestamp=self.f.now,
                         labels=["received"],subject="Build excerpt",text="Original private build excerpt.",
                         **{"from":CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        original,=self.agent.observations()["items"]
        self.agent.memory(enabled=True)
        route="openai:historical-offer-fixture"
        self.enterContext(patch.dict(os.environ,HISTORY_OFFER_KEY="synthetic-fixture-only"))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own",
                key_env="HISTORY_OFFER_KEY",budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=100000,
                         observation_sources=["personal_mail"],observation_wake=True))
        goal=self.agent.goal("Review the selected original history.")
        posts=[]
        def choose(route,prompt,**kw):
            kw["before_post"]()
            return json.dumps(dict(action="reconsider",next="keep",
                text=dict(query="",cursor="",open=[original["id"]]))),(40,12)
        with patch.object(agent_models,"complete",side_effect=choose):
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
        def answer(route,prompt,**kw):
            item,=[r["record"] for r in json.loads(prompt)["your_memory"]["reminders"] if r.get("kind")=="history"]
            self.assertEqual(item["id"],original["id"])
            self.assertNotIn("source_status",item)
            self.native["labels"]=["received","trash"]
            self.f.now+=121
            self.assertEqual(self.agent.mailbox.poll(),"idle")
            kw["before_post"]()
            posts.append(prompt)
            return json.dumps(dict(action="answer",text="Original history reviewed.",next="keep")),(40,12)
        with patch.object(agent_models,"complete",side_effect=answer) as model:
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"completed")
            model.assert_called_once()
        with self.agent.store() as db:
            receipt=agent_inference.receipt(db,self.agent.actor,
                agent_local.decision_key(self.agent.identity,goal,1))
            self.assertEqual(receipt["state"],"completed")
        self.assertEqual(len(posts),1)
        self.assertEqual(self.agent.open_observations([original["id"]])["items"][0]["source_status"],"reclassified")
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
        with patch.object(agent_models,"complete",side_effect=choose):
            self.assertEqual(self.agent.run()["state"],"failed")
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
        with patch.object(agent_models,"complete",side_effect=choose):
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
                    return "invalid JSON",(40,12)
                if unknown:
                    raise OSError("Synthetic lost zero-priced model receipt.")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(40,12)
        with patch.object(agent_models,"complete",side_effect=consider) as model:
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
class PostgresSent(TestCase):
    def setUp(self):
        from studio.agent import Agent
        from studio.pg_store import Pool
        from tests.test_agent_hiring import PARENT
        Mailbox.setUp(self)
        # The common fixture now already uses a real sealed PostgreSQL slot.
        # This second suite exercises a cold pool on the same encrypted
        # schema and original operator key, not a fake Pool shim.
        hiring=self.f.f
        previous=hiring.personal
        with previous.connection() as pg:
            schema,=pg.execute("SELECT current_schema()").fetchone()
        fresh=Pool(previous.fixture_dsn,schema=schema)
        fresh.fixture_dsn=previous.fixture_dsn
        self.addCleanup(fresh.close)
        register_activity_drains(self)
        identity=self.agent.identity
        hiring.personal=fresh
        hiring.fleet=agent_cloud.Fleet(fresh,hiring.key)
        self.agent=self.f.agent=hiring.agent=Agent(hiring.fleet.slot(PARENT))
        self.assertEqual(self.agent.identity,identity)
        previous.close()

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
    test_recent_mail_history_seeks_current_generation_and_installs_on_write=Mailbox.test_recent_mail_history_seeks_current_generation_and_installs_on_write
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
