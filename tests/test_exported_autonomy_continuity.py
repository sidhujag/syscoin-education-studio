"""A real signed native workspace driving the installed standalone worker over pipes.

Run as tests.test_exported_autonomy_continuity in a disposable native PG19 fixture.
The model choices are scripted; the product's private store, signatures, actual
Studio admission/leave operations, and cold-start recall are not simulated.
"""
import json
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from threading import Thread
from textwrap import dedent
from unittest import TestCase
from unittest.mock import patch

from tests.borrowed_fixture import setup_fixture
from tests.test_agent_export import Export, ROOT
from tests.test_voluntary_meet import VoluntaryMeet
from tests.test_peer_placement import Placement
from tests.test_app_meet_worker import admit
from studio import org_store, org_attendance


CHILD = dedent(r'''
import json, sys
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
from uuid import uuid4

package, checkout, location, mode, raw, *deps = sys.argv[1:]
package, checkout = Path(package), Path(checkout)
sys.path.insert(0, str(package))
sys.path.extend(deps)
assert not Path.cwd().is_relative_to(checkout)
assert all(not Path(p).resolve().is_relative_to(checkout) for p in sys.path if p)
from studio import (agent_apps, agent_arrival, agent_context, agent_inference,
                    agent_local, agent_messages, agent_models, agent_recall,
                    agent_reminders, agent_studio_turn)
from studio.agent import Agent
assert Path(sys.modules["studio"].__file__).parent.samefile(package/"studio")
data = json.loads(raw)
actor = Agent(location)
ROUTE = "llama:exported-meet-continuity"
TASK = "Complete release calibration"
PROGRESS = "Baseline forty-one recorded; final comparison remains."
REASON = "Assess the invitation when the measurement reaches its checkpoint."
FINAL = "The final comparison matches; the release calibration is complete."
now = data["now"]

def send(packet):
    print(json.dumps(dict(kind="wire", packet=packet)), flush=True)
    answer = json.loads(sys.stdin.readline())
    if "conflict" in answer:
        raise ValueError(answer["conflict"])
    assert set(answer) == {"reply"}
    return answer["reply"]
send.studio_origin = "https://studio.example.org"

def invocation(name, args, key):
    return dict(id=key, name=name, arguments=args)

calls = 0
seen = {}
def provide(route,prompt,**kw):
    global calls
    calls += 1
    assert route == ROUTE
    packet = json.loads(prompt)
    functions = {t["name"]:t["parameters"] for t in kw["functions"]}
    assert "work_tool" in functions
    options = functions["work_tool"]["properties"]["choice"]["enum"]
    def work(name, value, key):
        if name == "reconsider":
            choice = name
        else:
            choice, = [k for k,v in packet["methods"].items() if v["name"] == name]
        assert choice in options
        return invocation("work_tool",dict(choice=choice,text=value,next="keep"),key)
    if mode == "schedule":
        assert packet["objective"] == TASK
        assert "schedule_reminder" in functions
        assert data["reference"] in str(packet)
        selected = (work("reconsider",PROGRESS,"progress"),
                    invocation("schedule_reminder",dict(at=now+30,reason=REASON),"timer"))
        text = "I will preserve the comparison and reconsider the invitation later."
    elif mode == "join":
        assert packet["objective"] == REASON
        assert data["reference"] in str(packet)
        selected = work("attend",dict(reference=data["reference"],intent="join"),"join")
        text = "The invitation is current. I choose to join now."
    elif mode == "lookup":
        selected = work("my_visit","","lookup")
        text = "I need my current signed visit before deciding."
    elif mode == "leave":
        current, = [item["result"]["data"]["meet"] for item in packet["studio_observations"]
                    if item["kind"] == "meet_visit"]
        assert current["reference"] != data["old"] and "leave" in current["actions"]
        seen["reference"] = current["reference"]
        selected = work("attend",dict(reference=current["reference"],intent="leave"),"leave")
        text = "I will leave this actual visit and return to the comparison."
    elif mode == "finish_timer":
        assert packet["objective"] == REASON
        selected = None
        text = "I requested to leave my current visit."
    elif mode == "resume":
        assert packet["objective"] == TASK
        assert packet["previous_decision"]["note"] == PROGRESS
        selected = None
        text = FINAL
    else:
        raise AssertionError(mode)
    return agent_models.NativeTurn(text,selected),(30,8)

def step(goal, state, next_kind=None, expected_calls=0):
    result = Agent(location).run(goal=goal,steps=1)
    assert result["state"] == state, result
    if next_kind is not None:
        assert result["next"] == next_kind, result
    assert calls == expected_calls, (calls, result)
    return result

with ExitStack() as stack:
    for target in ("socket.socket.connect","socket.getaddrinfo"):
        stack.enter_context(patch(target,side_effect=AssertionError("Offline only")))
    stack.enter_context(patch("time.time",return_value=now))
    stack.enter_context(patch.object(agent_arrival,"https",return_value=send))
    stack.enter_context(patch.object(agent_studio_turn,"transport",return_value=send))
    stack.enter_context(patch.object(agent_models,"complete",side_effect=provide))
    if mode == "setup":
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route=ROUTE,private=True,calls=30,payer="own")
        actor.prefer(ROUTE)
        actor.memory(enabled=True)
        actor.continuation(dict(route=ROUTE,effort="low",steps=12,budget_micros=0,
                                observation_sources=["studio_chat"]))
        result = dict(goal=actor.goal(TASK))
    elif mode == "schedule":
        assert agent_messages.catch_up(actor,send) == "caught_up"
        step(data["goal"],"ready",expected_calls=1)
        with actor.store() as db:
            timer, = agent_reminders.pending(db)
        assert (timer["at"],timer["reason"]) == (now+30,REASON)
        result = dict(timer=timer)
    elif mode == "early":
        result = Agent(location).run(goal=data["goal"],steps=1)
        assert result["retry_at"] == data["at"] and calls == 0, result
    elif mode in ("join","lookup","leave"):
        result = step(data["goal"],"ready","tool",expected_calls=1)
        result = dict(result, **seen)
    elif mode == "settle":
        result = step(data["goal"],"ready","model")
    elif mode == "stale":
        client = agent_apps.Client(actor,send)
        app, = [a for a in client.catalog()["items"] if a["id"] == "studio.meet"]
        tool, = [t for t in client.tools(app)["items"] if t["name"] == "attend"]
        try:
            client.call(app,tool,dict(reference=data["old"],intent="leave"),request_id=uuid4().hex)
        except ValueError as exc:
            assert "Meet attendance changed" in str(exc), str(exc)
            result = dict(refused=True)
        else:
            raise AssertionError("Stale leave was not refused")
        assert calls == 0
    elif mode in ("finish_timer","resume"):
        result = step(data["goal"],"completed",expected_calls=1)
    elif mode == "history":
        cold = Agent(location)
        with cold.store() as db:
            exact = []
            for row in db.execute("SELECT goal,step FROM checkpoints WHERE goal IN (?,?) AND phase='iterate_tool' ORDER BY step",
                                  (data["task"],data["timer"])):
                exact.append(agent_recall.work_observation_id(row["goal"],row["step"]))
            assert len(exact) == 3, exact
            observations = agent_recall.model_page(db,cold,dict(query="",cursor="",open=exact))["items"]
            assert {o["id"] for o in observations} == set(exact), observations
            assert all(o["source_kind"] == "tool_result" and o["audience"] == "agent_private" for o in observations)
            text = str(observations)
            assert "Admission is pending" in text and "requested to leave" in text and data["current"] in text, observations
            for observation in observations:
                pin = agent_context.recall_pin(db,cold,["work"],observation)
                assert pin and agent_context.open_ids(db,cold,["work"],[observation["id"]])[0]["body_stamp"] == pin
            task, timer = [agent_recall.model_page(db,cold,dict(query="",cursor="",open=[g]))["items"] for g in (data["task"],data["timer"])]
            assert FINAL in str(task) and REASON in str(timer), (task,timer)
            assert not agent_reminders.pending(db)
            # A history search can also return ordinary goal records with no
            # source_kind. Match the actual scheduled operation, not an
            # arbitrary text hit or another Studio tool result.
            stored=[]
            for row in db.execute("""SELECT r.request_id,j.key,j.value
                    FROM agent_model_runs r JOIN json_each(r.proposed,'$.own_effects') j
                    WHERE r.actor=? AND r.kind='ordinary' AND r.scope='private'""",(cold.actor,)):
                effect=json.loads(row[2])
                if effect["name"]=="schedule_reminder" and effect["result"]["id"]==data["timer"]:
                    stored.append(("effect:"+row[0]+":"+str(row[1]),effect["result"]))
            (timer_effect_id,timer_result), = stored
            assert timer_result["reason"]==REASON and timer_result["at"]==data["due"], timer_result
            timer_effect,=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[timer_effect_id]))["items"]
            assert timer_effect["id"]==timer_effect_id and timer_effect["source_kind"]=="tool_result"
            assert timer_effect["tool"]=="schedule_reminder" and timer_effect["audience"]=="agent_private"
            assert agent_context.recall_pin(db,cold,["work"],timer_effect)
        found=[o for o in cold.history(REASON)["personal"]["items"] if o["id"]==timer_effect_id]
        hit,=found
        assert (hit.get("source"),hit.get("source_kind"),hit.get("tool"),hit.get("audience"))==(
            "work","tool_result","schedule_reminder","agent_private"),hit
        assert REASON in hit["text"] and data["timer"] in hit["text"],hit
        assert calls == 0
        result=dict(exact=exact, recalled=len(observations))
    else:
        raise AssertionError(mode)
assert not any(n.startswith(("studio.org_","studio.cloud_","tests.")) for n in sys.modules)
assert all(Path(m.__file__).resolve().is_relative_to(package)
           for n,m in sys.modules.items() if n.startswith("studio.") and getattr(m,"__file__",None))
print(json.dumps(dict(kind="result",value=result)),flush=True)
''')


class ExportedAutonomyContinuity(TestCase):
    def setUp(self):
        self.enterContext(patch.object(Placement.exchange,"studio_origin",
                                       "https://studio.example.org",create=True))
        self.fixture = setup_fixture(self, VoluntaryMeet())
        self.export = setup_fixture(self, Export())
        self.wheels = self.export.home/"wheels"
        self.install = self.export.home/"installed"
        self.export.command(sys.executable,"-IB","-m","pip","wheel","--no-index","--no-deps",
                            "--no-build-isolation","--wheel-dir",self.wheels,self.export.worker)
        wheel, = self.wheels.glob("syscoin_studio_agent-*.whl")
        self.export.command(sys.executable,"-IB","-m","pip","install","--no-index","--no-deps",
                            "--target",self.install,wheel)
        self.outside = self.export.home/"outside"
        self.outside.mkdir()
        self.rejected = []

    def child(self,mode,**values):
        f = self.fixture
        deps = [p for p in sys.path if p and not Path(p).resolve().is_relative_to(ROOT)
                and not (Path(p)/"studio").exists()]
        args = [sys.executable,"-IB","-c",CHILD,str(self.install),str(ROOT),str(f.agent.path),
                mode,json.dumps(dict(now=f.f.now,**values)),*deps]
        env = dict(self.export.env,PYTHONDONTWRITEBYTECODE="1")
        with subprocess.Popen(args,cwd=self.outside,env=env,stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1) as process:
            messages=Queue()
            def receive():
                try:
                    for line in process.stdout:
                        messages.put(line)
                finally:
                    messages.put(None)
            thread=Thread(target=receive,daemon=True)
            thread.start()
            try:
                while True:
                    try:
                        line=messages.get(timeout=30)
                        if line is None:
                            process.wait(timeout=5)
                            self.fail("Exported worker exited before its result: "+process.stderr.read())
                        part=json.loads(line)
                    except Empty:
                        self.fail("Exported worker did not return a bounded reply")
                    if part["kind"]=="result":
                        result=part["value"]
                        break
                    self.assertEqual(part["kind"],"wire")
                    packet=part["packet"]
                    try:
                        reply=f.f.team.exchange(packet)
                    except org_store.Conflict as exc:
                        # No fabricated signing. Only the known actual server
                        # rejection is forwarded, preserving the original reason.
                        self.assertEqual(mode,"stale")
                        self.rejected.append((packet,str(exc)))
                        message=dict(conflict=str(exc))
                    else:
                        message=dict(reply=reply)
                    process.stdin.write(json.dumps(message)+"\n");process.stdin.flush()
                self.assertEqual(process.wait(timeout=10),0,process.stderr.read())
                return result
            finally:
                if process.poll() is None:
                    process.kill();process.wait(timeout=5)
                thread.join(timeout=5)

    def test_worker_wheel_timer_signed_meet_stale_leave_and_cold_recall(self):
        f=self.fixture
        task=self.child("setup")["goal"]
        self.assertFalse(f.sync({f.actor:f.invite}))
        start,=f.observations()
        old=start["coordination"]["object"].removeprefix("meet:")
        timer=self.child("schedule",goal=task,reference=old)["timer"]
        self.assertFalse(f.sync({f.actor:f.invite}))
        self.child("early",goal=timer["id"],at=timer["at"])
        f.f.now=timer["at"]+1
        self.child("join",goal=timer["id"],reference=old)
        self.child("settle",goal=timer["id"])
        ready=f.sync({f.actor:f.invite})[f.actor]
        with f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],0)
        admit(f.f.service,ready)
        with f.db() as db:
            before=dict(org_attendance._row(db,ready.ticket))
            self.assertEqual(before["state"],"active")
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)
        self.assertEqual(self.child("stale",old=old),dict(refused=True))
        self.assertEqual(len(self.rejected),1)
        self.assertEqual(self.rejected[0][0]["data"]["arguments"],dict(reference=old,intent="leave"))
        with f.db() as db:
            self.assertEqual(dict(org_attendance._row(db,ready.ticket)),before)
        self.child("lookup",goal=timer["id"])
        self.child("settle",goal=timer["id"])
        current=self.child("leave",goal=timer["id"],old=old)["reference"]
        self.assertNotEqual(current,old)
        self.child("settle",goal=timer["id"])
        with f.db() as db:
            row=org_attendance._row(db,ready.ticket)
            self.assertEqual((row["state"],row["stay_out"]),("held",1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_calls").fetchone()[0],1)
        self.child("finish_timer",goal=timer["id"])
        self.child("resume",goal=task)
        actual=[p["data"]["arguments"] for p in f.f.team.sent if p["action"]=="apps"
                and p["data"].get("action")=="call" and p["data"].get("tool")=="attend"]
        self.assertEqual(actual,[dict(reference=old,intent="join"),dict(reference=old,intent="leave"),
                                 dict(reference=current,intent="leave")])
        reads=[p for p in f.f.team.sent if p["action"]=="apps" and p["data"].get("action")=="call"
               and p["data"].get("tool")=="my_visit"]
        self.assertEqual(len(reads),1)
        result=self.child("history",task=task,timer=timer["id"],due=timer["at"],current=current)
        self.assertEqual(result["recalled"],3)
