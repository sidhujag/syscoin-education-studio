"""Historical agenda rows remain isolated; no central scheduler exists."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import historical_brain_fixture as org_brain
from studio import org_store as store
from tests import seeded_roster


NOW = 1_800_000_000


class AgendaTests(TestCase):
    def setUp(self):
        for name in ("socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(name, side_effect=AssertionError("No external actions")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "local.sqlite"
        seeded_roster.init(self.path, NOW)
        self.actor = {"id": "engineering"}

    def test_private_context_for_staff_manager_reader_and_owner_detail(self):
        with store.database(self.path, write=True) as db:
            staff = db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='engineering'").fetchone()[0]
            reader = db.execute("SELECT id FROM org_members WHERE rank='staff' AND sector='community'").fetchone()[0]
            plans = {staff: "Compare the sample counters", reader: "Which label is clearer?",
                     self.actor["id"]: "Check the trial schedule"}
            for key, title in plans.items():
                db.execute("""INSERT INTO org_agenda(member_id,title,due_at,repeat_minutes)
                    VALUES(?,?,?,0)""",(key,title,NOW+3600))
            for key, title in plans.items():
                context, spec, _ = org_brain.prepare(db, store.member(db, key), {}, NOW)
                self.assertEqual(spec["properties"]["revisit_minutes"], org_brain._agenda_schema())
                self.assertEqual([row["title"] for row in context["agenda"]], [title])
                for other in set(plans.values()) - {title}:
                    self.assertNotIn(other, json.dumps(context))
            self.assertEqual([row["title"] for row in org_brain.historical_agenda(db,staff,NOW)],[plans[staff]])
