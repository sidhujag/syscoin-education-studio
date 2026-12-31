"""Full actor-local experience acceptance; no live keys, provider or external calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields,actual_functions

from studio import agent_inference, agent_live, agent_messages, agent_models
from studio import agent_observation_turn as attention, organization, org_store, client_agentmail
from studio.agent import Agent
from tests import live_source_fixture
from tests.reflection_fixture import assert_siblings_current, newer_reflections
from tests import test_agent_mailbox as mail

ROUTE="llama:unified-experience"
DM="Juniper review direction."
GROUP="Quartz is the old group estimate."
CORRECTION="Quartz is the revised group estimate."
CAPTION="Birch observed call detail."
UNKNOWN="Alder unqualified call detail."
EMAIL="Spruce screened correspondence."
EMAIL2="Willow unrelated correspondence."
# Two distinct, related messages can be recalled through their common project.
SUBJECT="Spruce release review for Project Atlas"
SUBJECT2="Willow release review for Project Atlas"
NOTE="Maple unrelated private notebook."
CALLBACK="Cedar callback complete."
LESSON="Separate provisional sources from confirmed receipts."


class UnifiedExperience(TestCase):
    def setUp(self):
        self.mail=f=mail.Mailbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.live=f.f
        self.team=self.live.f
        self.agent=f.agent
        self.slot=self.agent.path
        self.transport=lambda packet:self.exchange(packet)
        self.transport.studio_origin=self.team.send.studio_origin
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=20,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.memory(enabled=True,profile="I keep source-specific private records.")
        self.agent.remember(NOTE)

    def owner(self,action,**fields):
        with self.team.db() as db:
            version=org_store.settings(db)["version"]
        self.live.now+=1
        return organization.act(SimpleNamespace(db_path=self.team.path,model_provider="local"),
             dict(action=action,version=version,request_id=f"experience-{self.live.now}",**fields),now=self.live.now)

    def exchange(self,packet):
        from studio import org_arrivals,org_arrival_mail
        self.team.sent.append(packet)
        with self.team.db() as db:
            return org_arrivals.exchange(db,self.live.now,packet,handler=org_arrival_mail.handle,
                                         deployment="test-build")

    def catch(self):
        return agent_messages.catch_up(self.agent,self.transport)

    def seed_shared(self):
        dm=self.owner("message",member_id="coordinator",body=DM)["event_id"]
        room=self.owner("create_group",title="Unified studio workshop",members=["coordinator"])["group_id"]
        original=self.owner("group_message",group_id=room,revision=1,body=GROUP)["event_id"]
        self.catch()
        amendment=self.owner("group_message",group_id=room,revision=1,body=CORRECTION,supersedes=original)["event_id"]
        self.catch()
        return dm,original,amendment

    def seed_callback(self):
        from studio import agent_arrival, agent_chat
        child=self.team.invite(self.team.load())
        self.team.place()
        member=agent_arrival.call(child,"status",{},self.transport)["member"]
        receiver=agent_chat.Client(self.agent,self.transport)
        responder=agent_chat.Client(child,self.transport)
        room=receiver.create("Build evidence",operation="experience-room")["group_id"]
        contact=next(c for c in receiver.contacts()["items"] if c["id"]==member)
        invitation=receiver.invite(receiver.get(room),contact,operation="experience-invite")
        offer=next(c for c in responder.invitations()["items"] if c["id"]==invitation["invitation"])
        responder.accept(offer,operation="experience-accept")
        card=dict(title="Routine check",text="Supply routine test status.",data={},
                  receiver="coordinator",expires=self.live.now+3600,
                  actions=[dict(id="status",label="Send status",inputSchema=dict(type="object",
                      properties={"status":dict(type="string",title="Status",maxLength=80)},
                      required=["status"],additionalProperties=False))])
        key=receiver.interactive(receiver.get(room),card,operation="experience-card")["event_id"]
        responder.respond(responder.card(key),"status",dict(status=CALLBACK),operation="experience-reply")
        self.catch()
        return receiver,responder,room,card

    def seed_call(self):
        call=self.live.reserve()
        sid="synthetic-call-session"
        call.dispatch()
        call.settle({"session_id":sid},final=False)
        call.begin_observer(sid)
        line=dict(type="session.input_transcript.delta",event_id="call-line",start_ms=1,end_ms=20,delta=CAPTION)
        call.remember_captions(sid,[line])
        call.remember_captions(sid,[line])
        self.live.outside(call.ticket,state="ended",seconds=99)
        agent_live.reconcile(self.agent,self.team.send)
        return call,sid

    def seed_unknown(self):
        call=self.live.reserve()
        sid="synthetic-unknown-call"
        call.dispatch()
        call.settle({"session_id":sid},final=False)
        call.begin_observer(sid)
        call.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id="unqualified",
                             start_ms=1,end_ms=10,delta=UNKNOWN)])
        call.end_observer(sid,closed=False)

    def seed_mail(self,*,reply=False,second_message=True):
        self.mail.configure(recipients=[],reply_inbound=reply,daily=2 if reply else 0)
        self.live.now+=1
        self.mail.native=dict(inbox_id=mail.INBOX,message_id="native",thread_id="thread-1",timestamp=self.live.now,
                     labels=["received"],to=[mail.INBOX],subject=SUBJECT,text=EMAIL,
                     authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},**{"from":mail.CONTACT})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        if not second_message:
            return
        # Two independently sourced native messages, same timestamp; inbox
        # source ID must remain distinct across provider and Studio counters.
        second=dict(self.mail.native,message_id="native-two",thread_id="thread-two",subject=SUBJECT2,text=EMAIL2,
                    authentication_results={"dmarc":"pass","dmarc_domain":"different.example"},**{"from":"other@different.example"})
        real=self.mail.provider
        def provider(host,key,path,**kw):
            if path.endswith("/messages"):
                return dict(messages=[self.mail.native,second])
            if path.endswith("/messages/native-two"):
                return second
            if path.endswith("/reply"):
                kw["before_send"]()
                self.mail.sent.append(kw["body"])
                native_two=path.endswith("/native-two/reply")
                return dict(message_id="sent-two" if native_two else "sent-one",
                            thread_id="thread-two" if native_two else "thread-1",inbox_id=mail.INBOX)
            return real(host,key,path,**kw)
        self.enterContext(patch.object(client_agentmail,"_request",side_effect=provider))
        self.live.now+=121
        self.assertEqual(self.agent.mailbox.poll(),"observed")

    def test_claimed_mail_sender_is_a_private_source_label_and_search_term(self):
        from studio import agent_recall,agent_store
        self.seed_mail()
        with self.agent.store() as db:
            items=attention.observations(db,self.agent,["personal_mail"],limit=10)
            labels={item["body"]["claimed_sender"]:item for item in items}
            self.assertEqual(set(labels),{mail.CONTACT,"other@different.example"})
            first=labels[mail.CONTACT]
            self.assertEqual(first["body"]["direction"],"incoming")
            self.assertNotIn("reply_allowed",first["body"])
            self.assertNotIn("origin",first["body"])
            expected={k:v for k,v in first["body"].items() if k not in ("claimed_sender","direction")}
            self.assertEqual(first["body_stamp"],agent_store.digest(expected))
            # The pending consideration can see the screened preview. Local
            # search and later retention keep the exact same reference.
            self.assertEqual((first["body"]["title"],first["body"]["text"]),(SUBJECT,""))
            self.assertEqual(attention.open_observation(db,self.agent,attention.pin_item(first))["body"],first["body"])
            self.assertEqual([i["id"] for i in attention.observations(db,self.agent,["personal_mail"],query="maintainer")],[first["id"]])
            selector=dict(query="Spruce",cursor="",open=[])
            found,pin=agent_recall.capture_page(db,self.agent,selector)
            self.assertEqual(found["items"][0]["claimed_sender"],mail.CONTACT)
            # Source identity is stable, but the selected view binds its actual label.
            self.assertEqual(pin["view"],agent_store.digest(found))
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),found)
        preview,=[row for row in self.agent.observations()["items"] if row["id"]==first["id"]]
        self.assertEqual(preview,dict(first["body"],text=EMAIL))
        result=self.agent.history("maintainer")["personal"]["items"]
        self.assertEqual([(r["id"],r["claimed_sender"]) for r in result],[(first["id"],mail.CONTACT)])
        self.assertEqual(self.agent.open_observations([first["id"]])["items"][0]["claimed_sender"],mail.CONTACT)
        # Existing retained-source reflection and exact detail lookup use the
        # same attribution and source pin, not a second stored mail copy.
        from studio import agent_memory
        self.agent.consume_observations([first["id"]],retain=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
                                      observation_sources=["personal_mail"]))
        with self.agent.store() as db:
            retained=attention.open_observation(db,self.agent,attention.pin_item(first),retained=True)
            self.assertEqual(retained["body"],first["body"])
            self.assertNotIn(EMAIL,"\n".join(db.iterdump()))
            terms={"maintainer"}
            card,=agent_memory._matched_sources(db,"maintainer",terms,set(),terms,{},2)
            self.assertEqual(card["view"]["who"],"claimed sender: "+mail.CONTACT)
            self.assertEqual(card["view"]["source_id"],first["id"])
            detail,=agent_memory._observation_detail(db,card["origins"],terms,set(),terms)
            self.assertEqual((detail["id"],detail["who"]),(first["id"],"claimed sender: "+mail.CONTACT))
            self.assertEqual(detail["text"],SUBJECT)
        original=self.agent.mailbox.open(first["id"],purpose=mail.PURPOSE)
        self.assertEqual((original["text"],original["claimed_sender"]),(EMAIL,mail.CONTACT))
        self.agent.consume_observations([first["id"]],retain=False)
        with self.assertRaises(ValueError):
            self.agent.mailbox.open(first["id"],purpose=mail.PURPOSE)
        self.assertFalse(self.agent.history("maintainer")["personal"]["items"])
        with self.agent.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,self.agent,selector,pin)
        self.assertFalse(any(mail.CONTACT in str(p) or "other@different.example" in str(p) for p in self.team.sent))

    def test_saved_mail_page_restores_original_presentation_before_byte_bound(self):
        from studio import agent_recall as recall,agent_store
        self.seed_mail(second_message=False)
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["personal_mail"])
        ident=item["id"]
        key=self.agent.remember("A"*100)
        selected=dict(query="",cursor="",open=[ident,key])
        old_record=recall.exact_record
        def old_exact(*args,**kwargs):
            record=old_record(*args,**kwargs)
            # Before presentation labels, notes lacked a derived private
            # audience and mail lacked the additional screened sender.
            if record and record["source"]=="note":
                return {k:v for k,v in record.items() if k!="audience"}
            return {k:v for k,v in record.items() if k!="claimed_sender"} if record else record
        # Recreate the exact prior bounded projection and persisted pin. Adding
        # optional presentation metadata must never displace a selected source
        # on receipt restore, even when a fresh page legitimately truncates.
        with self.agent.store() as db,patch.object(recall,"exact_record",old_exact):
            base=len(agent_store.encode(recall.model_page(db,self.agent,selected)).encode())
        target=100+recall._BUDGET-5-base
        self.assertGreater(target,100)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",("A"*target,key))
        with self.agent.store() as db,patch.object(recall,"exact_record",old_exact):
            old,pin=recall.capture_page(db,self.agent,selected)
        self.assertEqual(len(old["items"]),2)
        self.assertEqual(len(agent_store.encode(old).encode()),recall._BUDGET-5)
        with self.agent.store() as db:
            fresh,fresh_pin=recall.capture_page(db,self.agent,selected)
            self.assertTrue(fresh["truncated"])
            # Exact opens now continue the next source in the remaining
            # space. Its two ranges must recover the original note in full.
            message,first=fresh["items"]
            self.assertEqual(message,dict(old["items"][0],claimed_sender=mail.CONTACT))
            self.assertEqual(recall.restore_page(db,self.agent,selected,fresh_pin),fresh)
            continuation=dict(selected,cursor=fresh["cursor"])
            tail,tail_pin=recall.capture_page(db,self.agent,continuation)
            self.assertFalse(tail["truncated"])
            last,=tail["items"]
            self.assertEqual(recall.restore_page(db,self.agent,continuation,tail_pin),tail)
            for page,part in ((fresh,first),(tail,last)):
                self.assertLessEqual(len(agent_store.encode(page).encode()),recall._BUDGET)
                self.assertEqual(part["id"],key)
                self.assertTrue(part["excerpt"])
                self.assertTrue(part["text"])
            split=len(first["text"])
            self.assertEqual(first["range"],[0,split,target])
            self.assertEqual(last["range"],[split,target,target])
            self.assertEqual(first["text"]+last["text"],old["items"][1]["text"])
            with patch.object(recall,"model_page",side_effect=AssertionError("Do not select a new receipt page.")):
                restored=recall.restore_page(db,self.agent,selected,pin)
            self.assertEqual(restored,old)
            self.assertEqual(agent_store.digest(restored),agent_store.digest(old))
            malformed=dict(pin)
            malformed.pop("labels")
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selected,malformed)
        # A real source change, unlike derived presentation, invalidates both.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",("B"*target,key))
        with self.agent.store() as db:
            for selection,receipt in ((selected,pin),(selected,fresh_pin),(continuation,tail_pin)):
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,selection,receipt)
        # Isolate mail withdrawal from the note change above.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",("A"*target,key))
            self.assertEqual(recall.restore_page(db,self.agent,selected,fresh_pin),fresh)
        self.agent.consume_observations([ident],retain=False)
        with self.agent.store() as db,self.assertRaises(ValueError):
            recall.restore_page(db,self.agent,selected,fresh_pin)

    def test_saved_ranked_mail_receipt_keeps_exact_prior_view_and_new_labels(self):
        from studio import agent_recall as recall,agent_store
        self.seed_mail(second_message=False)
        for i in range(7):
            self.agent.remember(f"Spruce reference {i}.")
        selector=dict(query="Spruce release",cursor="",open=[])
        sources=recall._sources
        def old_sources(*args,**kwargs):
            for key,source,at,order,fields,meta in sources(*args,**kwargs):
                derived="audience" if source=="note" else "claimed_sender"
                yield key,source,at,order,fields,{k:v for k,v in meta.items() if k!=derived}
        with self.agent.store() as db,patch.object(recall,"_sources",old_sources):
            old,pin=recall.capture_page(db,self.agent,selector)
            # The recorded current page retains its original presentation.
        reference,=[r for r in old["items"] if r["source"]=="personal_mail"]
        self.assertEqual(reference["text"],SUBJECT)
        self.assertNotIn(EMAIL,str(old))
        self.assertTrue(old.get("cursor"))
        with self.agent.store() as db:
            fresh,fresh_pin=recall.capture_page(db,self.agent,selector)
            self.assertTrue(any(r.get("claimed_sender")==mail.CONTACT for r in fresh["items"]))
            self.assertEqual(recall.restore_page(db,self.agent,selector,fresh_pin),fresh)
            restored=recall.restore_page(db,self.agent,selector,pin)
            self.assertEqual(restored,old)
            self.assertEqual(agent_store.digest(restored),agent_store.digest(old))
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,dict(pin,cursor="mem2_"+pin["cursor"][5:]))
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,dict(fresh_pin,labels=["unapproved"]))
        ident=next(r["id"] for r in old["items"] if r["source"]=="personal_mail")
        self.agent.consume_observations([ident],retain=False)
        with self.agent.store() as db:
            for saved in (pin,fresh_pin):
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,selector,saved)

    def test_completed_private_history_receipt_recovers_old_and_new_mail_presentations(self):
        from contextlib import ExitStack
        from studio import agent_recall as recall,agent_iterative,agent_local
        self.seed_mail(second_message=False)
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["personal_mail"])
        selector=dict(query="",cursor="",open=[item["id"]])
        item_projection=attention._item
        def old_projection(*args,**kwargs):
            item=item_projection(*args,**kwargs)
            item["body"].pop("claimed_sender",None)
            return item
        from itertools import product
        ranked=dict(query="Spruce",cursor="",open=[])
        for prior,lookup in product((True,False),(selector,ranked)):
            with self.subTest(prior=prior,selector=lookup),ExitStack() as stack:
                if prior:
                    stack.enter_context(patch.object(attention,"_item",side_effect=old_projection))
                model=stack.enter_context(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
                goal=self.agent.goal("Recall the selected local mail source.",
                    loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
                model.return_value=(json.dumps(dict(action="reconsider",text=lookup,next="keep")),(30,8))
                self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
                model.return_value=(json.dumps(dict(action="answer",text="I found the source.",next="keep")),(30,8))
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")),self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                    self.agent.run(goal=goal)
                with self.agent.store() as db:
                    request=agent_local.decision_key(self.agent.identity,goal,1)
                    receipt=agent_inference.receipt(db,self.agent.actor,request)
                    offer=json.loads(agent_iterative.policy(db,goal)["offer"])
                self.assertEqual(receipt["state"],"completed")
                self.assertEqual(any("claimed_sender" in fields for fields in offer["history_page"]["labels"]),not prior)
                self.assertEqual(model.call_count,2)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=AssertionError("No repeated model call.")) as model:
                cold=Agent(self.slot)
                result=cold.run(goal=goal)
                self.assertEqual((result["state"],result["text"]),("completed",receipt["text"]))
                model.assert_not_called()
            with cold.store() as db:
                self.assertEqual(agent_inference.receipt(db,cold.actor,request),receipt)

    def _recalled_reflection(self):
        from studio import agent_memory,agent_recall,agent_local
        self.seed_call()
        self.seed_mail(second_message=False)
        meeting=self.live.reserve("Meet")
        meeting.dispatch()
        sid="synthetic-provenance-meeting"
        meeting.settle({"session_id":sid},final=False)
        meeting.begin_observer(sid)
        meeting.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id="synthetic-meet",
            start_ms=1,end_ms=10,delta="Synthetic attended meeting source.")])
        meeting.settle({"seconds":2},final=True)
        meeting.end_observer(sid,closed=True)
        with self.agent.store(write=True) as db:
            items=list(attention.iter_observations(db,self.agent,["studio_calls","meet_calls","personal_mail"]))
            self.assertEqual({i["source"] for i in items},{"studio_calls","meet_calls","personal_mail"})
            key,=db.execute("SELECT id FROM memories WHERE text=?",(NOTE,)).fetchone()
            ids={i["id"]:agent_recall.record_pin(db,i["id"],self.agent) for i in items}
            ids[key]=agent_recall.record_pin(db,key,self.agent)
            agent_memory._remember(db,"prior-recalled-note","personal",dict(
                topic="Earlier notebook lesson",insight="Synthetic interpretation of the note.",
                summary="",importance=2,parents=[],origins=dict(local_records={key:ids[key]})),agent_local.now())
            prior="reflection:prior-recalled-note"
            ids[prior]=agent_recall.record_pin(db,prior,self.agent)
            self.assertTrue(all(ids.values()))
            agent_memory._remember(db,"private-recalled-provenance","personal",dict(
                topic="Exact private source provenance",insight="Synthetic lesson from retained local records.",
                summary="",importance=2,parents=[],origins=dict(local_records=ids)),agent_local.now())
        return "reflection:private-recalled-provenance",ids,items

    def test_recalled_provenance_is_local_presentation_not_changed_source_receipt(self):
        from studio import agent_memory,agent_recall as recall,agent_store
        ident,ids,items=self._recalled_reflection()
        expected=["meet_calls","note","personal_mail","reflection","studio_calls"]
        old_labels=lambda *_: []
        for selector in (dict(query="",cursor="",open=[ident]),
                         dict(query="Exact private source provenance",cursor="",open=[])):
            with self.agent.store() as db,patch.object(agent_memory,"_recalled_labels",old_labels,create=True):
                old,old_pin=recall.capture_page(db,self.agent,selector)
                prior_stamp=recall.record_pin(db,ident,self.agent)
            with self.agent.store() as db:
                row=next(r for r in recall.model_page(db,self.agent,selector)["items"] if r["id"]==ident)
                self.assertEqual(row["provenance"],[])
                self.assertEqual(row.get("recalled_provenance"),expected)
                self.assertEqual(recall.record_pin(db,ident,self.agent),prior_stamp)
                new,new_pin=recall.capture_page(db,self.agent,selector)
                self.assertEqual(recall.restore_page(db,self.agent,selector,recall.decode_page_pin(recall.encode_page_pin(old_pin))),old)
                self.assertEqual(recall.restore_page(db,self.agent,selector,recall.decode_page_pin(recall.encode_page_pin(new_pin))),new)
                self.assertEqual(agent_store.digest(recall.restore_page(db,self.agent,selector,old_pin)),
                                 agent_store.digest(old))
                self.assertEqual(old_pin["rows"],new_pin["rows"])
                self.assertNotEqual(old_pin["view"],new_pin["view"])
                self.assertFalse(any("recalled_provenance" in fields for fields in old_pin["labels"]))
                self.assertTrue(any("recalled_provenance" in fields for fields in new_pin["labels"]))
                stored=db.execute("SELECT origins,parents FROM agent_insights WHERE id=?",(ident.removeprefix("reflection:"),)).fetchone()
                origins=json.loads(stored["origins"])
                self.assertEqual(origins,dict(local_records={k:v for k,v in ids.items()
                                                            if not k.startswith("reflection:")}))
                self.assertEqual(json.loads(stored["parents"]),["prior-recalled-note"])
                card=agent_memory._card(db,db.execute("SELECT * FROM agent_insights WHERE id=?",(ident.removeprefix("reflection:"),)).fetchone())
                self.assertEqual(card["view"]["recalled_provenance"],expected)
        reviewed,=self.agent.reflections("Exact private source provenance")
        self.assertEqual(reviewed["recalled_provenance"],expected)
        self.assertEqual(reviewed["provenance"],[])
        self.assertNotIn("recalled_provenance",str(self.team.sent))
        with self.agent.store() as db:
            self.assertIsNone(recall.record_source(db,items[0]["id"],"invalid-exact-pin"))
        self.agent.consume_observations([items[0]["id"]],retain=False)
        self.assertFalse(self.agent.reflections("Exact private source provenance"))
        with self.agent.store() as db:
            for pin in (old_pin,new_pin):
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,selector,pin)
        self.assertNotIn("recalled_provenance",str(self.team.sent))

    def test_completed_private_history_recovers_old_and_new_recalled_provenance(self):
        from contextlib import ExitStack
        from itertools import product
        from studio import agent_memory,agent_recall as recall,agent_iterative,agent_local
        ident,_,_=self._recalled_reflection()
        exact=dict(query="",cursor="",open=[ident])
        ranked=dict(query="Exact private source provenance",cursor="",open=[])
        for prior,lookup in product((True,False),(exact,ranked)):
            with self.subTest(prior=prior,selector=lookup),ExitStack() as stack:
                if prior:
                    stack.enter_context(patch.object(agent_memory,"_recalled_labels",return_value=[],create=True))
                model=stack.enter_context(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
                goal=self.agent.goal("Recall the selected local record.",loop=dict(
                    route=ROUTE,effort="low",steps=3,budget_micros=0))
                model.return_value=(json.dumps(dict(action="reconsider",text=lookup,next="keep")),(30,8))
                self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
                model.return_value=(json.dumps(dict(action="answer",text="I found the source.",next="keep")),(30,8))
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")),self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
                    self.agent.run(goal=goal)
                with self.agent.store() as db:
                    request=agent_local.decision_key(self.agent.identity,goal,1)
                    receipt=agent_inference.receipt(db,self.agent.actor,request)
                    offer=json.loads(agent_iterative.policy(db,goal)["offer"])
                self.assertEqual(receipt["state"],"completed")
                self.assertEqual(any("recalled_provenance" in fields for fields in offer["history_page"]["labels"]),not prior)
                self.assertEqual(model.call_count,2)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=AssertionError("No repeated model call.")) as model:
                cold=Agent(self.slot)
                result=cold.run(goal=goal)
                self.assertEqual((result["state"],result["text"]),("completed",receipt["text"]))
                model.assert_not_called()
            with cold.store() as db:
                self.assertEqual(agent_inference.receipt(db,cold.actor,request),receipt)
        self.assertNotIn("recalled_provenance",str(self.team.sent))

    def test_unknown_mail_sender_is_not_an_authorized_reply_target(self):
        self.mail.configure(recipients=[],reply_inbound=True,daily=2)
        self.live.now+=1
        self.mail.native=dict(inbox_id=mail.INBOX,message_id="native",thread_id="thread-1",timestamp=self.live.now,
            labels=["received"],to=[mail.INBOX],subject="Unexpected note",text=EMAIL,**{"from":"Unidentified caller"})
        self.assertEqual(self.agent.mailbox.poll(),"observed")
        item,=self.agent.observations()["items"]
        self.assertEqual(item["claimed_sender"],"Unknown sender")
        self.assertEqual(item["direction"],"incoming")
        self.assertNotIn("reply_allowed",item)
        self.assertNotIn("origin",item)
        self.assertFalse(self.mail.sent)
        self.live.now+=121
        self.mail.native=dict(self.mail.native,message_id="native-two",thread_id="thread-two",timestamp=self.live.now,
                              **{"from":"claimed@different.example"})
        # A syntactically valid From claim without exact provider proof is
        # useful attribution, never an authorization to send a reply.
        real=self.mail.provider
        def provider(host,key,path,**kw):
            if path.endswith("/messages/native-two"):
                return self.mail.native
            return real(host,key,path,**kw)
        with patch.object(client_agentmail,"_request",side_effect=provider):
            self.assertEqual(self.agent.mailbox.poll(),"observed")
        item=next(i for i in self.agent.observations()["items"] if i["claimed_sender"]=="claimed@different.example")
        self.assertNotIn("reply_allowed",item)
        self.assertNotIn("origin",item)

    def test_mail_sender_change_invalidates_original_exact_source(self):
        from studio import agent_recall
        self.seed_mail(second_message=False)
        selector=dict(query="maintainer",cursor="",open=[])
        with self.agent.store() as db:
            before,pin=agent_recall.capture_page(db,self.agent,selector)
            ident=before["items"][0]["id"]
        self.mail.native=dict(self.mail.native,**{"from":"changed@different.example"})
        self.agent.mailbox.read(purpose=mail.PURPOSE)
        self.assertFalse(self.agent.open_observations([ident])["items"])
        self.assertFalse(self.agent.history("maintainer")["personal"]["items"])
        with self.agent.store() as db,self.assertRaises(ValueError):
            agent_recall.restore_page(db,self.agent,selector,pin)

    def memory_page(self):
        with self.agent.store() as db:
            config=dict(observation_sources=list(attention.SOURCES))
            return list(attention._pages(db,self.agent,config))

    def _defer_attention_at_last_rolling_call(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=1,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        event=self.owner("message",member_id="coordinator",body=DM)["event_id"]
        self.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        with self.agent.store() as db:
            goal,=db.execute("SELECT goal FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()
        independent=self.agent.goal("Independent local work",text="Local evidence.",context="minimal",operation="last-call")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=("Independent local result.",(4,1))) as model:
            self.assertEqual(self.agent.run(goal=independent)["state"],"completed")
            held=self.agent.run()
            self.assertEqual((held["state"],held["goal"]),("ready",goal))
            self.assertGreaterEqual(held["retry_at"],self.live.now+86400)
            self.assertEqual(model.call_count,1)
        with self.agent.store() as db:
            self.assertIsNone(agent_inference.receipt(db,self.agent.actor,held["request_id"]))
            self.assertEqual(tuple(db.execute("SELECT lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                ("",held["retry_at"]))
        return event,held

    def test_attention_rolling_quota_wait_keeps_exact_original_goal_after_restart(self):
        event,held=self._defer_attention_at_last_rolling_call()
        self.agent=Agent(self.slot)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(self.agent.run()["state"],"idle")
            self.assertEqual(attention.wake(self.agent),"idle")
            self.live.now=held["retry_at"]
            self.agent.pause()
            self.assertEqual(self.agent.run()["state"],"paused")
            model.assert_not_called()
        self.agent.resume()
        def consider(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertIn(DM,str(item))
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            self.assertEqual(attention.wake(self.agent),"idle")
            result=self.agent.run()
            self.assertEqual((result["state"],result["goal"]),("completed",held["goal"]))
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(model.call_count,1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()[0],1)
            self.assertEqual(agent_inference.receipt(db,self.agent.actor,held["request_id"])["state"],"completed")
            self.assertFalse(db.execute("SELECT pending FROM arrival_observations WHERE event=?",(event,)).fetchone()[0])

    def test_attention_provider_cooldown_keeps_same_unspent_goal(self):
        from studio import agent_model_pool
        route=self.live.cfg.live_route
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=2,budget_micros=100000,
            observation_sources=["studio_chat"],observation_wake=True))
        self.owner("message",member_id="coordinator",body=DM)
        self.catch()
        self.assertEqual(attention.wake(self.agent),"ready")
        independent=self.agent.goal("Independent provider work",text="Local evidence.",context="minimal",operation="cooldown")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=agent_model_pool.Refused("Rate limit fixture",delay=55)) as model:
            self.assertEqual(self.agent.run(goal=independent)["state"],"failed")
            deferred=self.agent.run()
            self.assertEqual(deferred["state"],"ready")
            self.assertGreaterEqual(deferred["retry_at"],self.live.now+55)
            self.assertEqual(model.call_count,1)
        with self.agent.store() as db:
            self.assertIsNone(agent_inference.receipt(db,self.agent.actor,deferred["request_id"]))
        self.agent=Agent(self.slot)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(self.agent.run()["state"],"idle")
            model.assert_not_called()
        self.live.now=deferred["retry_at"]
        def consider(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertIn(DM,prompt)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            result=self.agent.run()
            self.assertEqual((result["state"],result["goal"]),("completed",deferred["goal"]))
            self.assertEqual(model.call_count,1)
        with self.agent.store() as db:
            self.assertEqual(agent_inference.receipt(db,self.agent.actor,deferred["request_id"])["state"],"completed")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_goal_loops WHERE json_extract(config,'$.local_attention')=1").fetchone()[0],1)

    def test_delayed_attention_never_retries_after_grant_revocation(self):
        _,held=self._defer_attention_at_last_rolling_call()
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,ROUTE)
        self.live.now=held["retry_at"]
        self.agent=Agent(self.slot)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(self.agent.run()["state"],"held")
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()
        with self.agent.store() as db:
            self.assertIsNone(agent_inference.receipt(db,self.agent.actor,held["request_id"]))

    def test_delayed_attention_does_not_substitute_withdrawn_source(self):
        event,held=self._defer_attention_at_last_rolling_call()
        agent_messages.consume_observations(self.agent,[event],retain=False)
        self.owner("message",member_id="coordinator",body="A different observation.")
        self.catch()
        self.live.now=held["retry_at"]
        self.agent=Agent(self.slot)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(self.agent.run()["state"],"help")
            self.assertEqual(attention.wake(self.agent),"ready")
            model.assert_not_called()
        with self.agent.store() as db:
            self.assertIsNone(agent_inference.receipt(db,self.agent.actor,held["request_id"]))
        def consider(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertIn("A different observation.",str(item))
            self.assertNotIn(DM,prompt)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=consider) as model:
            result=self.agent.run()
            self.assertEqual(result["state"],"completed")
            self.assertNotEqual(result["goal"],held["goal"])
            self.assertEqual(model.call_count,1)

    def test_chat_only_attention_cannot_wake_on_or_dispose_a_signed_callback(self):
        self.seed_callback()
        with self.agent.store() as db:
            records=list(attention.iter_observations(db,self.agent,list(attention.SOURCES)))
            callback,=[i for i in records if i["source"]=="studio_callbacks"]
            ordinary=[i["id"] for i in records if i["source"]=="studio_chat" and i["pending"]]
            original=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",
                (callback["source_id"],)).fetchone()[0])
            alias=attention._item("studio_chat",callback["scope"],callback["source_id"],original,callback["observed"])
        if ordinary:
            attention.consume(self.agent,ordinary,retain=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_chat"],observation_wake=True))
        with self.agent.store(write=True) as db:
            config=dict(observation_sources=["studio_chat"])
            self.assertEqual(attention._pending_count(db,self.agent,config),0)
            self.assertEqual(list(attention._pages(db,self.agent,config)),[])
            self.assertIsNone(attention.open_observation(db,self.agent,attention.pin_item(alias),pending=True))
            # Even a stale/fabricated source alias cannot dispose the original.
            attention.apply(db,self.agent,dict(source="mixed",scope=callback["scope"],items=[attention.pin_item(alias)]),
                [dict(id=alias["id"],retain=False)])
            self.assertTrue(attention.open_observation(db,self.agent,attention.pin_item(callback),pending=True))
        self.assertIn(CALLBACK,str(self.agent.history("Cedar")))  # Passive private recall is unchanged.
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(attention.wake(self.agent),"idle")
            model.assert_not_called()
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_callbacks"],observation_wake=True))
        def decide(route,prompt,**kw):
            item,=json.loads(prompt)["local_observations"]
            self.assertEqual(item["id"],callback["id"])
            self.assertEqual(item["source"],"studio_callbacks")
            self.assertEqual(item["coordination"]["facts"]["values"],{"status":CALLBACK})
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)])),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(attention.wake(self.agent),"ready")
            model.assert_not_called()
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(model.call_count,1)
        item,=self.agent.open_observations([callback["id"]])["items"]
        self.assertFalse(item["pending"])
        self.assertIn(CALLBACK,str(item))

    def test_recent_source_limit_matches_unbounded_current_projection(self):
        from studio import agent_mailbox,agent_store
        self.seed_shared()
        self.seed_callback()
        self.seed_mail(reply=True,second_message=False)
        call,sid=self.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        with self.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            rows=[json.loads(r[0]) for r in db.execute(
                "SELECT payload FROM arrival_observations WHERE payload IS NOT NULL")]
            message=next(r for r in rows if r.get("superseded_by") or r.get("superseded"))
            callback=next(r for r in rows if r.get("coordination",{}).get("type")=="card.response")
            # Signed-source fixtures above supply valid typed payloads. Vary
            # order/time here to exercise rank and source partitioning, not
            # to simulate additional remote messages or grant authority.
            for i in range(64):
                key=10000+i
                observed=1800000100+i//4
                body=dict(callback if i%3==0 else message,id=key,at=observed-i%5)
                if i%3 and i%7==0:
                    body.pop("at",None)  # An inbox-only observation.
                if i%10==0:
                    body["name"]=""  # A normal original field, not a filter.
                if i==62:
                    body["text"]="password: synthetic fixture"  # Actual unsafe chat marker.
                db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,?)",
                    (*scope,key,agent_store.encode(body),observed,i%2))
            db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,?)",
                (*scope,20001,None,1900000000,0))  # Discarded original.
            db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,?)",
                ("other-workspace",*scope[1:],20002,agent_store.encode(dict(message,id=20002,at=1900000000)),1900000000,0))
            policy=agent_mailbox._policy(db)
            mailbox=agent_mailbox._mailbox(policy)
            body=json.loads(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
            for i in range(64):
                at=1800000100+i//4-i%3
                record=dict(body,at=at,observed=at+i%4,redacted=i%9==0)
                if i%7==0:
                    record.pop("observed",None)
                db.execute("""INSERT INTO personal_mail_observations(mailbox,source,generation,payload,stamp,pending)
                    VALUES(?,?,?,?,?,?)""",(mailbox,f"local-{i}",policy["permission"],
                    agent_store.encode(record),agent_store.digest(record),i%2))
            db.execute("""INSERT INTO personal_mail_observations(mailbox,source,generation,payload,stamp,pending)
                VALUES(?,?,?,?,?,0)""",(mailbox,"discarded",policy["permission"],None,"discarded"))
            db.execute("""INSERT INTO personal_mail_observations(mailbox,source,generation,payload,stamp,pending)
                VALUES(?,?,?,?,?,0)""",(mailbox,"old-grant","previous-grant",agent_store.encode(dict(body,at=1900000000)),"old"))
        with self.agent.store() as db:
            for approved in (["studio_chat"],["studio_callbacks"],["personal_mail"],list(attention.SOURCES)):
                for retained in (None,True,False):
                    full=list(attention.iter_observations(db,self.agent,approved,retained=retained))
                    expected=sorted(full,key=attention._chronological,reverse=True)[:12]
                    with patch.object(attention,"_item",wraps=attention._item) as project:
                        actual=attention.observations(db,self.agent,approved,limit=12,retained=retained)
                    self.assertEqual(actual,expected,(approved,retained))
                    if retained is not False:
                        self.assertLessEqual(project.call_count,12*len(approved))
            # The optimized page preserves historical correction markers and
            # adapter-issued redaction/reply metadata, not just plain rows.
            chat=attention.observations(db,self.agent,["studio_chat"],limit=12)
            self.assertTrue(any(i["body"].get("superseded") for i in chat))
            self.assertTrue(any(i["body"].get("withheld") for i in chat))
            callbacks=attention.observations(db,self.agent,["studio_callbacks"],limit=12)
            self.assertTrue(all(i["body"]["coordination"]["type"]=="card.response" for i in callbacks))
            self.assertFalse({i["source_id"] for i in chat}&{i["source_id"] for i in callbacks})
            inbox=attention.observations(db,self.agent,["personal_mail"],limit=12)
            self.assertTrue(any(i["body"].get("withheld") for i in inbox))
            self.assertTrue(any(i["body"].get("reply_allowed") for i in inbox))
            self.assertTrue(all(i["body"]["at"]<1900000000 for i in [*chat,*inbox]))
            # Topic retrieval stays unbounded across old valid records.
            found=attention.observations(db,self.agent,["studio_chat"],query="Juniper",limit=12)
            self.assertTrue(any(DM in i["body"].get("text","") for i in found))

    def test_recent_studio_sources_seek_signed_history_without_changing_retained_scope(self):
        from studio import agent_store
        dm,_,_=self.seed_shared()
        self.seed_callback()
        agent_messages.consume_observations(self.agent,[dm],retain=True)
        with self.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            message=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(dm,)).fetchone()[0])
            # Measure the same current dataset with and without its recent index.
            index_sql=db.execute("SELECT sql FROM sqlite_master WHERE name='arrival_observations_recent'").fetchone()[0]
            db.execute("DROP INDEX arrival_observations_recent")
            for i in range(12000):
                key=10000+i
                observed=self.live.now-1000-i%5
                body=dict(message,id=key,at=observed-i%7)
                if i%7==0:
                    body.pop("at",None)
                db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,?)",
                    (*(scope if i%10 else ("other-workspace",*scope[1:])),key,
                     agent_store.encode(body) if i%9 else None,observed,1))

        def read(approved,retained=None):
            with self.agent.store() as db:
                ticks=[]
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    page=attention.observations(db,self.agent,approved,limit=12,retained=retained)
                finally:
                    db.set_progress_handler(None,0)
                return page,len(ticks)

        def indexed(event=None):
            with self.agent.store() as db:
                return (bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observations_recent'").fetchone()),
                        db.execute("SELECT count(*) FROM arrival_observations WHERE event=?",(event,)).fetchone()[0])

        both=["studio_chat","studio_callbacks"]
        old,work=read(both)
        callbacks,callback_work=read(["studio_callbacks"])
        retained,retained_work=read(both,True)
        self.assertGreater(work,1000)
        self.assertEqual(indexed(),(False,0))
        with self.agent.store(write=True) as db:
            db.execute(index_sql)
        self.assertEqual(indexed(),(True,0))
        new=self.owner("message",member_id="coordinator",body="Latest signed observation.")["event_id"]
        with patch.object(agent_messages,"_acknowledge_events",side_effect=RuntimeError("Local rollback")):
            with self.assertRaises(RuntimeError):
                self.catch()
        self.assertEqual(indexed(new),(True,0))
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(indexed(new),(True,1))
        now,new_work=read(both)
        latest=next(i for i in now if i["source_id"]==new)
        self.assertEqual(now,sorted([*old,latest],key=attention._chronological,reverse=True)[:12])
        self.assertLess(new_work,work//20)
        current,callback_now=read(["studio_callbacks"])
        self.assertEqual(current,callbacks)
        self.assertLess(callback_now,callback_work//20)
        current,retained_now=read(both,True)
        self.assertEqual(current,retained)
        self.assertLess(retained_now,retained_work+30)
        self.assertEqual(self.catch(),"caught_up")
        self.assertEqual(indexed(new),(True,1))

    def test_bounded_pending_inbox_matches_all_scoped_sources(self):
        from studio import agent_mailbox,agent_store
        self.seed_shared()
        self.seed_callback()
        self.seed_mail(reply=True,second_message=False)
        call,sid=self.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        meeting=self.live.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"inbox-meeting"},final=False)
        meeting.remember_captions("inbox-meeting",[dict(type="session.input_transcript.delta",
            event_id="actual-meeting",start_ms=1,end_ms=20,delta="Actual meeting observation.")])
        meeting.settle({"seconds":2},final=True)
        with self.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            original=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE payload IS NOT NULL").fetchone()[0])
            # A durable history much larger than the display page, with
            # reverse event/time order and ties to exercise the exact merge.
            for i in range(400):
                key=10000+i
                body=dict(original,id=key,at=1800000010+(400-i)//3,
                          text="Synthetic ordinary source "+str(i))
                db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,?)",
                    (*scope,key,agent_store.encode(body),1800000200+i%2,i%3!=0))
            db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,1)",
                ("other-workspace",*scope[1:],20000,agent_store.encode(dict(original,id=20000)),1800000000))
            db.execute("INSERT INTO arrival_observations VALUES(?,?,?,?,?,?,1)",(*scope,20001,None,1800000000))
            policy=agent_mailbox._policy(db)
            mailbox=agent_mailbox._mailbox(policy)
            body=json.loads(db.execute("SELECT payload FROM personal_mail_observations").fetchone()[0])
            db.execute("INSERT INTO personal_mail_observations(mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,1)",
                (mailbox,"wrong-generation","old",agent_store.encode(body),"old"))
            db.execute("INSERT INTO personal_mail_observations(mailbox,source,generation,payload,stamp,pending) VALUES(?,?,?,?,?,1)",
                (mailbox,"discarded",policy["permission"],None,"discarded"))
        config=dict(observation_sources=list(attention.SOURCES))
        def compare():
            with self.agent.store() as db:
                whole=sorted(attention._items(db,self.agent,config),key=attention._chronological)
                for source in attention.SOURCES:
                    approved=dict(observation_sources=[source])
                    with patch.object(attention,"_item",side_effect=AssertionError("Existence projects no source body")):
                        exists=attention._pending_exists(db,self.agent,approved)
                    self.assertEqual(exists,any(i["source"]==source for i in whole))
                self.assertEqual(attention._pending_exists(db,self.agent,config),bool(whole))
            expected=[]
            for item in whole[:20]:
                if len(agent_store.encode([*expected,item["body"]]).encode())>attention._MAX_BYTES:
                    break
                expected.append(item["body"])
            with patch.object(attention,"_item",wraps=attention._item) as project:
                result=self.agent.observations()
            self.assertEqual(result,dict(items=expected,pending=len(whole),more=len(expected)<len(whole)))
            self.assertLessEqual(project.call_count,20+len(attention.SOURCES))
            return whole
        whole=compare()
        self.assertCountEqual({i["source"] for i in whole},attention.SOURCES)
        self.assertGreater(len(whole),256)
        with patch.object(attention,"_item",wraps=attention._item) as project:
            consumed=self.agent.consume_observations([whole[0]["id"]],retain=False)
        self.assertEqual(consumed,dict(pending=len(whole)-1,retained=False))
        self.assertEqual(project.call_count,1)  # Exact requested record only.
        self.assertEqual(len(compare()),consumed["pending"])
        self.agent.mailbox.stop()
        remaining=compare()
        self.assertFalse(any(i["source"]=="personal_mail" for i in remaining))
        self.agent.pause()
        self.assertEqual(compare(),[])

    def test_direction_comes_from_original_sender_and_call_role_not_text(self):
        from studio import agent_arrival,agent_chat,agent_call_memory,agent_memory,agent_recall,agent_store
        dm,original,amended=self.seed_shared()
        message,=agent_messages.poll(self.agent,self.transport)["result"]["messages"]
        self.assertEqual(message["id"],dm)
        own_dm="I sent the DM reply."
        own_group="I sent the group post."
        own_voice="My voice draft."
        own_meet="My meeting draft."
        heard_meet="Their meeting input."
        forwarded="Previously forwarded provider context."
        agent_messages.deliver(self.agent,dm,own_dm,self.transport,source=message["source"])
        chat=agent_chat.Client(self.agent,self.transport)
        room=chat.create("Direction workshop",operation="direction-room")["group_id"]
        child=self.team.invite(self.team.load()); self.team.place()
        member=agent_arrival.call(child,"status",{},self.transport)["member"]
        contact=next(c for c in chat.contacts()["items"] if c["id"]==member)
        invitation=chat.invite(chat.get(room),contact,operation="direction-invite")
        peer=agent_chat.Client(child,self.transport)
        offer=next(c for c in peer.invitations()["items"] if c["id"]==invitation["invitation"])
        peer.accept(offer,operation="direction-accept")
        chat.post(chat.get(room),own_group,operation="direction-post")
        self.catch()
        for channel,heard,said in (("Studio call",CAPTION,own_voice),("Meet",heard_meet,own_meet)):
            call=self.live.reserve(channel)
            sid="direction-"+channel.replace(" ","-")
            call.dispatch()
            call.settle({"session_id":sid},final=False)
            output=dict(type="session.output_transcript.delta",event_id="said",start_ms=2,end_ms=3,delta=said)
            if channel=="Studio call":
                with self.assertRaises(ValueError):
                    call.remember_captions(sid,[output])
            self.assertFalse(any(row.get("text")==said for row in self.agent.observations()["items"]))
            call.begin_observer(sid)
            call.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id="heard",start_ms=1,end_ms=2,delta=heard),output])
            if channel=="Meet":
                call.remember_captions(sid,[dict(type=agent_call_memory.MEET_TEXT,event_id="context",start_ms=0,end_ms=0,delta=forwarded)])
            active,=[row for row in self.agent.observations()["items"] if row.get("text")==said]
            self.assertEqual((active["direction"],active["speech"]),("outgoing","playback_unconfirmed"))
            call.settle({"seconds":1},final=True)
            call.end_observer(sid,closed=True)
        unknown="Unconfirmed draft on a lost session."
        call=self.live.reserve("Meet")
        sid="direction-lost"
        call.dispatch()
        call.settle({"session_id":sid},final=False)
        call.begin_observer(sid)
        call.remember_captions(sid,[dict(type="session.output_transcript.delta",event_id="lost-draft",start_ms=1,end_ms=2,delta=unknown)])
        live,=[row for row in self.agent.observations()["items"] if row.get("text")==unknown]
        self.assertEqual((live["direction"],live["speech"]),("outgoing","playback_unconfirmed"))
        call.end_observer(sid,closed=False)
        self.assertEqual(self.agent.open_observations([live["id"]]),{"items":[dict(live,pending=True)]})
        expected={DM:("incoming","direct"),CORRECTION:("incoming","group"),own_dm:("outgoing","direct"),
                  own_group:("outgoing","group"),CAPTION:("incoming","private_call"),own_voice:("outgoing","private_call"),
                  heard_meet:("incoming","meeting"),own_meet:("outgoing","meeting"),forwarded:("context","meeting"),
                  unknown:("outgoing","meeting")}
        with self.agent.store() as db:
            by_text={item["body"].get("text"):item for item in attention.iter_observations(db,self.agent,list(attention.SOURCES))}
            for text,(direction,audience) in expected.items():
                item=by_text[text]; body=item["body"]
                self.assertEqual((body["direction"],body["audience"]),(direction,audience))
                if text==CORRECTION:
                    self.assertEqual(body["supersedes"],attention.qualify("studio_chat",original,item["scope"],{}))
                else:
                    self.assertNotIn("supersedes",body)
                old_body={k:v for k,v in body.items() if k not in ("direction","supersedes")}
                self.assertEqual(item["body_stamp"],agent_store.digest(old_body))
                self.assertTrue(attention.open_observation(db,self.agent,attention.pin_item(item)))
                record=agent_recall.exact_record(db,item["id"],self.agent)
                old_stamp=agent_store.digest({k:v for k,v in record.items() if k not in ("pending","direction","supersedes")})
                self.assertEqual(agent_recall.record_pin(db,item["id"],self.agent),old_stamp)
                selector=dict(query="",cursor="",open=[item["id"]])
                _,pin=agent_recall.capture_page(db,self.agent,selector)
                self.assertEqual(pin["rows"],[[item["id"],old_stamp]])
                self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin)["items"][0]["direction"],direction)
                if text==CORRECTION:
                    self.assertIn("supersedes",pin["labels"][0])
                    with self.assertRaises(ValueError):
                        agent_recall.restore_page(db,self.agent,selector,dict(pin,labels=[["direction"]]))
                if text in (own_voice,own_meet,unknown):
                    self.assertEqual((body["role"],body["speech"]),("draft","playback_unconfirmed"))
        for text,(direction,audience) in expected.items():
            rows=[item for item in self.agent.history(text)["personal"]["items"] if text in item["text"] and item["source"] in attention.SOURCES]
            self.assertTrue(any((row["direction"],row["audience"])==(direction,audience) for row in rows))
        goal=self.agent.goal("Consider recent conversation and speech.",loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        def decide(route,prompt,**kw):
            recent=json.loads(prompt)["your_memory"]["recent_observations"]
            context,=[item for item in recent if item.get("text")==forwarded]
            self.assertEqual((context["direction"],context["audience"],context["speech"]),
                             ("context","meeting","context_received"))
            for text in (own_dm,own_group,own_voice,own_meet,unknown):
                row,=[item for item in recent if item.get("text")==text]
                self.assertEqual(row["direction"],"outgoing")
                if text in (own_voice,own_meet,unknown):
                    self.assertEqual(row["speech"],"playback_unconfirmed")
            return json.dumps(dict(action="answer",next="keep",text="I considered the experiences.")),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            self.assertEqual(model.call_count,1)
        self.assertFalse(any(text in str(self.team.sent) for text in (CAPTION,own_voice,heard_meet,own_meet,unknown,forwarded)))
        # Retained source cards and reflections reopening exact original
        # observations use the same direction and unconfirmed speech labels.
        self.agent.consume_observations([by_text[own_voice]["id"]],retain=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=2,budget_micros=0,
            observation_sources=["studio_calls"],observation_wake=False))
        with self.agent.store() as db:
            terms=agent_recall._terms(own_voice)
            cards=agent_memory._matched_sources(db,own_voice,terms,set(),terms,{},2)
            self.assertEqual([c["view"]["source_id"] for c in cards],[by_text[own_voice]["id"]])
            # The two drafts share words but come from separate calls.
            # Ask for both to check their independent direction and pins.
            query=own_voice+" "+own_meet
            terms=agent_recall._terms(query)
            cards=agent_memory._matched_sources(db,query,terms,set(),terms,{},2)
            self.assertEqual([c["view"]["source_id"] for c in cards],
                             [by_text[own_voice]["id"],by_text[own_meet]["id"]])
            card,other=cards
            self.assertFalse(card["view"]["pending"])
            view=other["view"]
            self.assertEqual((view["source_kind"],view["audience"],view["direction"],view["who"],
                              view["speech"],view["pending"]),
                             ("meet_calls","meeting","outgoing","self","playback_unconfirmed",True))
            self.assertIn(own_meet,view["thought"])
            self.assertEqual(other["origins"],dict(local_records={by_text[own_meet]["id"]:
                             agent_recall.record_pin(db,by_text[own_meet]["id"],self.agent)}))
            self.assertTrue(agent_memory._valid(db,other["origins"]))
            detail,=agent_memory._observation_detail(db,card["origins"],terms,set(),terms)
            for view in (card["view"],detail):
                self.assertEqual((view["direction"],view["who"],view["speech"]),
                                 ("outgoing","self","playback_unconfirmed"))

    def _isolated_own_reply(self,*,lost):
        from studio import agent_arrival,agent_arrival_mail,agent_recall,agent_store
        question="Check the private worklog for Quince."
        text="My isolated Quince lookup answer."
        event=self.owner("message",member_id="coordinator",body=question)["event_id"]
        def lose(packet):
            result=self.transport(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        lose.studio_origin=self.transport.studio_origin
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=[
            (json.dumps(dict(action="worklog",text="")),(20,12)),
            (json.dumps(dict(action="answer",text=text)),(20,12))]) as model:
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.transport,mail_tools=True),"ready")
            if lost:
                with self.assertRaises(TimeoutError):
                    agent_arrival_mail.idle(self.agent,lose,mail_tools=True)
                # The actual paid words are private experience even before
                # the original outward acknowledgement has arrived. They do
                # not yet assert a delivered chat or authorize a new send.
                draft, = [r for r in self.agent.history("Quince")["personal"]["items"] if text in r.get("text","")]
                self.assertTrue(draft["id"].startswith("model:"))
                with self.agent.store() as db:
                    own_draft = agent_recall.exact_record(db, draft["id"], self.agent)
                    self.assertEqual((own_draft["source_kind"], own_draft["audience"]), ("authored_text", "agent_private"))
                    self.assertIn(text, own_draft["text"])
                    draft_pin = agent_recall.record_pin(db, draft["id"], self.agent)
                    self.assertTrue(draft_pin)
                    self.assertIsNone(db.execute("SELECT reply FROM arrival_outgoing WHERE event=?", (event,)).fetchone()[0])
                self.agent=Agent(self.slot)
                with self.agent.store() as db:
                    self.assertEqual(agent_recall.record_pin(db, draft["id"], self.agent), draft_pin)
                self.assertEqual(agent_arrival_mail.idle(self.agent,self.transport,mail_tools=True),"idle")
            else:
                self.assertEqual(agent_arrival_mail.idle(self.agent,self.transport,mail_tools=True),"completed")
            self.assertEqual(model.call_count,2)
            self.assertEqual(agent_arrival_mail.idle(self.agent,self.transport,mail_tools=True),"idle")
            self.assertEqual(model.call_count,2)
        deliveries=[p["data"] for p in self.team.sent if p["action"]=="deliver"]
        payload,=deliveries
        self.assertEqual(payload["body"],text)
        with self.team.db() as db:
            sent,=db.execute("SELECT report FROM org_chat_answers WHERE message=%s",(event,)).fetchone()
            self.assertTrue(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=%s",(sent,)).fetchone())
        rows=[row for row in self.agent.history("Quince")["personal"]["items"] if text in row["text"]]
        own,=rows
        self.assertEqual((own["direction"],own["audience"],own["pending"]),("outgoing","direct",False))
        self.assertTrue(own["id"].startswith(f"studio_chat:{sent}:"))
        ident=own["id"]
        with self.agent.store() as db:
            original=agent_recall.record_pin(db,ident,self.agent)
            self.assertTrue(original)
            self.assertFalse(any(text in r[0] for r in db.execute("SELECT text FROM agent_model_runs")))
            if lost:
                self.assertEqual(agent_recall.record_pin(db, draft["id"], self.agent), draft_pin)
                self.assertIn(text, agent_recall.exact_record(db, draft["id"], self.agent)["text"])
        # Only the exact signed outgoing observation establishes the actual chat.
        # Neither participant history nor replay declassifies the isolated answer.
        self.assertNotIn(text,str(self.agent.history("Quince",person="owner",transport=self.transport)["studio"]))
        self.catch()
        for kind in ("receipt","delivered"):
            data={kind:event,"checksum":agent_store.digest(payload)}
            receipt=agent_arrival.call(self.agent,"poll",data,self.transport)["result"]
            self.assertEqual((receipt["event"],receipt["observation"]["text"]),(sent,text))
            self.assertEqual(agent_arrival.call(self.agent,"poll",dict(data,checksum="0"*64),self.transport)["result"],{"event":0})
        with self.agent.store() as db:
            self.assertEqual(agent_recall.record_pin(db,ident,self.agent),original)
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations WHERE event=?",(sent,)).fetchone()[0],1)
        self.agent.consume_observations([ident],retain=False)
        repeated=agent_arrival.call(self.agent,"deliver",payload,self.transport)["result"]
        self.assertEqual(repeated["event"],sent)
        self.catch()
        self.assertEqual(self.agent.open_observations([ident]),{"items":[]})
        self.assertEqual(agent_arrival.call(self.agent,"poll",dict(receipt=event,checksum=agent_store.digest(payload)),self.transport)["result"]["event"],sent)
        self.assertEqual(self.agent.open_observations([ident]),{"items":[]})
        if lost:
            self.assertEqual(self.agent.open_observations([draft["id"]]), {"items": []})

    def test_receipt_observation_and_ordinary_replay_share_one_exact_pin(self):
        from studio import agent_recall
        event=self.owner("message",member_id="coordinator",body="Review Juniper.")["event_id"]
        message,=agent_messages.poll(self.agent,self.transport)["result"]["messages"]
        result=agent_messages.deliver(self.agent,event,"Juniper is ready.",self.transport,source=message["source"])["result"]
        with self.agent.store() as db:
            row,=[item for item in attention.iter_observations(db,self.agent,["studio_chat"]) if item["source_id"]==result["event"]]
            self.assertFalse(row["pending"])
            self.assertEqual((row["body"]["direction"],row["body"]["audience"]),("outgoing","direct"))
            stamp=agent_recall.record_pin(db,row["id"],self.agent)
        self.catch()
        with self.agent.store() as db:
            current,=[item for item in attention.iter_observations(db,self.agent,["studio_chat"]) if item["source_id"]==result["event"]]
            self.assertEqual(attention.pin_item(current),attention.pin_item(row))
            self.assertEqual(agent_recall.record_pin(db,row["id"],self.agent),stamp)
            self.assertFalse(current["pending"])

    def test_exact_isolated_own_reply_is_local_before_compaction(self):
        self._isolated_own_reply(lost=False)

    def test_lost_isolated_own_reply_receipt_reopens_without_resending(self):
        self._isolated_own_reply(lost=True)

    def assert_recent_mail_reference(self,recent):
        item,=[row for row in recent if row["source"]=="personal_mail"]
        self.assertTrue(item["id"].startswith("personal_mail:"))
        self.assertEqual((item["title"],item["text"],item["claimed_sender"]),(SUBJECT,"",mail.CONTACT))
        self.assertEqual((item["direction"],item["audience"]),("incoming","mailbox"))
        self.assertNotIn(EMAIL,str(recent))
        self.assertNotIn("reply_allowed",item)
        self.assertNotIn("reply_purpose",item)

    def test_natural_private_turn_receives_recent_authorized_sources_without_standing(self):
        from studio import agent_iterative,agent_store
        self.seed_shared()
        self.seed_callback()
        self.seed_mail(reply=True,second_message=False)
        self.seed_call()
        with self.agent.store() as db:
            self.assertIsNone(agent_iterative._standing(db))
            callback,=[i for i in attention.iter_observations(db,self.agent,["studio_callbacks"])]
            self.assertEqual(callback["body"]["audience"],"direct")
            old=attention.pin_item(callback)
            old["body_stamp"]=agent_store.digest(dict(callback["body"],audience="studio"))
            self.assertIsNone(attention.open_observation(db,self.agent,old))
            self.assertTrue(attention.open_observation(db,self.agent,attention.pin_item(callback)))
        goal=self.agent.goal("Consider the current observations.",loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        def decide(route,prompt,**kw):
            experience=json.loads(prompt)["your_memory"]["recent_observations"]
            texts={item["source"] for item in experience}
            self.assertEqual(texts,{"studio_chat","studio_callbacks","personal_mail","studio_calls"})
            self.assert_recent_mail_reference(experience)
            for text in (CORRECTION,CALLBACK,CAPTION,DM):
                self.assertIn(text,str(experience))
            self.assertNotIn(GROUP,str(experience)) # The superseded earlier content isn't a current observation.
            self.assertEqual(len({item["id"] for item in experience}),len(experience))
            self.assertFalse(any("reply_allowed" in item or "reply_purpose" in item for item in experience))
            return json.dumps(dict(action="answer",next="keep",text="Current observations considered.")),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(model.call_count,1)
        self.assertFalse(self.mail.sent)
        self.assertFalse(any(x in str(self.team.sent) for x in (CAPTION,EMAIL,SUBJECT,mail.CONTACT)))

    def test_natural_addressed_reply_has_one_current_event_and_other_recent_sources(self):
        from studio import agent_arrival_mail
        current,_,_=self.seed_shared()
        self.seed_callback()
        self.seed_mail(second_message=False)
        self.seed_call()
        reply="The current question is noted."
        def decide(route,prompt,**kw):
            body=json.loads(prompt)
            self.assertEqual(body["message"],DM)
            recent=body["your_memory"]["recent_observations"]
            self.assertFalse(any(item["id"].startswith(f"studio_chat:{current}:") for item in recent))
            self.assertFalse(any(c.get("source_id","").startswith(f"studio_chat:{current}:")
                                 for c in body["your_memory"]["reminders"]))
            self.assert_recent_mail_reference(recent)
            for text in (CORRECTION,CALLBACK,CAPTION):
                self.assertIn(text,str(recent))
            return json.dumps(dict(action="answer",text=reply)),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            result=agent_arrival_mail.idle(self.agent,self.transport,mail_tools=True)
            self.assertEqual(result,"completed")
            self.assertEqual(model.call_count,1)
        deliveries=[m for m in self.team.sent if m["action"]=="deliver"]
        self.assertEqual(len(deliveries),1)
        self.assertIn(reply,str(deliveries[0]))
        self.assertFalse(any(x in str(deliveries) for x in (CORRECTION,CALLBACK,EMAIL,SUBJECT,mail.CONTACT,CAPTION)))
        self.assertFalse(self.mail.sent)

    def test_forget_is_scoped_to_exact_selected_private_memory_lineage(self):
        from studio import agent_memory,agent_recall
        self.seed_shared()
        with self.agent.store() as db:
            source,=attention.observations(db,self.agent,["studio_chat"],query="Juniper")
            ident=source["id"]
            pin=agent_recall.record_pin(db,ident,self.agent)
            revision=agent_memory.settings(db)["revision"]
        forgotten="Zebra unrelated independent method."
        durable="Juniper durable interpretation from the current source."
        parent_text="Cobalt independent premise."
        child_text="Indigo method derived interpretation."
        def response(kw,topic,insight,used=()):
            fields=reflection_fields(kw)
            draft=dict(topic=topic,insight=insight,summary="",importance="high",
                       feeling="",performance=None,replaces=0,used=list(used))
            return json.dumps(dict(text="Reviewed.",reflection={k:draft[k] for k in fields})),(40,12)
        def goal(title,operation,choose,state="completed"):
            key=self.agent.goal(title,operation=operation)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
                self.assertEqual(self.agent.run(goal=key,route=ROUTE)["state"],state)
                model.assert_called_once()
            return key
        goal("Zebra method","scope-forget-seed",lambda route,prompt,**kw:response(kw,"Zebra method",forgotten))
        unrelated,=self.agent.reflections("Zebra method")
        hidden, siblings = newer_reflections(self, self.agent)
        def current(route,prompt,**kw):
            self.assertIn(DM,prompt)
            self.assertNotIn(forgotten,prompt)
            self.assertNotIn(unrelated["id"],prompt)
            for marker in hidden:
                self.assertNotIn(marker,prompt)
            fresh=Agent(self.slot)
            self.assertEqual(fresh.forget_reflection(unrelated["id"]),1)
            with fresh.store() as db:
                self.assertEqual(agent_recall.record_pin(db,ident,fresh),pin)
            return response(kw,"Juniper work",durable)
        done=goal("Juniper work","scope-forget-active",current)
        assert_siblings_current(self, self.agent, siblings)
        with self.agent.store() as db:
            self.assertEqual(agent_memory.settings(db)["revision"],revision)
        self.assertEqual(self.agent.reflections("Zebra method"),[])
        learned,=self.agent.reflections("Juniper work")
        self.assertEqual(learned["insight"],durable)
        with self.agent.store() as db:
            record=agent_recall.exact_record(db,"reflection:"+learned["id"],self.agent)
            self.assertIn(ident,[link["id"] for link in record["links"]])
            current=agent_recall.exact_record(db,ident,self.agent)
            self.assertEqual((current["source"],current["direction"]),("studio_chat","incoming"))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=AssertionError("Do not repeat the settled model.")) as model:
            self.assertEqual(Agent(self.slot).run(goal=done,route=ROUTE)["state"],"completed")
            model.assert_not_called()
        goal("Cobalt basis","scope-forget-parent",lambda route,prompt,**kw:response(kw,"Cobalt basis",parent_text))
        parent,=self.agent.reflections("Cobalt basis")
        def child(route,prompt,**kw):
            card,=[c for c in json.loads(prompt)["your_memory"]["reminders"] if c.get("thought")==parent_text]
            return response(kw,"Indigo method",child_text,[card["number"]])
        goal("Cobalt basis","scope-forget-child",child)
        descendant,=self.agent.reflections("Indigo method")
        self.assertIn(parent["id"],descendant["parents"])
        hidden, siblings = newer_reflections(self, self.agent)
        def selected(route,prompt,**kw):
            self.assertIn(child_text,prompt)
            self.assertNotIn(parent_text,prompt)
            self.assertNotIn(parent["id"],prompt)
            for marker in hidden:
                self.assertNotIn(marker,prompt)
            fresh=Agent(self.slot)
            self.assertEqual(fresh.forget_reflection(parent["id"]),2)
            return response(kw,"Indigo method","Do not learn from a deleted ancestor.")
        goal("Indigo method","scope-forget-descendant",selected,state="failed")
        assert_siblings_current(self, self.agent, siblings)
        with self.agent.store() as db:
            self.assertEqual(agent_memory.settings(db)["revision"],revision)
        self.assertEqual(self.agent.reflections("Indigo method"),[])
        self.assertIn(durable,str(self.agent.reflections("Juniper work")))

    def test_natural_recent_callback_withdrawal_fences_paid_result(self):
        self.seed_callback()
        goal=self.agent.goal("Consider the current evidence.",loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        def decide(route,prompt,**kw):
            callback,=[item for item in json.loads(prompt)["your_memory"]["recent_observations"]
                       if item["source"]=="studio_callbacks"]
            self.assertIn(CALLBACK,str(callback))
            self.agent.consume_observations([callback["id"]],retain=False)
            return json.dumps(dict(action="answer",next="keep",text="Callback-derived result.")),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=goal)["state"],"failed")
            self.assertEqual(self.agent.run(goal=goal)["state"],"failed")
            self.assertEqual(model.call_count,1)
        self.assertNotIn(CALLBACK,str(self.agent.history("Cedar")))
        self.assertFalse(self.mail.sent)

    def test_iteration_many_received_fragments_and_core_note_across_wakes(self):
        from studio import agent_memory,agent_local,agent_recall
        call,sid=self.seed_call()
        note=self.agent.remember("Core private iteration reminder.")
        self.agent.memory(enabled=True,profile="My private profile.",core=[note])
        call.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id=f"part-{i}",
                 start_ms=i+1,end_ms=i+2,delta=f"Fragment {i}") for i in range(10)])
        goal=self.agent.goal("Consider core private iteration reminder.",
              loop=dict(route=ROUTE,effort="low",steps=2,budget_micros=0))
        def decide(route,prompt,**kw):
            body=json.loads(prompt)["your_memory"]
            self.assertIn("Core private iteration reminder.",str(body["reminders"]))
            self.assertGreaterEqual(len(body["recent_observations"]),10)
            action="reconsider" if model.call_count==1 else "answer"
            return json.dumps(dict(action=action,text="Review complete.",next="keep",
                reflection=dict(topic="",insight="",summary="",importance="normal",used=[]))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
            with self.agent.store() as db:
                sources=json.loads(db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?",(goal,)).fetchone()[0])
                self.assertGreater(sum(map(len,sources.values())),7)
                self.assertTrue(agent_memory.iteration_context(db,goal,1))
            self.assertEqual(Agent(self.slot).run(goal=goal)["state"],"completed")
            self.assertEqual(model.call_count,2)
        with self.agent.store() as db:
            self.assertTrue(agent_recall.iteration_receipt(db,goal))

    def test_action_capable_loop_pins_recent_source_even_without_optional_lesson(self):
        from studio import agent_iterative,agent_memory
        call,sid=self.seed_call()
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["studio_calls"])
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0,studio_actions=["channels"]))
        original=agent_iterative.Iterative._commit
        for withdraw in (False,True):
            goal=self.agent.goal("Review my information.")
            def model(route,prompt,**kw):
                self.assertIn(CAPTION,prompt)
                self.assertIn("remember_reflection",actual_functions(kw))
                return json.dumps(dict(action="answer",text="Considered local source.",next="keep",
                    reflection=dict(topic="",insight="",summary="",importance="normal",used=[]))),(30,8)
            agent=self.agent
            def commit(driver,*args,**kwargs):
                with agent.store() as db:
                    self.assertTrue(agent_memory.iteration_context(db,goal,0,active=True))
                if withdraw:
                    agent.consume_observations([item["id"]],retain=False)
                return original(driver,*args,**kwargs)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as provider,patch.object(
                    agent_iterative.Iterative,"_commit",new=commit):
                result=agent.run(goal=goal)
            self.assertEqual(result["state"],"held" if withdraw else "completed")
            provider.assert_called_once()
        self.assertFalse(self.agent.reflections())

    def _consider_identity_experience(self, topic, source):
        def model(route,prompt,**kw):
            rows=json.loads(prompt)["local_observations"]
            self.assertTrue(any(row["source"]==source for row in rows))
            fields=reflection_fields(kw)
            draft=dict(topic=topic,insight=f"I learned from the {topic} experience.",summary="",
                       importance="high",feeling="",performance=None,
                       used=[],replaces=0)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                   consider=[dict(id=row["id"],retain=True) for row in rows],
                   reflection={k:draft[k] for k in fields})),(25,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as provider:
            self.assertEqual(attention.wake(self.agent),"ready")
            self.assertEqual(self.agent.run()["state"],"completed")
            provider.assert_called_once()

    def _identity_observation_pair(self, second="mail", *, inherited=False, choose_work=False):
        if inherited:
            goal=self.agent.goal("Birch planning",text="Draft another independent planning note for Birch.")
            draft=dict(topic="Birch planning",insight="I planned before starting.",summary="",importance="high",
                       feeling="",performance=None,used=[],replaces=0)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(json.dumps(dict(text="Planned.",reflection=draft)),(25,8))):
                self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0,
                       observation_sources=["studio_calls","personal_mail"],observation_wake=True))
        call=self.live.reserve()
        sid="identity-experience"
        call.dispatch()
        call.settle({"session_id":sid},final=False)
        call.begin_observer(sid)
        call.remember_captions(sid,[dict(type="session.input_transcript.delta",event_id="birch",
                                        start_ms=1,end_ms=20,delta=CAPTION)])
        self._consider_identity_experience("Birch","studio_calls")
        if second in ("fragment","outgoing"):
            call.remember_captions(sid,[dict(type="session."+("input" if second=="fragment" else "output")+"_transcript.delta",
                                          event_id="spruce",start_ms=21,end_ms=40,delta=EMAIL)])
            self._consider_identity_experience("Spruce","studio_calls")
        else:
            self.live.outside(call.ticket,state="ended",seconds=99)
            agent_live.reconcile(self.agent,self.team.send)
            call.settle({"seconds":3},final=True)
            call.end_observer(sid,closed=True)
            if second=="duplicate":
                with patch(__name__+".EMAIL","  "+CAPTION.replace(" ","  ")+"\n"):
                    self.seed_mail(second_message=False)
            else:
                self.seed_mail(second_message=False)
            self._consider_identity_experience("Spruce","personal_mail")
        rows=self.agent.reflections(limit=10)
        experiences=[r for r in rows if r["topic"] in ("Birch","Spruce")]
        self.assertEqual(len(experiences),2)
        self.assertTrue(all(r["observations"] and not r["events"] for r in experiences))
        self.assertEqual(any(r["work"] for r in experiences),inherited)
        goal=self.agent.goal("Birch Spruce",text="Recall both independent experiences.")
        def model(route,prompt,**kw):
            cards=json.loads(prompt)["your_memory"]["reminders"]
            fields=reflection_fields(kw)
            topics=("Birch planning","Birch") if choose_work else ("Birch","Spruce")
            refs=[c["number"] for c in cards if c.get("topic") in topics]
            self.assertEqual(len(refs),2)
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            self.assertTrue(set(refs)<=set(fields["used"]["items"]["enum"]))
            draft=dict(topic="Outlook",insight="I changed after these experiences.",summary="",
                       importance="high",feeling="",performance=None,used=refs,replaces=0)
            return json.dumps(dict(action="answer",text="Thoughtful answer.",next="keep",
                                    reflection={k:draft[k] for k in fields})),(25,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as provider:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            provider.assert_called_once()
        learned,=[r for r in self.agent.reflections(limit=10) if r["topic"]=="Outlook"]
        self.assertTrue(learned["parents"])
        # A repeated or partial observation is still exactly what the agent
        # observed; source labels do not prescribe what it may privately learn.
        with self.agent.store() as db:
            rows=[i for i in attention.iter_observations(db,self.agent,["studio_calls"],retained=True)]
            self.assertEqual(len(rows),2 if second in ("fragment","outgoing") else 1)
            if second=="outgoing":
                self.assertTrue(any(i["body"].get("direction")=="outgoing" for i in rows))
        if second=="mail":
            repeated=self.agent.goal("Outlook Birch Spruce reconsider",text="Compare the previous experiences again.")
            def repeat_model(route,prompt,**kw):
                cards=json.loads(prompt)["your_memory"]["reminders"]
                fields=reflection_fields(kw)
                prior,=[c["number"] for c in cards if c.get("source_id")=="reflection:"+learned["id"]]
                self.assertIn(prior,fields["replaces"]["enum"])
                draft=dict(topic="Outlook",insight="I reconsidered the same sources.",summary="",importance="high",
                           feeling="",performance=None,used=[prior],replaces=prior)
                return json.dumps(dict(action="answer",text="Thoughtful answer.",next="keep",
                                    reflection={k:draft[k] for k in fields})),(25,8)
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=repeat_model) as provider:
                self.assertEqual(self.agent.run(goal=repeated)["state"],"completed")
                provider.assert_called_once()
            revised,=[r for r in self.agent.reflections(limit=10) if r["topic"]=="Outlook" and not r["revised"]]
            self.assertEqual(revised["replaces"],learned["id"])
            self.agent.consume_observations([rows[0]["id"]],retain=False)
            self.assertFalse(any(r["topic"]=="Outlook" for r in Agent(self.slot).reflections(limit=10)))

    def _identity_typed_callback_pair(self, second, distinct):
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0,
            observation_sources=["studio_callbacks"],observation_wake=True))
        receiver,responder,room,card=self.seed_callback()
        self._consider_identity_experience("Cedar primary","studio_callbacks")
        key=receiver.interactive(receiver.get(room),card,operation="experience-second-card")["event_id"]
        responder.respond(responder.card(key),"status",dict(status=second),operation="experience-second-reply")
        self.catch()
        self._consider_identity_experience("Cedar secondary","studio_callbacks")
        with self.agent.store() as db:
            items=list(attention.iter_observations(db,self.agent,["studio_callbacks"],retained=True))
            saved=[json.loads(row[0]) for row in db.execute("SELECT origins FROM agent_insights WHERE scope='personal'")]
            for item in items:
                direct,=[o for o in saved if item["id"] in o.get("direct_observations",{})]
                self.assertEqual(direct["direct_observations"],{item["id"]:True})
                self.assertTrue(any(attention.open_observation(db,self.agent,pin)
                    for page in direct["observations"].values() for pin in page["items"] if pin["id"]==item["id"]))
        self.assertEqual(sorted(i["body"]["coordination"]["facts"]["values"]["status"] for i in items),
                         sorted([CALLBACK,second]))
        self.assertEqual(len({i["id"] for i in items}),2)
        self.assertEqual(len({i["body"]["coordination"]["facts"]["values"]["status"] for i in items})==2,distinct)
        goal=self.agent.goal("Cedar primary secondary",text="Compare the two retained observations.")
        def model(route,prompt,**kw):
            cards=json.loads(prompt)["your_memory"]["reminders"]
            fields=reflection_fields(kw)
            refs=[c["number"] for c in cards if c.get("topic") in ("Cedar primary","Cedar secondary")]
            self.assertEqual(len(refs),2)
            self.assertNotIn("aspect",fields); self.assertNotIn("parents",fields)
            draft=dict(topic="Outlook",insight="I changed after these experiences.",summary="",importance="high",
                       feeling="",performance=None,used=refs,replaces=0)
            return json.dumps(dict(action="answer",text="Reviewed.",next="keep",
                                    reflection={k:draft[k] for k in fields})),(25,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=model) as provider:
            self.assertEqual(self.agent.run(goal=goal)["state"],"completed")
            provider.assert_called_once()
        learned,=[r for r in Agent(self.slot).reflections(limit=10) if r["topic"]=="Outlook"]
        self.assertEqual(len(learned["parents"]),2)
        self.agent.consume_observations([items[0]["id"]],retain=False)
        self.assertFalse(any(r["topic"]=="Outlook" for r in Agent(self.slot).reflections(limit=10)))

    def test_identical_typed_callbacks_keep_two_actual_source_ids(self):
        self._identity_typed_callback_pair(CALLBACK,False)

    def test_typed_callback_value_whitespace_is_distinct_evidence(self):
        self._identity_typed_callback_pair(CALLBACK.replace(" ","  ",1),True)

    def test_reflection_can_use_two_retained_observation_sources(self):
        self._identity_observation_pair()

    def test_duplicate_cross_channel_report_preserves_both_sources(self):
        self._identity_observation_pair("duplicate")

    def test_two_fragments_keep_actual_observed_source_ids(self):
        self._identity_observation_pair("fragment")

    def test_unconfirmed_own_output_keeps_outgoing_source_label(self):
        self._identity_observation_pair("outgoing")

    def test_inherited_work_keeps_actual_direct_call_sources(self):
        self._identity_observation_pair("fragment",inherited=True)

    def test_private_reflection_can_combine_work_and_call_sources(self):
        self._identity_observation_pair("fragment",inherited=True,choose_work=True)

    def test_full_actor_sources(self):
        dm,original,amendment=self.seed_shared()
        self.seed_callback()
        call,sid=self.seed_call()
        self.seed_mail(second_message=False)
        self.assertIn(CAPTION,str(self.memory_page()))
        # Provider confirmation arrives after the Studio terminal receipt.
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        self.seed_unknown()
        self.agent=Agent(self.slot)
        self.catch()
        pages=self.memory_page()
        combined=[p for p in pages if p["source"]=="mixed"]
        self.assertTrue(combined)
        seen=[i for p in combined for i in p["items"]]
        self.assertEqual(len({i["id"] for i in seen}),len(seen))
        for text in (DM,CORRECTION,CAPTION,EMAIL,CALLBACK):
            self.assertIn(text,str(seen))
        self.assertIn(UNKNOWN,str(seen)) # received input remains despite unknown terminal
        past=next(i["body"] for i in seen if i["source"]=="studio_chat" and i["source_id"]==original)
        self.assertTrue(past.get("superseded"))
        self.assertIn(GROUP,str(past)) # Raw record stays historical; correction marks it amended.
        self.assertIn(NOTE,str(self.agent.recall("Maple")))
        # A replay cannot re-emit the same source or expand personal data into Studio.
        before=[(i["id"],i["stamp"]) for i in seen]
        self.catch()
        self.assertEqual(before,[(i["id"],i["stamp"]) for p in self.memory_page() if p["source"]=="mixed" for i in p["items"]])
        self.assertFalse(any(x in str(self.team.sent) for x in (CAPTION,UNKNOWN,EMAIL,EMAIL2,NOTE,LESSON)))
        self.assertEqual(self.mail.sent,[])
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0,
                   observation_sources=list(attention.SOURCES),observation_wake=True))
        prompts=[]
        def decide(route,prompt,**kw):
            self.assertEqual(route,ROUTE)
            packet=json.loads(prompt)
            rows=packet["local_observations"]
            self.assertIn("remember_reflection",actual_functions(kw))
            self.assertIn(UNKNOWN,prompt)
            self.assertTrue(all(row.get("source") for row in rows))
            for text in (DM,CORRECTION,CAPTION,EMAIL,CALLBACK):
                self.assertIn(text,prompt)
            prompts.append(prompt)
            lesson=dict(topic="Unified experience",insight=LESSON,summary="Keep provenance.",
                        importance="normal",feeling="")
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                   consider=[dict(id=row["id"],retain=True) for row in rows],
                   reflection=lesson)),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(attention.wake(self.agent),"ready")
            model.assert_not_called()
            self.agent=Agent(self.slot)
            state=self.agent.run()
            self.assertEqual(state["state"],"completed")
            self.assertEqual(model.call_count,1)
            self.agent=Agent(self.slot)
            self.assertEqual(attention.wake(self.agent),"idle")
            self.assertEqual(model.call_count,1)
        item,=self.agent.reflections("Unified experience")
        self.assertEqual(item["insight"],LESSON)
        self.assertTrue(item["tentative"])
        self.assertEqual(item["source"],"reflection")
        self.assertGreaterEqual(len(item["provenance"]),3)
        exact=self.agent.open_observations([i["id"] for i in seen])["items"]
        self.assertEqual(len(exact),len(seen))
        self.assertFalse(any(row["pending"] for row in exact))
        self.assertTrue(any(CAPTION in str(row) for row in exact))
        reference,=[row for row in exact if row["source"]=="personal_mail"]
        self.assertEqual((reference["title"],reference["text"]),(SUBJECT,""))
        self.assertNotIn(EMAIL,str(exact))
        reflection,=self.agent.open_observations(["reflection:"+item["id"]])["items"]
        self.assertIn(LESSON,reflection["text"])
        self.assertIn(dict(id=reference["id"],relation="source"),reflection["links"])
        with patch.object(client_agentmail,"_request",side_effect=AssertionError("History is local.")):
            for query,text in (("Birch",CAPTION),("Spruce",SUBJECT),("Cedar",CALLBACK),("Quartz",CORRECTION)):
                history=self.agent.history(query)
                self.assertIn(text,str(history))
                self.assertNotIn(EMAIL,str(history))
        self.assertEqual(self.agent.mailbox.open(reference["id"],purpose=mail.PURPOSE)["text"],EMAIL)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE route=?",(ROUTE,)).fetchone()[0],1)
            self.assertEqual({r[0] for r in db.execute("SELECT payer FROM agent_model_runs WHERE route=?",(ROUTE,))},{"own"})
        with TemporaryDirectory() as folder:
            archive=Path(folder)/"archive"
            self.agent.export(archive)
            for text in (CAPTION,UNKNOWN,EMAIL,EMAIL2,SUBJECT,mail.CONTACT,LESSON):
                self.assertNotIn(text,archive.read_text())
        # Withdraw the source of the internally labelled conclusion; another
        # unrelated private note and the independently sourced mail survive.
        self.agent.consume_observations([next(i["id"] for i in seen if i["source_id"]==dm and i["source"]=="studio_chat")],retain=False)
        self.assertEqual(self.agent.reflections("Unified experience"),[])
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE topic='Unified experience'").fetchone())
            self.assertNotIn(LESSON.encode(),db.serialize())
        # The actor's discard does not remove the original signed Studio
        # message or other locally retained sources.
        signed=agent_messages.events(self.agent,self.transport,after=dm-1)
        self.assertTrue(any(row["id"]==dm and row["text"]==DM for row in signed["events"]))
        self.assertIn(NOTE,str(self.agent.recall("Maple")))
        surviving,=[r for r in self.agent.history("Spruce")["personal"]["items"] if r["source"]=="personal_mail"]
        self.assertEqual((surviving["id"],surviving["text"]),(reference["id"],SUBJECT))
        self.assertEqual(self.agent.mailbox.open(surviving["id"],purpose=mail.PURPOSE)["text"],EMAIL)
        self.assertNotIn(DM,str(self.agent.history("Juniper")))
        self.assertFalse(any(x in str(self.team.sent) for x in (CAPTION,UNKNOWN,EMAIL,EMAIL2,NOTE,LESSON)))

    def test_explicit_source_discard_retires_evicted_ancestry_and_exact_work_receipt(self):
        from studio import agent_memory,agent_recall,agent_local
        call,sid=self.seed_call()
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["studio_calls"])
        source=item["id"]
        self.agent.consume_observations([source],retain=True)
        same_phrase_note=self.agent.remember("Independent personal note mentions "+source)
        # A real completed private decision used the received caption.
        work=self.agent.goal("Review the private call.",loop=dict(route=ROUTE,effort="low",steps=1,budget_micros=0))
        def decide(route,prompt,**kw):
            self.assertIn(CAPTION,prompt)
            return json.dumps(dict(action="answer",text="The original work reply stays in audit.",next="keep",
                reflection=dict(topic="",insight="",summary="",importance="normal",used=[]))),(30,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=work)["state"],"completed")
            model.assert_called_once()
        with self.agent.store(write=True) as db:
            now=agent_local.now()
            def learn(key,origin,prose):
                pin=agent_recall.record_pin(db,origin,self.agent)
                self.assertTrue(pin)
                agent_memory._remember(db,key,"personal",
                    dict(topic=key,insight=prose,summary="",importance=2,parents=[],
                         origins=dict(local_records={origin:pin})),now)
            learn("first",source,"A first reflection from a received caption.")
            learn("next","reflection:first","An intermediate reflection from that exact source.")
            learn("last","reflection:next","A later derived thought survives the working-set eviction.")
            learn("work-derived",work,"An interpretation of the original private work.")
            learn("independent",same_phrase_note,"An unrelated working reflection must remain.")
            agent_memory._evict(db,list(db.execute("SELECT * FROM agent_insights WHERE id IN ('first','next')")))
            last=db.execute("SELECT id,scope,parents,origins FROM agent_insights WHERE id='last'").fetchone()
            self.assertEqual(set(json.loads(last["parents"])),{"first","next"})
            self.assertEqual(json.loads(last["origins"])["local_records"][source],
                             agent_recall.record_pin(db,source,self.agent))
            self.assertIn(source,agent_memory._reflection_dependencies(db,last,{}))
            links=agent_memory.iteration_context(db,work,1,_receipt_links=True)
            self.assertIn(source,links["local_records"])
            lineage=json.loads(db.execute("SELECT origins FROM agent_insights WHERE id='work-derived'").fetchone()[0])
            self.assertIn(work,lineage["work"])
            self.assertEqual(lineage["iterations"][work],agent_recall.iteration_receipt(db,work))
            self.assertEqual(lineage["local_records"][source],agent_recall.record_pin(db,source,self.agent))
        cold=Agent(self.slot)
        cold.consume_observations([source],retain=False)
        with cold.store() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM agent_insights")],["independent"])
            self.assertNotIn(b"A later derived thought survives",db.serialize())
            self.assertNotIn(b"An interpretation of the original private work",db.serialize())
            self.assertIn(b"The original work reply stays in audit.",db.serialize())
            self.assertTrue(db.execute("SELECT 1 FROM goals WHERE id=? AND state='completed'",(work,)).fetchone())
        self.assertIn(NOTE,str(cold.recall("Maple")))
        self.assertTrue(cold.open_observations([same_phrase_note])["items"])
        self.assertEqual(cold.open_observations([source])["items"],[])

    def test_exact_owner_event_retirement_does_not_match_another_placement(self):
        from studio import agent_memory,agent_local
        dm,_,_=self.seed_shared()
        with self.agent.store(write=True) as db:
            actual=agent_memory.owner(db)
            foreign="owner:"+("0"*64)
            self.assertNotEqual(actual,foreign)
            item=next(i for i in attention.iter_observations(db,self.agent,["studio_chat"])
                      if i["source_id"]==dm)
            # Legacy signed event origins are numeric within the original
            # owner placement. A historical different placement may reuse the
            # same numeric event and is not the current local discard source.
            for key,scope in (("actual",actual),("foreign",foreign)):
                draft=dict(topic=key,insight=key+" learned source",summary="",importance=2,
                           parents=[],origins=dict(events={str(dm):item["stamp"]}))
                with self.assertRaisesRegex(ValueError,"belongs to the local actor"):
                    agent_memory._remember(db,key,scope,draft,agent_local.now())
                agent_memory._remember(db,key,"personal",draft,agent_local.now())
                db.execute("UPDATE agent_insights SET scope=? WHERE id=?",(scope,key))
            self.assertEqual(dict(db.execute("SELECT id,scope FROM agent_insights")),
                             {"actual":actual,"foreign":foreign})
        self.agent.consume_observations([item["id"]],retain=False)
        with self.agent.store() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM agent_insights")],["foreign"])
            self.assertNotIn(b"actual learned source",db.serialize())
            self.assertIn(b"foreign learned source",db.serialize())

    def test_explicit_source_discard_scrubs_pending_lesson_not_model_receipt(self):
        from studio import agent_iterative,agent_memory
        call,sid=self.seed_call()
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=1,budget_micros=0,
            observation_sources=["studio_calls"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"ready")
        with self.agent.store() as db:
            goal,=db.execute("SELECT id FROM goals WHERE state='loop_ready'").fetchone()
            item,=attention.observations(db,self.agent,["studio_calls"])
        insight="Private pending derived lesson from the original received sentence."
        def decide(route,prompt,**kw):
            observation,=json.loads(prompt)["local_observations"]
            self.assertEqual(observation["id"],item["id"])
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=item["id"],retain=True)],reflection=dict(topic="Pending call lesson",
                    insight=insight,summary="",importance="high",feeling=""))),(30,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model,patch.object(
                agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost before checkpoint")):
            with self.assertRaisesRegex(RuntimeError,"Lost before checkpoint"):
                self.agent.run(goal=goal)
            model.assert_called_once()
        with self.agent.store(write=True) as db:
            row,=db.execute("SELECT request,data FROM agent_pending_insights").fetchall()
            before=json.loads(row["data"])
            # The settled model step has proposed a private lesson. Its
            # local observation disposition has not committed yet.
            self.assertEqual(before["draft"]["insight"],insight)
            self.assertFalse(self.agent.reflections("Pending call lesson"))
            receipt_sql="""SELECT state,digest,usage_ref,inputs,outputs,cost,dispatches
                           FROM agent_model_runs WHERE request_id=?"""
            receipt=tuple(db.execute(receipt_sql,(row["request"],)).fetchone())
            self.assertEqual(receipt[0],"completed")
            # Unrelated valid source-bound draft stays byte-for-byte intact.
            note=db.execute("SELECT id,text FROM memories").fetchone()
            unrelated=json.dumps(dict(scope="personal",draft=dict(topic="Unrelated",insight="Independent draft.",
                    parents=[],origins=dict(notes={note[0]:agent_memory.digest(note[1])}))))
            db.execute("INSERT INTO agent_pending_insights(request,data,event) VALUES('independent',?,0)",(unrelated,))
        cold=Agent(self.slot)
        cold.consume_observations([item["id"]],retain=False)
        with cold.store() as db:
            current=agent_memory.pending(db,row["request"])
            self.assertEqual(current,dict(before,draft={k:before["draft"][k] for k in ("parents","origins")}))
            self.assertFalse(cold.reflections("Pending call lesson"))
            self.assertNotIn(insight.encode(),db.serialize())
            self.assertEqual(db.execute("SELECT data FROM agent_pending_insights WHERE request='independent'").fetchone()[0],unrelated)
            self.assertEqual(tuple(db.execute(receipt_sql,(row["request"],)).fetchone()),receipt)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            self.assertEqual(cold.run(goal=goal)["state"],"completed")
            model.assert_not_called()
        self.assertFalse(cold.reflections("Pending call lesson"))
        with cold.store() as db:
            self.assertIsNone(agent_memory.pending(db,row["request"]))
            self.assertNotIn(insight.encode(),db.serialize())
            self.assertEqual(tuple(db.execute(receipt_sql,(row["request"],)).fetchone()),receipt)

    def test_discard_earlier_iteration_source_erases_later_pending_lesson(self):
        self.earlier_iteration_source_erasure(during_inference=False)

    def test_discard_earlier_iteration_source_during_later_inference_cannot_recreate_lesson(self):
        self.earlier_iteration_source_erasure(during_inference=True)

    def earlier_iteration_source_erasure(self, *, during_inference):
        from studio import agent_iterative,agent_local,agent_memory
        from tests.test_agent_personal_reflections import lesson
        self.seed_mail(second_message=False)
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["personal_mail"])
        source=item["id"]
        self.agent.consume_observations([source],retain=True)
        self.assertEqual(self.agent.mailbox.open(source,purpose=mail.PURPOSE)["text"],EMAIL)
        independent=self.agent.remember("An independent notebook work item.")
        goal=self.agent.goal("Review an earlier source with a separate note.",loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        def choice(action,body,reflection=None):
            return json.dumps(dict(action=action,text=body,next="keep",reflection=reflection or lesson("",""))),(30,8)
        pending="A private newly learned conclusion from the earlier source in this work."
        summary="Earlier-only private takeaway awaits review."
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            model.return_value=choice("reconsider",dict(query="",cursor="",open=[source]))
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
            def step2(route,prompt,**kw):
                card,=[r for r in json.loads(prompt)["your_memory"]["reminders"] if r["kind"]=="history"]
                self.assertEqual((card["source_id"],card["source_kind"]),(source,"personal_mail"))
                self.assertEqual((card["record"]["title"],card["record"]["text"]),(SUBJECT,""))
                self.assertNotIn(EMAIL,prompt)
                return choice("reconsider",dict(query="",cursor="",open=[independent]))
            model.side_effect=step2
            self.assertEqual(Agent(self.slot).run(goal=goal,steps=1)["state"],"ready")
            # Real newly received signed conversations occupy the bounded
            # recent context. The final model sees a different exact page;
            # only the earlier checkpoint lineage still links the old mail.
            for i in range(15):
                self.owner("message",member_id="coordinator",body=f"Independent new current observation {i}.")
            self.catch()
            # A genuinely separate completed draft whose earlier source was not
            # present remains pending and must not inherit this goal's lineage.
            other=self.agent.goal("Record another independent item.",loop=dict(route=ROUTE,effort="low",steps=1,budget_micros=0))
            other_request=agent_local.decision_key(self.agent.identity,other,0)
            def unrelated(route,prompt,**kw):
                self.assertNotIn(source,prompt)
                return choice("answer","Another original reply.",lesson("Independent lesson","An unrelated retained conclusion."))
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=unrelated) as independent_model,patch.object(
                    agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic lost checkpoint")):
                with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                    Agent(self.slot).run(goal=other,steps=1)
                independent_model.assert_called_once()
            with self.agent.store() as db:
                unrelated_raw=db.execute("SELECT data FROM agent_pending_insights WHERE request=?",(other_request,)).fetchone()[0]
                self.assertEqual(json.loads(unrelated_raw)["draft"]["insight"],"An unrelated retained conclusion.")
            def step3(route,prompt,**kw):
                self.assertNotIn(source,prompt)
                self.assertNotIn(SUBJECT,prompt)
                self.assertNotIn(EMAIL,prompt)
                self.assertIn(independent,prompt)
                if during_inference:
                    Agent(self.slot).consume_observations([source],retain=False)
                return choice("answer","The original completed audit reply stays.",lesson("Mixed work lesson",pending,summary=summary))
            model.side_effect=step3
            if during_inference:
                self.assertEqual(Agent(self.slot).run(goal=goal,steps=1)["state"],"held")
            else:
                with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic lost checkpoint")):
                    with self.assertRaisesRegex(RuntimeError,"lost checkpoint"):
                        Agent(self.slot).run(goal=goal,steps=1)
            self.assertEqual(model.call_count,3)
        request=agent_local.decision_key(self.agent.identity,goal,2)
        with self.agent.store() as db:
            before=agent_memory.pending(db,request)
            if not during_inference:
                self.assertEqual(before["draft"]["insight"],pending)
            self.assertNotIn(source,json.dumps(before["draft"]))
            original=agent_inference.receipt(db,self.agent.actor,request)
            self.assertEqual(original["state"],"completed")
            lineage=agent_memory.iteration_context(db,goal,2,active=True,_receipt_links=True)
            self.assertIn(source,lineage["local_records"])
        if not during_inference:
            Agent(self.slot).consume_observations([source],retain=False)
        with self.agent.store() as db:
            data=agent_memory.pending(db,request)
            self.assertEqual(agent_inference.receipt(db,self.agent.actor,request),original)
            raw=db.serialize()
            still_present=any(text.encode() in raw for text in (pending,summary,"Mixed work lesson"))
            self.assertEqual(db.execute("SELECT data FROM agent_pending_insights WHERE request=?",(other_request,)).fetchone()[0],unrelated_raw)
            draft_fields=set(data["draft"])
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=AssertionError("No provider replay.")) as model:
            self.assertEqual(Agent(self.slot).run(goal=goal)["state"],"held")
            model.assert_not_called()
        self.assertFalse(still_present,"Pending learned text must be erased from the original local image.")
        self.assertEqual(draft_fields,{"parents","origins"})
        self.assertEqual(data,dict(before,draft={k:before["draft"][k] for k in draft_fields}))

    def test_late_group_correction_withdraws_derived_reflection_without_inference(self):
        room=self.owner("create_group",title="Build review room",members=["coordinator"])["group_id"]
        key=self.owner("group_message",group_id=room,revision=1,body=GROUP)["event_id"]
        self.catch()
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=1,budget_micros=0,
              observation_sources=["studio_chat"],observation_wake=True))
        def choose(route,prompt,**kw):
            row,=json.loads(prompt)["local_observations"]
            self.assertIn(GROUP,prompt)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                   consider=[dict(id=row["id"],retain=True)],
                   reflection=dict(topic="Quartz source",insight="Use the earlier Quartz estimate.",
                                   summary="Quartz estimate.",importance="normal",feeling=""))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=choose) as model:
            self.assertEqual(attention.wake(self.agent),"ready")
            self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(model.call_count,1)
            self.assertEqual(len(self.agent.reflections("Quartz source")),1)
            self.agent=Agent(self.slot)
            self.owner("group_message",group_id=room,revision=1,body=CORRECTION,supersedes=key)
            self.catch()
            self.assertEqual(self.agent.reflections("Quartz source"),[])
            rows=self.agent.history("Quartz")["personal"]["items"]
            self.assertTrue(any(CORRECTION in str(row) for row in rows))
            old=next(row for row in rows if GROUP in str(row))
            self.assertTrue(old.get("superseded"))
            self.assertIn(NOTE,str(self.agent.recall("Maple")))
            self.assertEqual(model.call_count,1)

    def test_email_reply_pages_are_distinct_and_no_context_widening(self):
        self.seed_shared()
        call,sid=self.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        self.seed_mail(reply=True)
        pages=self.memory_page()
        isolated=[p for p in pages if p["source"]=="personal_mail"]
        self.assertEqual(len(isolated),2)
        ids={p["items"][0]["body"]["text"]:p["items"][0]["id"] for p in isolated}
        senders={EMAIL:mail.CONTACT,EMAIL2:"other@different.example"}
        titles={EMAIL:SUBJECT,EMAIL2:SUBJECT2}
        self.assertEqual(set(ids),set(senders))
        self.assertNotEqual(ids[EMAIL],ids[EMAIL2])
        for p in isolated:
            self.assertEqual(len(p["items"]),1)
            body=str(p)
            self.assertTrue((EMAIL in body) ^ (EMAIL2 in body))
            for x in (DM,CAPTION,GROUP,CORRECTION,NOTE,LESSON):
                self.assertNotIn(x,body)
        self.assertFalse(self.mail.sent)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=3,budget_micros=0,
              observation_sources=["personal_mail"],observation_wake=True))
        seen=[]
        def reply(route,prompt,**kw):
            packet=json.loads(prompt)
            self.assertEqual(route,ROUTE)
            row,=packet["local_observations"]
            self.assertTrue(row["reply_allowed"])
            # Recalling the other letter privately does not authorize answering it.
            current=row["text"]
            self.assertEqual(row["id"],ids[current])
            other=EMAIL2 if current==EMAIL else EMAIL
            memory=packet.pop("your_memory")
            self.assertIn("I keep source-specific private records.",memory["profile"])
            recalled,=[r for r in memory["reminders"] if r.get("source_kind")=="personal_mail"]
            self.assertEqual((recalled["source_id"],recalled["audience"],recalled["direction"]),
                             (ids[other],"mailbox","incoming"))
            self.assertEqual(recalled["thought"],titles[other])
            self.assertNotIn(other,prompt)
            self.assertEqual(recalled["who"],"claimed sender: "+senders[other])
            # The same private mind sees its current recent experience.
            # None of this source context enters the actual email reply offer.
            recent={r["text"]:r for r in memory["recent_observations"]}
            for text,source,audience in ((DM,"studio_chat","direct"),
                    (CORRECTION,"studio_chat","group"),(CAPTION,"studio_calls","private_call")):
                self.assertEqual((recent[text]["source"],recent[text]["audience"],recent[text]["direction"]),
                                 (source,audience,"incoming"))
            self.assertNotIn(row["id"],{item["id"] for item in memory["recent_observations"]})
            for private in (GROUP,NOTE,LESSON):
                self.assertNotIn(private,prompt)
            fields=actual_functions(kw)
            for private in (DM,CAPTION,GROUP,CORRECTION,NOTE,LESSON):
                self.assertNotIn(private,str((packet,fields)))
            self.assertEqual(fields["reply_email"]["properties"]["id"]["enum"],[row["id"]])
            self.assertEqual(fields["manage_observations"]["properties"]["discard"]["items"],{"type":"string"})
            self.assertEqual(attention.managed_ids([row["id"]],[row["id"]],[]),([row["id"]],[]))
            with self.assertRaises(ValueError):
                attention.managed_ids([row["id"]],[ids[other]],[])
            for private in (other,titles[other],ids[other],*senders.values()):
                self.assertNotIn(private,str((packet,fields)))
            answer="Use the Spruce example." if current==EMAIL else "Use the Willow example."
            seen.append(answer)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                   consider=[dict(id=row["id"],retain=True)],mail_reply=dict(id=row["id"],text=answer))),(40,12)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=reply) as model:
            for _ in range(2):
                self.assertEqual(attention.wake(self.agent),"ready")
                self.agent=Agent(self.slot)
                self.assertEqual(self.agent.run()["state"],"completed")
            self.assertEqual(model.call_count,2)
            self.assertEqual(attention.wake(self.agent),"idle")
        self.assertFalse(self.mail.sent) # A committed decision does not dispatch in generation.
        self.agent=Agent(self.slot)
        for _ in range(2):
            self.assertEqual(self.agent.mailbox.dispatch_reply(),"accepted")
        self.assertEqual(self.agent.mailbox.dispatch_reply(),"idle")
        self.assertEqual(len(self.mail.sent),2)
        self.assertCountEqual(self.mail.sent,[
            dict(to=[senders[EMAIL]],text="Use the Spruce example.",track_opens=False,reply_all=False),
            dict(to=[senders[EMAIL2]],text="Use the Willow example.",track_opens=False,reply_all=False)])
        self.assertTrue(all(text not in str(self.team.sent) for text in seen))
        for text,ident in ids.items():
            original=self.agent.mailbox.open(ident,purpose=mail.PURPOSE)
            self.assertEqual((original["text"],original["claimed_sender"]),(text,senders[text]))
            self.assertNotIn("reply_allowed",original)
        self.assertEqual(len(self.mail.sent),2)

    def authored_channel(self):
        from studio import agent_arrival,agent_chat
        child=self.team.invite(self.team.load());self.team.place()
        member=agent_arrival.call(child,"status",{},self.transport)["member"]
        room=self.owner("create_group",title="Own receipt workshop",members=["coordinator",member])["group_id"]
        return agent_chat.Client(self.agent,self.transport),room,child,member

    def test_own_signed_replay_before_lost_ack_recovery_does_not_wake(self):
        from studio import agent_arrival,agent_chat,agent_call_memory
        child=self.team.invite(self.team.load())
        self.team.place()
        member=agent_arrival.call(child,"status",{},self.transport)["member"]
        room=self.owner("create_group",title="Own replay workshop",members=["coordinator",member])["group_id"]
        self.catch()
        for item in self.agent.observations()["items"]:
            self.agent.consume_observations([item["id"]],retain=True)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=1,budget_micros=0,
              observation_sources=["studio_chat"],observation_wake=True))
        self.assertEqual(attention.wake(self.agent),"idle")
        def lost(packet):
            result=self.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="post":
                raise OSError("Lost exact synthetic authored acknowledgement.")
            return result
        lost.studio_origin=self.transport.studio_origin
        def post(body,operation,**fields):
            chat=agent_chat.Client(self.agent,lost)
            with self.assertRaises(OSError):
                chat.post(chat.get(room),body,operation=operation,**fields)
            self.agent=Agent(self.slot)
            self.assertEqual(self.catch(),"caught_up")
            self.assertEqual(attention.wake(self.agent),"idle")
            with self.agent.store() as db:
                row,=[i for i in attention.iter_observations(db,self.agent,["studio_chat"])
                      if i["body"].get("text")==body]
                self.assertEqual((row["body"]["direction"],row["pending"]),("outgoing",False))
                self.assertFalse(agent_call_memory._own_replies(db,[row]))
                self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
            return row
        original=post("Exact own output before acknowledgement.","lost-own-replay")
        chat=agent_chat.Client(self.agent,self.transport)
        committed=chat.receipt("lost-own-replay")
        self.assertEqual(committed["event_id"],original["source_id"])
        self.assertEqual(chat.receipt("lost-own-replay"),committed)
        with self.agent.store() as db:
            self.assertTrue(agent_call_memory._own_replies(db,[original]))
        replacement=post("Exact own correction before acknowledgement.","lost-own-correction",
                         supersedes=original["source_id"])
        with self.agent.store() as db:
            old,=attention.open_ids(db,self.agent,[original["id"]])
            self.assertTrue(old["body"]["superseded"])
            raw=json.loads(db.execute("SELECT payload FROM arrival_observations WHERE event=?",(original["source_id"],)).fetchone()[0])
            self.assertEqual(raw["superseded_by"],replacement["source_id"])
            self.assertFalse(old["pending"])
        self.agent.consume_observations([replacement["id"]],retain=False)
        self.assertEqual(agent_chat.Client(self.agent,self.transport).receipt("lost-own-correction")["event_id"],
                         replacement["source_id"])
        self.assertFalse(self.agent.open_observations([replacement["id"]])["items"])
        # The historical name can now belong to another actor. Seed a
        # roster rename, then obtain the genuine signed post and replay.
        with self.team.db() as db:
            db.execute("UPDATE org_members SET name='Renamed current actor' WHERE id='coordinator'")
            db.execute("UPDATE org_members SET name=%s WHERE id=%s",(original["body"]["name"],member))
        other=agent_chat.Client(child,self.transport)
        incoming=other.post(other.get(room),"Same-name peer incoming.",operation="other-replay")["event_id"]
        self.assertEqual(self.catch(),"caught_up")
        with self.agent.store() as db:
            row,=[i for i in attention.iter_observations(db,self.agent,["studio_chat"]) if i["source_id"]==incoming]
            self.assertEqual((row["body"]["direction"],row["pending"]),("incoming",True))
            self.assertEqual(row["body"]["name"],original["body"]["name"])
            self.assertNotEqual(row["body"]["sender"],original["body"]["sender"])
        self.assertEqual(attention.wake(self.agent),"ready")
        self.assertTrue(self.agent.history("Exact own output")["personal"]["items"])

    def test_own_progress_and_handoff_replay_stay_retained_and_callback_pending(self):
        from studio import agent_arrival,agent_call_memory,agent_store
        chat,room,child,member=self.authored_channel()
        self.catch()
        event=self.owner("message",member_id="coordinator",body="Synthetic incoming owner question.")["event_id"]
        inbox=agent_messages.poll(self.agent,self.transport,observe=True)["result"]
        msg=next(i for i in inbox["messages"] if i["id"]==event)
        delivery=[]
        def lost(packet):
            result=self.transport(packet)
            if packet["action"] in ("deliver","post"):
                if packet["action"]=="deliver":
                    delivery.append(packet["data"])
                raise OSError("Lost exact synthetic authored acknowledgement.")
            return result
        lost.studio_origin=self.transport.studio_origin
        with self.assertRaises(OSError):
            agent_messages.deliver(self.agent,event,"Synthetic own progress.",lost,source=msg["source"])
        with self.assertRaises(OSError):
            agent_messages.post(self.agent,member,"Synthetic own handoff.",lost,operation="lost-own-handoff")
        self.agent=Agent(self.slot)
        self.catch()
        with self.agent.store() as db:
            rows={i["body"].get("text"):i for i in attention.iter_observations(db,self.agent,["studio_chat"])}
            for text in ("Synthetic own progress.","Synthetic own handoff."):
                row=rows[text]
                self.assertEqual((row["body"]["direction"],row["pending"]),("outgoing",False))
                self.assertFalse(agent_call_memory._own_replies(db,[row]))
            self.assertTrue(rows["Synthetic incoming owner question."]["pending"])
        # Exact reply recovery is still a receipt, not fabricated by catch-up.
        proof=agent_arrival.call(self.agent,"poll",dict(receipt=event,checksum=agent_store.digest(delivery[0])),self.transport)["result"]
        self.assertEqual(proof["event"],rows["Synthetic own progress."]["source_id"])
        with self.agent.store() as db:
            self.assertTrue(agent_call_memory._own_replies(db,[rows["Synthetic own progress."]]))
        sent=agent_messages.post(self.agent,member,"Synthetic own handoff.",self.transport,operation="lost-own-handoff")
        self.assertEqual(sent["result"]["event"],rows["Synthetic own handoff."]["source_id"])
        # Receiving a typed response to our card is still incoming pending.
        from studio import agent_chat
        receiver=agent_chat.Client(self.agent,self.transport)
        responder=agent_chat.Client(child,self.transport)
        native=receiver.create("Callback source",operation="own-replay-card-room")["group_id"]
        contact=next(c for c in receiver.contacts()["items"] if c["id"]==member)
        invitation=receiver.invite(receiver.get(native),contact,operation="own-replay-card-invite")
        offer=next(c for c in responder.invitations()["items"] if c["id"]==invitation["invitation"])
        responder.accept(offer,operation="own-replay-card-accept")
        card=dict(title="Routine check",text="Supply routine synthetic status.",data={},
                  receiver="coordinator",expires=self.live.now+3600,
                  actions=[dict(id="status",label="Send status",inputSchema=dict(type="object",
                      properties={"status":dict(type="string",title="Status",maxLength=80)},
                      required=["status"],additionalProperties=False))])
        key=receiver.interactive(receiver.get(native),card,operation="own-replay-card")["event_id"]
        responder.respond(responder.card(key),"status",dict(status=CALLBACK),operation="own-replay-card-response")
        self.catch()
        with self.agent.store() as db:
            row,=[i for i in attention.iter_observations(db,self.agent,["studio_callbacks"])
                  if i["body"].get("coordination",{}).get("type")=="card.response"]
            self.assertTrue(row["pending"])
            self.assertEqual(row["body"]["direction"],"observed")
            self.assertEqual(row["body"]["sender"],member)

    def test_own_replay_does_not_widen_group_after_leaving_and_rejoining(self):
        from studio import agent_chat
        chat,room,child,member=self.authored_channel()
        self.catch()
        def lost(packet):
            result=self.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="post":
                raise OSError("Lost synthetic authored acknowledgement.")
            return result
        lost.studio_origin=self.transport.studio_origin
        before="Unseen own output before leaving."
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lost).post(chat.get(room),before,operation="lost-before-leave")
        chat.leave(chat.get(room),operation="leave-before-replay")
        self.catch()
        self.assertFalse(any(before in r["text"] for r in self.agent.history(before)["personal"]["items"]))
        self.owner("add_group",group_id=room,revision=2,members=["coordinator"])
        self.catch()
        self.assertTrue(chat.receipt("lost-before-leave")["event_id"])
        self.assertFalse(any(before in r["text"] for r in self.agent.history(before)["personal"]["items"]))
        after="Own output in newly joined audience."
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lost).post(chat.get(room),after,operation="lost-after-rejoin")
        self.agent=Agent(self.slot)
        self.catch()
        with self.agent.store() as db:
            row,=[i for i in attention.iter_observations(db,self.agent,["studio_chat"]) if i["body"].get("text")==after]
            self.assertEqual((row["body"]["direction"],row["pending"]),("outgoing",False))

    def test_exact_native_post_receipt_is_local_before_leave_and_replay(self):
        from studio import agent_chat
        self.seed_call()
        chat,room,child,member=self.authored_channel()
        self.catch()
        words="A deliberate outgoing project update."
        sent=chat.post(chat.get(room),words,operation="own-exact-post")
        ident=sent["event_id"]
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s",(ident,)).fetchone()[0],words)
            self.assertEqual(json.loads(db.execute("""SELECT result FROM org_arrival_receipts
                WHERE operation='own-exact-post' AND action='chat'""").fetchone()[0]),sent)
        with self.agent.store() as db:
            original=db.execute("""SELECT payload,pending FROM arrival_observations WHERE event=?""",(ident,)).fetchone()
            self.assertEqual((json.loads(original["payload"])["text"],original["pending"]),(words,0))
        self.assertIsNone(agent_chat.Client(child,self.transport).receipt("own-exact-post"))
        chat.leave(chat.get(room),operation="own-post-leave")
        self.assertEqual(chat.receipt("own-exact-post"),sent)
        self.catch()
        result=self.agent.history(words)["personal"]["items"]
        self.assertEqual(len(result),1)
        self.assertIn(words,result[0]["text"])
        self.assertEqual((result[0]["direction"],result[0]["audience"]),("outgoing","group"))
        self.assertTrue(self.agent.history(CAPTION)["personal"]["items"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations WHERE event=?",(ident,)).fetchone()[0],1)

    def test_lost_native_post_receipt_reopens_only_current_own_event(self):
        from studio import agent_chat
        chat,room,child,member=self.authored_channel()
        def lost(packet):
            result=self.transport(packet)
            if packet["action"]=="chat" and packet["data"].get("action")=="post":
                raise OSError("The exact post response was lost.")
            return result
        lost.studio_origin=self.transport.studio_origin
        outgoing="Lost acknowledgement of the exact authored post."
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lost).post(chat.get(room),outgoing,operation="lost-own-post")
        self.assertFalse(self.agent.history(outgoing)["personal"]["items"])
        committed=chat.receipt("lost-own-post")
        self.assertTrue(committed["event_id"])
        self.assertTrue(self.agent.history(outgoing)["personal"]["items"])
        self.catch()
        self.assertEqual(len(self.agent.history(outgoing)["personal"]["items"]),1)
        hidden="Another lost acknowledgement before leaving."
        with self.assertRaises(OSError):
            agent_chat.Client(self.agent,lost).post(chat.get(room),hidden,operation="lost-then-leave")
        chat.leave(chat.get(room),operation="leave-lost-own-post")
        self.assertTrue(chat.receipt("lost-then-leave")["event_id"])
        self.catch()
        self.assertFalse(any(hidden in r["text"] for r in self.agent.history(hidden)["personal"]["items"]))
        self.assertEqual(len(self.agent.history(outgoing)["personal"]["items"]),1)

    def test_authored_interactive_and_peer_dm_receipts_preserve_exact_local_display(self):
        from studio import agent_chat,agent_messages,agent_observation_turn,agent_call_memory
        chat,room,child,member=self.authored_channel()
        native=chat.create("Own card and contact",operation="own-native-card")["group_id"]
        contact=next(c for c in chat.contacts()["items"] if c["id"]==member)
        invite=chat.invite(chat.get(native),contact,operation="own-card-invite")
        peer=agent_chat.Client(child,self.transport)
        offer=next(x for x in peer.invitations()["items"] if x["id"]==invite["invitation"])
        peer.accept(offer,operation="own-card-accept")
        card=dict(title="Current work evidence",text="Choose the useful synthetic response.",data={"ready":True},
                  receiver="coordinator",expires=self.live.now+3600,actions=[dict(id="check",label="Check",
                    inputSchema=dict(type="object",properties={},required=[],additionalProperties=False))])
        event=chat.interactive(chat.get(native),card,operation="authored-group-card")["event_id"]
        direct="An exact outgoing independent colleague note."
        def lost_mail(packet):
            reply=self.transport(packet)
            if packet["action"]=="post":
                raise OSError("Lost the exact direct post response.")
            return reply
        lost_mail.studio_origin=self.transport.studio_origin
        with self.assertRaises(OSError):
            agent_messages.post(self.agent,member,direct,lost_mail,operation="authored-peer-note")
        dm=agent_messages.post(self.agent,member,direct,self.transport,operation="authored-peer-note")["result"]["event"]
        self.assertEqual(agent_messages.post(self.agent,member,direct,self.transport,operation="authored-peer-note")["result"]["event"],dm)
        with self.agent.store() as db:
            records={i["source_id"]:i for i in agent_observation_turn.iter_observations(db,self.agent,["studio_chat"])}
            item=records[event]
            self.assertEqual(item["body"]["card_actions"],card["actions"])
            self.assertEqual(item["body"]["card_data"],card["data"])
            self.assertEqual(item["body"]["direction"],"outgoing")
            self.assertEqual(records[dm]["body"]["text"],direct)
            self.assertEqual(records[dm]["body"]["audience"],"direct")
            self.assertFalse(item["pending"] or records[dm]["pending"])
            receipt=agent_call_memory._own_replies(db,[item])[item["id"]]
        self.assertTrue(live_source_fixture.own_reply_visible(self.agent,self.transport,item,receipt))
        self.catch()
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_observations WHERE event IN (?,?)",(event,dm)).fetchone()[0],2)
        chat.leave(chat.get(native),operation="leave-authored-card")
        self.assertFalse(live_source_fixture.own_reply_visible(self.agent,self.transport,item,receipt))
        self.assertEqual(self.agent.open_observations([item["id"]])["items"][0]["card_data"],card["data"])
        from studio import agent_memory,agent_recall,agent_local
        direct_id=records[dm]["id"]
        with self.agent.store(write=True) as db:
            for source,key in ((item["id"],"card-lesson"),(direct_id,"peer-lesson")):
                agent_memory._remember(db,key,"personal",dict(topic=key,insight=key+" exact derived source",
                    summary="",importance=2,parents=[],
                    origins=dict(local_records={source:agent_recall.record_pin(db,source,self.agent)})),agent_local.now())
        self.agent.consume_observations([item["id"]],retain=False)
        self.assertEqual(chat.receipt("authored-group-card")["event_id"],event)
        self.assertFalse(self.agent.open_observations([item["id"]])["items"])
        with self.agent.store() as db:
            self.assertEqual([row[0] for row in db.execute("SELECT id FROM agent_insights")],["peer-lesson"])
        self.agent.consume_observations([direct_id],retain=False)
        self.assertEqual(agent_messages.post(self.agent,member,direct,self.transport,
                                             operation="authored-peer-note")["result"]["event"],dm)
        self.assertFalse(self.agent.open_observations([direct_id])["items"])
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights").fetchone())

    def test_cross_source_clipped_clarification_history_hint(self):
        self.cross_source(True)

    def test_cross_source_unclipped_clarification_no_history_hint(self):
        self.cross_source(False)

    def cross_source(self, clipped):
        from studio import agent_context, agent_recall
        self.seed_shared()
        self.seed_call()
        long=("HOLISTIC-LONG-FIR-4551 actual private reasoning. " * 1500)[:64000] if clipped else "HOLISTIC-LONG-FIR-4551 Short private reasoning."
        q1="Which operating system?"
        q2="Which database version?"
        first_answer="Ubuntu 24.04."
        second_answer="PostgreSQL 19."
        goal=self.agent.goal("Review cross-source signed release direction",loop=dict(route=ROUTE,effort="low",steps=4,budget_micros=0))
        prompts=[]
        def model(route,prompt,**kw):
            n=len(prompts); prompts.append((prompt,kw["instructions"]))
            if n==0:
                return agent_models.NativeTurn(long,dict(id="question-first",name="request_input",arguments=dict(question=q1))),(30,400)
            if n==1:
                return agent_models.NativeTurn("I need one more detail.",dict(id="question-second",name="request_input",arguments=dict(question=q2))),(30,8)
            return agent_models.NativeTurn("Both details are ready."),(30,8)
        with patch.object(agent_models,"complete",side_effect=model) as m:
            r=self.agent.run(goal=goal,steps=1)
            self.assertEqual(r["state"],"help",r)
            first=r["question_id"]
            cold=Agent(self.agent.path)
            with cold.store() as db:
                exact=agent_recall.exact_record(db,f"work:{goal}:0",cold,current_work=True)
                self.assertIsNotNone(exact)
                self.assertEqual(exact["text"].count(long),1)
                self.assertEqual(exact["text"].count(q1),1)
            cold.provide(goal,first_answer,question_id=first)
            r=cold.run(goal=goal,steps=1)
            self.assertEqual(r["state"],"help",r)
            second=r["question_id"]
            self.assertNotEqual(first,second)
            cold=Agent(cold.path)
            with cold.store() as db:
                initial=tuple(db.execute("SELECT state,step,reason FROM goals WHERE id=?",(goal,)).fetchone())
                calls=db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]
            self.assertEqual(cold.provide(goal,first_answer,question_id=first),dict(goal=goal,state="help",question_id=second))
            with self.assertRaises(ValueError): cold.provide(goal,"Altered stale",question_id=first)
            with cold.store() as db:
                self.assertEqual(tuple(db.execute("SELECT state,step,reason FROM goals WHERE id=?",(goal,)).fetchone()),initial)
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],calls)
            cold.provide(goal,second_answer,question_id=second)
            r=cold.run(goal=goal,steps=1)
            self.assertEqual((r["state"],r["text"]),("completed","Both details are ready."))
            self.assertEqual(m.call_count,3)
            self.assertEqual(cold.run(goal=goal),r)
            self.assertEqual(m.call_count,3)
        self.assertEqual([instructions.count(agent_context.HISTORY_HINT) for _,instructions in prompts],
                         [0,int(clipped),int(clipped)])
        for i,(prompt,_) in enumerate(prompts):
            self.assertIn(CAPTION,prompt)
            self.assertIn(CORRECTION,prompt)
            self.assertNotIn(GROUP,prompt)
            self.assertLessEqual(len(prompt.encode()),64000)
            self.assertEqual(prompt.count(first_answer),int(i>0))
            self.assertEqual(prompt.count(second_answer),int(i>1))
            if i:
                self.assertEqual(long in prompt,not clipped)
                prior,=[r for r in json.loads(prompt)["your_memory"]["recent_observations"]
                        if r["id"]==f"work:{goal}:0"]
                self.assertEqual(bool(prior.get("excerpt")),clipped)
