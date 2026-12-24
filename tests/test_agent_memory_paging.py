"""Current actor-owned source paging and model-chosen backlinks, no new access."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory, agent_local, agent_recall
from studio.agent import Agent
from tests import test_agent_mail_context as conversations
from tests import test_agent_unified_experience as experiences
from tests import test_agent_personal_reflections as reflections
from tests.test_agent_mail_context import decision
from tests.test_agent_personal_reflections import lesson


class Paging(TestCase):
    def test_unified_history_pages_restart_exact_sources_and_current_withdrawal(self):
        fixture=experiences.UnifiedExperience()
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
        fixture=experiences.UnifiedExperience()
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
        fixture=experiences.UnifiedExperience()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        call,sid=fixture.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        # Synthetic long-running local history using the exact fixture's
        # already admitted call, no external data or provider usage.
        with fixture.agent.store(write=True) as db:
            scope,=db.execute("SELECT scope FROM agent_private_captions WHERE ticket=?",(call.ticket,)).fetchone()
            db.executemany("INSERT INTO agent_private_captions VALUES(?,?,?,?,?,?,?,?)",(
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
    def test_model_can_recurse_pages_and_exact_open_in_a_group(self):
        c=conversations.Context()
        self.addCleanup(c.doCleanups)
        c.setUp()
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
        c=conversations.Context()
        self.addCleanup(c.doCleanups)
        c.setUp()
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
        c=conversations.Context()
        self.addCleanup(c.doCleanups)
        c.setUp()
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
        c=conversations.Context()
        self.addCleanup(c.doCleanups)
        c.setUp()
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
