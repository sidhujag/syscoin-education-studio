"""Actual local managed receipt and steering; synthetic provider SDK surface only."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from types import SimpleNamespace as N
from unittest import TestCase
from unittest.mock import patch
from studio import agent_managed as managed, agent_inference as ai, agent_local, client_agents,agent_session_controls as controls
from studio.agent import Agent
import os

KEY="synthetic-managed-fixture-only"
ROUTE="openai:session-fixture"
BRIEF="Check 2+2 in the isolated sandbox."
ANSWER="Synthetic report for the observed root."
PAYER="fixture"
ARGS=dict(brief=BRIEF,cents=8)

class Provider:
    def __init__(self, extra, *, initial=True, modification=None, brief=BRIEF):
        self.extra=extra;self.brief=brief;self.writes=0;self.reads=[];self.remote=None;self.initial=initial;self.modification=modification;self.directions=[]
        self.turns=N(list=self.list_turns);self.items=N(list=self.list_items);self.events=N(create=self.event)
        self.api=N(create=self.create,retrieve=self.retrieve,turns=self.turns,items=self.items,events=self.events)
    def event(self,session,*,events,idempotency_key):
        assert session==self.remote.id and idempotency_key.startswith("direction-")
        message,=events
        assert message["type"]=="agent.session.input.message"
        item,=message["input"];assert item["role"]=="user"
        block,=item["content"];assert block["type"]=="input_text"
        self.directions.append(block["text"])
        return N()
    def create(self,**data):
        self.writes+=1
        assert data["input"]==self.brief and data["spend_control"]=={"limit":8}
        self.remote=N(id="original-session",metadata=data["metadata"],status="in_progress",
                            required_actions=[],vault_ids=[],environment=N(type="openai_hosted",network=N(access="disabled")),
                            agent=N(model=ROUTE.split(":")[1],tools=[],id="root-agent"),spend_control=N(limit=8,consumed=None))
        return self.remote
    def retrieve(self,session):
        assert session==self.remote.id;self.reads.append("session");return self.remote
    def list_turns(self,session,**kw):
        assert session==self.remote.id;self.reads.append("turns")
        turns=[N(id="root",session_id=session,subagent_id=None,status="completed",created_at=1000)]
        if self.modification=="two-roots":
            turns.insert(0,N(id="new-root",session_id=session,subagent_id=None,status="completed",created_at=1001))
        return N(data=turns,has_more=False)
    def list_items(self,session,**kw):
        assert session==self.remote.id;self.reads.append("items")
        directions=list(reversed(self.directions))
        if self.modification=="omit":directions=[]
        elif self.modification=="alter":directions[0]="Different unapproved correction."
        root=[N(id="final",type="message",turn_id="root",role="assistant",status="completed",
                                        phase="final_answer",output_text=ANSWER),*self.extra,
                                *(input_item([N(type="input_text",text=text)],ident=f"accepted-{i}") for i,text in enumerate(directions))]
        if self.initial:
            original=input_item([N(type="input_text",text=self.brief)],ident="original-input")
            if self.modification=="initial-newer":root.insert(0,original)
            elif self.modification=="initial-before-updates":root.insert(1,original)
            elif self.modification=="initial-between-updates":root.insert(2,original)
            else:root.append(original)
        if self.modification=="direction-newer":
            index=next(i for i,item in enumerate(root) if item.id=="accepted-0")
            root.insert(0,root.pop(index))
        if self.modification=="system-newer":
            index=next(i for i,item in enumerate(root) if item.role=="system")
            root.insert(0,root.pop(index))
        if self.modification=="two-roots":
            root[0].turn_id="new-root"
            direction=next(item for item in root if item.id=="accepted-0")
            direction.turn_id="new-root"
            root.insert(root.index(direction)+1,N(id="earlier-final",type="message",turn_id="root",
                role="assistant",status="completed",phase="final_answer",output_text="Earlier root answer."))
        return N(data=root,has_more=False)
    @contextmanager
    def client(self,key,**kw):
        assert key==KEY
        yield N(beta=N(agents=N(sessions=self.api)))

def input_item(content,*,ident="foreign-input"):
    return N(id=ident,type="message",turn_id="root",role="user",status="completed",content=content)

class ResultInputs(TestCase):
    def exercise(self, extra, expected, *, updates=0, initial=True, modification=None, identical_brief=False):
        with TemporaryDirectory() as tmp,patch.dict(os.environ,MANAGED_FIXTURE_KEY=KEY,OPENAI_CUSTOM_HEADERS=""):
            agent=Agent.create(Path(tmp)/"worker","Fixture worker")
            with agent.store(write=True) as db:
                ai.grant(db,agent.actor,route=ROUTE,payer=PAYER,key_env="MANAGED_FIXTURE_KEY",private=True,calls=3,
                                                    budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"],tools=[managed.TOOL])
            args=ARGS
            if identical_brief:
                # The initial approved brief may be byte-identical to a later
                # submitted update, including its actual operation wrapper.
                # Derive the reference exactly as controls.steer does, then
                # still submit the real update through that production path.
                reference=controls.digest([agent.identity,"direction-0"])
                args=dict(ARGS,brief=controls._message(dict(reference=reference,body="Also check case 0.")))
            peer=Provider(extra,initial=initial,modification=modification,brief=args["brief"]);now=[1800000000]
            with patch.object(managed,"find_spec",return_value=True),patch.object(client_agents,"client_for",side_effect=peer.client),patch.object(agent_local,"now",side_effect=lambda:now[0]),patch("socket.socket.connect",side_effect=AssertionError("Offline only")),patch("socket.getaddrinfo",side_effect=AssertionError("Offline only")):
                entry,=managed.menu(agent)
                assert managed.use(agent,entry,"Review isolated check",args,"exact-managed",current=lambda db:True)["state"]=="waiting"
                for i in range(updates):
                    assert controls.steer(agent,"exact-managed",f"Also check case {i}.",request_id=f"direction-{i}")["state"]=="queued"
                    peer.remote.spend_control.consumed=1;now[0]+=61
                    assert managed.reconcile(Agent(agent.path))=="unknown"
                assert len(peer.directions)==updates
                if identical_brief:
                    self.assertEqual(peer.directions[0],args["brief"])
                peer.remote.status="idle";peer.remote.spend_control.consumed=3;peer.remote.usage=N(input_tokens=100,output_tokens=20)
                now[0]+=61
                result=managed.reconcile(Agent(agent.path))
                view=managed.use(Agent(agent.path),entry,"Review isolated check",args,"exact-managed",current=lambda db:True)
                op=managed._request("exact-managed")
                with agent.store() as db:
                    row=dict(db.execute(managed._QUERY,(agent.actor,op)).fetchone())
                    totals=tuple(ai._window(db,PAYER,now[0]))
                assert peer.writes==1 and peer.reads==["session"]*updates+["session","turns","session","items"],(peer.writes,peer.reads)
                assert totals==(1,30000,0),totals
                self.assertEqual(result,"completed" if expected else "failed")
                self.assertEqual(row["cost"],30000)
                self.assertEqual(row["text"],ANSWER if expected else "")
                self.assertEqual(view.get("response"),ANSWER if expected else None)
                self.assertEqual(view["state"],"succeeded" if expected else "failed")

    def test_exact_root_inputs_and_original_charge(self):
        cases=[
            ("original",[],True,{}),
            ("provider omits original",[],True,{"initial":False}),
            ("locally submitted correction",[],True,{"updates":1}),
            ("two locally submitted corrections",[],True,{"updates":2}),
            ("extra unapproved root correction",[input_item([N(type="input_text",text="Do other work.")])],False,{}),
            ("unapproved nontext root input",[input_item([N(type="input_image",image_url="fixture")])],False,{}),
            ("duplicate original input",[input_item([N(type="input_text",text=BRIEF)])],False,{}),
            ("mixed unapproved content",[input_item([N(type="input_text",text=BRIEF),N(type="input_image",image_url="fixture")])],False,{}),
            ("extra unapproved correction alongside approved",[input_item([N(type="input_text",text="Do other work.")])],False,{"updates":1}),
            ("extra nontext alongside approved",[input_item([N(type="input_image",image_url="fixture")])],False,{"updates":1}),
            ("missing submitted correction",[],False,{"updates":1,"modification":"omit"}),
            ("changed submitted correction",[],False,{"updates":1,"modification":"alter"}),
            ("child input independent", [N(id="child-input",type="message",turn_id="child",role="user",status="completed",content=[N(type="input_text",text="Helper task.")])],True,{}),
            ("system data not a user input", [N(id="system",type="message",turn_id="root",role="system",status="completed",content=[])],True,{}),
            ("original input newer than terminal answer",[],False,{"modification":"initial-newer"}),
            ("original input newer despite approved direction",[],False,{"updates":1,"modification":"initial-newer"}),
            ("approved direction newer than terminal answer",[],False,{"updates":1,"modification":"direction-newer"}),
            ("newer system data not a user input", [N(id="system",type="message",turn_id="root",role="system",status="completed",content=[])],True,{"modification":"system-newer"}),
            ("new root answers the approved correction after the earlier root",[],True,{"updates":1,"modification":"two-roots"}),
            ("original between two submitted directions",[],False,{"updates":2,"modification":"initial-between-updates"}),
            ("original newer than submitted directions but older than final",[],False,{"updates":2,"modification":"initial-before-updates"}),
            ("byte-identical original and actual submitted direction",[],True,{"updates":1,"identical_brief":True}),
            ("byte-identical direction with omitted original",[],True,{"updates":1,"initial":False,"identical_brief":True}),
            ("byte-identical earliest direction among two actual submitted directions",[],True,{"updates":2,"identical_brief":True}),
        ]
        for label, extra, expected, options in cases:
            with self.subTest(label=label):
                self.exercise(extra,expected,**options)
