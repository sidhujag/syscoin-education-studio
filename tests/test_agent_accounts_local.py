"""Restart, custody and concurrent revocation with a disposable operator directory."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_accounts as accounts, agent_cloud
from studio.agent import Agent
from tests.test_agent_accounts import LOGIN, PAT, UNSAFE, Provider, USER


class PersonalAccounts(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.root = os.urandom(32)
        self.env = dict(AGENT_ACCOUNT_SLOT="personal-one", AGENT_KEY=base64.b64encode(self.root).decode(),
                        AGENT_DATA_DIR=str(self.directory))
        self.enterContext(patch.dict(os.environ,self.env,clear=True))
        self.fleet = agent_cloud.Fleet(self.directory,self.root)
        self.person = Agent.create(self.fleet.slot("personal-one"),"One")
        Agent.create(self.fleet.slot("personal-two"),"Two")
        self.provider = Provider()
        self.enterContext(patch.object(accounts,"HTTPSConnection",self.provider))
        self.provider.responses = [USER]
        self.ref,request = accounts._add(self.person,"Private build alias","github",hours=1)
        self.assertEqual("verified",accounts._verify(self.person,self.ref,request,token=PAT,login=LOGIN)["outcome"])

    def test_cold_process_and_private_credentials(self):
        # A distinct process, empty working directory, same deployment, no
        # inherited in-memory Agent, mock adapter or team credentials.
        # A -c runner represents the checkout as ''. The child starts elsewhere.
        root = Path(__file__).resolve().parents[1]
        paths = [str(root), *(str(Path(p).resolve()) for p in sys.path if p)]
        env = dict(self.env, PYTHONPATH=os.pathsep.join(paths))
        with TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable,"-B","-s","-c", """
from unittest.mock import patch
from studio import agent_accounts as accounts
from tests.test_agent_accounts import PAT, Provider, USER
p = Provider()
p.responses = [USER]
with patch.object(accounts,'HTTPSConnection',p):
    row, = accounts.inventory()
    status = accounts.main(['verify',row['id']])
assert len(p.calls)==1 and p.calls[0][3]['Authorization']=='Bearer '+PAT
raise SystemExit(status)
"""],env=env,cwd=tmp,text=True,capture_output=True,timeout=35)
            self.assertEqual(0,result.returncode)
            self.assertEqual([],list(Path(tmp).iterdir()))
            receipt = json.loads(result.stdout)
            self.assertEqual("verified",receipt["outcome"])
            self.assertEqual(receipt["request_id"],accounts.inventory()[0]["request_id"])
            self.assertFalse(result.stderr)
            self.assertNotIn(self.env["AGENT_KEY"], result.stdout)
            self.assertNotIn(PAT,result.stdout)
        with patch.dict(os.environ,AGENT_ACCOUNT_SLOT="personal-two"):
            self.assertFalse(accounts.inventory())
            with self.assertRaises(accounts.Held):
                accounts.invoke(self.ref,"verify_identity")
        with patch.dict(os.environ,AGENT_KEY=base64.b64encode(os.urandom(32)).decode()):
            with self.assertRaises(accounts.Held):
                accounts.inventory()
        data = self.person.path.file.read_bytes()
        self.assertTrue(data.startswith(b"SQLite format 3"))
        for value in (self.root, PAT.encode(), LOGIN.encode(), UNSAFE.encode(),
                      b"Private build alias", self.ref.encode()):
            self.assertNotIn(value, data)
            self.assertNotIn(value.hex().encode(), data)

    def test_listing_and_export_do_not_open_or_transfer_credentials(self):
        extra, _ = accounts._add(self.person, "Service recovery", "recovery", value=UNSAFE)
        with self.person.store(write=True) as db:
            foreign = accounts._account(db, self.person, extra)["material"]
            db.execute("UPDATE private_accounts SET material=? WHERE provider='github'", (foreign,))
        listed = accounts.inventory()
        self.assertEqual([(item["id"],item["label"]) for item in listed],
                         [(self.ref,"Private build alias"),(extra,"Service recovery")])
        self.assertEqual(accounts.invoke(self.ref,"verify_identity")["outcome"], "held")
        self.assertEqual(len(self.provider.calls), 1)
        archive = self.directory / "transfer"
        self.person.export(archive)
        for data in (self.person.path.file.read_bytes(), archive.read_bytes()):
            for item in (extra, self.ref, "Service recovery", UNSAFE, PAT):
                self.assertNotIn(item.encode(), data)
        Agent.restore(self.fleet.slot("restored"), archive)
        with patch.dict(os.environ, AGENT_ACCOUNT_SLOT="restored"):
            self.assertFalse(accounts.inventory())

    def test_private_labels_cannot_be_exchanged_between_accounts(self):
        extra, _ = accounts._add(self.person, "Deploy", "github", hours=1)
        with self.person.store(write=True) as db:
            other = accounts._account(db, self.person, extra)
            target = accounts._account(db, self.person, self.ref)
            db.execute("UPDATE private_accounts SET details=? WHERE id=?", (other["details"],target["id"]))
        with self.assertRaises(accounts.Held):
            accounts.inventory()
        self.assertEqual(len(self.provider.calls), 1)

    def test_shared_database_settings_cannot_select_an_accounts_directory(self):
        with patch.dict(os.environ, {"AGENT_DATABASE_MTLS":"external-fixture", "DATABASE_URL":"outside"}):
            self.assertEqual(accounts.inventory()[0]["id"],self.ref)
            del os.environ["AGENT_DATA_DIR"]
            with self.assertRaises(accounts.Held):
                accounts.inventory()

    def test_revoke_on_another_connection_while_waiting_for_provider(self):
        entered,done = Event(),Event()
        def delayed():
            entered.set()
            if not done.wait(8):
                raise TimeoutError()
        self.provider.after = delayed
        self.provider.responses = [USER]
        with ThreadPoolExecutor(max_workers=1) as threads:
            call = threads.submit(accounts.invoke,self.ref,"verify_identity")
            try:
                self.assertTrue(entered.wait(8))
                self.assertEqual("checking",accounts.inventory()[0]["status"])
                with self.assertRaises(accounts.Held):
                    accounts.invoke(self.ref,"verify_identity")
                accounts._revoke(self.person,self.ref)
            finally:
                done.set()
            self.assertEqual("held",call.result(timeout=10)["outcome"])
        self.assertEqual("revoked",accounts.inventory()[0]["status"])
        self.assertEqual(2,len(self.provider.calls))
        with self.person.store() as db:
            self.assertNotIn(PAT.encode(),db.serialize())
