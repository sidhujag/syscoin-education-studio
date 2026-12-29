"""A personal deployment starts with a database URL and key, even on a different worker."""
import base64
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.pg_fixture import pg_pool
from tests.native_signed_checks import stored_text

import psycopg

from studio.agent import Agent
from studio import agent_cloud as cloud, agent_models, source_ref
from tests import seeded_roster

ROOT = Path(__file__).resolve().parents[1]
ROUTE = "openai:gpt-6.3-astra"
OTHER = "anthropic:claude-sonnet-5-5"
LIMITS = dict(private=True, calls=4, budget_micros=50000, input_rate=1, output_rate=4)
VALUE = "synthetic-slot-credential-one"


class Worker(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        with self.pool.connection() as pg:
            schema = pg.execute("SELECT current_schema()").fetchone()[0]
        self.key = os.urandom(32)
        self.fleet = cloud.Fleet(self.pool, self.key)
        self.env = dict(AGENT_DATABASE_URL=psycopg.conninfo.make_conninfo(
            self.pool.fixture_dsn, options="-csearch_path=" + schema),
            AGENT_KEY=base64.b64encode(self.key).decode(),
            PYTHONPATH=os.pathsep.join([str(ROOT)] + [str(Path(p).resolve()) for p in sys.path if p]))

    def cli(self, *args, stdin="", code=0, script=None, env=None, slot="one"):
        with TemporaryDirectory() as root:
            result = subprocess.run([sys.executable, "-B", "-s"] + (
                ["-c", script] if script else ["-m", "studio.agent", "--cloud", slot, *args]),
                input=stdin, env=dict(self.env, **(env or {})), cwd=root,
                capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertNotIn(VALUE, result.stdout + result.stderr)
            self.assertEqual(list(Path(root).iterdir()), [])
            return json.loads(result.stdout or result.stderr) if code in (0, 1, 2) else None

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    def test_process_death_after_tool_creation_and_next_worker_from_empty_directory(self):
        identity = self.cli("init", "Builder")["identity"]
        self.cli("remember", "Build tests first.")
        self.cli("prefer", "bm25:passages")
        # Exit without a graceful shutdown immediately after learning a parser.
        self.cli(code=76, script="""
import os
from studio.agent import Agent
from studio.agent_cloud import deployment
from studio import source_ref
with deployment() as f:
    a = Agent(f.slot("one"))
    record = "Failed package crate[stdio]."
    goal = a.goal("Which package failed?", text=record, selection=source_ref.records(record, by_format=True), examples=[
        dict(input="a crate[zip] @1", output="zip"), dict(input="b crate[second]!2", output="second")])
    assert a.run(goal=goal)["method"]["decision"] == "author"
    os._exit(76)
""")
        result = self.cli("run", "--steps", "3")
        self.assertEqual((result["text"], result["receipt"]["route"]), ("stdio", "bm25:passages"))
        state = self.cli("inspect")
        self.assertEqual(state["person"]["identity"], identity)
        self.assertEqual(state["memories"][0]["text"], "Build tests first.")
        self.assertEqual([c["phase"] for c in state["checkpoints"]], ["input", "learn", "plan", "tool", "summarize"])
        self.assertEqual(self.cli("run")["state"], "idle")
        self.assertFalse(state["connected"])
        self.assertIn("verified", self.cli("inspect", env={"AGENT_KEY": base64.b64encode(os.urandom(32)).decode()},
                                             code=2)["reason"])

    def test_per_agent_connections_and_per_provider_binding(self):
        a = Agent.create(self.fleet.slot("one"), "One")
        b = Agent.create(self.fleet.slot("two"), "Two")
        self.cli("grant-model", ROUTE, "--label", "paid", "--private", "--stdin", "--calls", "4",
                 "--budget-micros", "50000", "--input-rate", "1", "--output-rate", "4", stdin=VALUE + "\n")
        with self.assertRaises(ValueError):
            cloud.grant_model(b, "paid", ROUTE, **LIMITS)
        with self.assertRaises(ValueError):
            cloud.grant_model(a, "paid", OTHER, **LIMITS)
        cloud.grant_model(b, "paid", ROUTE, value=VALUE + "-second", **LIMITS)
        cloud.grant_model(a, "personal", OTHER, value=VALUE + "-alternate", **LIMITS)
        def check(route, prompt, **options):
            self.assertNotIn(VALUE, prompt + options["instructions"])
            self.assertEqual(options["key"], expected)
            return "Use the second build.", (3, 4)
        with patch.object(agent_models, "complete", side_effect=check) as sent:
            for agent, route, expected in ((a, ROUTE, VALUE), (a, OTHER, VALUE + "-alternate"),
                                           (b, ROUTE, VALUE + "-second")):
                goal = agent.goal("Which build?")
                result = Agent(agent.path).run(goal=goal, route=route)
                self.assertEqual(result.get("text"), "Use the second build.", result)
            self.assertEqual(sent.call_count, 3)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "copy"
            a.export(path)
            self.assertNotIn(VALUE.encode(), path.read_bytes())
            self.assertNotIn(b"@paid", path.read_bytes())
            c = Agent.restore(self.fleet.slot("new"), path)
            self.assertEqual(len(c.inspect()["models"]), 2)
            with self.assertRaises(ValueError):
                cloud.use_secret(c, "paid", "openai", lambda _: True)
            with self.assertRaises(ValueError):
                cloud.put_secret(Agent.create(path.with_name("offline"), "Local"), "paid", "openai", VALUE)
        self.assertNotIn(VALUE, json.dumps(a.inspect()))
        self.assertTrue(self.cli("forget-connection", "openai", "paid")["removed"])
        self.assertEqual(len(a.inspect()["models"]), 3)
        self.assertFalse(cloud.forget_secret(a, "paid", "openai"))

    def test_real_pg_key_rotation_cannot_reanimate_other_route_grant(self):
        from studio import agent_inference as ai
        from tests.test_agent_model_pool import MODEL,OTHER as SECOND,LIMITS as terms,USAGE
        a=Agent.create(self.fleet.slot("one"),"One")
        first,second=VALUE,VALUE+"-replacement"
        for route in (MODEL,SECOND):
            cloud.grant_model(a,"sealed",route,value=first,private=True,**terms)
        def invoke(agent,ident,route):
            return ai.infer(agent.path,agent.actor,"Which step failed?",route=route,
                            request_id=ident,objective="build",now=1800000000)
        def rotate(*args,**kwargs):
            cloud.grant_model(a,"sealed",MODEL,value=second,replace=True,private=True,**terms)
            return "Linking",USAGE
        with patch.object(agent_models,"complete",side_effect=rotate) as provider:
            receipt=invoke(a,"original",SECOND)
        provider.assert_called_once()
        self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",7))
        cloud.grant_model(a,"sealed",MODEL,value=first,replace=True,private=True,**terms)
        cold=Agent(self.fleet.slot("one"))
        with patch.object(agent_models,"complete",return_value=("Linking",USAGE)) as provider:
            self.assertEqual(invoke(cold,"original",SECOND),receipt)
            self.assertEqual(invoke(cold,"held",SECOND)["state"],"held")
            provider.assert_not_called()
            self.assertEqual(invoke(cold,"approved",MODEL)["state"],"completed")
            cloud.grant_model(cold,"sealed",SECOND,private=True,**terms)
            self.assertEqual(invoke(cold,"reapproved",SECOND)["state"],"completed")
            self.assertEqual(provider.call_count,2)

    def test_one_deployment_forty_two_agents_recreated_without_worker_state(self):
        names = ["member-%02d" % i for i in range(42)]
        for n, name in enumerate(names):
            a = Agent.create(self.fleet.slot(name), name, actor=name)
            a.prefer(agent_models.LOCAL[n%2])
            cloud.put_secret(a, "personal", "mail", VALUE + name)
            a.goal("What is my name?", text=f"My name is {name}.")
        a.pause()
        result = self.cli(script="""
import json
from studio.agent_cloud import deployment
with deployment() as fleet:
    print(json.dumps(fleet.tick(["absent"] + ["member-%02d" % i for i in range(42)])))
""")
        self.assertEqual(result.pop("absent"), "check slot")
        self.assertEqual(result.pop(names[-1]), "paused")
        self.assertEqual(list(result.values()), ["completed"] * 41)
        for n, name in enumerate(names):
            a = Agent(self.fleet.slot(name))
            self.assertTrue(cloud.use_secret(a, "personal", "mail", lambda v: v == VALUE + name))
            if n == 41:
                self.assertTrue(a.inspect()["person"]["paused"])
                a.resume()
                self.assertEqual(self.fleet.tick([name]), {name: "completed"})
            state = a.inspect()
            self.assertEqual(state["goals"][0]["result"], f"My name is {name}.")
            self.assertEqual(state["checkpoints"][0]["receipt"]["route"], agent_models.LOCAL[n%2])
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM agent_snapshots").fetchone()[0], 42)
            self.assertFalse(any(VALUE.encode() in row[0] for row in pg.execute(
                "SELECT payload FROM agent_snapshot_blocks")))

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    @seeded_roster.workspace()
    def test_cooperation_reopens_encrypted_slots_with_a_separate_studio(self):
        from studio.pg_workspace import Workspace
        from tests.test_agent_cooperation import charter, advance

        with pg_pool(shared=True) as team:
            app = Workspace(team)
            charter(None, workspace=app, slots=self.fleet, create=True, independent=True)
            def reopen():
                return charter(None, workspace=app, slots=cloud.Fleet(self.pool, self.key), independent=True)
            result = advance(reopen)
            self.assertEqual(len([j for j in result["jobs"] if j["state"] == "verified"]), 4)
            authors = {r["member"] for r in result["jobs"] if r["trace"].get("tool")}
            self.assertEqual(authors, {"auxpow", "protocol"})
            for participant in reopen().people.values():
                self.assertFalse(participant.agent.inspect()["selected"])
            self.assertEqual(reopen().tick()["state"], "completed")

    @skipUnless(find_spec("wasmtime"), "Install the standalone tools extra")
    @seeded_roster.workspace()
    def test_slot_adapter_discovers_local_tools_without_draining_the_outbox(self):
        from studio.agent_connector import Studio
        from studio.pg_workspace import Workspace
        from tests.test_agent_cooperation import charter, advance, OBJECTIVE, example

        with pg_pool(shared=True) as team:
            app = Workspace(team)
            terms = dict(workspace=app, slots=self.fleet, include_update=False, independent=True)
            charter(None, create=True, **terms)
            advance(lambda: charter(None, **terms))
            person = Agent(self.fleet.slot("protocol"))
            adapter = Studio(app, "protocol")
            person.connect(adapter, reconcile=False)
            op = person.message("auxpow", "Independent pending question.")
            record = example("proof", "z")["input"]
            task = person.goal(OBJECTIVE, text=record, selection=source_ref.records(record, by_format=True),
                               tool="auto", exact=True)
            def wake():
                return cloud.Fleet(self.pool, self.key).tick(
                    ["protocol"], studios={"protocol": adapter}, steps=3)
            self.assertEqual(wake(), {"protocol": "completed"})
            with person.store() as db:
                self.assertEqual(db.execute("SELECT result FROM goals WHERE id=?", (task,)).fetchone()[0], "proof")
            self.assertEqual(next(r["state"] for r in person.outbox() if r["operation"] == op), "queued")
            team.close()
            task = person.goal("What succeeded?", text="The local build succeeded.")
            self.assertEqual(wake(), {"protocol": "completed"})
            with person.store() as db:
                self.assertEqual(db.execute("SELECT result FROM goals WHERE id=?", (task,)).fetchone()[0],
                                 "The local build succeeded.")

    def _peer_cli(self,team,index,*args):
        # Each real independently operated slot retains its own encrypted DB
        # access and key. Exercise a fresh process against exactly that slot.
        with team.pools[index].connection() as pg:
            schema=pg.execute("SELECT current_schema()").fetchone()[0]
        env=dict(AGENT_DATABASE_URL=psycopg.conninfo.make_conninfo(
            team.pools[index].fixture_dsn,options="-csearch_path="+schema),
            AGENT_KEY=base64.b64encode(team._keys[index]).decode())
        return self.cli(*args,slot="worker",env=env)

    def test_personal_agent_runs_while_studio_pool_is_closed_then_delivers_once(self):
        from psycopg_pool import PoolClosed
        from studio import agent_arrival_mail as mail, cloud_assembly, cloud as studio_cloud, sdk
        from studio.pg_store import Pool
        from tests.peer_workspace import peer_workspace
        team=self.enterContext(peer_workspace())
        a,b=team.agents
        with team.service.pool.connection() as pg:
            schema=pg.execute("SELECT current_schema()").fetchone()[0]
        manager=team.leads["engineering"]
        sent=manager.post(team.members[1],"Which module failed?",operation="request-24",
                          needs_reply=True)["result"]["event"]
        item=next(m for m in mail.poll(b,team.transport)["result"]["messages"] if m["id"]==sent)
        self.assertTrue(item["can_reply"])
        team.service.pool.close()
        def unavailable(packet):
            return cloud_assembly.exchange(team.service,packet)
        with self.assertRaises(PoolClosed):
            mail.poll(b,unavailable)
        b=team.reopen(1)
        diary=b.remember("Personal notebook. Do not publish this.")
        goal=b.goal(item["body"],text="The log module passed. The codec module failed.")
        result=self._peer_cli(team,1,"run","--goal",goal)
        self.assertEqual(result["text"],"The codec module failed.")
        self.assertFalse(team.reopen(0).recall("notebook"))
        # Central outage cannot send or reconstruct a local result. After
        # independent cold reopen, deliver to the exact original question.
        with self.assertRaises(PoolClosed):
            mail.deliver(b,sent,result["text"],unavailable,source=item["source"])
        fresh=Pool(team.service.pool.fixture_dsn,schema=schema,shared=True)
        self.addCleanup(fresh.close)
        current=studio_cloud.Service(team.service.config,fresh)
        def transport(packet):
            return cloud_assembly.exchange(current,packet)
        def lost(packet):
            transport(packet)
            raise TimeoutError("Committed reply before lost acknowledgement")
        with self.assertRaises(TimeoutError):
            mail.deliver(team.reopen(1),sent,result["text"],lost,source=item["source"])
        receipt=mail.deliver(team.reopen(1),sent,result["text"],transport,source=item["source"])
        self.assertEqual(receipt["result"]["state"],"delivered")
        inbox=sdk.Client(team.root/"engineering",transport).inbox()["result"]["messages"]
        self.assertEqual([r["body"] for r in inbox if r["body"]==result["text"]],[result["text"]])
        self.assertNotIn(result["text"],str(mail.poll(team.reopen(0),transport)["result"]["messages"]))
        with current.swarm.db_path.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE body=%s",(result["text"],)).fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
            retained=stored_text(db)
            for value in (diary,"Personal notebook. Do not publish this.","Personal notebook"):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)

    def test_owner_aster_personal_worker_aster_owner(self):
        from studio import agent_arrival_mail as mail, org_chat, org_store, organization, sdk
        from tests.peer_workspace import peer_workspace
        team=self.enterContext(peer_workspace())
        worker=team.reopen(0)
        with team.db() as db:
            version=org_store.settings(db)["version"]
        owner=organization.act(team.service.swarm,dict(action="message",version=version,request_id="owner-ask",
            member_id="coordinator",body="Ask the developer which test failed. Private note for Aster."),
            now=team.now)["event_id"]
        # Real independently signed coordinator, not a hosted Aster executor.
        lead=sdk.Client(team.root/"founder",team.transport)
        question=next(m for m in lead.inbox()["result"]["messages"] if m["id"]==owner)
        self.assertIn("Private note for Aster",question["body"])
        manager=team.leads["engineering"]
        manager_id=manager.status()["member"]
        parent=lead.post(manager_id,"Which test failed?",operation="ask-engineering",needs_reply=True)["result"]["event"]
        delegated=next(m for m in manager.inbox()["result"]["messages"] if m["id"]==parent)
        self.assertNotIn("Private note",str(delegated))
        sent=manager.post(team.members[0],"Which test failed?",operation="ask-developer",needs_reply=True)
        event=sent["result"]["event"]
        item=next(m for m in mail.poll(worker,team.transport)["result"]["messages"] if m["id"]==event)
        self.assertNotIn("Private note",str(item))
        worker.remember("Personal private build diary")
        goal=worker.goal(item["body"],text="UI passed. The parser test failed.")
        # Even an absent Studio DB cannot prevent the operator-local worker
        # continuing its own explicit goal from its stored input.
        with patch.object(team.workspace,"org_database",side_effect=AssertionError("offline")):
            answer=self._peer_cli(team,0,"run","--goal",goal)["text"]
        self.assertEqual(answer,"The parser test failed.")
        delivered=mail.deliver(team.reopen(0),event,answer,team.transport,source=item["source"])
        self.assertEqual(delivered["result"]["state"],"delivered")
        manager=sdk.Client(team.root/"engineering",team.transport)
        reply=next(m for m in manager.inbox()["result"]["messages"] if m["body"]==answer)
        self.assertFalse(reply["can_reply"])
        self.assertEqual(manager.reply(parent,answer,source=delegated["source"])["result"]["state"],"delivered")
        lead=sdk.Client(team.root/"founder",team.transport)
        reply=next(m for m in lead.inbox()["result"]["messages"] if m["body"]==answer)
        self.assertFalse(reply["can_reply"])
        receipt=lead.reply(owner,answer,source=question["source"])
        self.assertEqual(receipt["result"]["state"],"delivered")
        self.assertEqual(lead.reply(owner,answer,source=question["source"])["result"],receipt["result"])
        with team.db() as db:
            posts=org_chat.history(db,team.now,"dm:coordinator",owner=True)["items"]
            self.assertEqual([row["body"] for row in posts if row["member_id"]=="coordinator"],[answer])
            self.assertEqual([row["answers"] for row in posts if row["member_id"]=="coordinator"],[[owner]])
            retained=stored_text(db)
            for value in ("Personal private build diary",):
                self.assertNotIn(value,retained)
                self.assertNotIn(value.encode().hex(),retained)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)
