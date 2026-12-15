"""Script a stopped inbox and an interactive local owner. No mail or meeting access."""
import io
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import org_inboxes, org_meet, org_meet_invite as invite
from tests.test_org_inboxes import item
from tests import test_org_runtime as scripted


def invitation(now, source="Sensitive invitation"):
    return {**item(source, now, invite=True, hidden=True), "calendar": True}


class Invitation(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.stop()
        self.path = self.f.path
        self.clock = self.enterContext(patch.object(invite, "time"))
        self.clock.time.side_effect = self.clock.monotonic.side_effect = lambda: self.f.now
        self.clock.sleep.side_effect = self.advance
        self.log = self.enterContext(patch("sys.stdout", io.StringIO()))
        self.read = self.enterContext(patch.object(org_inboxes, "_read", return_value=[]))
        for actor, address in [("coordinator","me"),("rpc","other")]:
            org_inboxes.connect(self.path, actor, "botsinbox", address, address+"@example.invalid",
                                address+".token", clock=lambda:self.f.now)
        org_inboxes.connect(self.path,"coordinator","x","social","social","social.token",clock=lambda:self.f.now)
        self.read.reset_mock()
        self.read.side_effect = [[], [invitation(self.f.now+8)], [invitation(self.f.now+8)]]
        refresh = org_inboxes.refresh
        self.enterContext(patch.object(org_inboxes, "refresh",
            side_effect=lambda path, actor:refresh(path, actor=actor, clock=lambda:self.f.now)))
        self.confirm = self.enterContext(patch.object(invite, "_confirm", return_value=True))
        self.attend = self.enterContext(patch.object(org_meet, "attend"))
        self.api, self.render = Mock(), Mock()

    def advance(self, seconds):
        self.f.now += seconds

    def wait(self, seconds=600):
        invite.wait_for_host(self.path, seconds, self.api, self.render)

    def test_shared_chat_is_optional_for_invitation(self):
        invite.wait_for_host(self.path, 600, self.api, self.render, shared_chat=True)
        self.assertTrue(self.attend.call_args.kwargs["shared_chat"])

    def test_only_fresh_coordinator_email_hands_off_stopped_once(self):
        self.wait()
        self.assertFalse(self.attend.call_args.kwargs["shared_chat"])
        self.confirm.assert_called_once_with(90)
        self.attend.assert_called_once()
        room, api, code, render = self.attend.call_args.args
        self.assertTrue(room.rehearsal)
        self.assertEqual(room.end, self.f.now+600)
        self.assertEqual((api,code,render), (self.api,"abc-defg-hij",self.render))
        self.assertEqual([(c.args[1]["member_id"],c.args[1]["channel"]) for c in self.read.call_args_list],
                         [("coordinator","email")]*3)
        self.assertEqual(self.f.one("SELECT enabled FROM org_control")[0], 0)
        self.assertEqual(self.f.usage()["calls"], 0)
        self.assertFalse(self.f.rows("SELECT * FROM org_notifications WHERE seen_at IS NOT NULL"))
        for secret in ("Sensitive", "example.invalid", "abc-defg-hij", "https", "Private notes", "me.token"):
            self.assertNotIn(secret,self.log.getvalue())

    def test_old_and_same_second_mail_never_prompt(self):
        self.read.side_effect = [[invitation(self.f.now-30)], [invitation(self.f.now, "just before arm"),
                                 invitation(self.f.now-1, "delayed")]]
        with self.assertRaisesRegex(invite.Closed, "expired"):
            self.wait(99)
        self.assertEqual(self.read.call_count, 2)
        self.confirm.assert_not_called()
        self.attend.assert_not_called()

    def test_reuse_of_old_meet_link_declined(self):
        self.read.side_effect = [[invitation(self.f.now-30, "old")], [invitation(self.f.now+1)]]
        with self.assertRaisesRegex(invite.Closed, "unique"):
            self.wait()
        self.confirm.assert_not_called()
        self.attend.assert_not_called()

    def test_multiple_invitations_declined_even_behind_ordinary_mail(self):
        items = [invitation(self.f.now+1), invitation(self.f.now+2, "second")]
        self.read.side_effect = [[], items+[item(str(i),self.f.now+3) for i in range(45)]]
        with self.assertRaisesRegex(invite.Closed, "Multiple"):
            self.wait()
        self.confirm.assert_not_called()
        self.attend.assert_not_called()

    def test_future_dates_and_invalid_urls_cannot_join(self):
        self.read.side_effect = [[], [invitation(self.f.now+61)]]
        with self.assertRaisesRegex(invite.Closed, "unique"):
            self.wait()
        self.read.side_effect = [[], [{**invitation(self.f.now+1, "bad"), "url":"https://example.invalid"}]]
        with self.assertRaisesRegex(invite.Closed, "expired"):
            self.wait(65)
        self.confirm.assert_not_called()
        self.attend.assert_not_called()

    def test_owner_must_confirm(self):
        self.confirm.return_value = False
        with self.assertRaisesRegex(invite.Closed, "confirmation"):
            self.wait(95)
        self.confirm.assert_called_once_with(35)
        self.attend.assert_not_called()

    def test_late_confirmation_cannot_join(self):
        self.confirm.side_effect = lambda seconds: self.advance(seconds) or True
        with self.assertRaisesRegex(invite.Closed, "expired"):
            self.wait(95)
        self.attend.assert_not_called()

    def test_second_invitation_during_slow_confirmation_stops_join(self):
        self.read.side_effect = [[], [invitation(self.f.now+8)], [invitation(self.f.now+75, "second")]]
        self.confirm.side_effect = lambda seconds:self.advance(68) or True
        with self.assertRaisesRegex(invite.Closed, "Multiple"):
            self.wait()
        self.attend.assert_not_called()

    def test_second_invitation_during_short_confirmation_stops_join(self):
        self.read.side_effect = [[], [invitation(self.f.now+8)], [invitation(self.f.now+65, "second")]]
        self.confirm.side_effect = lambda seconds:self.advance(8) or True
        with self.assertRaisesRegex(invite.Closed, "Multiple"):
            self.wait()
        self.attend.assert_not_called()

    def test_full_mail_batch_may_hide_a_second_invitation(self):
        items = [invitation(self.f.now+1)] + [item(str(i),self.f.now+2) for i in range(24)]
        self.read.side_effect = [[], items]
        with self.assertRaisesRegex(invite.Closed, "Too much"):
            self.wait()
        self.confirm.assert_not_called()
        self.attend.assert_not_called()

    def test_changed_invitation_or_session_after_prompt_cannot_join(self):
        changes = [
            "UPDATE org_notifications SET url='https://meet.google.com/xyz-abcd-efg'",
            "UPDATE org_notifications SET calendar=0",
            "UPDATE org_control SET enabled=1",
            "UPDATE org_control SET epoch=epoch+1",
            "UPDATE org_accounts SET key_ref='replacement.token'",
        ]
        for index, sql in enumerate(changes):
            with self.subTest(sql=sql):
                self.f.update("UPDATE org_control SET enabled=0")
                self.f.update("DELETE FROM org_notifications")
                self.read.side_effect = [[], [invitation(self.f.now+10, str(index))]]
                self.confirm.side_effect = lambda seconds:self.f.update(sql) or True
                with self.assertRaises(invite.Closed):
                    self.wait()
        self.attend.assert_not_called()

    def test_occupied_mail_lease_prevents_fetch(self):
        self.f.update("UPDATE org_accounts SET lease='busy',deadline=?", self.f.now+120)
        with self.assertRaisesRegex(invite.Closed, "already|being checked"):
            self.wait()
        self.read.assert_not_called()
        self.attend.assert_not_called()

    def test_failed_reader_and_running_organization_cannot_arm(self):
        self.f.update("UPDATE org_control SET enabled=1")
        with self.assertRaises(invite.Closed):
            self.wait()
        self.read.assert_not_called()
        self.f.stop()
        self.read.side_effect = OSError("secret details")
        with self.assertRaisesRegex(invite.Closed,"fresh reading"):
            self.wait()
        self.assertNotIn("secret details", self.log.getvalue())
        self.attend.assert_not_called()

    def test_no_consent_no_poll(self):
        with patch("sys.argv", ["invite","--database",str(self.path)]), patch("sys.stderr",io.StringIO()):
            with self.assertRaises(SystemExit):
                invite.main()
        self.read.assert_not_called()
        self.attend.assert_not_called()
