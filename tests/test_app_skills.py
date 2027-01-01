"""The signed Knowledge App and an independent worker share one skill protocol."""
import sys
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_peer_tools, agent_release, agent_skill, agent_wasm
from studio import app_knowledge as app, app_mcp, org_apps, org_peer_resources, org_peers
from studio.agent_store import digest
from tests import peer_reviews, test_agent_export
from tests.borrowed_fixture import setup_fixture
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
