"""Team uses the current registry decisions without running, acquiring or posting tools."""
from unittest import TestCase
from unittest.mock import patch

from tests import portable_history
from studio import agent_wasm, org_library_view, org_peer_methods, org_portable_tools
from studio import org_skills, org_store, org_team_board
from studio.agent import Agent
from tests.portable_history import Studio
from tests import peer_reviews, test_peer_signoffs as peers
from tests.borrowed_fixture import borrow_fixture
from tests.test_agent_tools import copy_tool, module
from tests.test_org_shared_skills import APPROVE, CHECK, SHARE
from tests.test_org_economy import run
from tests.test_org_skills import apply
from tests.test_peer_records import evidence, need, recipe
from tests.tool_signatures import sign_release


class TeamTools(TestCase):
    def setUp(self):
        self.peer = borrow_fixture(self, peers.PeerReview())
        self.peer.start()
        self.w = self.peer.w
        self.start = self.w.now - org_store.DAY * 2

    def board(self, **args):
        revision = self.w.workspace.revision()
        with self.w.db() as db, patch.object(agent_wasm, "run", side_effect=AssertionError), \
                patch.object(org_peer_methods, "artifact", side_effect=AssertionError):
            result = org_team_board.read(db, self.w.now, day_start=self.start,
                                         day_end=self.start+org_store.DAY, **args)
        self.assertEqual(revision, self.w.workspace.revision())
        return result

    def decide(self, manager, decision, **args):
        self.w.now += 1
        with self.w.db(write=True) as db:
            card = self.peer.offer(db,manager)
            if decision=="evaluate":
                args["report"] = peer_reviews.report(db,self.w.now,card,args.pop("cases"))
            org_peer_methods.act(db, manager, card, self.w.now, decision, **args)

    def test_signed_review_handoff_release_replacement_and_pause(self):
        p = self.peer
        first = self.board()
        card, = first["tool_reviews"]["items"]
        self.assertEqual(card, dict(key=f"peer:{p.key}:1", version=1, state="pending",
            author=self.w.members[0], title=p.item["title"], reference="", updated=self.w.now,
            reviewer=p.line[0], reviews_left=len(p.line), kind="tool", checks=None,
            uses=None, contested=None, recommended=None, runs=None, reusers=None))
        self.assertEqual(first["approved_tools"]["count"], 0)
        self.assertTrue(first["names"][card["reviewer"]])
        self.decide(p.line[0], "evaluate", cases=peers.CASES)
        for index, manager in enumerate(p.line):
            card, = self.board()["tool_reviews"]["items"]
            self.assertEqual((card["state"],card["reviewer"],card["reviews_left"]),
                             ("checked",manager,len(p.line)-index))
            self.decide(manager, "approve", reason="Matched both checks.")
        ready = self.board()
        self.assertEqual(ready["tool_reviews"]["count"], 0)
        released, = ready["approved_tools"]["items"]
        self.assertEqual((released["reference"],released["state"],released["reviewer"]),
                         (f"tool:{p.key}","approved",""))
        with self.w.db() as db:
            item = org_library_view.page(db, self.w.now, item=released["reference"])["item"]
            self.assertEqual(item["revision"], released["version"])
        old = p.key
        draft = dict(p.item, replaces=old, artifact=dict(p.item["artifact"], source=module("(i32.const 0)")))
        p.key = p.a.publish(draft,grant=p.ga,operation="replacement")["id"]
        both = self.board()
        self.assertEqual(both["approved_tools"],ready["approved_tools"])
        self.assertEqual(both["tool_reviews"]["items"][0]["key"],f"peer:{p.key}:2")
        self.assertEqual(both["lanes"],ready["lanes"])
        self.assertEqual(both["decisions"],ready["decisions"])
        self.decide(p.line[0],"reject",reason="Revise the draft.")
        self.assertEqual(self.board()["tool_reviews"]["count"],0)
        self.w.share(False)
        self.assertNotIn("approved_tools",self.board())
        self.w.share(True)
        self.assertEqual(self.board()["approved_tools"],ready["approved_tools"])
        grant = p.a.sync()["grant"]
        p.a.publish(draft, grant=grant, operation="reopen")
        self.assertEqual(self.board()["tool_reviews"]["count"], 1)
        p.a.withdraw(old, grant=grant, operation="retire", reason="The input changed.")
        held = self.board()
        self.assertNotIn("approved_tools", held)
        self.assertNotIn("tool_reviews", held)

    def test_review_hold_and_independent_evidence_follow_current_release(self):
        p = self.peer
        p.a.publish(recipe(p.root), grant=p.ga, operation="informal")
        self.assertFalse(org_team_board.listed_peer_tool(None, recipe(p.root)))
        self.assertFalse(org_team_board.listed_peer_tool(None, need()))
        with self.w.db(write=True) as db:
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'tools',1,1,0)", (p.line[0],))
        self.assertNotIn("tool_reviews", self.board())
        with self.w.db(write=True) as db:
            db.execute("UPDATE org_peer_limits SET blocked=0 WHERE actor=%s", (p.line[0],))
        self.assertEqual(self.board()["tool_reviews"]["count"], 1)
        self.decide(p.line[0], "evaluate", cases=peers.CASES)
        for member in p.line:
            self.decide(member, "approve", reason="Checked.")
        check = evidence(p.key,"pass","test")
        p.b.publish(check, grant=p.gb, operation="check")
        for i in range(2):
            p.b.publish(evidence(p.key,"used",f"new-{i}",validation=check["receipt"]),
                        grant=p.gb, operation=f"use-{i}")
        def reputation():
            item, = self.board()["approved_tools"]["items"]
            return item["checks"], item["uses"], item["contested"], item["recommended"]
        self.assertEqual(reputation(), (1,1,False,True))
        record = p.b.publish(evidence(p.key,"fail","later"), grant=p.gb, operation="fail")
        self.assertEqual(reputation(), (0,0,True,False))
        p.b.withdraw(record["id"], grant=p.gb, operation="withdraw", reason="Recheck.")
        self.assertEqual(reputation(), (0,0,True,False))
        p.a.close(p.root, grant=p.ga, operation="archive")
        self.assertEqual(reputation(), (0,0,True,False))
        self.assertFalse(any(r["count"] for r in self.board()["lanes"]))

    def test_review_pages_do_not_turn_private_drafts_into_tasks_or_knowledge(self):
        p = self.peer
        team = p.a.publish(dict(need(),audience="team"),grant=p.ga,operation="team")["id"]
        p.a.publish(dict(p.item,target=team),grant=p.ga,operation="team-tool")
        base = self.board()
        ids = {p.key}
        for index in range(16):
            record = p.a.publish(dict(p.item,title=f"Variant {index}"),grant=p.ga,operation=f"draft-{index}")
            ids.add(record["id"])
        with patch.object(org_peer_methods, "status", wraps=org_peer_methods.status) as checked:
            initial = self.board()
        self.assertEqual(checked.call_count, len(ids))
        self.assertEqual(initial["lanes"],base["lanes"])
        page = initial["tool_reviews"]
        self.assertEqual((page["count"],len(page["items"])),(17,3))
        full = list(page["items"])
        for size in (12,2):
            cursor = page["before"]
            result = self.board(lane="tool_reviews",before=cursor)
            self.assertEqual(result["lanes"],[])
            page = result["tool_reviews"]
            self.assertEqual((page["offset"],len(page["items"])),(len(full),size))
            self.assertEqual(self.board(expanded={"tool_reviews":cursor})["expanded"]["tool_reviews"],page)
            self.assertRaises(ValueError,self.board,lane="approved_tools",before=cursor)
            full.extend(page["items"])
        self.assertFalse(page["before"])
        self.assertEqual({r["key"] for r in full},{f"peer:{ident}:1" for ident in ids})
        self.assertFalse(any(r["reference"] for r in full))
        self.w.share(False)
        self.assertRaises(ValueError,self.board,lane="tool_reviews",before=cursor)

    def test_studio_skill_uses_the_same_review_queue_and_catalog_as_a_peer_tool(self):
        with self.w.db(write=True) as db:
            self.assertIn("awaits", apply(db, self.w.members[0], self.w.now, **SHARE))
        pending = self.board()["tool_reviews"]
        self.assertEqual({item["kind"] for item in pending["items"]}, {"skill", "tool"})
        self.assertNotIn(SHARE["name"], str(pending))
        with self.w.db(write=True) as db:
            self.assertIn("passed", apply(db, self.peer.line[0], self.w.now, **CHECK))
            for member in self.peer.line:
                apply(db, member, self.w.now, **APPROVE)
            trial = run(db, 1, self.w.members[1], now=self.w.now)
            self.assertTrue(org_skills.trial(db, self.w.members[1], trial)["ok"])
        result = self.board()
        self.assertEqual(result["tool_reviews"]["count"], 1)
        skill, = result["approved_tools"]["items"]
        self.assertEqual((skill["key"], skill["kind"], skill["runs"], skill["reusers"]),
                         ("skill:1:1", "skill", 1, 0))
        self.assertIsNone(skill["checks"])

    def transfer(self):
        actor = self.w.members[0]
        author = Agent.create(self.w.root/"transfer.db","Author",actor=actor)
        host = Studio(self.w.workspace,actor,clock=lambda:self.w.now)
        host.authorize(author,kinds=["tool"],expires=self.w.now+1800)
        author.connect(host)
        def submit(version):
            example = f"Written example {version}"
            spec = dict(copy_tool(), tests=[dict(input=example,output=example)])
            local = author.author(spec,objective=self.w.goal,request_id=f"create-{version}")
            op = portable_history.select(author, local["id"],version=local["version"])
            remote, = author.sync(only=op)
            return remote["id"]
        return host, author, submit

    def test_superseded_pending_transfers_do_not_load_historical_manifests(self):
        _, _, submit = self.transfer()
        for version in range(1,5):
            ident = submit(version)
        with patch.object(org_portable_tools, "_checked_version", wraps=org_portable_tools._checked_version) as validate:
            queue = self.board()["tool_reviews"]["items"]
        self.assertEqual([r["key"] for r in queue if r["key"].startswith("wasm:")], [f"wasm:{ident}:4"])
        self.assertEqual([call.args[0]["version"] for call in validate.call_args_list], [4])

    def test_portable_transfer_approval_and_rollback(self):
        actor = self.w.members[0]
        host, author, submit = self.transfer()
        for version in (1,2):
            ident = submit(version)
            pending = self.board()
            item, = [i for i in pending["tool_reviews"]["items"] if i["key"].startswith("wasm:")]
            self.assertEqual((item["key"],item["reviewer"],item["reference"]),
                             (f"wasm:{ident}:{version}",self.peer.line[0],""))
            with self.w.db(write=True) as db:
                reviewer = self.peer.line[0]
                cases = [dict(input=text,output=text) for text in (f"Trade {version}",f"Build {version}")]
                check = portable_history.evaluate(db,reviewer,ident,version,cases,
                    objective=self.w.goal,request_id=f"check-{version}",now=self.w.now)
                self.assertTrue(check["ok"],check)
                sign_release(db,reviewer,ident,version,now=self.w.now,reason="Independent cases passed.",
                             registry=org_portable_tools)
            approved, = self.board()["approved_tools"]["items"]
            self.assertEqual((approved["version"],approved["reference"],approved["state"]),(version,"","approved"))
            self.assertEqual((approved["runs"],approved["reusers"]), (0,0))
            if version == 1:
                with self.w.db(write=True) as db:
                    for caller, request in ((actor,"self"),(self.w.members[1],"first"),
                                            (self.w.members[1],"first"),(self.w.members[1],"second")):
                        receipt = portable_history.execute(db, caller, ident, version, "Private output",
                            objective=self.w.goal, request_id=request, now=self.w.now, shared_only=True)
                        self.assertTrue(receipt["ok"])
                used, = self.board()["approved_tools"]["items"]
                self.assertEqual((used["runs"],used["reusers"]), (3,1))
                self.assertNotIn("Private output", str(used))
        with self.w.db(write=True) as db:
            org_portable_tools.withdraw(db,actor,ident,2,now=self.w.now,reason="Restore first version.")
        restored, = self.board()["approved_tools"]["items"]
        self.assertEqual(restored["key"],f"wasm:{ident}:1")
        self.assertEqual((restored["runs"],restored["reusers"]), (3,1))
        host.revoke(author)
        self.assertEqual(self.board()["approved_tools"]["count"],0)
