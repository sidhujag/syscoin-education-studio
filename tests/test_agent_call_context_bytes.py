"""Bound exact actor-local UTF-8 context through the live, unified projection."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_call_memory as memory, agent_live, agent_recall, agent_store, client_live
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live


class CaptionContext(TestCase):
    def test_long_admitted_caption_remains_exact_history_with_bounded_attention(self):
        from studio import agent_context,agent_observation_turn as attention
        from studio.agent import Agent
        f=setup_fixture(self,test_agent_live.Live())
        a=f.agent
        a.memory(enabled=True)
        call=f.reserve()
        sid="synthetic-long-source"
        call.dispatch()
        call.settle({"session_id":sid},final=False)
        call.begin_observer(sid)
        expected={}
        events=[]
        labels=("Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Ginkgo", "Hazel")
        for i,(size,multibyte) in enumerate((n,flag) for n in (6000,7400,7600,8100) for flag in (False,True)):
            label=labels[i]
            start=f"{label} opening. "
            tail=f" {label} closing."
            phrase="Équipe prête. 北京会议。 " if multibyte else "The group reviewed a routine project update. "
            remaining=size-len(start.encode())-len(tail.encode())
            count,left=divmod(remaining,len(phrase.encode()))
            text=start+phrase*count+("a "*((left+1)//2))[:left]+tail
            self.assertEqual(len(text.encode()),size)
            ident=f"long-{i}"
            expected[ident]=(label,text)
            events.append(dict(type="session.input_transcript.delta",event_id=ident,start_ms=i*10+1,
                               end_ms=i*10+5,delta=text))
        events.append(dict(events[-1],event_id="credential",delta="password: dummy"))
        call.remember_captions(sid,events)
        with a.store(write=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE ticket=?",(call.ticket,)).fetchone()[0],9)
            raw={r["source_id"]:r for r in attention.observations(db,a,["studio_calls"],limit=20)}
            by_event={event:raw[row] for row,event in db.execute("SELECT rowid,event FROM agent_private_captions WHERE ticket=?",(call.ticket,))}
            self.assertTrue(by_event["credential"]["body"]["withheld"])
            for event,(label,text) in expected.items():
                body=by_event[event]["body"]
                self.assertEqual(body.get("text"),text)
                self.assertEqual((body["source"],body["direction"],body["audience"]),("studio_calls","incoming","private_call"))
                self.assertEqual(agent_recall.exact_record(db,body["id"],a)["text"],text)
                ranked=agent_recall.page(db,label,agent=a)["items"]
                self.assertEqual([r["id"] for r in ranked],[body["id"]])
                self.assertIn(label,ranked[0]["text"])
            # Every admitted body is still available while the same call is
            # open. An intake view cannot exceed its existing page budget.
            pages=list(attention._pages(db,a,dict(observation_sources=["studio_calls"])))
            offered={r["id"]:r for page in pages for r in page["items"]}
            self.assertEqual(set(offered),{r["id"] for r in raw.values()})
            self.assertTrue(any(r["body"].get("excerpt") for r in offered.values()))
            for page in pages:
                self.assertLessEqual(len(agent_store.encode([r["body"] for r in page["items"]]).encode()),attention._MAX_BYTES)
                self.assertEqual(attention.restore(db,a,attention.pin(page)),page)
            bounded,omitted=agent_context.pack([(r,agent_context.payload(r)) for r in raw.values()
                                               if not r["body"].get("withheld")])
            self.assertTrue(omitted)
            self.assertTrue(bounded)
            self.assertLessEqual(len(agent_store.encode([body for _,body in bounded]).encode()),3600)
            self.assertTrue(all(body["id"]==row["id"] and body.get("excerpt") for row,body in bounded))
            ids=[by_event[f"long-{i}"]["id"] for i in range(4,8)]
            expected_by_id={by_event[k]["id"]:v[1] for k,v in expected.items()}
            # Multiple long explicit opens exercise the normal typed cursor.
            recovered={i:"" for i in ids}
            selector=dict(query="",cursor="",open=ids)
            first=None
            while True:
                page,pin=agent_recall.capture_page(db,a,selector)
                self.assertLessEqual(len(agent_store.encode(page).encode()),agent_recall._BUDGET)
                self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
                if first is None:
                    first=selector.copy(),pin
                for row in page["items"]:
                    if portion:=row.get("range"):
                        self.assertEqual(portion[0],len(recovered[row["id"]]))
                    recovered[row["id"]]+=row["text"]
                selector["cursor"]=page.get("cursor","")
                if not selector["cursor"]:
                    break
            self.assertEqual(recovered,{i:expected_by_id[i] for i in ids})
            self.assertTrue(first[1]["cursor"])
            # Retention of the bounded view is not a replacement of its
            # original. The full record and captured exact history survive.
            chosen=ids[0]
            page=next(page for page in pages if chosen in {r["id"] for r in page["items"]})
            attention.apply(db,a,attention.pin(page),[dict(id=chosen,retain=True)])
        call.settle({"seconds":1},final=True)
        call.end_observer(sid,closed=True)
        cold=Agent(a.path)
        for ident in ids:
            record,=cold.open_observations([ident])["items"]
            text=expected_by_id[ident]
            self.assertEqual(record["text"],text)
            label=text.split()[0]
            self.assertEqual([r["id"] for r in cold.history(label)["personal"]["items"]],[ident])
        cold.consume_observations([chosen],retain=False)
        self.assertEqual(cold.open_observations([chosen])["items"],[])
        with cold.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,cold,*first)
            self.assertFalse(any(r["id"]==chosen for r in agent_recall.page(db,labels[4],agent=cold)["items"]))

    def test_exact_utf8_local_context_bytes(self):
        fixture = setup_fixture(self,test_agent_live.Live())
        agent = fixture.agent
        agent.memory(enabled=True)
        call = fixture.reserve()
        session = "context-bytes-synthetic"
        call.dispatch()
        call.settle({"session_id": session}, final=False)
        call.begin_observer(session)

        def caption(i, body, *, draft=False):
            return dict(type=client_live.OUTPUT_DRAFT if draft else "session.input_transcript.delta",
                        event_id=f"context-{i}", start_ms=i*10+1, end_ms=i*10+5, delta=body)

        bodies = [f'Caption {i}: "Résumé" — 北京。' for i in range(64)]
        for start in range(0,64,16):
            call.remember_captions(session, [caption(i,bodies[i],draft=i%3==0)
                                   for i in range(start,min(64,start+16))])
        long = "Oversized local marker " + ("界"*2500)
        call.remember_captions(session, [caption(64,long)])
        call.settle({"seconds":10}, final=True)
        call.end_observer(session,closed=True)

        fixture.now+=1  # Later genuine receipt, not an unrelated equal-time tie.
        meeting=fixture.reserve("Meet")
        meeting.dispatch()
        meeting.settle({"session_id":"context-bytes-meet"},final=False)
        meeting.remember_captions("context-bytes-meet",[caption(100,"Attended meeting note.")])
        meeting.settle({"seconds":1},final=True)

        fixture.now+=1
        future=fixture.reserve()
        future.dispatch()
        future.settle({"session_id":"context-bytes-future"},final=False)
        future.begin_observer("context-bytes-future")
        future.remember_captions("context-bytes-future",[caption(101,"Already heard by this call.")])
        with agent.store() as db:
            # Actual generic history preserves full prior caption data, source
            # labels and stable exact pins independent of bounded live input.
            from studio import agent_observation_turn as attention
            rows=attention.observations(db,agent,["studio_calls"],limit=128)
            self.assertEqual(len(rows),66)
            self.assertEqual({r["body"]["text"] for r in rows},set(bodies+[long,"Already heard by this call."]))
            pins={r["id"]:agent_recall.record_pin(db,r["id"],agent) for r in rows}
            self.assertTrue(all(pins.values()))

        # The actual private provider context uses bounded source-labelled
        # bodies, not the retired standalone formatter. Signed events in this
        # fixture travel through the ordinary real synthetic workspace.
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=fixture.f.send):
            seen={}
            context=future.live_context("",seen)
            body=json.loads(context[context.index("[{"):])
            self.assertLessEqual(len(body),8)
            self.assertTrue(body)
            self.assertLessEqual(sum(len(agent_store.encode(r).encode())+1 for r in body),3600)
            self.assertNotIn(long,context)
            self.assertNotIn("Already heard by this call.",context)
            self.assertIn("Attended meeting note.",context)
            self.assertTrue(all(r["source"] in ("studio_calls","meet_calls") for r in body))
            self.assertTrue(all(r["audience"] in ("private_call","meeting") for r in body))
            for r in body:
                if r["text"] in bodies:
                    i=bodies.index(r["text"])
                    self.assertEqual((r["direction"],r["speech"]),
                        ("outgoing","playback_unconfirmed") if i%3==0 else ("incoming","fragment"))
            self.assertEqual(set(seen),{r["id"] for r in body})
            followup=future.live_context("",seen)
            if followup:
                extra=json.loads(followup[followup.index("[{"):])
                self.assertTrue({r["id"] for r in body}.isdisjoint(r["id"] for r in extra))  # No duplicate append.
        future.settle({"seconds":1},final=True)
        future.end_observer("context-bytes-future",closed=True)
