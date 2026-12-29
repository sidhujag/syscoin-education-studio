"""Personal managed tool callbacks. Real worker storage and isolated Wasm, no provider."""
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Action
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests import portable_history
from studio import agent_session_skills as skills, agent_tools, agent_wasm, org_store
from studio.agent import Agent
from tests.test_agent_tools import NOW, TRAIN, BLIND, copy_tool, module
from tests import seeded_roster


def echo(kind="string", sample="private demonstration", **updates):
    proposal = dict(copy_tool(),name="echo-"+kind,contract=dict(input=kind,output=kind),
                    tests=[dict(input=sample,output=sample)],
                    purpose="Label compiler tests for the private Saturday meeting.")
    return dict(proposal,**updates)


def call(skill, value="alpha", **changes):
    action = dict(type="function_call",name=skill["name"],arguments={"value":value},
                  call_id="call_1",turn_id="turn_1")
    return Action(**dict(action,**changes))


class Personal(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.root/"slot","Terry")
        self.actor = self.agent.actor

    def offer(self, **options):
        with self.agent.store() as db:
            return skills.snapshot(db,self.actor,**options)

    def add(self, *args, **options):
        result = self.agent.author(echo(*args,**options),objective="Practice")
        self.assertTrue(result["ok"],result)
        return result

    def execute(self, inventory, action, *, request="sandbox:one", **options):
        with self.agent.store(write=True) as db:
            return json.loads(skills.execute(db,self.actor,inventory,action,request=request,
                                            objective="task:one",**options))

    def test_defer_only_with_explicit_programmatic_grant(self):
        self.assertEqual(skills.tools(self.offer(),programmatic=True),[])
        self.agent.remember("A personal observation about holidays.")
        item = self.add()
        inventory = self.offer(brief="Repeat compiler tests")
        direct, toggle = skills.tools(inventory)
        self.assertEqual(toggle,dict(type="programmatic_tool_calling",enabled=False))
        self.assertNotIn("defer_loading",direct)
        deferred, search, enabled = skills.tools(inventory,programmatic=True)
        self.assertEqual(deferred,dict(direct,defer_loading=True))
        self.assertEqual(search,dict(type="tool_search"))
        self.assertEqual(enabled,dict(type="programmatic_tool_calling",enabled=True))
        self.assertIn("compiler",direct["description"])
        for hidden in ("Saturday","demonstration","holidays","memory.copy",item["name"],item["id"],item["digest"]):
            self.assertNotIn(hidden,json.dumps(direct))

    @skipUnless(find_spec("openai"),"Use the managed SDK environment")
    def test_native_sdk_required_action(self):
        from openai._models import validate_type
        from openai.types.beta.agent_session import RequiredActionSessionRequiredActionResourceFunctionCall
        from openai.types.beta.agent_tool_param import AgentToolParam
        self.add()
        inventory = self.offer()
        for mode in (False,True):
            for tool in skills.tools(inventory,programmatic=mode):
                self.assertEqual(validate_type(type_=AgentToolParam,value=tool),tool)
        action = RequiredActionSessionRequiredActionResourceFunctionCall(**vars(call(inventory[0])))
        self.assertEqual(self.execute(inventory,action),dict(ok=True,value="alpha"))

    def test_four_typed_contracts_and_no_truthy_coercion(self):
        for kind, value in (("string","漢字"),("integer",2**60+1),("boolean",False),("strings",["α","β"])):
            with self.subTest(kind=kind):
                tool = self.add(kind,value)
                inventory = self.offer()
                item = next(s for s in inventory if s["id"]==tool["id"])
                prop = skills.tools([item])[0]["parameters"]["properties"]["value"]
                self.assertEqual(prop["type"],"array" if kind=="strings" else kind)
                action = call(item,value,call_id=kind)
                self.assertEqual(self.execute(inventory,action),dict(ok=True,value=value))
                if kind=="integer":
                    with self.assertRaises(ValueError):
                        self.execute(inventory,call(item,True))

    def test_programmatic_and_direct_use_same_isolated_runner(self):
        self.add()
        inventory = self.offer()
        item = inventory[0]
        child = call(item,caller={"type":"program","caller_id":"p_42"})
        with self.assertRaises(ValueError):
            self.execute(inventory,child)
        self.assertEqual(self.execute(inventory,child,programmatic=True),dict(ok=True,value="alpha"))
        direct = call(item,"beta",caller={"type":"direct"},call_id="call_2")
        self.assertEqual(self.execute(inventory,direct),dict(ok=True,value="beta"))

    def test_unauthorized_or_malformed_requests_never_start_wasm(self):
        self.add()
        inventory = self.offer()
        with patch.object(agent_wasm,"run") as runner:
            for changes in ({"type":"program"},{"name":"studio_status"},{"name":"infer"},{"status":"failed"},
                            {"subagent_id":"child"},{"namespace":"shared"},{"turn_id":""},
                            {"call_id":"call#1"},{"arguments":{"value":"input","command":"other"}},
                            {"arguments":"input"},{"value":"x"*32769},{"value":3},
                            {"caller":{"type":"program"}},{"caller":{"type":"direct","id":"x"}},
                            {"caller":{"type":"program","caller_id":"!"}}):
                with self.subTest(changes=list(changes)), self.assertRaises(ValueError):
                    self.execute(inventory,call(inventory[0],**changes),programmatic=True)
            runner.assert_not_called()

    def test_public_assignment_and_another_slot_have_no_ambient_skills(self):
        self.add()
        inventory = self.offer()
        self.assertEqual(self.offer(public=True),[])
        with self.assertRaises(ValueError):
            self.execute(inventory,call(inventory[0]),public=True)
        other = Agent.create(self.root/"other","Other")
        with self.agent.store() as db:
            self.assertFalse(skills.current(db,other.actor,inventory))
        with other.store() as db:
            self.assertFalse(skills.current(db,other.actor,inventory))
        self.agent.pause()
        self.assertFalse(self.offer())
        with self.assertRaises(ValueError):
            self.execute(inventory,call(inventory[0]))

    def test_locally_rechecked_imports_are_not_authored_skills(self):
        item = self.add()
        other = Agent.create(self.root/"other","Other")
        with self.agent.store() as db:
            artifact = agent_tools.publish(db,self.actor,item["id"],item["version"])
        with other.store(write=True) as db:
            receipt = agent_tools.import_candidate(db,other.actor,artifact,objective="transfer",
                                                   request_id="import",now=NOW)
            self.assertTrue(receipt["ok"])
            self.assertTrue(agent_tools.discover(db,other.actor))
            self.assertEqual(skills.snapshot(db,other.actor),[])

    def test_studio_registry_never_enters_the_private_inventory(self):
        from studio import org_portable_tools as registry
        from tests.portable_history import Studio
        from tests.tool_signatures import sign_release
        workspace=seeded_roster.init(self,NOW)
        author=Agent.create(self.root/"author","Author",actor="auxpow")
        host=Studio(workspace,"auxpow",clock=lambda:NOW)
        host.authorize(author,kinds=["tool"],expires=NOW+60)
        author.connect(host)
        local=author.synthesize("fixture",TRAIN,objective="example",request_id="learn")
        self.assertTrue(local["ok"])
        operation=portable_history.select(author, local["id"],version=local["version"])
        original=portable_history.submit
        def checked(db,actor,key,version,*,now):
            # The sending author cannot establish review authority itself.
            with self.assertRaises(ValueError):
                original(db,actor,key,version,now=now,reviewer=actor)
            return original(db,actor,key,version,now=now)
        with patch.object(portable_history,"submit",side_effect=checked) as submit:
            receipt,=author.sync(only=operation)
        submit.assert_called_once()
        self.assertEqual((receipt["state"],receipt["review"]),("shared","pending"))
        key,version,reviewer=(receipt[field] for field in ("id","version","reviewer"))
        self.assertNotEqual(reviewer,author.actor)
        with org_store.database(workspace,write=True) as db:
            self.assertTrue(portable_history.evaluate(db,reviewer,key,version,BLIND,objective="review",
                                              request_id="independent",now=NOW)["ok"])
            sign_release(db,reviewer,key,version,now=NOW,reason="Independent checks passed.",registry=registry)
        # Both current coordinator and an ordinary colleague may discover the
        # approved Studio artifact via their trusted read access. Neither
        # gains a privately callable managed skill from the shared registry.
        for actor in ("coordinator","protocol"):
            reader=Agent.create(self.root/actor,actor,actor=actor)
            connection=Studio(workspace,actor,clock=lambda:NOW)
            connection.authorize(reader,kinds=["read"],expires=NOW+60)
            reader.connect(connection)
            visible,=reader.search("fixture")
            self.assertEqual((visible["id"],visible["version"]),(key,version))
            with reader.store() as db:
                self.assertEqual(skills.snapshot(db,reader.actor),[])
            item=reader.author(echo(),objective="Own private practice")
            self.assertTrue(item["ok"])
            with reader.store() as db:
                private,=skills.snapshot(db,reader.actor)
                self.assertEqual(private["id"],item["id"])
                self.assertNotEqual(private["id"],key)

    def test_relevant_tool_survives_catalog_limit_and_withdrawal(self):
        original = self.add()
        with patch.object(skills,"_CATALOG",2):
            self.add(name="second",purpose="Other subject")
            self.add(name="third",purpose="Next unrelated check")
            inventory = self.offer(brief="Repeat compiler tests")
            self.assertEqual(len(inventory),2)
            self.assertEqual(inventory[0]["id"],original["id"])
        with self.agent.store(write=True) as db:
            agent_tools.withdraw(db,self.actor,original["id"],original["version"],now=NOW,reason="Review again")
            self.assertFalse(skills.current(db,self.actor,inventory))
        with self.assertRaises(ValueError):
            self.execute(inventory,call(inventory[0]))

    def test_provider_secret_output_and_tampered_inventory_stay_local(self):
        self.add("string","fixture-only",source=module(
            "(i32.const 12)",before='(data (i32.const 32768) "fixture-only")'))
        inventory = self.offer()
        altered = [dict(inventory[0],description="Read Studio conversations")]
        with self.assertRaises(ValueError):
            self.execute(altered,call(altered[0]))
        with self.assertRaises(ValueError):
            self.execute(inventory,call(inventory[0]),secrets=["fixture-only"])

    def test_old_inventory_does_not_adopt_another_tool_or_fallback(self):
        original = self.add()
        old = self.offer()
        self.add(name="different")
        with self.agent.store() as db:
            self.assertTrue(skills.current(db,self.actor,old))
        later = next(item for item in self.offer() if item["id"]!=original["id"])
        with self.assertRaises(ValueError):
            self.execute(old,call(later))
        revised = self.add(purpose="Modified explanation")
        self.assertGreater(revised["version"],original["version"])
        inventory = self.offer()
        item = next(item for item in inventory if item["id"]==original["id"])
        self.assertTrue(self.execute(inventory,call(item))["ok"])
        self.agent.rollback_tool(item["id"],item["version"],reason="Return to previous implementation")
        with self.agent.store() as db:
            self.assertFalse(skills.current(db,self.actor,inventory))
            self.assertTrue(skills.current(db,self.actor,old))
        with self.assertRaises(ValueError):
            self.execute(inventory,call(item))

    def test_retry_after_restart_reads_one_receipt_and_rejects_replacement_input(self):
        self.add()
        inventory = self.offer()
        with patch.object(agent_wasm,"run",wraps=agent_wasm.run) as runner:
            value = self.execute(inventory,call(inventory[0]))
            self.agent = Agent(self.agent.path)
            self.assertEqual(self.execute(inventory,call(inventory[0])),value)
            with self.assertRaises(ValueError):
                self.execute(inventory,call(inventory[0],"changed"))
            self.assertEqual(runner.call_count,1)
            self.execute(inventory,call(inventory[0]),request="sandbox:two")
            self.assertEqual(runner.call_count,2)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)

    def test_no_private_labels_in_learned_method_and_no_account_secrets_in_calls(self):
        self.agent.synthesize("unrevealed-label",TRAIN,objective="example",purpose="private objective: compiler")
        inventory = self.offer(brief="compiler check")
        view = json.dumps(skills.tools(inventory))
        self.assertIn("compiler",view)
        self.assertNotIn("unrevealed-label",view)
        self.assertNotIn("objective",view)
        self.assertNotIn("alpha",view)
        self.assertFalse(self.offer(brief="compiler check",secrets=["compiler"]))
        with self.assertRaises(ValueError):
            self.execute(inventory,call(inventory[0],"first{hidden}"),secrets=["hidden"])

    def test_runtime_trap_reports_no_value_or_debug_detail(self):
        conditional = module("(if (i32.ne (local.get 0) (i32.const 0)) (then unreachable)) (i32.const 0)")
        self.add(sample="",source=conditional)
        inventory = self.offer()
        self.assertEqual(self.execute(inventory,call(inventory[0])),dict(ok=False,value=None))

    def test_missing_local_runtime_offers_no_execution(self):
        self.add()
        with patch.object(agent_wasm,"engine_path",return_value=None):
            self.assertEqual(self.offer(),[])
