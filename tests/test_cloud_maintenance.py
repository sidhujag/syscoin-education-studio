"""Check retained source snapshot readers without central model or remote checkout."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from studio import cloud_snapshot, org_patch


class HistoricalSnapshot(TestCase):
    def test_snapshot_is_a_plain_git_pack_and_rejects_corruption(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        repo=root/"repo"; repo.mkdir()
        pack=root/"snapshot.pack"
        org_patch._git(repo,"init","-q","--template=","--object-format=sha1")
        (repo/"source.txt").write_text("private synthetic source")
        org_patch._git(repo,"add","source.txt")
        org_patch._git(repo,"commit","-qm","fixture")
        base=org_patch._git(repo,"rev-parse","HEAD").decode().strip()
        # Untracked local state must never be included as a Git object.
        (repo/".env").write_text("fixture-untracked-secret")
        cloud_snapshot.build(repo,base,pack)
        data=pack.read_bytes()
        self.assertEqual(data[:44],base.encode()+b"PACK")
        with patch.object(cloud_snapshot,"PACK",pack),patch.dict("os.environ",VERCEL_GIT_COMMIT_SHA=base):
            pin=cloud_snapshot.available("historical")
            self.assertTrue(cloud_snapshot.allowed(pin,deployment="historical"))
            self.assertFalse(cloud_snapshot.allowed(pin,deployment="different"))
            pack.write_bytes(base.encode()+b"NOT PACK")
            self.assertIsNone(cloud_snapshot.available("historical"))
        with self.assertRaises(ValueError):
            cloud_snapshot.build(repo,"f"*40,pack)
