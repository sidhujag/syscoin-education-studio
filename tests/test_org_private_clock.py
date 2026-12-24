"""Historical source times and current private DM replay keep original timestamps."""
from unittest import TestCase

from studio import cloud_voice, org_continuity, org_spoken, org_store as store
from tests.historical_workspace_fixture import History
from tests import test_operator_voice_only as signed

ACTOR="coordinator"
OLD="The Wisteria fee is 0.250 SYS."
NEW="Correction. The Wisteria fee is 0.125 SYS."


class PrivateClock(TestCase):
    def test_historical_source_time_is_not_later_lookup_time(self):
        f=History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with store.database(f.path,write=True) as db:
            old=store.event(db,f.now-90000,"owner","message","Earlier",OLD,peer=ACTOR)
            store.event(db,f.now-87000,"owner","message","Later",NEW,peer=ACTOR)
        with store.database(f.path) as db:
            first,_=org_continuity.context(db,ACTOR,f.now,"What is the Wisteria fee?")
            self.assertEqual(first[0]["at"],"2027-01-14 07:50:00 UTC")
            self.assertNotIn(OLD,str(first))
            rows,_=org_continuity.lookup(db,ACTOR,f.now+5,f"@dialogue:dm:{old}")
            self.assertEqual([(r["at"],r["kind"]) for r in rows],[
                ("2027-01-14 07:50:00 UTC","correction"),("2027-01-14 07:00:00 UTC","historical")])

    def test_signed_private_live_dm_is_dated_once_at_creation_and_replayed_exactly(self):
        f=signed.OperatorOnly()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.pair()
        self.assertTrue(f.consent()["enabled"])
        profile,_=cloud_voice.reserve(f.service,ACTOR,signed.TICKET)
        self.assertIn(org_spoken.utc(f.now),str(profile["input"][-1]))
        cloud_voice.mark_live(f.service,signed.TICKET,"synthetic-session")
        f.now+=15
        at=org_spoken.utc(f.now)
        body="Revisión de la tarifa para mañana. "*22+"Fin."
        with f.db() as db:
            store.event(db,f.now,"owner","message","Question",body,peer=ACTOR,notify=True)
        f.now+=17
        offered=cloud_voice.process(f.service,signed.TICKET,{})
        f.now+=9
        self.assertEqual(cloud_voice.process(f.service,signed.TICKET,{}),offered)
        chunks=[e["content"] for e in offered["events"] if e["type"]=="session.thinking.append"]
        self.assertGreater(len(chunks),1)
        self.assertEqual("".join(chunks).count(at),1)
        self.assertTrue(all(len(part.encode())<512 for part in chunks))
        self.assertEqual("".join(part.split("wrote ",1)[1] for part in chunks),body)
        self.assertFalse(cloud_voice.process(f.service,signed.TICKET,dict(through=offered["through"]))["events"])
        cloud_voice.end(f.service,signed.TICKET)
