"""Separate read consent, real signers and owner Apps, simulated AgentMail only."""
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import unquote
from uuid import uuid4

from studio import agent_apps, cloud_learning, cloud_mail, org_mail, org_store as store
from tests.test_agent_app_turn import guided
from tests import test_app_mail_actions as actions, test_org_outbound as fixture
from tests import seeded_roster


class MailReading(TestCase):
    def setUp(self):
        self.ui = actions.MailActions()
        self.addCleanup(self.ui.doCleanups)
        self.ui.setUp()
        self.w = self.ui.w
        self.w.approve()

    def link(self, name="grant_read"):
        return self.ui.link(self.ui.read(), name)

    def allow(self, preview=False, hours=2):
        return self.ui.follow(self.link(), preview=preview, hours=hours, confirm=True)["data"]

    def arrive(self, *messages):
        w = self.w
        w.f.now += 121
        rows = {}
        for i, changes in enumerate(messages or ({},)):
            key = f"{w.f.now}-{i}"
            message = fixture.incoming(**dict(dict(message_id=f"<{key}@provider.invalid>", thread_id=key,
                subject=f"Build {i}", text="What is the sample size?", timestamp=w.f.now,
                **{"from":f"Writer <person{i}@agentmail.to>"}), **changes))
            rows[message["message_id"]] = message

        def batch(host, key, path, **args):
            if path.endswith("/messages"):
                return dict(messages=list(rows.values()))
            if "/messages/" in path:
                return rows[unquote(path.rsplit("/", 1)[1])]
            return w.provider(host, key, path, **args)
        with patch.object(org_mail, "_request", side_effect=batch):
            cloud_mail.tick(w.s, clock=w.clock)

    def tools(self):
        client = self.w.client()
        app, = client.catalog()["items"]
        return {t["name"]: t for t in client.tools(app)["items"]}

    def search(self, **args):
        return self.w.worker("search_inbox", **args)["data"]["items"]

    def reviewed_before_poll(self, count):
        w = self.w
        self.allow()
        self.arrive(dict(subject="Cedarwood", text="Where should the parcel go?"))
        w.grant()
        tick = w.f.now
        w.f.now += 120
        choice = next(i for i in w.worker("choices")["data"]["items"] if i.get("title") == "Cedarwood")
        args = dict(id=choice["id"], action=choice["action"], text="Bay 6.")
        draft = w.worker("draft", **args)["data"]
        w.f.now = tick  # arrive polls at tick + 121, one second after review
        self.arrive(*(dict(subject=f"Later {i}") for i in range(count)))
        seeded_roster.init(w.f.path, w.f.now)
        items = w.worker("choices")["data"]["items"]
        self.assertEqual(len(items), 6)
        self.assertEqual(any(i["id"] == args["id"] for i in items), count == 5)
        self.assertEqual(draft["expires"] - w.f.now, 89)
        return dict(args, draft=draft["draft"], confirm=True)

    def test_reviewed_reply_still_among_six_suggestions(self):
        self.w.submit(self.reviewed_before_poll(5))
        self.assertFalse(self.w.posts)

    def test_seventh_reviewed_reply_can_be_queued_once_with_exact_content(self):
        w = self.w
        args = self.reviewed_before_poll(6)
        later = w.worker("draft", **{k: args[k] for k in ("id", "action", "text")})["data"]
        self.assertNotEqual(later["draft"], args["draft"])
        self.assertFalse(w.posts)
        with self.assertRaises(ValueError):
            w.worker("submit", **dict(args, text="Change to bay 2."))
        w.submit(args)
        self.assertEqual(w.worker("submit", reqid=w.request, **args)["state"], "succeeded")
        self.assertRaises(ValueError, w.worker, "submit", **args)
        with w.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_claims").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_mail_outbox").fetchone()[0], 1)
        self.assertFalse(w.posts)

    def test_named_contact_on_a_later_page_can_be_reviewed_and_revalidated(self):
        w = self.w
        contact = w.call("confirm_contact", id=w.option("confirm_contact")["id"], name="Dana",
                         purpose="Review a draft", hours=1, confirm=True)
        w.grant()
        w.grant("email_send")
        self.arrive(*(dict(subject=f"New letter {i}") for i in range(13)))
        panel = w.worker("choices")
        rows, pages = [], []
        while True:
            page = panel["data"]
            pages.append(page)
            rows.extend(page["items"])
            if not page["next"]:
                break
            self.assertEqual(len(page["items"]), 6)
            self.assertEqual(panel["actions"][0]["arguments"]["cursor"], page["next"])
            panel = w.worker("choices", cursor=page["next"])
        self.assertEqual(len(pages), 3)
        self.assertEqual(len({r["id"] for r in rows}), page["total"])
        self.assertEqual(len(rows), page["total"])
        choice, = [c for c in page["items"] if c["action"] == "email_send"]
        self.assertEqual(choice["name"], "Dana")
        args = dict(id=choice["id"], action=choice["action"], subject="Review", text="Please check.")
        draft = w.worker("draft", **args)["data"]
        client, read = guided(w.f, "studio.mail", "Which contacts are available?")
        proof = read("choices", cursor=pages[1]["next"])
        client.check_answer([proof])
        w.call("withdraw", id=contact["id"], confirm=True)
        for call in (lambda: client.check_answer([proof]),
                     lambda: w.worker("choices", cursor=pages[0]["next"]),
                     lambda: w.worker("draft", **args),
                     lambda: w.worker("submit", **args, draft=draft["draft"], confirm=True)):
            with self.assertRaises(ValueError):
                call()
        self.assertFalse(w.posts)

    def test_seventh_reviewed_reply_does_not_survive_revocation(self):
        w = self.w
        args = self.reviewed_before_poll(6)
        client = w.client()
        app, = client.catalog()["items"]
        submit = self.tools()["submit"]
        with w.f.db(True) as db:
            cloud_learning.decide(db, w.f.now, dict(action="revoke", id=w.grant_id,
                                  request_id=uuid4().hex, revision=1), deployment="build")
        self.assertNotIn("submit", self.tools())
        with self.assertRaises(ValueError):
            client.call(app, submit, args, request_id=uuid4().hex)
        with w.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_claims").fetchone()[0], 0)
        self.assertFalse(w.posts)

    def test_answer_rechecks_the_filtered_page_and_the_exact_record_separately(self):
        self.allow()
        self.arrive(dict(subject="Spring edition", text="Please check the index."))
        ref = self.search(query="spring")[0]["reference"]
        client, read = guided(self.w.f, "studio.mail", "What is in the spring edition?")
        search = read("search_inbox", query="spring")
        exact = read("read_inquiry", reference=ref)
        with self.w.f.db() as db:
            refs = [r[0] for r in db.execute("SELECT refs FROM org_app_sources")]
            self.assertEqual(len(refs), 2)
            self.assertNotRegex("".join(refs).lower(), "spring|index")
        self.arrive(dict(subject="Winter edition"))
        client.check_answer([search, exact])
        self.arrive(dict(subject="New spring issue"))
        with self.assertRaises(ValueError):
            client.check_answer([search])
        client.check_answer([exact])
        self.ui.follow(self.link("revoke_read"), confirm=True)
        with self.assertRaises(ValueError):
            client.check_answer([exact])
        self.assertFalse(self.w.posts)

    def test_reply_only_inquiry_is_withheld_when_reply_permission_ends(self):
        self.w.grant()
        f = self.w.f
        client, read = guided(f, "studio.mail", "Which inquiries may you reply to?")
        choices, status = read("choices"), read("mail_status")
        client.check_answer([choices, status])
        with f.db(True) as db:
            cloud_learning.decide(db, f.now, dict(action="revoke", id=self.w.grant_id,
                                  request_id=uuid4().hex, revision=1), deployment="build")
        for receipt in (choices, status):
            with self.assertRaises(ValueError):
                client.check_answer([receipt])
        self.assertFalse(self.w.posts)

    def test_unsubmitted_draft_changes_only_its_own_negative_receipt(self):
        w = self.w
        w.grant()
        args = w.review()
        client, read = guided(w.f, "studio.mail", "Has the spring delivery been queued?")
        key = "status-spring-2026"
        missing = read("mail_status", request=key)
        other = read("mail_status", request="status-winter-2026")
        client.check_answer([missing, other])
        with w.f.db() as db:
            for refs, in db.execute("SELECT refs FROM org_app_sources"):
                self.assertNotIn("status-", refs)
        queued = w.worker("submit", reqid=key, **args)["data"]
        self.assertEqual(queued["status"], "queued")
        client.check_answer([other, read("mail_status", request=key)])
        with self.assertRaises(ValueError):
            client.check_answer([missing])
        self.assertFalse(w.posts)

    def test_empty_and_nonempty_choice_lists_recheck_new_options(self):
        client, read = guided(self.w.f, "studio.mail", "How many choices are available?")
        empty = read("choices")
        client.check_answer([empty])
        self.w.grant()
        with self.assertRaises(ValueError):
            client.check_answer([empty])
        first = read("choices")
        client.check_answer([first])
        self.arrive(dict(subject="One more question"))
        with self.assertRaises(ValueError):
            client.check_answer([first])
        self.assertFalse(self.w.posts)

    def reference(self):
        self.arrive()
        item, = self.search()
        return dict(reference=item["reference"])

    def test_read_only_notice_survives_restart_and_acknowledges_exact_visible_state(self):
        w = self.w
        self.allow()
        client = w.client()
        app, = client.catalog()["items"]
        client.preferences(app, subscribed=True)
        self.assertEqual(client.changes(), [])
        self.arrive(dict(subject="Spring edition", text="Please check the sample index."))
        seeded_roster.init(w.f.path, w.f.now)
        first, = w.client().changes()
        self.assertEqual(set(first), {"app", "revision", "name", "stamp"})
        selected, = self.search()
        self.assertEqual(selected["title"], "Spring edition")
        self.assertEqual(w.worker("read_inquiry", reference=selected["reference"])["data"]["question"],
                         "Please check the sample index.")
        self.assertEqual(client.changes(), [first])
        self.assertFalse(w.worker("choices")["data"]["items"])
        self.arrive(dict(subject="Summer edition"))
        with self.assertRaises(ValueError):
            client.acknowledge(first)
        second, = w.client().changes()
        self.assertNotEqual(second["stamp"], first["stamp"])
        self.assertTrue(client.acknowledge(second)["acknowledged"])
        self.assertFalse(w.client().changes())
        self.assertFalse(w.posts or w.deliver())
        w.s.swarm.org_api_request.assert_not_called()

    def test_no_backfill_or_inquiry_notice_without_active_read_consent(self):
        client = self.w.client()
        app, = client.catalog()["items"]
        client.preferences(app, subscribed=True)
        self.arrive()
        self.assertFalse(client.changes())
        self.allow(preview=True)
        self.assertFalse(self.search())
        client.acknowledge(client.changes()[0])
        self.arrive()
        pending, = client.changes()
        self.ui.follow(self.link("revoke_read"), confirm=True)
        with self.assertRaises(ValueError):
            client.acknowledge(pending)
        for update in client.changes():
            client.acknowledge(update)
        self.arrive()
        self.assertFalse(client.changes())
        self.assertNotIn("search_inbox", self.tools())

    def test_off_by_default_verified_owner_target_and_no_backfill(self):
        w = self.w
        self.assertEqual(set(self.tools()), {"mail_status", "choices"})
        self.assertEqual(w.worker("choices")["data"]["items"], [])
        link = self.link()
        self.assertEqual(set(link["arguments"]), {"selection"})
        self.assertIn(f"Inbox #{w.inbox}", link["target"])
        self.assertIn("coordinator", link["target"])
        self.assertIn(fixture.OWNER["email"], link["target"])
        args = dict(hours=48, preview=False)
        with self.assertRaises(ValueError):
            w.owner(**self.ui.request(link, **args, confirm=False))
        request = self.ui.request(link, **args, confirm=True)
        w.s.identity.validate.side_effect = lambda token, fresh=False: None if fresh else w.f.user
        with self.assertRaises(PermissionError):
            w.owner(**request)
        w.s.identity.validate.side_effect = None
        started = w.f.now
        result = self.ui.portal(**request)
        self.assertEqual(result["data"]["expires"], w.call("inboxes")["items"][0]["expires"])
        self.assertNotIn("data", self.ui.portal(**request))
        self.assertEqual(self.search(), [])
        self.arrive(dict(timestamp=started), dict(timestamp=started-1), {})
        self.assertEqual([r["title"] for r in self.search()], ["Build 2"])
        self.assertEqual(set(self.tools()), {"mail_status", "choices", "search_inbox", "read_inquiry"})
        self.assertFalse(w.worker("choices")["data"]["items"])

    def test_private_search_exact_read_and_inert_preview(self):
        w = self.w
        self.allow(preview=True)
        self.arrive(dict(subject="Quarterly sample", text="Count 33 units for kit@example.org"))
        calls = list(w.requests)
        result = w.worker("search_inbox", query="33 UNITS")
        item, = result["data"]["items"]
        self.assertEqual(set(item), {"reference", "at", "title"})
        read, = result["actions"]
        self.assertEqual(read["arguments"], dict(reference=item["reference"]))
        self.assertEqual(read["tool"]["name"], "read_inquiry")
        self.assertEqual(self.search(query="kit@example.org"), [])
        self.assertEqual(self.search(query="person0"), [])
        viewed = w.worker("read_inquiry", **read["arguments"])
        self.assertIn("33 units", viewed["data"]["question"])
        self.assertNotIn("@", str(viewed))
        preview, = viewed["actions"]
        self.assertEqual(preview["tool"]["name"], "preview_reply")
        self.assertEqual(preview["arguments"], read["arguments"])
        text = "Check the second sample."
        response = w.worker("preview_reply", text=text, **preview["arguments"])
        self.assertEqual(response["data"], dict(text=text+"\n\nSent by a Syscoin Studio digital member."))
        self.assertEqual(response["effect"], "read")
        self.assertFalse({"draft", "submit"} & self.tools().keys())
        for invalid in (dict(text="Contact person@example.org"), dict(text=text, recipient="someone")):
            with self.assertRaises(ValueError):
                w.worker("preview_reply", **preview["arguments"], **invalid)
        self.assertEqual(w.requests, calls)
        self.assertFalse(w.posts or w.deliver())
        w.s.swarm.org_api_request.assert_not_called()
        with w.f.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_worker_mail_drafts").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_app_results WHERE data != 'null'").fetchone())
        client = w.client()
        app, = client.catalog()["items"]
        receipts = client.results(app)
        self.assertNotIn("person0", str(receipts))
        owner = w.call("search")
        self.assertIn("person0@agentmail.to", str(owner))
        for value in (text, "33 units", "Quarterly sample", "kit@example.org"):
            self.assertNotIn(value, str(receipts))
            self.assertNotIn(value, str(owner))

    def test_filtered_continuation_stays_on_anchor_and_rejects_changed_scope(self):
        w = self.w
        self.allow()
        self.arrive(*[dict(text="Review filter" if i else "Separate") for i in range(10)])
        first = w.worker("search_inbox", query="fIlTeR")
        link = next(a for a in first["actions"] if a["tool"]["name"] == "search_inbox")
        self.assertEqual(link["arguments"], dict(query="fIlTeR", cursor=first["data"]["next"]))
        self.assertEqual(len(first["data"]["items"]), 6)
        self.arrive(dict(subject="Later", text="Review filter"))
        seeded_roster.init(w.f.path, w.f.now)
        second = w.worker("search_inbox", **link["arguments"])["data"]
        self.assertIsNone(second["next"])
        items = first["data"]["items"] + second["items"]
        self.assertEqual({x["title"] for x in items}, {f"Build {i}" for i in range(1, 10)})
        self.assertEqual(len(items), 9)
        with self.assertRaises(ValueError):
            self.search(query="Review", cursor=link["arguments"]["cursor"])
        self.ui.follow(self.link("revoke_read"), confirm=True)
        self.allow()
        with self.assertRaises(ValueError):
            self.search(**link["arguments"])
        self.assertEqual(self.search(), [])

    def test_revoke_regrant_old_references_tools_and_no_permit_replay(self):
        w = self.w
        grant = self.link()
        old = self.allow(preview=True)
        args = self.reference()
        client = w.client()
        app, = client.catalog()["items"]
        tool = self.tools()["read_inquiry"]
        ident = uuid4().hex
        result = client.call(app, tool, args, request_id=ident)
        self.assertEqual(result["data"]["question"], "What is the sample size?")
        revoke = self.link("revoke_read")
        self.assertEqual(revoke["arguments"], dict(id=old["id"]))
        self.ui.follow(revoke, confirm=True)
        self.assertEqual(client.receipt(app, ident)["state"], "withheld")
        self.assertNotIn("read_inquiry", self.tools())
        with self.assertRaises(store.Conflict):
            w.owner(**self.ui.request(grant, confirm=True, hours=2, preview=True))
        self.assertNotEqual(old["id"], self.allow()["id"])
        self.assertNotIn("preview_reply", self.tools())
        self.assertEqual(self.search(), [])
        with self.assertRaises(ValueError):
            w.worker("read_inquiry", **args)
        current = self.reference()
        with self.assertRaises(ValueError):
            client.call(app, tool, current, request_id=uuid4().hex)
        self.assertNotIn("actions", w.worker("read_inquiry", **current))

    def test_stale_account_check_and_grant_deadline(self):
        w = self.w
        grant = self.allow(hours=1)
        args = self.reference()
        w.f.now += 300
        self.assertNotIn("read_inquiry", self.tools())
        self.assertEqual(w.worker("mail_status")["data"]["status"], "checking")
        w.f.now = grant["expires"]-1
        cloud_mail.tick(w.s, clock=w.clock)
        self.assertIn("question", w.worker("read_inquiry", **args)["data"])
        w.f.now += 1
        self.assertNotIn("read_inquiry", self.tools())
        self.assertEqual(w.worker("mail_status")["data"]["status"], "verified")
        self.assertNotEqual(grant["id"], self.allow()["id"])
        self.assertEqual(self.search(), [])

    def test_no_read_after_contact_withdrawal_and_no_unscreened_mail(self):
        w = self.w
        self.allow(preview=True)
        self.arrive({}, dict(text="My passcode is 985031."), dict(authentication_results={}),
                    dict(cc=["other@agentmail.to"]), dict(subject="Out of office"))
        item, = self.search()
        self.assertEqual(item["title"], "Build 0")
        source = next(r for r in w.call("inboxes")["items"] if r.get("sender") == "person0@agentmail.to")
        contact = w.call("confirm_contact", id=source["id"], name="Tala", purpose="Release", hours=1, confirm=True)
        self.assertEqual(self.search(), [item])
        w.call("withdraw", id=contact["id"], confirm=True)
        self.assertEqual(self.search(), [])
        with self.assertRaises(ValueError):
            w.worker("read_inquiry", reference=item["reference"])
        with self.assertRaises(ValueError):
            w.worker("preview_reply", reference=item["reference"], text="Please check this.")

    def test_local_preview_never_a_sendable_draft_and_read_stop_is_independent(self):
        w = self.w
        grant = self.allow(preview=True)
        self.assertEqual(w.worker("mail_status")["data"]["read_expires"], grant["expires"])
        args = self.reference()
        text = "Please check this."
        preview = w.worker("preview_reply", text=text, **args)
        w.grant()
        choice = w.worker("choices")["data"]["items"][0]
        self.assertEqual(choice["question"], "What is the sample size?")
        inputs = dict(action=choice["action"], id=choice["id"], text=text)
        with self.assertRaises(ValueError):
            w.worker("submit", **inputs, confirm=True, draft=preview["request_id"])
        self.ui.follow(self.link("revoke_read"), confirm=True)
        self.assertNotIn("search_inbox", self.tools())
        self.assertEqual(w.worker("mail_status")["data"]["permissions"], ["email_reply"])
        actual = w.worker("draft", **inputs)["data"]
        self.assertEqual(actual["text"], preview["data"]["text"])
        self.assertFalse(w.posts)

    def test_off_then_on_requires_fresh_approval(self):
        w = self.w
        self.allow()
        args = self.reference()
        client = w.client()
        app, = client.catalog()["items"]
        client.preferences(app, subscribed=True, pinned=True)
        self.assertIn("question", w.worker("read_inquiry", **args)["data"])
        client.preferences(app, enabled=False)
        client.preferences(app, enabled=True)
        self.assertNotIn("search_inbox", self.tools())
        self.assertEqual(w.worker("mail_status")["data"]["status"], "on hold")

    def test_provider_revision_invalidates_owner_choice(self):
        w = self.w
        request = self.ui.request(self.link(), hours=2, preview=True, confirm=True)
        w.configure(2)
        with self.assertRaises(store.Conflict):
            w.owner(**request)
        self.assertNotIn("search_inbox", self.tools())

    def test_current_signer_only_and_private_pause(self):
        w = self.w
        other, _ = w.place_other()
        self.allow()
        args = self.reference()
        client = w.client()
        app, = client.catalog()["items"]
        tool = self.tools()["read_inquiry"]
        peer = agent_apps.Client(other, w.f.send)
        with self.assertRaises(ValueError):
            peer.call(app, tool, args, request_id=uuid4().hex)
        self.assertNotIn("grant_read", self.tools())
        self.assertNotIn("read_inquiry", {t["name"] for t in w.owner(
            action="tools", app=app["id"], revision=app["revision"])["items"]})
        w.f.agent.pause()
        with self.assertRaises(ValueError):
            client.call(app, tool, args, request_id=uuid4().hex)

    def test_sender_optout_makes_old_inquiry_unavailable(self):
        self.allow()
        args = self.reference()
        self.arrive(dict(text="Please unsubscribe."))
        self.assertEqual(self.search(), [])
        with self.assertRaises(ValueError):
            self.w.worker("read_inquiry", **args)

    def test_same_account_rechecked_does_not_inherit_reading(self):
        w = self.w
        old = self.link()
        self.allow()
        args = self.reference()
        self.ui.follow(self.link("stop_inbox"), confirm=True)
        self.ui.follow(self.link("open_inbox"), confirm=True)
        w.f.now += 1
        cloud_mail.tick(w.s, clock=w.clock)
        self.assertEqual(w.worker("mail_status")["data"]["status"], "verified")
        self.assertNotIn("read_inquiry", self.tools())
        with self.assertRaises(store.Conflict):
            w.owner(**self.ui.request(old, hours=1, preview=False, confirm=True))
        self.allow()
        self.assertEqual(self.search(), [])
        with self.assertRaises(ValueError):
            w.worker("read_inquiry", **args)
