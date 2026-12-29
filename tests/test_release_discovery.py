"""Owner and signed discovery use the same current, reviewed peer releases."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_peer_tools, agent_wasm, app_search
from studio import org_agent_library as library, org_library_view as view, org_store
from studio.agent_release import release_key
from tests import test_app_search, test_app_skills, test_peer_skills
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import HTTPStatusError


class Releases(TestCase):
    def setUp(self):
        self.peer = setup_fixture(self, test_peer_skills.PeerSkills())
        self.w = self.peer.w
        self.actor, self.reader = self.w.members
        self.client = agent_apps.Client(self.w.agents[1], self.w.transport)

    def owner(self, **kwargs):
        with self.w.db() as db:
            return view.page(db, self.w.now, **kwargs)

    def find(self, query, **options):
        with self.w.db() as db:
            ctx = test_app_search.Context(db, self.w.now, "owner")
            data = dict(action="discover", query=query, kinds=["tool"], **options)
            return app_search.prepare(ctx, data, ()).finish(ctx, (), None)["items"]

    def submit(self, artifact, operation):
        return self.peer.submit(artifact, operation, title=artifact["name"], body=artifact["purpose"])["id"]

    def test_pending_is_exact_owner_only_and_never_a_citation(self):
        tool = self.submit(echo(), "tool")
        skill = self.submit(test_app_skills.skill(), "skill")
        f = self.peer
        f.review(f.manager, skill, "check", test_peer_skills.WORKED)
        self.enterContext(patch.object(agent_wasm, "run", side_effect=AssertionError("Read executed a tool")))
        self.assertEqual(self.owner(kind="tool")["total"], 0)
        keys = {release_key(tool, 1): "pending", release_key(skill, 1): "checked"}
        for key, state in keys.items():
            detail = self.owner(item=key)["item"]
            self.assertEqual((detail["key"], detail["release"], detail["revision"]), (key, key, 1))
            self.assertEqual(detail["state"], state)
            self.assertEqual(detail["reviewer"], f.manager.sync()["actor"])
            self.assertTrue(detail["reviewer_name"])
            self.assertFalse(detail["published"])
            self.assertFalse(detail["citation"])
            self.assertFalse(self.owner(search=key)["items"])
            self.assertFalse(self.find(key))
            self.assertFalse(self.client.discover(key, kinds=["tool"])["items"])
            self.assertRaises(HTTPStatusError, f.b.fetch, key, grant=f.gb)
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                self.assertRaises(org_store.Conflict, library.release, scope, key)
                self.assertRaises(org_store.Conflict, view.check_citations, db, self.w.now, "Example",
                                  [dict(key=key, status="reference")])
            self.assertRaises(org_store.Conflict, self.owner, item=key[:-1]+"2")
        self.w.share(False)
        for key in keys:
            self.assertRaises(org_store.Conflict, self.owner, item=key)

    def test_signed_and_owner_same_version_filter_paging_and_artifact_boundary(self):
        f = self.peer
        guest = echo()
        tool = self.submit(guest, "module")
        f.approve(tool)
        source = test_app_skills.source_tool()
        generic = self.submit(source, "source")
        f.approve(generic, test_peer_skills.WORKED)
        procedure = test_app_skills.skill(release_key(generic, 1))
        skill = self.submit(procedure, "skill")
        f.approve(skill, test_peer_skills.WORKED)
        keys = {release_key(tool, 1): guest, release_key(generic, 1): source, release_key(skill, 1): procedure}
        self.enterContext(patch.object(agent_wasm, "run", side_effect=AssertionError("Read executed a tool")))
        rows, before = [], ""
        while True:
            page = self.owner(kind="tool", limit=1, before=before)
            self.assertEqual(page["total"], 3)
            rows.extend(page["items"])
            before = page["before"]
            if not before:
                break
        self.assertEqual(len(rows), 3)
        self.assertEqual({item["release"] for item in rows}, keys.keys())
        self.assertEqual({item["release"] for item in self.find("", author=self.actor)}, keys.keys())
        self.assertEqual({item["release"] for item in self.client.discover(
            "", kinds=["tool"], author=self.actor)["items"]}, keys.keys())
        for key, artifact in keys.items():
            detail = self.owner(item=key)["item"]
            self.assertEqual((detail["release"], detail["state"]), (key, "approved"))
            self.assertTrue(detail["published"])
            self.assertEqual(detail["citation"], f"{key} · {detail['title']} · Revision 1")
            owner, = self.find(key)
            worker, = self.client.discover(key, kinds=["tool"])["items"]
            for hit in (owner, worker):
                self.assertEqual((hit["kind"], hit["release"], hit["state"]), ("tool", key, "approved"))
                self.assertEqual(bool(hit.get("skill")), artifact is procedure)
            for private in (guest["source"], source["source"], procedure["instructions"]):
                self.assertNotIn(private, str([detail, owner, worker]))
            download = f.b.fetch(worker["release"], grant=f.gb)
            self.assertEqual(download["record"]["release"], key)
            self.assertEqual(download["artifact"], artifact)
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                current = library.release(scope, key)
                self.assertEqual(current["release"], key)
                self.assertEqual(current, library.page(db, self.w.now, self.reader, key)["tools"][0])
                self.assertEqual(current["fingerprint"], agent_peer_tools.fingerprint(artifact))
                self.assertNotIn("artifact", current)
                self.assertEqual(view.check_citations(db, self.w.now, detail["citation"],
                                 [dict(key=key, status=detail["status"])]), "")
            self.assertFalse(self.client.discover(key[:-1]+"2", kinds=["tool"])["items"])
        with self.w.db(write=True) as db:
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'tools',1,1,0)", (self.reader,))
        for key in keys:
            self.assertFalse(self.client.discover(key, kinds=["tool"])["items"])
            self.assertRaises(HTTPStatusError, f.b.fetch, key, grant=f.gb)
            with self.w.db() as db:
                scope, _ = library._access(db, self.w.now, self.reader)
                self.assertRaises(org_store.Conflict, library.release, scope, key)
        with self.w.db(write=True) as db:
            db.execute("DELETE FROM org_peer_limits WHERE actor=%s AND resource='tools'", (self.reader,))
        for key in keys:
            self.assertEqual(f.b.fetch(key, grant=f.gb)["artifact"], keys[key])
        f.a.withdraw(generic, grant=f.ga, operation="withdraw")
        for key in (release_key(generic, 1), release_key(skill, 1)):
            self.assertRaises(org_store.Conflict, self.owner, item=key)
            self.assertFalse(self.find(key))
            self.assertFalse(self.client.discover(key, kinds=["tool"])["items"])
            self.assertRaises(HTTPStatusError, f.b.fetch, key, grant=f.gb)
        self.assertEqual(self.owner(kind="tool")["total"], 1)
        remaining = self.owner(item=f"tool:{tool}")["item"]
        self.assertEqual(remaining["release"], release_key(tool, 1))
