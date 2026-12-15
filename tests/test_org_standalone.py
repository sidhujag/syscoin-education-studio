"""Exercise the isolated organization, including owner pairing, without a listener."""

from email.message import Message
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import shlex
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from studio import __main__ as studio, codex_runner, local_session, org_runtime, org_standalone, org_store


ORG = "/api/private/organization"
OWNER = local_session.OWNER_PATH


class StandaloneOrganization(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME":str(self.home), "STUDIO_MODEL_PROVIDER":"api",
            "STUDIO_WORKERS":"unused", "STUDIO_MONITOR":"1", "STUDIO_SYNC_DOCS":"1"}, clear=True))
        for name in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen",
                     "studio.__main__.Swarm", "studio.__main__.model_provider", "studio.credentials.load_key",
                     "studio.credentials.load_postmill", "studio.credentials.load_x_mentions",
                     "studio.credentials.default_data", "studio.owner.manager_token", "studio.runtime.readiness"):
            self.enterContext(patch(name,side_effect=AssertionError(f"Unexpected standalone action: {name}")))
        self.model = self.enterContext(patch.object(codex_runner,"request",side_effect=AssertionError("No model.")))
        self.port = 8766
        self.data = self.home / "Owner's separate team"
        self.restart()

    def restart(self):
        self.app = studio.Studio(self.data,8,organization_only=True)

    def request(self, path, data=None, *, cookie="", bearer="", headers=None):
        """Run the real handler against a browser-shaped, in-memory request."""
        handler = studio.Handler.__new__(studio.Handler)
        handler.server = SimpleNamespace(app=self.app,server_port=self.port)
        handler.command = "GET" if data is None else "POST"
        handler.path = path
        handler.headers = Message()
        host = f"127.0.0.1:{self.port}"
        fields = {"Host":host,"Sec-Fetch-Site":"same-origin"}
        if data is not None:
            body = json.dumps(data).encode()
            handler.rfile = BytesIO(body)
            fields.update({"Content-Type":"application/json","Content-Length":str(len(body)),"Origin":"http://"+host})
        if cookie:
            fields["Cookie"] = cookie
        if bearer:
            fields["Authorization"] = "Bearer "+bearer
        for name,value in {**fields,**(headers or {})}.items():
            handler.headers[name] = value
        replies = []
        handler.send = lambda status,body,kind,headers=(): replies.append(
            (status,body,[v for k,v in headers if k=="Set-Cookie"]))
        handler.do_GET() if data is None else handler.do_POST()
        reply, = replies
        return reply

    def test_command_uses_own_folder_and_loopback_and_launches_only_organization_work(self):
        with patch("sys.argv",["studio","--organization-only"]),patch.object(studio,"StudioServer") as server, \
                patch.object(studio.threading,"Thread") as thread,patch("builtins.print") as output:
            instance = server.return_value.__enter__.return_value
            instance.server_port = self.port
            studio.main()
        server.assert_called_once_with(("127.0.0.1",8766),studio.Handler)
        self.assertEqual(instance.app.data,self.home/"Library/Application Support/Syscoin Education Studio/Organization")
        self.assertEqual(instance.app.workers,0)
        targets = [call.kwargs["args"][0] for call in thread.call_args_list]
        index = getattr(instance.app.swarm,"org_index",None)
        self.assertCountEqual(targets,[instance.app._organization,instance.app._inboxes]+([index.run] if index else []))
        self.assertIn("http://127.0.0.1:8766/",output.call_args.args[0])
        self.assertNotIn(instance.app.owner_token,str(output.call_args))
        self.assertNotEqual(instance.app.owner_token,self.app.owner_token)
        self.assertFalse((instance.app.data/"studio.sqlite").exists())
        self.assertFalse((instance.app.data/"manager-client.token").exists())
        self.model.assert_not_called()

    def test_standalone_rejects_credential_prompts_before_opening_any_store(self):
        folder = self.home/"unused"
        args = ["studio","--organization-only","--data",str(folder),"--ask-key"]
        with patch("sys.argv",args), patch("sys.stderr",StringIO()) as errors, \
                patch.object(studio.getpass,"getpass") as ask, self.assertRaises(SystemExit):
            studio.main()
        ask.assert_not_called()
        self.assertIn("Codex only",errors.getvalue())
        self.assertFalse(folder.exists())

    def test_stopped_start_resume_stop_and_persistence_without_a_real_model(self):
        def command(action):
            state = self.request(ORG,bearer=self.app.owner_token)[1]
            self.assertEqual(state["provider"],"codex")
            status,receipt,_ = self.request(ORG,dict(action=action,version=state["config"]["version"],
                request_id=action),bearer=self.app.owner_token)
            self.assertEqual(status,200)
            return receipt["enabled"]

        self.assertFalse(org_runtime.process_one(self.app.swarm))
        self.assertFalse(command("configure"))
        self.assertFalse(org_runtime.process_one(self.app.swarm))
        self.model.assert_not_called()
        self.assertTrue(command("start"))
        self.restart()

        def reply(task,model,context,schema,instructions,**options):
            self.assertEqual((task,model,context["you"]["id"]),("organization_turn","gpt-6.3-astra","coordinator"))
            result = dict(title="A first step",report="Check an example.",signal="progress",
                focus="",outlook="",memory="",revisit_minutes=60,read="",reference="",messages=[],
                deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
                project=dict(action="",id=0,title="",body="",status="",lead_id=""),team_lesson="",
                management=dict(action="",member_id="",rank="",role="",region="",reason=""))
            self.assertTrue(codex_runner._matches(result,schema))
            options["before_send"]()
            return result,(23,14)

        self.model.side_effect = reply
        self.assertTrue(org_runtime.process_one(self.app.swarm))
        self.assertFalse(command("stop"))
        self.restart()
        self.assertFalse(org_runtime.process_one(self.app.swarm))
        self.model.assert_called_once()
        state = self.request(ORG,bearer=self.app.owner_token)[1]
        self.assertFalse(state["config"]["enabled"])
        self.assertEqual(state["usage"]["calls"],1)
        self.assertEqual(state["coordinator"]["title"],"A first step")

    def test_non_dedicated_database_unrelated_files_and_links_are_refused(self):
        other = self.home/"other"
        other.mkdir()
        foreign = other/org_standalone.DATABASE
        org_store.init(foreign)
        foreign.chmod(0o600)
        with org_store.database(foreign,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1")
        with self.assertRaises(ValueError):
            studio.Studio(other,0,organization_only=True)
        self.assertFalse((other/"owner.token").exists())
        alias = self.home/"alias"
        alias.symlink_to(self.data)
        with self.assertRaises(ValueError):
            studio.Studio(alias,0,organization_only=True)
        for name in ("studio.sqlite","openai.key","manager-client.token"):
            with self.subTest(name=name):
                conflict = self.data/name
                conflict.touch()
                with self.assertRaises(ValueError):
                    self.restart()
                conflict.unlink()
        (self.data/"owner.token").unlink()
        (self.data/"owner.token").symlink_to(foreign)
        with self.assertRaises(ValueError):
            self.restart()
        self.model.assert_not_called()

    def test_only_the_organization_and_its_assets_and_owner_routes_are_served(self):
        self.assertEqual(self.request("/api/health")[1],{"ready":True,"organization_only":True})
        status,page,_ = self.request("/")
        self.assertEqual(status,200)
        self.assertEqual(page,self.request("/organization/")[1])
        self.assertIn("Separate team",page)
        self.assertNotIn('href="/manager/"',page)
        self.assertNotIn('href="/attention/"',page)
        for path in set(re.findall(r'(?:src|href)="(/[^"]*)"',page)):
            self.assertEqual(self.request(path)[0],200,path)
        for path in ("/api/state","/dashboard.js","/api/private/attention","/manager/","/api/private/manager",
                     "/api/private/organization/studio","/api/private/organization/sources",
                     "/api/private/manager/session","/api/private/organization/other","/api/outreach","/attention/"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path,bearer=self.app.owner_token)[0],404)
                self.assertEqual(self.request(path,{},bearer=self.app.owner_token)[0],404)
        self.assertEqual(self.request(ORG)[0],403)
        self.assertEqual(self.request(ORG,{"action":"start"})[0],403)
        self.assertEqual(self.request(ORG,headers={"Host":"wrong.invalid"},bearer=self.app.owner_token)[0],403)
        status,matches,_ = self.request(ORG+"/people?q=engineering",bearer=self.app.owner_token)
        self.assertEqual(status,200)
        self.assertTrue(matches["items"])
        self.model.assert_not_called()
        for route in ("","/people","/member","/notes","/work","/events","/replay","/projects"):
            self.assertEqual(self.request(ORG+route)[0],403)
            with patch.object(studio.organization,"read",return_value={}) as read:
                self.assertEqual(self.request(ORG+route,bearer=self.app.owner_token)[0],200)
                read.assert_called_once_with(self.app.swarm,route.lstrip("/"),{})

    def test_pairing_command_uses_the_right_workspace_cookie_names_and_no_bearer_in_browser(self):
        status,challenge,cookies = self.request(OWNER+"/session")
        self.assertEqual(status,200)
        code = challenge["unlock_code"]
        self.assertRegex(code,r"^[8-9A-F][0-9A-F]{7}$")
        self.assertNotIn(self.app.owner_token,str(challenge)+str(cookies))
        self.assertIn("HttpOnly; SameSite=Strict",cookies[0])
        pending = cookies[0].split(";",1)[0]
        argv = shlex.split(challenge["approval_command"].replace('"$HOME"',shlex.quote(str(self.home))))
        self.assertEqual(argv,["python3","-m","studio.local_session","approve",code,"--owner","--port","8766",
                               "--data",str(self.data)])
        self.assertEqual(self.request(OWNER+"/approve",{"code":code})[0],403)

        def approve(request,timeout):
            uri = urlsplit(request.full_url)
            self.assertEqual(uri.netloc,"127.0.0.1:8766")
            auth = request.get_header("Authorization")
            status,result,_ = self.request(uri.path,json.loads(request.data),bearer=auth.removeprefix("Bearer "))
            self.assertEqual(status,200)
            return BytesIO(json.dumps(result).encode())

        with patch("sys.argv",argv[2:]),patch.object(local_session,"build_opener") as opener,patch("builtins.print"):
            opener.return_value.open.side_effect = approve
            local_session.main()
        status,session,cookies = self.request(OWNER+"/session",cookie=pending)
        self.assertTrue(session["authenticated"])
        active = cookies[0].split(";",1)[0]
        self.assertEqual(self.request(ORG,cookie=active)[0],200)
        ordinary = local_session.OWNER_SESSION_COOKIE+"="+active.split("=",1)[1]
        self.assertEqual(self.request(ORG,cookie=ordinary)[0],403)
        self.assertEqual(self.request(ORG,cookie=active,headers={"Sec-Fetch-Site":"cross-site"})[0],403)
        self.port += 1
        self.assertEqual(self.request(ORG,cookie=active)[0],403)
        self.assertNotEqual(self.request(OWNER+"/session",cookie=pending)[2][0].split("=")[0],pending.split("=")[0])
        self.port -= 1
        self.assertEqual(self.request(OWNER+"/logout",{},cookie=active)[0],200)
        self.assertEqual(self.request(ORG,cookie=active)[0],403)

    def test_native_unlock_requires_local_confirmation_and_the_original_browser(self):
        _,challenge,cookies = self.request(OWNER+"/session")
        command = {"code":challenge["unlock_code"]}
        pending = cookies[0].split(";",1)[0]
        with patch.object(local_session,"native_confirmation",side_effect=(False,True)) as prompt:
            self.assertEqual(self.request(OWNER+"/unlock",command)[0],409)
            self.assertEqual(self.request(OWNER+"/unlock",command,cookie=pending)[0],403)
            status,session,cookies = self.request(OWNER+"/unlock",command,cookie=pending)
        self.assertEqual(prompt.call_args.args[1].label,"Organization")
        self.assertEqual(status,200)
        self.assertTrue(session["authenticated"])
        self.assertEqual(self.request(ORG,cookie=cookies[0].split(";",1)[0])[0],200)
        self.model.assert_not_called()
