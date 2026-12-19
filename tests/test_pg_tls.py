"""Database identity selection, secret handling and pool lifetime without a server."""
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_inference, agent_model_pool, pg_tls, worker_readiness


def envelope(**updates):
    block = "-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----\n"
    return json.dumps(dict(host="db.invalid", port=5412, user="studio_app", dbname="studio",
                           ca=block, cert=block, key=block.replace("CERTIFICATE", "PRIVATE KEY")
                           .replace("fixture", "private-test-material")) | updates)


class Selection(TestCase):
    def test_explicit_selection_never_reopens_old_workspace(self):
        raw = envelope()
        for invalid in ("", None, "null", raw[:-1], raw[:-1]+',"port":443}',
                        envelope(port=True), envelope(port=0), envelope(port=65536),
                        envelope(host=""), envelope(host="/tmp"), envelope(host="a,b"),
                        envelope(host="db.invalid sslmode=disable"), envelope(host=1),
                        envelope(user=[]), envelope(dbname="a=b"), envelope(service="default"),
                        envelope(ca=""), envelope(cert=""), envelope(key="private-test-material")):
            for personal, prefix in ((False,"STUDIO"), (True,"AGENT")):
                env = {"DATABASE_URL":"old", "AGENT_DATABASE_URL":"personal",
                       prefix+"_DATABASE_MTLS":invalid}
                with self.assertRaisesRegex(ValueError,"^Invalid Postgres client certificate configuration.$"):
                    pg_tls.settings(env, personal=personal)

    def test_personal_and_studio_settings_never_cross(self):
        env = {"STUDIO_DATABASE_MTLS":envelope(), "AGENT_DATABASE_MTLS":envelope(dbname="operator"),
               "DATABASE_URL":"old", "AGENT_DATABASE_URL":"personal"}
        self.assertEqual(pg_tls.settings(env).dbname, "studio")
        self.assertEqual(pg_tls.settings(env, personal=True).dbname, "operator")
        del env["AGENT_DATABASE_MTLS"]
        self.assertEqual(pg_tls.settings(env,personal=True), "personal")
        del env["AGENT_DATABASE_URL"]
        self.assertIsNone(pg_tls.settings(env,personal=True))
        self.assertNotIn("private-test-material", repr(pg_tls.settings(env)))
        self.assertEqual(pg_tls.settings({"STUDIO_DATABASE_MTLS":envelope(host="::1")}).host,"::1")

    def test_direct_and_pooled_routes_cannot_resolve_storage_or_inbox_settings(self):
        for name in ("AGENT_DATABASE_MTLS","STUDIO_DATABASE_MTLS","AGENT_DATABASE_URL",
                     "DATABASE_URL","CLOUD_VAULT_KEY","AGENT_KEY","AGENT_INVITE_PASSWORD",
                     "CLOUD_INVITE_SMTP_PASSWORD"):
            declaration = json.dumps({"model":{"provider":"openai","keys":[name]}})
            with patch.dict(os.environ,{name:"fixture-is-not-a-model-key","AGENT_MODEL_POOLS":declaration}):
                for ref in (name,agent_model_pool.reference("model")):
                    self.assertEqual(agent_inference._credentials(None,ref,"openai:something"), ((),""))

    def test_bad_readiness_never_leaks_or_falls_back(self):
        env = dict(VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="build", CLOUD_API_MODEL="test-model",
                   STUDIO_DATABASE_MTLS="private-test-material", DATABASE_URL="sslmode=require")
        with patch.dict(os.environ,env,clear=True), patch("socket.socket.connect",side_effect=AssertionError):
            output = io.StringIO()
            self.assertEqual(worker_readiness.main(None,output,args=("--database",)),2)
            self.assertEqual(output.getvalue(),"unknown\n")


@skipUnless(find_spec("psycopg") and find_spec("psycopg_pool"),"Needs the cloud extra")
class PoolFiles(TestCase):
    def setUp(self):
        from psycopg.conninfo import conninfo_to_dict
        self.parse = conninfo_to_dict
        self.target = pg_tls.settings({"STUDIO_DATABASE_MTLS":envelope()})

    def test_valid_legacy_url_still_works(self):
        for mode in ("verify-full","verify-ca","require"):
            dsn = "host=db.invalid sslmode="+mode
            with pg_tls.connection_string(pg_tls.settings({"DATABASE_URL":dsn})) as value:
                self.assertEqual(value,dsn)
        with self.assertRaisesRegex(ValueError,"TLS"):
            pg_tls.settings({"DATABASE_URL":"host=db.invalid sslmode=prefer"})

    def check_files(self, dsn):
        options = self.parse(dsn)
        self.assertNotIn("private-test-material", dsn)
        self.assertNotIn("password", options)
        self.assertEqual(options["sslmode"], "verify-full")
        self.assertEqual(options["sslcertmode"], "require")
        self.assertEqual(options["gssencmode"], "disable")
        self.assertEqual((options["user"],options["host"],options["port"],options["dbname"]),
                         ("studio_app","db.invalid","5412","studio"))
        folder = Path(options["sslkey"]).parent
        self.assertEqual(folder.stat().st_mode & 0o777,0o700)
        for option, key in (("sslkey","key"),("sslrootcert","ca"),("sslcert","cert")):
            path=Path(options[option])
            self.assertEqual(path.parent,folder)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual(path.read_text(),getattr(self.target,key))
        return folder

    def test_pool_retains_files_for_reconnect_and_removes_after_close(self):
        from studio import pg_store
        with patch.object(pg_store, "ConnectionPool") as factory:
            first = pg_store.Pool(self.target)
            folder = self.check_files(factory.call_args.args[0])
            second = pg_store.Pool(self.target)
            other = self.check_files(factory.call_args.args[0])
            self.assertNotEqual(folder,other)
            factory.return_value.close.side_effect=lambda:self.assertTrue(folder.is_dir())
            first.close()
            first.close()
            self.assertFalse(folder.exists())
            self.assertTrue(other.is_dir())
            factory.return_value.close.side_effect=RuntimeError("interrupted")
            with self.assertRaises(RuntimeError):
                second.close()
            self.assertFalse(other.exists())

    def test_failed_open_cleans_up(self):
        from studio import pg_store
        with patch.object(pg_store, "ConnectionPool") as factory:
            factory.return_value.open.side_effect=RuntimeError
            with self.assertRaises(RuntimeError):
                pg_store.Pool(self.target)
            self.assertFalse(Path(self.parse(factory.call_args.args[0])["sslkey"]).parent.exists())

    def test_monitor_uses_the_same_identity_and_cleans_up_after_failed_read(self):
        env=dict(VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID="build",CLOUD_API_MODEL="test-model",
                 STUDIO_DATABASE_MTLS=envelope(),DATABASE_URL="sslmode=require")
        checked=[]
        def inspect(url,**kwargs):
            checked.append(self.check_files(url))
            raise OSError("read failure")
        with patch("psycopg.connect",side_effect=inspect),self.assertRaises(OSError):
            worker_readiness._database(env)
        self.assertEqual(len(checked),1)
        self.assertFalse(checked[0].exists())
