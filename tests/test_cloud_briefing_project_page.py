"""Owner briefing pages transfer only the project rows needed by the visible page."""
import re
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, org_projects, org_store as store
from tests import seeded_roster
from tests.native_signed_checks import assert_read_only


class BriefingProjectPage(TestCase):
    def test_project_pages_do_not_buffer_unrequested_archive(self):
        now = 1800000000
        path = seeded_roster.init(self, now)
        current = []
        with store.database(path, write=True) as db:
            for i in range(5):
                current.append(org_projects.apply(db, store.member(db, "protocol"), now+i,
                    dict(action="create", id=0, title=f"Current build {i}", body="Compare the sample.",
                         status="active", lead_id="auxpow")))
            # Synthetic retained completed projects, in the ordinary project
            # schema. The first two visible pages still include current work.
            db.execute("""INSERT INTO org_projects(proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at)
                SELECT 'protocol','protocol','auxpow','Completed build '||i,'Prepared example.','done',i,i
                FROM generate_series(1,12000) i""")

        revision = path.revision()
        with store.database(path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            self.assertTrue(db.repeatable_snapshot)
            expected = current[::-1] + [r[0] for r in db.execute("""SELECT id FROM org_projects
                WHERE status='done' ORDER BY updated_at DESC,id DESC LIMIT 115""")]
            before_cursors = {r[0] for r in db.execute("SELECT name FROM pg_cursors")}
            execute, stream = db.execute, db.stream
            def observed(query):
                # Count the project read independently of its filters or paging strategy.
                return re.search(r"\bFROM\s+org_projects\b", str(query), re.I)

            seen = []
            for page in (1, 2):
                statements, transferred, fetched = [], [], []

                class Rows:
                    def __init__(self, result, buffered):
                        self.result, self.buffered = result, buffered

                    def record(self, batch):
                        fetched.append(len(batch))
                        if not self.buffered:
                            transferred.append(len(batch))
                        return batch

                    def fetchmany(self, size):
                        return self.record(self.result.fetchmany(size))

                    def fetchall(self):
                        return self.record(self.result.fetchall())

                def read(query, params=None):
                    statements.append(str(query))
                    result = execute(query, params)
                    if observed(query):
                        # A normal psycopg cursor receives all result tuples
                        # during execute, even if the caller fetches only 61.
                        transferred.append(result.rowcount)
                        return Rows(result, True)
                    return result

                @contextmanager
                def streamed(query, params=None):
                    statements.append(str(query))
                    with stream(query, params) as result:
                        yield Rows(result, False) if observed(query) else result

                with patch.object(db, "execute", side_effect=read), patch.object(db, "stream", side_effect=streamed):
                    cards, more = cloud_briefing._projects(db, now+10, page)
                assert_read_only(statements)
                self.assertEqual(len(cards), 60)
                self.assertTrue(more)
                seen.extend(card["id"] for card in cards)
                # OFFSET skips earlier rows on the server, including on page two.
                self.assertLessEqual(sum(transferred), 61)
                self.assertEqual(sum(transferred), sum(fetched))
                self.assertGreaterEqual(sum(fetched), 60)
                self.assertEqual({r[0] for r in execute("SELECT name FROM pg_cursors")}, before_cursors)
            self.assertEqual(seen, expected)
        self.assertEqual(path.revision(), revision)
