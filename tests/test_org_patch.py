"""Real local Git plumbing on disposable fixtures, with no remote processes."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_engineering as eng, org_patch as change


class PatchTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir="."))).resolve()
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("offline")))
        self.enterContext(patch.dict(os.environ, {"HOME":str(self.root)}, clear=True))
        self.repo = self.root/"local project"
        self.work = self.root/"patch workspace"
        self.repo.mkdir()
        self.git(self.repo,"init","-q","--template=")
        self.first = self.repo/"sample.py"
        self.first.write_text("initial\n")
        self.old = self.save()
        self.first.write_text("alpha\nbeta\n")
        self.first.chmod(0o700)
        (self.repo/"lib").mkdir()
        (self.repo/"lib"/"name.txt").write_text("café\n")
        self.base = self.save()

    def git(self, path, *args):
        return subprocess.run(["git","-C",str(path),"-c","user.name=Fixture","-c","user.email=test@example.invalid",
                               "-c","core.hooksPath="+os.devnull,*args],env=eng._environment(),
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              check=True).stdout.strip()

    def save(self):
        self.git(self.repo,"add","-A")
        self.git(self.repo,"commit","-qm","Local fixture")
        return eng._head(self.repo)

    def test_checkout_preserves_literal_source_with_export_subst(self):
        (self.repo/".gitattributes").write_text("version.cpp export-subst\n")
        stamp = '// $Format:%n#define GIT_COMMIT_ID "%H"$\n'
        (self.repo/"version.cpp").write_text(stamp)
        commit = self.save()
        change.checkout(self.repo,commit,self.work)
        self.assertEqual((self.work/"version.cpp").read_text(),stamp)
        self.assertEqual(self.git(self.work,"status","--porcelain"),b"")

    def test_coding_still_refuses_incomplete_tree(self):
        (self.repo/".gitattributes").write_text("sample.py export-ignore\n")
        commit = self.save()
        with self.assertRaises(eng.Refused):
            change.checkout(self.repo,commit,self.work)

    def test_pinned_independent_tree_without_workspace_or_configuration(self):
        self.first.write_text("owner changes\n")
        self.git(self.repo,"add","sample.py")
        self.first.write_text("extra edits\n")
        (self.repo/"owner-only").write_text("private")
        self.git(self.repo,"config","user.name","Private Fixture")
        self.git(self.repo,"config","remote.origin.url","file:///unused-owner-fixture")
        self.git(self.repo,"config","credential.helper","never-copy")
        hooks = self.repo/".git"/"hooks"
        hooks.mkdir(exist_ok=True)
        (hooks/"pre-commit").write_text("fixture")
        index = (self.repo/".git/index").read_bytes()
        self.work.mkdir()
        with patch.dict(os.environ, {"GIT_DIR":str(self.repo/".git"), "GIT_WORK_TREE":str(self.repo),
                                     "GIT_INDEX_FILE":str(self.repo/".git/index")}):
            change.checkout(self.repo,self.base,self.work)
        self.assertEqual(self.first.read_text(),"extra edits\n")
        self.assertEqual(index,(self.repo/".git/index").read_bytes())
        self.repo.rename(self.root/"source moved")
        self.assertEqual(eng._head(self.work),self.base)
        self.assertEqual(self.git(self.work,"rev-list","--count","HEAD"), b"1")
        self.assertEqual(self.git(self.work,"status","--porcelain"), b"")
        self.assertEqual(self.git(self.work,"remote"),b"")
        self.git(self.work,"fsck","--full")
        self.assertEqual((self.work/"sample.py").read_text(),"alpha\nbeta\n")
        self.assertTrue((self.work/"sample.py").stat().st_mode & 0o100)
        self.assertEqual((self.work/"lib/name.txt").read_text(),"café\n")
        for name in ("owner-only",".git/objects/info/alternates",".git/hooks/pre-commit"):
            self.assertFalse((self.work/name).exists())
        config = self.git(self.work,"config","--local","--list")
        self.assertNotIn(b"Private Fixture",config)
        self.assertNotIn(b"never-copy",config)
        with self.assertRaises(subprocess.CalledProcessError):
            self.git(self.work,"cat-file","-e",self.old)

    def test_literal_ordered_edits_exact_commit_and_existing_engineering_export(self):
        change.checkout(self.repo,self.base,self.work)
        (self.work/"scratch.txt").write_text("exclude")
        head = change.commit(self.work,self.base,[
            {"path":"sample.py","before":"alpha","content":"foo"},
            {"path":"sample.py","before":"foo\nbeta","content":"bar\nbaz"},
            {"path":"lib/name.txt","before":"","content":"José\n"},
            {"path":"test suite/case.py","content":"expectation\n"}],subject="Fix the example")
        self.assertEqual(eng._head(self.work),head)
        self.assertEqual(self.git(self.work,"rev-parse","HEAD^").decode(),self.base)
        self.assertEqual(self.git(self.work,"log","-1","--format=%s"),b"Fix the example")
        self.assertEqual(self.git(self.work,"status","--porcelain"),b"?? scratch.txt")
        patch = eng._diff(self.work,self.base,head)
        self.assertIn(b"+baz",patch)
        self.assertNotIn(b"scratch.txt",patch)
        dest = self.root/"export"
        dest.mkdir()
        eng._checkout(self.work,head,dest)
        self.assertEqual((dest/"sample.py").read_bytes(),b"bar\nbaz\n")
        self.assertTrue((dest/"sample.py").stat().st_mode & 0o100)
        self.assertEqual((dest/"lib/name.txt").read_text(),"José\n")
        self.assertEqual((dest/"test suite/case.py").read_text(),"expectation\n")
        self.assertEqual(self.first.read_text(),"alpha\nbeta\n")
        self.assertEqual(eng._head(self.repo),self.base)

    def test_overlay_needs_no_git_and_does_not_stage(self):
        plain = self.root/"plain"
        plain.mkdir()
        eng._checkout(self.repo,self.base,plain)
        change.apply_files(plain,[dict(path="lib/name.txt",before="é",content="e"),dict(path="new.txt",content="new")])
        self.assertEqual((plain/"lib/name.txt").read_text(),"cafe\n")
        self.assertFalse((plain/".git").exists())
        change.checkout(self.repo,self.base,self.work)
        change.apply_files(self.work,[dict(path="new.txt",content="plain")])
        self.assertEqual(self.git(self.work,"status","--porcelain"),b"?? new.txt")
        self.assertEqual(eng._head(self.work),self.base)

    def test_wrong_pins_occupied_destinations_and_source_links_are_refused(self):
        tree = self.git(self.repo,"rev-parse","HEAD^{tree}").decode()
        for pin in (self.base[:12],"HEAD",tree,"0"*40,self.base+"~1",None):
            with self.subTest(pin=pin),self.assertRaises(eng.Refused):
                change.checkout(self.repo,pin,self.work)
            self.assertFalse(self.work.exists())
        for target in (self.repo,self.repo/"inside",self.root):
            with self.assertRaises(eng.Refused):
                change.checkout(self.repo,self.base,target)
        (self.repo/"linked").symlink_to("sample.py")
        with self.assertRaises(eng.Refused):
            change.checkout(self.repo,self.save(),self.work)
        self.assertFalse(self.work.exists())

    def test_no_partial_write_on_ambiguous_or_invalid_edits(self):
        self.work.mkdir()
        sample = self.work/"sample"
        sample.write_text("aaa")
        for second in [dict(path="sample",before=q,content="x") for q in ("aa","absent")] + [
                dict(path="sample",content="\0"), dict(path="sample",content="a"*(2**21+1)),
                dict(path="sample",content="x",delete=True),dict(path="sample",content=None),
                dict(path="sample/child",content="x"),dict(path="other",content="replace"),
                dict(path="OTHER",content="replace"),dict(path="other/file",content="replace")]:
            with self.assertRaises(eng.Refused):
                change.apply_files(self.work,[dict(path="other",content="unchanged"),second])
            self.assertFalse((self.work/"other").exists())
            self.assertEqual(sample.read_text(),"aaa")

    def test_dangerous_and_automation_paths_and_links_are_refused(self):
        self.work.mkdir()
        (self.work/"link").symlink_to(self.repo, target_is_directory=True)
        (self.work/"file").symlink_to(self.first)
        os.link(self.first,self.work/"hard")
        (self.work/"binary").write_bytes(b"\xff")
        for name in ("",str(self.first),"../outside","a/../file","a//b","./x","a\\file","dir/x\n",
                     ".git/config","nested/.GIT/index",".GitHub/workflows/test.yml",
                     ".gitlab-ci.yml",".circleci/config.yml",".gitattributes",".gitmodules",
                     "Jenkinsfile","ci/verify.sh","link/sample.py","file","hard","binary"):
            with self.subTest(name=name), self.assertRaises(eng.Refused):
                change.apply_files(self.work,[dict(path=name,content="x")])
        self.assertEqual(self.first.read_text(),"alpha\nbeta\n")

    def test_reject_dirty_wrong_head_subject_and_no_op(self):
        change.checkout(self.repo,self.base,self.work)
        edits = [dict(path="sample.py",content="replacement")]
        for base, changes, subject in ((self.old,edits,"test"),(self.base,edits,"bad\nname"),
                                       (self.base,[],"test"),(self.base,[dict(path="sample.py",content=self.first.read_text())],"test")):
            with self.assertRaises(eng.Refused):
                change.commit(self.work,base,changes,subject=subject)
        (self.work/"sample.py").write_text("changed outside")
        with self.assertRaises(eng.Refused):
            change.commit(self.work,self.base,edits,subject="test")
        self.assertEqual(eng._head(self.work),self.base)
        self.assertEqual((self.work/"sample.py").read_text(),"changed outside")

    def test_source_and_modified_git_configuration_cannot_be_commit_targets(self):
        edits = [dict(path="sample.py",content="update")]
        with self.assertRaises(eng.Refused):
            change.commit(self.repo,self.base,edits,subject="test")
        change.checkout(self.repo,self.base,self.work)
        self.git(self.work,"config","user.name","Unrelated configuration")
        with self.assertRaises(eng.Refused):
            change.commit(self.work,self.base,edits,subject="test")
        self.assertEqual(self.first.read_text(),"alpha\nbeta\n")
        self.assertEqual(eng._head(self.work),self.base)

    def test_rejected_diff_does_not_leave_a_staged_change(self):
        change.checkout(self.repo,self.base,self.work)
        with patch.object(eng,"_MAX_PATCH",30), self.assertRaises(eng.Refused):
            change.commit(self.work,self.base,[dict(path="sample.py",content="update")],subject="test")
        self.assertEqual(self.git(self.work,"status","--porcelain"), b"")
        self.assertEqual(eng._head(self.work), self.base)

    def test_alternate_commit_hash_format(self):
        source = self.root/"sha256"
        source.mkdir()
        try:
            self.git(source,"init","--template=","--object-format=sha256","-q")
        except subprocess.CalledProcessError:
            self.skipTest("Git lacks SHA-256 support.")
        (source/"f.txt").write_text("first")
        self.git(source,"add","f.txt")
        self.git(source,"commit","-qm","fixture")
        base = eng._head(source)
        change.checkout(source,base,self.work)
        head = change.commit(self.work,base,[dict(path="f.txt",content="after")],subject="test")
        self.assertEqual(len(head),64)
        self.assertIn(b"+after",eng._diff(self.work,base,head))
