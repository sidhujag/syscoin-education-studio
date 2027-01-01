"""Current actor-owned source paging and model-chosen backlinks, no new access."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference, agent_iterative, agent_memory, agent_local, agent_models, agent_recall
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture,actual_functions
from tests import test_agent_personal_reflections as reflections
from tests.test_agent_personal_reflections import lesson


class Paging(TestCase):
    def test_unified_history_pages_restart_exact_sources_and_current_withdrawal(self):
        from tests.test_agent_unified_experience import UnifiedExperience
        fixture=UnifiedExperience()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.seed_shared()
        fixture.seed_callback()
        fixture.seed_mail(second_message=False)
        call,sid=fixture.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        # A source-linked reflection in the sole existing insight cache.
        with fixture.agent.store(write=True) as db:
            note=db.execute("SELECT id,text FROM memories").fetchone()
            key=agent_memory.digest("local-reflection")
            agent_memory._remember(db,key,"personal",dict(topic="Provisional review",insight="Check the dated note.",
                summary="",importance=1,parents=[],origins={"notes":{note[0]:agent_memory.digest(note[1])}}),agent_local.now())
        records=[]
        cursor=""
        while True:
            agent=Agent(fixture.slot)
            page=agent.history("",limit=2,cursor=cursor)["personal"]
            records+=page["items"]
            cursor=page.get("cursor")
            if not cursor:
                break
        self.assertEqual(len({r["id"] for r in records}),len(records))
        self.assertTrue({"studio_chat","studio_callbacks","studio_calls","personal_mail","note","reflection"}<={r["source"] for r in records})
        reflection=next(r for r in records if r["source"]=="reflection")
        opened,=agent.open_observations([reflection["id"]])["items"]
        links=opened["links"]
        self.assertEqual(links,[dict(id=note[0],relation="source")])
        self.assertEqual(agent.open_observations([note[0]])["items"][0]["source"],"note")
        source=next(r for r in records if r["source"]=="studio_chat" and not r.get("superseded"))
        agent.consume_observations([source["id"]],retain=False)
        self.assertEqual(agent.open_observations([source["id"]])["items"],[])
        self.assertNotIn(source["id"],[r["id"] for r in agent.history("",limit=20)["personal"]["items"]])
        first=agent.history("",limit=1)["personal"]
        with self.assertRaises(ValueError):
            agent.history("different topic",limit=1,cursor=first["cursor"])

    def test_model_page_whitespace_uses_one_canonical_cursor_binding(self):
        from tests.test_agent_unified_experience import UnifiedExperience
        fixture=UnifiedExperience()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for i in range(10):
            fixture.agent.remember(f"Pine local record {i}.")
        selector=dict(query="  Pine  ",cursor="",open=[])
        with fixture.agent.store() as db:
            first,pin=agent_recall.capture_page(db,fixture.agent,selector)
            self.assertEqual(len(first["items"]),6)
            self.assertTrue(first["cursor"])
            self.assertEqual(agent_recall.restore_page(db,fixture.agent,selector,pin),first)
            selector["cursor"]=first["cursor"]
            second,pin=agent_recall.capture_page(db,fixture.agent,selector)
            self.assertEqual(len(second["items"]),4)
            self.assertTrue(set(r["id"] for r in first["items"]).isdisjoint(r["id"] for r in second["items"]))
            selector["query"]="Pine"
            self.assertEqual(agent_recall.restore_page(db,fixture.agent,selector,pin),second)
            selector["query"]="different topic"
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,fixture.agent,selector,pin)

    def test_exact_selected_page_reopens_only_sources_across_history_growth(self):
        from studio import agent_observation_turn as attention
        from tests.test_agent_unified_experience import UnifiedExperience
        fixture=UnifiedExperience()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        call,sid=fixture.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        # Synthetic long-running local history using the exact fixture's
        # already admitted call, no external data or provider usage.
        with fixture.agent.store(write=True) as db:
            scope,=db.execute("SELECT scope FROM agent_private_captions WHERE ticket=?",(call.ticket,)).fetchone()
            db.executemany("INSERT INTO agent_private_captions(ticket,event,scope,role,start,end,observed,body) VALUES(?,?,?,?,?,?,?,?)",(
                (call.ticket,f"benchmark-{i}",scope,"user",i,i+1,1800000100+i,
                 f"Benchmark local report {i}.") for i in range(10000)))
        selector=dict(query="Benchmark",cursor="",open=[])
        with fixture.agent.store() as db:
            page,pin=agent_recall.capture_page(db,fixture.agent,selector)
        self.assertEqual(len(page["items"]),6)
        # The new matching record must never replace a selected older page.
        fixture.agent.remember("Benchmark newer observation.")
        agent=Agent(fixture.slot)
        with agent.store() as db, patch.object(attention,"iter_observations",side_effect=AssertionError("Do not rescan history")):
            self.assertEqual(agent_recall.restore_page(db,agent,selector,pin),page)
        source=page["items"][-1]["id"]
        agent.consume_observations([source],retain=True)
        with agent.store() as db:
            retained=agent_recall.restore_page(db,agent,selector,pin)
            self.assertEqual([r["id"] for r in retained["items"]],[r["id"] for r in page["items"]])
            self.assertFalse(retained["items"][-1]["pending"])
        agent.consume_observations([source],retain=False)
        with agent.store() as db, self.assertRaises(ValueError):
            agent_recall.restore_page(db,agent,selector,pin)

    def test_private_reflection_backlinks_after_restart(self):
        f=reflections.Reflections()
        self.addCleanup(f.doCleanups)
        f.setUp()
        first=f.turn("Atlas compiler",lesson("Atlas", "Check the manifest.",importance="high"))
        f.turn("Atlas compiler",lesson("Atlas","Compare the two reports.",importance="high",used=[1]))
        agent=Agent(f.worker.path)
        cursor=""
        seen=set()
        while True:
            page=agent.history("Atlas",limit=1,cursor=cursor)["personal"]
            self.assertTrue(all(item["id"] not in seen for item in page["items"]))
            seen.update(item["id"] for item in page["items"])
            cursor=page.get("cursor")
            if not cursor:
                break
        self.assertIn(first,seen)
        self.assertTrue(any(x.startswith("reflection:") for x in seen))


class ConversationPaging(TestCase):
    def test_model_opens_long_source_through_the_same_group_history_cursor(self):
        from tests.test_agent_mail_context import Context, decision
        c=setup_fixture(self,Context())
        c.actor.memory(enabled=True)
        body="Private beginning. "+"Neutral background sentence. "*330+"Private conclusion."
        note=c.actor.remember(body)
        short=c.actor.remember("Private sibling source.")
        ids=[note,short]
        thread,event=c.f.group_question()
        pages=[]
        def model(route,prompt,**kw):
            data=json.loads(prompt)
            if not pages and "local_history" not in data:
                return decision("history",dict(query="",cursor="",open=ids))
            page=data["local_history"]
            pages.append(page)
            if page.get("cursor"):
                return decision("history",dict(query="",cursor=page["cursor"],open=ids))
            self.assertEqual("".join(row["text"] for p in pages for row in p["items"] if row["id"]==note),body)
            self.assertEqual([row["text"] for p in pages for row in p["items"] if row["id"]==short],
                             ["Private sibling source."])
            return decision("answer","I have checked the two sources.")
        c.model.side_effect=model
        self.assertEqual(c.f.wake(decide=True),"ready")
        self.assertEqual(c.f.wake(decide=True),"ready")
        self.assertEqual(c.f.wake(decide=True),"completed")
        self.assertEqual(len(pages),2)
        sent=[m for m in c.p.sent if m["action"]=="deliver"]
        self.assertEqual(len(sent),1)
        self.assertNotIn("Private beginning",str(sent))
        self.assertEqual(c.f.history(thread)[-1]["body"],"I have checked the two sources.")

    def test_model_can_recurse_pages_and_exact_open_in_a_group(self):
        from tests.test_agent_mail_context import Context, decision
        c=setup_fixture(self,Context())
        c.actor.memory(enabled=True)
        for i in range(15):
            c.actor.remember(f"Cypress private record {i}.")
        thread,event=c.f.group_question()
        calls=[]
        opened=[]
        def model(route,prompt,**kw):
            data=json.loads(prompt)
            calls.append(data)
            if len(calls)==1:
                return decision("history",dict(query="Cypress",cursor="",open=[]))
            page=data["local_history"]
            if len(calls)==2:
                self.assertEqual(len(page["items"]),6)
                return decision("history",dict(query="Cypress",cursor=page["cursor"],open=[]))
            if len(calls)==3:
                self.assertEqual(len(page["items"]),6)
                self.assertTrue(set(r["id"] for r in calls[-2]["local_history"]["items"]).isdisjoint(r["id"] for r in page["items"]))
                opened.append(page["items"][-1]["id"])
                return decision("history",dict(query="",cursor="",open=opened))
            self.assertEqual([item["id"] for item in page["items"]],opened)
            return decision("answer","I have considered that.")
        c.model.side_effect=model
        for _ in range(3):
            self.assertEqual(c.f.wake(decide=True),"ready")
        self.assertEqual(c.f.wake(decide=True),"completed")
        self.assertEqual(len(calls),4)
        sent=[m for m in c.p.sent if m["action"]=="deliver"]
        self.assertEqual(len(sent),1)
        self.assertNotIn("Cypress",str(sent))
        self.assertEqual(c.f.history(thread)[-1]["body"],"I have considered that.")

    def test_owner_lookup_uses_same_pages_and_no_shared_search(self):
        from tests.test_agent_mail_context import Context, decision
        c=setup_fixture(self,Context())
        c.actor.memory(enabled=True)
        note=c.actor.remember("Mint private record.")
        event=c.f.owner(body="What did I mean by the earlier note?")["event_id"]
        calls=[]
        def model(route,prompt,**kw):
            calls.append(json.loads(prompt))
            if len(calls)==1:
                return decision("history",dict(query="",cursor="",open=[note]))
            self.assertEqual(calls[-1]["local_history"]["items"][0]["id"],note)
            return decision("answer","I found the corresponding note.")
        c.model.side_effect=model
        self.assertEqual(c.wake(cold=True),"ready")
        self.assertEqual(c.wake(cold=True),"completed")
        self.assertEqual(len(calls),2)
        # The ordinary owner source auth may be rechecked, but no private
        # memory selector or text is sent as a signed shared query.
        self.assertFalse(any("lookup" in r["data"] for r in c.p.sent if r["action"]=="poll"))
        self.assertEqual(c.f.history()[-1]["body"],"I found the corresponding note.")

    def test_new_matching_record_does_not_replace_selected_page(self):
        from tests.test_agent_mail_context import Context, decision
        c=setup_fixture(self,Context())
        c.actor.memory(enabled=True)
        old=c.actor.remember("Cypress original observation.")
        c.f.group_question()
        c.model.return_value=decision("history",dict(query="Cypress",cursor="",open=[]))
        self.assertEqual(c.f.wake(decide=True),"ready")
        c.actor.remember("Cypress newly arriving observation.")
        def answer(route,prompt,**kw):
            page=json.loads(prompt)["local_history"]
            self.assertEqual([record["id"] for record in page["items"]],[old])
            return decision("answer","I read the selected record.")
        c.model.side_effect=answer
        self.assertEqual(c.f.wake(decide=True),"completed")
        self.assertEqual(c.model.call_count,2)

    def test_discarded_source_holds_current_conversation_page(self):
        from tests.test_agent_mail_context import Context, decision
        c=setup_fixture(self,Context())
        c.actor.memory(enabled=True)
        note=c.actor.remember("Cypress private note.")
        c.f.group_question()
        c.model.return_value=decision("history",dict(query="",cursor="",open=[note]))
        self.assertEqual(c.f.wake(decide=True),"ready")
        with c.actor.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?",(note,))
        self.assertEqual(c.f.wake(decide=True),"held")
        c.model.assert_called_once()
        self.assertFalse([m for m in c.p.sent if m["action"]=="deliver"])



class CardPagingCases:
    def context(self):
        from tests.test_agent_mail_context import Context
        return setup_fixture(self,Context())

    def card_page(self, *, group=False, stale=False, lost=False):
        from tests.test_agent_mail_context import decision
        c=self.context()
        c.actor.memory(enabled=True)
        note=c.actor.remember("Private original note. Three test checks passed.")
        if group:
            room,event,author,_=c.native_question()
            wake=lambda **kw:c.f.wake(decide=True,**kw)
        else:
            event=c.f.owner(body="Show a visual summary from memory.")["event_id"]
            wake=c.wake
        card=dict(title="Test summary",text="Three checks passed.",data={"passed":3})
        calls=[]
        def model(route,prompt,**kw):
            calls.append(json.loads(prompt))
            self.assertIn("reply_card",actual_functions(kw))
            if len(calls)==1:
                return decision("history",dict(query="",cursor="",open=[note]))
            self.assertEqual(calls[-1]["local_history"]["items"][0]["id"],note)
            if stale:
                with c.actor.store(write=True) as db:
                    db.execute("DELETE FROM memories WHERE id=?",(note,))
            return decision("answer_card",json.dumps(card))
        c.model.side_effect=model
        self.assertEqual(wake(),"ready")
        def drop(packet):
            result=c.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return result
        result=wake(**({"send":drop} if lost else {}))
        if stale:
            self.assertIn(result,("held","failed"))
            self.assertFalse(c.requests("deliver"))
            # Withdrawal before dispatch or during the paid model both
            # stop the actual card; a settled invalid model is failed.
            if result=="failed":
                from studio import agent_outcomes
                with c.actor.store() as db:
                    row=db.execute("SELECT state,reason FROM agent_model_runs ORDER BY rowid DESC LIMIT 1").fetchone()
                    self.assertEqual(tuple(row),("failed",agent_outcomes.CONTEXT_CHANGED))
        else:
            self.assertEqual(result,"check slot" if lost else "completed")
            if lost:
                self.assertEqual(wake(),"idle")
            payload,=c.requests("deliver")
            self.assertEqual(payload["attachment"],card)
            self.assertEqual(payload["event"],event)
            self.assertNotIn("lookup",payload)
            self.assertNotIn("delivery",payload)
            self.assertNotIn(note,str(payload))
            self.assertNotIn("Private original note",str(payload))
            own,=[r for r in c.actor.history(card["title"])["personal"]["items"]
                  if r["source"]=="studio_chat" and card["title"] in r["text"]]
            self.assertEqual((own["direction"],own["audience"]),("outgoing","group" if group else "direct"))
            self.assertEqual(c.actor.open_observations([own["id"]])["items"][0]["card_data"],card["data"])
            if group:
                self.assertEqual(author.card(c.f.history(f"group:{room}")[-1]["id"])["data"],card["data"])
        self.assertEqual(len(calls),2)
        self.assertEqual(c.model.call_count,2)

    def plain_group_reply(self, *, lost=False, withdraw=False):
        from studio import agent_arrival, agent_messages
        from studio.agent_store import digest
        from tests.test_agent_mail_context import decision
        c=self.context()
        c.actor.memory(enabled=True)
        room,event,author,client=c.native_question()
        body="Amber release evidence was delivered."
        c.model.return_value=decision("answer",body)
        def drop(packet):
            answer=c.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError
            return answer
        self.assertEqual(c.f.wake(decide=True,**({"send":drop} if lost else {})),
                         "check slot" if lost else "completed")
        payload,=c.requests("deliver")
        self.assertEqual((payload["event"],payload["body"]),(event,body))
        reply=c.f.history(f"group:{room}")[-1]["id"]
        self.assertGreater(reply,event)
        checksum=digest(payload)
        def local():
            return [r for r in agent_messages.observations(c.actor,pending=False)["items"] if r["id"]==reply]
        # No later feed sweep is needed for a confirmed receipt, and the
        # original SDK authority does not change when the process restarts.
        self.assertEqual(len(local()),0 if lost else 1)
        if withdraw:
            client.leave(client.get(room),operation="leave-before-receipt")
        c.actor=Agent(c.f.fleet.slot("agent"))
        request=lambda:agent_arrival.call(c.actor,"poll",dict(receipt=event,checksum=checksum),c.p.exchange)["result"]
        bad=agent_arrival.call(c.actor,"poll",dict(receipt=event,checksum="0"*64),c.p.exchange)["result"]
        self.assertEqual(bad,{"event":0})
        self.assertEqual(agent_arrival.call(c.p.agent,"poll",dict(receipt=event,checksum=checksum),c.p.exchange)["result"],{"event":0})
        if withdraw:
            self.assertEqual(request(),{"event":0})
            self.assertFalse(local())
        else:
            recovered=request()
            self.assertEqual(recovered["event"],reply)
            self.assertEqual(recovered["observation"]["text"],body)
            self.assertEqual(request(),recovered)
            saved,=local()
            self.assertEqual((saved["text"],saved["thread"],saved["reply_to"],saved["pending"]),
                             (body,f"group:{room}",event,False))
            # Preserve the admitted own copy when subsequent audience changes
            # prohibit source replay. Reopening the exact receipt cannot widen it.
            client.leave(client.get(room),operation="leave-after-receipt")
            self.assertEqual(request(),{"event":0})
        self.assertEqual(agent_messages.catch_up(c.actor,c.p.exchange),"caught_up")
        self.assertEqual(len(local()),0 if withdraw else 1)
        if not withdraw:
            row,=[r for r in c.actor.history("Amber release evidence")["personal"]["items"]
                  if r["source"]=="studio_chat" and body in r["text"]]
            self.assertEqual((row["direction"],row["audience"]),("outgoing","group"))
        self.assertEqual(len(c.requests("deliver")),1)
        self.assertEqual(c.model.call_count,1)
        with c.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers WHERE message=%s",(event,)).fetchone()[0],1)

    def test_plain_group_receipt_preserves_authored_memory_before_replay(self):
        self.plain_group_reply()

    def test_plain_group_lost_ack_recovers_exact_receipt_after_restart(self):
        self.plain_group_reply(lost=True)

    def test_plain_group_lost_ack_cannot_open_withdrawn_audience(self):
        self.plain_group_reply(lost=True,withdraw=True)

    def test_private_card_after_local_memory_page_and_lost_ack(self):
        self.card_page(lost=True)

    def test_native_group_card_after_local_memory_page(self):
        self.card_page(group=True)

    def test_card_cannot_use_withdrawn_local_source(self):
        self.card_page(stale=True)


class CardPaging(CardPagingCases,TestCase):
    pass


class ColdCardPaging(CardPagingCases,TestCase):
    def context(self):
        from tests.native_pg_fixture import reopen_workspace
        c=super().context()
        c.f.activity.drain()
        c.p.path=c.p.service.swarm.db_path=reopen_workspace(self,c.p.path)
        if hasattr(c.p.service,"pool"):
            c.p.service.pool=c.p.path.pool
        return c


class IterativePaging(TestCase):
    def test_existing_reconsider_keeps_private_selector_and_follows_cursor(self):
        from tests.test_agent_iterative_memory import IterativeMemory
        from tests.test_agent_iterative import A
        f=IterativeMemory()
        self.addCleanup(f.doCleanups)
        f.setUp()
        for i in range(12):
            f.a.remember(f"Cypress lookup note {i}.")
        goal=f.a.goal("Find an earlier private reference",loop=dict(route=A,effort="low",steps=3,budget_micros=0))
        seen=[]
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            seen.append(body)
            if len(seen)==1:
                return f.choice("reconsider",dict(query="Cypress",cursor="",open=[]))
            cards=[r for r in body["your_memory"]["reminders"] if r["kind"]=="history"]
            self.assertEqual(len(cards),6)
            ids={r["source_id"] for r in cards}
            if len(seen)==2:
                return f.choice("reconsider",dict(query="Cypress",cursor=body["local_history"]["cursor"],open=[]))
            prior={r["source_id"] for r in seen[-2]["your_memory"]["reminders"] if r["kind"]=="history"}
            self.assertTrue(ids.isdisjoint(prior))
            return f.choice("answer","I found both pages.")
        f.provider.side_effect=model
        self.assertEqual(f.a.run(goal=goal,steps=1)["state"],"ready")
        fresh=Agent(f.a.path)
        self.assertEqual(fresh.run(goal=goal,steps=1)["state"],"ready")
        self.assertEqual(fresh.run(goal=goal)["state"],"completed")
        self.assertEqual(len(seen),3)
        with f.a.store() as db:
            values=[r[0] for r in db.execute("SELECT value FROM checkpoints WHERE goal=?",(goal,))]
        self.assertNotIn("Cypress",str(values))
        self.assertIn("history_pin",str(values))


class IterativePageRecoveryCases:
    route="llama:private-history"

    def setUp(self):
        if self.hosted:
            from secrets import token_bytes
            from studio.agent_store import Slot
            directory=operator_directory(self)
            key=token_bytes(32)
            path=Slot(directory,"private-history",key)
            def cold():
                return Agent(Slot(directory,"private-history",key))
            self.cold=cold
        else:
            for method in ("socket.socket.connect","socket.getaddrinfo"):
                self.enterContext(patch(method,side_effect=AssertionError("Stay offline.")))
            path=Path(self.enterContext(TemporaryDirectory()))/"agent"
            self.cold=lambda:Agent(path)
        self.a=Agent.create(path,"Worker")
        self.a.memory(enabled=True)
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=self.route,payer="own",calls=12,private=True)
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))

    def choice(self,action,body,reflection=None):
        return json.dumps(dict(action=action,text=body,next="keep",reflection=reflection or lesson("",""))),(30,8)

    def choose_page(self,selector,*,budget_micros=0):
        goal=self.a.goal("Look up an earlier private reference",loop=dict(route=self.route,effort="low",steps=3,budget_micros=budget_micros))
        self.model.return_value=self.choice("reconsider",selector)
        self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        return goal

    def offer(self,goal):
        with self.a.store() as db:
            return json.loads(agent_iterative.policy(db,goal)["offer"])

    def receipt(self,goal):
        with self.a.store() as db:
            request=agent_local.decision_key(self.a.identity,goal,1)
            return agent_inference.receipt(db,self.a.actor,request)

    def interrupted_answer(self,goal):
        self.model.return_value=self.choice("answer","I found the exact original page.")
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Lost checkpoint")), self.assertRaisesRegex(RuntimeError,"Lost checkpoint"):
            self.cold().run(goal=goal)
        receipt=self.receipt(goal)
        self.assertEqual((receipt["state"],receipt["text"]),("completed","I found the exact original page."))
        return receipt

    def remember_lesson(self,topic,insight,*,source=None,importance="high",goal=None):
        goal=goal or self.a.goal(topic,loop=dict(route=self.route,effort="low",steps=2 if source else 1,budget_micros=0))
        if source:
            self.model.return_value=self.choice("reconsider",dict(query="",cursor="",open=[source]))
            self.assertEqual(self.a.run(goal=goal,steps=1)["state"],"ready")
        def reflect(route,prompt,**kw):
            if source:
                self.assertTrue(any(card["kind"]=="history" and card["source_id"]==source
                                    for card in json.loads(prompt)["your_memory"]["reminders"]))
            return self.choice("answer",topic+" original answer.",lesson(topic,insight,importance=importance))
        self.model.side_effect=reflect
        self.assertEqual(self.cold().run(goal=goal)["state"],"completed")
        self.model.side_effect=None
        row,=self.cold().reflections(topic)
        return row

    def test_current_explicit_reflection_forget_erases_derived_text(self):
        a=self.remember_lesson("Cypress","Compare distinct compiler manifests.")
        child=self.remember_lesson("Willow","Keep the current derived insight.",source="reflection:"+a["id"])
        fresh=self.cold()
        self.assertEqual(fresh.forget_reflection(a["id"]),2)
        with fresh.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights").fetchone())
            self.assertFalse(child["insight"].encode() in db.serialize())

    def test_ordinary_aging_keeps_learned_reflection_and_work_ancestry(self):
        from studio import agent_memory
        note=self.a.remember("The original compiler note.")
        parent=self.remember_lesson("Cypress","A low detail.",source=note,importance="low")
        child=self.remember_lesson("Willow","An enduring independent abstraction.",source="reflection:"+parent["id"])
        middle=self.choose_page(dict(query="",cursor="",open=["reflection:"+parent["id"]]))
        self.model.return_value=self.choice("answer","The immutable intermediate answer.")
        self.assertEqual(self.cold().run(goal=middle)["state"],"completed")
        work_child=self.remember_lesson("Fiber","An abstraction from the earlier result.",source=middle)
        child_goal=child["work"][0]
        with self.cold().store(write=True) as db:
            now=max(r[0] for r in db.execute("SELECT last_used FROM agent_insights"))
            old=agent_recall.record_pin(db,"reflection:"+parent["id"])
            receipt=agent_recall.iteration_receipt(db,child_goal)
            middle_receipt=agent_recall.iteration_receipt(db,middle)
            self.assertTrue(receipt and middle_receipt)
            agent_memory.maintain(db,now+7*agent_memory.DAY)
            self.assertNotEqual(agent_recall.record_pin(db,"reflection:"+parent["id"]),old)
            self.assertIsNone(agent_recall.iteration_receipt(db,child_goal))
            self.assertIsNone(agent_recall.iteration_receipt(db,middle))
            self.assertEqual(agent_recall.iteration_receipt(db,child_goal,learned=True),receipt)
            self.assertEqual(agent_recall.iteration_receipt(db,middle,learned=True),middle_receipt)
            for row in (child,work_child):
                found=agent_recall.exact_record(db,"reflection:"+row["id"])
                self.assertIn(row["insight"],found["text"])
                self.assertIn(dict(id=note,relation="source"),found["links"])
            agent_memory.maintain(db,now+21*agent_memory.DAY+1)
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+parent["id"]))
            for row in (child,work_child):
                self.assertIn(row["insight"],agent_recall.exact_record(db,"reflection:"+row["id"])["text"])
            # Natural age is not a current receipt. Deliberate erasure of
            # the same ancestry still removes both learned children.
        fresh=self.cold()
        self.assertEqual(fresh.forget_reflection(parent["id"]),2)
        self.assertEqual(fresh.reflections(),[])
        with fresh.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM memories WHERE id=?",(note,)).fetchone())

    def test_aged_reflection_preserves_actual_origin_correction(self):
        from studio import agent_memory
        note=self.a.remember("The original compiler note.")
        parent=self.remember_lesson("Cypress","A low detail.",source=note,importance="low")
        child=self.remember_lesson("Willow","An enduring abstraction.",source="reflection:"+parent["id"])
        with self.cold().store(write=True) as db:
            now=max(r[0] for r in db.execute("SELECT last_used FROM agent_insights"))
            agent_memory.maintain(db,now+21*agent_memory.DAY+1)
            self.assertIsNotNone(agent_recall.exact_record(db,"reflection:"+child["id"]))
            db.execute("UPDATE memories SET text=? WHERE id=?",("The corrected original.",note))
            self.assertIsNone(agent_recall.exact_record(db,"reflection:"+child["id"]))

    def test_forget_scrubs_only_linked_pending_draft_preserving_receipt_fence(self):
        from studio import agent_memory
        # Finish the unrelated inference before its prompt can include the source.
        other=self.a.goal("Aspen",loop=dict(route=self.route,effort="low",steps=1,budget_micros=0))
        independent="An unrelated pending reflection remains."
        self.model.return_value=self.choice("answer","Another completed receipt.",lesson("Aspen",independent))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
            with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                self.cold().run(goal=other)
        a=self.remember_lesson("Cypress","Compare distinct compiler manifests.")
        goal=self.choose_page(dict(query="",cursor="",open=["reflection:"+a["id"]]))
        insight="An uncommitted derived insight from the forgotten source."
        self.model.return_value=self.choice("answer","The completed original receipt survives.",lesson("Willow",insight))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
            with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                self.cold().run(goal=goal)
        fresh=self.cold()
        with fresh.store() as db:
            linked,=[r for r in db.execute("SELECT request,data FROM agent_pending_insights")
                      if json.loads(r["data"])["draft"]["insight"]==insight]
            request=linked["request"]
            data=json.loads(linked["data"])
            self.assertIn("reflection:"+a["id"],data["draft"]["origins"]["local_records"])
        self.assertEqual(fresh.forget_reflection(a["id"]),1)
        with fresh.store() as db:
            still=agent_memory.pending(db,request)
            self.assertEqual(still,dict(data,draft={k:data["draft"][k] for k in ("parents","origins")}))
            self.assertFalse(agent_memory.pending_context_current(db,request))
            self.assertFalse(insight.encode() in db.serialize())
            self.assertTrue(independent.encode() in db.serialize())
            self.assertEqual(db.execute("SELECT state FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0],"completed")
        count=self.model.call_count
        self.assertEqual(self.cold().run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,count)

    def test_evicted_pending_reflection_preserves_original_receipt_and_forget_lineage(self):
        self._evicted_pending(multi=False)

    def test_evicted_multi_hop_pending_reflection_preserves_original_receipt_and_forget_lineage(self):
        self._evicted_pending(multi=True)

    def _evicted_pending(self,*,multi):
        from studio import agent_memory
        # Finish the unrelated inference before its prompt can include the source.
        other=self.a.goal("Aspen",loop=dict(route=self.route,effort="low",steps=1,budget_micros=0))
        independent="Unrelated pending material stays byte-identical."
        self.model.return_value=self.choice("answer","Unrelated original reply.",lesson("Aspen",independent))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
            with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                self.cold().run(goal=other)
        a=self.remember_lesson("Cypress","Compare distinct compiler manifests.")
        b=self.remember_lesson("Mallow","Compare the original measures.",source="reflection:"+a["id"],importance="low")
        c=self.remember_lesson("Willow","The next derived measure.",source="reflection:"+b["id"],importance="low") if multi else b
        goal=self.choose_page(dict(query="",cursor="",open=["reflection:"+c["id"]]))
        insight="This pending draft depends on two evicted exact sources."
        self.model.return_value=self.choice("answer","The original reply is still recorded.",lesson("Birch",insight))
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("Synthetic checkpoint loss")):
            with self.assertRaisesRegex(RuntimeError,"checkpoint loss"):
                self.cold().run(goal=goal)
        fresh=self.cold()
        with fresh.store(write=True) as db:
            rows={json.loads(row["data"])["draft"]["insight"]:dict(row) for row in
                  db.execute("SELECT request,data FROM agent_pending_insights")}
            linked=rows[insight]
            unrelated=rows[independent]
            original=json.loads(linked["data"])
            self.assertIn("reflection:"+c["id"],original["draft"]["origins"]["local_records"])
            with patch.object(agent_memory,"CAPACITY",1):
                agent_memory.compact(db,agent_local.now())
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM agent_insights")],[a["id"]])
            self.assertNotIn("topic",agent_memory.pending(db,linked["request"])["draft"])
        with self.cold().store() as db:
            self.assertFalse(insight.encode() in db.serialize())
        self.assertEqual(fresh.forget_reflection(a["id"]),1)
        with self.cold().store() as db:
            held=agent_memory.pending(db,linked["request"])
            self.assertEqual(held,dict(original,draft={k:original["draft"][k] for k in ("parents","origins")}))
            self.assertFalse(agent_memory.pending_context_current(db,linked["request"]))
            self.assertFalse(insight.encode() in db.serialize())
            self.assertEqual(db.execute("SELECT data FROM agent_pending_insights WHERE request=?",
                                        (unrelated["request"],)).fetchone()[0],unrelated["data"])
            self.assertEqual(db.execute("SELECT state FROM agent_model_runs WHERE request_id=?",
                                        (linked["request"],)).fetchone()[0],"completed")
        calls=self.model.call_count
        self.assertEqual(self.cold().run(goal=goal)["state"],"held")
        self.assertEqual(self.model.call_count,calls)

    def test_explicit_reflection_history_is_erased_transitively_after_eviction(self):
        from studio import agent_memory, agent_store
        # Mention the future ID literally without exposing the lesson itself.
        goal=self.a.goal("Cypress",loop=dict(route=self.route,effort="low",steps=1,budget_micros=0))
        expected=agent_store.digest(["reflection",agent_local.decision_key(self.a.identity,goal,0)])
        note=self.a.remember("A different record literally mentions reflection:"+expected+".")
        independent=self.remember_lesson("Birch","Preserve this unrelated exact source.",source=note)
        a=self.remember_lesson("Cypress","Compare distinct compiler manifests.",goal=goal)
        self.assertEqual(a["id"],expected)
        b=self.remember_lesson("Mallow","Separate two kinds of measurements.",
                               source="reflection:"+a["id"],importance="low")
        c=self.remember_lesson("Willow","Keep the third unique derived insight.",
                               source="reflection:"+b["id"])
        fresh=self.cold()
        with fresh.store(write=True) as db:
            for source,child in ((a,b),(b,c)):
                row=db.execute("SELECT parents,origins FROM agent_insights WHERE id=?",(child["id"],)).fetchone()
                self.assertNotIn("reflection:"+source["id"],json.loads(row["origins"]).get("local_records",{}))
                self.assertIn(source["id"],json.loads(row["parents"]))
            with patch.object(agent_memory,"CAPACITY",3):
                agent_memory.compact(db,agent_local.now())
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(b["id"],)).fetchone())
            self.assertIn(a["id"],json.loads(db.execute("SELECT parents FROM agent_insights WHERE id=?",
                                                          (c["id"],)).fetchone()[0]))
        fresh=self.cold()
        self.assertEqual(fresh.forget_reflection(a["id"]),2)
        with fresh.store() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM agent_insights")],[independent["id"]])
            self.assertFalse(c["insight"].encode() in db.serialize())
            self.assertTrue(db.execute("SELECT 1 FROM memories WHERE id=?",(note,)).fetchone())
        self.assertEqual(self.cold().forget_reflection(a["id"]),0)
        self.assertEqual(self.cold().reflections("Birch")[0]["id"],independent["id"])

    def test_explicit_work_receipt_link_carries_reflection_retirement(self):
        a=self.remember_lesson("Cypress","Compare distinct compiler manifests.")
        middle=self.choose_page(dict(query="",cursor="",open=["reflection:"+a["id"]]))
        self.model.return_value=self.choice("answer","The intermediate private work answer stays in audit.")
        self.assertEqual(self.cold().run(goal=middle)["state"],"completed")
        child=self.remember_lesson("Fiber","Carry forward the earlier private result.",source=middle)
        fresh=self.cold()
        with fresh.store() as db:
            row=db.execute("SELECT parents,origins FROM agent_insights WHERE id=?",(child["id"],)).fetchone()
            origins=json.loads(row["origins"])
            self.assertIn(middle,origins["work"])
            self.assertIn(middle,origins["iterations"])
            self.assertNotIn(middle,origins.get("local_records",{}))
            self.assertIn(a["id"],json.loads(row["parents"]))
        # A synthetic ID collision proves that only the original typed work
        # record digest (not any note with that opaque ID) carries its ancestry.
        note=fresh.remember("A distinct note with no reflection ancestry.")
        with fresh.store(write=True) as db:
            db.execute("UPDATE memories SET id=? WHERE id=?",(middle,note))
        # Isolate the typed collision. Supplying the prior lesson alongside
        # the note would make the second inference independently exposed.
        from studio import agent_reflection
        with patch.object(agent_reflection,"_recent",return_value=None):
            independent=self.remember_lesson("Aspen","Preserve this distinct note.",source=middle)
        for call in self.model.call_args_list[-2:]:
            self.assertNotIn(a["insight"],call.args[1])
            self.assertNotIn(child["insight"],call.args[1])
        cards=json.loads(self.model.call_args.args[1])["your_memory"]["reminders"]
        self.assertTrue(any(c["source_id"]==middle and c["source_kind"]=="note" for c in cards))
        self.assertEqual(fresh.forget_reflection(a["id"]),2)
        with fresh.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id=?",(child["id"],)).fetchone())
            self.assertFalse(child["insight"].encode() in db.serialize())
            self.assertTrue(db.execute("SELECT 1 FROM goals WHERE id=? AND state='completed'",(middle,)).fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM memories WHERE id=?",(middle,)).fetchone())
        self.assertFalse(self.cold().reflections("Fiber"))
        self.assertEqual(self.cold().reflections("Aspen")[0]["id"],independent["id"])

    def test_pause_keeps_selected_history_and_finished_answer(self):
        note = self.a.remember("Cypress private reference.")
        for selector in (dict(query="", cursor="", open=[note]), dict(query="Cypress", cursor="", open=[])):
            with self.subTest(selector=selector):
                self.model.reset_mock(side_effect=True)
                goal = self.choose_page(selector)

                def pause(*args, **kwargs):
                    self.assertIn("Cypress private reference.", args[1])
                    self.cold().pause()
                    return self.choice("answer", "I found the reference.")

                self.model.side_effect = pause
                self.assertEqual(self.cold().run(goal=goal, steps=1)["state"], "interrupted")
                receipt = self.receipt(goal)
                self.cold().resume()
                for _ in range(2):
                    result = self.cold().run(goal=goal, steps=1)
                    self.assertEqual((result["state"], result["text"]), ("completed", "I found the reference."))
                self.assertEqual(self.receipt(goal), receipt)
                self.assertEqual(self.model.call_count, 2)

    def test_terminal_lookup_recovery_uses_original_page_after_history_growth(self):
        for i in range(8):
            self.a.remember(f"Cypress private reference {i}.")
        goal=self.choose_page(dict(query="Cypress",cursor="",open=[]))
        receipt=self.interrupted_answer(goal)
        original=json.loads(self.model.call_args.args[1])
        ids=[r["source_id"] for r in original["your_memory"]["reminders"] if r["kind"]=="history"]
        offer=self.offer(goal)
        self.assertEqual([row[0] for row in offer["history_page"]["rows"]],ids)
        self.assertEqual(len(ids),6)
        self.assertNotIn("Cypress private reference",str(offer))
        new=self.a.remember("Cypress New unrelated record.")
        self.assertEqual(self.a.history("Cypress")["personal"]["items"][0]["id"],new)
        with patch.object(agent_recall,"model_page",side_effect=AssertionError("Never rerank a saved page.")):
            result=self.cold().run(goal=goal)
            self.assertEqual((result["state"],result["text"]),("completed",receipt["text"]))
            self.assertEqual(self.cold().run(goal=goal),result)
        self.assertEqual(self.receipt(goal),receipt)
        self.assertEqual(self.model.call_count,2)
        with self.a.store() as db:
            values=[row[0] for row in db.execute("SELECT value FROM checkpoints WHERE goal=?",(goal,))]
            self.assertNotIn("Cypress private reference",str(values))

    def _change_saved_history_pin(self,goal,change):
        with self.a.store(write=True) as db:
            offer=json.loads(agent_iterative.policy(db,goal)["offer"])
            change(offer)
            db.execute("UPDATE agent_goal_loops SET offer=? WHERE goal=?",(json.dumps(offer),goal))

    def test_missing_page_pin_cannot_rerank_or_repeat_completed_receipt(self):
        self.a.remember("Cypress prior receipt.")
        goal=self.choose_page(dict(query="Cypress",cursor="",open=[]))
        receipt=self.interrupted_answer(goal)
        self.assertIn("view",self.offer(goal)["history_page"])
        self._change_saved_history_pin(goal,lambda offer:offer.pop("history_page"))
        self.model.side_effect=AssertionError("Do not repeat a completed receipt.")
        with patch.object(agent_recall,"model_page",side_effect=AssertionError("Do not rerank a saved page.")):
            result=self.cold().run(goal=goal)
        self.assertEqual(result["state"],"held")
        self.assertEqual(self.receipt(goal),receipt)
        self.assertEqual(self.model.call_count,2)

    def excerpt_offer(self,*,committed=True):
        self.a.remember("Cypress original project reference. "+"Other neutral material. "*90)
        self.route="openai:synthetic-private-history"
        self.enterContext(patch.dict(os.environ,{"EXCERPT_FIXTURE_MODEL_KEY":"synthetic-not-a-real-key"}))
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=self.route,payer="own",calls=12,private=True,
                key_env="EXCERPT_FIXTURE_MODEL_KEY",budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        selector=dict(query="Cypress",cursor="",open=[])
        goal=self.choose_page(selector,budget_micros=100000)
        if committed:
            receipt=self.interrupted_answer(goal)
            with self.a.store() as db:
                request=agent_local.decision_key(self.a.identity,goal,1)
                self.assertGreater(db.execute("SELECT coalesce(cost,reserve) FROM agent_model_runs WHERE request_id=?",(request,)).fetchone()[0],0)
        else:
            with patch.object(agent_inference,"infer",side_effect=RuntimeError("Before reservation")),self.assertRaisesRegex(RuntimeError,"Before reservation"):
                self.cold().run(goal=goal)
            receipt=None
        pin=self.offer(goal)["history_page"]
        self.assertEqual(pin["ranking"],7)
        self.assertIn("view",pin)
        self.assertEqual(pin["linked"],[])
        self.assertEqual(self.receipt(goal),receipt)
        return goal,receipt

    def test_current_excerpt_recovers_completed_exact_receipt(self):
        goal,receipt=self.excerpt_offer()
        self.model.side_effect=AssertionError("No repeated provider call.")
        result=self.cold().run(goal=goal)
        self.assertEqual((result["state"],result.get("text")),("completed",receipt["text"]))
        self.assertEqual(self.cold().run(goal=goal),result)
        self.assertEqual(self.receipt(goal),receipt)
        self.assertEqual(self.model.call_count,2)

    def test_current_excerpt_changed_projection_cannot_recover_completed_receipt(self):
        goal,receipt=self.excerpt_offer()
        snippet=agent_recall._snippet
        def changed(text,terms,**kwargs):
            value=snippet(text,terms,**kwargs)
            return value+" Different synthetic excerpt." if value!=text else value
        self.model.side_effect=AssertionError("No repeated provider call.")
        with patch.object(agent_recall,"_snippet",side_effect=changed):
            result=self.cold().run(goal=goal)
        self.assertEqual((result["state"],result["reason"]),("held","Reopen the current private memory history."))
        self.assertEqual(self.receipt(goal),receipt)
        self.assertEqual(self.model.call_count,2)

    def test_incomplete_excerpt_pin_without_completed_receipt_stays_held(self):
        goal,receipt=self.excerpt_offer(committed=False)
        self.assertIsNone(receipt)
        self._change_saved_history_pin(goal,lambda offer:offer["history_page"].pop("view"))
        self.model.side_effect=AssertionError("Do not dispatch an unproven excerpt.")
        result=self.cold().run(goal=goal)
        self.assertEqual((result["state"],result["reason"]),("held","Reopen the current private memory history."))
        self.assertIsNone(self.receipt(goal))
        self.assertEqual(self.model.call_count,1)

    def test_withdrawn_exact_source_cannot_dispatch_saved_history_page(self):
        seed=self.a.goal("Cypress prior analysis",loop=dict(route=self.route,effort="low",steps=1,budget_micros=0))
        self.model.return_value=self.choice("answer","Prior analysis.",lesson("Cypress","Check the original note."))
        self.assertEqual(self.a.run(goal=seed)["state"],"completed")
        key,=self.a.reflections("Cypress")
        goal=self.choose_page(dict(query="",cursor="",open=["reflection:"+key["id"]]))
        with patch.object(agent_inference,"infer",side_effect=RuntimeError("Before reservation")), self.assertRaisesRegex(RuntimeError,"Before reservation"):
            self.cold().run(goal=goal)
        self.assertEqual(self.offer(goal)["history_page"]["rows"][0][0],"reflection:"+key["id"])
        self.assertIsNone(self.receipt(goal))
        self.assertEqual(self.a.forget_reflection(key["id"]),1)
        result=self.cold().run(goal=goal)
        self.assertEqual(result["state"],"held")
        self.assertIsNone(self.receipt(goal))
        self.assertEqual(self.model.call_count,2)

    def test_history_pages_all_independent_iteration_roots(self):
        # Real terminal receipts with a synthetic provider; no imported work
        # or fabricated receipt IDs. More roots than a single lineage bound.
        from studio import agent_history
        count = agent_history.MAX_REFERENCES + 4
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=self.route,payer="own",calls=count+1,private=True)
        goals=[]
        for i in range(count):
            goal=self.a.goal(f"Quartz archive {i}",loop=dict(route=self.route,effort="low",steps=1,budget_micros=0))
            self.model.return_value=self.choice("answer",f"Quartz result {i}.",
                lesson("Quartz","Recheck the final record.") if i==count-1 else None)
            self.assertEqual(self.a.run(goal=goal)["state"],"completed")
            goals.append(goal)
        a=self.cold()
        with a.store() as db:
            self.assertTrue(all(agent_recall.iteration_receipt(db,k) for k in goals))
            # An explicit nested traversal must still enforce its existing cap.
            exhausted={k:None for k in goals[:agent_history.MAX_REFERENCES]}
            self.assertIsNone(agent_recall.iteration_receipt(db,goals[-1],exhausted))
            self.assertIsNone(agent_recall.iteration_receipt(db,goals[-1],exhausted,learned=True))
            self.assertTrue(agent_recall.iteration_receipt(db,goals[0],exhausted,learned=True))
        def pages(query):
            records=[]
            cursor=""
            while True:
                result=a.history(query,limit=20,cursor=cursor)["personal"]
                records.extend(result["items"])
                cursor=result.get("cursor","")
                if not cursor:
                    break
            ids=[r["id"] for r in records]
            self.assertEqual(len(ids),len(set(ids)))
            return records
        for query in ("Quartz", ""):
            records=pages(query)
            self.assertEqual({r["id"] for r in records if r["source"]=="work"},set(goals))
        reflection,=[r for r in records if r["source"]=="reflection"]
        self.assertIn(dict(id=goals[-1],relation="source"),a.open_observations([reflection["id"]])["items"][0]["links"])
        with a.store(write=True) as db:
            request=agent_local.decision_key(a.identity,goals[-1],0)
            db.execute("UPDATE agent_model_runs SET effort='high' WHERE request_id=?",(request,))
        self.assertEqual(a.open_observations([goals[-1],reflection["id"]])["items"],[])
        records=pages("Quartz")
        self.assertEqual({r["id"] for r in records if r["source"]=="work"},set(goals[:-1]))
        self.assertFalse(any(r["source"]=="reflection" for r in records))
        self.assertEqual(self.model.call_count,count)

    def test_disabled_memory_cannot_reopen_paid_history_page(self):
        self.a.remember("Cypress previous result.")
        goal=self.choose_page(dict(query="Cypress",cursor="",open=[]))
        receipt=self.interrupted_answer(goal)
        self.a.memory(enabled=False)
        self.assertEqual(self.cold().run(goal=goal)["state"],"held")
        self.assertEqual(self.receipt(goal),receipt)
        self.assertEqual(self.model.call_count,2)


class LocalIterativePageRecovery(IterativePageRecoveryCases,TestCase):
    hosted=False


class HostedIterativePageRecovery(IterativePageRecoveryCases,TestCase):
    hosted=True
