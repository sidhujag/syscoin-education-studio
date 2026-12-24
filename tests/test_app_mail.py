"""Same Mail sources, decision ledger and dispatch worker. Temporary SQLite, fake transport."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from studio import app_mail, app_native, cloud_learning, org_arrivals, org_correspondence as mail, org_store as store
from tests import test_org_correspondence as fixture
from tests import seeded_roster


NOW, ACTOR = fixture.NOW, fixture.ACTOR
REQUEST = "mail_decision_001"


def actor(db, name="owner", now=NOW, request_id=REQUEST):
    return app_native.Context(db, now, name, request_id=request_id)


def tools(ctx):
    return {t.name: t for t in app_mail.offer(ctx)}


class MailApp(TestCase):
    def setUp(self):
        self.f = fixture.Correspondence()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_only_owner_sees_management_and_no_send_as(self):
        with self.f.write() as db:
            self.f.issue(db)
            owner = actor(db)
            offered = tools(owner)
            self.assertEqual(set(offered), {"search", "read", "status", "cancel", "withdraw"})
            self.assertEqual({k for k,t in offered.items() if t.write}, {"cancel", "withdraw"})
            self.assertEqual({k for k,t in offered.items() if t.fresh}, {"cancel", "withdraw"})
            for name in (ACTOR, "operations", "coordinator", "human-" + "1"*32):
                other = actor(db, name)
                self.assertFalse(tools(other))
                with self.assertRaises(PermissionError):
                    offered["search"].handler(other, {})
                with self.assertRaises(PermissionError):
                    offered["cancel"].handler(other, {"confirm": True, "id": 1})
                with self.assertRaises(PermissionError):
                    app_mail.APP.changes(other)
            self.assertFalse(mail.installed(db))

    def test_project_before_search_page_and_reread(self):
        with self.f.write() as db:
            for key in range(2, 42):
                self.f.inbound(db, key, sender=f"person{key}@example.invalid", at=NOW-key)
            ctx = actor(db)
            offered = tools(ctx)
            search = offered["search"].handler
            read = offered["read"].handler
            before = db.total_changes
            stamp = app_mail.APP.changes(ctx)
            expected = mail.view(db, NOW)["inquiries"]
            self.assertEqual(len(expected), 40)
            items, cursor = [], 0
            while cursor is not None:
                page = search(ctx, {"cursor":cursor}).data
                self.assertLessEqual(len(store.compact(page).encode()), 24000)
                items.extend(page["items"])
                cursor = page["next"]
            self.assertEqual(items, [dict(row,kind="inquiry") for row in expected])
            self.assertEqual(read(ctx,dict(kind="inquiry",id=1)).data, items[0])
            for hidden in ("person41", "Which example", "Discuss the release", "visual-account", "v2:"):
                self.assertEqual(search(ctx, {"query":hidden}).data, dict(items=[],next=None))
            self.assertEqual(search(ctx, {"query":"PERSON39"}).data["items"], [items[38]])
            self.assertEqual(app_mail.APP.changes(actor(db, now=NOW+1)), stamp)
            self.assertNotIn("@", stamp)
            self.assertEqual(db.total_changes, before)
            db.execute("UPDATE org_notifications SET redacted=1 WHERE id=1")
            self.assertNotEqual(app_mail.APP.changes(ctx), stamp)
            for key in (1, 999):
                with self.assertRaisesRegex(store.Conflict,"current Mail record"):
                    read(ctx, dict(kind="inquiry",id=key))

    def test_cancel_and_learning_acknowledgements_share_one_decision(self):
        with self.f.write() as db:
            self.f.issue(db)
            self.f.stage(db)
            ctx = actor(db)
            cancel = tools(ctx)["cancel"].handler
            self.assertEqual(tools(ctx)["status"].handler(ctx, {"id":1}).data["status"], "queued")
            for confirm in (None, False, 1):
                with self.assertRaises(ValueError):
                    cancel(ctx, dict(id=1,confirm=confirm))
            self.assertEqual(cancel(ctx, dict(id=1,confirm=True)).data, dict(id=1,status="cancelled"))
        seeded_roster.init(self.f.path, NOW+1)
        with self.f.write() as db:
            ctx = actor(db, now=NOW+1)
            original = cloud_learning.decide(db,NOW+1,dict(request_id=REQUEST,action="mail_cancel",id=1))
            self.assertEqual(tools(ctx)["cancel"].handler(ctx, dict(id=1,confirm=True)).data, original["result"])
            with self.assertRaises(store.Conflict):
                tools(ctx)["withdraw"].handler(ctx, dict(id=1,confirm=True))
            self.assertEqual(db.execute("SELECT count(*) FROM org_receipts").fetchone()[0], 1)
        self.assertFalse(self.f.tick(NOW+2))
        self.assertFalse(self.f.adapter.posts)
        self.assertEqual(self.f.rows("SELECT outcome,spent_micros FROM org_grant_claims"), [("failed",0)])

    def test_historical_named_opt_in_withdrawn_during_checking(self):
        with self.f.write() as db:
            self.f.contact(db)
            self.f.issue(db,"email_send")
            who, context, choice = self.selected(db, "email_send")
            preview = mail.draft(db,who,context,choice,NOW)
            self.assertEqual(preview.subject, "Requested information")
            receipt = mail.submit(db,who,context,choice,NOW,preview=preview)
            self.assertEqual(receipt, dict(id=1,status="queued"))
        with self.f.write() as db:
            db.execute("UPDATE org_mail_outbox SET status='checking' WHERE id=1")
            ctx = actor(db, now=NOW+1)
            tool = tools(ctx)["withdraw"]
            self.assertEqual(tool.handler(ctx,dict(id=1,confirm=True)).data, dict(id=1,status="withdrawn"))
        self.f.stop_historical()
        self.assertFalse(self.f.tick())
        self.assertFalse(self.f.adapter.posts)
        with self.f.write() as db:
            ctx = actor(db, now=NOW+2)
            self.assertEqual(tools(ctx)["status"].handler(ctx,{"id":1}).data["status"],"cancelled")
            self.assertEqual(tools(ctx)["read"].handler(ctx,{"kind":"contact","id":1}).data["status"],"withdrawn")

    def selected(self, db, action="email_reply"):
        context, result = self.f.select(db, action)
        return store.member(db,ACTOR), context, result["correspondence"]

    def test_private_turn_and_draft_are_inert(self):
        with self.f.write() as db:
            self.f.issue(db)
            who, context, choice = self.selected(db)
            before = db.total_changes
            self.assertEqual(mail.turn(db,who,{},NOW),context)
            first = mail.draft(db,who,context,choice,NOW)
            self.assertEqual(mail.draft(db,who,context,choice,NOW),first)
            self.assertEqual(first.subject, "")
            self.assertEqual(first.text,choice["text"]+"\n\nSent by a Syscoin Studio digital member.")
            for hidden in (fixture.ADDRESS, fixture.AGENT,"message-1","visual-account"):
                self.assertNotIn(hidden, store.compact(vars(first)))
            for edit in (dict(subject="Changed"),dict(to="other@example.invalid"),
                         dict(action="email_send"),dict(text="See https://example.invalid"),
                         dict(text="x"*1401),dict(text="Account password")):
                with self.assertRaises(ValueError):
                    mail.draft(db,who,context,dict(choice,**edit),NOW)
            self.assertEqual(db.total_changes,before)
            self.assertFalse(mail.installed(db))
            self.assertIsNone(db.execute("SELECT seen_at FROM org_notifications").fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())
        self.assertFalse(self.f.tick())
        self.f.key.assert_not_called()

    def test_preview_never_transfers_authority(self):
        with self.f.write() as db:
            self.f.issue(db)
            who, context, choice = self.selected(db)
            preview = mail.draft(db,who,context,choice,NOW)
            for changed in (dict(simulation=True),dict(group_request={}),dict(decision_request={}),
                            dict(huddle={}),dict(voice_request={"source":"Meet"})):
                with self.assertRaises(ValueError):
                    mail.submit(db,who,dict(context,**changed),choice,NOW,preview=preview)
            for stale in (store.member(db,"coordinator"),store.member(db,"operations")):
                with self.assertRaises(ValueError):
                    mail.submit(db,stale,context,choice,NOW,preview=preview)
            for candidate in (None, replace(preview,expires=NOW+100), replace(preview,text="Other")):
                with self.assertRaises(ValueError):
                    mail.submit(db,who,context,choice,NOW,preview=candidate)
            with self.assertRaises(ValueError):
                mail.submit(db,who,context,dict(choice,text="Other"),NOW,preview=preview)
            with self.assertRaises(ValueError):
                mail.submit(db,who,context,choice,NOW+90,preview=preview)
            db.execute("UPDATE org_mail_pool SET revision=revision+1")
            with self.assertRaises(ValueError):
                mail.submit(db,who,context,choice,NOW+1,preview=preview)
            self.assertFalse(mail.installed(db))
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def test_stale_hosted_context_hidden_on_private_reading_retirement_and_independent(self):
        with self.f.write() as db:
            self.f.issue(db)
            who, context, choice = self.selected(db)
            self.assertEqual(mail.turn(db,who,{},NOW),context)
            db.execute("INSERT INTO org_reading(member_id) VALUES(?)",(ACTOR,))
            self.assertEqual(mail.turn(db,who,{},NOW),{})
            db.execute("DELETE FROM org_reading WHERE member_id=?",(ACTOR,))
            db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(NOW,ACTOR))
            self.assertEqual(mail.turn(db,who,{},NOW),{})
            db.execute("UPDATE org_members SET active=1,retired_at=NULL WHERE id=?",(ACTOR,))
            org_arrivals.install(db)
            db.execute("""INSERT INTO org_arrivals(state,member,reference,invite_hash,expires)
                       VALUES('placed',?,'fixture','fixture',?)""",(ACTOR,NOW+300))
            self.assertEqual(mail.turn(db,who,{},NOW),{})
            with self.assertRaises(ValueError):
                mail.draft(db,who,context,choice,NOW)

    def test_historical_lost_ack_is_one_claim_and_no_resend(self):
        with self.f.write() as db:
            self.f.issue(db,max_micros=7,limit_micros=7,included=False)
            who, context, choice = self.selected(db)
            preview = mail.draft(db,who,context,choice,NOW)
            mail.submit(db,who,context,choice,NOW+1,preview=preview)
        seeded_roster.init(self.f.path,NOW+2)
        with self.f.write() as db:
            self.assertEqual(mail.receipt(db,who,{},preview)["status"], "queued")
            self.assertIsNone(mail.receipt(db,who,{},replace(preview,text="A different body.")))
            self.assertIsNone(mail.receipt(db,store.member(db,"operations"),{},preview))
            self.assertIsInstance(mail.apply(db,who,context,dict(correspondence=choice),NOW+2), store.Held)
            with self.assertRaises(ValueError):
                mail.submit(db,who,context,choice,NOW+2,preview=preview)
        with self.f.write() as db:
            self.f.prior_attempt(db,1,started=NOW+3)
        self.f.stop_historical()
        self.assertFalse(self.f.tick(NOW+4))
        self.assertTrue(self.f.tick(NOW+93))
        seeded_roster.init(self.f.path,NOW+94)
        self.assertFalse(self.f.tick(NOW+4000))
        self.assertFalse(self.f.adapter.posts)
        self.f.key.assert_not_called()
        self.assertEqual(self.f.rows("SELECT outcome,max_micros FROM org_grant_claims"), [("unknown",7)])
        with self.f.write() as db:
            ctx = actor(db,now=NOW+95)
            self.assertEqual(tools(ctx)["status"].handler(ctx,{"id":1}).data["status"],"unknown")
            current, = mail.turn(db,who,{},NOW+95)["mail_receipts"]
            self.assertEqual(current["status"],"unknown")
            self.assertEqual(current, mail.receipt(db,who,{},preview))
            self.assertIsNone(mail.receipt(db,who,{"group_request":{}},preview))
            self.assertFalse(mail.turn(db,who,{"group_request":{}},NOW+5))

    def test_native_selection_rechecks_freshness_and_rejects_extra_fields(self):
        self.f.key.assert_not_called()
        with self.f.write() as db:
            self.f.issue(db)
            self.f.stage(db)
            ctx = actor(db)
            native = app_native.Offered.current(app_mail.APP, ctx)
            self.assertIsNone(app_native.Offered.current(app_mail.APP,actor(db,ACTOR)))
            self.assertNotIn(fixture.AGENT, store.compact(native.listings()))
            def invoke(name, fields, fresh=False, version=None):
                command = dict(tool=name, request_id=REQUEST, arguments=fields,
                               version=version or native.tools[name].describe()["version"])
                return native.execute(command,SimpleNamespace(controls=True, fresh=lambda:fresh))
            args = {"id":1,"confirm":True}
            with self.assertRaises(app_native.ConfirmAccount):
                invoke("cancel", args)
            with self.assertRaises(ValueError):
                invoke("cancel",dict(args,actor=ACTOR),True)
            with self.assertRaises(ValueError):
                invoke("cancel",dict(args,confirm="yes"),True)
            with self.assertRaises(ValueError):
                invoke("cancel",args,True,version="superseded")
            with self.assertRaises(ValueError):
                invoke("send", {"recipient":fixture.AGENT},True,version="other")
            self.assertEqual(invoke("status",{"id":1}).data["status"],"queued")
            self.assertEqual(invoke("cancel",args,True).data["status"],"cancelled")
            self.assertEqual(invoke("cancel",args,True).data["status"],"cancelled")
        self.assertFalse(self.f.tick())
        self.f.key.assert_not_called()

    def test_rechecked_inquiry_disappears_at_account_boundary(self):
        with self.f.write() as db:
            self.f.issue(db)
            who, context, choice = self.selected(db)
            before = actor(db,now=NOW+299)
            last = tools(before)["read"].handler(before,dict(kind="inquiry",id=1))
            self.assertEqual(last.data["sender"], fixture.AGENT)
            preview = mail.draft(db,who,context,choice,NOW+299)
            cutoff = actor(db,now=NOW+300)
            with self.assertRaises(store.Conflict):
                tools(before)["read"].handler(cutoff,dict(kind="inquiry",id=1))
            with self.assertRaises(ValueError):
                mail.submit(db,who,context,choice,NOW+300,preview=preview)
            self.assertFalse(mail.installed(db))
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())

    def test_historical_placement_change_never_transfers_mail(self):
        with self.f.write() as db:
            self.f.issue(db)
            self.f.stage(db)
        with self.f.write() as db:
            org_arrivals.install(db)
            db.execute("""INSERT INTO org_arrivals(state,member,reference,invite_hash,expires)
                       VALUES('placed',?,'other','fixture',?)""",(ACTOR,NOW+300))
        self.f.stop_historical()
        self.assertTrue(self.f.tick())
        self.assertFalse(self.f.adapter.posts)
        self.assertEqual(self.f.rows("SELECT status,subject,body FROM org_mail_outbox"), [("cancelled","","")])
