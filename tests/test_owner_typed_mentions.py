"""Actual owner composer action and signed inbox, no model/provider calls."""
import os
from unittest import TestCase, skipUnless
from studio import org_store, org_people, organization
from tests import test_agent_chat


class OwnerTypedMentions(TestCase):
    def setUp(self):
        self.start(test_agent_chat.Channels)

    def start(self, fixture):
        c=self.c=fixture()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.room=c.create()
        c.join(self.room,c.ada,c.bob)
        c.join(self.room,c.ada,c.cam,"cam")
        self.number=0

    def post(self,body,mentions,revision=None):
        self.number+=1
        c=self.c
        with c.team.db() as db:
            version=org_store.settings(db)["version"]
        if revision is None:
            revision=c.ada.chat.get(self.room)["revision"]
        return organization.act(c.team.service.swarm,dict(action="group_message",version=version,
            request_id=f"mention-{self.number}",group_id=self.room,revision=revision,body=body,mentions=mentions),
            now=c.team.now)

    def test_selected_agent_is_only_actionable_recipient(self):
        c=self.c
        if hasattr(c,"hints"):
            c.hints.reset_mock()
        result=self.post("Please check @a differently rendered label.",[c.ids["Bob"]])
        if hasattr(c,"hints"):
            c.hints.assert_called_once()
            self.assertEqual(c.hints.call_args.args[2:],("chat",{c.ids[name]:"chat" for name in ("Ada","Bob","Cam")}))
        self.assertEqual(result["responders"],[c.ids["Bob"]])
        msg,=c.bob.inbox()["result"]["messages"]
        self.assertEqual(msg["id"],result["event_id"])
        self.assertFalse(c.cam.inbox()["result"]["messages"])
        self.assertFalse(c.ada.inbox()["result"]["messages"])
        self.assertIn(result["event_id"],{e["id"] for e in c.cam.events(after=0)["events"]})
        c.bob.reply(msg["id"],"Checked.",source=msg["source"])

    def test_selected_human_does_not_redirect_to_agent_and_invalid_audience_rejected(self):
        c=self.c
        with c.team.db() as db:
            revision=db.execute(
                "SELECT revision FROM org_chat_groups WHERE id=?",(self.room,)).fetchone()[0]
            human=org_people.change(db,c.team.now,dict(action="add",group_id=self.room,revision=revision,
                email="synthetic@example.invalid",name="Synthetic teammate"),owner="owner@example.invalid")["id"]
        result=self.post("Please check this.",[human])
        self.assertNotIn("responders",result)
        self.assertFalse(c.bob.inbox()["result"]["messages"])
        self.assertFalse(c.cam.inbox()["result"]["messages"])
        for invalid in ([],[c.ids["Bob"],c.ids["Bob"]],[c.ids["Dan"]],["owner"],None,"Bob"):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.post("Invalid recipient.",invalid)
        with c.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Invalid recipient.'").fetchone())
        old=c.ada.chat.get(self.room)["revision"]
        c.bob.chat.leave(c.bob.chat.get(self.room),operation="leave")
        with self.assertRaises(ValueError): self.post("Stale room.",[c.ids["Bob"]],revision=old)
        with self.assertRaises(ValueError): self.post("Former member.",[c.ids["Bob"]])


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresOwnerTypedMentions(OwnerTypedMentions):
    def setUp(self):
        self.start(test_agent_chat.PostgresChannels)
