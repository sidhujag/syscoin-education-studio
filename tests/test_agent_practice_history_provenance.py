"""Explicit private history keeps the source's real attribution."""
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields

from studio import agent_arrival, agent_inference, agent_iterative, agent_local, agent_messages
from studio import agent_models, agent_recall, agent_store, agent_wasm, source_ref
from studio.agent import Agent


ROUTE="llama:private-practice-history"
EXAMPLES=[dict(input="a crate[zip] @1",output="zip"),dict(input="b crate[second]!2",output="second")]
BODY="Failed package crate[stdio]."
TOPIC="Café package training"


def response(action,body):
    return json.dumps(dict(action=action,text=body,next="keep",
                           reflection=dict(topic="",insight="",summary="",importance="normal",used=[]))),(30,8)


def seed_practice(agent):
    # The optional isolated engine is not required to test the local
    # authoring/checkpoint/receipt path. Simulate its one pure field result;
    # the actual synthesis, validation, private goal and learning note run.
    def runner(source,contract,inputs,**kwargs):
        assert source.lstrip().startswith("(module") and contract==dict(input="string",output="string")
        values=[]
        for text in inputs:
            match=re.search(r"crate\[([^\]]+)\]",text)
            assert match,text
            values.append(dict(value=match.group(1),fuel=10))
        return dict(cases=values,module_sha256=sha256(source.encode()).hexdigest(),elapsed_ns=100)
    task=agent.goal(TOPIC,text=BODY,selection=source_ref.records(BODY,by_format=True),examples=EXAMPLES)
    with patch.object(agent_wasm,"run",side_effect=runner):
        trial=agent.run(goal=task)["method"]
        assert trial["decision"]=="author" and trial["ok"]
        result=Agent(agent.path).run(goal=task,steps=3)
        assert (result["state"],result["text"])==("completed","stdio")
    return agent_store.digest([trial["id"],trial["version"]]),task


def seed_messages(agent, *, outgoing_text="My own answer is ready."):
    # Actual current local placement and signed replay, under a generated
    # offline workspace test key. No server/connection or real recipient.
    signer=agent_arrival.Ed25519PrivateKey.generate()
    workspace=agent_arrival._public(signer)
    reference="f"*32
    member="reader"
    origin="https://studio.invalid:443"
    with agent.store(write=True) as db:
        device=agent_arrival.seed(db)
        db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,
                      state='placed',member=?""",(workspace,reference,origin,member))
    records=[
        dict(id=10,at=agent_local.now(),kind="group",thread="group:4",sender="colleague",
             name="José Reviewer",title="Café workshop",text="Check the exact evidence."),
        dict(id=11,at=agent_local.now(),kind="group",thread="group:4",sender=member,
             name="Reader",title="Café workshop",text=outgoing_text),
    ]
    requests=[]
    def exchange(request):
        agent_arrival._verify(device,b"request",request)
        requests.append(request)
        assert request["action"]=="events" and request["data"]==dict(after=0,limit=20)
        cursor=agent_messages.issue_event_cursor(signer,reference,member,0,11,records)
        return agent_arrival._signed(signer,b"reply",dict(request=agent_store.digest(request),id=1,
            state="placed",member=member,result=dict(events=records,cursor=cursor,more=False)))
    send=partial(exchange)
    send.studio_origin=origin
    assert agent_messages.catch_up(agent,send)=="caught_up" and len(requests)==1
    from studio import agent_observation_turn
    with agent.store() as db:
        items={item["source_id"]:item for item in agent_observation_turn.observations(db,agent,["studio_chat"])}
        assert set(items)=={10,11} and items[10]["pending"] and not items[11]["pending"]
        return items[10]["id"],items[11]["id"]


def prepare(agent):
    agent.memory(enabled=True)
    with agent.store(write=True) as db:
        agent_inference.grant(db,agent.actor,route=ROUTE,payer="own",calls=12,private=True)
    return seed_practice(agent)


def selected_goal(agent,selector):
    goal=agent.goal("Inspect the exact previous Café training sources",loop=dict(route=ROUTE,effort="low",steps=3,budget_micros=0))
    with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=response("reconsider",selector)) as model:
        result=agent.run(goal=goal,steps=1)
        assert result["state"]=="ready" and model.call_count==1
    return goal


class PracticeHistoryProvenance(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        self.a=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")

    def check(self,keys,expected,*,query=""):
        a=Agent(self.a.path)
        selector=dict(query=query,cursor="",open=[] if query else keys)
        with a.store() as db:
            page,pin=agent_recall.capture_page(db,a,selector)
            if query:
                self.assertCountEqual([row["id"] for row in page["items"]],keys)
            else:
                self.assertEqual([row["id"] for row in page["items"]],keys)
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
        goal=selected_goal(a,selector)
        seen=[]
        def inspect(route,prompt,**kwargs):
            views={item["source_id"]:item for item in json.loads(prompt)["your_memory"]["reminders"] if item["kind"]=="history"}
            self.assertEqual(set(views),set(keys))
            for record in page["items"]:
                actual=views[record["id"]]
                self.assertEqual(actual["record"],record)
                self.assertEqual(actual["source_kind"],record.get("source_kind",record["source"]))
                seen.append((actual["source_kind"],actual["origin"],actual["who"]))
            return response("answer","The exact original training sources were located.")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=inspect) as model:
            result=Agent(a.path).run(goal=goal)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(model.call_count,1)
        # The presentation fix must not change source evidence or recover
        # a different model receipt after a cold restart.
        with Agent(a.path).store() as db:
            if not query:
                self.assertEqual(agent_recall.capture_page(db,a,selector),(page,pin))
            # The completed answer can itself be a new ranked hit. Recover
            # the original view, never a newly ranked search.
            self.assertEqual(agent_recall.restore_page(db,a,selector,pin),page)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=AssertionError("No repeated model receipt.")):
            self.assertEqual(Agent(a.path).run(goal=goal),result)
        if query:
            self.assertCountEqual(seen,expected)
        else:
            self.assertEqual(seen,expected)

    def test_authored_practice_receipt_is_own_experience(self):
        practice,work=prepare(self.a)
        note=self.a.remember("Café note from this same reader.")
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT provenance FROM memories WHERE id=?",(practice,)).fetchone()[0],"local practice")
            step=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='tool'",(work,)).fetchone()[0]
            key=agent_recall.work_observation_id(work,step)
            observed=agent_recall.exact_record(db,key)
            self.assertEqual(observed["source_kind"],"tool_result")
            self.assertIsNone(agent_recall.work_pin(db,work,authored=True))
            self.assertIn(key,[r["id"] for r,_ in agent_recall.recent_work(db,self.a,authored=True)])
            self.assertTrue(agent_recall.exact_record(db,work))  # named raw work remains auditable
            self.assertEqual(agent_recall.model_page(db,self.a,dict(query="",cursor="",open=[work]))["items"],[])
        self.check([practice,note,key],
                   [("practice","internal","self"),("note","internal","self"),("tool_result","internal",observed["tool"])])

    def test_explicit_incoming_and_outgoing_attribution_stays_distinct(self):
        self.a.memory(enabled=True)
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=ROUTE,payer="own",calls=12,private=True)
        incoming,outgoing=seed_messages(self.a)
        self.check([incoming,outgoing],
                   [("studio_chat","external","José Reviewer"),("studio_chat","external","self")])


    def test_ranked_query_keeps_exact_signed_attribution(self):
        self.a.memory(enabled=True)
        with self.a.store(write=True) as db:
            agent_inference.grant(db,self.a.actor,route=ROUTE,payer="own",calls=12,private=True)
        incoming,outgoing=seed_messages(self.a)
        self.check([incoming,outgoing],
                   [("studio_chat","external","José Reviewer"),("studio_chat","external","self")],
                   query="Café workshop")
