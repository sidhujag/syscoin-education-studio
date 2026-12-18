"""Local draft rehearsal, using only disposable Git objects and synthetic peer responses."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import engineering_pilot as pilot, engineering_revision as changes
from scripts.engineering_search import Search
from studio import org_engineering as eng, org_grants, org_patch, org_store


CASES = [dict(input="0xdee1",expected=57057),dict(input="57057",expected=57057)]


class DraftRevision(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def execute(self):
        # Same child environment as the CLI, in-process here only to interrupt the simulated peer.
        return pilot._execute(self.root, pilot.OBJECTIVE, Search(CASES), revise=True)

    def test_scoped_fast_forward_and_fresh_results(self):
        r = pilot.run_adaptive(self.root,objective=pilot.OBJECTIVE,observations=CASES,revise=True)
        self.assertEqual(json.loads((self.root/"engineering.json").read_text()), r)
        first, private = r["builds"]
        update = r["revision"]
        old, fresh = r["original_draft"], r["draft"]
        self.assertEqual(old["ci"],"failed")
        self.assertEqual(old["failed"],[pilot.CI])
        self.assertEqual(old["head"],first["head"])
        self.assertEqual((fresh["number"],fresh["status"],fresh["ci"]),(old["number"],"draft","passed"))
        self.assertEqual((update["state"],update["head"],update["private_head"]),
                         ("verified",fresh["head"],private["head"]))
        self.assertEqual(update["original_head"],old["head"])
        self.assertEqual(update["original_run"]["head_sha"],old["head"])
        self.assertEqual(update["original_run"]["conclusion"],"failure")
        self.assertEqual(update["check_run"]["head_sha"],fresh["head"])
        self.assertEqual(update["check_run"]["conclusion"],"success")
        self.assertNotEqual(update["check_run"]["id"],update["original_run"]["id"])
        self.assertEqual(update["patch_sha256"],private["patch_sha256"])
        self.assertEqual(update["source_sha256"],private["source_sha256"])
        self.assertEqual(len(update["updates"]),1)
        self.assertEqual(len({old["head"],fresh["head"],private["head"]}),3)
        self.assertEqual(r["human_interventions"],0)
        self.assertEqual(r["calls"],6)
        self.assertEqual([g["grant_id"] for g in r["grants"]],[2,1,2])
        self.assertEqual(update["claim"],3)
        counts=r["adaptive"]["decision_counts"]
        self.assertEqual((counts["local_trials"],counts["failed_trials"]),(7,4))
        self.assertEqual((counts["verified_phases"],counts["compatibility_runs"]),(15,3))
        self.assertEqual((counts["simulated_draft_submissions"],counts["simulated_draft_updates"]),(1,1))
        self.assertEqual(sum(fresh["head"]+"/check-runs?" in url for _,url in r["requests"]),2)

        # Restore the evidence after workspace disposal. The new commit must descend
        # from the failing draft and reproduce the already reviewed private tree.
        repo=self.root/"inspect"
        repo.mkdir()
        pilot.git(repo,"init","--quiet","--template=","--object-format=sha1")
        for record in (private,update):
            bundle=self.root/record["bundle"]
            pilot.git(repo,"bundle","verify",str(bundle))
            self.assertEqual(pilot.git(repo,"bundle","unbundle",str(bundle)),record["head"]+" HEAD")
        self.assertEqual(sha256(bundle.read_bytes()).hexdigest(),update["bundle_sha256"])
        self.assertEqual(pilot.git(repo,"rev-parse",fresh["head"]+"^"),old["head"])
        self.assertEqual(pilot.git(repo,"rev-parse",fresh["head"]+"^^"),r["pin"])
        for head in (private["head"],fresh["head"]):
            self.assertEqual(pilot.git(repo,"rev-parse",head+"^{tree}"),update["tree"])
        for head,expected in ((old["head"],"failure"),(fresh["head"],"success")):
            source=org_patch._git(repo,"show",head+":sample.py").decode()
            self.assertEqual(pilot.compatibility(source)["status"], expected)
        self.assertEqual(set(update["checks"]),set(eng._LOCAL))
        for name,row in update["checks"].items():
            self.assertEqual(row["commit"],r["pin"] if name=="reproduction" else fresh["head"])
            self.assertEqual(row["status"],"passed")

    def test_grant_unused_when_initial_commit_passes(self):
        r=pilot.run_adaptive(self.root,objective=pilot.OBJECTIVE,
                             observations=CASES+[dict(input="057057",expected=57057)],revise=True)
        self.assertIsNone(r["revision"])
        self.assertEqual(r["draft"],r["original_draft"])
        self.assertEqual(r["draft"]["ci"],"passed")
        self.assertEqual((r["calls"],len(r["grants"])),(1,1))
        self.assertFalse((self.root/changes.BUNDLE).exists())

    def test_no_standing_authority(self):
        with patch.object(pilot.GitHub,"advance") as write:
            r=pilot._execute(self.root,pilot.OBJECTIVE,Search(CASES))
        write.assert_not_called()
        self.assertNotIn("revision",r)
        self.assertEqual(r["draft"]["ci"],"failed")
        self.assertEqual(len(r["grants"]),2)
        self.assertFalse((self.root/changes.BUNDLE).exists())
        with self.assertRaises(ValueError):
            pilot.run_adaptive(self.root,objective=pilot.OBJECTIVE,observations=CASES,revise="yes")

    def test_lost_ack_and_interrupted_page_two_reconcile_once(self):
        advance, respond, confirm = pilot.GitHub.advance, pilot.GitHub.respond, changes.Revision.confirm
        attempts, interrupted, replays = [], [], []
        def drop(peer, *args):
            attempts.append(1)
            advance(peer,*args)
            raise TimeoutError()
        def observe(peer,method,path,query,data):
            if peer.updates and "check-runs" in path and query.get("page")==["2"] and not interrupted:
                interrupted.append(1)
                raise TimeoutError()
            return respond(peer,method,path,query,data)
        def replay(adapter):
            adapter.deliver()
            result=confirm(adapter)
            replays.append(result["state"])
            if result["state"]=="verified":
                adapter.deliver()
                self.assertEqual(confirm(adapter),result)
            return result
        with patch.object(pilot.GitHub,"advance",drop), patch.object(pilot.GitHub,"respond",observe), \
                patch.object(changes.Revision,"confirm",replay):
            r=self.execute()
        self.assertEqual((attempts,interrupted),([1],[1]))
        self.assertEqual(replays,["unconfirmed","verified"])
        self.assertEqual(r["draft"]["ci"],"passed")
        self.assertEqual(r["revision"]["readbacks"],2)
        self.assertEqual([g["outcome"] for g in r["grants"]],["succeeded"]*3)
        self.assertEqual(len(r["revision"]["updates"]),1)

    def test_missing_publication_is_held_without_another_dispatch(self):
        with patch.object(pilot.GitHub,"advance",side_effect=TimeoutError()) as write:
            r=self.execute()
        write.assert_called_once()
        self.assertEqual((r["state"],r["draft"]["ci"],r["grants"][-1]["outcome"]),
                         ("unconfirmed","unknown","unknown"))
        self.assertEqual(r["original_draft"]["ci"],"failed")
        self.assertEqual(r["revision"]["updates"],[])
        self.assertIsNone(r["draft"]["head"])

    def test_peer_moved_before_revision(self):
        original=changes.Revision._observe
        def moved(adapter,task):
            adapter.peer.pr["head"]["sha"]="a"*40
            return original(adapter,task)
        with patch.object(changes.Revision,"_observe",moved), patch.object(pilot.GitHub,"advance") as write:
            with self.assertRaises(eng.Refused):
                self.execute()
            write.assert_not_called()

    def test_peer_changed_between_readback_pages(self):
        respond=pilot.GitHub.respond
        def changed(peer,method,path,query,data):
            result=respond(peer,method,path,query,data)
            if peer.updates and "check-runs" in path and query.get("page")==["2"]:
                peer.pr["head"]["sha"]="c"*40
            return result
        with patch.object(pilot.GitHub,"respond",changed):
            r=self.execute()
        self.assertEqual(len(r["revision"]["updates"]),1)
        self.assertEqual(r["grants"][-1]["outcome"],"unknown")
        self.assertEqual(r["draft"]["ci"],"unknown")

    def test_permission_withdrawn_during_preflight(self):
        original=changes.Revision._observe
        def revoke(adapter,task):
            result=original(adapter,task)
            with org_store.database(adapter.swarm.db_path,write=True) as db:
                org_grants.manage(db,adapter.clock(),dict(action="revoke",id=task["grant_id"],revision=1),[])
            return result
        with patch.object(changes.Revision,"_observe",revoke),patch.object(pilot.GitHub,"advance") as write:
            with self.assertRaises(eng.Refused):
                self.execute()
            write.assert_not_called()

    def test_permission_withdrawn_immediately_before_ref_swap(self):
        original=changes.Revision._permission
        def withdraw(adapter):
            with org_store.database(adapter.swarm.db_path,write=True) as db:
                row=db.execute("SELECT grant_id FROM org_drafts").fetchone()
                org_grants.manage(db,adapter.clock(),dict(action="revoke",id=row[0],revision=1),[])
            return original(adapter)
        with patch.object(changes.Revision,"_permission",withdraw):
            r=self.execute()
        self.assertEqual(r["revision"]["updates"],[])
        self.assertEqual(r["state"],"unconfirmed")
        self.assertEqual(r["grants"][-1]["outcome"],"unknown")

    def test_base_move_cannot_advance_draft(self):
        advance=pilot.GitHub.advance
        tips=[]
        def change_base(peer,task,*args):
            # Move only the throwaway peer's main after its passing preflight.
            pilot.git(peer.path,"update-ref","refs/heads/main",task["head"],task["base"])
            try:
                advance(peer,task,*args)
            finally:
                tips.append(pilot.git(peer.path,"rev-parse","refs/heads/"+task["branch"]))
        with patch.object(pilot.GitHub,"advance",change_base):
            r=self.execute()
        self.assertEqual(tips,[r["original_draft"]["head"]])
        self.assertEqual(r["revision"]["updates"],[])
        self.assertEqual(r["state"],"unconfirmed")
