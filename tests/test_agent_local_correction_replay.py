"""Signed correction replay preserves archival text and invalidates old local pins."""
from unittest import TestCase
from studio import agent_messages,agent_observation_turn as attention,agent_recall,agent_store
from tests.borrowed_fixture import setup_fixture
from tests import test_reference_events as fixture


class LocalCorrection(TestCase):
    def setUp(self):
        self.f=fixture.LocalObservations()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.scope=None

    def correction(self,original):
        return self.f.act("message",member_id=self.f.actor,body="Use Cherry instead.",supersedes=original)["event_id"]

    def row(self,key):
        return next(i for i in agent_messages.observations(self.agent,pending=False)["items"] if i["id"]==key)

    def answer(self):
        original=self.f.dm("Use Magnolia.")
        transport=self.f.team.exchange
        message,=agent_messages.poll(self.agent,transport,observe=True)["result"]["messages"]
        reply=agent_messages.deliver(self.agent,original,"Magnolia selected.",transport,source=message["source"])
        return original,reply["result"]["event"]

    def test_cold_correction_changes_answer_evidence_before_and_after_signed_replay(self):
        original,answer=self.answer()
        transport=self.f.team.exchange
        self.assertEqual(agent_messages.catch_up(self.agent,transport),"caught_up")
        old=agent_messages.events(self.agent,transport,after=0)["events"]
        with self.agent.store() as db:
            item=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==answer)
            self.assertFalse(item["pending"])
            exact=dict(query="",cursor="",open=[item["id"]])
            ranked=dict(query="selected",cursor="",open=[])
            pins=[agent_recall.capture_page(db,self.agent,selector)[1] for selector in (exact,ranked)]
            self.assertTrue(all([row[0] for row in p["rows"]]==exact["open"] for p in pins))
        changed=self.f.act("message",member_id=self.f.actor,body="Use Cherry instead.",
                           reply_to=original,supersedes=original)["event_id"]
        self.agent=type(self.agent)(self.agent.path)
        self.assertEqual(agent_messages.catch_up(self.agent,transport),"caught_up")
        with self.agent.store() as db:
            self.assertIsNone(attention.open_observation(db,self.agent,attention.pin_item(item)))
            for selector,pin in zip((exact,ranked),pins):
                with self.assertRaises(ValueError):
                    agent_recall.restore_page(db,self.agent,selector,pin)
            fresh,=attention.open_ids(db,self.agent,exact["open"])
            self.assertNotEqual(item["body_stamp"],fresh["body_stamp"])
            self.assertEqual(fresh["body"]["superseded_sources"],[original])
            self.assertEqual(fresh["body"]["text"],"Magnolia selected.")
            self.assertNotIn("superseded",fresh["body"])
            current=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==changed)
            self.assertNotIn("superseded_sources",current["body"])
            pages=[agent_recall.capture_page(db,self.agent,selector) for selector in (exact,ranked)]
            for page,_ in pages:
                self.assertEqual(page["items"][0]["superseded_sources"],[original])
        replay=agent_messages.events(self.agent,transport,after=0)["events"]
        self.assertEqual(next(r for r in replay if r["id"]==answer)["superseded_sources"],[original])
        with self.agent.store(write=True) as db:
            for rows in (replay,old):
                agent_messages._store_observations(db,agent_messages._scope(db),rows,replay=True)
        self.agent=type(self.agent)(self.agent.path)
        with self.agent.store() as db:
            for selector,(page,pin) in zip((exact,ranked),pages):
                self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),page)

    def test_signed_answer_alone_invalidates_old_stamp_without_replacement(self):
        original,answer=self.answer()
        transport=self.f.team.exchange
        old=agent_messages.events(self.agent,transport,after=answer-1,limit=1)["events"]
        before=agent_messages.event_stamps(self.agent,transport,[answer])
        with self.agent.store() as db:
            row=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==answer)
            pin=agent_recall.record_pin(db,row["id"],self.agent)
        self.correction(original)
        current=agent_messages.events(self.agent,transport,after=answer-1,limit=1)["events"]
        self.assertEqual(current,[dict(old[0],superseded_sources=[original])])
        after=agent_messages.event_stamps(self.agent,transport,[answer])
        self.assertNotEqual(before,after)
        with self.agent.store(write=True) as db:
            for rows in (current,old):
                agent_messages._store_observations(db,agent_messages._scope(db),rows,replay=True)
        self.agent=type(self.agent)(self.agent.path)
        self.assertNotIn("superseded_by",self.row(original))
        with self.agent.store() as db:
            record=agent_recall.exact_record(db,row["id"],self.agent)
            self.assertEqual(record["superseded_sources"],[original])
            self.assertNotEqual(agent_recall.record_pin(db,row["id"],self.agent),pin)

    def test_delayed_answer_after_discarded_correction_keeps_exact_parent(self):
        transport=self.f.team.exchange
        original=self.f.dm("Use Magnolia.")
        message,=agent_messages.poll(self.agent,transport,observe=True)["result"]["messages"]
        def lost(packet):
            transport(packet)
            raise TimeoutError("Lost reply receipt")
        with self.assertRaises(TimeoutError):
            agent_messages.deliver(self.agent,original,"Magnolia selected.",lost,source=message["source"])
        old=agent_messages.events(self.agent,transport,after=0)["events"]
        answer=next(r["id"] for r in old if r.get("reply_to")==original)
        changed=self.correction(original)
        agent_messages.poll(self.agent,transport,observe=True)
        agent_messages.consume_observations(self.agent,[original,changed],retain=False)
        self.agent=type(self.agent)(self.agent.path)
        with self.agent.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),old,replay=True)
        item,=agent_messages.observations(self.agent,pending=False)["items"]
        self.assertEqual((item["id"],item["superseded_sources"],item["pending"]),(answer,[original],False))
        self.assertNotIn("superseded_by",item)

    def test_discarding_opaque_parent_cannot_make_an_old_answer_current(self):
        from studio import org_personal
        original,answer=self.answer()
        changed=self.correction(original)
        with self.f.team.db() as db:
            org_personal.isolate(db,changed,{})
        parent,=agent_messages.events(self.agent,self.f.team.exchange,after=original-1,limit=1)["events"]
        self.assertTrue(parent["superseded"])
        self.assertNotIn("superseded_by",parent)
        with self.agent.store(write=True) as db:
            agent_messages._store_observations(db,agent_messages._scope(db),[parent],replay=True)
        self.assertEqual(self.row(answer)["superseded_sources"],[original])
        agent_messages.consume_observations(self.agent,[original],retain=False)
        self.agent=type(self.agent)(self.agent.path)
        self.assertEqual(self.row(answer)["superseded_sources"],[original])
        self.assertNotIn("superseded_by",self.row(answer))

    def test_room_answer_and_plain_quote_keep_distinct_provenance(self):
        room=self.f.room()
        original=self.f.post(room,"@Ria Check Magnolia?")
        transport=self.f.team.exchange
        message,=agent_messages.poll(self.agent,transport,observe=True)["result"]["messages"]
        receipt=agent_messages.deliver(self.agent,original,"Magnolia selected.",transport,source=message["source"])
        answer=receipt["result"]["event"]
        link=dict(group_id=room,revision=1,reply_to=original)
        quote=self.f.act("group_message",body="One more detail.",**link)["event_id"]
        self.assertEqual(agent_messages.catch_up(self.agent,transport),"caught_up")
        self.f.act("group_message",body="Check Cherry instead.",supersedes=original,**link)
        self.agent=type(self.agent)(self.agent.path)
        self.assertEqual(agent_messages.catch_up(self.agent,transport),"caught_up")
        self.assertEqual(self.row(answer)["superseded_sources"],[original])
        self.assertNotIn("superseded_sources",self.row(quote))
        signed={i["id"]:i for i in agent_messages.events(self.agent,transport,after=0)["events"]}
        self.assertEqual(signed[answer]["superseded_sources"],[original])
        self.assertNotIn("superseded_sources",signed[quote])

    def test_signed_later_amendment_invalidates_retained_original_pin(self):
        original=self.f.dm("Use Magnolia.")
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        with self.agent.store() as db:
            page,=attention._pages(db,self.agent,{"observation_sources":["studio_chat"]})
            pin=attention.pin(page)
            origins={agent_store.digest(pin):pin}
        self.agent.consume_observations([pin["items"][0]["id"]],retain=True)
        with self.agent.store() as db:
            self.assertTrue(attention.origins_current(db,origins,retained=True))
        changed=self.correction(original)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(changed)["supersedes"],original)
        self.assertEqual(self.row(original)["text"],"Use Magnolia.")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        with self.agent.store() as db:
            self.assertFalse(attention.origins_current(db,origins,retained=True))

    def test_out_of_order_inbox_amendment_before_original_then_discard(self):
        original=self.f.dm("Use Magnolia.")
        stale=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertNotIn("superseded_by",stale["events"][0])
        changed=self.correction(original)
        # Current actionable inbox contains only the amendment. Its explicit
        # discard must not erase the receipt that marks the older raw copy.
        inbox=agent_messages.poll(self.agent,self.f.team.exchange,observe=True)
        self.assertEqual([m["id"] for m in inbox["result"]["messages"]],[changed])
        with self.agent.store() as db:
            page,=attention._pages(db,self.agent,{"observation_sources":["studio_chat"]})
            qualified=page["items"][0]["id"]
            self.assertEqual(page["items"][0]["source_id"],changed)
        self.agent.consume_observations([qualified],retain=False)
        with self.agent.store(write=True) as db:
            # Verified earlier response can arrive after the newer inbox.
            agent_messages._store_observations(db,agent_messages._scope(db),stale["events"],replay=True)
            agent_messages._acknowledge_events(db,stale["cursor"])
        self.assertEqual(self.row(original)["superseded_by"],changed)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(original)["text"],"Use Magnolia.")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        self.assertFalse(any(r["id"]==changed for r in agent_messages.observations(self.agent,pending=False)["items"]))

    def test_signed_opaque_marker_never_resurrects_known_replacement_id(self):
        from studio import org_personal
        original=self.f.dm("Use Magnolia.")
        changed=self.correction(original)
        stale=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")
        self.assertEqual(self.row(original)["superseded_by"],changed)
        with self.f.team.db() as db:
            org_personal.isolate(db,changed,{})
        current=agent_messages.events(self.agent,self.f.team.exchange,after=0)
        self.assertTrue(current["events"][0]["superseded"])
        self.assertNotIn("superseded_by",current["events"][0])
        with self.agent.store(write=True) as db:
            scope=agent_messages._scope(db)
            agent_messages._store_observations(db,scope,current["events"],replay=True)
            agent_messages._store_observations(db,scope,stale["events"],replay=True)
        item=self.row(original)
        self.assertTrue(item["superseded"])
        self.assertNotIn("superseded_by",item)
        self.assertEqual(item["text"],"Use Magnolia.")
