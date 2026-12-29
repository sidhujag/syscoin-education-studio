"""The signed Knowledge App and an independent worker share one skill protocol."""
import sys
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_skill, agent_wasm, app_knowledge as app, app_mcp, org_apps, org_peers
from studio.agent_store import digest
from tests import peer_reviews, test_agent_export
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_peer_tools import echo


def skill(*components):
    return agent_skill.compose(name="Check a label", purpose="Compare the build labels.",
                               instructions="Repeat the label and compare it with the original.",
                               components=components)


class WorkerExport(TestCase):
    def test_exported_worker_can_compose_without_host_or_runner(self):
        worker = setup_fixture(self, test_agent_export.Export())
        worker.command(sys.executable, "-B", "-c", """
import sys
from studio import sdk, agent_skill
item = agent_skill.compose(name="Check", purpose="Compare labels.", instructions="Repeat the label.")
assert agent_skill.resolve(item, None) == ()
assert hasattr(sdk.agent_resources.Client, "publish_skill")
assert hasattr(sdk.agent_resources.Client, "skill_components")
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
        primitive, candidate = fields["artifact"]["oneOf"]
        self.assertEqual(primitive["properties"]["abi"]["const"], agent_wasm.ABI)
        self.assertEqual(candidate["properties"]["abi"]["const"], agent_skill.ABI)
        self.assertEqual(set(candidate["required"]), set(skill()))
        steps = candidate["properties"]["steps"]
        self.assertEqual(steps["maxItems"], agent_skill.MAX_STEPS)
        self.assertEqual(set(steps["items"]["required"]), {"id", "version", "fingerprint"})
        item = dict(self.recipe, format="tool", artifact=skill())
        args = dict(grant=f.grants[0], item=item)
        app_mcp._validate(detail, args)
        pin = dict(id=1, version=1, fingerprint="a" * 64)
        for kind in agent_wasm.TYPES:
            executable = dict(skill(), steps=[pin], contract=dict(input=kind, output=kind))
            app_mcp._validate(detail, dict(args, item=dict(item, artifact=executable)))
        malformed = [dict(skill(), abi="studio.skill.v2"), dict(skill(), source="code"),
                     dict(skill(), instructions=""), dict(skill(), instructions="x" * (agent_skill.MAX_INSTRUCTIONS+1)),
                     dict(skill(), contract=dict(input="integer", output="integer")),
                     dict(skill(), steps=[pin] * (agent_skill.MAX_STEPS+1))]
        for field in (dict(id=True), dict(version=0), dict(fingerprint="A" * 64), dict(grant=f.grants[0])):
            malformed.append(dict(skill(), steps=[dict(pin, **field)]))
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
                peer_reviews.review(db, f.w.now, target, [dict(c, observed=c["output"]) for c in peer_reviews.COPY])
            row, = f.invoke(1, "search", query=key)["data"]["tools"]
            self.assertEqual(row["key"], key)
            self.assertNotIn(artifact["instructions"], str(row))
            result = f.invoke(1, "acquire_tool", grant=f.grants[1], target=target, purpose="Check this label.")
            self.assertIn("skill", result["summary"])
            self.assertTrue(result["data"]["record"]["skill"])
            self.assertEqual(result["data"]["artifact"], artifact)
            self.assertEqual(f.b.skill_components(artifact, grant=f.grants[1]), ())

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

    def test_sdk_rechecks_the_same_grant_and_exact_pins_on_every_use(self):
        f = self.f
        target = f.publish(dict(self.recipe, format="tool", artifact=echo()))["id"]
        work = f.w.leads["engineering"].work
        grant = work.sync()["grant"]
        part = work.fetch(target, grant=grant)
        chain = skill(part, part)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Inspection only")), \
                patch.object(work, "fetch", wraps=work.fetch) as fetch:
            one = dict(self.recipe, format="tool", artifact=skill(part))
            shared = f.invoke(0, "publish_method", grant=f.grants[0], item=one)["data"]
            self.assertEqual(shared["state"], "pending")
            card = next(r for r in work.sync()["records"] if r["id"] == shared["id"])
            self.assertTrue(card["review"]["skill"])
            self.assertEqual(work.review_source(card, grant=grant)["artifact"], one["artifact"])
            result = work.publish_skill(f.target, chain, source="Build guide", grant=grant, operation="submit")
            self.assertEqual(result["state"], "pending")
            with patch.object(work, "publish", side_effect=AssertionError("Validate before sending")):
                self.assertRaises(ValueError, work.publish_skill, f.target, dict(chain, private=True),
                                  source="Build guide", grant=grant, operation="bad")
            self.assertEqual(work.skill_components(chain, grant=grant), (part["artifact"],) * 2)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args, (target,))
            self.assertEqual(fetch.call_args.kwargs["grant"], grant)
            self.assertRaises(self.http_error, work.skill_components, chain, grant=f.grants[0])
            stale = dict(chain, steps=[dict(pin, version=pin["version"]+1) for pin in chain["steps"]])
            self.assertRaises(ValueError, work.skill_components, stale, grant=grant)
            f.a.withdraw(target, grant=f.grants[0], operation="retire")
            self.assertRaises(self.http_error, work.skill_components, chain, grant=grant)
