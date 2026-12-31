"""Participant Work pages open only the next eligible project cards."""
from unittest import TestCase
from unittest.mock import patch

from studio import org_activity, org_store, org_worklog
from tests import test_org_people_view as people
from tests.borrowed_fixture import setup_fixture


class ParticipantProjectPages(TestCase):
    def setUp(self):
        self.f = setup_fixture(self, people.PublicTasks())
        self.actor = self.f.worker
        self.author = self.f.t.bob.sync()["actor"]
        self.path = self.f.t.p.path

    def test_project_pages_match_full_visible_history_without_reopening_archive(self):
        now = people.NOW
        hidden, denied = set(), set()
        with self.f.t.p.db() as db:
            for i in range(180):
                # Include old and current assignments, tied times, a sparse
                # former proposer filter and projects outside this worker's
                # authorized branch. No live work or external operations.
                allowed = i % 7 != 0
                proposer = self.author if i % 9 == 0 else "coordinator"
                lead = self.actor if allowed else self.author
                at = now + 1 if i % 3 == 0 else now if i % 3 == 1 else now - 1
                ident = db.execute("""INSERT INTO org_projects
                    (proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                    VALUES(%s,'coordinator',%s,%s,'Private fictional milestone',%s,%s,%s)
                    RETURNING id""", (proposer,lead,f"Project {i}","paused" if i % 5 == 0 else "active",
                                       at,at)).fetchone()[0]
                key = f"project:{ident}"
                if not allowed:
                    denied.add(key)
                elif i % 11 == 0:
                    db.execute("""INSERT INTO org_project_updates
                        (project_id,kind,title,body,status,manager_id,lead_id,created_at)
                        VALUES(%s,'reassign','Simulation','Simulated reading · fixture',
                               'active','coordinator',%s,%s)""", (ident,lead,at))
                    hidden.add(key)

        # This is the exact former participant branch. Keep it as the
        # independent complete reference; its full scope and actual card
        # authorization remain authoritative, including hidden simulation.
        def unbounded(view, member, before):
            assert not view.owner
            for ref in view._projects():
                if row := org_activity.card(view.db, view.now, f"project:{ref}"):
                    yield row

        with org_store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            for member in ("", "coordinator", self.author):
                cursor, keys = None, []
                while True:
                    with patch.object(org_worklog.View, "_legacy", unbounded):
                        expected = org_worklog.View(db,now,self.actor).page(member=member,before=cursor)
                    with patch.object(org_activity,"card",wraps=org_activity.card) as cards:
                        actual = org_worklog.View(db,now,self.actor).page(member=member,before=cursor)
                    self.assertEqual(actual, expected)
                    self.assertLessEqual(cards.call_count, org_worklog._PAGE+1+len(hidden))
                    keys.extend(c["key"] for c in actual["items"])
                    cursor = actual["before"]
                    if not cursor:
                        break
                self.assertEqual(len(keys),len(set(keys)))
                self.assertFalse(set(keys)&(hidden|denied))
                if not member:
                    self.assertIn(self.f.key,keys)
                    self.assertGreater(len(keys),100)
                if member == self.author:
                    self.assertLess(len(keys),30)
            # A short candidate page never becomes the exact detail grant.
            view=org_worklog.View(db,now,self.actor)
            view.page()
            for key in [next(iter(hidden)), next(iter(denied))]:
                self.assertIsNone(view.card(key))
                with self.assertRaises(org_store.Conflict):
                    view.detail(key)
