"""Exact offline Live argument/worker boundary; no provider, network, or media."""
import json
import sqlite3
import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_live, agent_live_sdk, agent_memory, agent_notepad, agent_store, client_live, agent_inference, agent_iterative, agent_reminders

class _Actor:
    actor="worker"
    def __init__(self):
        self.db=sqlite3.connect(":memory:",check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        for sql in agent_store._SCHEMA:
            self.db.execute(sql)
        self.db.execute("INSERT INTO person VALUES(1,'fixture','worker','Worker','{}',0,0)")
        agent_memory.configure(self.db,enabled=True)
        self.db.execute("CREATE TABLE agent_live_calls(ticket TEXT,state TEXT,session TEXT,request TEXT)")
        self.db.execute("INSERT INTO agent_live_calls VALUES('ticket','open','session','call')")
        route="llama:fixture-local-reminder"
        agent_inference.install(self.db)
        agent_inference.grant(self.db,self.actor,route=route,private=True,calls=12,payer="own")
        agent_iterative.standing_settings(self.db,self.actor,dict(route=route,effort="low",steps=3,budget_micros=0))
        self.db.execute("INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state) VALUES('worker','call','live','private',0,'completed')")
        self.db.commit()
    @contextmanager
    def store(self,*,write=False):
        with self.db:
            yield self.db

class _Grant:
    api_key="synthetic-fixture-route-credential"
    context="meet"
    ticket="ticket"
    _anam=None
    _cfg=None
    active=True
    local_notepad=agent_live.Grant.local_notepad
    local_reminder=agent_live.Grant.local_reminder
    live_tool=agent_live.Grant.live_tool
    def __init__(self):
        self._agent=_Actor()
        with self._agent.store() as db:
            self._reminder_generation=agent_reminders.approval(db,self._agent.actor)[0]
            self._reminder_tools=agent_reminders.contract(db,self._agent.actor,int(time.time()),include_cancel=True)
    def current(self,db=None):
        return self.active
    def observer_current(self):
        return self.active
    def context_access(self,db=None):
        return self.active

class LiveNotepadBoundary(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for name in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(name,side_effect=AssertionError("Offline only.")))
        self.grant=_Grant()
        self.addCleanup(self.grant._agent.db.close)
        self.relay=agent_live_sdk._Relay(self.grant,SimpleNamespace(),None,{agent_notepad.NAME,*agent_reminders.FUNCTIONS},"session")
        async def permission():
            return self.grant.current()
        self.relay._permission=permission
        self.enterContext(patch.object(agent_live,"_private_keys",return_value=(self.grant.api_key,)))
    async def invoke(self,ident,raw,name=agent_notepad.NAME):
        event=dict(type="response.output_item.done",item=dict(type="function_call",name=name,call_id=ident,arguments=raw))
        admitted=await self.relay.delegation(event)
        item=admitted["item"]
        result=await self.relay._signed(self.grant.live_tool,item["name"],item["call_id"],item["arguments"],tool=True,call=ident)
        self.relay.pending.pop(ident,None)
        return result["result"]
    def note(self):
        row=self.grant._agent.db.execute("SELECT text FROM memories WHERE id=?",(agent_notepad.ID,)).fetchone()
        return row[0] if row else None
    def effect_count(self):
        raw=self.grant._agent.db.execute("SELECT proposed FROM agent_model_runs WHERE request_id='call'").fetchone()[0]
        return len(json.loads(raw or "{}").get("own_effects",[]))
    async def test_short(self):
        note="Private working note"
        self.assertEqual(await self.invoke("short",json.dumps(dict(text=note))),dict(id=agent_notepad.ID,updated=True))
        self.assertEqual(self.note(),note)
        self.assertEqual(self.effect_count(),1)
    async def test_adapter_keeps_its_last_notepad_version(self):
        self.assertTrue((await self.invoke("first",'{"text":"First edit"}'))["updated"])
        actor=self.grant._agent
        with actor.store(write=True) as db:
            agent_notepad.write(db,actor.actor,dict(text="Independent work"),now=100)
        self.assertIn("error",await self.invoke("stale",'{"text":""}'))
        self.assertEqual(self.note(),"Independent work")
        self.assertEqual(self.effect_count(),2)
        raw=actor.db.execute("SELECT proposed FROM agent_model_runs WHERE request_id='call'").fetchone()[0]
        failure=json.loads(raw)["own_effects"][-1]
        self.assertEqual((failure["name"],failure["source"],failure["result"]),
                         (agent_notepad.NAME,"meet",dict(ok=False)))

    async def test_exact_body_limits_and_encoding(self):
        notes=[("nine", "a"*9000, False),("max", "b"*12000, False),("unicode","界"*4000,True),("escaped","c"*12000,True)]
        for ident,note,escape in notes:
            with self.subTest(ident=ident):
                raw=("{\"text\":\""+r"\u0063"*12000+"\"}") if ident=="escaped" else json.dumps(dict(text=note),ensure_ascii=escape)
                self.assertEqual(await self.invoke(ident,raw),dict(id=agent_notepad.ID,updated=True))
                self.assertEqual(self.note(),note)
        self.assertEqual(self.effect_count(),4)
    async def test_invalid_or_denied_leaves_exact_prior_note(self):
        self.assertEqual(await self.invoke("initial",'{"text":"Keep the original note"}'),dict(id=agent_notepad.ID,updated=True))
        prior=self.note()
        for ident,raw in [("overbody",json.dumps(dict(text="q"*12001))),("overwire",json.dumps(dict(text="q"*73000))),("malformed","not JSON"),("credential",json.dumps(dict(text=self.grant.api_key))),("escaped-credential",'{"text":"'+ "".join("\\u%04x"%ord(c) for c in self.grant.api_key)+'"}')]:
            with self.subTest(ident=ident):
                result=await self.invoke(ident,raw)
                self.assertIn("error",result)
                self.assertEqual(self.note(),prior)
                self.assertEqual(self.effect_count(),1)
        self.assertEqual(await self.invoke("next_valid",'{"text":"Continue the same call"}'),
                         dict(id=agent_notepad.ID,updated=True))
        self.grant.active=False
        with self.assertRaises(ValueError):
            await self.invoke("denied",'{"text":"Do not write"}')
        self.assertEqual(self.note(),"Continue the same call")
        self.assertEqual(self.effect_count(),2)

    async def test_existing_nonoptional_wire_bound_and_maximum_frame(self):
        escaped='{"text":"'+r"\u0063"*12000+'"}'
        envelope=dict(type="response.event",event=dict(type="response.output_item.done",
            item=dict(type="function_call",name=agent_notepad.NAME,call_id="escaped",arguments=escaped)))
        self.assertLess(len(agent_store.encode(envelope).encode()),client_live.MAX_FRAME)
        agent_live_sdk._bounded(envelope,self.grant.api_key)
        self.relay.names.add("search_studio")
        event=dict(type="response.output_item.done",item=dict(type="function_call",name="search_studio",
            call_id="unrelated",arguments=json.dumps(dict(query="q"*9000))))
        with self.assertRaises(ValueError):
            await self.relay.delegation(event)
        self.assertNotIn("unrelated",self.relay.seen)
        self.assertIsNone(self.note())

    async def test_other_optional_reminder_validation_and_lifecycle(self):
        at=int(time.time())+600
        reason="Review the pending synthetic question."
        timer=await self.invoke("timer",json.dumps(dict(at=at,reason=reason)),"schedule_reminder")
        self.assertEqual(timer["at"],at)
        self.assertEqual(await self.invoke("cancel",json.dumps(dict(id=timer["id"])),"cancel_reminder"),dict(canceled=timer["id"]))
        # The existing actual 4,000-byte reason may also have a larger JSON
        # encoding. Its own validator, not the transport framing, sets the limit.
        raw='{"at":'+str(at)+',"reason":"'+r"\u0072"*4000+'"}'
        timer=await self.invoke("exact_reason",raw,"schedule_reminder")
        self.assertEqual(timer["at"],at)
        invalid=await self.invoke("invalid_reason",json.dumps(dict(at=at,reason="r"*4001)),"schedule_reminder")
        self.assertIn("error",invalid)
        self.assertEqual(agent_reminders.pending(self.grant._agent.db),[dict(id=timer["id"],reason="r"*4000,at=at)])
        self.assertEqual(await self.invoke("cancel_exact",json.dumps(dict(id=timer["id"])),"cancel_reminder"),dict(canceled=timer["id"]))
        self.assertEqual(agent_reminders.pending(self.grant._agent.db),[])
        self.assertEqual(self.effect_count(),4)
