from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from studio import attention, local_session, owner
from studio.__main__ import Handler, Studio


MANAGER = local_session.MANAGER_PATH
OWNER = local_session.OWNER_PATH


class LocalManagerSessionTests(unittest.TestCase):
    def setUp(self):
        data = TemporaryDirectory()
        self.addCleanup(data.cleanup)
        self.app = Studio(Path(data.name), 1)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.app = self.app
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, *, args=None, token=None, cookie=None, browser=True, headers=None):
        params = {}
        if method == "POST":
            params["Content-Type"] = "application/json"
            if browser:
                params["Origin"] = self.origin
            body = json.dumps(args if args is not None else {})
        else:
            if browser:
                params["Sec-Fetch-Site"] = "same-origin"
            body = None
        if token:
            params["Authorization"] = "Bearer " + token
        if cookie:
            params["Cookie"] = cookie
        params.update(headers or {})
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method, path, body, params)
            response = conn.getresponse()
            return response.status, json.loads(response.read()), response.headers.get_all("Set-Cookie", [])
        finally:
            conn.close()

    def pairing(self, scope=MANAGER):
        status, state, cookies = self.request("GET", scope + "/session")
        self.assertEqual(200, status)
        self.assertFalse(state["authenticated"])
        self.assertRegex(state["unlock_code"], r"^[A-F0-9]{8}$")
        self.assertEqual(1, len(cookies))
        self.assertIn("HttpOnly", cookies[0])
        self.assertIn("SameSite=Strict", cookies[0])
        return state["unlock_code"], cookies[0].split(";", 1)[0]

    def test_launcher_exchanges_bearer_for_scoped_cookie_and_logout_revokes(self):
        status, body, cookies = self.request("POST", MANAGER + "/session", token=self.app.manager_token)
        self.assertEqual(200, status)
        self.assertTrue(body["authenticated"])
        self.assertIsInstance(body["expires_at"], int)
        session = cookies[0]
        self.assertIn(f"Path={MANAGER}; Max-Age={local_session.SESSION_TTL}; HttpOnly; SameSite=Strict", session)
        self.assertNotIn(self.app.manager_token, json.dumps(body) + session)
        header = session.split(";", 1)[0]
        self.assertEqual(200, self.request("GET", MANAGER, cookie=header)[0])
        self.assertEqual(200, self.request("GET", MANAGER + "/inbox", cookie=header)[0])
        self.assertEqual(403, self.request("GET", "/api/private/attention", cookie=header)[0])
        self.assertEqual(403, self.request("POST", "/api/private/attention/action", cookie=header, args={"id":1,"action":"acknowledge"})[0])
        self.assertEqual(200, self.request("GET", "/api/private/attention", token=self.app.owner_token)[0])
        self.assertEqual(200, self.request("GET", MANAGER, browser=False, token=self.app.manager_token)[0])
        status, body, cookies = self.request("POST", MANAGER + "/logout", cookie=header)
        self.assertEqual(200, status)
        self.assertFalse(body["authenticated"])
        self.assertTrue(all("Max-Age=0" in value for value in cookies))
        self.assertEqual(403, self.request("GET", MANAGER, cookie=header)[0])

    def test_owner_cli_approval_only_claims_that_browser_and_origin(self):
        code, first = self.pairing()
        other_code, other = self.pairing()
        self.assertNotEqual(code, other_code)
        self.assertEqual(403, self.request("POST", MANAGER + "/approve", args={"code": code})[0])
        result = subprocess.run([sys.executable, "-m", "studio.local_session", "approve", code,
                                 "--port", str(self.server.server_port), "--data", str(self.app.data)],
                                capture_output=True, text=True, timeout=5, check=True)
        self.assertIn("Approved", result.stdout)
        self.assertNotIn(self.app.manager_token, result.stdout + result.stderr)
        self.assertFalse(self.request("GET", MANAGER + "/session", cookie=other)[1]["authenticated"])
        alias = f"localhost:{self.server.server_port}"
        self.assertFalse(self.request("GET", MANAGER + "/session", cookie=first,
                                      headers={"Host": alias, "Origin": "http://" + alias})[1]["authenticated"])
        status, body, cookies = self.request("GET", MANAGER + "/session", cookie=first)
        self.assertEqual(200, status)
        self.assertTrue(body["authenticated"])
        session = cookies[0].split(";", 1)[0]
        self.assertEqual(200, self.request("GET", MANAGER, cookie=session)[0])
        self.assertFalse(self.request("GET", MANAGER + "/session", cookie=first)[1]["authenticated"])
        self.assertEqual(404, self.request("POST", MANAGER + "/approve", browser=False, token=self.app.manager_token, args={"code": code})[0])

    def test_native_unlock_requires_original_nonce_and_positive_mac_authorization(self):
        code, cookie = self.pairing()
        with patch.object(local_session, "native_confirmation", return_value=False) as prompt:
            self.assertEqual(409, self.request("POST", MANAGER + "/unlock", args={"code": code})[0])
            prompt.assert_not_called()
            self.assertEqual(403, self.request("POST", MANAGER + "/unlock", cookie=cookie, args={"code": code})[0])
            prompt.assert_called_once_with(code)
        self.assertEqual(403, self.request("GET", MANAGER, cookie=cookie)[0])
        with patch.object(local_session, "native_confirmation", return_value=True) as prompt:
            status, state, cookies = self.request("POST", MANAGER + "/unlock", cookie=cookie, args={"code": code})
            self.assertEqual(200, status)
            self.assertTrue(state["authenticated"])
            prompt.assert_called_once_with(code)
        self.assertIn(local_session.SESSION_COOKIE, cookies[0])

    def test_cookie_is_origin_checked_and_expires_without_sliding(self):
        clock = [1_900_000_000]
        self.app.manager_sessions = local_session.ManagerSessions(clock=lambda: clock[0])
        status, payload, cookies = self.request("POST", MANAGER + "/session", token=self.app.manager_token)
        self.assertEqual(200, status)
        cookie = cookies[0].split(";", 1)[0]
        for headers in ({"Origin":"https://foreign.invalid"}, {"Sec-Fetch-Site":"same-site"}, {"Host":"invalid.invalid"}):
            self.assertEqual(403, self.request("GET", MANAGER, cookie=cookie, headers=headers)[0])
        self.assertEqual(403, self.request("GET", MANAGER, cookie=cookie, browser=False)[0])
        self.assertEqual(403, self.request("POST", MANAGER + "/admin", cookie=cookie, headers={"Origin":"https://foreign.invalid"})[0])
        clock[0] = payload["expires_at"] - 1
        self.assertEqual(200, self.request("GET", MANAGER, cookie=cookie)[0])
        clock[0] += 1
        self.assertEqual(403, self.request("GET", MANAGER, cookie=cookie)[0])

    def test_manager_launcher_uses_only_manager_credential(self):
        argv = ["owner", "--manager", "--data", str(self.app.data), "--port", str(self.server.server_port)]
        with patch.object(sys, "argv", argv), patch.object(owner.webbrowser, "open") as open_page:
            owner.main()
        location = open_page.call_args.args[0]
        self.assertTrue(location.endswith("/manager/#" + self.app.manager_token))
        self.assertNotIn(self.app.owner_token, location)

    def test_owner_exchange_cookie_authorizes_inbox_and_security_independently(self):
        self.assertEqual(403, self.request("POST", OWNER+"/session", token=self.app.manager_token)[0])
        status, payload, cookies = self.request("POST", OWNER+"/session", token=self.app.owner_token)
        self.assertEqual(200, status)
        self.assertTrue(payload["authenticated"])
        self.assertIn("Path=/api/private;", cookies[0])
        self.assertIn("HttpOnly; SameSite=Strict", cookies[0])
        self.assertNotIn(self.app.owner_token, cookies[0]+json.dumps(payload))
        owner_cookie = cookies[0].split(";",1)[0]
        self.assertTrue(owner_cookie.startswith(local_session.OWNER_SESSION_COOKIE+"="))
        self.assertTrue(self.request("GET", OWNER+"/session", cookie=owner_cookie)[1]["authenticated"])
        self.assertEqual(200, self.request("GET", "/api/private/attention", cookie=owner_cookie)[0])
        self.assertEqual(200, self.request("GET", "/api/private/items", cookie=owner_cookie)[0])
        self.assertEqual(403, self.request("GET", MANAGER, cookie=owner_cookie)[0])
        self.assertEqual(403, self.request("GET", "/api/private/items", token=self.app.manager_token,cookie=owner_cookie)[0])

        item = attention.enqueue(self.app.swarm.db_path, event_key="owner-session-test", title="Confirm the fixture",
                                 body="Review the known evidence.", require_owner=True)
        self.assertEqual(200, self.request("POST", "/api/private/attention/action",cookie=owner_cookie,
                                          args={"id":item,"action":"acknowledge"})[0])
        manager_cookie = self.request("POST",MANAGER+"/session",token=self.app.manager_token)[2][0].split(";",1)[0]
        self.assertEqual(403, self.request("GET", "/api/private/attention",cookie=manager_cookie)[0])
        forged = local_session.OWNER_SESSION_COOKIE + "=" + manager_cookie.split("=",1)[1]
        self.assertEqual(403, self.request("GET", "/api/private/items",cookie=forged)[0])
        status, payload, cleared = self.request("POST",OWNER+"/logout",cookie=owner_cookie)
        self.assertEqual(200,status)
        self.assertFalse(payload["authenticated"])
        self.assertTrue(all("Path=/api/private; Max-Age=0" in value for value in cleared))
        self.assertEqual(403, self.request("GET", "/api/private/attention",cookie=owner_cookie)[0])
        self.assertEqual(200, self.request("GET", MANAGER,cookie=manager_cookie)[0])

    def test_owner_cli_approval_claims_only_matching_nonce_and_origin(self):
        code, nonce = self.pairing(OWNER)
        _, other = self.pairing(OWNER)
        manager_code, _ = self.pairing(MANAGER)
        self.assertEqual(403,self.request("POST",OWNER+"/approve",args={"code":code})[0])
        self.assertEqual(403,self.request("POST",OWNER+"/approve",token=self.app.manager_token,args={"code":code},browser=False)[0])
        self.assertEqual(404,self.request("POST",OWNER+"/approve",token=self.app.owner_token,args={"code":manager_code},browser=False)[0])
        self.assertEqual(404,self.request("POST",MANAGER+"/approve",token=self.app.owner_token,args={"code":code},browser=False)[0])
        result = subprocess.run([sys.executable,"-m","studio.local_session","approve",code,"--owner",
                                 "--port",str(self.server.server_port),"--data",str(self.app.data)],
                                capture_output=True,text=True,timeout=5,check=True)
        self.assertIn("Approved",result.stdout)
        self.assertNotIn(self.app.owner_token,result.stdout+result.stderr)
        alias = f"localhost:{self.server.server_port}"
        self.assertFalse(self.request("GET",OWNER+"/session",cookie=nonce,
                                     headers={"Host":alias,"Origin":"http://"+alias})[1]["authenticated"])
        self.assertFalse(self.request("GET",OWNER+"/session",cookie=other)[1]["authenticated"])
        status, body, cookies = self.request("GET",OWNER+"/session",cookie=nonce)
        self.assertEqual(200,status)
        self.assertTrue(body["authenticated"])
        owner_cookie = cookies[0].split(";",1)[0]
        self.assertEqual(200,self.request("GET","/api/private/items",cookie=owner_cookie)[0])
        self.assertFalse(self.request("GET",OWNER+"/session",cookie=nonce)[1]["authenticated"])
        self.assertEqual(404,self.request("POST",OWNER+"/approve",args={"code":code},token=self.app.owner_token,browser=False)[0])

    def test_owner_native_confirmation_is_bound_to_nonce_and_names_owner_inbox(self):
        code, nonce = self.pairing(OWNER)
        with patch.object(local_session,"native_confirmation",return_value=True) as prompt:
            self.assertEqual(409,self.request("POST",OWNER+"/unlock",args={"code":code})[0])
            prompt.assert_not_called()
            self.assertEqual(200,self.request("POST",OWNER+"/unlock",cookie=nonce,args={"code":code})[0])
            prompt.assert_called_once_with(code,local_session.OWNER_SCOPE)
        with patch.object(local_session,"can_unlock",return_value=True), \
                patch.object(local_session.subprocess,"run",return_value=subprocess.CompletedProcess([],0)) as run:
            self.assertTrue(local_session.native_confirmation(code,local_session.OWNER_SCOPE))
        self.assertEqual(run.call_args.args[0][-2:],["Owner Inbox",code])

    def test_owner_cookie_rejects_cross_origin_and_expires(self):
        clock = [1_900_000_000]
        self.app.owner_sessions = local_session.BrowserSessions(clock=lambda:clock[0],scope=local_session.OWNER_SCOPE)
        status, payload, cookies = self.request("POST",OWNER+"/session",token=self.app.owner_token)
        self.assertEqual(200,status)
        cookie = cookies[0].split(";",1)[0]
        self.assertEqual(403,self.request("GET",OWNER+"/session",cookie=cookie,browser=False)[0])
        self.assertEqual(403,self.request("GET","/api/private/attention",cookie=cookie,headers={"Sec-Fetch-Site":"same-site"})[0])
        self.assertEqual(403,self.request("POST",OWNER+"/logout",cookie=cookie,headers={"Origin":"https://foreign.invalid"})[0])
        clock[0] = payload["expires_at"] - 1
        self.assertEqual(200,self.request("GET","/api/private/attention",cookie=cookie)[0])
        clock[0] += 1
        self.assertEqual(403,self.request("GET","/api/private/attention",cookie=cookie)[0])


if __name__ == "__main__":
    unittest.main()
