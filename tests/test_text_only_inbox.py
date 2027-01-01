"""Signed cohosted inbox when a previous transport could bind previews."""
from unittest import TestCase

from studio import org_arrival_mail, org_arrivals
from studio.agent_store import digest
from tests import test_arrival_media, test_event_replay
from tests.borrowed_fixture import setup_fixture


class TextOnlyInbox(TestCase):
    def test_retained_attachments_do_not_consume_text_slots(self):
        f = setup_fixture(self, test_event_replay.Events())
        files = test_arrival_media.Files(lambda: f.team.path)
        f.client.exchange("poll", dict(media_previews=True))

        def attachment():
            event = f.dm("Check this attachment.")
            files.add(event, test_arrival_media.JPEG)
            return event

        def text_only(request):
            with f.team.db() as db:
                return org_arrivals.exchange(db, f.team.now, request, handler=org_arrival_mail.handle)

        marked = [attachment() for _ in range(12)]
        current = f.dm("Can you see this text?")
        # Revoking previews on the hosted path still binds withheld media.
        hosted = f.client.exchange("poll", dict(media_previews=False))["messages"]
        self.assertEqual([m["id"] for m in hosted], marked)
        self.assertTrue(all(m["media"][0]["withheld"] for m in hosted))

        client = f.reopen(text_only)
        first = client.inbox()["result"]
        self.assertEqual([m["id"] for m in first["messages"]], [current])
        self.assertNotIn("mail_after", first)
        pending, = first["messages"]
        hidden = dict(event=marked[0], source=hosted[0]["source"])
        self.assertEqual(client.exchange("poll", hidden)["messages"], [])
        exact = dict(event=current, source=pending["source"])
        self.assertEqual(client.exchange("poll", exact)["messages"], [pending])

        # A marked row inside the next full page cannot shorten it either.
        plain = [current, f.dm("Another text question.")]
        attachment()
        plain.extend(f.dm(f"Text question {i}.") for i in range(11))
        page = client.inbox()["result"]
        self.assertEqual([m["id"] for m in page["messages"]], plain[:12])
        position = page["mail_after"]
        tail = client.inbox(mail_after=position)["result"]
        self.assertEqual([m["id"] for m in tail["messages"]], plain[12:])
        self.assertNotIn("mail_after", tail)

        reply = dict(**exact, body="Yes, I see the text.")
        sent = client.reply(**reply)["result"]
        reopened = f.reopen(text_only)
        self.assertEqual(reopened.reply(**reply)["result"], sent)
        receipt = reopened.exchange("poll", dict(receipt=current, checksum=digest(reply)))
        self.assertEqual(receipt["event"], sent["event"])
        self.assertEqual(reopened.inbox(mail_after=position)["result"]["messages"], [])
        self.assertEqual([m["id"] for m in reopened.inbox()["result"]["messages"]], plain[1:])
