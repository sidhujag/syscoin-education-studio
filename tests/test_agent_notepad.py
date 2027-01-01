"""One optional working note in the existing local memory and exact recall."""
from tests.local_result_fixture import local_status
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_context, agent_inference as ai, agent_memory, agent_models, agent_notepad, agent_recall
from studio.agent import Agent
from studio.agent_store import digest, encode
from tests import provider_fixtures as http

ROUTE = "llama:local-native"


class Notepad(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.agent = Agent.create(self.path, "Worker")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            ai.grant(db, self.agent.actor, route=ROUTE, private=True, calls=20)

    def page(self, *, query="", opened=True, cursor=""):
        with self.agent.store() as db:
            return agent_recall.model_page(db,self.agent,
                dict(query=query,cursor=cursor,open=[agent_notepad.ID] if opened else []))

    def write(self, value, now=100):
        with self.agent.store(write=True) as db:
            return agent_notepad.write(db,self.agent.actor,dict(text=value),now=now)

    def test_portable_recall_keeps_the_last_edit_order_within_a_second(self):
        from studio import agent_local
        now=1800000000
        with patch.object(agent_local,"now",return_value=now):
            self.write("Fern draft.",now)
            other=self.agent.remember("Fern amber.")
            self.write("Fern correction.",now)
            archive=self.path.parent/"backup"
            self.agent.export(archive)
            restored=Agent.restore(self.path.parent/"restored",archive)
            before=self.agent.history("Fern",limit=1)["personal"]["cursor"]
            with self.assertRaisesRegex(ValueError,"Reopen"):
                restored.history("Fern",limit=1,cursor=before)
            expected=[agent_notepad.ID,other]
            for agent in (self.agent,restored):
                page=agent.history("Fern",limit=1)["personal"]
                next_page=agent.history("Fern",cursor=page["cursor"])["personal"]
                self.assertEqual([row["id"] for row in page["items"]+next_page["items"]],expected)
                with agent.store() as db:
                    rows=agent_recall.model_page(db,agent,dict(query="",cursor="",open=[]))["items"]
                    self.assertEqual([row["id"] for row in rows],expected)
            last=restored.remember("Fern follow-up.")
            self.assertEqual(restored.history("Fern")["personal"]["items"][0]["id"],last)

    def test_same_current_note_search_exact_open_and_clear_preserve_other_notes(self):
        self.assertEqual(self.page()["items"],[])
        other=self.agent.remember("Independent pinned identity preference.")
        self.assertTrue(self.write("Olivine preference: check the blue result.")["updated"])
        self.assertEqual(self.page()["items"][0]["source"],"note")
        self.assertEqual(self.page()["items"][0]["text"],"Olivine preference: check the blue result.")
        self.assertIn(agent_notepad.ID,{item["id"] for item in self.page(query="Olivine",opened=False)["items"]})
        self.agent.memory(core=[other,agent_notepad.ID])
        with self.agent.store() as db:
            old=agent_recall.record_pin(db,agent_notepad.ID,current_work=True)
            old_ref={"notes":{agent_notepad.ID:digest("Olivine preference: check the blue result.")}}
            unrelated={"notes":{other:digest("Independent pinned identity preference.")}}
            self.assertTrue(agent_memory._valid(db,old_ref))
            self.assertTrue(agent_memory._valid(db,unrelated))
        self.assertTrue(self.write("Olivine preference: check the green result.",200)["updated"])
        self.assertFalse(self.write("Olivine preference: check the green result.",300)["updated"])
        with self.agent.store() as db:
            self.assertNotEqual(old,agent_recall.record_pin(db,agent_notepad.ID,current_work=True))
            self.assertFalse(agent_memory._valid(db,old_ref))
            self.assertTrue(agent_memory._valid(db,unrelated))
        self.assertTrue(self.write("",400)["updated"])
        self.assertEqual(self.page()["items"],[])
        self.assertEqual(self.agent.memory()["core"],[other])
        with self.agent.store() as db:
            self.assertTrue(agent_memory._valid(db,unrelated))
            self.assertEqual(db.execute("SELECT count(*) FROM memories").fetchone()[0],1)

    def test_full_unicode_pad_reads_through_existing_exact_continuation(self):
        body="界"*4000
        self.write(body)
        first=self.page()
        self.assertTrue(first["truncated"])
        second=self.page(cursor=first["cursor"])
        self.assertFalse(second["truncated"])
        self.assertEqual("".join(item["text"] for page in (first,second) for item in page["items"]),body)
        with self.assertRaises(ValueError):
            self.write(body+"界")
        with self.assertRaises(ValueError):
            self.write("API key: a-private-value")
        goal=self.agent.goal("A bound ordinary input",memories=[agent_notepad.ID])
        with self.assertRaises(ValueError):
            self.write("Cannot silently replace an explicitly selected active input.")
        with self.agent.store(write=True) as db:
            db.execute("UPDATE goals SET state='completed' WHERE id=?",(goal,))
        self.assertTrue(self.write("Now an ordinary working note.")["updated"])
        self.agent.memory(enabled=False)
        with self.agent.store() as db:
            self.assertEqual(agent_notepad.contract(db,self.agent.actor),())
        with self.assertRaises(ValueError):
            self.write("No hidden memory write.")

    def test_text_and_iterative_native_turn_rewrite_recall_and_cold_replay(self):
        client=self.enterContext(patch.object(agent_models,"HTTPConnection")).return_value
        seen=[]
        def response():
            payload=json.loads(client.request.call_args.kwargs["body"])
            functions={t["function"]["name"]:t["function"]["parameters"] for t in payload.get("tools",[])}
            self.assertIn("write_notepad",functions)
            seen.append(payload)
            if len(seen)==1:
                words,name,args="I checked the first result.","write_notepad",dict(text="Orchard next step: blue.")
            elif len(seen)==2:
                self.assertIn("local_recall",functions)
                words,name,args="","local_recall",dict(query="",cursor="",open=[agent_notepad.ID])
            elif len(seen)==3:
                self.assertIn("Orchard next step: blue.",str(payload))
                words,name,args="I am updating my own working note.","local_recall",dict(query="",cursor="",open=[agent_notepad.ID])
            else:
                self.assertIn("Orchard next step: green.",str(payload))
                words,name,args="I checked the later result.",None,None
            calls=[dict(id="call-"+str(len(seen)),type="function",function=dict(name=name,arguments=json.dumps(args)))] if name else []
            if len(seen)==3:
                calls.append(dict(id="notepad-edit",type="function",function=dict(name="write_notepad",
                    arguments=json.dumps(dict(text="Orchard next step: green.")))))
            return http.reply(dict(model=ROUTE.partition(":")[2],choices=[dict(finish_reason="tool_calls" if calls else "stop",
                message=dict(role="assistant",content=words,tool_calls=calls))],
                usage=dict(prompt_tokens=30,completion_tokens=8)))
        client.getresponse.side_effect=response
        initial=self.agent.goal("Inspect original result",text="The first result is available.")
        first=self.agent.run(goal=initial,route=ROUTE)
        self.assertEqual((first["state"],first.get("text","")),("failed",""))
        self.assertEqual(local_status(first["local_results"]),dict(write_notepad=dict(ok=True)))
        self.assertEqual(self.page()["items"][0]["text"],"Orchard next step: blue.")
        later=self.agent.goal("Continue the previous work",loop=dict(route=ROUTE,effort="low",steps=4,budget_micros=0))
        final=self.agent.run(goal=later,steps=4)
        self.assertEqual((final["state"],final["text"]),("completed","I checked the later result."))
        self.assertEqual(self.page()["items"][0]["text"],"Orchard next step: green.")
        self.assertEqual(Agent(self.path).run(goal=initial),first)
        self.assertEqual(self.page()["items"][0]["text"],"Orchard next step: green.")
        self.assertEqual(client.request.call_count,4)
        effects=[r for r in self.agent.history("write_notepad")["personal"]["items"] if r.get("tool")==agent_notepad.NAME]
        self.assertEqual(len(effects),2)
        for r in effects:
            self.assertEqual((r["source_kind"],r["audience"]),("tool_result","agent_private"))
            self.assertIn(agent_notepad.ID,r["text"])
            self.assertIn('"updated":true',r["text"])
            self.assertNotIn("Orchard next step",r["text"])
            with self.agent.store() as db:
                row,=agent_recall.model_page(db,self.agent,dict(query="",cursor="",open=[r["id"]]))["items"]
                self.assertEqual(row,r)
                pin=agent_context.recall_pin(db,self.agent,["work"],r)
                self.assertTrue(pin)
                self.assertEqual(agent_context.families({r["id"]:pin}),{"work"})
                self.assertEqual(agent_context.open_ids(db,self.agent,["work"],[r["id"]]),
                    [dict(id=r["id"],source="work",body_stamp=pin)])
                self.assertNotIn("own_effects",json.dumps(ai.export_state(db,self.agent.actor)))

    def test_concurrent_pad_change_preserves_other_effect_and_never_overwrites_stale_selection(self):
        from studio import agent_iterative
        self.write("The original amber scratch note.")
        client=self.enterContext(patch.object(agent_models,"HTTPConnection")).return_value
        count=0
        def response():
            nonlocal count
            count+=1
            calls=[dict(id="read",type="function",function=dict(name="local_recall",
                arguments=json.dumps(dict(query="",cursor="",open=[agent_notepad.ID]))))]
            words=""
            if count==2:
                words="The original note informed this answer."
                calls=[dict(id="edit",type="function",function=dict(name="write_notepad",
                    arguments=json.dumps(dict(text="A stale replacement."))))]
            return http.reply(dict(model=ROUTE.partition(":")[2],choices=[dict(finish_reason="tool_calls",
                message=dict(role="assistant",content=words,tool_calls=calls))],
                usage=dict(prompt_tokens=30,completion_tokens=8)))
        client.getresponse.side_effect=response
        current=agent_iterative.Iterative._commit
        changed=[]
        def commit(worker,step,*args,**kwargs):
            if count==2 and not changed:
                changed.append(True)
                self.write("The newer independent scratch note.",200)
            return current(worker,step,*args,**kwargs)
        goal=self.agent.goal("Read then edit the current own note",loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
        with patch.object(agent_iterative.Iterative,"_commit",commit):
            result=self.agent.run(goal=goal,steps=3)
        self.assertEqual((result["state"],count),("held",2))
        self.assertEqual(self.page()["items"][0]["text"],"The newer independent scratch note.")
        self.assertFalse([r for r in self.agent.history("write_notepad")["personal"]["items"]
                          if r.get("tool")==agent_notepad.NAME])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM checkpoints WHERE goal=?",(goal,)).fetchone()[0],1)
            self.assertNotIn("A stale replacement",json.dumps(ai.export_state(db,self.agent.actor)))

    def test_live_edit_requires_the_last_recalled_note_then_can_replace_and_clear(self):
        from types import SimpleNamespace
        from studio import agent_live

        self.write("Original")
        with self.agent.store(write=True) as db:
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                VALUES(?,'call','live','private',100,'completed')""",(self.agent.actor,))
        grant=agent_live.Grant("","","","meet","ticket",self.agent,self.agent,SimpleNamespace(live_route=ROUTE),{})
        for method in ("current","observer_current","context_access"):
            self.enterContext(patch.object(agent_live.Grant,method,return_value=True))
        self.enterContext(patch.object(agent_live,"_row",return_value=dict(request="call",state="open",session="open")))
        self.enterContext(patch.object(agent_live,"_private_keys",return_value=()))

        def read():
            return grant.local_recall(json.dumps(dict(query="",cursor="",open=[agent_notepad.ID])))["result"]["items"]
        def edit(call,body):
            return grant.local_notepad(call,json.dumps(dict(text=body)))["result"]

        for _ in range(2):
            self.assertEqual(edit("unseen","Blind replacement"),
                             {"error":"The working note changed. Read it again before editing."})
        self.assertEqual(read()[0]["text"],"Original")
        for during in ("Temporary",""):
            with self.subTest(during=during):
                self.write(during)
                self.write("Original")  # Same text, provenance and second.
                self.assertIn("error",edit("stale-restore-"+str(bool(during)),"Stale replacement"))
                self.assertEqual(read()[0]["text"],"Original")
        self.write("Concurrent edit")
        unrelated=self.agent.remember("Keep this other memory.")
        grant.local_recall(json.dumps(dict(query="",cursor="",open=[unrelated])))
        self.assertIn("error",edit("stale","Stale replacement"))
        self.assertIn("error",edit("clear",""))
        self.assertEqual(read()[0]["text"],"Concurrent edit")
        self.assertFalse(self.write("Concurrent edit")["updated"])
        self.assertTrue(edit("replace","Deliberate replacement")["updated"])
        self.assertEqual(edit("replace","Deliberate replacement"), {"error":"This local tool call was already handled."})
        self.assertTrue(edit("delete","")["updated"])
        self.assertEqual(read(),[])
        # A callback retry after the clear cannot bring the previous note back.
        with self.agent.store() as db:
            cleared=agent_notepad.stamp(db)
        for body in ("Deliberate replacement","Another replacement"):
            self.assertIn("error",edit("replace",body))
            self.assertEqual(read(),[])
            with self.agent.store() as db:
                self.assertEqual(agent_notepad.stamp(db),cleared)
        self.write("Short lived")
        self.write("")
        self.assertIn("error",edit("stale-empty","Stale creation"))
        self.assertEqual(read(),[])
        self.write("Newly created")
        self.assertIn("error",edit("stale-create","Other creation"))
        self.assertEqual(self.page()["items"][0]["text"],"Newly created")
        with patch.object(agent_live.Grant,"observer_current",return_value=False):
            self.assertIsNone(grant.local_notepad("denied",json.dumps(dict(text="Not admitted"))))
        self.assertEqual(self.page()["items"][0]["text"],"Newly created")
        expected=[("unseen",False),("stale-restore-True",False),("stale-restore-False",False),
                  ("stale",False),("clear",False),("replace",True),("delete",True),
                  ("stale-empty",False),("stale-create",False)]
        effects=[r for r in self.agent.history("write_notepad")["personal"]["items"] if r.get("tool")==agent_notepad.NAME]
        self.assertEqual(len(effects),len(expected))
        by_id={r["id"]:r for r in effects}
        self.assertEqual(set(by_id),{f"effect:call:{i}" for i in range(len(expected))})
        for i,(_,ok) in enumerate(expected):
            row=by_id[f"effect:call:{i}"]
            self.assertEqual((row["ok"],row["source_context"],row["audience"]),(ok,"meet","agent_private"))
        with self.agent.store() as db:
            raw=json.loads(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id='call'").fetchone()[0])
            ledger=raw["own_effects"]
            self.assertEqual([(r["key"],r["source"],r["name"],r["result"]) for r in ledger],
                [(digest(call),"meet",agent_notepad.NAME,dict(id=agent_notepad.ID,updated=True) if ok else dict(ok=False))
                 for call,ok in expected])
            portable=json.dumps(ai.export_state(db,self.agent.actor))
        for body in ("Blind replacement","Stale replacement","Stale creation","Other creation",
                     "Deliberate replacement","Not admitted"):
            self.assertNotIn(body,json.dumps(effects))
            self.assertNotIn(body,json.dumps(raw))
            self.assertNotIn(body,portable)

    def test_edit_during_inference_survives_ordinary_and_staged_writes(self):
        def response(route,prompt,**kwargs):
            packet=json.loads(prompt)
            if "previous_local_results" in packet:
                self.assertEqual(local_status(packet["previous_local_results"]),dict(write_notepad=dict(ok=False)))
                return agent_models.NativeTurn("Independent answer."),(30,8)
            for body in changes:
                self.write(body)
            call=dict(id="edit",name=agent_notepad.NAME,arguments=dict(text="Stale replacement"))
            return agent_models.NativeTurn("Updating.",call),(30,8)

        with patch.object(agent_models,"complete",side_effect=response):
            for changes in (("Concurrent edit",),("Temporary","Original"),("","Original")):
                for staged in (False,True):
                    with self.subTest(staged=staged,changes=changes):
                        self.write("Original")
                        loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0)
                        goal=self.agent.goal("Do independent work",loop=loop if staged else None)
                        result=self.agent.run(goal=goal,steps=3) if staged else self.agent.run(goal=goal,route=ROUTE)
                        if staged:
                            self.assertEqual((result["state"],result["text"]),("completed","Independent answer."))
                        else:
                            self.assertEqual((result["state"],result.get("text","")),("failed",""))
                            self.assertEqual(local_status(result["local_results"]),dict(write_notepad=dict(ok=False)))
                        self.assertEqual(self.page()["items"][0]["text"],changes[-1])
        effects=[r for r in self.agent.history("write_notepad")["personal"]["items"] if r.get("tool")==agent_notepad.NAME]
        self.assertEqual([r["ok"] for r in effects],[False]*6)
        self.assertNotIn("Stale replacement",json.dumps(effects))

    def test_note_with_or_without_prose_needs_a_final_answer(self):
        client=self.enterContext(patch.object(agent_models,"HTTPConnection")).return_value
        cases=[("",{"text":"Private next step."}),("The second result is valid.",{"text":"界"*4001})]
        def response():
            words,args=cases.pop(0)
            return http.reply(dict(model=ROUTE.partition(":")[2],choices=[dict(finish_reason="tool_calls",
                message=dict(role="assistant",content=words,tool_calls=[dict(id="note-effect",type="function",
                    function=dict(name="write_notepad",arguments=json.dumps(args))) ]))],
                usage=dict(prompt_tokens=30,completion_tokens=8)))
        client.getresponse.side_effect=response
        goal=self.agent.goal("Actual work remains unfinished")
        first=self.agent.run(goal=goal,route=ROUTE)
        self.assertEqual(first["state"],"failed")
        self.assertEqual(first.get("text",""),"")
        self.assertEqual(first["reason"],"No final answer.")
        self.assertEqual(self.page()["items"][0]["text"],"Private next step.")
        goal=self.agent.goal("A separate useful result")
        second=self.agent.run(goal=goal,route=ROUTE)
        self.assertEqual((second["state"],second.get("text","")),("failed",""))
        self.assertEqual(local_status(second["local_results"]),dict(write_notepad=dict(ok=False)))
        self.assertEqual(self.page()["items"][0]["text"],"Private next step.")
        self.assertEqual(client.request.call_count,2)
        effects=[r for r in self.agent.history("write_notepad")["personal"]["items"] if r.get("tool")==agent_notepad.NAME]
        self.assertCountEqual([r["ok"] for r in effects],[True,False])
        self.assertNotIn("界",str(effects))
        effect,=[r for r in effects if r["ok"]]
        self.assertIn('"updated":true',effect["text"])
        self.assertNotIn("Private next step",effect["text"])
