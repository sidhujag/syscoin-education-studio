"""Historical source times and current private DM replay keep original timestamps."""
from unittest import TestCase

from studio import agent_messages, cloud_voice, org_spoken, org_store as store
from tests import test_operator_voice_only as signed

ACTOR="coordinator"


class PrivateClock(TestCase):

    def test_signed_private_live_dm_is_dated_once_at_creation_and_replayed_exactly(self):
        f=signed.OperatorOnly()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.pair()
        self.assertTrue(f.consent(worker=True)["enabled"])
        profile,_=cloud_voice.reserve(f.service,ACTOR,signed.TICKET)
        self.assertIn(org_spoken.utc(f.now),str(profile["input"][-1]))
        cloud_voice.mark_live(f.service,signed.TICKET,"synthetic-session")
        f.now+=15
        at=f.now
        body="Revisión de la tarifa para mañana. "*22+"Fin."
        with f.db() as db:
            event=store.event(db,f.now,"owner","message","Question",body,peer=ACTOR,notify=True)
        f.now+=17
        page=agent_messages.events(f.agent,f.exchange,after=event-1)
        f.now+=9
        self.assertEqual(agent_messages.events(f.agent,f.exchange,after=event-1),page)
        row,=page["events"]
        self.assertEqual((row["id"],row["at"],row["text"]),(event,at,body))
        self.assertFalse(agent_messages.events(f.agent,f.exchange,cursor=page["cursor"])["events"])
        self.assertEqual(cloud_voice.process(f.service,signed.TICKET,{},status_only=True)["events"],[])
        cloud_voice.end(f.service,signed.TICKET)
