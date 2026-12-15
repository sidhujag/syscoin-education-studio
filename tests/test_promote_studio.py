"""Only disposable SQLite records and scripted Git, GitHub, owner and installer boundaries."""

from contextlib import closing, nullcontext
from copy import deepcopy
from hashlib import sha1
import json
from pathlib import Path
import plistlib
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import promote_studio as promote


BASE, HEAD, MERGE, TREE = (c*40 for c in "abcd")
BRANCH = "codex/studio-1-example"
URL = f"https://github.com/{promote.REPO}/pull/42"


class Promotion(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = self.home/"checkout"
        self.support = self.home/"Library/Application Support/Syscoin Education Studio"
        self.data = self.support/".studio"
        self.data.mkdir(parents=True)
        self.enterContext(patch.object(Path,"home",return_value=self.home))
        self.enterContext(patch.object(promote,"ROOT",self.root))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("offline")))
        self.enterContext(patch("subprocess.Popen",side_effect=AssertionError("no processes")))
        self.plist = self.home/"Library/LaunchAgents"/(promote.install.LABEL+".plist")
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(plistlib.dumps(dict(Label=promote.install.LABEL,
            EnvironmentVariables={"STUDIO_REVISION":BASE}, WorkingDirectory=str(self.support/"versions/current"),
            ProgramArguments=["/usr/bin/python3","-m","studio","--port","8000","--data",str(self.data)])))
        (self.data/"owner.token").touch(mode=0o600)
        self.mock(promote.owner,"token",return_value="synthetic")
        self.mock(promote.install,"_registered",return_value=True)
        self.ready = self.mock(promote.install,"_ready",return_value=True)
        self.idle = self.mock(promote.install,"_idle",side_effect=lambda data:nullcontext())
        self.installer = self.mock(promote.install,"_install",side_effect=self.stage)
        self.state = dict(active=False,state="idle",enabled=False,ready=False,rejoin_until=0,configured=True)
        self.client = self.mock(promote,"HTTPConnection").return_value
        reply = self.client.getresponse.return_value
        reply.status = 200
        reply.read.side_effect = lambda n:json.dumps({"connector":self.state}).encode()
        self.controller = self.mock(promote.org_meet_console,"Controller").return_value
        self.head = BASE
        self.dirty = b""
        self.branch = promote.TARGET
        self.create_tree(self.root)
        self.mock(promote.eng,"_repository",return_value="identity")
        self.origin = self.mock(promote.org_pull,"verify_origin")
        self.mock(promote.eng,"_head",side_effect=lambda root:self.head)
        self.git = self.mock(promote.eng,"_git",side_effect=self.local_git)
        self.fetch = self.mock(promote.org_pull,"_run")
        self.remote = {
            "/pulls/42": dict(merged=True,state="closed",draft=False,number=42,html_url=URL,merge_commit_sha=MERGE,
                head=dict(repo=dict(full_name=promote.REPO),sha=HEAD,ref=BRANCH),
                base=dict(repo=dict(full_name=promote.REPO),sha=BASE,ref=promote.TARGET)),
            "/git/commits/"+HEAD:dict(sha=HEAD,tree=dict(sha=TREE),parents=[dict(sha=BASE)]),
            "/git/commits/"+MERGE:dict(sha=MERGE,tree=dict(sha=TREE),parents=[dict(sha=BASE),dict(sha=HEAD)]),
            "/git/ref/heads/"+promote.TARGET:dict(ref="refs/heads/"+promote.TARGET,object=dict(sha=MERGE,type="commit"))}
        self.mock(promote.org_pull,"_api",side_effect=lambda root,path:self.remote[path.removeprefix(promote.API)])
        self.late = lambda staged:None
        self.db = self.enterContext(closing(sqlite3.connect(self.data/"studio.sqlite",isolation_level=None)))
        self.seed()
        self.original = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.backup(self.original)

    def mock(self, module, attr, **kwargs):
        return self.enterContext(patch.object(module,attr,**kwargs))

    def create_tree(self, root):
        for folder in promote.install.FOLDERS:
            (root/folder).mkdir(parents=True)
        (root/"studio/example.py").write_bytes(b"synthetic")

    def stage(self, args, support, *, before_stop):
        self.assertEqual(support, self.support)
        staged = support/"versions/staged"
        self.create_tree(staged)
        (staged/promote.install.INSTALL_GATE).touch()
        self.late(staged)
        before_stop(self.data, staged)

    def local_git(self, root, cmd, *args):
        self.assertEqual(root,self.root)
        if cmd == "symbolic-ref":
            return ("refs/heads/"+self.branch).encode()
        if cmd == "status":
            return self.dirty
        if cmd == "ls-tree":
            digest = sha1(b"blob 9\0synthetic").hexdigest()
            return f"100644 blob {digest}\tstudio/example.py\0".encode()
        if cmd == "rev-parse":
            return TREE.encode()
        if cmd == "merge-base":
            self.assertEqual(args,("--is-ancestor",BASE,MERGE))
            return b""
        if cmd == "merge":
            self.assertIn("--ff-only",args)
            self.assertEqual(args[-1],MERGE)
            self.head = MERGE
            return b""
        raise AssertionError(cmd)

    def seed(self):
        self.db.executescript("""
            CREATE TABLE org_control(id,enabled);
            INSERT INTO org_control VALUES(1,0);
            CREATE TABLE org_turns(status);
            CREATE TABLE org_questions(status);
            CREATE TABLE org_huddles(closed_at);
            CREATE TABLE org_voice_presence(source,state,at);
            CREATE TABLE tasks(status);
            CREATE TABLE runs(status);
            CREATE TABLE manager_commissions(status);
            CREATE TABLE outreach_campaigns(status);
            CREATE TABLE org_cases(id INTEGER PRIMARY KEY,lead_id,status,revision,decision);
            INSERT INTO org_cases VALUES(1,'lead','answered',2,'');
            CREATE TABLE org_members(id,active,sector);
            INSERT INTO org_members VALUES('lead',1,'engineering'),('dev',1,'engineering');
        """ + promote.org_coding.SCHEMA + promote.eng.SCHEMA)
        self.db.execute("INSERT INTO org_repositories VALUES(?,?,?,?,?,1,'reg','')",
                        (promote.REPO,str(self.root),"identity",BASE,promote.TARGET))
        self.db.execute("""INSERT INTO org_coding(id,case_id,revision,lead,engineer_id,epoch,repo,registration,base,
            target,branch,description,submit_pr,request_id,status,detail,updated_at,receipt_id,head,pr_url)
            VALUES(1,1,2,'lead','dev',1,?,'reg',?,?,?,'fix',1,'request','accepted','',3,1,?,?)""",
            (promote.REPO,BASE,promote.TARGET,BRANCH,HEAD,URL))
        self.db.execute("INSERT INTO org_code_reviews VALUES(1,?,'accept','',3)",(HEAD,))
        proof = dict(automated=True, local_review="accept",
                     draft_pr=dict(status="open",at=2,evidence_sha256="a"*64,
                                   record_sha256=promote.org_coding.pr_proof(URL,42,HEAD)))
        for key in promote.eng._LOCAL:
            code = int(key=="reproduction")
            proof[key] = dict(status="passed",expected=code,exit=code,commit=BASE if code else HEAD,log_sha256="b"*64)
        self.db.execute("""INSERT INTO org_engineering_receipts VALUES(1,1,2,'lead',3,'digest',?,?,?,?,'tested',?)""",
                        (BASE,HEAD,"c"*64,"d"*64,json.dumps(proof)))

    def run_apply(self):
        return promote.promote(1, HEAD, apply=True)

    def test_dry_run_has_no_git_changes_or_install(self):
        self.assertEqual(promote.TARGET,"main")
        self.assertEqual(promote.promote(1, HEAD), MERGE)
        self.assertEqual(self.head, BASE)
        self.origin.assert_called_once_with(self.root,promote.REPO)
        self.fetch.assert_not_called()
        self.installer.assert_not_called()
        self.assertFalse((self.support/"install.lock").exists())
        self.assertEqual(self.client.request.call_args.args,("GET","/api/private/organization/room"))
        self.controller._clear.assert_called_once_with(self.controller._api.return_value)

    def test_explicit_apply_and_recheck(self):
        self.assertEqual(self.run_apply(), MERGE)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.args[-1][-1],MERGE)
        self.assertEqual(self.head,MERGE)
        self.installer.assert_called_once()
        self.assertEqual(self.controller._clear.call_count,3)

    def test_requires_exact_head_acceptance_receipt_and_registration(self):
        for head in ("", HEAD[:12], MERGE, "refs/heads/main"):
            with self.assertRaises(ValueError):
                promote.promote(1, head, apply=True)
        for change in ("DELETE FROM org_code_reviews", "UPDATE org_coding SET status='opened'",
                       "UPDATE org_repositories SET registration='new'", "UPDATE org_repositories SET can_submit=0",
                       "UPDATE org_repositories SET target='codex/studio-direction'", "UPDATE org_cases SET revision=3",
                       "UPDATE org_engineering_receipts SET evidence=replace(evidence,'passed','failed')",
                       "UPDATE org_coding SET pr_url=replace(pr_url,'42','55')"):
            with self.subTest(change=change):
                self.db.execute(change)
                with self.assertRaises(ValueError):
                    self.run_apply()
                self.original.backup(self.db)
        self.fetch.assert_not_called()
        self.installer.assert_not_called()

    def test_refuse_unmerged_or_retargeted_pr_and_changed_tree_or_tip(self):
        original = deepcopy(self.remote)
        for key, values in (("/pulls/42",dict(merged=False)),("/pulls/42",dict(merge_commit_sha="x")),
                            ("/pulls/42",dict(base=dict(repo=dict(full_name=promote.REPO),ref="codex/studio-direction",sha=BASE))),
                            ("/pulls/42",dict(head=dict(repo=dict(full_name="other/fork"),ref=BRANCH,sha=HEAD))),
                            ("/git/commits/"+HEAD,dict(parents=[dict(sha=MERGE)])),
                            ("/git/commits/"+MERGE,dict(tree=dict(sha=BASE))),
                            ("/git/ref/heads/"+promote.TARGET,dict(object=dict(sha=HEAD,type="commit")))):
            self.remote = deepcopy(original)
            self.remote[key].update(values)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.run_apply()
        self.fetch.assert_not_called()
        self.installer.assert_not_called()

    def test_refuse_active_work_and_uncertain_room(self):
        for statement in ("UPDATE org_control SET enabled=1", "INSERT INTO tasks VALUES('running')",
                          "INSERT INTO runs VALUES('queued')",
                          "INSERT INTO org_questions VALUES('pending')", "INSERT INTO org_turns VALUES('preparing')",
                          "INSERT INTO org_voice_presence VALUES('participant','joined',9999999999)"):
            self.db.execute(statement)
            with self.subTest(statement=statement), self.assertRaises(ValueError):
                self.run_apply()
            self.original.backup(self.db)
        for field, value in (("active",True),("state","waiting"),("state","error"),("rejoin_until",500)):
            with patch.dict(self.state,{field:value}), self.assertRaises(ValueError):
                self.run_apply()
        self.client.getresponse.return_value.status = 503
        with self.assertRaises(ValueError):
            self.run_apply()
        self.fetch.assert_not_called()
        self.installer.assert_not_called()

    def test_dirty_wrong_branch_and_ignored_files_block_even_preflight(self):
        for field, value in (("branch","codex/studio-direction"),("dirty",b" M file"),("head",HEAD)):
            with patch.object(self,field,value), self.assertRaises(ValueError):
                self.run_apply()
        (self.root/"studio/ignored.py").write_text("untracked")
        with self.assertRaises(ValueError):
            self.run_apply()
        self.installer.assert_not_called()

    def test_late_meet_start_blocks_bootout(self):
        self.late = lambda staged:self.state.update(active=True)
        with self.assertRaises(ValueError):
            self.run_apply()
        self.assertEqual(self.head,MERGE)

    def test_late_stage_drift_blocks_bootout(self):
        self.late = lambda staged:(staged/"studio/example.py").write_text("drift")
        with self.assertRaises(ValueError):
            self.run_apply()

    def test_late_remote_movement_blocks_bootout(self):
        self.late = lambda staged:self.remote["/git/ref/heads/"+promote.TARGET]["object"].update(sha=HEAD)
        with self.assertRaisesRegex(ValueError,"remote target"):
            self.run_apply()

    def test_late_approval_change_blocks_bootout(self):
        self.late = lambda staged:self.db.execute("DELETE FROM org_code_reviews")
        with self.assertRaisesRegex(ValueError,"owner-accepted"):
            self.run_apply()

    def test_unavailable_connector_or_wrong_health_never_applies(self):
        self.ready.return_value = False
        with self.assertRaises(ValueError):
            self.run_apply()
        self.client.request.assert_not_called()
        self.ready.return_value = True
        self.controller._clear.side_effect = promote.org_meet_console.SetupError("Busy")
        with self.assertRaises(promote.org_meet_console.SetupError):
            self.run_apply()
        self.fetch.assert_not_called()
        self.installer.assert_not_called()

    def test_installer_failure_propagates_without_reset_or_second_launch(self):
        self.installer.side_effect = RuntimeError("rollback")
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            self.run_apply()
        self.assertEqual(self.head,MERGE)
        self.installer.assert_called_once()
