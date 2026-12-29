"""Team reports the current peer reviews without running, acquiring or posting tools."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_skill, agent_wasm, org_library_view, org_peer_methods, org_store, org_team_board
from tests import peer_reviews, test_peer_signoffs as peers
from tests.borrowed_fixture import borrow_fixture
from tests.test_agent_tools import module
from tests.test_peer_records import evidence, need, recipe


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
            uses=None, contested=None, recommended=None))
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

    def test_signed_guidance_and_tool_have_distinct_exact_release_cards(self):
        p = self.peer
        guide = agent_skill.compose(name="Review", purpose="Compare results",
                                    instructions="Read both figures and explain any difference.")
        key = p.a.publish(dict(p.item, artifact=guide), grant=p.ga, operation="guide")["id"]
        pending = self.board()["tool_reviews"]
        self.assertEqual({item["key"]: item["kind"] for item in pending["items"]},
                         {f"peer:{key}:1": "skill", f"peer:{p.key}:1": "tool"})
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, key,
                                [dict(case, observed=case["output"]) for case in peer_reviews.COPY])
        result = self.board()
        self.assertEqual(result["tool_reviews"]["items"][0]["key"], f"peer:{p.key}:1")
        skill, = result["approved_tools"]["items"]
        self.assertEqual((skill["key"], skill["kind"], skill["checks"]), (f"peer:{key}:1", "skill", 0))
        with self.w.db() as db:
            from studio import org_worklog
            scope = org_worklog.View(db, self.w.now, "owner")._scope
            self.assertEqual(org_team_board.release_card(scope, skill["key"]), skill)
            self.assertIsNone(org_team_board.release_card(scope, f"peer:{key}:2"))
