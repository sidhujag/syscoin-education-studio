"""The signed Knowledge App and an independent worker share one skill protocol."""
import json
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_peer_tools, agent_release, agent_skill, agent_wasm
from studio import agent_inference, agent_models, agent_studio_turn, agent_tools, cloud_apps, model as model_contract
from studio.agent import Agent
from studio import app_knowledge as app, app_mcp, org_apps, org_peer_resources, org_peers
from studio.agent_store import digest
from tests import peer_reviews, test_agent_export
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import NativeMemoryFixture, actual_functions
from tests.test_agent_peer_tools import echo


def skill(*references):
    return agent_skill.compose(name="Check a label", purpose="Compare the build labels.",
                               instructions="Repeat the label and compare it with the original.",
                               references=references)


def source_tool():
    return dict(name="Return a label", purpose="Preserve capitalization.", abi=agent_peer_tools.TOOL_ABI,
                runtime="Python 3", source="def preserve(label):\n    return label",
                contract=dict(input="A release label", output="The original label"))


WORKED = [dict(c, observed=c["output"]) for c in peer_reviews.COPY]


class WorkerExport(TestCase):
    def test_exported_worker_can_compose_without_host_or_runner(self):
        worker = setup_fixture(self, test_agent_export.Export())
        worker.command(sys.executable, "-B", "-c", """
import sys
from unittest.mock import patch
from studio import sdk, agent_skill, agent_peer_tools, agent_peer_review, agent_release, agent_wasm
with patch.object(agent_wasm, "run", side_effect=AssertionError("Reading guidance cannot invoke a guest")):
    key = agent_release.release_key(12, 3)
    item = agent_skill.compose(name="Check", purpose="Compare labels.", instructions="Repeat the label.", references=[key])
    assert agent_peer_tools.validate(item)["references"] == [key]
    try:
        agent_peer_tools.run(None, "reader", item, "abc", objective="Labels", request_id="read", now=1)
    except ValueError:
        pass
    else:
        raise AssertionError("Instructions should never be executed.")
assert hasattr(sdk.agent_resources.Client, "publish_skill")
assert hasattr(sdk.agent_resources.Client, "publish_tool")
assert "wasmtime" not in sys.modules
assert not any(m.startswith(("studio.org_", "studio.cloud")) for m in sys.modules)
""")


class SignedSkills(TestCase):
    def setUp(self):
        from tests import test_app_knowledge, test_peer_records
        self.f = setup_fixture(self, test_app_knowledge.Knowledge())
        self.http_error = test_peer_records.HTTPStatusError
        self.recipe = test_peer_records.recipe(self.f.target)

    def test_signed_schema_distinguishes_a_skill_from_a_tool_and_a_plain_note(self):
        f = self.f
        f.w.service.apps = f.w.service.swarm.org_apps = org_apps.Hub(native=(app.APP,))
        client = agent_apps.Client(f.w.reopen(0), f.w.transport)
        profile, = client.catalog("skills")["items"]
        choices = {t["name"]: t for t in client.tools(profile, "skill")["items"]}
        self.assertEqual(choices["acquire_tool"]["title"], "Retrieve a tool or skill")
        detail = client.describe(profile, choices["publish_method"])
        self.assertEqual(detail["title"], "Submit a tool or skill")
        fields = detail["inputSchema"]["properties"]["item"]["properties"]
        primitive, source, candidate = fields["artifact"]["oneOf"]
        self.assertEqual(primitive["properties"]["abi"]["const"], agent_wasm.ABI)
        self.assertEqual(source["properties"]["abi"]["const"], agent_peer_tools.TOOL_ABI)
        self.assertEqual(set(source["required"]), set(source_tool()))
        self.assertEqual(candidate["properties"]["abi"]["const"], agent_skill.ABI)
        self.assertEqual(set(candidate["required"]), set(skill()))
        references = candidate["properties"]["references"]
        self.assertTrue(references["uniqueItems"])
        self.assertEqual(references["items"]["pattern"], agent_release.KEY_PATTERN)
        item = dict(self.recipe, format="tool", artifact=skill())
        args = dict(grant=f.grants[0], item=item)
        app_mcp._validate(detail, args)
        for artifact in (source_tool(), skill("peer:12:2", "peer:24:1")):
            app_mcp._validate(detail, dict(args, item=dict(item, artifact=artifact)))
        for kind in agent_wasm.TYPES:
            app_mcp._validate(detail, dict(args, item=dict(item, artifact=echo(kind))))
        malformed = [dict(skill(), abi="studio.skill.v2"), dict(skill(), source="code"),
                     dict(skill(), instructions=""), dict(skill(), instructions="x" * (agent_skill.MAX_INSTRUCTIONS+1)),
                     dict(skill(), contract=dict(input="integer", output="integer")),
                     dict(skill(), steps=[]), dict(source_tool(), runtime="x"*81),
                     dict(source_tool(), source="x"*(agent_wasm.LIMITS["source_bytes"]+1)),
                     dict(source_tool(), contract=dict(input="label")), dict(source_tool(), grant=f.grants[0])]
        for refs in (["peer:12:1"]*2, ["tool:12"], ["peer:01:1"], ["peer:1:0"], ["skill:1"],
                     ["skill:24:1"], ["wasm:" + "a"*32 + ":3"], ["wasm:" + "A"*32 + ":1"],
                     [dict(id=1, version=1, fingerprint="a"*64)]):
            malformed.append(dict(skill(), references=refs))
        invalid = [dict(item, artifact=a) for a in malformed]
        invalid.extend([dict(self.recipe, format="tool"), dict(self.recipe, artifact=skill())])
        with patch.object(org_peers.Board, "add", side_effect=AssertionError("Invalid submission")) as add:
            for bad in invalid:
                rejected = dict(args, item=bad)
                self.assertRaises(app_mcp.Rejected, app_mcp._validate, detail, rejected)
                self.assertRaises((ValueError, self.http_error), client.call, profile, detail, rejected,
                                  request_id=agent_apps.request_id())
            add.assert_not_called()

    def test_signed_guidance_needs_review_and_is_never_executed_on_read(self):
        from tests.test_peer_records import evidence
        f = self.f
        artifact = skill()
        item = dict(self.recipe, format="tool", artifact=artifact)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Instructions are data")):
            submitted = f.invoke(0, "publish_method", grant=f.grants[0], item=item)
            target = submitted["data"]["id"]
            key = f"tool:{target}"
            self.assertEqual(submitted["data"]["state"], "pending")
            self.assertIn(f"Skill #{target}", submitted["summary"])
            self.assertFalse(f.invoke(1, "search", query=key)["data"]["tools"])
            with f.w.db(write=True) as db:
                peer_reviews.review(db, f.w.now, target, WORKED)
            row, = f.invoke(1, "search", query=key)["data"]["tools"]
            self.assertEqual(row["key"], key)
            self.assertNotIn(artifact["instructions"], str(row))
            with f.w.db() as db:
                events = org_peer_resources.overview(db, None, f.w.now)["events"]
            self.assertEqual([e["summary"] for e in events if e["resource"] == "tools"],
                             ["Read 1 description in Tools & skills.", "Read 0 descriptions in Tools & skills."])
            release = row["release"]
            self.assertEqual(release, f"peer:{target}:1")
            result = f.invoke(1, "acquire_tool", grant=f.grants[1], target=release, purpose="Check this label.")
            self.assertIn("skill", result["summary"])
            self.assertTrue(result["data"]["record"]["skill"])
            self.assertEqual(result["data"]["artifact"], artifact)
            selected = result["data"]
            f.b.publish(evidence(target, "pass", "two labels"), grant=f.grants[1], operation="checked")
            self.assertNotEqual(f.b.fetch(target, grant=f.grants[1])["validation"], selected["validation"])
            self.assertEqual(f.b.fetch(release, grant=f.grants[1])["artifact"], artifact)
            self.assertRaises(self.http_error, f.b.fetch, release, grant=f.grants[0])
            self.assertRaises(self.http_error, f.invoke, 1, "acquire_tool", grant=f.grants[1],
                              target=f"peer:{target}:2", purpose="Check a different revision.")

    def test_lost_submission_recovers_one_exact_record_on_the_same_signed_path(self):
        f = self.f
        artifact = skill()
        item = dict(self.recipe, format="tool", artifact=artifact, title=artifact["name"], body=artifact["purpose"])
        operation = agent_apps.request_id()
        args = dict(item=item, grant=f.grants[0])
        before = f.count("org_peer_entries")
        self.assertRaises(TimeoutError, f.invoke, 0, "publish_method", operation, lose=True, **args)
        proof = dict(operation=operation, checksum=digest(dict(action="publish", operation=operation, **args)))
        pending = f.invoke(0, "method_receipt", **proof)["data"]["result"]
        self.assertEqual(pending["state"], "pending")
        options = dict(grant=f.grants[0], operation=operation, source=item["source"])
        self.assertEqual(f.a.publish_skill(f.target, artifact, **options), pending)
        self.assertRaises(ValueError, f.a.publish_skill, f.target, dict(artifact, instructions="Changed."), **options)
        self.assertEqual(f.count("org_peer_entries"), before + 1)

    def test_note_review_and_release_keep_numeric_contribution_references(self):
        f = self.f
        ga, gb = f.grants
        note = f.a.publish(dict(self.recipe, format="note"), grant=ga, operation="share-note")["id"]
        source = source_tool()
        entry = f.a.publish_tool(f.target, source, source="Label guide", grant=ga, operation="share-tool")["id"]
        reviewer = f.w.leads["engineering"].work
        page = reviewer.sync()
        card = next(r for r in page["records"] if r["id"] == entry)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection only")):
            self.assertNotIn("artifact", f.b.fetch(note, grant=gb))
            self.assertEqual(reviewer.review_source(card, grant=page["grant"])["artifact"], source)
            with f.w.db(write=True) as db:
                peer_reviews.review(db, f.w.now, entry, WORKED)
            release = agent_release.release_key(entry, 1)
            self.assertEqual(f.b.fetch(release, grant=gb)["artifact"], source)
        with f.w.db() as db:
            uses = db.execute("SELECT reference FROM org_peer_use WHERE resource='tools' ORDER BY id")
            self.assertEqual([row[0] for row in uses], [note, entry, entry])

    def test_signed_generic_source_and_referenced_skill_are_only_read_on_explicit_selection(self):
        f = self.f
        ga, gb = f.grants
        source = source_tool()
        item = dict(self.recipe, format="tool", artifact=source, title=source["name"], body=source["purpose"])
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection only")):
            operation = agent_apps.request_id()
            submitted = f.invoke(0, "publish_method", operation, grant=ga, item=item)
            self.assertEqual(submitted["data"]["state"], "pending")
            self.assertEqual(f.a.publish_tool(f.target, source, source=item["source"], grant=ga,
                                              operation=operation), submitted["data"])
            target = submitted["data"]["id"]
            with f.w.db(write=True) as db:
                peer_reviews.review(db, f.w.now, target, WORKED)
            row, = f.invoke(1, "search", query=f"tool:{target}")["data"]["tools"]
            self.assertNotIn(source["source"], str(row))
            release = row["release"]
            selected = f.invoke(1, "acquire_tool", grant=gb, target=release, purpose="Compare labels.")["data"]
            self.assertEqual(selected["artifact"], source)
            self.assertEqual(selected["record"]["release"], release)
            self.assertEqual(f.b.fetch(target, grant=gb, version=1), selected)
            self.assertRaises(self.http_error, f.b.fetch, target, grant=gb, version=2)
            self.assertRaises(ValueError, agent_peer_tools.run, None, "reader", source, "abc",
                              objective="Labels", request_id="read", now=1)

            linked = skill(release)
            shared = f.invoke(0, "publish_method", grant=ga, item=dict(item, artifact=linked))["data"]
            self.assertEqual(shared["state"], "pending")
            work = f.w.leads["engineering"].work
            page = work.sync()
            card = next(r for r in page["records"] if r["id"] == shared["id"])
            self.assertTrue(card["review"]["skill"])
            self.assertEqual(work.review_source(card, grant=page["grant"])["artifact"], linked)
            with f.w.db(write=True) as db:
                peer_reviews.review(db, f.w.now, shared["id"], WORKED)
            skill_key = agent_release.release_key(shared["id"], 1)
            with patch.object(org_peers.Board, "fetch", autospec=True, side_effect=org_peers.Board.fetch) as fetch:
                fetched = f.invoke(1, "acquire_tool", grant=gb, target=skill_key, purpose="Read the instructions.")
                self.assertEqual(fetched["data"]["artifact"], linked)
                self.assertEqual([call.args[1] for call in fetch.call_args_list], [shared["id"]])
            with patch.object(work, "publish", side_effect=AssertionError("Validate before sending")):
                self.assertRaises(ValueError, work.publish_skill, f.target, dict(linked, private=True),
                                  source="Build guide", grant=page["grant"], operation="bad")
            f.a.withdraw(target, grant=ga, operation="retire")
            self.assertRaises(self.http_error, f.b.fetch, skill_key, grant=gb)
            self.assertRaises(self.http_error, f.invoke, 1, "acquire_tool", grant=gb, target=skill_key,
                              purpose="Recheck the instructions.")

    def test_replaced_and_withdrawn_skills_cannot_be_reopened_even_when_all_tools_are_current(self):
        f = self.f
        ga, gb = f.grants
        tool = f.publish(dict(self.recipe, format="tool", artifact=echo()))["id"]
        release = f.a.fetch(tool, grant=ga)["record"]["release"]

        def approve(artifact, operation, replaces=None):
            result = f.a.publish_skill(f.target, artifact, source="Build guide", grant=ga,
                                       operation=operation, replaces=replaces)
            with f.w.db(write=True) as db:
                peer_reviews.review(db, f.w.now, result["id"], WORKED)
            return f.b.fetch(result["id"], grant=gb)["record"]

        for kind, first in (("guidance", skill()), ("linked", skill(release))):
            with self.subTest(kind=kind), patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection only")):
                old = approve(first, kind)
                second = dict(first, instructions="Quote the label.")
                current = approve(second, kind+"-update", old["id"])
                self.assertRaises(self.http_error, f.b.fetch, old["release"], grant=gb)
                self.assertEqual(current["version"], 2)
                self.assertRaises(self.http_error, f.b.fetch, current["id"], version=1, grant=gb)
                result = f.invoke(1, "acquire_tool", grant=gb, target=current["release"], purpose="Compare versions.")
                self.assertEqual(result["data"]["artifact"], second)
                f.a.withdraw(current["id"], grant=ga, operation=kind+"-retire")
                self.assertRaises(self.http_error, f.b.fetch, current["release"], grant=gb)
                self.assertEqual(f.b.fetch(release, grant=gb)["artifact"], echo())


class NativeAcquisition(TestCase):
    def setUp(self):
        from tests.peer_workspace import PeerWorkspace, _ORIGIN
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",_ORIGIN,create=True))
        from tests import test_app_knowledge, test_peer_records
        f=self.f=setup_fixture(self,test_app_knowledge.Knowledge())
        self.http_error=test_peer_records.HTTPStatusError
        self.recipe=test_peer_records.recipe(f.target)
        self.agent=f.w.reopen(1)
        f.w.service.apps=f.w.service.swarm.org_apps=org_apps.Hub(native=(app.APP,))
        self.enterContext(patch.object(cloud_apps,"time",SimpleNamespace(time=lambda:f.w.now)))
        self.enterContext(patch.object(agent_wasm,"run",side_effect=AssertionError("Reading is not execution")))
        self.calls=[]
        self.lost=False
        def wire(packet):
            self.calls.append(packet)
            reply=f.w.transport(packet)
            if (self.lost and packet["action"]=="apps" and packet["data"].get("action")=="call"
                    and packet["data"]["tool"]=="acquire_tool"):
                self.lost=False
                raise TimeoutError("Original signed acquisition was committed")
            return reply
        wire.studio_origin=_ORIGIN
        self.wire=wire
        self.enterContext(patch.object(agent_studio_turn,"transport",return_value=wire))

    def approve(self,artifact,operation):
        f=self.f
        item=dict(self.recipe,format="tool",artifact=artifact,title=artifact["name"],body=artifact["purpose"])
        submitted=f.invoke(0,"publish_method",operation,grant=f.grants[0],item=item)["data"]
        self.assertEqual(submitted["state"],"pending")
        with f.w.db(write=True) as db:
            peer_reviews.review(db,f.w.now,submitted["id"],WORKED)
        return f"peer:{submitted['id']}:1"

    def uses(self):
        with self.f.w.db() as db:
            return db.execute("SELECT count(*) FROM org_peer_use WHERE resource='tools'").fetchone()[0]

    def no_install(self):
        with self.agent.store() as db:
            self.assertFalse(agent_tools.discover(db,self.agent.actor))
            self.assertFalse(agent_peer_tools._installed(db))

    def test_exact_explicit_acquisition_current_grant_dependencies_loss_and_no_install(self):
        source=source_tool()
        release=self.approve(source,"native-checked-source")
        guidance=skill(release)
        linked=self.approve(guidance,"native-checked-skill")
        with self.agent.store() as db:
            placed=agent_studio_turn.scope(db)
        self.assertTrue(placed)
        config=dict(studio_scope=placed,studio_actions=["apps"],steps=51)
        reader=agent_studio_turn.NativeReader(self.agent,self.wire,config,current=lambda _db:True,
            observer=lambda:True,ticket="native-acquisition-current",snapshot=None)
        self.addCleanup(reader.close)
        def perform(kind,call_id,predicate=lambda _p:True,selection=None):
            key,=[key for key,p in reader._menu().items() if p["studio"]==kind and predicate(p)]
            result=reader.choose(key,call_id,selection)
            self.assertEqual(result["state"],"read",str(result))
            reader.finish_delivery(call_id,True)
            self.assertEqual((result["observations"][-1]["source"],result["observations"][-1]["audience"]),
                             ("studio_tool","agent_private"))
            return result["observations"][-1]["result"]
        perform("catalog","catalog")
        page=perform("tools","tools",lambda p:p["app"]["id"]==app.APP.id)
        items=list(page["items"])
        while page.get("next"):
            cursor=page["next"]
            page=perform("tools",f"tools-{cursor}",lambda p:p.get("cursor")==cursor)
            items.extend(page["items"])
        desc,=[t for t in items if t["name"]=="acquire_tool"]
        self.assertEqual(desc["effect"],"read")
        self.assertTrue(desc["protocol"]["operation"] and desc["source_check"])
        self.assertFalse(any(p.get("tool",{}).get("name")=="publish_method" for p in reader._menu().values()))
        perform("describe","search-contract",lambda p:p["tool"]["name"]=="search")
        perform("describe","board-contract",lambda p:p["tool"]["name"]=="opportunities")
        perform("describe","acquire-contract",lambda p:p["tool"]["name"]=="acquire_tool")
        found=perform("call","search-source",lambda p:p["tool"]["name"]=="search",{"query":release})
        self.assertEqual(found["data"]["tools"][0]["release"],release)
        self.assertNotIn(source["source"],str(found))
        grant=perform("call","board",lambda p:p["tool"]["name"]=="opportunities")["data"]["grant"]
        self.assertEqual(grant,self.f.grants[1])
        # This bounded live visit is spent after the original discovery reads.
        self.assertEqual(len(reader.records),reader.limit)
        self.assertEqual(reader._menu(),{})
        reader.close()
        # A distinct approved fixture visit starts fresh discovery and retains
        # the same exact actor, current grant and finite native read allowance.
        reader=agent_studio_turn.NativeReader(self.agent,self.wire,config,current=lambda _db:True,
            observer=lambda:True,ticket="native-acquisition-next",snapshot=None)
        self.addCleanup(reader.close)
        perform("catalog","next-catalog")
        page=perform("tools","next-tools",lambda p:p["app"]["id"]==app.APP.id)
        while not any(item["name"]=="acquire_tool" for item in page["items"]) and page.get("next"):
            cursor=page["next"]
            page=perform("tools",f"next-tools-{cursor}",lambda p:p.get("cursor")==cursor)
        perform("describe","next-acquisition",lambda p:p["tool"]["name"]=="acquire_tool")
        before=self.uses()
        args=dict(grant=grant,target=release,purpose="Inspect the approved source.")
        acquired=perform("call","acquire",lambda p:p["tool"]["name"]=="acquire_tool",args)
        self.assertEqual(acquired["data"]["artifact"],source)
        self.assertEqual(acquired["data"]["record"]["release"],release)
        self.assertIsInstance(acquired["source_stamp"],str)
        self.assertEqual(self.uses(),before+1)
        second=perform("call","acquire-skill",lambda p:p["tool"]["name"]=="acquire_tool",
                       dict(grant=grant,target=linked,purpose="Read the linked instructions."))
        self.assertEqual(second["data"]["artifact"],guidance)
        self.assertEqual(second["data"]["record"]["release"],linked)
        self.assertEqual(self.uses(),before+2)
        rec=[r for r in reader.records if r["call_id"] in ("acquire","acquire-skill")]
        agent_studio_turn.recheck(self.agent,rec,current=reader.current)
        self.assertEqual(self.uses(),before+2)
        # Explicit incorrect grant and version remain signed server denials.
        app_profile=rec[0]["plan"]["app"]
        client=agent_apps.Client(self.agent,self.wire)
        contract=client.describe(app_profile,desc,source_check=True)
        # This native contract previously expressed a disjoint integer/string
        # union as oneOf. Preserve full server acceptance exactly; the existing
        # native model validator already supports anyOf.
        prior=json.loads(json.dumps(contract))
        target=prior["inputSchema"]["properties"]["target"]
        target["oneOf"]=target.pop("anyOf")
        for value in (int(release.split(":")[1]),release,True,{},[],None,0,-1,1.5,"", "peer:0:1","peer:1:0"):
            option=dict(args,target=value)
            outcomes=[]
            for shape in (prior,contract):
                try:
                    app_mcp._validate(shape,option)
                    outcomes.append(True)
                except app_mcp.Rejected:
                    outcomes.append(False)
            self.assertEqual(outcomes[0],outcomes[1],repr(value))
        self.assertFalse(model_contract._matches(args,prior["inputSchema"]))
        self.assertTrue(model_contract._matches(args,contract["inputSchema"]))
        for bad in (dict(args,grant="0"*64),dict(args,target=release[:-1]+"2")):
            with self.assertRaises((self.http_error,ValueError)):
                client.call(app_profile,contract,bad,request_id=agent_apps.request_id(),source_check=True)
        self.assertEqual(self.uses(),before+2)
        self.lost=True
        old=perform("call","lost",lambda p:p["tool"]["name"]=="acquire_tool",
                    dict(args,purpose="A separate explicit read with a lost reply."))
        self.assertEqual(old["state"],"confirmed_status_only")
        self.assertNotIn("data",old)
        self.assertEqual(self.uses(),before+3)
        self.assertEqual(len([p for p in self.calls if p["action"]=="apps" and
                             p["data"].get("action")=="call" and p["data"].get("tool")=="acquire_tool" and
                             p["data"].get("arguments",{}).get("purpose")=="A separate explicit read with a lost reply."]),1)
        self.no_install()
        # Withdrawal of the exact dependency also retires the linked skill.
        self.f.a.withdraw(int(release.split(":")[1]),grant=self.f.grants[0],operation="withdraw-native-source")
        for record in rec:
            with self.assertRaises((self.http_error,ValueError,OSError)):
                agent_studio_turn.recheck(self.agent,[record],current=reader.current)
        self.assertEqual(self.uses(),before+3)
        self.no_install()

    def test_ordinary_private_worker_selects_and_reads_actual_artifact_next_turn(self):
        artifact=source_tool()
        release=self.approve(artifact,agent_apps.request_id())
        exact_grant=self.f.grants[1]
        route="llama:private-studio"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=route,private=True,calls=30,payer="own")
        self.agent.prefer(route)
        self.agent.continuation(dict(route=route,effort="low",steps=16,budget_micros=0,studio_actions=["apps"]))
        goal=self.agent.goal("Find the approved shared method for preserving capitalization, then inspect it if possible.")
        model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        seen=[]
        def choose(name,operation=None,text=""):
            def run(_route,prompt,**kw):
                data=json.loads(prompt)
                seen.append(data)
                key,=[k for k,v in data["methods"].items() if v["name"]==name and
                      (operation is None or v.get("operation")==operation)]
                return json.dumps(dict(action=key,text=text,next="keep")),(30,8)
            return run
        def pair(decision):
            model.side_effect=decision
            for _ in range(2):
                result=Agent(self.agent.path).run(goal=goal,steps=1)
                self.assertEqual(result["state"],"ready",dict(state=result["state"],reason=result.get("reason")))
        for name,op,text in (
            ("catalog",None,""),("inspect_app",None,""),("inspect_operation","search",""),
            ("search",None,{"query":artifact["name"]}),
            ("inspect_operation","acquire_tool","")):
            pair(choose(name,op,text))
        before=self.uses()
        def acquire(_route,prompt,**kw):
            data=json.loads(prompt)
            key,=[k for k,v in data["methods"].items() if v["name"]=="acquire_tool"]
            contract=data["methods"][key]["contract"]
            selected,=contract["properties"]["grant"]["enum"]
            self.assertEqual(selected,exact_grant)
            self.assertTrue(any(release in str(s.get("studio_observations",[])) for s in seen))
            self.assertFalse(any(exact_grant in str(s) for s in seen))
            self.assertFalse(any(artifact["source"] in str(s) for s in [*seen,data]))
            schema=actual_functions(kw)["work_tool"]
            selection=dict(grant=selected,target=release,purpose="Inspect the selected approved source.")
            args=dict(choice=key,text=selection)
            if "next" in schema["properties"]:
                args["next"]="keep"
            self.assertTrue(model_contract._matches(args,schema))
            self.assertFalse(model_contract._matches(dict(args,text=dict(selection,grant="0"*64)),schema))
            return json.dumps(dict(action=key,text=selection,next="keep")),(30,8)
        pair(acquire)
        def finish(_route,prompt,**kw):
            data=json.loads(prompt)
            last=data["studio_observations"][-1]
            self.assertEqual((last["source"],last["audience"]),("studio_tool","agent_private"))
            self.assertEqual(last["result"]["data"]["artifact"],artifact)
            self.assertEqual(last["result"]["data"]["record"]["release"],release)
            return json.dumps(dict(action="answer",text="I found and inspected the approved implementation.",next="keep")),(30,8)
        model.side_effect=finish
        result=Agent(self.agent.path).run(goal=goal,steps=1)
        self.assertEqual(result["state"],"completed",result)
        self.assertEqual(result["text"],"I found and inspected the approved implementation.")
        self.assertEqual(self.uses(),before+1)
        self.assertEqual(model.call_count,7)
        self.assertEqual(len([p for p in self.calls if p["action"]=="apps" and p["data"].get("tool")=="acquire_tool"
                             and p["data"].get("action")=="call"]),1)
        self.assertFalse(any(p["action"]=="apps" and p["data"].get("tool")=="opportunities" for p in self.calls))
        self.no_install()
        with self.agent.store() as db:
            self.assertNotIn(artifact["source"],str([tuple(r) for r in db.execute("SELECT value,receipt FROM checkpoints WHERE goal=?",(goal,))]))

    def test_grant_descriptor_is_bound_to_current_signed_actor_and_never_outsider(self):
        from studio.app_native import Context
        artifact=source_tool()
        release=self.approve(artifact,agent_apps.request_id())
        def described(client):
            app_profile,=client.catalog(app.APP.id)["items"]
            tool,=[v for v in client.tools(app_profile,"acquire_tool")["items"] if v["name"]=="acquire_tool"]
            self.assertNotIn("inputSchema",tool)
            return app_profile,client.describe(app_profile,tool,source_check=True)
        reader=agent_apps.Client(self.agent,self.wire)
        reader_app,desc=described(reader)
        grant,=desc["inputSchema"]["properties"]["grant"]["enum"]
        self.assertEqual(grant,self.f.grants[1])
        author=agent_apps.Client(self.f.w.reopen(0),self.wire)
        other_app,other=described(author)
        self.assertEqual(other["inputSchema"]["properties"]["grant"]["enum"],[self.f.grants[0]])
        self.assertNotEqual(other["version"],desc["version"])
        args=dict(grant=grant,target=release,purpose="A current private read.")
        before=self.uses()
        with self.assertRaises((self.http_error,ValueError,OSError)):
            author.call(other_app,desc,args,request_id=agent_apps.request_id(),source_check=True)
        with self.assertRaises((self.http_error,ValueError,OSError)):
            author.call(other_app,other,args,request_id=agent_apps.request_id(),source_check=True)
        with self.f.w.db() as db:
            self.assertFalse(any(t.name=="acquire_tool" for t in app.APP.offer(Context(db,self.f.w.now,"owner"))))
            self.assertFalse(list(app.APP.offer(Context(db,self.f.w.now,"human-noaccess"))))
        outsider=Agent.create(self.f.w.root/"not-enrolled","No placement")
        with self.assertRaises(ValueError):
            agent_apps.Client(outsider,self.wire)
        self.f.w.share(True,goal="A different authorized shared goal.")
        current_app,current=described(reader)
        fresh,=current["inputSchema"]["properties"]["grant"]["enum"]
        self.assertNotEqual(fresh,grant)
        self.assertNotEqual(current["version"],desc["version"])
        for old,selection in ((desc,args),(current,args)):
            with self.assertRaises((self.http_error,ValueError,OSError)):
                reader.call(current_app,old,selection,request_id=agent_apps.request_id(),source_check=True)
        self.assertEqual(self.uses(),before)

    def test_large_approved_artifact_keeps_existing_app_limit_and_sdk_transfer(self):
        artifact=dict(source_tool(),source="def preserve(label):\n    return label\n# "+"x"*22500)
        release=self.approve(artifact,"native-oversize-approved")
        client=agent_apps.Client(self.agent,self.wire)
        app_profile,=client.catalog(app.APP.id)["items"]
        item,=[v for v in client.tools(app_profile,"acquire_tool")["items"] if v["name"]=="acquire_tool"]
        contract=client.describe(app_profile,item,source_check=True)
        before=self.uses()
        request=agent_apps.request_id()
        with self.assertRaises((self.http_error,ValueError,OSError)):
            client.call(app_profile,contract,dict(grant=self.f.grants[1],target=release,purpose="Inspect large source."),
                        request_id=request,source_check=True)
        receipt=client.receipt(app_profile,request)
        self.assertEqual(receipt["state"],"not_recorded")
        self.assertNotIn("data",receipt)
        self.assertEqual(self.uses(),before)
        actual=self.f.b.fetch(release,grant=self.f.grants[1],purpose="Explicit transfer of full source.")
        self.assertEqual(actual["artifact"],artifact)
        self.assertEqual(self.uses(),before+1)
        self.no_install()
