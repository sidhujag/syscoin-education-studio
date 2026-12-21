"""Private Apps navigation through real owner and signed worker handlers, fake AgentMail."""
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import unquote

from studio import app_mail, app_native, cloud_mail, org_apps, org_mail, org_correspondence as mail, org_store as store
from tests import test_app_worker_mail as worker, test_org_outbound as fixture


class MailActions(TestCase):
    def setUp(self):
        self.w = w = worker.WorkerMail()
        self.addCleanup(w.doCleanups)
        w.setUp()

    def portal(self, **data):
        response = self.w.f.http.post("/api/studio?op=apps", json=data, headers={
            "Origin": self.w.s.config.origin, "X-Studio-Request": "1"})
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["item"]

    def read(self, name="inboxes", **args):
        return self.portal(**self.w.owner_fields(name, **args))

    def link(self, result, name, row=None):
        matches = [a for a in result.get("actions", []) if a["tool"]["name"] == name
                   and (row is None or row == a.get("row"))]
        self.assertEqual(len(matches), 1)
        action = matches[0]
        self.assertTrue(action["target"].isprintable())
        self.assertTrue(0 < len(action["target"]) <= 360)
        self.assertLessEqual(action["arguments"].keys(), {"selection", "id", "kind", "cursor", "query"})
        self.assertEqual(action["tool"]["fresh"], action["tool"]["effect"] == "change")
        return action

    def request(self, link, **values):
        args = dict(link["arguments"], **values)
        data = self.w.owner_fields(link["tool"]["name"], **args)
        self.assertEqual(data["version"], link["tool"]["version"])
        return data

    def follow(self, link, **values):
        return self.portal(**self.request(link, **values))

    def permission(self, link):
        return self.request(link, confirm=True, hours=2, day_limit=1, max_micros=7, limit_micros=7,
                            included=False, evidence="Receipt", remedy="Correct the reply")

    def grant(self, link):
        return self.portal(**self.permission(link))

    def test_owner_tools_require_exact_confirmation_and_never_appear_for_a_worker(self):
        w = self.w
        w.approve()
        with w.f.db(True) as db:
            owner = app_native.Context(db, w.f.now, "owner", service=w.s, deployment=w.s.config.deployment)
            signer = app_native.Context(db, w.f.now, "coordinator", service=w.s, deployment=w.s.config.deployment,
                                        row=org_apps.placement(db, "coordinator"))
            writes = {t.name: t for t in app_mail.offer(owner) if t.write}
            self.assertEqual(set(writes), {"cancel", "withdraw", "open_inbox", "stop_inbox", "grant_read",
                                           "revoke_read", "confirm_contact", "grant_mail"})
            self.assertFalse(set(writes).intersection(t.name for t in app_mail.offer(signer)))
            before = db.total_changes
            for tool in writes.values():
                self.assertTrue(tool.fresh)
                with self.assertRaises(PermissionError):
                    tool.handler(signer, {"confirm": True})
                for value in (False, None, 1, "true"):
                    with self.assertRaises(ValueError):
                        tool.handler(owner, {"confirm": value})
            self.assertEqual(before, db.total_changes)
        self.assertFalse(w.posts)

    def test_team_account_approves_only_one_member_and_no_send(self):
        w = self.w
        w.configure(2, False)
        w.slot = "agentmail"
        w.configure()
        other, member = w.place_other()
        result = self.read()
        self.assertEqual(len(result["actions"]), 2)
        i = next(i for i, item in enumerate(result["data"]["items"]) if item["seat"] == member)
        link = self.link(result, "open_inbox", i)
        self.assertIn("Lee Hart", link["target"])
        self.assertIn("Team AgentMail", link["target"])
        self.assertIn(member, link["target"])
        self.assertEqual(link["arguments"], dict(selection=result["data"]["items"][i]["selection"]))
        with self.assertRaises(ValueError):
            w.owner(**self.request(link))
        self.assertFalse(w.requests or w.key.called)
        request = self.request(link, confirm=True, hours=48)
        approved = self.portal(**request)
        self.assertEqual(approved["data"]["expires"], w.f.now + 48*3600)
        self.assertIn("expires", approved["timestamps"])
        self.assertNotIn("data", self.portal(**request))
        w.f.now += 1
        for _ in range(3):
            cloud_mail.tick(w.s, clock=w.clock)
        self.assertEqual(w.requests.count("/v0/inboxes"), 1)
        self.assertFalse(w.client().catalog()["items"])
        w.f.agent = other
        self.assertFalse(w.worker("mail_status")["data"]["permissions"])
        grant = self.link(self.read(), "grant_mail")
        self.assertIn(member, grant["target"])
        self.assertIn("Lee Hart", grant["target"])
        self.assertIn("Replies", grant["target"])
        self.grant(grant)
        self.assertEqual(w.worker("mail_status")["data"]["permissions"], ["email_reply"])
        self.assertFalse(w.posts)

    def test_off_describes_the_actual_scope_to_each_caller(self):
        owner, = self.w.owner(action="catalog")["items"]
        self.assertEqual(owner["off_label"], "Turn off all worker inboxes")
        self.assertIn("every independent worker", owner["off_notice"])
        self.assertFalse(self.w.requests)
        self.w.approve()
        worker, = self.w.client().catalog()["items"]
        self.assertEqual(worker["off_label"], "Turn off my inbox")
        self.assertIn("your inbox approval", worker["off_notice"])
        self.assertNotIn("every independent worker", worker["off_notice"])

    def test_open_requires_current_owner_and_connection(self):
        link = self.link(self.read(), "open_inbox")
        self.assertIn("Dedicated AgentMail", link["target"])
        request = self.request(link, confirm=True)
        self.w.s.identity.validate.side_effect = lambda token, fresh=False: None if fresh else self.w.f.user
        with self.assertRaises(PermissionError):
            self.w.owner(**request)
        self.w.s.identity.validate.side_effect = None
        self.w.configure(2)
        with self.assertRaises(store.Conflict):
            self.w.owner(**request)
        self.assertNotEqual(link["arguments"], self.link(self.read(), "open_inbox")["arguments"])
        self.assertFalse(self.w.requests or self.w.key.called)

    def test_stale_grant_and_stop_cannot_transfer_to_rechecked_inbox(self):
        w = self.w
        w.approve()
        result = self.read()
        grant = self.link(result, "grant_mail")
        stop = self.link(result, "stop_inbox")
        self.assertEqual(stop["arguments"], dict(id=w.inbox))
        self.assertIn(f"Inbox #{w.inbox}", stop["target"])
        self.follow(stop, confirm=True)
        again = self.link(self.read(), "open_inbox")
        self.assertIn("Recheck", again["label"])
        self.follow(again, confirm=True)
        w.f.now += 1
        cloud_mail.tick(w.s, clock=w.clock)
        with self.assertRaises(store.Conflict):
            w.owner(**self.request(stop, confirm=True))
        with self.assertRaises(store.Conflict):
            w.owner(**self.permission(grant))
        self.assertNotEqual(grant["arguments"], self.link(self.read(), "grant_mail")["arguments"])
        self.assertFalse(w.worker("mail_status")["data"]["permissions"])

    def test_separate_opt_in_grant_and_withdraw_pending_contact(self):
        w = self.w
        w.approve()
        before = len(w.requests)
        opt = self.link(self.read(), "confirm_contact")
        self.assertIn(fixture.SENDER, opt["target"])
        self.assertEqual(opt["arguments"], dict(id=w.option("confirm_contact")["id"]))
        self.assertEqual(len(w.requests), before)
        record = self.follow(opt, name="Lea", purpose="Answer question", hours=1, confirm=True)["data"]
        self.assertFalse(w.worker("mail_status")["data"]["permissions"])
        result = self.read()
        i = next(i for i, item in enumerate(result["data"]["items"]) if item.get("action") == "email_send")
        grant = self.link(result, "grant_mail", i)
        self.assertIn(f"Contact #{record['id']}", grant["target"])
        self.assertIn(fixture.SENDER, grant["target"])
        self.assertIn("consent_expires", result["timestamps"])
        self.grant(grant)
        self.assertEqual(w.worker("mail_status")["data"]["permissions"], ["email_send"])
        w.submit(w.review("email_send"))
        records = self.read("search")
        for i, item in enumerate(records["data"]["items"]):
            link = self.link(records, "read", i)
            self.assertEqual(link["arguments"], dict(id=item["id"], kind=item["kind"]))
            self.assertEqual(self.follow(link)["data"], item)
        withdraw = self.link(records, "withdraw")
        self.assertIn(fixture.SENDER, withdraw["target"])
        self.assertNotIn("Answer question", withdraw["target"])
        self.follow(withdraw, confirm=True)
        self.assertEqual(w.status(), "cancelled")
        self.assertFalse(w.posts or w.deliver())
        self.assertEqual({a["tool"]["name"] for a in self.read("search")["actions"]}, {"read"})

    def test_cancel_only_before_submission_and_no_navigation_in_receipts(self):
        w = self.w
        w.related()
        query = w.owner_fields("search", query="receipt")
        result = self.portal(**query)
        link = self.link(result, "cancel", 0)
        self.assertEqual(link["arguments"], dict(id=w.receipt["id"]))
        self.assertEqual(link["arguments"], self.link(self.read("status", **link["arguments"]), "cancel")["arguments"])
        for value in (fixture.NATIVE, fixture.THREAD, fixture.KEY, w.incoming["text"]):
            self.assertNotIn(value, str(result))
        replay = self.portal(**query)
        self.assertFalse({"actions", "timestamps", "data"}.intersection(replay))
        self.assertFalse(w.posts)
        self.assertTrue(w.deliver())
        with self.assertRaises(store.Conflict):
            w.owner(**self.request(link, confirm=True))
        self.assertNotIn("actions", self.read("status", **link["arguments"]))
        self.assertEqual(len(w.posts), 1)
        self.assertFalse(w.deliver())

    def test_cancel_during_final_check(self):
        w = self.w
        w.related()
        def cancel():
            link = self.link(self.read("status", id=w.receipt["id"]), "cancel")
            self.assertIn("checking", link["target"])
            self.follow(link, confirm=True)
        w.after_check = cancel
        self.assertTrue(w.deliver())
        self.assertEqual(w.status(), "cancelled")
        self.assertFalse(w.posts)

    def inquiries(self, count):
        w = self.w
        rows = {f"<p{i}@provider.invalid>": fixture.incoming(
            message_id=f"<p{i}@provider.invalid>", thread_id=f"thread-{i}", timestamp=w.f.now+1,
            **{"from": f"Person <{'ask' if i else 'other'}{i}@agentmail.to>"}) for i in range(count)}
        def batch(host, key, path, **args):
            if path.endswith("/messages"):
                return dict(messages=list(rows.values()))
            if "/messages/" in path and not args.get("before_send"):
                return rows[unquote(path.rsplit("/", 1)[1])]
            return w.provider(host, key, path, **args)
        self.enterContext(patch.object(org_mail, "_request", side_effect=batch))
        w.approve()

    def test_page_keeps_query_and_row_selection(self):
        self.inquiries(11)
        first = self.read("search", query="AsK")
        more = self.link(first, "search")
        self.assertEqual(more["arguments"], dict(query="AsK", cursor=6))
        second = self.follow(more)
        records = first["data"]["items"] + second["data"]["items"]
        self.assertEqual({r["sender"] for r in records}, {f"ask{i}@agentmail.to" for i in range(1, 11)})
        self.assertFalse(second["data"]["next"])
        menu = self.read()
        more = self.link(menu, "inboxes")
        self.assertEqual(more["arguments"], dict(cursor=8))
        page = self.follow(more)
        choice = self.link(page, "confirm_contact", 0)
        self.assertEqual(choice["arguments"], dict(id=page["data"]["items"][0]["id"]))
        self.assertFalse(page["data"]["next"])

    def test_same_name_contacts_different_targets_and_hidden_projection(self):
        self.inquiries(2)
        targets = {}
        for _ in range(2):
            page = self.read()
            link = next(a for a in page["actions"] if a["tool"]["name"] == "confirm_contact")
            address = page["data"]["items"][link["row"]]["sender"]
            record = self.follow(link, confirm=True, name="Kai", purpose="Questions", hours=1)["data"]
            targets[record["id"]] = address
        result = self.read()
        grants = [a for a in result["actions"] if a["label"] == "Grant contact email"]
        self.assertEqual(len(grants), 2)
        self.assertNotEqual(grants[0]["arguments"], grants[1]["arguments"])
        for key, address in targets.items():
            selected, = [a for a in grants if f"Contact #{key} " in a["target"]]
            self.assertIn(address, selected["target"])
        # Model the contacts view's cap without changing the underlying grant offers.
        view = mail.view
        with patch.object(mail, "view", side_effect=lambda *a: dict(view(*a), contacts=[])):
            reduced = self.read()
            self.assertNotIn("Grant contact email", [a["label"] for a in reduced["actions"]])
            self.assertEqual(sum(r.get("action") == "email_send" for r in reduced["data"]["items"]), 2)
            self.assertFalse(any(address in str(reduced) for address in targets.values()))
        self.grant(selected)
        self.w.submit(self.w.review("email_send"))
        self.assertTrue(self.w.deliver())
        self.assertEqual(self.w.status(), "accepted")
        self.assertEqual(self.w.posts[0][1]["to"], [address])

    def test_withdrawal_invalidates_pending_grant_and_worker_has_no_owner_actions(self):
        w = self.w
        w.approve()
        initial = self.read()
        self.follow(self.link(initial, "confirm_contact"), confirm=True, name="Kai", purpose="Questions", hours=2)
        menu = self.read()
        old = next(a for a in menu["actions"] if a["label"] == "Grant contact email")
        details = self.follow(self.link(self.read("search", query="contact"), "read"))
        self.follow(self.link(details, "withdraw"), confirm=True)
        with self.assertRaises(store.Conflict):
            w.owner(**self.permission(old))
        self.assertFalse(any(a["label"] == old["label"] for a in self.read()["actions"]))
        self.assertNotIn("actions", w.worker("mail_status"))
        client = w.client()
        app, = client.catalog()["items"]
        self.assertFalse({"withdraw", "grant_mail", "cancel"} & {t["name"] for t in client.tools(app)["items"]})
        self.assertFalse(w.posts)

    def test_worker_off_hides_grant_and_old_link_is_stale_even_after_reenable(self):
        w = self.w
        w.approve()
        request = self.link(self.read(), "grant_mail")
        client = w.client()
        app, = client.catalog()["items"]
        client.preferences(app, enabled=False)
        for enabled in (False, True):
            if enabled:
                w.client().preferences(app, enabled=True)
            self.assertNotIn("grant_mail", [a["tool"]["name"] for a in self.read()["actions"]])
            with self.assertRaises(store.Conflict):
                w.owner(**self.permission(request))
        self.assertEqual(w.worker("mail_status")["data"], dict(status="on hold"))
