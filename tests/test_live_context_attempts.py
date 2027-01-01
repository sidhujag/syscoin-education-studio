"""Native appends may stop between a context header and its individual records."""
from contextlib import nullcontext
from types import MethodType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, agent_call_memory, agent_live, agent_live_sdk
from studio import agent_messages, agent_observation_turn as attention, client_live


class NativeAttempts(IsolatedAsyncioTestCase):
    def setUp(self):
        self.frames=[]
        self.reads=[]
        self.items=[]
        self.visible=set()
        self.obstacle=None
        self.stop_after=1
        for key,text in enumerate(("First record "+("文🙂"*130)+" end of first.", "Second record café."),1):
            original=dict(id=key,kind="message",name="Owner",sender="owner",thread="dm:member",
                          title="Delivery",text=text,at=key)
            item=attention._item("studio_chat",("work","ref","member"),key,original,key)
            self.items.append(item)
            self.visible.add(item["id"])
        self.first,self.second=self.items
        self.withdraw=self.first
        grant=SimpleNamespace(context="private",current=lambda db=None:True,observer_current=lambda:True,
            _cfg=SimpleNamespace(live_route="private",origin="fixture"),_record={},api_key="fixture-key",
            _agent=SimpleNamespace(store=lambda:nullcontext(object())))
        grant.source_snapshot=lambda pins,native:({k:v for k,v in pins.items() if k in self.visible},set())
        def read(query,seen):
            context=agent_call_memory.live_context(grant,query,seen)
            self.reads.append(context)
            return context
        grant.live_context=read
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        def proof(pins):
            if self.obstacle=="outage" and len(self.frames)==self.stop_after:
                return None
            return agent_live.Grant.context_fresh(grant,pins)
        grant.context_fresh=proof
        async def send(frame):
            self.frames.append(frame)
            if len(self.frames)==self.stop_after:
                if self.obstacle=="withdraw":
                    self.visible.remove(self.withdraw["id"])
                if self.obstacle=="lost":
                    raise OSError("Ambiguous provider send")
                if self.obstacle=="reject":
                    self.frames.pop()
                    return False
                if self.obstacle=="close":
                    self.relay.draining=True
        self.relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"session",worker=object())
        def sweep(agent,transport,caught_up=None):
            if caught_up:
                caught_up(2)
            return "caught_up"
        self.enterContext(patch.object(agent_call_memory,"natural_authority",return_value=("private",("studio_chat",))))
        self.enterContext(patch.object(attention,"observations",return_value=self.items))
        self.enterContext(patch.object(attention,"open_ids",side_effect=lambda db,agent,keys:
            [item for item in self.items if item["id"] in keys]))
        self.enterContext(patch.object(agent_messages,"catch_up",sweep))
        self.enterContext(patch.object(agent_messages,"events",return_value=dict(events=[],more=False)))
        self.enterContext(patch.object(agent_arrival,"https",return_value=object()))
        self.enterContext(patch.object(agent_live,"_private_keys",return_value=[grant.api_key]))

    async def refresh(self):
        self.obstacle=None
        for _ in range(3):
            await self.relay.refresh_context()
        self.assertTrue(all(0<len(f["content"].encode())<=client_live.HINT_BYTES for f in self.frames))
        self.assertEqual(len({f["event_id"] for f in self.frames}),len(self.frames))
        return "".join(f["content"] for f in self.frames)

    async def test_first_source_lost_after_header_leaves_the_second_eligible(self):
        self.obstacle="withdraw"
        await self.relay.refresh_context()
        first,=self.frames
        self.assertNotIn("[",first["content"])
        self.assertFalse(self.relay.context_seen)
        text=await self.refresh()
        self.assertNotIn("First record",text)
        self.assertNotIn(self.first["id"],text)
        self.assertEqual(text.count("Second record café."),1)
        self.assertEqual(self.relay.context_seen,{self.second["id"]:self.second["body_stamp"]})

    async def test_withdrawal_after_a_partial_record_keeps_the_untouched_record(self):
        self.stop_after=2
        self.obstacle="withdraw"
        await self.relay.refresh_context()
        self.assertEqual(set(self.relay.context_seen),{self.first["id"]})
        text=await self.refresh()
        self.assertNotIn("end of first.",text)
        self.assertEqual(text.count("Second record café."),1)
        self.assertEqual(self.relay.context_seen[self.first["id"]],"withdrawn")

    async def test_unrelated_withdrawal_during_metadata_keeps_the_current_text(self):
        # The first two frames contain only instructions and the start
        # of a retained record. A later record becomes unavailable.
        self.withdraw=self.second
        self.stop_after=2
        self.obstacle="withdraw"
        await self.relay.refresh_context()
        early="".join(f["content"] for f in self.frames[:2])
        self.assertEqual(len(early.encode()),2*client_live.HINT_BYTES)
        self.assertIn(self.first["id"],early)
        self.assertNotIn("First record",early)
        text=await self.refresh()
        self.assertEqual(text.count("First record"),1)
        self.assertEqual(text.count("end of first."),1)
        self.assertEqual(text.count(self.first["id"]),1)
        self.assertNotIn("Second record",text)
        self.assertNotIn(self.second["id"],text)

    async def test_ambiguous_send_never_restarts_a_partial_record(self):
        self.stop_after=3
        self.obstacle="lost"
        with self.assertRaises(OSError):
            await self.relay.refresh_context()
        self.assertEqual(set(self.relay.context_seen),{self.first["id"]})
        text=await self.refresh()
        self.assertEqual(text.count("First record"),1)
        self.assertNotIn("end of first.",text)
        self.assertEqual(text.count("Second record café."),1)

    async def test_temporary_outage_after_header_resumes_once_without_repeating_header(self):
        self.obstacle="outage"
        await self.relay.refresh_context()
        self.assertFalse(self.relay.context_seen)
        self.assertEqual(await self.refresh(),self.reads[0])
        self.assertEqual(set(self.relay.context_seen),self.visible)

    async def test_temporary_outage_inside_utf8_record_preserves_the_exact_suffix(self):
        self.stop_after=3
        self.obstacle="outage"
        await self.relay.refresh_context()
        self.assertEqual(set(self.relay.context_seen),{self.first["id"]})
        self.assertLess(len(self.frames[-1]["content"].encode()),client_live.HINT_BYTES)
        self.assertEqual(await self.refresh(),self.reads[0])
        self.assertEqual(set(self.relay.context_seen),self.visible)

    async def test_paused_header_cannot_expose_a_withdrawn_source_or_hide_its_neighbor(self):
        self.obstacle="outage"
        await self.relay.refresh_context()
        self.visible.remove(self.first["id"])
        self.obstacle=None
        await self.relay.refresh_context()
        self.assertEqual(len(self.frames),1)
        self.assertFalse(self.relay.context_seen)
        text=await self.refresh()
        self.assertNotIn(self.first["id"],text)
        self.assertEqual(text.count("Second record café."),1)

    async def test_second_proof_loss_drops_only_the_partially_attempted_record(self):
        self.stop_after=3
        self.obstacle="outage"
        await self.relay.refresh_context()
        await self.relay.refresh_context()
        self.assertIsNone(self.relay._context_tail)
        self.assertEqual(len(self.frames),3)
        text=await self.refresh()
        self.assertEqual(text.count("First record"),1)
        self.assertNotIn("end of first.",text)
        self.assertEqual(text.count("Second record café."),1)

    async def test_explicit_frame_rejection_leaves_its_entries_eligible(self):
        self.obstacle="reject"
        self.stop_after=2
        await self.relay.refresh_context()
        self.assertFalse(self.relay.context_seen)
        text=await self.refresh()
        self.assertEqual(text.count("First record"),1)
        self.assertEqual(text.count("Second record café."),1)

    async def test_close_after_header_cannot_dispatch_a_tail(self):
        self.obstacle="close"
        await self.relay.refresh_context()
        await self.refresh()
        self.assertEqual(len(self.frames),1)
        self.assertFalse(self.relay.context_seen)
        self.assertIsNone(self.relay._context_tail)

    async def test_partial_withdrawal_notice_only_retires_attempted_ids(self):
        self.relay.context_seen={i["id"]:i["body_stamp"] for i in self.items}
        self.visible.clear()
        self.obstacle="lost"
        self.stop_after=2
        with self.assertRaises(OSError):
            await self.relay.refresh_context()
        self.assertEqual(self.relay.context_seen[self.first["id"]],"withdrawn")
        self.assertEqual(self.relay.context_seen[self.second["id"]],self.second["body_stamp"])
        text=await self.refresh()
        self.assertEqual(text.count(self.second["id"]),1)
        self.assertEqual(set(self.relay.context_seen.values()),{"withdrawn"})

    async def test_unrelated_withdrawal_during_paused_suffix_keeps_current_record(self):
        for idx, words in enumerate(("A complete short.",
                "B body begins "+("文🙂"*130)+" B valid suffix."),1):
            original=dict(id=idx,kind="message",name="Owner",sender="owner",thread="dm:member",
                          title="Delivery",text=words,at=idx)
            self.items[idx-1]=attention._item("studio_chat",("work","ref","member"),idx,original,idx)
        self.first,self.second=self.items
        self.visible={item["id"] for item in self.items}
        self.obstacle="outage"
        self.stop_after=4
        await self.relay.refresh_context()
        initial="".join(frame["content"] for frame in self.frames)
        self.assertIn("A complete short.",initial)
        self.assertIn("B body begins",initial)
        self.assertNotIn("B valid suffix.",initial)
        self.assertEqual(set(self.relay.context_seen),self.visible)
        self.assertIsNotNone(self.relay._context_tail)
        self.visible.remove(self.first["id"])
        self.obstacle=None
        self.assertIs(self.relay.grant.context_fresh(
            {self.second["id"]:self.second["body_stamp"]}),True)
        final=await self.refresh()
        self.assertEqual(self.relay.context_seen[self.first["id"]],"withdrawn")
        self.assertEqual(self.relay.context_seen[self.second["id"]],self.second["body_stamp"])
        self.assertEqual(final.count(self.second["id"]),1)
        self.assertEqual(final.count("B body begins"),1)
        self.assertEqual(final.count("B valid suffix."),1)

    async def pause_against_prior(self):
        self.relay.context_seen[self.second["id"]]=self.second["body_stamp"]
        self.obstacle="outage"
        self.stop_after=3
        await self.relay.refresh_context()
        self.assertIsNotNone(self.relay._context_tail)
        self.assertIn("First record","".join(frame["content"] for frame in self.frames))
        self.visible.remove(self.second["id"])

    async def test_withdrawal_including_the_paused_record_retires_its_suffix(self):
        await self.pause_against_prior()
        self.visible.remove(self.first["id"])
        text=await self.refresh()
        self.assertNotIn("end of first.",text)
        self.assertEqual(set(self.relay.context_seen.values()),{"withdrawn"})
        self.assertIsNone(self.relay._context_tail)

    def add_observation(self):
        original=dict(id=3,kind="message",name="Owner",sender="owner",thread="dm:member",
                      title="Delivery",text="Newer observation.",at=3)
        item=attention._item("studio_chat",("work","ref","member"),3,original,3)
        self.items.append(item)
        self.visible.add(item["id"])

    async def test_new_input_alongside_withdrawal_keeps_a_current_suffix(self):
        await self.pause_against_prior()
        self.add_observation()
        self.obstacle=None
        await self.relay.refresh_context()
        text="".join(frame["content"] for frame in self.frames)
        self.assertLess(text.index("end of first."),text.index("Newer observation."))
        self.assertEqual(text,await self.refresh())
        for part in (self.first["id"],"First record","end of first.","Newer observation."):
            self.assertEqual(text.count(part),1)
        self.assertEqual(self.relay.context_seen[self.second["id"]],"withdrawn")

    async def test_new_input_and_withdrawal_of_the_paused_record(self):
        await self.pause_against_prior()
        self.visible.remove(self.first["id"])
        self.add_observation()
        text=await self.refresh()
        self.assertNotIn("end of first.",text)
        self.assertEqual(text.count("Newer observation."),1)
        self.assertEqual(self.relay.context_seen[self.first["id"]],"withdrawn")

    async def test_discard_during_suffix_proof_does_not_hide_new_input(self):
        await self.pause_against_prior()
        self.add_observation()
        proof=self.relay.grant.context_fresh
        def discard(pins):
            current=proof(pins)
            if self.first["id"] in pins:
                self.items.remove(self.first)
            return current
        self.relay.grant.context_fresh=discard
        text=await self.refresh()
        self.assertNotIn(self.first,self.items)
        self.assertNotIn("end of first.",text)
        self.assertEqual(text.count("Newer observation."),1)
        self.assertEqual(self.relay.context_seen[self.first["id"]],"withdrawn")

    async def test_close_during_the_suffix_stops_new_input(self):
        await self.pause_against_prior()
        self.add_observation()
        self.obstacle="close"
        self.stop_after=len(self.frames)+1
        await self.relay.refresh_context()
        self.assertEqual(len(self.frames),self.stop_after)
        self.assertFalse(self.relay._can_deliver())
        self.assertIsNone(self.relay._context_tail)

    async def test_close_after_last_withdrawal_frame_releases_the_paused_record(self):
        await self.pause_against_prior()
        self.obstacle=None
        sent=self.relay.live.send
        start=len(self.frames)
        async def close(frame):
            await sent(frame)
            if "".join(f["content"] for f in self.frames[start:]).endswith(self.reads[-1]):
                self.relay._lose_authority()
        self.relay.live.send=close
        await self.relay.refresh_context()
        self.assertIn("withdrawn",self.reads[-1])
        self.assertFalse(self.relay._can_deliver())
        self.assertIsNone(self.relay._context_tail)

    async def test_gap_notice_fits_first_frame_and_survives_resumption(self):
        from studio.agent_context import HISTORY_HINT
        for key in range(100,122):
            row=dict(id=key,kind="message",name="Owner",sender="owner",thread="dm:member",
                     title="Delivery",text="Earlier.",at=key,superseded_by=key+1)
            self.items.append(attention._item("studio_chat",("work","ref","member"),key,row,key))
        self.obstacle="outage"
        await self.relay.refresh_context()
        first,=self.frames
        self.assertTrue(first["content"].startswith("\n"+HISTORY_HINT))
        self.assertIn("source-labelled context",first["content"])
        self.assertFalse(self.relay.context_seen)
        self.assertEqual(await self.refresh(),self.reads[0])
        # A second arrival in the same partial window needs no second notice.
        self.add_observation()
        text=await self.refresh()
        self.assertEqual(text.count(HISTORY_HINT),1)
        self.assertEqual(text.count("Newer observation."),1)
        # A complete window ends the gap. The next empty partial page gets
        # one standalone warning even though all its sources are filtered.
        stale=self.items[2:24]
        del self.items[2:24]
        await self.relay.refresh_context()
        self.items.extend(stale)
        text=await self.refresh()
        self.assertEqual(text.count(HISTORY_HINT),2)
        self.assertEqual(self.frames[-1]["content"],"\n"+HISTORY_HINT)
