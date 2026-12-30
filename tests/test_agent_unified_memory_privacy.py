"""Independent, offline mixed-source authority regressions using real adapters."""
import json
from unittest import TestCase
from unittest.mock import patch
from studio import agent_messages,agent_observation_turn as attention,agent_store,agent_call_memory,agent_inference,agent_models
from studio import org_store,agent_mailbox,client_agentmail
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions
from tests import test_agent_mailbox as fixture


class MixedPrivacy(TestCase):
    def setUp(self):
        self.mail=fixture.Mailbox()
        setup_fixture(self,self.mail)
        self.f,self.agent,self.sent=self.mail.f,self.mail.agent,self.mail.sent

    def populate(self,replyable=False):
        # Mail's native rowid=1, as is the first call caption rowid. Their
        # source-attributed identities must not be conflated across adapters.
        self.mail.configure(recipients=[],daily=1 if replyable else 0,reply_inbound=replyable)
        self.f.now+=1
        self.mail.native=dict(inbox_id=fixture.INBOX,message_id="native",thread_id="thread-1",timestamp=self.f.now,
                         labels=["received"],to=[fixture.INBOX],subject="Build question",text="Mailbox sample Cedar.",
                         authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":fixture.CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        call_texts=[("Studio call","Atlas sample Pecan."),("Meet","Meeting sample Walnut.")]
        grants=[]
        for n,(channel,body) in enumerate(call_texts):
            self.f.now+=1
            grant=self.f.reserve(channel)
            sid=f"local-caption-{n}"
            grant.dispatch()
            grant.settle({"session_id":sid},final=False)
            if channel=="Studio call":
                grant.begin_observer(sid)
            grant.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id="same",
                start_ms=0,end_ms=1,delta=body)])
            grant.settle({"seconds":1},final=True)
            if channel=="Studio call":
                grant.end_observer(sid,closed=True)
            grants.append(grant)
        # In-process signed Studio source received later but created earlier.
        with self.f.f.db() as db:
            event=org_store.event(db,self.f.now-3,"owner","message","Chat note","Studio chat Spruce.",peer="coordinator",notify=True)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.f.send),"caught_up")
        return event,grants

    def test_mixed_pin_colliding_ids_and_source_specific_revocation(self):
        event,grants=self.populate()
        config=dict(observation_sources=["personal_mail","meet_calls","studio_chat","studio_calls"])
        with self.agent.store(write=True) as db:
            pages=list(attention._pages(db,self.agent,config))
            mixed=next(p for p in pages if p["source"]=="mixed")
            items={i["source"]:i for i in mixed["items"]}
            self.assertEqual(set(items),set(config["observation_sources"]))
            self.assertEqual(items["personal_mail"]["source_id"],items["studio_calls"]["source_id"])
            self.assertEqual(len({i["id"] for i in mixed["items"]}),4)
            self.assertTrue(all(i["body"]["id"]==i["id"] and i["body"]["source"]==i["source"] and "audience" in i["body"] for i in mixed["items"]))
            ats=[i["body"]["at"] for i in mixed["items"]]
            self.assertEqual(ats,sorted(ats))
            pin=attention.pin(mixed)
            restored=attention.restore(db,self.agent,pin)
            self.assertEqual(restored,mixed)
            attention.apply(db,self.agent,pin,[dict(id=i["id"],retain=True) for i in mixed["items"]])
            original={agent_store.digest(pin):pin}
            self.assertTrue(attention.origins_current(db,original,retained=True))
            # Changed physical source cannot remain valid by collision with
            # identically numbered mail or any other adapter.
            db.execute("UPDATE agent_private_captions SET body='' WHERE ticket=?",(grants[0].ticket,))
            self.assertFalse(attention.origins_current(db,original,retained=True))
            with self.assertRaises(ValueError):
                attention.restore(db,self.agent,pin)
            self.assertIsNotNone(agent_mailbox.observation(db,self.agent,items["personal_mail"]["source_id"]))
        self.assertFalse(any(x in str(self.f.f.sent) for x in ("Atlas sample Pecan.","Meeting sample Walnut.","Mailbox sample Cedar.")))

    def test_retired_source_of_settled_held_page_does_not_strand_other_observations(self):
        self._retired_source(self.mailbox_replace)

    def mailbox_replace(self):
        self.mail.configure(recipients=[],daily=0,replace=True)

    def test_locally_revoked_inbox_does_not_strand_other_observations(self):
        from studio import agent_cloud
        self._retired_source(lambda: self.assertTrue(
            agent_cloud.forget_secret(self.agent,"mail","agentmail")))

    def _retired_source(self,retire_mail):
        from studio import agent_iterative
        from tests.test_agent_hiring import NOW
        self.populate()
        route="llama:attention-binding-change"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat","personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        seen=[]
        def decide(route,prompt,**kw):
            rows=json.loads(prompt)["local_observations"]
            seen.append({r["source"] for r in rows})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=r["id"],retain=True) for r in rows])),(40,12)
        original=agent_iterative.Iterative._commit
        def retire(loop,*args,**kwargs):
            # Genuine local mailbox retirement after the original model has
            # completed, but before the one-step decision can be committed.
            retire_mail()
            return original(loop,*args,**kwargs)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            with patch.object(agent_iterative.Iterative,"_commit",retire):
                held=self.agent.run()
            self.assertEqual(held["state"],"held")
            self.assertEqual(model.call_count,1)
            self.assertEqual(seen,[{"studio_chat","personal_mail"}])
            with self.f.f.db() as db:
                event=org_store.event(db,NOW,"owner","message","New note","Unrelated current chat.",peer="coordinator",notify=True)
            self.assertEqual(agent_messages.catch_up(self.agent,self.f.f.send),"caught_up")
            self.assertIn(event,[r["id"] for r in agent_messages.observations(self.agent)["items"]])
            self.assertEqual(attention.wake(self.agent),"ready")
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(model.call_count,2)
            self.assertEqual(seen,[{"studio_chat","personal_mail"},{"studio_chat"}])
            self.assertEqual(self.agent.run(goal=held["goal"])["state"],"held")
            self.assertEqual(model.call_count,2)
        self.assertFalse(self.sent)

    def _unspent_source(self, retirement):
        from studio import agent_cloud
        from studio.agent import Agent
        from tests.test_agent_hiring import NOW
        self.populate()
        route="llama:attention-predispatch-binding"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat","personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        infer=agent_inference.infer
        read=agent_cloud._read
        def unavailable(db,label,kind):
            return "" if (label,kind)==("mail","agentmail") else read(db,label,kind)
        def before_reservation(*args,**kwargs):
            # The original offer is already persisted, but the real
            # reservation and its exact before-send guard have not run.
            if retirement:
                retirement()
                return infer(*args,**kwargs)
            with patch.object(agent_cloud,"_read",side_effect=unavailable):
                return infer(*args,**kwargs)
        seen=[]
        def decide(route,prompt,**kw):
            rows=json.loads(prompt)["local_observations"]
            seen.append({r["source"] for r in rows})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=r["id"],retain=True) for r in rows])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            with patch.object(agent_inference,"infer",side_effect=before_reservation):
                held=self.agent.run()
            self.assertEqual(held["state"],"held")
            with self.agent.store() as db:
                self.assertIsNone(agent_inference.receipt(db,self.agent.actor,held["request_id"]))
                self.assertEqual(tuple(db.execute("SELECT step,lease FROM goals WHERE id=?",
                                                  (held["goal"],)).fetchone()),(0,""))
            model.assert_not_called()
            with self.f.f.db() as db:
                event=org_store.event(db,NOW,"owner","message","New note","Unrelated current chat.",
                                      peer="coordinator",notify=True)
            self.assertEqual(agent_messages.catch_up(self.agent,self.f.f.send),"caught_up")
            self.assertIn(event,[r["id"] for r in agent_messages.observations(self.agent)["items"]])
            cold=Agent(self.agent.path)
            if retirement:
                self.assertEqual(attention.wake(cold),"ready")
                self.assertEqual(attention.wake(cold),"idle")
                self.assertEqual(cold.run()["state"],"completed")
                self.assertEqual(seen,[{"studio_chat"}])
                self.assertEqual(attention.wake(cold),"idle")
                self.assertEqual(cold.run(goal=held["goal"])["state"],"held")
                model.assert_called_once()
            else:
                # An unavailable but unchanged original permission cannot
                # release a held allocation. It remains explicitly resumable.
                self.assertEqual(attention.wake(cold),"idle")
                model.assert_not_called()
                self.assertEqual(cold.run(goal=held["goal"])["state"],"completed")
                self.assertEqual(seen,[{"studio_chat","personal_mail"}])
                model.assert_called_once()
        self.assertFalse(self.sent)

    def test_unspent_retired_page_does_not_strand_current_observations(self):
        self._unspent_source(self.mailbox_replace)

    def test_unspent_revoked_page_does_not_strand_current_observations(self):
        from studio import agent_cloud
        self._unspent_source(lambda:self.assertTrue(
            agent_cloud.forget_secret(self.agent,"mail","agentmail")))

    def test_unspent_current_page_is_not_bypassed(self):
        self._unspent_source(None)

    def test_missing_or_paused_mailbox_is_not_positive_retirement(self):
        from studio import agent_cloud
        self.populate()
        with self.agent.store() as db:
            item=next(i for i in attention.iter_observations(db,self.agent,["personal_mail"]))
            self.assertFalse(attention._retired(db,self.agent,item))
        with self.agent.store(write=True) as db:
            # Loss of an unversioned local record does not prove retirement.
            # A real forget rotates the generation, rather than relying on absence.
            with patch.object(agent_cloud,"_read",return_value=""):
                self.assertIsNone(attention._source_scope(db,self.agent,"personal_mail"))
                self.assertFalse(attention._retired(db,self.agent,item))
        self.agent.pause()
        with self.agent.store() as db:
            self.assertIsNone(attention._source_scope(db,self.agent,"personal_mail"))
            self.assertFalse(attention._retired(db,self.agent,item))
        self.agent.resume()
        self.assertTrue(agent_cloud.forget_secret(self.agent,"mail","agentmail"))
        with self.agent.store() as db:
            self.assertIsNone(attention._source_scope(db,self.agent,"personal_mail"))
            self.assertTrue(attention._retired(db,self.agent,item))

    def test_unknown_receipt_still_blocks_new_attention_after_source_replacement(self):
        self._unknown_after_retirement(self.mailbox_replace)

    def test_unknown_receipt_still_blocks_new_attention_after_mailbox_revocation(self):
        from studio import agent_cloud
        self._unknown_after_retirement(lambda: self.assertTrue(
            agent_cloud.forget_secret(self.agent,"mail","agentmail")))

    def _unknown_after_retirement(self,retire_mail):
        self.populate()
        route="llama:attention-unknown-binding"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat","personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        with patch.object(agent_models,"complete",side_effect=KeyboardInterrupt) as model:
            with self.assertRaises(KeyboardInterrupt):
                self.agent.run()
            retire_mail()
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(self.agent.run()["state"],"unknown")
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_called_once()
        self.assertEqual(self.agent.inspect()["goals"][0]["state"],"unknown")
        self.assertFalse(self.sent)

    def test_settled_current_held_page_is_not_bypassed(self):
        from studio import agent_iterative,agent_local
        self.populate()
        route="llama:attention-current-binding"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat","personal_mail"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        def decide(route,prompt,**kw):
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",consider=[])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model, \
                patch.object(agent_iterative.Iterative,"_commit",side_effect=agent_local._Wait("held","Check the same current scope.")):
            self.assertEqual(self.agent.run()["state"],"held")
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_called_once()
        self.assertFalse(self.sent)

    def test_replyable_mail_keeps_private_profile_and_isolates_reply_authority(self):
        event,_=self.populate(replyable=True)
        route="llama:unified-private-test"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=10,payer="own")
        self.agent.prefer(route)
        profile="Sensitive private personality marker."
        other_sources=("Studio chat Spruce.","Atlas sample Pecan.","Meeting sample Walnut.")
        self.agent.memory(enabled=True,profile=profile)
        config=dict(route=route,effort="low",steps=2,budget_micros=0,observation_sources=["studio_chat","personal_mail","studio_calls","meet_calls"],observation_wake=True)
        self.agent.continuation(config)
        with self.agent.store() as db:
            pages=list(attention._pages(db,self.agent,config))
            mail=next(p for p in pages if p["source"]=="personal_mail")
            self.assertEqual(len(mail["items"]),1)
            self.assertTrue(mail["items"][0]["body"]["reply_allowed"])
            self.assertFalse(any(i["source"]=="personal_mail" for p in pages if p["source"]=="mixed" for i in p["items"]))
        # Run each pending page in its exact staged context. A reply attempt
        # is available only on the isolated one-message email page.
        saw=[]
        def decide(route,prompt,**kw):
            data=json.loads(prompt)
            rows=data["local_observations"]
            reply=any(r.get("reply_allowed") for r in rows)
            fields=actual_functions(kw)
            out=dict(action="answer",text="Local consideration complete.",next="keep",consider=[dict(id=r["id"],retain=True) for r in rows])
            if reply:
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]["id"],mail["items"][0]["id"])
                self.assertIn(profile,data["your_memory"]["profile"])
                # The private brain sees its own prior sources. The reply
                # action still binds only the isolated message above.
                self.assertIn("Studio chat Spruce.",str(data["your_memory"]))
                for private in other_sources:
                    self.assertNotIn(private,str(rows))
                self.assertIn("reply_email",fields)
                out["mail_reply"]=dict(id=rows[0]["id"],text="Approved response only.")
                saw.append("mail")
            else:
                self.assertNotIn("Mailbox sample Cedar.",str(rows))
                self.assertNotIn("reply_email",fields)
                saw.append("mixed")
            return json.dumps(out),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide):
            for _ in range(3):
                if attention.wake(self.agent)!="ready":
                    break
                self.assertEqual(self.agent.run()["state"],"completed")
        self.assertEqual(set(saw),{"mail","mixed"})
        self.assertFalse(self.sent)
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        sent,=self.sent
        self.assertEqual((sent["to"],sent["text"]),([fixture.CONTACT],"Approved response only."))
        for private in (*other_sources,profile,"Mailbox sample Cedar."):
            self.assertNotIn(private,json.dumps(sent))
