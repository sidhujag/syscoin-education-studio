"""Real encrypted actor-local snapshots on disposable native PostgreSQL."""
from contextlib import nullcontext, redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs
import warnings

from studio import agent_accounts as accounts, agent_cloud, agent_models
from studio.agent import Agent
from studio.agent_connector import Studio


NOW = 1_800_000_000
LOGIN = "synthetic-owner"
CLIENT = "synthetic-client"
PAT = "github_pat_" + "synthetic_credential_one"
TOKEN = "gho_synthetic_credential_two"
DEVICE = "0a"*20
USER_CODE = "BEEF-BEAD"
UNSAFE = "synthetic-private-provider-result"
USER = {"login":LOGIN, "id":77, "email":UNSAFE}
CHALLENGE = dict(device_code=DEVICE, user_code=USER_CODE, interval=5, expires_in=900,
                 verification_uri="https://github.com/login/device")
ACCESS = dict(token_type="bearer", access_token=TOKEN, scope="")


class Provider:
    """Script one response per request and allow interruption at either end."""
    def __init__(self):
        self.calls = []
        self.responses = []
        self.before = self.after = lambda: None
        self.scope = ""
        self.status = 200

    def __call__(self, host, *, timeout):
        self.host = host
        return self

    def set_debuglevel(self, level):
        assert level == 0

    def connect(self):
        self.before()

    def request(self, method, path, *, headers, body):
        assert self.auto_open is False
        self.calls.append((self.host, method, path, headers, body))

    def getresponse(self):
        self.after()
        return nullcontext(self)

    def getheader(self, key):
        assert key == "X-OAuth-Scopes"
        return self.scope

    def read(self, limit):
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return (reply if type(reply) is bytes else json.dumps(reply).encode())[:limit]

    def close(self):
        pass


class Terminal(StringIO):
    def isatty(self):
        return True

    def close(self):
        pass


class Accounts(unittest.TestCase):
    def setUp(self):
        for call in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(call, side_effect=AssertionError("Offline only")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        # Import at fixture setup, not module load: provider constants and
        # environment safety tests are also used without a database.
        from tests.native_pg_fixture import native_pool
        self.encrypted = native_pool(self)
        self.key = os.urandom(32)
        self.fleet = agent_cloud.Fleet(self.encrypted,self.key)
        self.agent = Agent.create(self.fleet.slot("one"), "Personal")
        self.other = Agent.create(self.fleet.slot("two"), "Aster", actor="coordinator")
        self.enterContext(patch.dict(os.environ, AGENT_ACCOUNT_SLOT="one", AGENT_GITHUB_CLIENT_ID=CLIENT))
        self.enterContext(patch.object(agent_cloud,"deployment",side_effect=lambda: nullcontext(self.fleet)))
        self.provider = Provider()
        self.enterContext(patch.object(accounts,"HTTPSConnection",self.provider))
        self.now, self.waits = NOW, []
        self.enterContext(patch.object(accounts,"time",side_effect=lambda:self.now))
        self.enterContext(patch.object(accounts,"sleep",side_effect=self.wait))
        self.tty = Terminal()
        self.enterContext(patch.object(accounts,"open",create=True,return_value=self.tty))
        self.enterContext(patch("sys.stdin",Terminal()))

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds

    def clean(self, data, *, challenge=False):
        if not isinstance(data, bytes):
            data = str(data).encode()
        for value in (PAT, TOKEN, DEVICE, LOGIN, UNSAFE, self.key, "" if challenge else USER_CODE):
            if value:
                self.assertFalse((value.encode() if type(value) is str else value) in data)

    def cli(self,*args,secret=(),code=0):
        out,err = StringIO(), StringIO()
        with patch.object(accounts,"getpass",side_effect=secret), redirect_stdout(out), redirect_stderr(err):
            try:
                status = accounts.main(list(args))
            except SystemExit as exc:
                status = exc.code
        self.clean(out.getvalue()+err.getvalue())
        self.clean(self.tty.getvalue(),challenge=True)
        self.assertEqual(code,status,err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def connect(self, *, token=True, code=0, label="Build"):
        values = [label,LOGIN]
        if token:
            values.append(PAT)
        return self.cli("connect","github","--hours","2","--confirm",*(["--token"] if token else []),
                        secret=values,code=code)

    def connected(self):
        self.provider.responses = [USER]
        receipt = self.connect()
        self.assertEqual("verified",receipt["outcome"])
        row, = (item for item in self.cli("list") if item["status"] != "revoked")
        self.assertEqual(set(row),{"id","label","status","actions","provider","request_id","expires"})
        self.assertEqual((receipt["request_id"],"connected",["verify_identity"],NOW+7200),
                         (row["request_id"],row["status"],row["actions"],row["expires"]))
        return row["id"]

    def test_cold_use_and_revoke(self):
        self.assertEqual([],accounts.inventory())
        ref = self.connected()
        self.fleet = agent_cloud.Fleet(self.encrypted,self.key)
        self.provider.responses = [USER]
        reply = self.cli("verify",ref)
        self.assertEqual({"request_id","outcome"},set(reply))
        self.assertEqual("verified",reply["outcome"])
        self.assertEqual(2,len(self.provider.calls))
        for host,method,path,headers,body in self.provider.calls:
            self.assertEqual((host,method,path,body),("api.github.com","GET","/user",None))
            self.assertEqual("Bearer "+PAT,headers["Authorization"])
        self.assertEqual("revoked",self.cli("revoke",ref,"--confirm")["status"])
        self.cli("verify",ref,code=1)
        self.assertEqual([],accounts.inventory()[0]["actions"])
        self.assertEqual(2,len(self.provider.calls))
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM private_accounts WHERE material IS NOT NULL").fetchone())
            self.assertNotIn(PAT.encode(),db.serialize())

    def test_no_handle_or_cross_owner_authority(self):
        ref = self.connected()
        for name in ("Build", LOGIN, self.agent.identity):
            with self.assertRaises(accounts.Held):
                accounts.invoke(name,"verify_identity")
        with self.assertRaises(accounts.Held):
            accounts.invoke(ref,"read_private_data")
        with patch.dict(os.environ, AGENT_ACCOUNT_SLOT="two"):
            self.assertEqual([],accounts.inventory())
            self.cli("verify",ref,code=1)
            self.cli("revoke",ref,"--confirm",code=1)
        self.assertEqual("connected",accounts.inventory()[0]["status"])
        self.fleet = agent_cloud.Fleet(self.encrypted,os.urandom(32))
        with self.assertRaises(accounts.Held):
            accounts.inventory()
        self.cli("verify",ref,code=1)
        self.assertEqual(1,len(self.provider.calls))

    def test_device_authorization_then_restart(self):
        self.provider.responses = [CHALLENGE, {"error":"authorization_pending"},
                                   {"error":"slow_down","interval":12}, ACCESS, USER, USER]
        self.assertEqual("verified",self.connect(token=False)["outcome"])
        self.assertEqual([5,5,12],self.waits)
        self.assertIn(USER_CODE,self.tty.getvalue())
        self.assertEqual("verified",accounts.invoke(accounts.inventory()[0]["id"],"verify_identity")["outcome"])
        initial,*calls = self.provider.calls
        self.assertEqual(("github.com","POST","/login/device/code"),initial[:3])
        self.assertEqual({"client_id":[CLIENT],"scope":[""]},parse_qs(initial[4].decode(),keep_blank_values=True))
        self.assertEqual(5,len(calls))
        for host,method,path,headers,body in calls[:3]:
            self.assertEqual(("github.com","POST","/login/oauth/access_token"),(host,method,path))
            self.assertEqual({"client_id":[CLIENT],"device_code":[DEVICE],
                              "grant_type":["urn:ietf:params:oauth:grant-type:device_code"]},parse_qs(body.decode()))
            self.assertNotIn("Authorization",headers)
        for call in calls[3:]:
            self.assertEqual("Bearer "+TOKEN,call[3]["Authorization"])
        with self.agent.store() as db:
            data = db.serialize()
            for value in (DEVICE,USER_CODE,UNSAFE,LOGIN):
                self.assertNotIn(value.encode(),data)

    def test_wrong_destination_scope_or_expired_device_cannot_authorize(self):
        trials = [
            ([dict(CHALLENGE,verification_uri="https://other.invalid/")],1),
            ([dict(CHALLENGE,user_code="unexpected")],1),
            ([dict(CHALLENGE,expires_in=6),{"error":"authorization_pending"}],2),
            ([CHALLENGE,dict(ACCESS,scope="repo")],2),
            ([CHALLENGE,{"error":"access_denied"}],2),
            ([CHALLENGE,ACCESS,dict(USER,login="wrong")],3),
        ]
        for number,(responses,expected) in enumerate(trials):
            with self.subTest(trial=number):
                self.provider.calls.clear()
                self.provider.responses = responses
                result = self.connect(token=False,code=1,label="Test "+str(number))
                self.assertEqual("held",result["outcome"])
                self.assertEqual(expected,len(self.provider.calls))
                self.assertEqual([],accounts.inventory()[-1]["actions"])
        with self.agent.store() as db:
            self.clean(db.serialize())

    def test_untrusted_payloads_cannot_escape_or_choose_the_destination(self):
        trials = [(302,"",USER),(401,"",USER),(200,"repo",USER),
                  (200,"",OSError(PAT)),(200,"",b"<script>"+TOKEN.encode()),(200,"",b"x"*65537)]
        for number,(status,scope,data) in enumerate(trials):
            self.provider.status, self.provider.scope = status, scope
            self.provider.responses = [data]
            with self.assertNoLogs():
                self.connect(code=1,label="Failure "+str(number))
        self.assertEqual(len(trials),len(self.provider.calls))
        self.assertTrue(all(call[:3]==("api.github.com","GET","/user") for call in self.provider.calls))
        self.cli("connect","https://other.invalid/"+TOKEN,"--confirm",code=2)
        self.cli("connect","github","--token",PAT,"--confirm","--hours","2",code=2)
        self.assertFalse(any(r["actions"] for r in accounts.inventory()))

    def test_identity_change_and_expiry_fail_closed(self):
        ref = self.connected()
        self.provider.responses = [dict(USER,id=78)]
        self.assertEqual("held",self.cli("verify",ref,code=1)["outcome"])
        self.cli("verify",ref,code=1)
        self.cli("revoke",ref,"--confirm")
        newer = self.connected()
        self.assertNotEqual(newer,ref)
        self.cli("verify",ref,code=1)
        self.now += 7200
        self.assertEqual("expired",accounts.inventory()[-1]["status"])
        self.cli("verify",newer,code=1)
        self.assertEqual(3,len(self.provider.calls))

    def test_revoke_before_dispatch(self):
        ref = self.connected()
        self.provider.before = lambda: accounts._revoke(self.agent,ref)
        self.assertEqual("held",self.cli("verify",ref,code=1)["outcome"])
        self.assertEqual("revoked",accounts.inventory()[0]["status"])
        self.assertEqual(1,len(self.provider.calls))

    def test_revoke_after_dispatch_before_receipt(self):
        ref = self.connected()
        self.provider.after = lambda: accounts._revoke(self.agent,ref)
        self.provider.responses = [USER]
        self.assertEqual("held",self.cli("verify",ref,code=1)["outcome"])
        self.assertEqual("revoked",accounts.inventory()[0]["status"])
        self.assertEqual(2,len(self.provider.calls))

    def test_agent_pause_interrupts_device_poll(self):
        self.provider.responses = [CHALLENGE]
        with patch.object(accounts,"sleep",side_effect=lambda _:self.agent.pause()):
            self.connect(token=False,code=1)
        self.agent.resume()
        self.assertEqual([],accounts.inventory()[0]["actions"])
        self.assertEqual(1,len(self.provider.calls))

    def test_device_expires_during_handshake(self):
        self.provider.responses = [dict(CHALLENGE,expires_in=6), ACCESS, USER]
        def delay():
            if self.provider.calls:
                self.now += 1
        self.provider.before = delay
        self.connect(token=False,code=1)
        self.assertEqual(1,len(self.provider.calls))
        self.assertEqual("held",accounts.inventory()[0]["status"])

    def test_provider_can_shorten_the_local_grant(self):
        self.provider.responses = [CHALLENGE,dict(ACCESS,expires_in=30,refresh_token=UNSAFE),USER]
        self.connect(token=False)
        row, = accounts.inventory()
        self.assertEqual(self.now+30,row["expires"])
        self.now += 30
        self.cli("verify",row["id"],code=1)
        self.assertEqual(3,len(self.provider.calls))
        with self.agent.store() as db:
            self.assertNotIn(UNSAFE.encode(),db.serialize())

    def test_duplicate_alias_and_overlapping_check_cannot_send_twice(self):
        ref = self.connected()
        self.connect(label="build",code=1)
        observations = []
        def reenter():
            observations.append(accounts.inventory()[0]["status"])
            with self.assertRaises(accounts.Held):
                accounts.invoke(ref,"verify_identity")
        self.provider.before = reenter
        self.provider.responses = [USER]
        reply = accounts.invoke(ref,"verify_identity")
        self.assertEqual(["checking"],observations)
        self.assertEqual("verified",reply["outcome"])
        self.assertEqual(2,len(self.provider.calls))

    def test_interrupted_authorization_does_not_auto_resume(self):
        self.provider.responses = [CHALLENGE]
        with patch.object(accounts,"sleep",side_effect=KeyboardInterrupt):
            self.connect(token=False,code=1)
        row, = accounts.inventory()
        self.assertEqual("authorizing",row["status"])
        self.now += 900
        self.assertEqual("held",accounts.inventory()[0]["status"])
        self.cli("verify",row["id"],code=1)
        self.cli("revoke",row["id"],"--confirm")
        self.assertEqual(1,len(self.provider.calls))
        with self.agent.store() as db:
            self.clean(db.serialize())

    def test_only_private_terminal_and_independent_encrypted_slot_can_write(self):
        with patch("sys.stdin",StringIO()):
            self.connect(code=1)
        def unsafe(*args,**kwargs):
            warnings.warn("Echo unavailable", accounts.GetPassWarning)
            return UNSAFE
        self.cli("store","api-key","--confirm",secret=unsafe,code=1)
        local = Agent.create(self.root/"local", "Local")
        with self.assertRaises(accounts.Held):
            accounts._add(local,"Key","api-key",value=TOKEN)
        self.clean(local.path.read_bytes())
        with self.assertRaises(accounts.Held):
            with patch.object(self.fleet, "slot",return_value=local.path):
                accounts.inventory()
        with self.agent.store(write=True) as db:
            db.execute("CREATE TABLE arrival_operator(profile,public_key)")
        self.connect(code=1)
        self.assertFalse(self.provider.calls)

    def test_private_material_absent_from_model_knowledge_studio_and_export(self):
        ref = self.connected()
        for kind in ("api-key","password","recovery"):
            record = self.cli("store",kind,"--confirm",secret=(kind+" example",UNSAFE))
            self.cli("verify",record["id"],code=1)
        self.assertEqual(1,len(self.provider.calls))
        with self.encrypted.connection() as pg:
            self.assertEqual({"agent_snapshots", "agent_snapshot_blocks"},
                {row[0] for row in pg.execute("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()")})
            for row in pg.execute("""SELECT slot,seal FROM agent_snapshots
                                      UNION ALL SELECT slot,payload FROM agent_snapshot_blocks"""):
                for value in row:
                    self.clean(bytes(value))
        self.clean(self.agent.inspect())
        self.assertFalse(self.agent.recall("GitHub Build"))
        goal = self.agent.goal("Which package failed?",text="Linking failed.")
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            result = self.agent.run(goal=goal)
        self.assertEqual("completed",result["state"])
        self.assertTrue(model.called)
        self.clean(model.call_args_list)
        from tests.native_pg_fixture import native_workspace
        from tests.native_signed_checks import stored_text
        workspace = self.enterContext(native_workspace("demo",now=NOW))
        team = Studio(workspace,"auxpow",clock=lambda:NOW)
        team.authorize(self.agent,kinds=["result"],expires=NOW+100)
        self.agent.connect(team)
        with self.assertRaises(accounts.Held):
            accounts._add(self.agent,"Key","api-key",value=TOKEN)
        with self.assertRaises(ValueError):
            self.agent.share("memory",ref)
        self.agent.share("result",goal)
        self.assertEqual("shared",self.agent.sync()[0]["state"])
        def shared_data():
            with workspace.org_database() as db:
                data = stored_text(db).encode()
            self.clean(data)
            # Native row JSON renders BYTEA as hex. Check those representations
            # too, preserving the original raw shared-storage exclusion check.
            for value in (PAT, TOKEN, DEVICE, LOGIN, UNSAFE, USER_CODE, ref):
                self.assertNotIn(value.encode().hex().encode(), data)
            self.assertNotIn(self.key.hex().encode(),data)
            return data
        shared_data()
        path = self.root/"transfer"
        self.agent.export(path,include_outgoing=True)
        for data in (path.read_bytes(),shared_data(),str(self.agent.inspect()).encode()):
            self.clean(data)
            self.assertNotIn(ref.encode(),data)
            self.assertNotIn(b"private_accounts",data)
        restored = Agent.restore(self.fleet.slot("restored"),path)
        self.assertEqual(self.agent.identity,restored.identity)
        with patch.dict(os.environ,AGENT_ACCOUNT_SLOT="restored"):
            self.assertFalse(accounts.inventory())
            self.cli("verify",ref,code=1)
