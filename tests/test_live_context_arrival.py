"""A late observation need not invalidate the exact older source proof."""
from contextlib import nullcontext
from types import MethodType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_call_memory as memory, agent_live
from studio import agent_live_sdk, agent_messages, agent_observation_turn as attention, client_live


class ContextArrival(IsolatedAsyncioTestCase):
    async def check(self, arrival):
        phase="start"
        frames=[]
        reads=[]
        scope=("workspace","reference","member")
        def message(key,text):
            return dict(id=key,kind="message",sender="owner",name="Owner",thread="dm:member",
                        title="Member",at=100+key,text=text)
        prior=message(1,"A"*client_live.HINT_BYTES+"Use the west entrance.")
        replacement=message(3,"Use the east entrance instead.")
        local={1:prior}
        remote=local.copy()
        def items(*args,**kwargs):
            return [attention._item("studio_chat",scope,row["id"],row,row["at"]) for row in local.values()]
        def retained(db,agent,keys):
            return [item for item in items() if item["id"] in keys]
        def sweep(agent,transport,caught_up=None):
            if phase=="resume" and arrival=="discarded":
                remote[2]=message(2,"Previously discarded by this actor.")
            if phase=="next":
                remote[3]=local[3]=replacement
            if caught_up:
                caught_up(max(remote))
            return "caught_up"
        def page(*args,**kwargs):
            reads.append(phase)
            if phase=="resume" and arrival in ("page","stored"):
                remote[3]=replacement
                if arrival=="stored":
                    local[3]=replacement
            events=list(remote.values())
            if phase=="resume" and arrival=="after":
                remote[3]=replacement
            return dict(events=events,more=phase=="resume" and arrival=="more")
        def fresh(pins):
            if phase=="start" and len(frames)>=2:
                return None
            if phase=="resume" and arrival=="proof":
                remote[3]=local[3]=replacement
            return True
        async def send(frame):
            frames.append(frame["content"])
            if phase=="resume" and arrival=="between":
                remote[3]=local[3]=replacement

        grant=SimpleNamespace(context="private",worker_media=True,current=lambda db=None:True,observer_current=lambda:True,
            _cfg=SimpleNamespace(live_route="private",origin="fixture"),_record={},api_key="fixture-key",
            _agent=SimpleNamespace(store=lambda:nullcontext(object())),context_fresh=fresh)
        grant.source_snapshot=lambda pins,native:(dict(pins),set())
        grant.live_context=MethodType(agent_live.Grant.live_context,grant)
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"session",worker=object())
        with (patch.object(memory,"natural_authority",return_value=("private",("studio_chat",))),
              patch.object(memory,"_own_replies",return_value={}),
              patch.object(attention,"observations",items),patch.object(attention,"open_ids",retained),
              patch.object(agent_messages,"catch_up",sweep),patch.object(agent_messages,"events",page),
              patch.object(wire,"https",return_value=object()),
              patch.object(agent_live,"_source",return_value=(None,[grant.api_key]))):
            await relay.refresh_context()
            # The header alone cannot establish a partially delivered record.
            self.assertEqual(len(frames),2)
            self.assertIn(items()[0]["id"],"".join(frames))
            phase="resume"
            await relay.refresh_context()
            self.assertEqual(reads,["resume"])  # Only the interrupted tail needs lookahead.
            if arrival=="more":
                self.assertEqual(len(frames),2)
            else:
                self.assertIn("Use the west entrance.","".join(frames))
            phase="next"
            await relay.refresh_context()
            await relay.refresh_context()
        text="".join(frames)
        self.assertEqual(text.count("Use the west entrance."),int(arrival!="more"))
        if arrival!="more":
            self.assertLess(text.index("Use the west entrance."),text.index(replacement["text"]))
        self.assertEqual(text.count(replacement["text"]),1)
        self.assertNotIn("Previously discarded",text)

    async def test_arrival_preserves_current_fragments_but_an_incomplete_read_stops_them(self):
        for arrival in ("page","stored","proof","more","between"):
            with self.subTest(arrival=arrival):
                await self.check(arrival)

    async def test_quiet_recovery_uses_the_latest_observable_read(self):
        for arrival in ("quiet","after","discarded"):
            with self.subTest(arrival=arrival):
                await self.check(arrival)
