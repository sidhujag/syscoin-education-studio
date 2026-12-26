"""Current Studio voice metadata does not expose an actor's private working focus.

The former hosted focus/influence writer and historical model preparation are
not current agent interfaces. Independent agents retain their own private memory.
"""
from unittest import TestCase

from studio import cloud_voice, org_store as store
from tests import seeded_roster


class PrivateFocus(TestCase):
    def test_current_voice_metadata_has_no_private_focus_or_central_influence(self):
        now=1_800_000_000
        workspace=seeded_roster.init(self,now=now)
        with store.database(workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            for actor in ("engineering","auxpow","marketing"):
                who=store.member(db,actor)
                self.assertNotIn("focus",cloud_voice._status(db,who,now)["member"])
            self.assertFalse(db.table_exists("org_influences"))
            self.assertFalse(db.table_exists("org_sessions"))
