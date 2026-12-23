"""Current Mail changes use the full authorized projection, including older pages."""
from unittest import TestCase

from studio import app_mail, app_native, app_worker_mail as mail, cloud_learning, cloud_mail
from studio import org_apps, org_store as store
from tests import test_app_mail_read


class MailChanges(TestCase):
    def setUp(self):
        self.case = test_app_mail_read.MailReading()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.w = self.case.w
        self.client = self.w.client()

    def follow(self, hours=2):
        self.case.allow(hours=hours)
        app, = self.client.catalog()["items"]
        self.client.preferences(app, subscribed=True)
        self.assertFalse(self.client.changes())

    def poll(self):
        w = self.w
        notice, = self.client.changes()
        with w.f.db() as db:
            ctx = app_native.Context(db, w.f.now, "coordinator", service=w.s,
                row=org_apps.placement(db,"coordinator"), deployment=w.s.config.deployment)
            statements = []
            db.set_trace_callback(statements.append)
            mail.changes(ctx)
            db.set_trace_callback(None)
            items = [item for item, _ in mail._inquiries(ctx)]
        self.assertTrue(self.client.acknowledge(notice)["acknowledged"])
        self.assertFalse(self.client.changes())
        return items, len(statements)

    def test_owner_uses_one_inbox_snapshot_for_records_and_permissions(self):
        w = self.w
        question = w.option("confirm_contact")
        w.call("confirm_contact", id=question["id"], name="Lea", purpose="Examples", hours=1, confirm=True)

        def review():
            with w.f.db() as db:
                ctx = app_native.Context(db, w.f.now, "owner", service=w.s, deployment=w.s.config.deployment)
                tools = {tool.name: tool.handler for tool in app_mail.offer(ctx)}
                counts = []
                before = len(w.requests), db.total_changes
                def read(call):
                    queries = []
                    db.set_trace_callback(queries.append)
                    result = call()
                    db.set_trace_callback(None)
                    self.assertEqual(sum("JOIN org_mail_origins" in q for q in queries), 1)
                    counts.append(len(queries))
                    return result

                board = read(lambda: cloud_learning.view(db, w.f.now, deployment=ctx.deployment))
                page = read(lambda: tools["search"](ctx, {})).data
                permissions = read(lambda: tools["inboxes"](ctx, {})).data
                self.assertEqual(page["items"], [dict(item, kind="inquiry")
                                                for item in board["mail"]["inquiries"][:6]])
                self.assertEqual(board["mail"]["contacts"][0]["status"], "active")
                self.assertIn("email_send", {i.get("action") for i in permissions["items"]})
                self.assertEqual(before, (len(w.requests), db.total_changes))
                return counts

        batch = [{} for _ in range(20)]
        self.case.arrive(*batch)
        initial = review()
        for _ in range(4):
            self.case.arrive(*batch)
        for old, new in zip(initial, review()):
            self.assertLessEqual(new, old + 5)

    def test_queries_do_not_grow_per_message_and_withdrawal_beyond_page_one_is_visible(self):
        self.follow()
        batch = [{} for _ in range(20)]
        self.case.arrive(*batch)
        inquiry = self.w.option("confirm_contact")
        contact = self.w.call("confirm_contact", id=inquiry["id"], name="Reader",
                              purpose="Answer a question", hours=1, confirm=True)
        small, initial = self.poll()
        for _ in range(11):
            self.case.arrive(*batch)
        large, later = self.poll()
        self.assertEqual((len(small),len(large)), (20,240))
        self.assertEqual(large[-20:], small)
        self.assertLessEqual(later, initial+5)
        first = self.case.search()
        self.w.call("withdraw", id=contact["id"], confirm=True)
        after, _ = self.poll()
        self.assertEqual(self.case.search(), first)
        self.assertEqual(len(after), 239)
        self.assertEqual([m for m in large if m not in after], [small[0]])
        self.assertFalse(self.w.posts)

    def test_worker_choices_do_not_query_once_per_eligible_message(self):
        w = self.w
        w.grant()

        def available():
            with w.f.db() as db:
                ctx = app_native.Context(db, w.f.now, "coordinator", service=w.s,
                    row=org_apps.placement(db,"coordinator"), deployment=w.s.config.deployment)
                queries = []
                db.set_trace_callback(queries.append)
                page = mail._choices(ctx, {}).data
                db.set_trace_callback(None)
                self.assertEqual(len(page["items"]), 6)
                self.assertTrue(page["next"])
                return page["total"], len(queries)

        batch = [{} for _ in range(20)]
        self.case.arrive(*batch)
        small, initial = available()
        for _ in range(5):
            self.case.arrive(*batch)
        large, later = available()
        self.assertEqual((small, large), (21, 121))  # includes the initial inquiry
        self.assertLessEqual(later, initial + 5)
        self.assertFalse(w.posts)

    def test_exact_seven_day_boundary_and_same_second_order(self):
        w = self.w
        self.case.ui.follow(self.case.link("stop_inbox"), confirm=True)
        self.case.ui.follow(self.case.link("open_inbox"), hours=240, confirm=True)
        w.f.now += 1
        cloud_mail.tick(w.s,clock=w.clock)
        self.follow(hours=240)
        self.case.arrive({}, {}, dict(timestamp=w.f.now+120))
        first, _ = self.poll()
        self.assertEqual([m["title"] for m in first], ["Build 1","Build 0","Build 2"])
        w.f.now += 7*store.DAY-1
        cloud_mail.tick(w.s,clock=w.clock)
        self.assertEqual(self.poll()[0], first[:2])
        w.f.now += 1
        self.assertEqual(self.poll()[0], [])

    def test_queued_or_cancelled_reply_never_returns_to_unanswered_mail(self):
        w = self.w
        self.follow()
        self.case.arrive()
        first, _ = self.poll()
        self.assertEqual(len(first),1)
        w.grant()
        choice = w.worker("choices")["data"]["items"][0]
        args = dict(action=choice["action"], id=choice["id"], text="Check the second example.")
        preview = w.worker("draft", **args)["data"]
        w.submit(dict(args, draft=preview["draft"], confirm=True))
        self.assertEqual(self.poll()[0], [])
        w.call("cancel",id=w.receipt["id"],confirm=True)
        self.assertEqual(self.poll()[0], [])
        self.assertFalse(w.posts)
