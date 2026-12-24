"""Actual signed placement and voice profiles with a non-Syscoin workspace goal."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_voice, org_direction, org_founder, org_store
from studio.agent_peers import Client
from tests.peer_workspace import peer_workspace

FIRST = "Catalog wetlands and coordinate volunteer restoration."
NEXT = "Compare the accessibility of trail maps."


class GenericWorkspace(TestCase):
    def test_fresh_workspace_neutral_and_existing_owner_direction_untouched(self):
        import sqlite3
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(org_founder.initial(None))
            db.row_factory = sqlite3.Row
            self.assertEqual(org_store.settings(db)["goal"], org_store.DEFAULT_GOAL)
            self.assertNotIn("Syscoin", org_store.settings(db)["goal"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 1)
            person = org_store.member(db, "coordinator")
            self.assertEqual((person["personality"],person["interests"]),("",""))

        path = Path(self.enterContext(TemporaryDirectory())) / "workspace.db"
        org_store.init(path,100)
        with org_store.database(path,write=True) as db:
            db.execute("UPDATE org_control SET goal=?", (org_direction.HISTORICAL_GOAL,))
            db.execute("UPDATE org_members SET name='Aster Venn',personality='Historical.',interests='Old interests.'")
            prior = tuple(org_store.member(db,"coordinator"))
        org_store.init(path,200)
        with org_store.database(path) as db:
            self.assertEqual(org_store.settings(db)["goal"],org_direction.HISTORICAL_GOAL)
            self.assertEqual(tuple(org_store.member(db,"coordinator")),prior)

    def test_signed_direction_rotation_and_agent_owned_profile(self):
        for call in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(call,side_effect=AssertionError("Stay offline.")))
        w = self.enterContext(peer_workspace(FIRST,postgres=False))
        actor = w.members[0]
        a = w.reopen(0)
        a.preferences(voice="ash",recall=3)
        peer = Client(a,w.transport)
        for expected in (FIRST,NEXT):
            if expected == NEXT:
                w.share(False)
                w.share(True,NEXT)
            page = peer.sync()
            self.assertEqual(page["direction"],expected)
            self.assertEqual(page["organization"]["purpose"],expected)
            self.assertNotIn(org_direction.PURPOSE,str(page))
            self.assertEqual(w.reopen(0).preferences(),{"voice":"ash","recall":3})
            with w.db(write=True) as db:
                who = org_store.member(db,actor)
                if expected == FIRST:
                    self.assertEqual((who["personality"],who["interests"]),("",""))
                    # Pre-existing fields must not be promoted to live instructions
                    # or deleted from historical data.
                    db.execute("""UPDATE org_members SET personality='Old fabricated style',
                                  interests='Old fabricated interests' WHERE id=?""",(actor,))
                    who=org_store.member(db,actor)
                self.assertEqual(who["personality"],"Old fabricated style")
                private=cloud_voice.setup(db,who,w.now,"offline")
                shared=cloud_voice.setup(db,who,w.now,"offline",shared=True)
                self.assertIn(expected,private["instructions"])
                self.assertNotIn(expected,shared["instructions"])
                self.assertEqual(cloud_voice._status(db,who,w.now)["member"]["current_priority"],expected)
                self.assertNotIn("current_priority",cloud_voice._status(db,who,w.now,meeting_call=True)["member"])
                for packet in (private,shared):
                    for unwanted in (org_direction.PURPOSE,"Old fabricated style","Old fabricated interests",
                                     "open in English","Latin American","immediately in English"):
                        self.assertNotIn(unwanted,str(packet))
